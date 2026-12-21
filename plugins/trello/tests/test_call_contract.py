"""Test for how a caller uses trello_utils: the signatures SKILL.md lists match the code, and a
write sends a None value as an empty string, which is how Trello clears a field.

Run directly: python plugins/trello/tests/test_call_contract.py
"""
import ast
import inspect
import io
import os
import re
import sys
import urllib.parse

sys.stdout.reconfigure(encoding="utf-8")

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_DIR = os.path.abspath(os.path.join(HERE, "..", "skills", "trello"))
sys.path.insert(0, os.path.join(SKILL_DIR, "scripts"))

import trello_utils  # noqa: E402

failures = []


def check(name, condition, detail=""):
    status = "PASS" if condition else "FAIL"
    print(f"  {status}: {name}" + (f" - {detail}" if detail and not condition else ""))
    if not condition:
        failures.append(name)


def documented(line):
    """(function name, [(param, default)]) for one signature line of SKILL.md."""
    args = ast.parse(f"def {line.split('#')[0].strip()}: pass").body[0]
    names = [a.arg for a in args.args.args]
    defaults = [ast.literal_eval(d) for d in args.args.defaults]
    empty = inspect.Parameter.empty
    return args.name, list(zip(names, [empty] * (len(names) - len(defaults)) + defaults))


print("SKILL.md signatures")
with open(os.path.join(SKILL_DIR, "SKILL.md"), encoding="utf-8") as f:
    text = f.read()
block = re.search(r"```python signatures\n(.*?)```", text, re.DOTALL).group(1)
listed = dict(documented(line.strip()) for line in block.splitlines() if line.strip())
for name, params in listed.items():
    real = [(p.name, p.default) for p in inspect.signature(getattr(trello_utils, name)).parameters.values()]
    if name == "trello_request":
        real = [p for p in real if p[0] != "upload"]  # add_attachment's internal argument
    check(name, params == real, f"documented {params}, code {real}")
imported = re.search(r"from trello_utils import \((.*?)\)", text, re.DOTALL).group(1)
imported = {n.strip() for n in imported.split(",") if n.strip()}
check("every imported function has a signature line", imported == set(listed), imported ^ set(listed))

print("writes")
sent = []


def fake_urlopen(req, timeout=None):
    sent.append(dict(urllib.parse.parse_qsl(req.data.decode(), keep_blank_values=True)))
    return io.BytesIO(b"{}")


trello_utils.urllib.request.urlopen = fake_urlopen
trello_utils.update_card("C1", {"start": None, "due": None, "idList": "L1"}, ("key", "token"))
check("None clears a field", sent[-1] == {"start": "", "due": "", "idList": "L1"}, sent[-1])
trello_utils.create_card("L1", {"title": "T", "description": None}, ("key", "token"))
check("a None description is sent empty", sent[-1]["desc"] == "", sent[-1])

print()
if failures:
    print(f"Verification FAILED - {len(failures)} errors")
    sys.exit(1)
print("Verification passed ✅")
