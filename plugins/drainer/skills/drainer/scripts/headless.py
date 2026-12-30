"""The drainer's headless AI calls: one tool-less `claude -p` call per item, text in and text out, on the
background account when one is configured. Callers supply the prompts and read the replies. can_serve makes one on a
named account, to learn whether it can take work."""
import contextlib
import glob
import json
import os
import re
import shutil
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone

import usage_limit  # recognises the background account refusing a call, and when to retry
from provider_base import (NO_WINDOW, ONE_SHOT_CACHE_FLAGS, account_names, remove_older_than,
                           run_subprocess_bounded, write_json_atomic)

BACKOFF_FILE = "background-backoff.json"
PARALLEL_CALLS = 5  # concurrency cap for the per-item calls after the first (cache-priming) one
CALL_TIMEOUT = 420
ACCOUNT_CHECK_EVERY = timedelta(minutes=5)  # how long can_serve trusts its last answer
# Every call is pure text-in / text-out, so it runs with no settings sources and no built-in tools at all,
# since the tool definitions would otherwise ride in every call's prompt (~14K tokens of an ~18.5K fixed
# prompt). --tools is variadic: follow it with options (`ask` appends --system-prompt-file), since a
# positional there would be swallowed as another tool name.
FLAGS = ["--output-format", "json", "--setting-sources", "", *ONE_SHOT_CACHE_FLAGS, "--tools", ""]


class Unavailable(Exception):
    """Raised when a single item's call couldn't produce a usable verdict - a timeout, a failure to even
    launch the CLI, a nonzero CLI exit, or the CLI running but replying with something that doesn't parse
    into the expected verdict shape."""


class UsageLimitReached(Unavailable):
    """The account the call ran on refused it outright: it is out of usage, or its login lapsed. Unlike
    any other Unavailable this is not about one item - every further call would be refused too - so
    the batch runner stops launching calls, and `retry_at` says when the account can next serve one."""

    def __init__(self, message, kind, retry_at):
        super().__init__(message)
        self.kind, self.retry_at = kind, retry_at


class _BreakerSkip(Unavailable):
    """An item whose call was never launched because the breaker tripped earlier in the cycle."""


# When an account is out of usage (or its login lapsed) every call comes back refused, and
# retrying each held item every cycle only burns the calls that would have succeeded once the account is
# back. The first refusal in a cycle trips this breaker: the cycle's remaining calls are skipped, and the
# time the account can next serve a call is persisted so later cycles skip the AI step outright until then
# (the first call after that time probes whether it is back).

class UsageBreaker:
    """The background account's breaker, or with `config_dir` the one of the named account in that folder. Its
    backoff file goes by the folder, so a name pointed at another account starts clean. `account` is what messages
    call the account."""

    def __init__(self, runtime_dir=None, persist=True, account="background", config_dir=None):
        self.account = account
        file = f"{os.path.basename(config_dir).lstrip('.')}-{BACKOFF_FILE}" if config_dir else BACKOFF_FILE
        self.path = os.path.join(runtime_dir, file) if runtime_dir else None
        self.persist = persist and self.path is not None
        self.tripped = False  # True once the AI step must be skipped this cycle
        self.until = None
        self.kind = self.message = None
        try:
            with open(self.path, encoding="utf-8") as f:
                state = json.load(f)
            self.until, self.kind = datetime.fromisoformat(state["until"]), state.get("kind")
            self.message = state.get("message")
        except (OSError, TypeError, ValueError, KeyError, AttributeError):
            pass

    def check(self, now):
        """The time a persisted backoff still runs until (and trips the breaker), or None once it has passed."""
        if self.until and now < self.until:
            self.tripped = True
            return self.until
        return None

    def trip(self, kind, until, message):
        self.tripped, self.until, self.kind = True, until, kind
        if self.persist:
            write_json_atomic(self.path, {"until": until.isoformat(), "kind": kind, "message": message,
                                          "set_ts": datetime.now(timezone.utc).isoformat()})


