"""A send-confidence log the reaction tests can send from: a live model, and a record of kept reactions."""
import json
import os


def ship_model(sc):
    model = {"version": 3, "fitted_at": "2026-10-28T22:15:00-05:00", "binary_terms": [], "value_terms": [],
             "values": {}, "latent": {}, "intercept": [0.0], "beta": [[]]}
    os.makedirs(os.path.dirname(sc.model_path()), exist_ok=True)
    with open(sc.model_path(), "w", encoding="utf-8") as f:
        json.dump(model, f)


def keep_reactions(sc, channel, n):
    """Log `n` kept reactions on `channel`."""
    for i in range(n):
        scored = sc.stage_reaction("thumbsup", channel, {}, on=f"kept/{channel}/{i}", recipient="kept")
        sc.record_outcome(scored["draft_id"], sc.reaction_text("thumbsup", f"kept/{channel}/{i}"),
                          discarded=False, edit_nature=[], reason=None)
