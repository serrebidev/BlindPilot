# Codex audit, 2026-12-25

codex-cli 0.180.0 (npm `latest`) on Windows. The real app-server was driven
through the real `CodexWorker`, against a local stand-in for the model service
so that no plan usage was spent.

## Fixed

1. **BlindPilot could sign a ChatGPT-plan account out.** Checking limits started
   a short-lived Codex on that account and stopped it while it was renewing the
   sign-in. The old single-use token was spent and the new one never saved.
   Limits are now asked of Codex's own login, which is where the figures come
   from anyway, and stopping Codex waits for a renewal to finish.
2. **`/compact` could wait for ever.** Resuming repeats the previous turn's token
   count, and that turn was taken for the compaction. Goals and `!` commands had
   the same risk.
3. **Agents were invisible on current models**, which report them as
   `subAgentActivity`. An agent's approval request was declined unheard.
4. **Questions on current models opened no dialog.** They come as a message that
   does not wait. They are asked when the turn ends, and the answer starts the
   next turn. A message typed meanwhile counts as the answer.
5. **Stop straight after the first message** broke the next one with "no rollout
   found": the conversation was remembered before Codex had saved it.
6. **Accept Edits declined every command** that needed approval, without asking.
7. **`/usage reset` said "No banked Codex resets available"** when Codex had not
   answered at all.
8. **Approving a file change** named no files. The files and the change are shown.
9. **Results** read a file change as `{'type': 'add'}: path`, said nothing for a
   failed command without output, and never said where an image was saved.
10. **Commands** were read with the whole path of the shell around them.
11. **Answers**: several messages ran together, and a reconnect repeated the part
    already written.
12. **Errors** were read as raw JSON, a rejected sign-in did not say what to do,
    and a reconnect did not say why. An empty turn finished in silence.
13. **Resuming** loaded the whole history before every message.
14. **The plugin list never opened** where OpenAI's catalog is available: it holds
    about 18,000 plugins, and `codex plugin list` does not finish. The app-server
    is asked instead. Of that catalog, the installed and featured ones are listed.
15. **The sign-in check and `/mcp` sign-out** went through `codex.cmd`, and so
    through cmd.exe and its line limit. `codex.exe` is started itself.

## Checked and right

Two turns on one process, streaming, commands with approval, Plan and leaving
it, Ask questions, web search, steering, Stop before, during and just after a
turn starts, `!` commands, `/review`, goals and pausing them, forks from the end
and from an earlier message, rename, archive, unarchive, delete, a conversation
that no longer exists, background terminals, the MCP, app, hook and import
lists, config, features, skills and models. A real turn at the real weekly limit
is recognised, and the wait ends at the time Codex gives.

## Not done

- Questions are asked when the turn ends, not while Codex is still working.
- Not run: a finished turn on a real model (the plan was at its weekly limit),
  a signed-in ChatGPT-plan account, spending a banked reset (there were none),
  and live turns on macOS and Linux.
