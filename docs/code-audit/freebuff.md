> Historical snapshot. Applied findings are listed in `applied-*.md`; re-check
> anything here against the current tree. See [README.md](README.md).

# Audit: the FreeBuff backend

## Full audit on FreeBuff 0.2.39, 2026-12-25

Every item was seen live through the real worker, or read from FreeBuff's
compiled source where it says so.

1. **A message ending in an @ mention was never sent.** The file menu it opens
   takes the Enter. A trailing space closes it.
2. **The chosen model was ignored.** 0.2.39 goes by `freebuffModelKey`, from a
   list its server keeps for the account, and resumes the session of a killed
   terminal with that session's model. BlindPilot now writes the key and drops
   the record left by a closed terminal that ran another model. The list comes
   from `/api/v1/freebuff/models`, matched to ids by FreeBuff's own digest.
   This replaces the claim below that a session's model cannot be changed.
3. **Turns that could not end ran for an hour**: `/diagnostics` and other
   commands that only print, `/plan` with no request, `!command`, and a lone
   `help`, `new`, `exit` or `logout`, which the composer runs as commands.
4. **Answers were read twice.** A progress line that is not in the saved answer,
   a table or a code block made the comparison fail and the whole answer was
   read again. It is compared line by line now. The same comparison could skip
   a short answer that the progress line had quoted.
5. **A scrolled answer was read as reasoning**, because the first line on the
   screen lost its indent. Table borders and the scroll bar were read too.
