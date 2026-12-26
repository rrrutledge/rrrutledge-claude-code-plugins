"""Coverage check for the message-rules folder against a reference rubric.

Usage: python docs/message-rules-split/coverage.py <reference SKILL.md> [--map out.csv]

Extracts every bold-led rule from the reference rubric, finds the file of the
message-rules folder (core SKILL.md or a situations/ file) that defines it, and prints:
- every rule that no file in the folder defines;
- every pointer, in any split file, to a rule defined in a situation file other than
  the pointing file itself, where the pointing line doesn't name that situation file.
A pointer is a bold span or a quoted phrase matching the start of a rule name.
Exit code 1 when either list is non-empty.
"""

import csv
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
SKILL = HERE.parent.parent / "plugins/document-authoring/skills/message-rules"
BOLD = re.compile(r"\*\*(.+?)\*\*")
RENAMES = [
    ('"keep asks open and tentative" rule above', '"keep asks open and tentative" rule in the core'),
]
UNDER = re.compile(r"^- Under \*\*.+?\*\*(?: \(`[\w-]+\.md`\))?: ")
QUOTE = re.compile(r"[\"“]([^\"”]{12,}?)[\"”]")


def norm(s):
    s = s.replace("—", "-").replace("–", "-").replace("`", "")
    s = re.sub(r"\s+", " ", s).strip().strip(" .:;,-").lower()
    return s


def rule_heads(text):
    heads = []
    for line in text.split("\n"):
        line = UNDER.sub("", line)
        m = re.match(r"\s*(?:- )?\*\*(.+?)\*\*", line)
        if m:
            heads.append(norm(m.group(1)))
    return heads


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    original = pathlib.Path(sys.argv[1]).read_text(encoding="utf-8")
    files = {"SKILL.md": (SKILL / "SKILL.md").read_text(encoding="utf-8")}
    for p in sorted((SKILL / "situations").glob("*.md")):
        files[f"situations/{p.name}"] = p.read_text(encoding="utf-8")
    defined = {name: set(rule_heads(text)) for name, text in files.items()}

    rows, lost = [], []
    for head in dict.fromkeys(rule_heads(original)):
        target = head
        for old, new in RENAMES:
            target = target.replace(old, new)
        homes = [n for n, hs in defined.items() if target in hs]
        rows.append((head, ";".join(homes)))
        if not homes:
            lost.append(head)

    owner = {}
    for name, hs in defined.items():
        for h in hs:
            owner.setdefault(h, set()).add(name)

    def find_owner(ref):
        r = norm(ref)
        if len(r) < 8:
            return set()
        hits = set()
        for h, names in owner.items():
            if h == r or (len(r) >= 15 and h.startswith(r)):
                hits |= names
        return hits

    stale = []
    for name, text in files.items():
        for ln, line in enumerate(text.split("\n"), 1):
            lead = re.match(r"\s*(?:- )?\*\*(.+?)\*\*", line)
            refs = BOLD.findall(line) + QUOTE.findall(line)
            if lead:
                refs = refs[1:] if refs and refs[0] == lead.group(1) else refs
            for ref in refs:
                homes = find_owner(ref)
                if not homes or name in homes or "SKILL.md" in homes:
                    continue
                if not any(pathlib.Path(h).name in line for h in homes):
                    stale.append(f"{name}:{ln}: '{ref[:60]}' lives in {', '.join(sorted(homes))}")

    if "--map" in sys.argv:
        out = pathlib.Path(sys.argv[sys.argv.index("--map") + 1])
        with out.open("w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["rule (bold lead-in, normalized)", "destination"])
            w.writerows(rows)

    alltext = "\n".join(files.values())
    edited = [
        t.strip() for t in original.split("\n")
        if t.strip() and not t.startswith("#") and t.strip() != "---"
        and t.strip().removeprefix("- ") not in alltext
    ]
    print(f"{len(edited)} original lines not carried verbatim (each is a deliberate pointer or split edit):")
    for t in edited:
        print(f"EDITED: {t[:110]}")
    print(f"{len(rows)} rules, {len(lost)} with no home, {len(stale)} stale pointers")
    for h in lost:
        print(f"LOST: {h[:100]}")
    for s in stale:
        print(f"STALE: {s}")
    sys.exit(1 if lost or stale else 0)


main()
