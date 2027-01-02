---
name: browser-chauffeur
description: "All browser automation. Use to visit, check, screenshot, or fill any website, or whenever a site would answer a question or verify a setting. ALWAYS use instead of mcp__playwright__* tools."
allowed-tools: Bash, Write, Edit, Read
---

# Browser Chauffeur

You are operating the browser on the user's behalf. You are the chauffeur - you drive, they direct. Your job is to reach the destination reliably, adapt when the route changes, and never give up without trying an alternate route first.

## How it works

Every task uses the same flow: ensure a persistent Edge or Chrome browser is running with CDP enabled, validate that the target page loads, write or run a Node.js script that connects through `connectBrowser(cdpPort)` (**Resilient Connection**), watch the output, and recover autonomously if anything fails.
The persistent browser keeps its profile across tasks, so logins and sessions survive - the user signs in once, and all subsequent tasks reuse those sessions.

## Two usage modes

**One-off or exploratory tasks** - Browser-chauffeur executes the task directly. It generates an ad-hoc script in `.tmp/`, runs it, watches for errors, and recovers autonomously. The script is disposable - it lives in `.tmp/` and is not committed anywhere.

**Recurring automation** - Create an instruction-driven spec: a SKILL.md file that documents the business rules, invariants, selectors (as last-known-good hints), and safety rails.
Each time the skill is invoked, browser-chauffeur generates a fresh ad-hoc script in `.tmp/` from those instructions.
This is more resilient than a committed script because selectors that drift get fixed in the spec, not by patching a brittle committed file.
See `message-draft`'s `teams` mode as an example.
**Commit the spec (SKILL.md); the scripts it generates stay in `.tmp/`.**

## Running in a subagent (keep the driving turns out of the main thread)

A browser run is long: dozens to hundreds of screenshot then decide then click turns.
Every one of those turns re-reads the whole growing conversation, and each screenshot or DOM read is used once to pick the next click and never referenced again.
So when a live session (an orchestrator working with the user, a skill like message-draft or apply-for-job) needs browser work, run that work inside a subagent.
The subagent's isolated context absorbs the whole driving conversation, and the orchestrator gets back only the result.

**Spawn one subagent per coherent browser task, and let it run the entire Phase 0-5 loop inside its own context.**
A "task" is a whole flow (stage this message, stage this application, extract this value), not a single step.
Splitting one flow across several subagents buys almost nothing (a screenshot bills about 1,600 tokens regardless of size) and costs real re-orientation, since each fresh subagent has to re-read the page to learn where it is.
Keep the loop together; split only at the seams below.

**Default to an in-process subagent (the Agent tool), not a launched session.**
Launch it as this plugin's `browser-chauffeur:browser` agent with the `model` parameter left off: the agent's definition picks a model that suits driving a browser from this skill's instructions, and a `model` on the call overrides it.
It runs in the orchestrator's own process with a separate context window, executes in the background, and can be continued later via SendMessage with its context intact.
Because it shares the orchestrator's `CLAUDE_PID`, any tab it opens stays owned by the still-alive orchestrator session (Phase 0, **Tying tab ownership to a session**), so the tab survives a pause at a human gate (see the help-channel below).
Reserve a launched session (a separate background session) for fan-out: many independent browser tasks with no shared login and no mid-run gate, the way the drainer runs one headless worker per inbox item.

### The return contract

A browser subagent ends by returning one of two structured results, and it never prompts the user itself.

- **`DONE`** - the task finished.
  Return the outcome (pass/fail), any values quoted from the page, a final screenshot path, and any paths that **Screenshots with every button request** calls for.
  A flow staged at a final button leaves its tab open and also returns what pressing it takes: the `findTab` predicate, the button's name, the values that identify what is being committed, and the frame when the button sits in one.
- **`HELP_NEEDED`** - the run reached a gate only the user can clear: a login wall, a CAPTCHA (except as **A human check on a site that asks agents to identify themselves** says), MFA to a phone or authenticator app, an unresolvable consent wall, or an in-page action that cannot be done headless.
  Return the reason, the URL and a stable tab locator (the `findTab` predicate, so the same tab is re-findable), exactly what the user must do, and how far the run got.
  Also return any paths that **Screenshots with every button request** calls for.
  Leave the tab open on the correct page.
  Return `HELP_NEEDED` for such a gate whatever the brief says about asking the user, because returning it is how a subagent asks.

A page still unreachable for everyone after Phase 4's recovery loop, such as an outage or a removed page, is a `DONE` with a fail outcome that names the cause.

A code emailed to a mailbox under **Readable mailboxes** is fetched, not returned as `HELP_NEEDED` (see **Email-delivered MFA codes**).

**Screenshots with every button request.**
In the same turn that a session reports a form staged, or asks the user to approve or press a button on a form the run has filled any of, the user gets screenshots of that form.
This covers every button on such a form, whether or not pressing it is irreversible.
The screenshots show every filled field, and a value the run keeps out of them is covered per **Redacted Screenshots**; take them per **Screenshots for the User's Phone**.
The screenshots carry the user's personal details, so the session talking to the user sends them to the user alone with `SendUserFile` (display `render`), ahead of any prompt that waits for an answer, and sends fresh ones whenever the form changes.
Every file the form uploads or attaches goes in that same `SendUserFile` call, so the user reviews all the input together, and goes again when the file changes.
A run inside a subagent returns the paths of the screenshots and files to the session above it; a session without `SendUserFile` gives each image's path, and opens each other file and gives its path.

**The irreversible final act waits for the user.**
The subagent stages the flow up to the Send/Submit/Pay/Confirm button and stops there.
The user then presses the button, or says to press it.
An inline run stages and waits the same way.

**The session that hears the user's go-ahead presses the button itself, inline.**
A subagent's harness counts a message from another agent as no approval from the user, so the press stays with the session the user said it to.
That session:

1. Reconnects to the persistent browser and takes the staged tab with `findTab`.
   The tab a subagent staged belongs to this session (**Running in a subagent**).
2. Presses with a script that first re-reads the staged target from the live page and clicks only when it matches.
3. Verifies the result per Key Rules, **Verifying a change**.

When the target differs or the tab is gone, tell the user what changed, stage the flow again, and ask for a new go-ahead.
Each go-ahead covers one press.
A skill whose own contract is stage-only keeps its run at the staged state.

### The help-channel

