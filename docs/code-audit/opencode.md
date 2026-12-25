# opencode audit, 2026-12-25

opencode 2.6.7 (npm `latest`) on Windows. The real server was driven through the
real `OpencodeWorker` in a private home, against a local stand-in for the model
service, and once with a free model.

## Fixed

1. **Answers were silent until each part was finished.** `session.text.delta` is
   read now, a sentence at a time, and before the tool that follows it.
2. **Permission requests were declined unasked** in Default and Accept Edits, and
   a decline ended the reply. They go to the permission dialog, with the change
   for an edit. A no carries its reason, so the model goes on without the tool;
   that also holds for Plan and Don't Ask.
3. **An agent's own agent, and an agent given more work,** were not followed. A
   permission request or question from one waited for ever.
4. **Lists were empty just after opencode started** where plugins are installed:
   no models, no commands, and Plan mode failed with "no plan agent".
5. **A conversation opencode no longer has** failed at every message. A new one is
   started, and BlindPilot says so.
6. **Files attached to a slash command** were not sent.
7. **Context size** was never shown. The tokens and the model's window are read.
8. **Smaller**: retries did not say why, automatic compacting said nothing, a
   search named the folder instead of what was searched for, and a question was
   announced twice.
9. **`opencode models`** went through `opencode.cmd` and its line limit.

## Checked and right

Two turns, files, commands, a failing command, a background agent and its result,
questions answered and dismissed, steering, Stop during and just after the start,
Plan, `/init`, a lost connection, rejected sign-in, credits, server errors, an
empty answer, an unknown model, providers and the model list.

## Not done

- opencode's "always" answer is not offered: it is saved for the whole project.
- Compacting was not finished live: the stand-in's summary was refused.
- No live turns on macOS and Linux.