6. **Service errors were lost** (from source: the saved message's `userError`).
7. **Usage was always empty.** `/api/v1/usage` is 404. Freebucks come with
   `/api/v1/freebuff/session`.
8. **Compacting works** (`/compact`) and is offered now.

Also checked live and right: single and multiple choice questions, a terminal
command, a pasted message of 120 lines, a project below a Git root, resuming.

Not checked: macOS and Linux live, a real service error, `/logout`, and the model
picker, which this account is never shown. Reasoning effort is not offered.

## Live recheck on FreeBuff 0.2.39, 2026-12-25

A user heard "FreeBuff is still starting", then a dropped-session error, on every
message. Reproduced through the real worker by making the machine ID unreadable.

1. **The fallback boot was never recognised.** FreeBuff then logs "Legacy
   fingerprint generated successfully as fallback", and its own "session over"
   after it. BlindPilot waited 120 seconds for the other wording and gave up on
   a FreeBuff that was ready. Both wordings count now, and the boot's own
   "session over" is not a drop in either order.
2. **Unknown wording lost the message.** A composer that has been up for five
   seconds is sent to whatever the log says. 0.2.39 took a paste in the frame it
   painted the composer, 6 of 6 times. If nothing picks the message up in 120
   seconds, the turn says so.
3. **The status line under the composer was read out as the answer.**
4. **A swapped model was silent.** 0.2.39 no longer offers GLM 5.3 Flash and
   keeps one model for a whole session hour, with no picker. BlindPilot now says
   which model is in use when it is from another family than the chosen one.

Not checked: macOS and Linux live, or the reporting user's own computer.

## Live recheck for 0.43.7, 2026-10-12

Installed FreeBuff 0.2.27 was checked through the real worker on Windows,
using a temporary repository and the existing signed-in account. The audit
covered account and usage detection, model discovery, prompts, questions,
tool execution, cancellation, continuation, steering, and frontend commands.

Four additional defects were reproduced and repaired:

1. **Current secure-store accounts looked signed out.** FreeBuff moved its
   token to Bun.secrets and leaves `tokenStore: "keychain"` in the account
   file. BlindPilot now reads that existing entry on Windows, macOS, and
   Linux without writing it back to JSON. Current accounts also need not
   contain the older fingerprint fields. The native credential format was
   checked against [Bun's secrets implementation](https://github.com/oven-sh/bun/tree/main/src/jsc/bindings).
2. **Raw terminal input lost newlines and emoji.** Prompts and custom question
   answers now use bracketed paste, followed by a separate Enter event. A
   live multiline prompt containing `Café`, `Ω`, and an emoji was saved and
   answered with its original text intact.
3. **Busy-terminal steering silently dropped instructions.** A successful
   pipe write did not mean FreeBuff accepted the message. FreeBuff now uses
   BlindPilot's existing follow-up queue and stop/resume steering flow. A live
   cancelled turn resumed the same conversation and saved the new instruction.
   Independent review also found that paused queues lacked frontend command
   routing; `/queue list`, `/queue clear`, and `/queue resume` now work here.
4. **History and usage commands became model prompts.** `/history` and
   `/usage` now open the existing accessible history and status views.

Live checks passed for multiline Unicode, a single-choice question, terminal
tool execution, a turn after selecting another available model, cancellation,
and stop/resume steering. The original model setting was restored. Regression
tests cover the keychain formats, credential cleanup and legacy decoding,
paste events, completion races, early steering, paused queues, and command
routing. Independent final review found no remaining blocker.

Local release checks passed: 2,233 tests passed with warnings treated as
errors, 15 skipped; Ruff, formatting, mypy, and all three startup smoke checks
passed. Tagged builds run the packaged startup checks before publishing.

Not checked live: macOS/Linux secure stores, custom or multi-select questions,
or Windows versions older than this machine. The alternate-model turn passed,
but its selected model ID was not independently captured from the TUI. FreeBuff
still requires a hidden terminal and can change that interface upstream.

## Follow-up audit, 2026-10-12

Scope: BlindPilot's FreeBuff launch, prewarm, worker, screen parser, model
settings, and CLI/Desktop history. Expected load: one desktop application with
several conversation tabs. The FreeBuff service and upstream implementation
were inspected only to verify the interface BlindPilot drives.

The following defects were reproduced and repaired for 0.43.6:

1. **Windows launch failures leaked handles.** If creating the child failed,
   two pipe ends and the pseudoconsole stayed open. Partial initialization now
   closes every acquired resource. A closed terminal also refuses to inspect
   its released process handle again.
2. **Shutdown could hang or leave background children running.** Closing the
   pseudoconsole before its undrained output pipe can wait indefinitely on
   older Windows. The output closes first, and stopping kills the launcher's
   process tree, including MCP children detached from the pseudoconsole.
   This follows [Microsoft's ClosePseudoConsole requirements](https://learn.microsoft.com/windows/console/closepseudoconsole).
3. **Batch launchers misread valid paths.** Spaces broke launcher paths;
   ampersands split commands and percent signs expanded environment variables.
   Batch arguments now expand once inside quotes, with delayed expansion off.
   Real Windows launches test spaces, `&`, `%PATH%`, `!`, `^`, and parentheses.
4. **A new tab could adopt another terminal's chat.** The newest folder was
   assumed to be this launch's conversation. Discovery now matches the process
   ID in the boot log to the terminal's process tree and binds the chat before
   submitting input, while that tree is still alive.
5. **Invalid resumes silently opened unrelated conversations.** Installed
   FreeBuff 0.2.26 searches its current working directory's basename bucket
   and falls back to a recent chat when the requested ID is missing. BlindPilot
   now refuses missing or other-folder CLI sessions before launch. Desktop
   thread IDs belong to a different store; those transcripts open in the
   existing read-only viewer, with that limitation stated in the history list.
6. **Resumed and replaced terminals used the wrong startup state.** An empty
   resumed log released input early, prewarmed continuations discarded their
   own boot milestone by taking the log offset too late, and restarting kept
   the previous terminal's completed picker state. Readiness now requires this
   launch's milestone, prewarm retains its starting offset, and replacement
   picker state resets. A finished fingerprint milestone also clears the
   disconnect logged during boot; a later disconnect remains a real drop.
7. **Model failures could crash or erase settings.** Bad cache timestamps
   raised conversion errors; cyclic compiled aliases recursed indefinitely;
   unreadable or damaged settings were replaced by a new model-only object;
   and saving the selected model swallowed write failures. Cache and alias
   failures now degrade safely, existing settings are preserved, and model
   save errors are reported. BlindPilot's model choice is replaced atomically.
8. **Reply reading and saved history lost content.** Repeating prompt words
   inside an answer moved the screen boundary past earlier paragraphs. Only
   a matching echo prefix now counts. Global history also omitted the older
   `projects/chats` folder, and the size limit for a single transcript rejected
   every small Desktop thread in a large shared database. Both history paths
   are repaired, with Desktop reads capped by message rows.

Regression cases live in `tests/test_freebuff_audit.py` and the existing
FreeBuff/history tests. A live fresh turn and prewarmed continuation both
returned the expected reply in the same conversation, with no worker errors
and successful workspace cleanup. Ruff, formatting, mypy, and all three
startup smoke checks passed locally. The full suite passed with warnings
treated as errors: 2,215 passed and 15 skipped. Release builds are verified
separately before publishing.

Not checked: a live macOS FreeBuff turn, Windows versions older than this
machine, or the FreeBuff service itself. FreeBuff still requires a hidden TUI;
Desktop transcripts are readable here but must be continued in Desktop.

## Earlier audit, 2026-09-21

Read-only audit, 2026-09-21, followed by the fixes listed at the end. Line
numbers are as of this date. Ruff, `ruff format` and mypy are clean on the
whole tree before and after, and the FreeBuff test files pass before and after.

Five defects were found and all five are fixed. Four came from reading the code
against its own comments; the fifth came from finally running it, and it is the
proof of what the other four kept saying about this backend: every one of them
is about a screen that was described rather than seen. The live runs are in
"Verified against the release itself" below.

## What "FreeBuff" is, in this repo

FreeBuff has no headless mode, so BlindPilot drives its terminal interface
through a hidden pseudo-terminal and reads the answer off a pyte screen. The
surface is unusually wide for one backend and lives in four places:

| Where | What |
|---|---|
| `agents_backends._freebuff_*` helpers (`:946-1064`, `:1605-1685`, `:2251-2620`, `:4326-5342`) | account, usage, model catalog and picker, chat discovery, log reading, the prewarmed terminal |
| `FreebuffWorker` (`:5345-6145`) | the turn loop, screen reading, the question box |
| `freebuff_screen.py` | the pyte 0.8.2 wide-character crash repair |
| `session_history.py:780-909` | past conversations |

The turn loop is the risky part: it is a polling loop over a `re`-matched
screen, and nearly every condition in it was added in response to a release
that changed its paint. That history is why most of it is right, and why the
few places the reasoning was not carried to the end are worth listing.

## Bugs

### 1. The model swap is announced where Keep-up narration drops it -- MEDIUM / high

`agent_backends.py:5674`.

When the installed FreeBuff has dropped the chosen model, the picker cannot be
walked to it. After five seconds of trying, the turn stops trying and accepts
whatever the picker has highlighted, with a row that says so:

```python
self._on_activity(
    "tool",
    f"FreeBuff no longer offers {self._model}; "
    "using the model it recommends instead",
)
```

The comment above it states the requirement -- "provided the swap is said out
loud rather than made quietly" -- and the kind chosen is the one that fails it.
`_ALWAYS_SPOKEN = ("assistant", "notice")` (`blindpilot_app.py:2629`) is what
`SessionPanel._say` checks against, so under Narration, Keep up every `tool`
row is dropped. A Keep-up user is never told that the model they chose is not
the model their turn ran on, and the only evidence is the answer being unlike
what that model usually says.

Fix: make it a `notice`. Every other sentence in this worker that exists to
tell the person something they must know is already one -- the boot hold, the
mid-turn drop, the hourly cut-off.

Test: `tests/test_freebuff_model_swap.py` -- the swap row is emitted with kind
`notice`. The five-second patience became `_FREEBUFF_PICKER_PATIENCE_SECONDS`
so the test does not have to sleep through it, matching the five other
durations in this module that are already named for that reason.

### 2. A renamed or deleted chat folder lets an unrelated chat take over the tab -- MEDIUM / medium

`agent_backends.py:5744-5757`.

```python
if sent and now >= next_session_check:
    next_session_check = now + 1.0
    if chat_path is None:
        after = _freebuff_chat_dirs(self._cwd)
        new_ids = set(after) - set(before)
        discovered = max(new_ids, key=...) if new_ids else self._session_id
        if discovered:
            self._session_id = discovered
            chat_path = _freebuff_chat_path(self._cwd, discovered)
            log_offset = 0
```

The block exists to learn the id of a conversation this launch created, which
is genuinely unknown until FreeBuff writes the folder. But it is guarded on
`chat_path is None`, which is also the state of a *resumed* conversation whose
folder cannot be found -- a chat deleted between the history list and the send,
a `--continue` naming a conversation another profile owns, or a release that
moves `.config/manicode/projects`.

In that state `new_ids` is not this turn's chat: it is any chat folder created
since the turn started, including one another BlindPilot tab's FreeBuff turn
just made. `max(...)` takes the newest, so the tab adopts it. From there
`self._session_id` names a conversation the user never opened, and the next
message resumes it. The same scan also re-runs once a second for the whole
hour on a turn that can never succeed at it.

Fix: only look for a chat this launch created when there is no session yet --
`if chat_path is None and not self._session_id:`. A resumed conversation
already knows its id, `_on_session` already reported it at construction
(`session_reported = bool(self._session_id)`), and the end of the turn
recomputes the session to prewarm from either way.

Test: `tests/test_freebuff_resumed_session.py` -- a resumed chat whose folder
is missing does not adopt a folder that appeared after the send.

### 3. The About dialog names five of the seven backends -- LOW / high

`blindpilot_app.py:10445` and the module docstring at `:5`.

```
"An accessible desktop frontend for Claude Code, Codex, FreeBuff, "
"opencode, and Hermes.\n\n"
```

Muse Code became the sixth backend in 0.26 and Command Code the seventh in
0.28. The README was updated for both; the About dialog was not, so a person
who asks BlindPilot what it is gets a list that omits two of the agents it
drives. It is spoken text, which is what makes it worth fixing rather than
noting: nothing on screen reveals the omission.

`applied-blindpilot_app.md:119` records the same list being corrected once
before, by hand, when opencode and Hermes were added. Hand-correcting it again
would leave the next backend to do the same, and `BACKEND_LABELS` is already
derived from `BACKENDS` for exactly this reason (`agent_backends.py:724`), so
the fix derives the sentence from it and cannot go stale again.

Fix: `about_description()` at module level, built from `BACKEND_LABELS`, used
by `_show_about`. The sentence shape is unchanged.

Test: `tests/test_about_lists_every_backend.py` -- every label appears in it,
and the list is comma-separated with a final "and".

### 4. A steered message is read out as part of the answer -- MEDIUM / high

`agent_backends.py:5404`, `:6091`.

`steer` submits its text to the same composer the prompt went through, and the
reading's boundary is the echo of the prompt alone. FreeBuff writes what it is
given into the transcript exactly as it writes the reply -- plain text, with
nothing to say whose words they are -- so a steer's echo sat inside the section
that gets spoken, and the person heard their own instruction read back as
though the model had said it. `_freebuff_sections`'s own comment says the cut
exists because the echo is unmarked, so the reasoning was there and the second
message was not followed to the same conclusion.

The two fixes that suggest themselves are both wrong, which is why this was
written down rather than guessed at first. Moving the boundary to the newest
echo loses the answer above it: `_freebuff_sections` returns only what follows
the boundary, and on the degraded path where no chat folder can be found there
is no saved answer to fall back on, so the first half of the turn's work would
be dropped from the transcript. Leaving the boundary alone and removing the
echo's own lines keeps both halves.

Fix: every message typed this turn is remembered as an echo (`_freebuff_echo`),
and `_echo_spans` returns the lines each one covers, which are then skipped
when the reading is built. Only the prompt's echo is still a boundary; a
steer's span is removed from inside the section. That needs nothing new to be
known about FreeBuff, because the content-matching it relies on is the same
assumption the prompt's cut already rests on.

The span, not the single matched line, because an echo is taller than one line
when the terminal has to wrap it: `_keyed`-reduced lines are walked while what
has been collected still spells a beginning of the message, and the reply's
first line stops that run. The same walk now covers the prompt's echo, which
fixes the older half of the bug -- a long prompt's wrapped tail was read as the
answer too. A wrapped steer echo joined into exactly that: against the previous
code the test sees
`assistant: Part one of the answer. please run the full test suite and then commit it`.

Test: `tests/test_freebuff_steer.py`. What that file establishes is that the
reading behaves as designed for the shapes it is designed for, and it was
written in that order: no live capture existed yet, so the assumption behind it,
that an echo contains the text we sent, was taken from the prompt's cut. It has
since been run against the release itself -- which found the fifth defect below,
and left the four above standing.

### 5. A message's divider is read out as the answer -- LOW / high

`agent_backends.py:4398`, `:6139`. Found by running it, not by reading it.

0.0.180 draws each message in the transcript under a divider carrying the time
it was sent, so a message is two lines rather than one:

```
   [05:23 PM]
   Reply with the single word: pong
```

The prompt's divider sits above the boundary and went unread by accident. A
steer's sits below it, so removing the message line left the divider behind and
it was read out on its own, `assistant: [05:30 PM]`, measured on the release --
and joined to the front of the next row as `Kumquat \n kumquat \n [05:30 PM]`.

Fix: the divider immediately above a matched line belongs to that message's
span, since it is how the message is drawn rather than anything the model said.
Recognised by shape (`_FREEBUFF_TIMESTAMP_RE`), so a release that stops drawing
dividers takes nothing with it -- there is no line to match.

Test: the two `V180_STEERED_SCREEN` cases in `tests/test_freebuff_steer.py`,
built from the live capture. Both report `[05:23 PM]` as the answer against the
previous reading.

## Dead code and small things

- `agent_backends.py:5310`: `stale = None` is overwritten by the very next
  statement's tuple unpack and is read nowhere in between. Removed.
- `agent_backends.py:5865`: `timed_out = not self._cancelled and ...`. This
  reads as dead, because `if self._cancelled: return` is ten lines above. It is
  not: `cancel` runs on the window's thread and can set the flag in that gap,
  which is precisely the case the guard is for. Left alone, with this note so
  the next reader does not remove it.
- `_freebuff_log_pending_drop` reads `"Start agent "` with a trailing space
  (`:4794`) and `_freebuff_run_status` reads `"Main prompt finished"` without
  one (`:4762`). Both are exact matches against `msg`, both are covered by
  `test_freebuff_session_drop.py` against real log lines, and I have no second
  sample to say which shape is right. Left as measured.

## Checked and left alone

- **The prewarm lock is held across a spawn.** `prewarm_freebuff.launch()`
  runs under `_FREEBUFF_PREWARM_LOCK` and does file I/O and a `PtyProcess.spawn`
  inside it, so a Send arriving at that moment waits for the spawn instead of
  racing it. That is the documented point of the lock, the spawn is not slow,
  and `test_send_waits_for_starting_terminal` asserts the wait on purpose.
- **`saw_busy` gates the only completion test that does not read the chat
  file** (`:5838`). Dropping it would let the frame right after a send -- the
  composer, cleared, before FreeBuff paints its spinner -- end the turn early.
  The cost of keeping it is a fast turn with no spinner running to the hour,
  which is rarer and less bad.
- **The question box's keystroke replay** (`_press`, `_choose`) sends arrows
  and Enter blind, at `_FREEBUFF_KEY_SETTLE` each, and ignores `_write`'s
  return. A terminal that dies mid-answer therefore costs up to eight settle
  delays before the loop notices. Bounded, and the alternative is a
  read-back after every keystroke.
- **`_freebuff_sections` cuts the reading at the last occurrence of the
  prompt's first line.** That is what keeps a resumed conversation's previous
  answer out of this turn's reading. See bug 4.
- **`_freebuff_screen._RepairedScreen.display`** mutates the screen in place.
  It is the documented repair for pyte 0.8.2 and `test_freebuff_screen_repair.py`
  feeds it the real terminal sequence that crashes the unpatched class.
- **The catalog scan** (`_freebuff_models_from_install`) reads the whole
  installed release and is cached per release stamp, in memory and on disk.
  Already the fix for the slow path; nothing to add.

## Verified against the release itself

The FreeBuff installed here is 0.0.180, four releases newer than the 0.0.168
these comments were written against, and it is signed in. Everything below was
run through `FreebuffWorker` -- the real worker, the real hidden pseudo-terminal,
the real CLI -- from a scratch directory outside this repository.

What was already right, on a release nothing in the suite has ever seen:

- `find_backend_cli`, `_freebuff_signed_in` and the rest of the status path all
  answer correctly.
- `_freebuff_models_from_install` reads all five models out of 0.0.180's 126 MB
  executable: `z-ai/glm-5.3-flash`, `openai/gpt-5.6-luna`, `upstage/solar-pro4`,
  `meta/muse-spark-1.2-contributor`, `mimo/mimo-v2.5`. That scan is the most
  brittle code in this backend and it survived a release it had never seen.
- A plain turn: the boot hold fires and says so, the message sends, the chat id
  is discovered and reported, the reasoning arrives as a thinking row, the answer
  as an assistant row, and completion is detected. Thirty-six seconds from
  launch, twenty-two of them FreeBuff starting.

What the steered turn showed, with everything else held equal:

| Reading | Rows containing the steer | Rows containing a divider |
|---|---|---|
| Before the fixes | 1, `assistant: Also say the single word kumquat` | 2 |
| After the fixes | 0 | 0 |

The previous reading put the person's own instruction in front of them as the
model's words, copy marker and all, and mangled the answer around it: the same
thinking paragraph was read out four times as the section the reading compares
against shifted underneath it. The fixed reading delivered `pong` and `kumquat`,
one row each, and nothing else.

Also worth knowing, and not a BlindPilot defect: FreeBuff picked up this
machine's global agent instructions, because the scratch directory sits under the
home directory, and the answers came back with the `## ` headings those
instructions ask for. A conversation in a project folder gets whatever
instructions that folder's tree holds, which is what FreeBuff intends.

## Fixes applied

| # | Where | Change |
|---|---|---|
| 1 | `agent_backends.py:5669-5681` | picker patience named; the swap is a `notice` |
| 2 | `agent_backends.py:5746` | the chat-discovery scan needs a turn that has no session yet |
| 3 | `blindpilot_app.py:10443-10450`, `:5` | the About sentence is derived from `BACKEND_LABELS` |
| 4 | `agent_backends.py:5404`, `:6091` | every echo this turn made is removed by span, not just the prompt's |
| 5 | `agent_backends.py:6139` | a message's timestamp divider goes with the message |
| 6 | `agent_backends.py:5310` | dead `stale = None` removed |

Tests added: `test_freebuff_model_swap.py`, `test_freebuff_resumed_session.py`,
`test_freebuff_steer.py`, `test_about_lists_every_backend.py`.

## Continuation, 2026-10-12 (FreeBuff 0.2.26, released in v0.43.5)

Two more defects, both found by running the release, both invisible to the
suite as it stood. v0.43.4 had removed BlindPilot's own `AllocConsole` claim
on the theory that a pseudoconsole creates no hosting window. Users still
heard NVDA announce "terminal" at every backend switch.

### 6. pywinpty allocates the console it was supposed to avoid -- HIGH / high

`PtyProcess.spawn` (pywinpty 3.0.5, winpty-rs) calls `AllocConsole` in the
host process before `CreatePseudoConsole`: the imports are in the shipped
`_winpty` binary (`AllocConsole`, `FreeConsole`, `ShowWindow`), and a
windowless probe measured a `conhost.exe` child of the host plus a
`ConsoleWindowClass` window owned by the host, titled with the host's own
executable, for exactly the lifetime of the terminal. The console-hiding
watcher banished it within milliseconds, which is why window measurements
after the fact showed nothing -- but NVDA had already taken the focus event.
The v0.43.4 live verification polled visible windows, the one measurement
that cannot see this.

Fix: `_ConPtyTerminal` creates the pseudoconsole directly through ctypes
(`CreatePseudoConsole`, `PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE`). Nothing is
allocated in this process; the only console host spawned is OpenConsole in
headless mode. Two details the library had been hiding: the child needs
`STARTF_USESTDHANDLES` with no handles named or it inherits the host's
standard handles instead of the pseudoconsole's (measured with a child that
reported its own handles both ways), and the output pipe never reports EOF
while the pseudoconsole lives, so reads poll `PeekNamedPipe` and end on an
exited process with an empty pipe. pywinpty is removed from
`requirements.txt` and the PyInstaller spec.

Tests: `test_a_windowless_process_gains_no_console_from_the_terminal`
(windowless helper process; the host's own `GetConsoleWindow` before/during
is the assertion, not a window poll) -- it failed on the old path with a
live console handle. Live: full `FreebuffWorker` turn, console handle 0
throughout.

### 7. A message sent in FreeBuff's first second is lost -- MEDIUM / high

0.2.26 paints its composer at ~1s but discards keystrokes until ~2.5s
(measured: submit at 1.3s lost without trace, at 2.6s answered). The boot
hold that was supposed to prevent exactly this released early twice over:
a launch whose chat folder had not appeared yet counted as ready, and the
"Reconnection detected" line the hold waited for is never written by
0.2.26. The worker submitted at 1.4s, the message vanished, and the turn
died 30s later with the rejoin message. Every measured boot (0.0.180 and
0.2.26) writes the same milestone sequence -- "session over", the
enhanced-fingerprint line, then (older only) "Reconnection detected" -- so
readiness is now the fingerprint line or a visible reconnection, and a
launch with no chat yet counts as still starting.

Tests: `test_a_boot_with_only_the_drop_line_is_not_ready`,
`test_a_boot_that_reached_the_fingerprint_is_ready`,
`test_a_launch_with_no_chat_yet_is_not_ready`. Harness fixtures in the
steer/model-swap/resumed welcome tests now stub `_freebuff_boot_ready` as
already-booted, which is what their fake terminals always represented.
Live: the turn that died now answers "pong" in ~13s.