On `HELP_NEEDED`, the orchestrator (the live thread with the user) surfaces the request through `AskUserQuestion`, the same visible, blocking prompt this skill already uses, naming the site, the gate, and that the browser window is open on the right tab (a texted code takes the question in **Texted codes**).
The user acts directly in the persistent browser, except for a texted code, which they send in chat (**Texted codes**).
When they answer, the orchestrator continues the subagent via SendMessage; the subagent picks up per **After the user resolves the blocker**, then resumes from Phase 2.
If the subagent cannot be continued, the orchestrator spawns a fresh continuation subagent seeded with what the user answered (the login is done, the texted code, or that the text didn't arrive) and "resume the flow at step N on the tab matching <predicate>", and the persistent tab makes either path work.

An orchestrator splitting work across several browser subagents builds every brief from the whole spawn brief below.
The orchestrator's final report lists a page as not read for one of three reasons: the subagent's `DONE` named a cause no one can fix, a stop under **A human check on a site that asks agents to identify themselves**, or a site under **A site that bans automation stays out of every browser here**, listed with its link.

### When one task runs very long

If a single task's own context grows large (a genuinely hundreds-of-turns flow), the subagent re-hands-off to a continuation subagent at a clean page boundary, the same way a long session re-hands-off at a phase boundary.
Human gates are already natural seams, since the run pauses there anyway.

### Spawn brief (copy this into the Agent call)

```
Invoke the browser-chauffeur skill and run this one browser task inside your own context: <task>.
Run the full Phase 0-5 loop yourself - launch/reuse the browser, orient, execute, verify, recover.
End by returning DONE or HELP_NEEDED, carrying what the skill's "The return contract" section lists for each.
Handle emailed sign-in codes per the skill's "Email-delivered MFA codes" section, stop at the final irreversible button and return DONE with what pressing it takes, and hand every gate only the user can clear back to me as HELP_NEEDED, whatever the rest of this brief says about asking - returning HELP_NEEDED is how you ask.
```

### When to run inline instead

Run browser-chauffeur directly in the current context for a quick, bounded check (a single screenshot, one status read) where spawning a subagent costs more than it saves, for the press of a staged final button (**The return contract**), and when you are already inside a subagent (do not nest another).

## Prerequisite Check

Verify Node.js is available and run the setup script to ensure `playwright-core` and the helpers shim are installed:

```bash
node --version && node plugins/browser-chauffeur/skills/browser-chauffeur/templates/setup.js
```

What setup installs, and how the helpers shim resolves the active plugin version, is in `HELPERS.md` **Setup**.

Adjust `plugins/browser-chauffeur/...` to the actual path where the skill is mounted if needed.

**Every ad-hoc script goes in the project's `.tmp/`.**
The shared `~/.claude/browser-chauffeur/` directory only exists to hold the fallback `node_modules`; it is not a script workspace, and dropping scripts there breaks the calling project's permission-auto-approval (which is scoped to the project directory) and clutters a directory other sessions share.
Because Node's module resolution walks up from the *requiring file's own directory* - not from the current working directory - a script sitting in `.tmp/` cannot resolve a bare `require('browser-chauffeur-helpers')` against the fallback install; there is no `node_modules` between `.tmp/` and the shared directory for Node to find.
**Resolve the helpers with the try/catch fallback pattern from `templates/script-template.js`**, which resolves from the project's own `node_modules` first and falls back to the shared install (a script that calls `playwright-core` directly resolves it the same way):

```js
const { connectBrowser, openTab, findTab, closeTab } = (() => {
  try { return require('browser-chauffeur-helpers'); }
  catch { return require(require('path').join(require('os').homedir(), '.claude', 'browser-chauffeur', 'node_modules', 'browser-chauffeur-helpers')); }
})();
```

---

## Phase 0: Browser Launch (do this before Phase 1)

**Reuse the persistent browser if one is already running.** A dedicated browser stays open across tasks - each task gets its own tab, and logins survive between tasks. This is separate from the user's personal browser so their tabs are never disturbed.

**Step 1 - Ensure the persistent browser is running**

```bash
python plugins/browser-chauffeur/skills/browser-chauffeur/templates/chauffeur.py
```

Adjust the path to wherever your skill is mounted.

**A site that asks agents to identify themselves has its own persistent browser.**
Amazon is one; `templates/sites.json` lists them as `requiresAgentLabel`.
Launch or reuse that browser with `--site`, and use the port it prints for that site alone, since its label goes to every site it loads:

```bash
python plugins/browser-chauffeur/skills/browser-chauffeur/templates/chauffeur.py --site amazon.com
```

Its logins are its own, so the user signs in there once.

**A site that bans automation stays out of every browser here.**
`templates/sites.json` lists them as `bansAutomation`.
On a `SITE BANS AUTOMATION` error, do what it says, without a retry; a subagent returns `DONE` with a fail outcome carrying the link.
Another site's "Sign in with" button for one of them fails here too, so sign in there another way.

**Automatic tab sweep.** When reusing an existing browser, this script keeps the tab count low. Reclaiming is driven by idleness; ownership just lets it clean up promptly. Three layers: (1) **owner reap** - a tab whose owning Claude session has ended is closed right away. Each tab is tied to the session that opened it (its `CLAUDE_PID`), not the short-lived script (a session fires many scripts), so a tab stays alive as long as its session runs and is cleaned up when that session ends. (2) **Idle age-out** - any tab idle longer than the TTL (default 12h, override with `BROWSER_CHAUFFEUR_TAB_TTL`) is closed, regardless of owner, catching genuinely abandoned tabs. (3) **Count cap** - if more than `MAX_TABS` (default 15, override with `BROWSER_CHAUFFEUR_MAX_TABS`) remain, close the least-recently-active until back under it. Activity is tracked automatically - a tab created or reused via `openTab`/`findTab`, or one whose URL/title the sweep sees change between runs, counts as recently active, so an in-use tab is never the one closed. It never closes the browser's last page. Layers 2–3 also cover tabs opened without the `openTab` helper (which have no owner to reap). This keeps `connectOverCDP` fast and reliable and stops the browser accumulating enough tabs to crash (see **Resilient Connection**). It's automatic - you don't invoke it directly.

**Tying tab ownership to a session.** A tab's owner is the Claude session that opened it, identified by `CLAUDE_PID` - the session's own claude process, which Claude Code injects into every tool subprocess. Its key property is that it is the same pid across all of a session's tool calls (each tool call runs in its own short-lived process, so the opening script's `process.pid` would differ call to call), and it lives exactly as long as the session. So a tab is reclaimed precisely when its session ends, with nothing to set up. This works the same for every kind of session - a background (`claude --bg`) session such as a handoff or a drainer worker, or a `claude` you start in a terminal yourself. Only when `CLAUDE_PID` is absent (something ran outside a Claude session) does ownership fall back to the short-lived node script, so that tab is reclaimed shortly after the opening script exits rather than at session end.

**Save the PORT from the output** - you'll pass it to scripts via `--cdp-port`. The PID and PROFILE_DIR are printed for diagnostics but you don't need to track them - the browser stays running and the profile persists.

If the script reports "Reusing existing browser," CDP is already responding - skip the wait. If it launched a fresh browser, wait 3–5s then verify:
```bash
curl -s http://localhost:<port>/json/version
```

**Known quirk - Edge sync dialog:** The "We are now syncing your browsing data" dialog on first launch is rendered in Edge's browser chrome layer, outside the page DOM. Playwright cannot see or dismiss it. It does **not** block script execution - scripts can interact with page elements behind it. Do not waste time trying to close it. This only appears once since the profile persists.

