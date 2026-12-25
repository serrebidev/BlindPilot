# Command Code audit, 2026-12-25

Command Code 1.100.3 (npm `latest`) on Windows. The real CLI was driven through
the real `CommandcodeWorker` in a private home, against a local stand-in for the
model service.

## Fixed

1. **PowerShell ran without permission.** Print mode blocks file changes and
   commands unless `--yolo` is given, but its list leaves out the `powershell`
   tool. In Default, Accept Edits and Auto it ran anything. The tool is switched
   off in those modes with `COMMANDCODE_POWERSHELL_TOOL=0`. Plan and Don't Ask
   refuse it themselves.
2. **A blocked tool** was explained with advice to pass `--yolo`. It says which
   file or command was blocked, and once a turn that only Bypass allows it.
3. **The console's slash commands were missing.** 1.100 dropped them from
   `--help`. They are read from the console's own `/help`.
4. **The window froze** for up to six seconds at the first slash command in a
   folder, and at `/help`. Both ask from a worker now.
5. **Every console command left a hidden `conhost.exe`** until BlindPilot closed.
6. **Console output lost its spaces** once it scrolled: "/initInitialize".
7. **The npm wrapper** goes through cmd.exe: its line limit, and `&` and `%` in
   folder names. Node is started with the CLI's script itself.
8. **Errors** were said twice, with a warning about a todo mod added to each, and
   signing in was explained as `cmd login`, which on Windows is something else.
9. **New events** (`api_retry`, `notice`, `run_error` and others) were read as
   their bare names. Retries say why; the ones with nothing to say are silent.
10. **A background agent** ends with its turn but stayed listed as running, and an
    agent's steps did not name the command or file.

## Checked and right

Two turns, resuming, a lost conversation, thinking, files, commands, a failing
command, agents, an unknown and a refused effort, compacting, Stop during and
just after the start, a permission rule in Bypass, an empty answer, a lost
connection, rejected sign-in, rate limit and server error, models, the agent's
commands, and `/status`, `/usage` and `/context` in the console.

## Not done

- Accept Edits cannot accept edits. `--yolo` with `--permission-mode auto-accept`
  lifts the block, but then commands run unasked too.
- Stopping the first reply of a conversation loses that message: Command Code had
  not saved it yet. BlindPilot says so at the next message.
- Background commands and agents end with the reply that started them.
- A finished turn on a real model: the account has no credits, and Command Code
  then refuses its free models as well. No live turns on macOS and Linux.
