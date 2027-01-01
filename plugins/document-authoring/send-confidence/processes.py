"""Which regular process a written draft belongs to, and how each process's drafts have fared.

The outcome sweep calls `label_missing`, which has Haiku name the process of every draft that counts and has
no label under the current PROCESSES, so a new or reworded process relabels the past too. `records` turns the
labels into track records.

Each record covers a group (a process, the one-offs, or the short drafts of either) and only says when that
group is ready for Russell to decide whether its drafts go out without him: nothing here sends. Turning a group
on means giving `send_confidence.release` a way to send a written message and having it pass the draft on the
group's record here. A `send_confidence_model.RECORDS` row can't judge it, since that also counts drafts
rewritten after Russell's feedback and drafts he approved in the chat, which say nothing about an unseen send.
"""

import datetime
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor, as_completed

import send_confidence as sc
import send_confidence_model as scm

# The regular processes: name -> what belongs to it. A new one is a row here.
PROCESSES = {
    "job search": "Russell's search for his own next job: applying, asking for a referral or an introduction to "
                  "someone at an employer, recruiter and interview logistics, and thanking or updating the people "
                  "who help with it.",
    "introductions": "Asking someone to introduce Russell to a person at another organization for InnerSource "
                     "Commons; following up on that ask; "
                     "answering whoever offered, made, or declined the introduction; and the first message to the "
                     "person introduced.",
    "sponsorship": "Inviting an organization to sponsor InnerSource Commons or take part in its studies, and "
                   "carrying that forward with the organization's own people: follow-ups, materials, terms, "
                   "thanks, purchase orders, and payment. Work on a study or a budget with colleagues, "
                   "researchers, lawyers, or designers is not part of it.",
    "shared logins": "Arranging or announcing a change to a login that InnerSource Commons people share for a "
                     "vendor account: its password, its login email, or who has access. One person's own "
                     "account or mailing-list address is not part of it.",
    "hiring": "Handling people who applied for a role at InnerSource Commons, with the applicant or with the "
              "people reviewing them.",
}
ONE_OFF = "one-off"

LABEL_SYSTEM = f"""You sort a message Russell is about to send by the regular process it belongs to.
A regular process is work he runs again and again in the same shape.

The processes:
{chr(10).join(f"- {name}: {what}" for name, what in PROCESSES.items())}

A message belongs to a process when it carries out one of the steps described there, with the people described \
there. Sharing a topic, a project, or a person with a process is not enough.
Answer "{ONE_OFF}" for everything else.
When two fit, pick the one whose goal the message serves.

Respond with ONLY this JSON, no other text:
{{"process": "{"|".join([*PROCESSES, ONE_OFF])}"}}"""
# Stored with each label, so a label made from another list is made again.
LIST_SHA = hashlib.sha256(LABEL_SYSTEM.encode("utf-8")).hexdigest()[:12]
# The model thinks before it answers, and a smaller cap cuts some replies off before the label.
LABEL_MAX_TOKENS = 2048
LABEL_WORKERS = 16

# Past this length the share of drafts that go out near as-is drops sharply, well before the fitted model's
# `short` flag (60 words) ends.
SHORT_WORDS = 40
# A record counts its newest drafts alone, so misses from before a process improved stop holding it back.
RECORD_WINDOW = 50