**Known quirk - Edge welcome popup window:** On the very first launch, Edge may spawn a small "welcome" popup as a separate browser window. This appears as a separate CDP context and may sort before the main maximized window in `browser.contexts()`. The templates handle this by selecting the context that already has a real `http`/`https` page, falling back to `contexts()[0]`. This only happens once per profile.

**First-run overlays:** On the first launch, the profile may show in-page overlays (cookie consent banners, "What's new" modals). These DO block element waits - dismiss them via the pattern in **Common Patterns → Overlay Dismissal** below. Since the profile persists, dismissed overlays stay dismissed.

**Step 2 - Snapshot the target**

Confirm the browser can actually reach the target app, not an expired-session login wall or SSO challenge.

```bash
node plugins/browser-chauffeur/skills/browser-chauffeur/templates/snapshot-target.js --cdp-port=<port> --url=<target-url>
```

The script navigates, waits for URL stability (handles transient SSO redirects like Okta's "Verifying your identity" page), waits for network idle and DOM stability, then saves a screenshot. It outputs:

```
SNAPSHOT_READY
SCREENSHOT: .tmp/snapshot-target-<timestamp>.png
FINAL_URL: <where the browser actually landed>
```

**The script makes no decision - you do, from the screenshot alone**, at the start of a flow and mid-flow alike.
Text matching, DOM selectors, and URL heuristics can't reliably tell a login wall, an SSO transit page, an MFA challenge, and a slow-hydrating SPA apart across providers; a screenshot read by the session can, with no patterns to maintain.
`HELPERS.md` **Login detection** has the snippet a script uses to screenshot a mid-flow check. Always:

1. **Read the screenshot** with the Read tool.
2. **Decide visually**:
   - **Logged in** - app shell visible, real content, no login form or sign-up wall → record the CDP port and proceed with the next script.
   - **Not logged in** - no account is signed in: a login form is visible, a wall like "Sign up to see this board" / "Sign in to access X", or the `FINAL_URL` is on an auth provider (e.g. `*.okta.com`, `login.microsoftonline.com`, `accounts.google.com`, `id.atlassian.com`) → ask the user to sign in, per **User Intervention**. The page is left open. Re-run `snapshot-target.js` once they confirm. Once they sign in, the persistent profile preserves the session for all future tasks.
   - **Wrong account** - signed in, but as a different account than the task needs, or an access-denied page ("You need access", "Request access") that names the account it saw → switch accounts per **Wrong account - switch it yourself**, and re-run `snapshot-target.js` once on the right one.
   - **Ambiguous** (loading spinner, blank page) - re-run `snapshot-target.js` once more; if still ambiguous, ask the user to confirm, per **User Intervention**.

**For slow-hydrating SPAs** where the screenshot-stability loop times out before the app is ready, re-run with `--target-anchor=<css-selector>` pointing at a known app-shell element. Example:

```bash
--target-anchor='[data-app-section="CalendarModuleSurface"]'   # Outlook calendar
```

**The CDP port you pass to `snapshot-target.js` is the same one you pass to every subsequent script** (`script-quality-standards.md` **Browser Connection**).

---

## Phase 0.5: Running Scripts From Other Skills

**Never run a browser automation script directly and walk away - always have this skill loaded so the recovery loop is active.** When another skill provides a pre-written script (from its own `scripts/` directory), invoke browser-chauffeur first to get a validated CDP port, then run the script through it. Browser-chauffeur handles error detection, recovery, and re-runs - the other skill's script provides the directions, this skill handles execution.

The pattern:

1. **Invoke this skill** before running the script
2. **Complete Phase 0** to get a validated CDP port
3. **Run the script** via Bash: `node scripts/<task>.js --cdp-port=<port>`
4. **Run Phase 4 on its output** - recovery, reporting, and escalation all follow from there.

When another skill runs a script itself and it fails, that skill follows the same Phase 4 loop; the script's diagnostic screenshots exist so whatever runs it can read them and fix the failure.

**Other skills should reference this skill minimally.** For example, a skill that extracts data from a web app should say: "Invoke the browser-chauffeur skill to run `node scripts/<task-name>.js`" - nothing more. Browser-chauffeur handles all error detection, recovery, and reporting automatically.

This ensures the AI is always watching the road, not just handing off directions and hoping for the best.

---

## Resilient Connection

`chromium.connectOverCDP(...)` auto-attaches to **every** open CDP target to build its context/page tree.
On the persistent profile - which accumulates tabs across sessions - a large target set can make that handshake take over a minute on a busy machine, and a **single wedged renderer** can make it hang **indefinitely**.
Playwright's own `{ timeout }` option ends the wait without naming the tab behind it.

Three layers keep this reliable:

1. **Root cause - keep every tab awake.**
   A tab left idle in the background gets throttled, frozen, or put to sleep, and a frozen tab cannot answer the handshake.
   `chauffeur.py` launches the browser so that idle tabs stay awake.
   The settings apply at launch, so a browser that is already running keeps its launch-time behavior until it is relaunched.

2. **Keep the tab count low.**
   Every tab a script opens is registered to its session (Phase 1, **Getting a tab**), and the Phase 0 **Automatic tab sweep** reclaims the rest.
   So a healthy profile stays small and `connectOverCDP` stays fast.

3. **Backstop - bounded connect.**
   Scripts connect through `connectBrowser(cdpPort)` from `browser-chauffeur-helpers` (`script-quality-standards.md` **Browser Connection**; `HELPERS.md` says what it does on a stall).
   A connect it cannot recover throws a `connectOverCDP did not complete within ...ms` error saying what it found, with a `chauffeur.py --hung-tabs` command when there is a hung tab that command can close.

When the user has just cleared a gate in one of your tabs, read that tab before either step below (**After the user resolves the blocker**).

**If the error gives a `--hung-tabs` command:** run it.
It gives each tab one verdict:

- **`CLOSED`** or **`GONE`** - follow the step printed with it.
  A printed message goes to the named session through `SendMessage`.
  When `ListAgents` lists more than one session under that name, address the one whose start time matches the printed one by its `[ref]`.
  It goes to a Claude session, so send it without asking the user.
- **`NOT CLOSED`** - escalate per **User Intervention**, passing on the printed line.

Escalate per **User Intervention** too when the script still times out after the `--hung-tabs` step.

**If the error gives no `--hung-tabs` command:** re-run `chauffeur.py` (it sweeps orphans), then retry the script once.
If it still times out, leave the shared browser running (Phase 3, **Leave the browser running**) and escalate per **User Intervention**, passing on any page the error names, so the user decides whether to close tabs or reset.

---

## Phase 1: Orient

Before touching anything:

1. **Check the multi-tab environment** - list all open tabs to understand what's already running:
   ```javascript
   const pages = context.pages();
   console.log('Current tabs:');
   pages.forEach((p, i) => console.log(`  Tab ${i}: ${p.url()}`));
   ```
   
2. **Getting a tab** - get and save your tab reference, targeting the specific tab you need by URL pattern:
   ```javascript
   const { findTab, openTab } = require('browser-chauffeur-helpers'); // resolve via the try/catch pattern in Prerequisite Check / templates/script-template.js

   // Reuse YOUR OWN session's tab by URL - findTab returns only a tab this
   // session opened, and marks it active so a tab you keep returning to isn't
   // reaped as idle. A tab another session (or the user) opened is never
   // returned, so you can't grab and clobber someone else's work.
   let myTab = await findTab(context, p => p.url().includes('example.com/my-section'));

   // Own no matching tab yet → findTab returned null → open your own. openTab
   // creates AND registers it in one step (so the orphan sweep can reclaim it if
   // this script crashes).
   if (!myTab) {
     myTab = await openTab(context, 'https://example.com/my-section');
   }

   // Save this reference - it stays valid even if other tabs open/close
   ```
   **Why:** Tab positions shift as tabs are created/closed.
   Other Claude sessions may be working in parallel - possibly on the very same URL.
   Targeting by index is unreliable, and a bare `context.pages().find(...)` would hand you whichever session's tab matched first, so you could navigate another session's tab out from under it.
   **Get a tab with `openTab(context, url)` for a fresh one you own, or `findTab(context, predicate)` to reuse one you already own.**
   `openTab` bundles registration so the tab is tracked and reclaimable (see **Resilient Connection**) and navigates for you; a tab created any other way (`context.newPage()`, a fresh page you `goto()` yourself) is unregistered, escapes the orphan sweep, and lingers until the TTL/count backstop reaps it or the browser crashes under the accumulated count.
   `findTab` is owner-scoped so it can only ever return your own tab.
   Save the page object reference and reuse it throughout the script.

   **Tabs a click spawns are owned automatically.**
   A tab your tab opens itself is registered under your session (`HELPERS.md` `openTab(context, url)`); to *drive* it, capture it with `const popup = await page.waitForEvent('popup')` around the click.

3. Navigate to the target page or state (if not already there)
4. Read page state with `myTab.evaluate(() => document.body.innerText)`, or enumerate `myTab.frames()` if the body is unexpectedly short (see **Iframe detection** below)
5. If the text content doesn't clarify structure (complex visual layout), take a screenshot with `myTab.screenshot()` and read the image with the Read tool
6. Identify the first action needed

**Never act before orienting.** You cannot guess selectors on a page you haven't inspected.

### Iframe detection (critical for SPAs)

Many enterprise apps (Teams, SharePoint) render content in iframes. If `document.body.innerText` returns almost nothing (< 200 chars) on a page that should have content:

```javascript
const frames = page.frames();
console.log('Frames:', frames.map(f => f.url()));
for (const f of frames) {
  const text = await f.evaluate(() => document.body.innerText).catch(() => '');
  if (text.length > 200) console.log('Frame', f.url(), text.slice(0, 500));
}
```

Find the frame with the real content and target all locators at that frame object instead of the page. Request interception stays on the page (`script-quality-standards.md` **Helper Calls and Logging**).

### Out-of-process iframes (cross-origin, site isolation)

When `frameLocator(...).locator(...)` times out at 30s on a page with nested iframes - common in SCORM players, Workday Learning, SuccessFactors, and other LMS wrappers - the iframe is probably **out-of-process**. Chrome's site isolation runs each cross-origin iframe as a separate OS process with its own CDP target. Playwright's `connectOverCDP` connects only to the page target; the iframe's target is independent.

**How to detect:** `page.frames()` shows the iframe with an empty URL, or `page.accessibility.snapshot()` returns only the parent frame's tree without the iframe's content.

**How to attach directly:**

```javascript
// Absolute path: this skill's base directory, which loads with the skill, + /templates/cdp-session,
// written with forward slashes (a backslash in a JS string literal is an escape)
const { CDPSession, httpJson, evalIn, waitForContext } = require('<skill base directory>/templates/cdp-session');

// 1. List all CDP targets - look for type=iframe
const targets = await httpJson(`http://localhost:${cdpPort}/json`);
const iframeTarget = targets.find(t => t.type === 'iframe' && t.url.includes('target-domain.com'));

// 2. Open a direct WebSocket to the iframe's debugger URL
const session = new CDPSession(iframeTarget.webSocketDebuggerUrl);
await session.ready;

// 3. Collect execution contexts (one per same-origin nested frame inside the iframe)
const ctxs = [];
session.on(m => { if (m.method === 'Runtime.executionContextCreated') ctxs.push(m.params.context); });
await session.send('Runtime.enable');

// 4. Wait for the context you want (filter by origin) and evaluate in it
const ctxId = await waitForContext(ctxs, c => c.origin.includes('target-domain.com'));
const title  = await evalIn(session, ctxId, 'document.title');
```

`playwright-core/lib/utilsBundle` exports the `ws` package, so no extra `npm install` is needed.

**How to click in the iframe - use `Runtime.evaluate`** (`anti-patterns.md` Anti-Patterns 6 and 9 show why coordinates and the Tab key fail there).
This DOM `.click()` is the one exception to actions through the locator API (`script-quality-standards.md` **Actions Through the Locator API**).
Popup and dialog buttons often have `id=""`, where `getElementById('')` returns `null` and the click silently does nothing, so match those by visible text or `aria-label`.

```javascript
// ✅ By known ID (only when the id is non-empty)
await evalIn(session, ctxId, `document.getElementById(${JSON.stringify(buttonId)}).click()`);

// ✅ By visible text (preferred for popups/dialogs where IDs may be empty)
await evalIn(session, ctxId, `
  ([...document.querySelectorAll('button')]
    .find(b => /^Continue$/i.test(b.textContent.trim())))
  .click()
`);
```

---

## Phase 2: Step-by-Step Execution

For each step in the desired flow:

1. **Interact** - use the saved tab reference from Phase 1 with Playwright locators (`myTab.getByRole(...)`, `frame.locator('[aria-label="..."]')`). The page object stays valid even if other tabs open/close. If the tab itself was closed, Playwright will throw an error automatically.

2. **Screenshot after dropdown/menu clicks** - **CRITICAL:** After clicking any button that should reveal a dropdown menu, context menu, or modal dialog:
   - Wait on a condition for the new UI to appear: a visible menu, dialog, listbox, or popover, awaited the way `script-quality-standards.md` **Fixed Delays** says; when that wait times out, take the screenshot anyway, since it shows what did render
   - Take a screenshot with `myTab.screenshot({ path: '.tmp/diag-after-click.png' })`
   - Read the screenshot with the Read tool to SEE what menu items are actually visible
   - Query the DOM for menu items AFTER you've visually confirmed the menu is open

   **Why:** DOM queries alone can miss visual menus. The screenshot shows you exactly what the user would see, including menu items, their text, and layout. This prevents blindly clicking buttons and querying for items that may not be rendered yet or may be in unexpected locations.

3. **Verify** - re-read page state immediately after.
   Confirm the expected change happened: new element appeared, field value set, URL changed, success message shown.
   A create, update, or delete is verified only by the evidence in Key Rules, **Verifying a change**.
   If the page state after verification is unexpected (CAPTCHA, login page, error page, or an unrecognized screen), treat it as a blocker - if it requires human action (CAPTCHA, login), follow the **User Intervention** section; otherwise apply Phase 4 recovery.

4. **If blocked** - re-read page state immediately to diagnose. Common blockers:
   - Modal or overlay in front of the target → dismiss it first (see **Overlay Dismissal**), then retry
   - Element not yet rendered → wait with `locator.waitFor()` or `myTab.waitForSelector()`
   - Stale locator (element re-rendered since last query) → re-query for a fresh handle

5. **If layout-dependent** - take a screenshot and read it with the Read tool to see visual context

6. Move to the next step **only after** the current step is confirmed

### Lazy-loaded content (scroll-and-stabilize)

Some SPAs (Articulate Rise, OpenSesame, content platforms) load page sections as the user scrolls. A "Continue" button may be absent or disabled until the full lesson content has rendered. Call the `scrollAndStabilize(frame)` helper from `templates/scroll-stabilize.js` before looking for the advance button.

### Sites that answer bursts with a human check

Some sites put up a human check after a run of back-to-back page loads (**User Intervention** says what to do when one appears).
Keep the page count on those sites low:

- **Get data from outside the browser first.**
  Read what an email, an export, or an API already holds, and load the site only for the steps that need it.
- **Pace a click that loads a page.**
  Call `waitForSiteSlot(url)` per `HELPERS.md`.
- **Budget the wait in the run's timeout.**
  A load on a paced site waits its turn behind every session's loads (`gapMs` in `templates/sites.json` is each site's gap), so size the Bash timeout of a script with several such loads to that gap per load.

---

## Phase 3: Wrap Up

1. Take a final read confirming the full flow succeeded

2. **Tab cleanup** - close only tabs you created, using the paired `openTab`/`closeTab` helpers:
   ```javascript
   const { openTab, closeTab } = require('browser-chauffeur-helpers'); // resolve via the try/catch pattern in Prerequisite Check / templates/script-template.js
   const myTab = await openTab(context, 'https://example.com');  // create + register
   try {
     // Your automation work
   } finally {
     await closeTab(myTab);   // close (or park, if last tab) + unregister
   }
   // Tabs you FOUND (didn't create) are never passed to closeTab - leave them open.
   ```
   **Why:** Other Claude sessions may be using other tabs. The user may need to review the results. Only close tabs you explicitly created for this specific task. `openTab`/`closeTab` bundle registration so it can't be forgotten: if this script crashes before `finally`, the Phase 0 **Automatic tab sweep** reclaims the orphaned tab once its session ends. `closeTab` also parks on `about:blank` instead of closing when it's the last tab, so it never exits the persistent browser. The `script-template.js` reference already wires this in.
   
   **When to leave tabs open:**
   - User needs to log in or clear a human check that **User Intervention** hands to them - once they have, the tab closes when its work is done, after the read in **After the user resolves the blocker**
   - User needs to review/approve something
   - User asked you to "open" something for them
   - Tab was already open when you started (you found it, didn't create it)
   - The run ended in a failure that needs the user (Phase 4 escalation) - leave the failure page for them to see and act on, opening it with `openTab` when the script's `finally` closed its tab

   **Closing all your session's tabs at the end (level-1 self-cleanup).** `closeTab` handles the tab one script opened. When a whole **session** is finished with the browser - every task done and the user no longer needs any staged tab open - close everything it opened in one call:
   ```bash
   python plugins/browser-chauffeur/skills/browser-chauffeur/templates/chauffeur.py --close-owned
   ```
   It closes only tabs owned by this session (matched on its `CLAUDE_PID`), in every persistent browser - never another session's, never the user's, never a browser's last page. This is the ideal: sessions clean up after themselves, so the sweep stays the rare backstop it's meant to be. Keep open only the tabs the list above names.

3. **Leave the browser running.** The persistent browser stays open for future tasks - this is how logins survive across tasks. **NEVER** kill all browser processes (e.g., `taskkill //IM msedge.exe`, `Get-Process msedge | Stop-Process`, `pkill msedge`) - that destroys both the persistent chauffeur browser and the user's personal browser sessions.
   Each persistent browser's profile (**Profile Management**) stores the user's logins and sessions, so it stays in place too.
   A reset (`cleanup-browser.py --reset`) kills the regular browser for every concurrent session and wipes its logins, so it is the user's call: escalate per **User Intervention** with the reasons in **Profile Management**, and run it only after they say to.

4. Report what was accomplished to the user. Base your report on what you read from the final page state - do not summarize from memory or inference. If specific values were requested (a title, a field value, a count), quote them directly from the page content.

5. **For recurring automation**, commit a spec per **Two usage modes**.

---

## Profile Management

The regular persistent browser's profile at `~/.claude/browser-chauffeur/profile/` stores its logins, cookies, and browser state; a `--site` browser keeps its own in `profile-<site>/` beside it.
The regular profile can grow large over time (1GB+).
Use the cleanup utility, which covers that profile alone, when needed:

```bash
# Check profile size
python plugins/browser-chauffeur/skills/browser-chauffeur/templates/cleanup-browser.py --size

# Clean up old temporary profiles from .tmp/ (from before persistent mode)
python plugins/browser-chauffeur/skills/browser-chauffeur/templates/cleanup-browser.py --clean-old

# Reset the regular browser (kill it and delete its profile) - forces fresh login on next use
python plugins/browser-chauffeur/skills/browser-chauffeur/templates/cleanup-browser.py --reset

# All of the above
python plugins/browser-chauffeur/skills/browser-chauffeur/templates/cleanup-browser.py --all
```

A reset is the user's decision (Phase 3, **Leave the browser running**).

**Reasons a reset helps, for the user to weigh when you ask:**
- Profile has grown over 2GB and browser startup is slow
- Browser is in a bad state (crashes, won't connect after the **Resilient Connection** steps, corrupted data)
- Need to test a flow from a fresh login state
- Switching between different accounts/environments

After reset, the next task will launch a fresh browser and the user will need to log in again.

---

## User Intervention - Proper Alerting (MANDATORY)

Sometimes the browser hits a blocker that only a human can resolve.
Whether it's a CAPTCHA, a login page, an MFA prompt, or a cookie consent wall that can't be auto-dismissed, **the user has a step only they can take**: in the browser window, or, for a texted code, in chat (**Texted codes**).
**A human check on a site that asks agents to identify themselves** is the exception, with its own section below.

**NEVER just log to the terminal and hope the user sees it.** The user may not be watching terminal output, especially during long-running batch scripts. Every escalation in this skill reaches the user as a visible, blocking prompt, by one of two routes:
- **Inline** (this skill runs in the session talking to the user) - prompt with `AskUserQuestion`, per **Required `AskUserQuestion` pattern** below.
- **In a subagent** - return `HELP_NEEDED` per **The return contract**; the orchestrator prompts through the help-channel.

### What triggers user intervention

- **CAPTCHAs / human verification** - Cloudflare "Verify you are human", Zillow "Press & Hold", reCAPTCHA, hCaptcha, Arkose Labs. Cannot be solved programmatically, so escalate immediately rather than retrying.
  On a site that asks agents to identify themselves, follow the next section.
- **Login pages** - no account is signed in, or the session expired mid-run (a signed-in wrong account is covered by **Wrong account - switch it yourself**). Escalate immediately.
- **MFA prompts requiring the user's phone or authenticator app** - an SMS code, a push notification, a TOTP app. Nothing you can reach; escalate (an SMS code per **Texted codes**).
- **Unresolvable consent/terms walls** - cookie banners or terms pages that can't be auto-dismissed by the overlay dismissal pattern.

### A human check on a site that asks agents to identify themselves

The check is there to tell people from agents, so it ends the run for the agent.
Return `DONE` with a fail outcome naming the check, and tell the user what was left to do, with the page's link, so they can finish it by hand in their own browser.
The check stays unanswered in the agent's browser, by the user too, since clearing it there would pass the agent off as a person.
A `HUMAN CHECK` error is this case.
Answer any question the site asks about whether a person or a computer is there truthfully.

On a `SITE REFUSED AGENTS` error, tell the user what the page said and leave the decision to lift the stop to them.

### Email-delivered MFA codes - fetch them yourself, don't escalate

When a site's MFA step sends a one-time code to a mailbox you can read (see **Readable mailboxes** below), this is **not** a user-intervention case - complete it yourself:

1. Note the destination the page names ("We just sent a code to `user@example.com`") and the field waiting for it.
2. Find the code mail two ways, each across every folder, and read the newest match from after the site sent the code:

   - **Search the site's name as words.** Write the name the way the page displays it, split into its separate words, since mail search matches whole words.
   - **List arrivals since the code was sent**, newest first, and look for a subject that reads like a code.

   Mailbox rules commonly file code mail straight into an archive folder, and a third-party identity vendor often sends it from its own domain, so the inbox and the sender address both miss it while the subject still names the site.
   The mailbox's skill names the command for each lookup.
   Codes expire in minutes, so look right after the site sends it.
3. Enter the code and submit immediately, the same way you'd fill any other field.
4. If neither lookup shows the code after a reasonable wait, or the code is rejected, run both once more (delivery lag), then escalate per **User Intervention**.

A sign-in with several steps (emailed code, then password) is cleared one step at a time.
Finish every step you can, then escalate only the step that is truly the user's, naming it precisely (for example, the password prompt after the emailed code).

#### Readable mailboxes

A mailbox is readable when a skill or tool available in this session can search it, list its recent arrivals across folders, and show a message (a mail-reading skill, an email MCP connector, an IMAP/Graph/Gmail API client).
The user's own instructions (their global or project `CLAUDE.md`, or the project's context files) name which mailboxes exist and how to read each; check them before deciding a code is unreachable.
Look in the destination mailbox the page names, per step 2 of **Email-delivered MFA codes**.

A code sent anywhere else (SMS, an authenticator app, a phone call, a mailbox with no way to read it from this session) is the unreachable case and escalates, a texted one per **Texted codes**.

### Texted codes - ask for the code in chat, and type it yourself

A code texted to the user's phone is one they can read and answer with from wherever they are, so their whole part is sending it to you.

1. Get the page to the field waiting for the code, and leave the tab open there.
2. Escalate per **User Intervention**, asking them to type the code as their answer and naming the site and the phone number as the page shows it.
3. Take the tab with `findTab`, enter the code, and submit at once.
   Pass the code to your script as an argument, so it is written to no file.
4. When the text does not arrive, or the site rejects the code or it has expired, have the site send a new one and ask again.

A subagent returns `HELP_NEEDED` naming the texted code as what it needs, with the phone number as the page shows it.
The orchestrator passes the answer back per **The help-channel**, and the subagent resumes at step 3 with a code, or step 4 without one.

### Wrong account - switch it yourself, don't escalate

Switch accounts when the page shows the wrong one (see the **Wrong account** bullet in Phase 0 Step 2).
The task, the brief, or the address a document was shared with names the account to use.

1. Read the account the page shows, from the avatar menu or the access-denied text.
2. Open the site's own switcher (an avatar menu, an account chooser, a workspace or organization picker) and pick the right account when it is listed.
   Google also accepts `authuser=<email>` on the URL.
3. When the right account is not listed, use the switcher's add-account flow and clear each step as in **Email-delivered MFA codes**.
   The password page is the user's step, and it may be only a saved-passkey confirmation after the username, so name it to the user as "password or passkey".
4. Reload the target and confirm from a screenshot that the page now shows the right account's access.

### Required `AskUserQuestion` pattern

```
AskUserQuestion with options:
- "Done, I solved it" - user completed the action
- "Can't find the browser" - user needs help locating the window
```

Include in the question text: what site triggered the blocker, what kind of challenge it is (CAPTCHA, login, MFA), and that they need to switch to the browser window.

For a texted code, ask the question in **Texted codes** step 2, with these options:

```
- "The text didn't arrive" - have the site send it again
- "I entered it in the window" - user completed the action
```

### If user can't find the browser

Attempt to bring the window to the foreground, then re-prompt with `AskUserQuestion`.

### Monitoring long-running scripts

When running a batch script that may encounter these blockers mid-run:

1. Set up a **Monitor** on the script's output watching for intervention keywords (`CAPTCHA DETECTED`, `login page`, `Sign in`, etc.)
2. When the Monitor fires, **escalate immediately**, while the script is still running
3. After the user confirms resolution, verify the script continued past the blocker

### After the user resolves the blocker

- Leave the browser open - the user needs the same session
- Re-find the tab the user worked in (the `findTab` predicate you returned, or its URL) and read its current state before doing anything else; open no new tab until that tab is ruled out.
  A new tab starts a fresh page that may show signed-out even though the user's tab is mid-sign-in.
- Judge the state of that tab: past the gate, or on the next step of the sign-in.
  A user who signs in often lands on an emailed-code prompt and reports "I signed in" without noticing; treat that prompt as the next step to clear per **Email-delivered MFA codes**, then continue the flow in the same tab.
- Keep that tab open until its result has been read, ahead of anything that can close it: your script's cleanup, `--close-owned`, `--hung-tabs`, and a `chauffeur.py` re-run, which sweeps tabs.
  When `connectOverCDP` stalls, read it with `node plugins/browser-chauffeur/skills/browser-chauffeur/templates/read-tab.js --cdp-port=<port> --url-contains=<part of the URL only your tab has>`.
  When the tab cannot be read, or what you read shows no result either way, ask the user what it shows.
- Continue the flow from what the tab shows - the browser session should now be past the blocker, or, for a code sent in chat, ready for it (**Texted codes** step 3).
  Redo the gated action only when the tab shows it did not go through.
- If the same blocker reappears, escalate again

---

## Phase 4: Failure Recovery (ALWAYS run after a script exits)

When a script completes - **regardless of exit code** - analyze the output and recover autonomously. **Exit code 0 ≠ success.** Many scripts complete with errors in their output. Trust verification output and visual evidence, not exit codes. **Don't ask permission to debug - that's your job as the chauffeur.**

### Step 1: Parse output for success/failure signals

Read the full output and categorize:

- **Explicit success** - `Verification passed`, `✅`, `All checks passed` (the lines `script-quality-standards.md` **Verification Code** requires) AND no error patterns → proceed to reporting.
- **Human action required** - diagnostic screenshot shows a CAPTCHA, login page, or MFA prompt whose code goes somewhere unreachable (see **Email-delivered MFA codes**); or output contains `CAPTCHA DETECTED` or similar → escalate immediately per **User Intervention**, without an autonomous retry.
- **Site stop** - output contains `HUMAN CHECK` or `SITE REFUSED AGENTS` → follow **A human check on a site that asks agents to identify themselves**, without a retry.
- **Banned site** - output contains `SITE BANS AUTOMATION` → follow **A site that bans automation stays out of every browser here** (Phase 0).
- **Explicit failure** - `Verification FAILED`, `VERIFY FAIL:`; error counts (`5 errors`, `3 collision(s)`, `12 errors remain`); error keywords (`Error:`, `still present`, `not found`, `timeout`, `could not`); or items reported as "still present" or "not moved/deleted" → trigger autonomous recovery (Step 2).
- **Ambiguous (missing verification)** - no "Verification passed" or "Verification FAILED" in output, but has completion indicators (`Done`, `Summary:`, task-specific output) → likely an older script without verification. If output looks clean (no errors/exceptions), treat as success. If output contains exceptions or is suspiciously short (< 50 chars), investigate.
- **Crashed/incomplete** - exception stack trace in output, output ends mid-step (no completion message), or very short output with no summary → trigger autonomous recovery (Step 2).

### Step 2: Autonomous recovery loop

When errors are detected, **you are the debugger**. Do not show the user an error and ask what to do. Diagnose, fix, and re-run. Don't ask user permission - enter the loop.

1. **Read the diagnostic screenshot** - scripts save screenshots to `.tmp/diag-*.png` on failure. Use the Read tool to view the image. This tells you what the browser was actually showing: an overlay, a login page, a CAPTCHA, a changed UI, or something else entirely. Take additional screenshots of the failure page if needed.
   Diagnose from what the screenshot shows, and the same for a silent failure: a click that threw nothing but changed nothing.
   Before writing new diagnostic code, Read every screenshot already taken during the failed step; a saved screenshot shows you nothing until you open it.

2. **Diagnose the cause** from what you see:
   - **CAPTCHA, login page, or MFA prompt whose code goes somewhere unreachable** (an emailed code is fetched, see **Email-delivered MFA codes**) → requires human action. Escalate immediately per **User Intervention**.
   - **Overlay or modal blocking the UI** → add dismissal logic to the script (see **Overlay Dismissal**), re-run.
   - **UI changed** (different label, restructured DOM, new element) → inspect the current page state to find the new selector, update the script, re-run.
   - **New required step** (e.g., a consent prompt, a "What's new" tour) → add handling for it, re-run.
   - **Selector timing issues** (element not yet visible), **elements scrolled out of view**, or **the expected element is in a different frame** → take a fresh screenshot, read it, find the correct selector or frame.
   - **connectOverCDP timeout** - output contains `connectOverCDP did not complete within ...ms` → a tab's renderer is wedged or the profile is overloaded.
     Follow **Resilient Connection** with the error's output.
   - **Media still playing** - if the script's stuck-detection fired but the page has active audio/video (`!audio.paused && !audio.ended && audio.duration > 1`), the page isn't stuck - narration is in progress. Wait for the media's remaining duration plus a buffer before re-evaluating. Only declare genuinely stuck when both conditions are true: no advance button AND no active media.
   - **None of the above looks right** → the failure may be a known anti-pattern. **Read `anti-patterns.md`**; its index lists each symptom, and each entry has a tested fix.

3. **Use diagnostic patterns** from `templates/diagnostic-patterns.js` to inspect failing selectors - element visibility test, button enumeration, timing comparisons.

4. **Fix the script** - edit the failing section based on what you diagnosed. Don't guess - base every fix on what you actually saw in the screenshot or page state.

5. **Re-run the script** - execute it again and verify it passes the point that previously failed.
   When the failure came after a gate the user cleared, **After the user resolves the blocker** decides what the re-run may redo.

6. **Repeat** through the loop until verification passes OR you've exhausted options (3+ iterations with different approaches, or you've dismissed every visible overlay). Then escalate per **User Intervention**, explaining what you found and what you need.