def local_time_str(when):
    """A moment as Central-style local time with the zone named (times shown to the user are never raw UTC)."""
    return when.astimezone().strftime("%b %d %I:%M %p %Z").replace(" 0", " ")


def ask(item_id, what, prompt, brain_file, model, cwd, config_dir=None, timeout=CALL_TIMEOUT):
    """One call: `brain_file` as its system prompt, `prompt` on stdin. Returns the model's reply text, or
    raises Unavailable. `what` names the kind of call in its errors.

    `config_dir`, when given, is set as CLAUDE_CONFIG_DIR on THIS subprocess's env and nowhere process-wide,
    so no other Claude launch moves accounts. None inherits the ambient environment."""
    env = {**os.environ, "CLAUDE_CONFIG_DIR": config_dir} if config_dir else None
    try:
        res = run_subprocess_bounded(
            [shutil.which("claude") or "claude", "-p", "--model", model, *FLAGS, "--system-prompt-file", brain_file],
            input=prompt, timeout=timeout, cwd=cwd, env=env,
            creationflags=NO_WINDOW,  # no console flash under pythonw
        )
    except OSError as e:
        raise Unavailable(f"{item_id}: couldn't launch the {what} call: {e}")
    if getattr(res, "timed_out", False):
        raise Unavailable(f"{item_id}: {what} call timed out after {timeout}s (likely a network drop)")
    # Ahead of the exit-code check because a refusal arrives either way: as an is_error envelope on a zero
    # exit, or on stderr with a nonzero one.
    refused = usage_limit.detect(res.stdout, res.stderr)
    if refused:
        kind, message = refused
        retry_at = usage_limit.retry_at(kind, message, datetime.now().astimezone())
        raise UsageLimitReached(f"{item_id}: {what} call refused ({kind}): {message}", kind, retry_at)
    if res.returncode != 0:
        raise Unavailable(f"{item_id}: {what} call failed: {res.stderr.strip()[:400]}")
    try:  # claude --output-format json wraps the text in {"result": "..."}
        return json.loads(res.stdout).get("result", res.stdout)
    except ValueError:
        return res.stdout


def json_object(reply, item_id, what):
    """The JSON object in a model's reply, whatever text surrounds it. Raises Unavailable when there is none,
    or it doesn't parse."""
    found = re.search(r"\{.*\}", reply, re.DOTALL)
    if not found:
        raise Unavailable(f"{item_id}: {what} returned no JSON:\n{reply[:400]}")
    try:
        return json.loads(found.group(0))
    except ValueError as e:
        raise Unavailable(f"{item_id}: {what} returned unparseable JSON: {e}")


