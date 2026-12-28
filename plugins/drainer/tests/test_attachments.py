"""Tests for attachments as part of the captured email: provider_base.parse_attachments reading the helpers'
`Attachments:` header line, attachment_text / attachments_section turning saved files into readable text,
both email adapters' capture saving the files and appending that section to `<id>.email.md`, and the
outlook-graph triage text carrying the attachment line. run_node is stubbed (the stub "downloads" by
writing fixture files into --out-dir), so no network or credentials are needed.

Run directly:
    python plugins/drainer/tests/test_attachments.py
"""
import importlib.util
import os
import sys
import tempfile
import zipfile
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN_ROOT = os.path.abspath(os.path.join(HERE, ".."))
SCRIPTS = os.path.join(PLUGIN_ROOT, "skills", "drainer", "scripts")
PROVIDERS = os.path.join(PLUGIN_ROOT, "skills", "drainer", "providers")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

import provider_base  # noqa: E402

failures = []


def check(name, got, want):
    if got == want:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}\n         got:  {got!r}\n         want: {want!r}")
        failures.append(name)


DOCX = "ISC September 26 Invoice.docx (application/vnd.openxmlformats-officedocument.wordprocessingml.document)"
SHOW = (f"Subject: September Invoice\nFrom: Olive <olive@example.com>\nTo: Russ <russ@example.com>\n"
        f"Attachments: {DOCX} | logo.png (image/png)\n\n"
        "I just realised that I forgot to send you my invoice for September.")
PLAIN_SHOW = "Subject: Hi\nFrom: Bob <bob@x.com>\nTo: Russ <russ@example.com>\n\nAttachments: quoted.pdf (application/pdf)"


def write_docx(path, paragraphs):
    body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", f'<?xml version="1.0"?><w:document><w:body>{body}</w:body></w:document>')


def fake_download(out_dir):
    os.makedirs(out_dir, exist_ok=True)
    write_docx(os.path.join(out_dir, "ISC September 26 Invoice.docx"), ["Days worked for September", "Total &amp; due: 6"])
    with open(os.path.join(out_dir, "logo.png"), "wb") as f:
        f.write(b"\x89PNG\r\n")


def fake_image_download(out_dir):
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "image0.png"), "wb") as f:
        f.write(b"\x89PNG\r\n")


# --- parse_attachments --------------------------------------------------------------------------
print("parse_attachments")
check("names every file on the header line", provider_base.parse_attachments(SHOW), [DOCX, "logo.png (image/png)"])
check("an Attachments: line in the body is ignored", provider_base.parse_attachments(PLAIN_SHOW), [])
check("empty input -> empty", provider_base.parse_attachments(""), [])

# --- attachment_text / attachments_section -----------------------------------------------------
print("\nattachment_text / attachments_section")
with tempfile.TemporaryDirectory() as d:
    fake_download(d)
    docx_text = provider_base.attachment_text(os.path.join(d, "ISC September 26 Invoice.docx"))
    check("docx text is extracted paragraph by paragraph", docx_text.splitlines(),
          ["Days worked for September", "Total & due: 6"])
    check("an image has no extractable text", provider_base.attachment_text(os.path.join(d, "logo.png")), None)
    section = provider_base.attachments_section(d)
    check("section heads with ## Attachments", section.lstrip().startswith("## Attachments"), True)
    check("section carries the docx text", "Days worked for September" in section, True)
    check("section points at the saved image", f"Saved: {os.path.join(d, 'logo.png')}" in section, True)
check("no directory -> no section", provider_base.attachments_section(os.path.join(HERE, "no-such-dir")), "")

print("\nlinks behind a document's words")
with tempfile.TemporaryDirectory() as d:
    linked = os.path.join(d, "linked.docx")
    write_docx(linked, ["See the study"])
    with zipfile.ZipFile(linked, "a") as z:
        z.writestr("word/_rels/document.xml.rels",
                   '<Relationships><Relationship Id="r1" Type="x/hyperlink" Target="https://example.com/a?x=1&amp;y=2" '
                   'TargetMode="External"/><Relationship Id="r2" Type="x/styles" Target="styles.xml"/></Relationships>')
    check("docx external link is listed after its text", provider_base.attachment_text(linked),
          "See the study\n\nLinks in this file:\n- https://example.com/a?x=1&y=2")
    try:
        from pypdf import PdfWriter
        from pypdf.annotations import Link
        w = PdfWriter()
        w.add_blank_page(200, 200)
        w.add_annotation(0, Link(rect=(10, 10, 100, 40), url="https://example.com/source"))
        pdf = os.path.join(d, "linked.pdf")
        with open(pdf, "wb") as f:
            w.write(f)
        check("pdf link annotation is listed", provider_base.attachment_text(pdf),
              "Links in this file:\n- https://example.com/source")
    except ImportError:
        print("  skip pdf link test (pypdf not installed)")


# --- capture ------------------------------------------------------------------------------------
def _load_adapter(name):
    s = importlib.util.spec_from_file_location(f"{name}_adapter_att", os.path.join(PROVIDERS, f"{name}-adapter.py"))
    mod = importlib.util.module_from_spec(s)
    s.loader.exec_module(mod)
    return mod


