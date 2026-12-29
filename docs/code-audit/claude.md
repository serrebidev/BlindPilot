# Claude Code audit, 2026-12-25

Claude Code 2.1.358 (npm `latest`) on Windows, driven live through the real
`ClaudeWorker` on Haiku and Sonnet, with the raw stream recorded.

## Fixed

1. **Switching between the subscription and API credits did nothing while the
   tab's process ran.** `can_serve` did not compare the key, so the process went
   on charging the account it was started with. The Chrome preference had the
   same gap.
2. **Plan mode could edit files.** An approved plan leaves plan mode inside
   Claude Code. BlindPilot still remembered "plan", so choosing Plan again for
   the next message sent nothing. The mode Claude Code reports is kept now.
3. **A background turn that never ended.** Any event between turns started one,
   a plugin's status line included. Only events that belong to a turn do now.
4. **Limits were not recognised.** "You've hit your session limit" and the other
   named windows matched nothing, so waiting for the reset did not start.
5. **Failures**: a failed request was read twice and counted as finished; a lost
   conversation said only "Claude Code returned an error"; a rejected API key
   told the person to sign in.
6. **"Refused" for a command that ran** and printed "Permission denied", with a
   note about Bypass. Claude Code's own `permission_decision` is read now.
7. **Thinking was silent.** Blocks arrive empty without
   `--thinking-display summarized`. It puts the first words of an answer that
   needed thought about half a second later; the turn takes as long as before.
8. **A subagent's answer** was read with the frame meant for the model, and
   `/review` opened a second, nameless subagent row.
9. **The command list** offered `/login`, `/logout`, `/memory`, `/pr_comments`
   and `/release-notes`, which do not exist in this mode.
10. **"The input line is too long"**: `claude.cmd` goes through cmd.exe and its
    8191-character limit. The program the wrapper names is started itself.
11. **A finished `/compact`** was reported as a turn that said nothing. It, and
    an automatic one, say how far the conversation shrank.
12. The current model was read with a backtick in front of its name.

13. **A request Claude Code takes back** (`control_cancel_request`, for example
    one answered through Remote Control) left its dialog open. It now closes,
    and no answer is sent. Tested with a stand-in process, not Remote Control.
14. **A stream that restarts partway** repeated or lost part of the answer in
    speech. Only what was not yet said is read.
15. **A JSON line that is not an object** ended the reader. It is skipped.

## Checked and right

Two turns on one process, resuming, Stop and the next message, questions,
approving and denying a plan, a foreground subagent, a background command with
its output and its late turn, `/cost`, `/context`, `/compact`, `/init`,
`/review`, an unknown model, putting files back, the model, effort and agent
lists, and the usage, context and task controls.

## Not done

- Not run: Remote Control, a real plan limit, a working API key, and live turns
  on macOS and Linux.