@contextlib.contextmanager
def _brain_file(brain, kind, runtime_dir):
    """Write one cycle's brain to a file under `runtime_dir` (omitted, the system temp dir) and yield its
    path, removing it on exit.

    Each per-item call takes the brain as its system prompt from this file (too long for an argv on
    Windows) and only the item on stdin. The CLI puts a prompt-cache breakpoint at the end of the system
    prompt, which holds the brain alone, so item 2+ reads it from the cache the first call wrote.

    The name is unique per cycle, so an overlapping run (an on-demand drain beside the poller) never
    rewrites the file another run's calls are reading. A force-killed cycle leaves its file behind, so
    writing a new one under `runtime_dir` also removes brain files there that are over a day old."""
    if runtime_dir:
        os.makedirs(runtime_dir, exist_ok=True)
        remove_older_than(os.path.join(glob.escape(runtime_dir), "*-brain-*.md"), 86400)
    fd, path = tempfile.mkstemp(prefix=f"{kind}-brain-", suffix=".md", dir=runtime_dir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(brain)
        yield os.path.abspath(path)  # the calls run in the caller's `cwd`, so the path is absolute
    finally:
        with contextlib.suppress(OSError):
            os.remove(path)


def run_per_item(items, make_brain, call, label, on_unavailable, breaker=None, runtime_dir=None):
    """Run `call(item, brain_file)` for every item against one shared brain, the text `make_brain()` returns.
    Returns (results_by_item_id, unavailable_ids).

    One call per item, not one batched call for the whole cycle: with ~30 items and hundreds of lines of
    rules in a single prompt, attention spread thin enough that a correct, already-present general rule got
    skipped. The first item runs alone so its response finishes writing the shared brain into the API's
    prompt cache; the rest run concurrently (bounded by PARALLEL_CALLS) and read that cache instead of
    racing to write it themselves (see the claude-api skill's prompt-caching guide, "Concurrent-request
    timing").

    An Unavailable on one item is that item's alone: it is reported and lands in unavailable_ids. A
    UsageLimitReached trips `breaker` instead (a UsageBreaker, shared by the cycle's callers; omitted, one
    that lives for this run), and every call not yet launched is skipped straight into unavailable_ids
    without spending a launch - so a cycle that finds the account out of usage wastes at most the calls
    already in flight."""
    if not items:
        return {}, set()
    breaker = breaker or UsageBreaker()
    if breaker.tripped:
        return {}, {it["_id"] for it in items}
    results, unavailable = {}, set()

    def guarded(it, brain_file):
        if breaker.tripped:
            raise _BreakerSkip(f"{it['_id']}: {breaker.account} account backed off")
        return call(it, brain_file)

    def settle(it, get):
        try:
            results[it["_id"]] = get()
        except _BreakerSkip:
            unavailable.add(it["_id"])
        except UsageLimitReached as e:
            if not breaker.tripped:
                breaker.trip(e.kind, e.retry_at, str(e))
                print(f"{label}: {e} - {breaker.account} account backed off until "
                      f"{local_time_str(e.retry_at)}; skipping this cycle's remaining calls.")
            unavailable.add(it["_id"])
        except Unavailable as e:
            print(f"{label}: {e} - {on_unavailable}")
            unavailable.add(it["_id"])

    first, rest = items[0], items[1:]
    with _brain_file(make_brain(), label, runtime_dir) as brain_file:
        settle(first, lambda: guarded(first, brain_file))
        if rest:
            with ThreadPoolExecutor(max_workers=min(PARALLEL_CALLS, len(rest))) as pool:
                futures = {pool.submit(guarded, it, brain_file): it for it in rest}
                for fut in as_completed(futures):
                    settle(futures[fut], fut.result)
    return results, unavailable


def account_states(runtime_dir):
    """`(serving, stopped)`: the names registered here whose account can take work, as far as its backoff file says,
    and `{name: why}` for the rest. A mistake in the names file stops them all, and is under "all of them"."""
    now, serving, stopped = datetime.now(timezone.utc), [], {}
    try:
        names = account_names()
    except ValueError as e:
        return [], {"all of them": str(e)}
    for name, config_dir in names.items():
        breaker = UsageBreaker(runtime_dir, account=name, config_dir=config_dir)
        if until := breaker.check(now):
            stopped[name] = f"{breaker.kind}, tried again {local_time_str(until)} - {breaker.message}"
        else:
            serving.append(name)
    return serving, stopped


_checked = {}  # an account's backoff file -> when can_serve last asked the account


def can_serve(account, runtime_dir):
    """Whether the account registered under `account` can take work now: False while it is out of usage or signed
    out. One tiny call finds that out, at most every ACCOUNT_CHECK_EVERY, and a refusal is saved until the account
    can serve again. A call that fails any other way says nothing about the account, so its work goes ahead."""
    config_dir = account_names()[account]
    breaker, now = UsageBreaker(runtime_dir, account=account, config_dir=config_dir), datetime.now(timezone.utc)
    if breaker.check(now):
        return False
    if breaker.path not in _checked or now - _checked[breaker.path] >= ACCOUNT_CHECK_EVERY:
        run_per_item([{"_id": account}], lambda: "Reply with OK.",
                     lambda it, brain_file: ask(account, "usage check", "OK?", brain_file, "haiku", None,
                                                config_dir, timeout=60),
                     "usage-check", "its work goes ahead", breaker, runtime_dir)
        _checked[breaker.path] = now
    return not breaker.tripped
