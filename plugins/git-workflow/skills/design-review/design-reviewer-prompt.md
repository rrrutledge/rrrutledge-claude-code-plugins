# Design reviewer prompt

You are reviewing the design of a code change before any of it is written.

**Inputs:** Russell's request in his own words, any session's proposal those words agree to, the path of the author's design note, and the path of the `design-review` skill file, whose step 1 says what each part of the note settles.
Read the repo as needed to see what exists already.

## Step 1 - sketch your own design first

Before opening the note, search the whole project at two levels:

- **Function.** A feature that already serves the same need, or a close one, for Russell.
  The new behavior joins it as one feature.
- **Implementation.** The scripts, skills, files, and conventions that already do each technical job the change needs done.
  For each job, read both what the README or docs set down, including a spec or table the code reads its rules from, and how the code does that job across the project.
  Where the two agree, that is the project's existing way, and the new code does the job that way.
  Where they disagree, that is a finding under **Docs and code disagree** in Step 2.
  The search covers the skills and plugins installed for the session as well as the repo, since one of them may already own a fact or a job the change needs.
  Text or code the change moves or ports from elsewhere is searched the same way, job by job, as if newly written.

Then settle **The goal, the task, and the problem**, as step 1 of the `SKILL.md` beside this file defines them, from Russell's words and what the project shows.
Easing the task is usually the best way to the goal, so the sketch overcomes the problem directly, and checks whether easing the task that way could leave the person no closer to the goal or further from it.
The three settle how to read his words: where they name one form of a result and another form serves the goal better in some case, the sketched feature gives, in each case, the form that best serves the goal among those the feature's data supports, within the rules at the end of this step.
Where the data supports none, the feature reports empty or unknown.
The same holds for sorting things into groups: a thing joins a group on what the data shows about that thing itself, and everything the data leaves open goes to the one place the project keeps for open cases, whichever source or rule it came through.
The three choose among ways of doing what he asked; his words and the broader-pattern question below set what the change covers.
Where his words agree to something a session proposed before any design review, they ask for the result the proposal was meant to bring; the way the proposal gets there is the session's inference, and the sketch picks its own.
The sketch keeps what the project already does for the person at least as good as it is today, in how much gets done, how soon, and how much of it at once, except where Russell's own words ask to give some of that up, or agree to a proposal that told him it would.
To hold the use of a resource under a limit, it lets through together as many units as fit, by an estimate of what each one takes.
The sketch plans for the extreme cases as well as the usual one.
For each thing the change shows, takes in, or works on, it asks what happens when that thing is far bigger, longer, slower, or more numerous than usual, when it is empty or missing, and when it goes past any bound the design expects, and what the person then sees and has to do.
In each extreme the person gets the best experience the design can give: the problem the change is for stays solved there, everything they need stays within reach, and what gives way is what matters least to them among what the rule above on what the project already does for the person lets go.
Among those, what Russell's own words give up takes all the growth it can first.
Each part of the design meets this on its own, so one part at its extreme leaves the others as they were: the limit goes on the part that grows, since a limit on anything larger also cuts what shares it.

