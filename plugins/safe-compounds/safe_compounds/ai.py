"""Claude Haiku safety analysis - a single request implementation shared by
every AI fallback (command/script/subcommand classification and temp-file
detection).

Set SAFE_COMPOUNDS_DISABLE_AI=1 to make every AI call return None (used by the
test suite and as a runtime kill-switch). Without credentials the call also
returns None, so callers must treat None as "could not decide".
"""
import contextlib
import functools
import json
import os
import re
import subprocess
import urllib.error
import urllib.request

from .credential_env import credential
from .log import log_debug


MODEL = 'claude-haiku-5-5'

# Haiku 5.5 thinks by default and thinking counts toward max_tokens, so a
# one-word verdict cap would be spent before any text; leave room for it, and
# more at medium effort, where the judges think through a long script first.
_MIN_MAX_TOKENS = {'low': 1024, 'medium': 4096}
_TIMEOUT = {'low': 15, 'medium': 25}


_held = False
_judged_unsafe = False


def _ai_disabled():
    return _held or os.environ.get('SAFE_COMPOUNDS_DISABLE_AI') == '1'


@contextlib.contextmanager
def no_calls():
    """Make every AI call inside the block return None, for judging that must
    not ask for a verdict."""
    global _held
    before, _held = _held, True
    try:
        yield
    finally:
        _held = before


def enabled():
    """True when a call can be attempted: not disabled, and credentials are configured
    (the gcloud token for Vertex is only fetched at call time, so a bad token still
    falls back to None there)."""
    return not _ai_disabled() and bool(
        os.environ.get('ANTHROPIC_VERTEX_PROJECT_ID')
        or credential('ANTHROPIC_HOOK_API_KEY') or credential('ANTHROPIC_API_KEY'))


def _vertex_token():
    gcloud_path = os.path.join(
        os.path.expanduser('~'),
        'AppData', 'Local', 'Google', 'Cloud SDK', 'google-cloud-sdk', 'bin', 'gcloud.cmd'
    )
    if not os.path.exists(gcloud_path):
        gcloud_path = 'gcloud'
    try:
        result = subprocess.run(
            [gcloud_path, 'auth', 'application-default', 'print-access-token'],
            capture_output=True, timeout=10, text=True,
        )
        if result.returncode != 0:
            return None
        return result.stdout.strip()
    except Exception:
        return None


def _build_request(prompt, max_tokens, model, effort):
    """Build an urllib Request for Vertex or the Anthropic API, or None."""
    vertex_project = os.environ.get('ANTHROPIC_VERTEX_PROJECT_ID')
    vertex_region = os.environ.get('CLOUD_ML_REGION', 'us-east5')
    if vertex_region in ('us', 'us-central1'):
        vertex_region = 'us-east5'
    anthropic_key = credential('ANTHROPIC_HOOK_API_KEY') or credential('ANTHROPIC_API_KEY')

    if vertex_project:
        log_debug(f"Using Vertex AI (project: {vertex_project}, region: {vertex_region})")
        token = _vertex_token()
        if not token:
            return None
        url = (f'https://{vertex_region}-aiplatform.googleapis.com/v1/projects/{vertex_project}'
               f'/locations/{vertex_region}/publishers/anthropic/models/{model}:rawPredict')
        data = json.dumps({
            'anthropic_version': 'vertex-2023-10-16',
            'max_tokens': max(max_tokens, _MIN_MAX_TOKENS.get(effort, _MIN_MAX_TOKENS['low'])),
            'output_config': {'effort': effort},
            'messages': [{'role': 'user', 'content': prompt}],
        }).encode('utf-8')
        return urllib.request.Request(url, data=data, headers={
            'Authorization': f'Bearer {token}',
            'Content-Type': 'application/json',
        })

    if anthropic_key:
        data = json.dumps({
            'model': model,
            'max_tokens': max(max_tokens, _MIN_MAX_TOKENS.get(effort, _MIN_MAX_TOKENS['low'])),
            'output_config': {'effort': effort},
            'messages': [{'role': 'user', 'content': prompt}],
        }).encode('utf-8')
        return urllib.request.Request(
            'https://api.anthropic.com/v1/messages',
            data=data,
            headers={
                'anthropic-version': '2023-06-01',
                'content-type': 'application/json',
                'x-api-key': anthropic_key,
            },
        )

    return None


