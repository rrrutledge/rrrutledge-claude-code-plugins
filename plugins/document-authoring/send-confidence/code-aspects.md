# The aspects of uncertainty in a code change

Send-confidence scores a pull request as a code draft: how likely it is to draw a change request from Russell before he merges it.
This file describes the two aspects the judge rates on a scale for a PR, and closes with Kind, the label the judge assigns alongside them.
The scoring judge reads the whole file for every PR it rates.

Every aspect here describes the situation a change is in: what the ask left open and what the change touches.
Correctness belongs to the code and writing reviews, so rate each aspect as though the code were correct.

## Content latitude

How much of *what to change* the ask left for the session to decide.
Latitude grows with every choice the session made on its own: which files to touch, what behavior to add, a design it picked among several, a rule or prompt it wrote in Russell's name, and anything it added that the ask didn't call for.

A change that adds or edits shipped prose carries latitude in its wording, since Russell holds all shipped prose to his own voice, so it rates 3 or higher even when the ask named the change exactly.

The scale:

- 1 - Russell dictated the change line by line.
- 2 - the change and its place are explicit; only the code is open.
- 3 - the intent is clear, but some of the design or wording had to be chosen.
- 4 - a goal with several plausible designs, or the PR decides something Russell hasn't decided.
- 5 - open-ended: the ask names a goal with no change in mind.

## Stakes

How much harm merging a wrong change does before anyone notices.
High stakes make Russell read a PR closely whatever the reviews found.
Stakes come from what the change touches, whatever its size.

The signals of stakes:

- code that runs on every command or every session;
- anything that sends, posts, pays, merges, or deletes on Russell's behalf;
- a permission or safety check, where a mistake lets an unsafe action through;
- data that can't be rebuilt;
- a change to how an automated system decides on its own.

The scale:

- 1 - a comment, a typo, or a test-only change.
- 2 - a narrow change to a tool Russell runs by hand, where a mistake shows at once.
- 3 - one signal present in a mild form.
- 4 - one signal clearly present.
- 5 - several signals together, or one in its sharpest form.

## Kind

The type of change the PR is, labelled from the diff and the ask.
Pick the one label that fits the PR's main purpose:

- fix - corrects behavior that was wrong.
- feature - adds behavior that wasn't there.
- rule-lesson - adds or sharpens a rule, check, or prompt in response to a correction Russell made.
- prose - changes documentation or skill text with no behavior change.
- config - changes settings, versions, permissions, or other configuration.