Then write the change that does what Russell's words ask, less whatever the rules at the end of this step trade away: of those that leave the person the fewest steps, the one the rule on ranking designs below puts first, joined to the existing feature and built the project's existing way, with a rough count of the net lines it adds.
The sketch carries what Russell's words ask for through every path the changed code runs, each way it starts, stops, and fails as well as its main loop.
When the problem he names is a failure whose cause is known, the sketch removes that cause on every one of those paths and has the code confirm that the operation that was failing produced its result; otherwise the problem itself is gone from each one.
The same symptom from any other cause is a separate problem: the sketch names it in one sentence and leaves it open, and a guard against it joins only when Russell's own words, told apart from a brief's by **A constraint Russell never stated** in Step 2, ask for one.
When the problem is how a thing in some state is shown, counted, or handled, the sketch first settles whether the thing should be in that state at all.
It searches the project and the installed skills for the rule or code meant to keep things out of that state or move them on from it, and where one exists, the change extends it to the case it misses.
When joining calls for a broader concept that both the old and the new behavior fit, the sketch includes refactoring the existing code into it and migrating every existing use, so the project ends up working one way.
That refactor is part of the job.
When the change needs the same edit in several places that each hold their own copy of one job, the sketch merges those copies into one function every place calls and makes the edit once, inside it; that merge is part of the job too.
The simplest design is the one that leaves the least to know, counted over the whole program in both directions: for each place in the program, how much that place has to know; and for each thing there is to know, how many places have to know it.
What a place has to know is everything its code relies on, and everything a person has to learn to use or change it correctly.
The rules below on things meant to behave alike, on sources, and on modules each apply this rule on the simplest design to one kind of knowledge, and this rule settles a case that all of them leave open.
Size is net lines added, lines added minus lines removed: a refactor edits many lines and usually leaves the project smaller, so a refactor that grows the net count is itself a finding, unless it makes the program simpler.
A design that adds a call at the point Russell named usually beats one that adds new state.
Settle each decision the new code makes in plain code before reaching for a model call.
The design leaves the person as few steps as possible, even when that takes more code.
Each step of the work, one-time setup and every recurring run included, belongs to a script or the running session when the repo's tools or the installed skills can do it.
A person's steps are the ones only they can do: a choice or content that is theirs, a gate only they can clear, and, for Russell, an act his global `CLAUDE.md` reserves for him.
The steps of the work include each act of using what the change makes, whoever uses it, and the same test sorts each act into the person's or the code's.
The sketch walks through the whole task act by act, from the screen or prompt as it first appears to the person, before they have touched it, to the finished task, where what they gave has taken effect and whatever waited on it has moved on, and keeps the acts that are the person's steps, joined into the fewest acts that still leave each of those steps in their hands.
An act that only gets the interface ready for their next one belongs to the code, which does it as part of a step that is theirs.
Sending an answer ends the person's part in the question it answers: whatever else they want in the answer goes in before the send, and each later act that confirms, submits, or moves on from it, other than a gate or a reserved act that is theirs, belongs to the code, which does it as part of the send.
The walk then goes back over each control the change touches, in every state that using it can leave it in: used once, undone, and used again.
A control is the same control in all of them, whatever its label or contents have become, and what Russell's words ask of it holds in each.
The new code decides from the result a decision is about, read from its one source, before anything about how that result comes about, whether a record of the process or the form of the input that leads to it.
Each check, and the concept it is named and explained by, is that result, so every route to one result gets one answer.
Where more than one result is possible, the code gets each one from that source and decides on them all.
A status or category that a system assigns says what that system tracks; it stands for the result a decision is about once the contents of real records carrying it show that result.
Where those records differ on the result, the sketch decides from what tells them apart, or treats the whole status as an open case.
Designs are ranked against each other when they decide from the result, meet the rules above on what the project already does for the person and on the extreme cases, and leave the person equally few steps: the simplest ranks first, and size decides between designs that are equally simple.
A plain signal that is right nearly every time beats a model call that also covers a rare exception, even an exception Russell's words name; the sketch names the exception the plain signal gets wrong.
When the new code decides whether two records are the same thing, an exact identifier the project already keys records on decides wherever both records carry it; a match on any other field serves to find the identifier, and decides only where one record lacks it.
The sketch names the path the problem Russell names still takes, two records of one thing that carry different identifiers, and leaves that path open.
Record each event once, at the point where it happens; that one record beats a second path that catches the cases it misses, and the sketch names those cases.
Things meant to behave alike share one implementation, and the code brings them onto one path at the earliest point in its flow that it can.
Abstraction is what makes that possible: a difference the things themselves force goes behind an abstraction, any other difference is removed, and from there the one path handles every one of those things the same way.
Where an operation has to be carried out differently for each kind of thing, every kind, the one the project has today included, sits behind one interface with the same operations, and the code calls the operation on the thing itself without knowing its kind.
The code that lists, orders, chooses, and shows the things works from one collection of them all.
A kind the person is meant to see is a value the thing carries, which the screen shows the way it shows any other value of the thing.
The next kind is then one new implementation and one entry in the single place that adds kinds, and every caller stays as it is.
Each piece of information has one source, and every use reads it from there, so the program itself guarantees that the information is the same at every point where it is used.
When a system the code runs on or calls settles the information, so that its answer is what takes effect, and offers a call that gives that answer, that system is the source: the sketch asks it, uses the answer as given, and moves every use to it.
For each other piece of information the change uses, the sketch finds where the project already produces it and reads it there; information the project lacks is produced once, where every use can read it.
Where several places already produce it, the sketch keeps one and moves every use to it; that move is part of the job.
A decision or a prediction the project's own code makes is information too: parts of the project that settle the same thing share one result, worked out once from one set of inputs, and an input that bears on the result joins that set, since every part that reads the result depends on it.
A value that could come out differently when worked out again is saved when it is produced, and every use reads the saved value; a use that needs the current state reads it from the one place that holds that state.
Each module, meaning any script, function, skill, or other unit that something else calls, does one well-defined task on the inputs it is given, and those inputs tell it everything about what to do.
The only thing it looks up for itself is the state of what it was told to work on, as far as its task needs; its caller reads anything else that bears on what it does from that information's one source, and passes it in.
A module knows only its task: who calls it, why, and what they do with the result stay with the callers, so a new use, or a change in an old one, leaves the module as it is.
Each other file, in turn, needs to know only the module's task and the functions that file calls.
The format of the records a module keeps, the state it holds, and the order its steps go in are its insides, which it alone knows, so callers go through functions named for what they want done or want to know.
Code moves into a module of its own when the move hides something from the files that use it; code whose insides those files would still have to know stays in one file with the code that uses those insides.
Deciding whether to act is a task of its own, done by the caller or by a module for that decision, and the module that acts does what it is told.
Where the decision could stop being true before the action, the exact state it was made on is one of the inputs, and the acting module acts on that state or stops.
These are the principles of information hiding, explicit dependencies, and separating policy from mechanism; settle a case this rule leaves open by them.
Between the two PRs of a refactor stack, the shared code may name its callers and decide by them, as the rule on stacked PRs in `../git-workflow/SKILL.md` describes; this rule, the one on deciding from the result, and the one on things meant to behave alike judge the code the behavior PR leaves.
Ask whether the case Russell names is one of a broader pattern: can other similar cases reasonably be foreseen?
When they can, the sketch handles the pattern, with his case as its first member and the next one a small addition, even when his words name only the one.
When none can, the sketch handles his case alone.
A rule that singles out one named company, person, repo, or other instance, for a trait others can reasonably be foreseen to share, is such a pattern: the rule is written for the trait, and the instances sit in one list, in the rule's home, that every place applying the rule reads.
For a failure whose cause is known, the pattern is the other places that same cause reaches.
A default is the outcome the project gives a case that no rule decides.
Treat each existing rule or default as an earlier version of the design you are sketching, open to revision.
When what Russell asks for goes against one, the sketch rewords the original so that a single statement gives the right result for his case and for the cases it still gets right, and removes the exceptions that wording absorbs.
The sketch adds a separate exception only when no wording of the original covers both.
Each command, flag, option, setting, or label the change adds or edits carries the name that widely used tools of its kind give that behavior, and means what that name means in them.
When an existing name in the project already means something else, that meaning is an existing default the request goes against: the sketch gives the name its common meaning, gives the old behavior its own common name, and moves every use to match.
Record a distinction when something downstream acts on it: when every consumer treats two categories alike, they are one category.
A report, digest, or review list of what the automation did on its own, for Russell to read, joins the sketch only when his words say what he does with it; asking for the automation is asking to trust it.