def ask(prompt, max_tokens=10, model=MODEL, effort='low', timeout=15):
    """Send `prompt` to the model (Haiku unless the caller names another) and
    return the response text as-is (stripped), or None if AI is disabled,
    unconfigured, the request fails, or the reply has no text. The reply may run
    past `max_tokens` (see _MIN_MAX_TOKENS); a SAFE/DANGEROUS reply is read by
    parse_verdict."""
    if _ai_disabled():
        return None
    try:
        req = _build_request(prompt, max_tokens, model, effort)
        if req is None:
            return None
        with urllib.request.urlopen(req, timeout=timeout) as response:
            result = json.loads(response.read().decode('utf-8'))
            blocks = result.get('content', [])
            text = ''.join(b.get('text', '') for b in blocks if b.get('type') == 'text').strip()
            return text or None
    except (OSError, json.JSONDecodeError, KeyError, IndexError) as e:
        log_debug(f"AI call failed: {type(e).__name__}: {str(e)[:100]}")
        return None


def call_ai(prompt, effort='low', model=MODEL):
    """Classify a SAFE/DANGEROUS prompt. Returns (verdict, reason): verdict is
    True (SAFE), False (DANGEROUS), or None (could not decide); reason is the
    one-line explanation after `SAFE:` or `DANGEROUS:` when the model gives one,
    else None.

    The verdict is the reply's leading word, read past any markdown emphasis
    (`**SAFE:**`) and matched as a whole word (`Safety: DANGEROUS` is not
    SAFE). A reply naming the verdict word DANGEROUS, in capitals, anywhere is
    DANGEROUS, a SAFE-led one included, so a self-contradicting reply fails
    closed; a SAFE reason saying "nothing dangerous" stays SAFE. Medium effort thinks
    first, so it gets a longer timeout."""
    # With AI off `ask` answers None, which must not become the saved answer.
    global _judged_unsafe
    judge = _verdict.__wrapped__ if _ai_disabled() else _verdict
    verdict, reason = judge(prompt, effort, model)
    _judged_unsafe = _judged_unsafe or verdict is False
    return verdict, reason


def judged_unsafe():
    """True when this run got a DANGEROUS verdict, on anything it judged."""
    return _judged_unsafe


@functools.cache
def _verdict(prompt, effort, model):
    """One answer per prompt until `forget_verdicts`. A hook run judges some
    segments more than once and compares the results, and the model can answer
    the same prompt differently each time."""
    timeout = _TIMEOUT.get(effort, _TIMEOUT['low'])
    return parse_verdict(ask(prompt, max_tokens=80, model=model, effort=effort, timeout=timeout))


def forget_verdicts():
    global _judged_unsafe
    _judged_unsafe = False
    _verdict.cache_clear()


def parse_verdict(text):
    """(verdict, reason) from a judge's reply text, as call_ai describes; None text is undecided."""
    if text is None:
        return None, None
    lead = text.lstrip('*_`# ').upper()
    is_safe = re.match(r'SAFE\b', lead)
    reason = text.split(':', 1)[1].strip(' *_`') if ':' in text else ''
    if 'DANGEROUS' in text or (not is_safe and 'DANGEROUS' in lead):
        log_debug(f"AI response: {text} -> DANGEROUS")
        return False, (reason or None)
    if is_safe:
        log_debug(f"AI response: {text} -> SAFE")
        return True, (reason or None)
    log_debug(f"AI response: {text} -> undecided")
    return None, None