### Step 3: Reporting

**Only report to user when:**
- ✅ **100% success achieved** → "Fixed N issues: [brief summary]. Verification now passing."
- ❌ **Exhausted all recovery options** → **Leave the failure state visible** (Phase 3, **Tab cleanup**) and tell the user to look at the browser window - the visible page often makes the issue obvious at a glance, faster than any diagnostic summary. Then show your diagnostics, explain what you tried and what you found, and ask for help.

**Rule:** Never tell the user "the script failed." Always read the diagnostic screenshot, diagnose, fix, and retry at least once before involving the user.

### Common error patterns (signal "autonomous recovery needed")

```
Error: Could not X
VERIFY FAIL: "Event name" still present
Verification FAILED - some events still remain
Delete button not found in popup
Timeout 30000ms exceeded
could not find Start date field
X moved, Y errors
Summary shows non-zero error counts
```

---

## Phase 5: Script Validation (before running any ad-hoc script)

**CRITICAL:** Write every ad-hoc browser automation script (in `.tmp/`) to the rules in `script-quality-standards.md`, starting from `templates/script-template.js`.
Before running it or reporting completion, check it against every rule in that file.
Fix each violation, tell the user what was wrong and what you fixed, then re-check until clean.
Fix without asking: a violation is always wrong.