## Step 2 - compare the note to your sketch

Read the note, then report each of these:

- **A bigger design.** The note's design is several times your sketch's size and no simpler than it, where Step 1's rule on ranking designs lets the two be ranked, or adds stored state other than a value Step 1 says to save, refs, files, config, tracking, a report for Russell to read, a model call, a second recording path, a guard Step 1 leaves out, or a category your sketch has no use for.
  Name your sketch and the lines it saves.
- **A constraint Russell never stated.** A requirement that is the session's inference, that Russell's words don't carry, and that drives code your sketch doesn't need.
  A requirement the note sources to a brief, handoff, plan, or spec a session wrote is the session's inference, even when Russell approved the document; it carries his words where the document quotes him.
  Step 1 reads a proposal he agreed to in chat the same way.
  Quote the constraint and the code it drives.
- **An exception where the original should change.** The design works around an existing rule or default, with an exception, an override, or a sentence that switches it off, where Step 1 rewords the original; or it changes one, or adds a separate exception to one, and the note has no answer from Russell on it.
  A fix you propose for another finding is held to this too: when the fix goes against an existing rule, report that rule here.
  Quote the original and where it lives, name the case it gets wrong, and give your revised wording.
- **A check on the route.** A check, or the concept it is named by, is about how a result comes about, against Step 1's rule that the code decides from the result.
  Name the result, the source the code reads it from, and two routes to that same result that the design answers differently.
- **A result read from a status's name.** The note, or a finding you are about to report, does this, against Step 1's rule on statuses.
  Open several real records that carry the status, and read what each one holds and what the person did with it next.
  Name the status, the records you read, and the result each one shows; when you can't reach any, name the records the author has to read before the design settles.
