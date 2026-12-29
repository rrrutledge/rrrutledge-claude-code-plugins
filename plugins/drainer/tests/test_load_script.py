"""Tests for load_script.load_poller's guard, which other tests rely on to fail when they replace a name on a module that lacks it.

Run directly:
    python plugins/drainer/tests/test_load_script.py
"""
from load_script import load_poller

poller = load_poller()
import judging  # noqa: E402

failures = []


def check(label, got, want):
    if got == want:
        print(f"  ok   {label}")
    else:
        print(f"  FAIL {label}: got {got!r}, want {want!r}")
        failures.append(label)


def refused(module, name):
    try:
        setattr(module, name, None)
    except AttributeError:
        return True
    return False


check("replacing a name the poller no longer has raises", refused(poller, "judge_items"), True)
check("replacing a name an imported script lacks raises", refused(judging, "no_such_name"), True)
check("the refused name was not added", hasattr(poller, "judge_items"), False)
check("replacing an existing name works", refused(judging, "judge_items"), False)
check("the replacement took", judging.judge_items, None)
check("a second load is guarded too", refused(load_poller("run_poller_again"), "judge_items"), True)

if failures:
    raise SystemExit(f"{len(failures)} check(s) failed")
print("all passed")