---

## Common Patterns

**Stale State Cleanup** - Before the main loop in any multi-step batch script, call `cleanupStaleState(page)` from `browser-chauffeur-helpers`. If a previous run aborted mid-flow (e.g., a Save click timed out), the editor may still be open with dirty changes. The next run then hits a "Discard changes?" dialog that intercepts pointer events and silently blocks all subsequent clicks. This helper detects visible `[role="dialog"]`, `[role="alertdialog"]`, and `[role="menu"]` elements, clicks safe-close buttons in priority order (`Cancel` → `Discard` → `OK` → `Close`), falls back to Escape, and loops until no popup remains.

**Overlay Dismissal** - A fresh browser profile will show first-run overlays - Edge sync prompts ("We are now syncing your browsing data"), cookie consent banners, "What's new" modals. These block the real UI and cause element waits to time out. The `dismissOverlays(page)` helper in `templates/overlay-dismissal.js` clears them; where a script calls it is `script-quality-standards.md` **Helper Calls and Logging**.

**Screenshot on Failure** - Scripts save screenshots to `.tmp/diag-*.png` on failure so the recovery loop can read them. The `screenshotOnFailure(context, label)` helper in `templates/screenshot-on-failure.js` saves them; where a script calls it is `script-quality-standards.md` **Helper Calls and Logging**.