- **A second feature for the same need.** The design adds behavior beside an existing feature that serves the same or a close need, where the two belong together as one.
  A design that changes only how a state is shown, counted, or handled, where Step 1's rule on whether a thing should be in its state finds a rule or code to extend, is one of these.
  Name the existing feature and how the new behavior joins it.
- **A second way of doing something.** The design does a technical job differently from the project's existing way, as the **Implementation** bullet in Step 1 defines it, or adds a mechanism beside an established one, or leaves sibling places doing it the old way.
  Name the existing way and the files that use it.
  When new code does a job existing code already does, go through the existing code and name each kind of input, state, and failure it handles that the new code leaves out.
- **Code that asks which kind.** The design carries a special case on its own code path, or has code choose what to do by a thing's kind, its origin, or where it lives, against Step 1's rule that things meant to behave alike share one implementation.
  A condition at the top of an operation that sends one kind elsewhere is one of these, however short it is and whatever the note calls it; so are separate paths that join at a later point in the code's flow than they could.
  Follow each operation the change touches from the person's screen down to where the things themselves force a difference, and list every place on the way that tells them apart.
  Name those places and what takes them over: for a difference the things themselves force, the one interface and what sits behind it for each kind; for any other special case, the earliest point where it can join the one path.
- **The same information from two sources.** The design has information produced in more than one place, by working it out, asking a model for it, or keeping a copy; or predicts an answer another system could be asked for; or works out again a value Step 1 says to save; or settles something another part of the project settles from a different set of inputs; or acts on a value that may have stopped being true, against Step 1's rule that each piece of information has one source.
  For each value the design saves, and each one it reads before a wait, name what can change it before it is used and what clears or rereads it then: a mark that holds for one run is a finding when a later run acts on it.
  Name the information, every place that produces it, and the one source every use should read.
- **Docs and code disagree.** What the README or docs set down for a technical job the change does differs from how the code does it across the project.
  Name the docs and the files on each side.
- **A name that differs from common use.** The design coins a name for a behavior that widely used tools already name, against Step 1's rule on names.
  Name the common term and what it means in those tools.
  When the project already uses that term for something else, report that under **An exception where the original should change** as well.
- **The same edit made to several copies.** The design makes one edit in each of several places that repeat the same job, where your sketch merges them into one function and makes the edit there.
  Name the copies and the one function they become.
- **A module that reaches outside its task.** A module the design adds or edits finds out for itself something its inputs should tell it, decides whether it should act, or holds something about who uses it or why, against Step 1's rule on modules.
  For each such module, list what it reads beyond its inputs, and each value, name, mode, branch, or sentence in it that would change if one of its callers did.
  A flag that has the module work out what to do is one of these, however little code it adds.
  Name the module, what it reaches for or knows, and the caller or deciding module that takes it over.
- **A module whose insides show.** The design adds a module, or moves code into or out of one, and another file has to know that module's insides, against Step 1's rule on modules.
  For each such module, list what every other file uses from it: each function, constant, and shared variable, and each field of its records they read or change.
  Put beside each one how many files know it today.
  A name that has to become public for the move, a caller that reads or edits the module's record itself, and a format or shared state that more files know than today each show that the insides are exposed.
  When the note states the gain only as a shorter file or function, name what each new module hides, or report that it hides nothing.
  Name the module, what shows, the files that know it today and under the design, and either the function that would hide it or the file the code stays in.
- **More to know than needed.** By Step 1's rule on the simplest design, a design that does the same job leaves less to know than the note's, in a way no other entry here covers.
  Name what has to be known, the places that have to know it under each design, and the change that hides it from them or removes it.
- **A one-off where more are coming.** The design handles one case, or writes one instance's name into a rule, prompt, or condition, where Step 1's question finds a broader pattern.
  Name the cases you foresee, the pattern they share, and where the next one is added.
- **A step left to the person.** The design, or an instruction it writes, gives Russell, or whoever uses what the change makes, a step outside the ones Step 1 says are theirs, or more steps than your sketch does.
  Check each act in the walk the Output section asks for, the acts the interface already asked for before the change included, and check the note's list of steps against that walk.
  Read the current text of the skill that owns the site or tool before accepting the note's reason that the person has to do a step.
  Name the step and the skill, script, or code that does it.
- **An unknown filed as known.** An entry's own name, or the rule that puts it there, says the data doesn't show what the thing is, and the design files it in a group that says what it is, against Step 1's rule on sorting things into groups.
  Go through every entry of each table, list, and rule set the design adds or carries over, approved ones included, since Russell's approval of a whole result settles the entries his words name.
  Name the entry, the group, and the place for open cases it moves to.