def counted(drafts):
    """The scored rows of `drafts` (a `send_confidence.fold_drafts` result) a record counts, oldest first, each
    with its draft's "y". A message that goes out without Russell goes out as first written and unseen, so a row
    counts when it is a written draft with a target, left him no slot to fill, replaces no draft he turned down
    or gave feedback on in its session, and is known not to have been shown to him in the chat and approved there
    before it was staged. A direct send is one he approved in the chat. A body counts once."""
    rows = sorted(({**d["scored"], "outcome": d["outcome"]} for d in drafts.values()
                   if d["scored"] and d["scored"].get("attributes")
                   and d["scored"].get("message_type") != sc.REACTION), key=lambda r: r["ts"])
    out, turned_down = [], []
    for row in rows:
        y, outcome = scm.target(row["outcome"]), row["outcome"] or {}
        replaced = [e for e in turned_down if row.get("session_id") and e.get("session_id") == row["session_id"]
                    and scm.same_conversation(e, row.get("thread_ref"), row.get("recipient"))]
        rewrite = bool(replaced)
        sent = outcome.get("edit_distance") is not None
        if sent:  # the conversation's next draft is a new message
            turned_down = [e for e in turned_down if e not in replaced]
        # A draft with a slot left to fill is logged `unscored` when he turns it down, so it has no target.
        elif y == 0 or outcome.get("disposition") == "unscored" and not outcome.get("moot"):
            turned_down.append(row)
        unseen = row["attributes"].get("approval") in (0, 1) and row.get("stage_kind") != "send"
        if y is not None and not rewrite and unseen and not sc.left_a_slot(row):
            out.append({**row, "y": y})
    return scm.one_per_body(out)


def _ask(row):
    """What Russell had asked for when the draft was scored, or "" when its transcript is gone."""
    paths = sc.session_transcripts(row["session_id"]) if row.get("session_id") else []
    asks = (sc.transcript_context(path, before=sc._parse_ts(row["ts"]))["ask"] for path in paths)
    return next(filter(None, asks), "")


def label(row, api_key):
    """(the process `row`'s draft belongs to or ONE_OFF, None), or (None, the error). Never raises, so one draft
    can't stop the others or the sweep."""
    try:
        user = json.dumps({"channel": row.get("channel"), "recipient": row.get("recipient"), "ask": _ask(row),
                           "draft": sc._read_draft_text(row["draft_id"])})
        parsed, error = sc._call_model(LABEL_SYSTEM, user, api_key, LABEL_MAX_TOKENS, timeout=60)
    except Exception as e:
        return None, f"{type(e).__name__}: {e}"
    if error:
        return None, error
    name = parsed.get("process")
    return (name, None) if name in [*PROCESSES, ONE_OFF] else (None, f"unknown process {name!r}")


def label_missing():
    """Label every counted draft with no label under the current list, as a `measured` event logged as soon as
    its call returns, so a run that is stopped keeps what it has. Returns (how many were labeled, [the error of
    each that wasn't]); a failed one is tried again on the next run."""
    todo = [r for r in counted(sc.fold_drafts()) if r["attributes"].get("process_list") != LIST_SHA]
    api_key = sc._anthropic_api_key()
    errors = []
    with ThreadPoolExecutor(max_workers=LABEL_WORKERS) as pool:
        futures = {pool.submit(label, row, api_key): row for row in todo}
        for future in as_completed(futures):
            row, (name, error) = futures[future], future.result()
            if error:
                errors.append(error)
                continue
            sc._append_event({"event": "measured", "draft_id": row["draft_id"],
                              "ts": datetime.datetime.now().astimezone().isoformat(),
                              "attributes": {"process": name, "process_list": LIST_SHA}})
    return len(todo) - len(errors), errors


def records(drafts):
    """One record per process, one for the one-offs, and one for the short drafts of each, over the newest
    RECORD_WINDOW drafts `counted` keeps that are labeled under the current list: {"name", "kept", "missed",
    "floor", "support", "ready"}. `ready` is the auto-send test reactions take (`send_confidence_model.verdict`)."""
    groups = {f"{name}{part}": [] for name in [*PROCESSES, ONE_OFF] for part in ("", ", short")}
    for row in counted(drafts):
        attrs = row["attributes"]
        if attrs.get("process_list") != LIST_SHA:
            continue
        groups[attrs["process"]].append(row["y"])
        if attrs["word_count"] <= SHORT_WORDS:
            groups[f"{attrs['process']}, short"].append(row["y"])
    out = []
    for name, ys in groups.items():
        newest = ys[-RECORD_WINDOW:]
        kept, missed = sum(newest), len(newest) - sum(newest)
        verdict = scm.verdict(scm.rate_draws(kept, missed), len(newest))
        out.append({"name": name, "kept": kept, "missed": missed, "floor": verdict["floor"],
                    "support": verdict["support"], "ready": verdict["auto_send"]})
    return out