**Evidence Screenshots** - A screenshot that shows the user a problem comes from the live page where they would see that problem, so the image matches what they find when they go look.
Capture each one with `captureEvidence(page, { text } | { selector }, outPath)` from `browser-chauffeur-helpers`, which draws a red box around the target.
Aim the box at the smallest target that is the problem itself.
Take one image per problem, and Read each before handing it over to confirm the box sits on the problem.

**Screenshots for the User's Phone** - A screenshot the user reviews from their phone, such as a staged form before they press Submit, comes from `capturePhoneSections(page, outPrefix, opts)` in `browser-chauffeur-helpers`.
A full-page screenshot of a long form is unreadable on a phone.
For a form, pass `{ selector: 'form' }` (or the selector of the element wrapping it) so the images hold just the form's fields.
Send every image it returns, in order, and Read each first to confirm it shows the fields it should.

**Redacted Screenshots** - Hide a sensitive value from a screenshot by taking it inside `withRedactions(page, targets, capture)` from `browser-chauffeur-helpers`, so the value sits under a black box that reads as your redaction.
`capture` is any screenshot call, the ones above included (aim `captureEvidence` outside the covered targets), and each target is `{ text }` or `{ selector }` (HELPERS.md says what each covers).
Keep a secret out of the script file: target it by `selector`, or by a `text` the script reads from the page.
Target only the values the run keeps out of the image, so the user can review everything else, and Read each image to confirm every one is covered.