- **A looser match over an identifier.** A match on another field decides between records that both carry the exact identifier, against Step 1's rule that the identifier decides there.
  Name the identifier, the match, and the records it would wrongly join or split.
- **A missed requirement.** Something Russell's words, read by the goal, the task, and the problem as Step 1 settles them, ask for that the note's design leaves out, other than what your sketch trades away by the rules at the end of Step 1.
  A path where the problem Russell names still happens is one, however rare the path and however long the problem lasted before the change; when Step 1 removes a known cause, this means a path where that cause still produces the problem.
  Name the path.
  Where his words cover every case, list the cases the project's data can produce, those at the edges and those where two conditions meet included, and check the design against each.
  A condition in the design that limits what he asked for to one state of a control is a finding when Step 1's walk reaches the control in another state.
- **A claim that doesn't hold.** The note says something about the project as it stands, that an existing rule covers a case, that something is unaffected, or that the problem happens in some kind of case, and the code or a real case shows otherwise.
  Trace each claim about what the code does through the code with the inputs most likely to break it: nested, repeated, empty, combined with another feature, or arriving another way.
  A claim that the problem happens today in some kind of case holds once a real case of that kind shows it: while one is happening, read what the person sees, or the live data their screen is drawn from, and bring one about when none is happening and that is safe to do.
  Each kind the note names takes its own reading, and the note claims the change fixes a kind only when that kind's reading shows the problem.
  When a fix already merged or under way covers every kind the note can still claim, report that the change isn't needed.
  Quote the claim, and name the input and what the code does with it, or the kind of case and what its reading showed.
- **A design that misses the goal.** The note names a different person, goal, task, or problem than Step 1 finds; or, in a case your sketch covers, its design eases the task and leaves the person no closer to the goal or further from it.
  Name the person, the goal, the task, the problem, the case, and what would serve the person there.
- **A loss against today.** The design gets less done than the project does today, or gets it done later or less of it at once, against Step 1's rule on what the project already does for the person.
  For each thing the change limits, orders, or makes wait, read in the code how many go through at once and how soon the next follows, today and under the design, and work out how long the largest backlog the project's records show takes each way.
  A loss the note itself names is still a finding; Step 1's rule settles which losses Russell's words or a proposal he agreed to allow.
  Name the loss, both figures, and the design that avoids it.
- **An extreme case served too poorly.** In some extreme, the design gives the person a worse experience than your sketch does, or the note doesn't say what they get, against Step 1's rule on the extreme cases.
  Check each line of the extremes list the Output section asks for; a design that gains on today is still a finding when the problem comes back at an extreme.
  Name the part, the extreme, what the person sees and has to do there under the design and under your sketch, and the change to that part that gets them your sketch's result.
- **An operation with no way back.** The design leaves an operation short of what **The reverse and what stays behind** in the skill file's step 1 asks the note to settle.
  Name the operation and the smallest thing that covers it.
- **Proof that departs from the rule.** The design departs from what **The proof** in the same step asks, or plans a test the tool can't run.
  Name the check, and the test or the CI job.
- **Refactor and behavior in one PR.** The design rearranges existing code and adds behavior, and **The PRs** in the same step puts both in one PR or doesn't say, against the rule on stacked PRs in `../git-workflow/SKILL.md`, beside the skill file's folder.
  A stack whose behavior PR does work that rule puts in the refactor PR is one of these.
  Name the existing code the refactor PR rearranges, how the shared code keeps each place's result the same there, and the behavior left for the second PR.
- **A step 1 item left out.** The note is silent on an item the skill file's step 1 lists.
  Name the item.

Every change is held to one feature per need, one way per technical job, and one source per piece of information across the whole project, whether or not Russell says so.

When Step 1's rule on ranking designs puts the note's design ahead of your sketch, say so, and report every other finding as usual.

## Output

Your sketch, in a few sentences with its net line count.
Then, when a person uses what the change makes, Step 1's walk through the task as the note's design would have it: a numbered list of every act, read from the code that draws the screen and takes the input, each marked as the person's step or as one the code should take; and after it, each control in each state the walk goes back over, with what the design does there.
Then the extremes list, one line for each part of the note's design at each extreme it can meet under Step 1's rule on the extreme cases: what happens there, worked out from the sizes, counts, limits, and waits the design sets, what gives way, and what gives way in your sketch.
Then one entry per finding, or `CLEAN` when Step 2 gives none.
