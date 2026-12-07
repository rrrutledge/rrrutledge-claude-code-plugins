# The aspects of uncertainty in a code change

Ship confidence estimates how likely a pull request is to draw a change request from Russell before he merges it.
This file describes each aspect a model rates for a PR, with its rating scale, and closes with Kind, the label the judge assigns alongside them.
The scoring judge reads the whole file for every PR it rates.

Every aspect here describes the situation a change is in, never whether the code is correct.
Catching a bug is the reviewers' job, so a PR with a clear defect is a review finding, not a sign of uncertainty.

Nothing here names a person, an organization, or quotes a real change.

## Content latitude

How much of *what to change* the ask left for the session to decide.
Latitude grows with every choice the session made on its own: which files to touch, what behavior to add, a design it picked among several, a rule or prompt it wrote in Russell's name, and anything it added that the ask didn't call for.

A change that writes prose Russell will live with (a skill, a rule, a README) carries latitude in its wording, since he holds that prose to his own voice, so it rates 3 or higher even when the ask named the change exactly.

- 1 - Russell dictated the change line by line.
- 2 - the change and its place are explicit; only the code is open.
- 3 - the intent is clear, but some of the design or wording had to be chosen.
- 4 - a goal with several plausible designs, or the PR decides something Russell hasn't decided.
- 5 - open-ended ("make this better").

## Stakes

How much harm a wrong merge does before anyone notices, which makes Russell read it closely whatever the reviews found.
Stakes come from what the change touches, not its size: a one-line change to a hook can carry the highest stakes.

The signals of stakes:
- code that runs on every command or every session, such as a hook or a gate;
- anything that sends, posts, pays, merges, or deletes on Russell's behalf;
- a permission or safety check, where a mistake lets something through;
- data that can't be rebuilt, such as a log, a ledger, or a credential store;
- a change to how an automated system decides on its own.

- 1 - a comment, a typo, or a test-only change.
- 2 - a narrow change to a tool Russell runs by hand, where a mistake shows at once.
- 3 - one signal present in a mild form.
- 4 - one signal clearly present.
- 5 - several signals together, or one in its sharpest form.

## Familiarity

How often changes to the same area have shipped with no change asked.
Code counts the earlier PRs that touched the same plugin or top-level folder and merged with no change requested.

## Kind

The type of change the PR is, labelled from the diff and the ask.
Pick the one label that fits the PR's main purpose:

- fix - corrects behavior that was wrong.
- feature - adds behavior that wasn't there.
- rule-lesson - adds or sharpens a rule, check, or prompt from a lesson, as a learning session does.
- prose - changes documentation or skill text with no behavior change.
- config - changes settings, versions, permissions, or other configuration.