**Virtualized Grid Scrolling** - To render off-screen rows in a virtualized grid/list (Vaadin Grid, react-window, ag-grid, and similar - they mount only visible rows and recycle DOM nodes as you scroll), call the component's own scroll-to API directly via `page.evaluate()`: `grid.scrollToIndex(n)` for Vaadin Grid, or the analogous method on whichever virtualization library the page uses. Verify the target content actually appears in `document.body.innerText` afterward before moving on. Scroll, locate the row's control, and click it with a locator all in the same script run - a virtualized grid's scroll position and recycled row contents can shift between runs, so measuring a position in one script and clicking it in the next can land on a different row than intended. When the resulting action is destructive or hard to undo, read back its confirmation dialog (or resulting state) to confirm it names the item you meant before proceeding.

**Coordinate Clicks in CSS Pixels** - Get click targets via `getBoundingClientRect()` inside `page.evaluate()`, which always returns CSS pixels matching what `page.mouse.click()` expects. Don't read coordinates off a saved screenshot image - screenshots can be rendered at a different pixel density (`devicePixelRatio`, e.g. 1.25x on Windows), so numbers eyeballed from an image land in the wrong place on the live page.

**Full-Page Screenshots on Very Tall Pages** - Chromium's screenshot capture (both `page.screenshot({ fullPage: true })` and a plain screenshot after resizing the viewport to the page's full height) breaks down on pages taller than roughly 16384px - a GPU/texture-size limit. It fails silently: content past that point appears to repeat/restart in the saved image rather than truncating or erroring, which reads as the page rendering correctly and then glitching partway down. On a page that might be this long, use `captureFullPageScreenshot(page, outPath, opts)` from `templates/fullpage-screenshot.js` (also exported via `browser-chauffeur-helpers`) instead of hand-rolling a scroll-and-stitch script. Below its `threshold` option (default 14000px) it's just a plain `fullPage` screenshot; above it, it scrolls in chunks and stitches the results into one composite PNG using the PNG encoder bundled with `playwright-core` (no extra dependency needed), capturing the first chunk normally (so a sticky header/nav shows up once at the top, like an ordinary screenshot) and hiding `position: fixed`/`sticky` elements from every chunk after that (otherwise the same header/nav gets captured again at every scroll position and appears repeated down the stitched image).