def _stub_node(show_text, calls):
    def run(args, **kw):
        calls.append(args)
        out_dir = next((a.split("=", 1)[1] for a in args if a.startswith("--out-dir=")), None)
        if out_dir:
            (fake_image_download if "\nInline images:" in show_text else fake_download)(out_dir)
            return SimpleNamespace(returncode=0, stdout="Saved", stderr="")
        return SimpleNamespace(returncode=0, stdout=show_text, stderr="")
    return run


def _provider(name, script_attr, show_text, calls):
    mod = _load_adapter(name)
    mod.run_node = _stub_node(show_text, calls)
    p = mod.Provider.__new__(mod.Provider)
    setattr(p, script_attr, "helper.js")
    return p


def _capture(name, script_attr, show_text, item):
    calls = []
    p = _provider(name, script_attr, show_text, calls)
    with tempfile.TemporaryDirectory() as d:
        p.capture(item, "item-1", d)
        with open(os.path.join(d, "items", "item-1.email.md"), encoding="utf-8") as f:
            email_md = f.read()
    return email_md, calls


base_item = {"id": "<msg-1@x>", "uid": 7, "_bucket": "needs-you", "from": "Olive <olive@example.com>",
             "subject": "September Invoice", "received": "2026-10-27T15:00:00Z"}

for adapter, attr in (("outlook-graph", "mailjs"), ("gmail", "gmailjs")):
    print(f"\n{adapter} capture")
    email_md, calls = _capture(adapter, attr, SHOW, dict(base_item))
    check("downloads the attachments once", sum(any(a.startswith("--out-dir=") for a in c) for c in calls), 1)
    check("email.md carries the attachment section", "## Attachments" in email_md, True)
    check("email.md carries the invoice text", "Days worked for September" in email_md, True)
    check("the section follows the body", email_md.index("forgot to send") < email_md.index("## Attachments"), True)

    email_md, calls = _capture(adapter, attr, PLAIN_SHOW, dict(base_item))
    check("no attachments -> no download", any(any(a.startswith("--out-dir=") for a in c) for c in calls), False)
    check("no attachments -> no section", "## Attachments" in email_md, False)

# --- inline images ------------------------------------------------------------------------------
LOOK = "Look at the inline images: they are part of the message. Save them with `x`"
IMAGE_SHOW = ("Subject: Re: question\nFrom: Sam <sam@example.com>\nTo: Russ <russ@example.com>\n"
              f"Inline images: image0.png (image/png, 748 KB)\n{LOOK}\n\nYes.\n\n[image: image0.png]")

print("\ninline images")
check("names the inline images on the header line", provider_base.parse_inline_images(IMAGE_SHOW),
      ["image0.png (image/png, 748 KB)"])
check("they are not file attachments", provider_base.parse_attachments(IMAGE_SHOW), [])
check("an Inline images: line in the body is ignored",
      provider_base.parse_inline_images("Subject: Hi\n\nInline images: fake.png (image/png, 1 KB)"), [])
check("the look line leaves the header", "Look at the inline images" in provider_base.drop_look_line(IMAGE_SHOW), False)
check("the same words in a body stay", provider_base.drop_look_line(f"Subject: Hi\n\n{LOOK}"), f"Subject: Hi\n\n{LOOK}")

for adapter, attr in (("outlook-graph", "mailjs"), ("gmail", "gmailjs")):
    print(f"\n{adapter} capture with an inline image")
    email_md, calls = _capture(adapter, attr, IMAGE_SHOW, dict(base_item))
    check("saves the shown image", sum(any(a.startswith("--out-dir=") for a in c) for c in calls), 1)
    check("email.md names the inline image", "Inline images: image0.png" in email_md, True)
    check("email.md says to look at the saved image", "open the saved file and look at it" in email_md, True)
    check("email.md drops the command-line instruction", "Look at the inline images" in email_md, False)

with tempfile.TemporaryDirectory() as d:
    fake_download(d)
    section = provider_base.attachments_section(d, ["image0.png (image/png, 748 KB)"])
    check("an image that never saved is called out beside the files that did",
          "Saving these inline images failed: image0.png." in section and "### logo.png" in section, True)

# --- triage text --------------------------------------------------------------------------------
print("\noutlook-graph triage_text")
preview = "Hi Russ, I just realised that I forgot to send you my invoice for September."
graph = _provider("outlook-graph", "mailjs", SHOW, [])
check("file attachments head the preview", graph.triage_text({"id": "m1", "preview": preview}),
      f"Attachments: {DOCX} | logo.png (image/png)\n\n{preview}")
graph = _provider("outlook-graph", "mailjs", IMAGE_SHOW, [])
check("an inline image heads the preview of a message flagged as having no attachments",
      graph.triage_text({"id": "m2", "preview": "Yes.", "hasAttachments": False}),
      "Inline images: image0.png (image/png, 748 KB)\n\nYes.")
graph = _provider("outlook-graph", "mailjs", PLAIN_SHOW, [])
check("a message with neither is its preview alone", graph.triage_text({"id": "m3", "preview": preview}), preview)

print("\ngmail triage_text")
gmail = _provider("gmail", "gmailjs", IMAGE_SHOW, [])
text = gmail.triage_text({"id": "<m@x>", "uid": 3})
check("triage sees the inline image line", "Inline images: image0.png" in text, True)
check("triage does not see the command-line instruction", "Look at the inline images" in text, False)

print(f"\n{'FAILED: ' + ', '.join(failures) if failures else 'all checks passed'}")
sys.exit(1 if failures else 0)
