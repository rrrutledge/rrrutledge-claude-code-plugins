"""The drainer's headless AI calls: one tool-less `claude -p` call per item, text in and text out. A call for
an item routed to a named account runs on that account, and any other on the background account when one is
configured. Callers supply the prompts and read the replies."""
import contextlib
import glob
import json
import os
import re
import shutil
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone

import usage_limit  # recognises an account refusing a call, and when to retry
from provider_base import (GENERAL, NO_WINDOW, ONE_SHOT_CACHE_FLAGS, account_names, remove_older_than,
                           run_subprocess_bounded, slug, write_json_atomic)

BACKOFF_FILE = "background-backoff.json"  # a named account's own file adds its name
# How long one answer to "can this account serve a call" holds, and how long to wait for it: the caller
# holds the dispatch lock meanwhile.
CHECK_EVERY = timedelta(minutes=5)
CHECK_TIMEOUT = 60
PARALLEL_CALLS = 5  # concurrency cap for the per-item calls after the first (cache-priming) one
CALL_TIMEOUT = 420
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
    """The account refused the call outright: it is out of usage, or its login lapsed. Unlike
    any other Unavailable this is not about one item - every further call would be refused too - so
    the batch runner stops launching calls, and `retry_at` says when the account can next serve one."""

    def __init__(self, message, kind, retry_at):
        super().__init__(message)
        self.kind, self.retry_at = kind, retry_at


class _BreakerSkip(Unavailable):
    """An item whose call was never launched because the breaker tripped earlier in the cycle."""


# When an account is out of usage (or its login lapsed) every call on it comes back refused, and
# retrying each held item every cycle only burns the calls that would have succeeded once the account is
# back. The first refusal in a cycle trips this breaker: the cycle's remaining calls are skipped, and the
# time the account can next serve a call is persisted so later cycles skip the AI step outright until then
# (the first call after that time probes whether it is back).

class UsageBreaker:
    """One account's breaker: the background account's, or the one registered as `account`."""

    def __init__(self, runtime_dir=None, persist=True, account=GENERAL):
        root, ext = os.path.splitext(BACKOFF_FILE)
        self.runtime_dir, self.account = runtime_dir, account
        self.label = f"the '{account}' account" if account else "background account"
        self.path = (os.path.join(runtime_dir, f"{root}-{slug(account, 60)}{ext}" if account else BACKOFF_FILE)
                     if runtime_dir else None)
        self.persist = persist and self.path is not None
        self.tripped = False  # True once the AI step must be skipped this cycle
        self.until = None
        self.kind = None
        self.checked = None  # when can_serve last got an answer
        self._others = {}
        self._load()

    def _load(self):
        """Take on the state saved in the breaker's file, when there is any."""
        try:
            with open(self.path, encoding="utf-8") as f:
                state = json.load(f)
            if state.get("until"):
                self.until, self.kind = datetime.fromisoformat(state["until"]), state.get("kind")
            if state.get("checked_ts"):
                self.checked = datetime.fromisoformat(state["checked_ts"])
        except (OSError, TypeError, ValueError, AttributeError):
            pass

    def for_account(self, account):
        """The breaker of `account`, one per account for as long as this one lives, so the cycle's steps
        share it. Its persisted backoff is already checked."""
        if account == self.account:
            return self
        if account not in self._others:
            self._others[account] = UsageBreaker(self.runtime_dir, self.persist, account)
            self._others[account].check(datetime.now(timezone.utc))
        return self._others[account]

    def can_serve(self, config_dir, cwd):
        """Whether this account can take work now: False while it is backed off, else asked with one tiny
        call, whose answer holds for CHECK_EVERY. A refusal trips the breaker. A call that fails any other
        way says nothing about usage, so the work goes ahead.

        Work that opens without an AI call of its own (a Trello card, an item judged earlier) would
        otherwise launch sessions onto an account that is out of usage."""
        now = datetime.now(timezone.utc)
        if self.tripped or self.check(now):
            return False
        if self.checked and now - self.checked < CHECK_EVERY:
            return True
        try:
            with _brain_file("Reply with OK.", "usage", self.runtime_dir) as brain_file:
                ask(self.label, "usage", "OK?", brain_file, "haiku", cwd, config_dir, timeout=CHECK_TIMEOUT)
        except UsageLimitReached as e:
            self.trip(e.kind, e.retry_at, str(e))
            print(f"{e} - its work waits until {local_time_str(e.retry_at)}.")
            return False
        except Unavailable as e:
            print(f"{e} - its work goes ahead.")
        self._load()
        if self.check(now):  # another process met a refusal while this call ran; its saved backoff stands
            return False
        self.checked = now
        if self.persist:
            write_json_atomic(self.path, {"checked_ts": now.isoformat()})
        return True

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


def run_by_account(items, account_of, config_dir, breaker, run):
    """Split `items` by the account `account_of(item)` names and call `run(group, config_dir, breaker)` for
    each group with that account's own login and breaker. The `config_dir` and `breaker` passed in are the
    background account's, which general items use. Returns the groups' (results, unavailable_ids) merged."""
    groups = {}
    for it in items:
        groups.setdefault(account_of(it), []).append(it)
    results, unavailable = {}, set()
    for account, group in groups.items():
        login = account_names().get(account) if account else config_dir
        got, missed = run(group, login, breaker.for_account(account))
        results.update(got)
        unavailable |= missed
    return results, unavailable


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
            raise _BreakerSkip(f"{it['_id']}: {breaker.label} backed off")
        return call(it, brain_file)

    def settle(it, get):
        try:
            results[it["_id"]] = get()
        except _BreakerSkip:
            unavailable.add(it["_id"])
        except UsageLimitReached as e:
            if not breaker.tripped:
                breaker.trip(e.kind, e.retry_at, str(e))
                print(f"{label}: {e} - {breaker.label} backed off until "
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
