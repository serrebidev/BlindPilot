# Comparing BlindPilot 0.74.0 with The Chat Place

Compared BlindPilot 0.73.2 with [AIChat main at 84bf422](https://github.com/TheIdeaPlace/AIChat/tree/84bf4224622ca5776729f925beda6723aeb3f969) on 16 December 2026. The [0.6.7 notes](https://github.com/TheIdeaPlace/AIChat/blob/84bf4224622ca5776729f925beda6723aeb3f969/release-notes/v0.6.7.md) contain the feature changes since the [previous comparison](aichat-parity-0.6.6.md). The 0.6.8 notes are still a draft.

## What changed

- **Session filters.** Recent Conversations combines backend, resumable or desktop transcript, group, saved Remote Control and current or hidden. Express combines backend, live status, new replies and Remote Control. A match needs one checked value per category. Unchecked values are saved, so new items are included. Both dialogs give counts and Reset. Recent Conversations can export just the displayed set, in order and under the chosen titles.
- **Express.** Added activity, status, folder and title sorting, background reply markers, five-second updates, refresh, copying the original reply and opening the selected tab’s Properties. The dialog keeps the selected tab when a refresh changes the order. Ordinary activity updates leave rows in place.
- **Claude sessions.** The existing late-turn path already received unsolicited events. The pool previously discarded a quiet process after 15 minutes. Subscription tabs now reserve a place after a successful Remote Control or scheduled turn. The pool checks the deadline on its minute sweep. Preferences sets the number of tabs and online hours. Existing saved bridges require a fresh opt-in for extended access. New remote names include BlindPilot. Peer events include the sender and body, and duplicate IDs in a turn are ignored.
- **Waiting and stopping.** Turn Status, Properties and Express report waits. Stop disconnects an idle waiting tab. Closing it or quitting asks first. The process owns the timer. No prompt is replayed to simulate a scheduled check.
- **Reading and copying.** Ctrl+F selects the old title filter, narrowing results preserves the chosen conversation when possible, and copying asks the system to keep text after exit.

## Existing coverage and differences

BlindPilot already provides model details, agent conversations and hand-offs, Ask Aside, branches, retries, history search, groups, exports, backups, changed files, task lists, connected tools, local instructions, account limits, usage, speech, links and Remote Control. Other Machines remains available. AIChat removed its analogous command. A Claude listing can include sessions on the current computer.

BlindPilot keeps separate Agent tabs, saved history and Chat mode. There is no single live catalog of every desktop, Cowork, archived and terminal session. Filters operate on the information each view has. Express covers open Agent tabs. History keeps the existing scan limits. Custom column ordering for whole messages and the single-list navigation model remain outside this adaptation.

A loop gets a ten-minute grace period. A cron job or monitor can retain the process for up to seven days from creation. BlindPilot reports the cron expression and leaves scheduling to Claude. A completed one-shot job or monitor may remain listed until cancellation or expiry. Remote Control hours take precedence over a longer wait. These extensions do not apply to API credits. A closed tab, a sleeping computer or a terminated CLI can prevent a check.

## Verification

Regression coverage lives in tests/test_claude_waits.py, tests/test_express.py and tests/test_history_sort.py. Local NVDA spoke the Express sample title, provider, state, new reply and preview. It read the checklist state, read-only count and both Preferences values. The Claude event checks use simulated streams. They do not exercise a signed-in phone or a live scheduled job.