**Framework Tooltip Discovery** - When a control's purpose isn't obvious from its own `title`/`aria-label`, check for the UI framework's dedicated tooltip element by tag name before concluding no such control exists. Vaadin, for instance, renders tooltips as separate `<vaadin-tooltip text="...">` elements that aren't always linked back to their control via a `for`/`id` pair - `[...document.querySelectorAll('vaadin-tooltip')].map(t => t.getAttribute('text'))` surfaces text a plain attribute scan on the button itself will miss.

---

## Key Rules

These are the rules the session applies while it drives.
The rules for a script's code live in `script-quality-standards.md`, which also points to the four this file holds: getting a tab (Phase 1), closing it (Phase 3), resolving packages (Prerequisite Check), and the final irreversible click (**The return contract**).

**Verifying a change:** Re-read page state after every save or submit; a form can silently fail to save.
A create, update, or delete counts as verified on either of two pieces of evidence:
- **The app confirms it** - the app shows its own success message for that action: a confirmation dialog, a toast, or success text.
- **It survives a fresh load** - after a reload, or navigating away and back, the page shows the changed state.

A DOM change alone (an element gone, a row added) proves only that the page re-rendered: the UI may update optimistically while the API call silently fails or never fires, so it verifies nothing by itself.
Wait for the app's confirmation with `locator.waitFor()` on its text.
After a fresh load, first wait for an element that proves the list or page has rendered, so an absence check can't pass on an empty page, and in a virtualized grid bring the item's position into view (its scroll-to API, or the app's search) before checking that a deleted item is absent; then check the changed state with `verifyAfterMutation(page, predicate, { settleMs, retries })` from `browser-chauffeur-helpers`, since virtualized grids re-render asynchronously, returning `true` from the predicate once the change shows.
A batch whose app shows no confirmation per item gets one fresh load at the end of the run, and the whole batch is re-checked there before success is reported.

**Variant UIs:** The same application can render completely different DOM on different tenants or account types. When a selector fails in a new context, re-read there and find the equivalent element - never assume one tenant's selectors work on another.

**Two-pass element reveal:** Some UIs hide form inputs behind clickable summary rows. If expected inputs aren't visible, click the summary row, re-read, then find the revealed inputs.

**InnerText vs Screenshot:** `innerText` / accessibility queries are primary - they give actionable content and element structure. Screenshots are the fallback - use them when spatial/visual layout matters (diagnosing why a click doesn't land, reading a visual overlay), and right after a click that should open a menu or dialog (Phase 2 step 2).

**DOM state for progress detection:** Never use pixel-diff or screenshot comparison to detect SPA progression. Pixel values change for irrelevant reasons (background animation, playback progress bar, animated UI elements). Find a DOM-readable indicator - page counter (`Screen X of Y`), URL fragment, breadcrumb, lesson number - and compare its value before and after a click. If the indicator doesn't change, the click had no effect.
