# Changelog

Release history for BlindPilot, newest first. Entries are short by design. The reasoning behind each change is in the commit messages.

## v0.86.2 - 2027-01-01

Expanded Italian and Polish translations across Chat, desktop import previews, bug reports, computer use, Remote Control, Brynify, and voice prompts.

Codex automatic review decisions are now tagged structurally (`auto_review`) instead of matched by English text, so they appear in Decisions in every language.

Guarded `SessionPanel.focus_prompt` against deleted panels when a queued `CallAfter` runs after closing a tab or window.

## v0.86.1 - 2027-01-01

The v0.86.0 tag did not ship. A shutdown test now isolates Git subprocesses on Windows.

Installed agents update automatically after startup and every six hours. A Codex model refusal triggers an earlier check. Running turns and updates wait for each other. Preferences, Agents includes an opt-out. Manage Backends offers manual updates for all eleven agents. Hermes uses its own update command. SerrebiOS-managed tools stay with the system updater.

Italian and Polish now cover over 5,000 messages each, including Chat, backend status, setup, help and permissions. Dialog actions and menu placement no longer depend on English labels (#163).

Chat saves interrupted answers, preserves provider reasoning across follow-ups, supports longer Claude replies and prompt caching, reports usage and DeepSeek balances, and saves compaction settings. Added searchable models, thinking effort, code block copying, sound cues, sentence-by-sentence speech and optional titles.

Claude Code handles connected tool forms and website requests, reports retries and sign-in problems, names requesting subagents and shows context details. Added edit summaries, Changed Files outside Git, a starting branch choice for new worktrees, and shifted number shortcuts on Linux. See the [comparison notes](docs/desktop-review-0.86.md).

## v0.85.3 - 2027-01-01

Polish interface translations added (HubertMeyer, #161). Claude Code conversations with transcripts over 64 MiB now open from Recent Conversations, with search, export and the task list working again; the transcript is read on a worker thread, never the GUI thread (HubertMeyer, #162). Not checked with a screen reader.

## v0.85.2 - 2026-12-31

A copy installed by the SerrebiOS DNF package has `.release-tag` beside the program and leaves updates to DNF. Before, BlindPilot's updater asked for the administrator password and replaced files that belong to the package.

## v0.85.1 - 2026-12-30

Codex retries live model discovery after a bundled fallback. Chat refreshes OpenAI models as well as ChatGPT models and keeps account capabilities separate. OpenAI Chat Completions sends GPT-6 output limits as max_completion_tokens. Responses keeps the chosen effort when only summaries are refused. Codex API credit estimates include Astra 6.3 long-context rates.

GTK 3 combo boxes have no letter search. `letter_choice.py` puts a wx.Choice that has one in place of the plain one on Linux. An open list is a GtkMenu whose keys wx never sees, so a GTK key snooper handles those.

## v0.85.0 - 2026-12-30

The slash command picker is grouped into Everyday commands, More commands, and Skills and your own commands, with a search through all of them; it was one list of up to 200. For Claude Code it now reads the `commands` of the `initialize` answer, so built-ins such as `/goal`, `/recap` and `/code-review`, skills and project commands are listed.

Commands that only an agent's terminal can do (`/copy`, `/diff`, `/effort`, `/export`, `/fork`, `/help`, `/login`, `/mcp`, `/memory`, `/permissions`, `/plan`, `/rename`, `/rewind`, `/settings`, `/skills`, `/tasks`) now open BlindPilot's own version instead of being refused or sent as text. `/prompts` opens Saved Prompts with every backend. A user's skill or command of the same name takes precedence once the list was read.

Every command in the "/" lists of Claude Code 2.1.358, Codex 0.180.0 and Muse Code 1.5.5 is now listed; a test holds the three lists. Those that need the terminal itself are in a group of their own and offer to reopen the conversation there, as do `/terminal` and Conversation, Send and Export. The tab lets go of its agent process first, so two never write one conversation. Claude Code, Antigravity, Gemini and Copilot take `/add-dir`. muse.ai schedules show their recent runs, and Account shows the avatar.

Menus: Options, Live Activity holds the four live-activity items. Model, muse.ai has submenus for chats, connections and account, down from 19 items to 9. Chat's message menu has Compacting. No command was removed, and no two items in the muse.ai menu or Chat's message menu share an access key.

From a comparison with The Chat Place 0.6.9 and 0.7.0 (`docs/aichat-parity-0.7.0.md`): topics, each a separate agent conversation in one tab; favorite messages; editing and reordering queued messages; the share of tokens read from cache in Session Status; repositories from your organizations in From GitHub; keyboard shortcuts of your own, kept by the command's English name in `shortcuts`; five more sounds and one list to hear and change them all; scheduled backups; the parts and order of list lines; instructions and a Claude output style per tab. Preferences can start sessions with the last model and effort, and Codex sessions in Plan mode.

Claude Code keeps the appended system prompt a conversation began with and ignores a new one on `--resume`. A tab's changed instructions therefore go beside each message, in a `<system-reminder>` block that history leaves out.

A Codex tool's sign-in page is named and confirmed before the browser opens. Automatic review decisions for subagents are said and offered in `/approve`, and Decisions lists every one.

Dialogs: Yes and No questions on Windows can be left with Escape, which means No; Windows' own box ignores Escape there. Close and Cancel are worded one way and have no access key, windows that drop changes say Cancel, titles match their menu items, and controls shown together no longer share an access key.

## v0.84.1 - 2026-12-30

Tagged but not published on its own; these changes ship in 0.85.0.

OpenAI refuses GPT-6.3 Astra to an older Codex with "not supported when using Codex with a ChatGPT account", which reads as a limit of the plan. That failure now names the version of the running app-server and the path it was started from, and points to Model, Manage Backends, Update Codex.

Chat re-reads a ChatGPT-plan account's models once per run in the background. A default model missing from the saved list is selected when the new list has it, unless another model was picked. GPT-6.3 Astra has a price in the API credits table.

Remote watch replies carry a hash of the message history. An answer regenerated or a message edited in place keeps the message count, so a watching computer went on showing the old text; a mismatch now sends the messages again. Both computers need this version. In Chat, Delete stops if a remote message started a reply while its question was open, and an edit saved at that moment no longer drops the row the reply streams into. muse.ai windows clear their status text when a step is done.

## v0.84.0 - 2026-12-28

Model, muse.ai gains Chats, Search Messages, Messages in This Chat, Files in This Chat, Activity, Connected Services, Mail, People, Spaces, Devices, Travelers, Voices and Account, each a list with an Actions button and context menu. Schedules can be paused, resumed and deleted; the feed takes reactions, new instructions and a request for a new one; goals show their activity. muse.ai messages take attachments up to 25 MB a file and can reply to one message.

Stop now sends muse.ai a cancel instead of only ending the wait. A message is not sent again after a sign-in renewal unless the chat shows it never arrived, callers at the same moment share one renewal, and a goal without a description is no longer edited as "None". Loading no longer disables the list in muse.ai windows, which had moved focus to Close on Linux.

Claude Code: a request withdrawn with `control_cancel_request` closes its dialog and gets no answer, a restarted stream is read once and whole, and a JSON line that is not an object is skipped instead of ending the reader.

## v0.83.2 - 2026-12-28

On Windows, BlindPilot now announces when it opens in the background. If Windows blocks a second launch from bringing the existing window forward, BlindPilot tells you how to switch to it with Alt+Tab.

Options now offers relative and absolute message times in both modes. Chat can compact at a percentage of an estimated context window. Chat queues text sent during a reply. Ctrl+Shift+Backspace takes the last queued message back. Delete and Shift+Delete in Chat History remove one message or the rest of the conversation after confirmation.

Agent gains Ctrl+P to pin recent conversations, Antigravity history and previews, and workspace suggestions for Codex and Antigravity. Compact Conversation now reaches the backend without calling itself, including Antigravity.

To share saved Chat messages, open BlindPilot remote, Devices and sharing, and confirm “Include all saved Chat conversations in remote access”. It starts off. View users can read past and future messages. Control users can rename, pin, send and stop. Sending may use credits. Remote users with Control can start a Chat with the default account and model. Send with files accepts up to five files of 20 MiB each. Remote sessions gain conversation actions and a confirmed option to remove another computer from your account.

## v0.83.1 - 2026-12-28

muse.ai sign-in refreshes automatically now: when `muse-cli` reports expired or missing cookies, or when you choose Sign In in the setup wizard, BlindPilot reads the sign-in from Firefox or from a running debugging-enabled Brave, Chrome, Edge, or Chromium browser (no terminal or `agent-browser` required when that succeeds). Each exported session is checked with `muse-cli status` before it is kept, so a stale Firefox cookie no longer overwrites a working Chromium sign-in, and the previous cookies file is restored if no browser works.

## v0.83.0 - 2026-12-27

BlindPilot’s interface can now be translated. A new localization module picks the language at startup from the system locale, BLINDPILOT_LANGUAGE overrides it, and anything untranslated falls back to English. The main menus and the starting status text go through it. No catalogues ship yet: this is the framework, contributed by dreinn in PR #159, so translations can now land language by language.

## v0.82.0 - 2026-12-26

Answer Detail (Options menu and Preferences, Reading tab) gains "Replies without tools or code": code rows leave the list, and live, completed, system-speech and Express readings skip code entirely instead of naming each block. An unclosed fence at the end of one answer no longer swallows the next answer's reading. Code itself is untouched: search, Ctrl+Shift+B and copying still reach it.

Usage and Spending is renamed Usage Limits and Spending, and each limit line now states the percent left beside the percent used. FreeBuff lines, whose detail already states what is left, do not say it twice.

## v0.81.9 - 2026-12-26

On macOS, computer use raised the target window without bringing its app forward, so a picture could show whatever covered it. The app is now made the front one before a picture or a click, and the action is refused if it does not come forward.

Whether a folder exists is now asked away from the window's thread: in New Session, at startup, in `/add-dir`, and when a past conversation is opened. A network drive that did not answer used to freeze BlindPilot for as long as it took.

While a Command Code console command runs, a message sent in that tab waits in the queue. Before, a turn could start beside it on the same conversation.

## v0.81.8 - 2026-12-26

The rest of the code was read for bugs. In the setup wizard, a sign-in you stopped still reported its result on whichever agent was selected next. A Copilot turn was reported as failed after an error Copilot had recovered from. Claude Code errors whose request ID contained 401 were taken for a sign-in problem. Computer use said a window had disappeared when it was not responding.

API credits limits accepted amounts that could never be reached, and the check for a key that bills a subscription tab ignored `CLAUDE_CONFIG_DIR`. Long reasoning could make a BlindPilot remote reply too big for the server. Folders that are Windows junctions were not recognised when installing Hermes. Permission requests and saved memories showed accented letters as codes.

## v0.81.7 - 2026-12-26

FreeBuff never answered in a tab whose folder is the home folder, or one above it. There FreeBuff first asks for a project folder, on a screen whose Open button takes only a mouse click. BlindPilot did not know that screen, waited two minutes and gave up. It now clicks Open for the folder the tab already has, and if FreeBuff still will not open it, says so within ten seconds.

## v0.81.6 - 2026-12-26

A FreeBuff answer could stop in the middle of a sentence. On Windows, FreeBuff cannot replace its chat file while another program has it open, and BlindPilot reopened that file on every change to FreeBuff's log. When the last save failed, the cut copy was taken as the final answer. The chat file is now opened only when it has changed, and a cut answer is completed from FreeBuff's log. Reopening an old conversation completes it the same way.

A wider look through the code found more. Text in angle brackets, such as `git clone <url>` outside a code span, was dropped as HTML. Recent Conversations ignored `CODEX_HOME` and `CLAUDE_CONFIG_DIR`. In Chat, closing Accounts put the default model back, and editing a profile moved the selection to the first one. A failed Muse or muse.ai update was reported as a success. One slow start of WSL hid the Hermes in it until a restart. Test voice followed by Close left unsaved speech settings in force. An error in one waiting request ended BlindPilot remote's listening.

## v0.81.5 - 2026-12-26

When a model refuses web search tools, BlindPilot answers without web search and says so. That notice used to be spoken once and shown in the status bar, then gone: reading the answer back later, nothing showed that web search had been skipped. The notice now leads with "Answered without web search" and is written into History with the reply, so it reads back with the answer. Retry notices are unchanged: spoken once, never recorded.

## v0.81.4 - 2026-12-25

FreeBuff, Claude Code, Codex, Command Code and opencode were each audited by running the current CLI through the real worker, mostly against a local stand-in for the model service. What was found, fixed and left alone is in `docs/code-audit/`, one file per backend.

Three fixes concern accounts and permissions. Checking Codex limits could sign a ChatGPT-plan account out, because the short-lived Codex was stopped while it renewed the sign-in. Claude Code's Plan mode could edit files when Plan was chosen again after an approved plan. Command Code's block on commands outside Bypass misses its powershell tool, so commands ran in Default, Accept Edits and Auto; the tool is switched off there.

opencode answers are read while they are written, and Default and Accept Edits ask instead of declining. Command Code 1.100 no longer lists its slash commands in `--help`; they come from its console. The npm `.cmd` wrappers are not used for Claude Code, Codex, Command Code or opencode, because cmd.exe limits the length of a line.

## v0.81.3 - 2026-12-25

FreeBuff could not be used on some computers. BlindPilot held each message until FreeBuff's log had one exact line, and FreeBuff writes a different one when it cannot read the computer's ID. The message waited two minutes and then failed as a dropped session. Both lines count now, and a start the log never finishes is sent after five seconds. FreeBuff's status line is no longer read as part of an answer, and a model FreeBuff swaps for another is named.

With automatic installation on, the update check runs as soon as BlindPilot starts. An open conversation no longer holds the installation back; a running task, unsent text, a call or an open window still does.

## v0.81.2 - 2026-12-24

Every send ended by focusing the prompt, also one BlindPilot made itself: a queued or steered message, one passed from another tab, an answer. That took people out of the conversation while they were reading. Focus now moves only for the person's own send, and never while the conversation or the subagents list has it. The guard against focus sliding during a run returns a reader to the conversation, and lets Alt+E through to Permission mode. An activation with nothing remembered keeps a reader in place, and Tab ends the settling after an activation.

## v0.81.1 - 2026-12-24

A reopened muse.ai chat showed a question and its options as one row, because their lines had only single line breaks between them and Markdown joins those into one paragraph. They are separate paragraphs now. A question still waiting for an answer comes back as the same rows a live turn makes, so Enter on an option sends it.

## v0.81.0 - 2026-12-24

Menus, Recent Conversations and the main window were audited for clutter in both modes. The menus are grouped by task and change with the mode and the agent. Recent Conversations opens on the list, then Search, and its actions are one menu; when the list fills under focus, the first row is spoken with the count, because filling it says nothing by itself. Agent and Chat share one Tab order and one F6 cycle, and Attach and Slash became Add to Prompt.

Ctrl+O opens Recent Conversations, with Ctrl+Shift+H kept. Ctrl+S opens a muse.ai side chat in a new tab. Side chats opened without a message went to muse.ai's main chat, because a new tab opens that by itself; they no longer do.

Two search tests failed at random. wx only queues a closed window for deletion, so windows from dozens of tests were freed inside whichever test next ran the event loop, taking over two seconds of its three-second limit, and its late callback was then heard by the next test. Each test now frees its own windows and callbacks. The thread that keeps FreeBuff's consoles hidden also ran on into later tests, two window tests started the installed FreeBuff and left it running, and two Muse tests asked an installed Muse for its real data. All are contained.

## v0.80.2 - 2026-12-24

Tab switching was audited in both modes with key messages sent to the real window. In Chat mode, Ctrl+Tab from outside the strip left focus on a bare panel and said nothing: the handler asked where focus was after syncing the strip, which moves focus into it. The Agent handler already asked first. One open tab is now announced, Shift+F6 passes an empty conversation, and the Mac's own Control key is accepted with Tab.

The updater was audited for copies installed with Setup, using real installers that succeed, stop halfway, and install a version that will not start. Setup takes back only the files it added, so a stopped update left a mix of versions; it now renames the old program first and restores it. This is in the installer, so it also protects updates started by older versions. The update helper keeps a copy as well, for a new version that will not start. The reason for a failure is saved before BlindPilot is reopened, not five seconds after, in both Windows helpers. Files of earlier versions no longer pile up in _internal. Windows on ARM is offered the x64 build, a folder the account cannot write to is refused before closing, and a process that was given BlindPilot's old number is left alone.

## v0.80.1 - 2026-12-23

The updater was audited on Windows and Linux. The Linux copy failed to reopen because the new process inherited PyInstaller's variables from the old one and loaded its libraries; every helper is now started with those reset. An install in /opt came back as root, with files owned by whoever built the archive; the elevated helper now only swaps the folder, and a waiter running as the person reopens it. Both helpers keep files the person put in the folder and put the old version back when the new one does not start. On Windows the relaunch no longer depends on the working folder and is retried, and where PowerShell cannot run, the installer updates and reopens BlindPilot on its own. The version already installed performs an update, so these fixes apply from the update after this one.

Updates can install without being asked about, from a checkbox in the update window, and Preferences turns that off.

From The Chat Place 0.6.8: Usage and Spending for every installed agent at once, with a starting balance for API credits; console output pasted as a code block; links, code blocks, Properties and closing a tab from Express; Preferences in tabs; Send answers asks once about a question nobody has been to, and "None of these" for a list with nothing checked; and a message Codex refused returns to the prompt with its files.

C in the responses list copies the answer alone, without the person's message, thinking and tool steps.

wxPython 4.4.0 on every platform. Linux now takes it from PyPI, which has Linux wheels as of this version.

Muse voice calls on Linux have a remembered volume of their own. They shared the one for `aplay`, which could be close to silent.

Continuing a subscription conversation on API credits counted its whole earlier cost as API spending. The count now starts from what Claude Code saved in the conversation's transcript.

## v0.79.11 - 2026-12-23

On Linux, an install in a folder the account cannot change, /opt being the usual one, updates itself now. The updater used to refuse there and tell the person to unpack the new release themselves. It now runs the same install helper as root through pkexec: the download and its SHA-256 are verified first, unprivileged, and the elevated helper only ever moves that verified tree into place. Declining the authorisation prompt, or having no pkexec, leaves BlindPilot open with the old refusal. After the swap, BlindPilot reopens as the person who authorised the update, not as root. This build was installed onto the laptop's /opt through that exact path before release.

## v0.79.10 - 2026-12-23

On Linux, BlindPilot's own voice speaks through Linda. With no voice chosen in BlindPilot, its announcements and spoken responses go to `linda say`, the command Linda offers other programs, so they are heard in Linda's voice at Linda's rate, the same speech as everything else on the machine, following Linda's settings as they change. When Linda is not there, or reports that nothing was heard (its exit codes 2, 3 and 4), Speech Dispatcher speaks that utterance instead, as before. A voice chosen in BlindPilot is a Speech Dispatcher voice and still chooses Speech Dispatcher, with BlindPilot's rate and volume. Speech failures are written to the log now instead of being swallowed silently; the words themselves are never logged.

A muse.ai voice call that produced no sound left no trace anywhere: the call engine's stderr went to DEVNULL and nothing about the call was logged, so the failure could not be diagnosed after the fact. The engine's output now appends to muse-call.log in the log folder, and the main log records the call's states, how it ended and the engine's exit code. The call audio path itself (the engine's ALSA player into the session's default sink, through its echo-cancellation devices) was exercised on the laptop and verified to reach the output at full level, so the next silent call will arrive with the engine's own account of itself.

One Linda-side finding, not fixed here: on the laptop, `linda say` currently exits 3 because the reloqC synthesizer module is not importable in the say mode's process, although the running Linda speaks with it. Until that is fixed in Linda, the Speech Dispatcher fallback (whose default module is reloq, at Linda's rate) is what actually speaks on that machine.

## v0.79.8 - 2026-12-23

JAWS users hear live announcements again. The screen-reader speaker is built on BlindPilot's announcement worker thread, and that thread never initialized COM. The COM-based outputs (JAWS, SAPI, Window-Eyes) cannot be created on such a thread, so accessible_output2 dropped them while scanning for a reader, and only the DLL-based outputs survived the scan. NVDA's controller client is a plain DLL, so NVDA users heard everything; a JAWS user, with NVDA not running, heard nothing at all while work was happening. The announcement worker now initializes COM on its own thread before the first line is spoken. Not yet heard with a real JAWS: there is no JAWS on the test machine, so the fix is proven with SAPI, the other COM output, which failed the same way on a bare worker thread and works once the thread initializes COM.

## v0.79.7 - 2026-12-23

Steering a muse.ai conversation whose turn is running on the server now works: the message queues and goes out when the current work ends. Before, it fell through to a worker steer that muse.ai does not have, was dropped, and announced "The run already finished" while the run was still going.

The muse.ai approvals check keeps the failure's own words now (exit code and stderr), and one failed check no longer raises the "approvals could not be checked" row: only three failures in a row do, so a transient muse-cli hiccup stays silent.

## v0.79.6 - 2026-12-23

C in the responses list copies the whole response the row belongs to. It used to copy only the paragraph under the cursor, which is not what anyone reaching for a copy key wants; the single row is still available on Shift+C.

## v0.79.5 - 2026-12-23

A voice call fills the responses list while it happens. 0.79.4 looked for the words in the chat's history, but muse.ai puts nothing of an answer there until it has finished speaking it, and BlindPilot did not look at the chat until then either. So what you said arrived late, together with the answer. Now the open main chat follows the call from start to end through muse.ai's live stream: your words appear when you stop speaking, and the answer appears phrase by phrase as it is spoken. The answer's last row grows in place, and your position in the list does not move.

- Each thing you say in a call starts a response of its own, so copying or jumping to a response gives that answer, not the whole call.
- The call shows in the list even with live activity turned off.
- The working sound does not play during a call, and the last answer is not read again after you hang up.
- An answer you interrupt is not shown twice.
- A message you type during a call is sent after the current answer, not after the call.
- A reopened muse.ai chat that was still waiting for an answer no longer shows your last message twice.

## v0.79.4 - 2026-12-23

A voice call is quieter, and its list is complete. Two speech paths the 0.79.2 call gate did not cover are closed: status announcements such as Receiving response were spoken over the call, and the responses list was read out as it updated, including through the separate system voice for finished responses. While a call runs, only the conversation itself speaks: the assistant's replies in the call, the greeting, and the farewell. Everything else waits in the list and on the status line, and normal speech resumes when the call ends.

Both sides of a call now reach the responses list. What you say in a call appears as your own messages, in order, including the first thing you said; before, only the assistant's responses ever landed. And an assistant response enters the list as it is spoken and grows in place as the turn goes on, instead of appearing only once the speech finishes.

## v0.79.3 - 2026-12-23

Fixes found by reading the files the last audit had not reached:

- Agents: Antigravity turns no longer end ten seconds late, a conversation it cannot reopen is announced, and it updates with its own updater instead of npm. Stop works while an opencode 2 turn is starting, and one slow start no longer makes opencode 2 pass for version 1. A `!command` in Codex leaves the prompt after it runs.
- Responses: a row whose text changes in place is updated in the list and the text view. The Commands view lists running commands. A new conversation drops the old search filter and claude.ai address.
- History: one damaged store no longer hides every other agent's conversations. What Agents Know refuses to save over, or delete from, a file that changed since it was opened. Changed Files shows lines that begin with `-- `.
- Sessions: a cancelled GitHub clone is not taken for a finished one, a worktree of a big repository has ten minutes instead of failing early, and the model picked for a worktree session is used. A model you typed survives a refresh of the list.
- Windows: leaving a muse.ai approval opened from the list leaves it unanswered instead of denying it. Setup does not jump forward when sign-in finishes after you pressed Back. The desktop shortcut goes to the real Desktop folder.
- Sign-in: paths with spaces work on a Mac, and Linux uses a terminal Orca can read, such as mate-terminal, before xterm.
- Linux, checked with Linda: after a jump in any list, the arrow keys go on from the row jumped to, not from the old one, and the row is read. A question opens on its choices, not on Send answer. API Credits no longer freezes the window while a locked keyring asks for its password. Open Sessions, Custom Cue Sounds and Run as agent read their first item or name.
- Model and Effort opens again for Claude accounts whose plan does not include Fable. It failed without a word.
- Chat: the model order applies to every tab, and installing an update asks first when a Chat tab is answering or holds unsent text.

## v0.79.2 - 2026-12-23

A voice call is no longer interrupted by BlindPilot itself. A question a backend asks while a call is running does not open its dialog over the call: it is announced, written into the responses as a notice with its options spelled out, recorded with the decisions, and left unanswered for the backend, so it can be read and answered in words once the call is over. And while a call lasts, the event stream (notices, tool steps, results, thinking) is not read out over the conversation; it waits in the list and on the status line. The assistant's own words, and the call's own announcements (the greeting that says how to hang up, the farewell), still speak as before.

## v0.79.1 - 2026-12-23

muse.ai's activity lines (what it says it is doing, such as a web search's Found 19 web results for ..., the task it started, and each command as it runs and finishes) are spoken announcements only now, not rows in the message list: one sat under the answer it belonged to, where only messages belong. The status line still follows the work while it runs.

## v0.79.0 - 2026-12-23

Call Muse. Ctrl+Shift+G, or Projects, Call Muse, starts a voice call to muse.ai from any tab, and the same key hangs up. BlindPilot says when it is calling, connected, and why a call ended. The first call installs voice support for muse-cli, in a way its updates keep, and BlindPilot does not update muse-cli during a call. Voice Input is off during a call, and closing BlindPilot hangs up. On Windows, muse-cli 0.3.35 hangs at "connecting" because its input blocks numpy from loading; BlindPilot starts it so that it doesn't.

On a Mac, BlindPilot could not be quit after closing the backup window: Command+Q and Quit did nothing. The windows for importing a conversation, kept transcripts, usage, tools, the queue, sound packs, cue sounds and system speech had the same fault. They removed themselves without ending their modal state, which macOS then kept.

An audit of the rest of the application:

- Speech: Stop now silences the independent voice, which kept talking because every engine speaks in the background. Test voice, voice replies and "Speak here" use the chosen voice, rate and volume when the general switch is off.
- Queue: a failed turn with nothing queued no longer holds back messages queued later. Removing a queued message removes the one you chose, even if another was sent while the window was open.
- Sounds: a custom or sound pack Error sound is played. A new send sound also applies while tabs use different backends. On Windows only WAV files are offered, since nothing else ever played. Damaged and password-protected packs say so.
- Settings: a settings file locked by another program is no longer replaced by one holding only the last change, and the API credit totals and limits are not reset.
- API credits: Opus 5.6 and Sonnet 5.6 have their own prices.
- Chat: compacting keeps the profile's system prompt and any earlier summary. Pasting from Excel or Word pastes the text, not a picture, in agent tabs too. OpenAI answers cut off at the length limit say so. Saved Conversations lists more than 500. A conversation whose account was deleted offers the models of the account that takes over. max_tokens in custom request fields works for Claude.
- Accounts: turning a ChatGPT plan account into a custom server no longer sends the ChatGPT sign-in there as its key. A cancelled edit no longer leaves an unsaved name in the list.
- BlindPilot remote: redoing or editing a message from another computer keeps the draft and files in the tab here, and sends the message's own files.
- Connected Tools: Open config folder opens the selected server's folder, on every platform.
- Session links opened on macOS and Linux could be lost while BlindPilot was running.

## v0.78.18 - 2026-12-23

A muse.ai question you answered in your own words no longer keeps its options at the bottom of the message list. muse.ai never marks such a question as answered, so BlindPilot took it for one still waiting. It now stays with its message and says you answered in your own words. This also covers answers typed in the muse.ai app, and reopened chats.

## v0.78.17 - 2026-12-23

An audit of muse.ai, Hermes and opencode.

- muse.ai: a turn no longer ends on "let me look", and an answer that quotes an earlier message now ends it instead of leaving the tab working for up to an hour. An old unanswered question no longer hides new messages or is asked again on every send. Messages keep their order, one still being written is not lost, and sent files are named. A message that arrived is no longer reported as refused. Messages up to 60 KB can be sent (Windows stopped at 32 KB), and ones starting with a dash. A chat that cannot be read says so instead of opening empty. Schedule history uses local time.
- Hermes: a reopened conversation can be reopened again, and takes the picked model. Background work that reports between messages is no longer taken for the answer to yours. The history list leaves out Hermes's internal sessions, names untitled ones, and finds older conversations in a folder. A lost connection is reported at once.
- opencode: reopened opencode 2 conversations show the answers. Bypass permissions no longer saves permanent grants in opencode, and a relative data folder works.

## v0.78.16 - 2026-12-23

An audit of backup, restore and kept transcripts. v0.78.15 was tagged but never published; its fix is in this release.

- Backup: large backups restore again (they were held to limits meant for imported conversations), and archives no longer pass through memory. A message saved during a backup no longer fails it. Credentials in custom HTTP headers and the remains of deleted chats stay out. Saving over an existing file asks first, and a cancelled backup says so.
- Restore: the live database is never missing, even for a moment, and a failure puts both files back. A backup without settings no longer resets them, and a damaged database can be restored over. An account whose number belongs to another service here gets a new number, so it cannot use that service's API key. Open chats start afresh instead of writing into another conversation. The remote sign-in identity of another computer is not copied.
- Kept transcripts: two tabs finishing together no longer lose one from the list. SQLite histories (Hermes, opencode) are copied consistently instead of torn. A growing transcript keeps its newest copy instead of one per turn. A restored copy never replaces a live one of the same name, and a kept list cannot name files outside its folder.

## v0.78.15 - 2026-12-23

Back Up BlindPilot now works when Chat mode was never used. The backup expected Chat's database, which only Chat created, so it failed with "no such table: accounts" for anyone who had only used the agents. It now creates the empty database first, which also repairs the empty file a failed backup left behind.

## v0.78.14 - 2026-12-22

The newest muse.ai decision now sits at the bottom of the message list, after the latest message, in live chats and reopened ones: its rows were appended under the message that carried it, so later messages landed below the question and its options. Older decisions stay with their messages. The muse.ai connection and progress lines (Connecting to muse.ai., Waiting for its reply., and their like) are spoken announcements only now, not rows in the list. A response's header row now announces the words the response begins with instead of only its number, and a streamed response's header updates in place as its text lands.

## v0.78.13 - 2026-12-22

A muse.ai answer posted while its chat sits open (sent from the phone or the browser, or follow-up work after an answer) now reaches the conversation within a few seconds instead of five to ten. The open tab checks for new work every three seconds instead of ten, a follow takes an already-finished answer on its first read instead of spending two poll cycles agreeing on it, and a follow ends at once when the live stream has already delivered the answer.

## v0.78.12 - 2026-12-22

A muse.ai decision in a reopened chat now reads as its question and options instead of the raw placeholder token. Loading a chat used the flattened history, which carries the token and not the choices; it now reads the raw history, so the options are spelled out under the message, and a decision that was answered shows its pick marked as answered.

## v0.78.11 - 2026-12-22

muse.ai decisions are now choices you can pick in the conversation. When muse.ai asks a question with options, the options appear in the list after its message, and pressing Enter on one sends it as your reply. A decision answered on the phone or the web shows as answered here, and opening a chat muse.ai is waiting on shows its question.

## v0.78.10 - 2026-12-22

muse.ai content reaches the conversation sooner. While the agent works, the chat is read every two seconds instead of five, so a status update lands a few seconds after muse.ai posts it instead of up to ten. After an answer, an open tab checks for follow-up work every ten seconds instead of thirty. Approval checks no longer run before every read: they run on a turn's first read and every fifteen seconds after that.

## v0.78.9 - 2026-12-22

Moving into the responses list of an agent session, muse.ai and every other backend, now lands on the start of the latest message on the first visit, and again when a message has arrived since you left. Otherwise it returns you to the row you left. It used to start on the top row. The Chat list, which 0.78.8 moved to your latest sent message on every entry, now keeps your place by the same rule, and switching to another window and back no longer moves you.

## v0.78.8 - 2026-12-22

Tabbing or Shift+Tabbing into the message list now lands on your latest sent message instead of the top of the list. Nothing positioned the cursor when the list took focus, so it sat on the first row and the whole conversation had to be arrowed through to get back to the present. A group showing none of your messages lands on its last row, and the read view and history edit still return to the item they opened.

## v0.78.7 - 2026-12-22

A muse.ai turn now ends the moment its reply is complete. The turn used to stay open until the whole chat had gone quiet, so a finished reply could sit out of the responses list with the tab still showing muse.ai as responding while the agent carried on with follow-up work. Anything muse.ai posts after its answer is still followed, by the window's idle watch.

## v0.78.6 - 2026-12-22

muse.ai setup now completes the Chrome sign-in path (Maria's report): installing muse-cli also installs agent-browser, the reader muse-cli copies a Chrome sign-in through on Windows and Linux, through the portable Node and managed npm prefix the npm backends use. The setup wizard's muse.ai sign-in page gives the steps each browser actually needs, including Chrome's remote-debugging switch, and the muse.ai sign-in terminal stays open so its result can be read and the command run again in the same window.

## v0.78.5 - 2026-12-22

The responses list and the Chat history list keep their names when Left and Right switch message groups. Since 0.76.0 the group was added to the control's name, so a screen reader announced a different control whenever focus landed on the list after a group switch. The group is still announced on the switch itself. Regression tests pin both names.

## v0.78.4 - 2026-12-22

Bug-fix release. Chat tool calls keep arguments streamed without a call id, so web search gets its query. OpenRouter reports a balance. Home on an empty list no longer raises. Kept transcripts survive backup and restore and no longer overwrite each other, and the remote sign-in stays out of backups. BlindPilot remote delivers finished answers, keeps conversation ids stable, does not reopen a dismissed prompt, survives dropped connections, and refuses unknown access levels.

## v0.78.2 - 2026-12-22

BlindPilot remote is the new name for the remote-sessions menu and windows (the service behind it is still a Brynify account). Registration, sign-in persistence, and the remote conversation window now work against a real Brynify account: registering a computer sends the device id the server requires and reads its nested reply, a successful sign-in actually saves its token, and the remote window opens laid out at its intended size instead of as a blank frame. The devices dialog opens at its intended size with the Register button visible, a failed remote send puts the typed message back for a retry, and forgetting your own device no longer makes the server resurrect it as an empty stub.

## v0.78.1 - 2026-12-22

Brynify remote sessions: sign in, register this computer, listen, and drive its conversations from other computers and the Android app (watch, send, stop, answer prompts; View sharing is watch-only). System Speech gains 32-bit SAPI voices on Windows through a helper process and Prism voices on all platforms.

## v0.77.0 - 2026-12-22

Antigravity runs over ACP (agy acp) instead of print mode. Permission questions are answered mid-turn: bypass allows for the session, accept-edits allows once, plan refuses, and other modes ask the person. Sessions resume over ACP, and an unknown stored session opens fresh instead of failing.

## v0.76.1 - 2026-12-21

Long conversations now append streamed rows without rescanning history. Message lists use bounded previews and Enter opens full text. Chat gains message groups, pinned and renamed conversations, paste and drop attachments, response speech choices, optional automatic compaction, and four built-in providers. Antigravity reports quota windows. Worktree creation handles application shutdown safely.

## v0.75.1 - 2026-12-21

Limit recovery recognizes more backend error formats and prefers exhausted allowances when scheduling a retry. Codex checks the current preferences after fetching usage, ignores model-specific limits for automatic spending, and reports the reset outcome once.

## v0.75.0 - 2026-12-21

Coding sessions can switch once to another signed-in backend on credit exhaustion. Preferences controls automatic sharing of the request, attachments and recent context. Stop cancels the check. Limit recovery preserves drafts and partial Claude replies. Windows handles supplementary Unicode characters in long rows, and screen reader navigation avoids copying the transcript. Command Code quick routing drops the retired Muse Spark contributor model.

## v0.74.2 - 2026-12-19

Microsoft Store copy: the config and data folders are created outside the package, so Node and the agents BlindPilot installs can see their files. Codex on a ChatGPT plan gets its token through an execution alias, because other programs cannot start a Store app by path. The desktop shortcut uses the app id. Check for Updates opens the Store's updates page and the startup check is off, because the Store updates that copy.

## v0.74.1 - 2026-12-19

On Linux, Claude Code sign-in no longer runs `claude auth login` hidden, whose "paste code here" prompt never reached a field the wizard could offer, leaving nowhere to type the code. The wizard now opens plain `claude` in a terminal (Enter, then 1 and Enter, then 1 again), which runs the browser approve/deny flow, and watches `claude auth status` until the sign-in lands. Other platforms keep the code flow.

## v0.74.0 - 2026-12-16

Recent Conversations gains saved category filters and export of the displayed set. Express adds live refresh, sorting, filters, new reply markers, copy and Properties. Claude subscription tabs can stay open for Remote Control, scheduled checks and watches. Peer messages name the sender. Stop disconnects an idle waiting tab. See [the AIChat comparison](docs/aichat-parity-0.6.7.md).

## v0.73.2 - 2026-12-16

Linux fixes from a live Orca run in WSL. The frozen build no longer leaks its bundled library path to programs it starts, which had system curl dying on a missing symbol so Setup's Install Claude Code reported success with nothing installed. Orca now reads the text of wx message boxes, whose labels wx makes selectable and Orca then skips, so voice confirmations, the speech model download question and Computer Use approvals are heard in full. The Voice Input and Computer Use dialogs open with focus on their first control on GTK, the model download question is asked before the shortcut is set up so a portal message cannot cut it off, and a missing GlobalShortcuts portal now says the shortcut is unavailable and points at Voice Input. Linux clicks go ahead only once the target window is in front, refused otherwise. ATK announcements keep 800 ms apart because Orca drops a second one that arrives while it is taking in the first, which had silenced the answer to Continue Last Conversation and the "Opened" confirmation. Show Projects Folder checks that the opener actually opened the folder and says so either way.

## v0.73.0 - 2026-12-16

Voice Input on every platform: macOS through SFSpeechRecognizer (on-device) and AVAudioEngine, with Info.plist microphone and speech usage strings and NSEvent monitors for Ctrl+Command+V and double taps (Ctrl+Option is VoiceOver's); Linux through sherpa-onnx streaming zipformer (kroko 2025-08-06, 57 MB, downloaded once with consent) fed by pw-record, parec or arecord, with Ctrl+Alt+V from the xdg-desktop-portal GlobalShortcuts portal over jeepney. Computer Use gains see_window (Claude gets the PNG) and click by control number or picture point, refused outside the window, under a covering window or after a resize; Windows GDI, macOS screencapture, Linux grim, ImageMagick or the Screenshot portal. Computer Use on macOS could never start (computer_trust imported an unshipped pyobjc package); trust now goes through AXIsProcessTrustedWithOptions by ctypes. The stop key registers RAW_CONTROL so it is Ctrl, not Command, on macOS, and Linux binds it through the portal. Browse uses the platform's application folder.

## v0.72.0 - 2026-12-16

From an audit of Claudio (ShaunPreece/Claudio) through 8e13b9d. New Projects menu: open or create a project folder, continue the last conversation, show the folder, the Assistant tab (always Plan mode), Voice Input (Windows speech engine, once, continuous or "Hey BlindPilot" wake phrase, opt-in global shortcut), Project Launcher (opt-in `claude remote-control --spawn same-dir` per confirmed folder) and Claude MCP Servers (`mcp_status`, enable, disable, reconnect). Claude task control: Ctrl+B background request, Background Tasks reads output or stops one task by id. Rewind Before Here: conversation, files (`--rewind-files`, confirmed, history must match) or both. Computer Use in Claude Code tabs with app or window targeting, per-action approval and rehearsal; Windows stop key fixed. Answer list jumps H, 2, 3, 4, I, L (Shift backwards) and K for links; list items are rows. Options, Tool detail hides results or whole tool steps without dropping them from Find. Skipped: Claudio's screenshots and free mouse clicks in desktop control.

## v0.71.0 - 2026-12-10

From an audit of FastChat through b352f82. Codex takes `/add-dir <folder>`: each folder named is sent as a writable root of Codex's workspace-write sandbox from the next message (not in Plan mode or under a permission profile); bare `/add-dir` lists them. Venice AI is a built-in Chat provider at api.venice.ai with Chat Completions. On macOS the status bar carries a text VoiceOver can read (VO+End), since wx draws the Mac bar itself. Already present and so skipped: Codex session picker across folders with preview, forking, Plan mode, additional-access approvals, the Windows sandbox check and usage windows. Skipped: listing Codex's own known workspaces in New Session (Recent folders covers it).

## v0.70.0 - 2026-12-10

opencode is now version 2 only. BlindPilot installs and updates it from the `@opencode/cli` package, sends sign-in through `opencode auth login`, and no longer starts opencode 1: when it finds version 1 it says to run `opencode upgrade --major`, or to use BlindPilot's own Install or Update, which replaces a managed version 1 copy and removes the old `opencode-ai` package from BlindPilot's managed folder. Before opencode 2 first upgrades a version 1 database, BlindPilot backs that database up beside itself and then lets opencode 2 migrate it in place, so existing sessions are kept. History still reads version 1 conversations that opencode 2 has not taken over. Tested live against opencode 2.5.1 (Forgejo #26, GitHub #158).

## v0.69.2 - 2026-12-08

v0.69.1 was tagged but never published: two new tests of the Linux chat-folder move failed on the macOS runner, whose file system treats BlindPilot and blindpilot as one folder. They now skip there. This release carries everything in 0.69.1.

## v0.69.1 - 2026-12-08 (not published)

Fixes from a full screen-reader pass on Linux with Linda. Options, System Speech opened nothing on any platform (its sliders were built with the wrong arguments), and Open Sessions crashed before showing. Recent conversations in Chat mode gains Clear All. Linux keeps chats beside config.json in ~/.config/blindpilot, moving them once from ~/.config/BlindPilot. On Linux, lists, read-only texts and sliders are named, choice-dialog lists read their question, and the Mode and Effort pickers, the tab strip page and the Chat Model box no longer give extra or unnamed Tab stops. Menus and dialogs no longer repeat an Alt letter. Express replies with Alt+R. Usage Report focuses its result and says plainly when a key is missing or rejected. Sound Pack starts on Built-in. A ChatGPT plan token that never arrives is explained in words.

## v0.69.0 - 2026-12-08

Express (Ctrl+0) lists every Agent tab with its backend, state and newest line; Enter switches, Shift+Enter reads the latest reply, R replies without opening the tab, and Ctrl+0 again returns to the exact focus and draft. About models, in Model and Effort and in New Session, lists every model with its purpose, version, effort levels and API price, with Use selected model, a send-nothing Refresh, per-model Codex efforts and older selectable Claude versions. Your own answers, deny reasons and plan notes take Enter as a new line and Ctrl+Enter to send. Completed replies are announced without markdown marks, with code blocks and lists read as sentences. Connected Tools says where tools come from when none are set up and Refreshes in place. A turn Windows ended by restarting or signing out says so in words. Parity with The Chat Place 0.6.5/0.6.6; see docs/aichat-parity-0.6.6.md.

## v0.68.3 - 2026-12-04

In Agent mode, Tab moves from Prompt to Send, then Attach and Slash. Ctrl+Enter still sends from the prompt (Forgejo #25, GitHub #157).

## v0.68.2 - 2026-12-03

Show error text returned inside failed Codex MCP tool results. Document how to use Brave with Codex through Playwright MCP on Linux.

## v0.68.1 - 2026-12-03

v0.68.0 was tagged but never published: one test stand-in lacked the bottom row, and the release run stopped. This release carries its focus fixes, with one correction. The 0.68.0 guard trusted only a Tab routed out of the prompt, so a Tab from Attach to Slash, or on to Stop, during a run was thrown back to the prompt; any Tab or Shift+Tab in the last half second now counts as the person's own move. With focus logging on, the log records Tab and Enter keys and says what moved focus each time: the app's own code, by function and line, or Windows (a key, a click, or a disabled control) (Forgejo #25, GitHub #157).

## v0.68.0 - 2026-12-02

After sending, focus slid away from the prompt by itself -- prompt, Attach, Slash, Send, Permission mode, one step a second, no keys pressed -- and Ctrl+Enter in the prompt landed on Attach instead of sending (Forgejo #25, GitHub #157). The prompt was never disabled by the app, but nothing held focus there either. A move onto the bottom row during a run, with no Tab and no click behind it, now goes back to the prompt; sending anchors focus on the prompt; a finished turn returns it there; and Ctrl+Enter sends from anywhere on the bottom row. The prompt stays editable while a turn runs, so the next message can be typed during it.

## v0.67.0 - 2026-12-02

Add Codex Plan mode, named permission profiles, MCP prompts and approvals, conversation undo and archiving, direct shell commands, and browsers for MCP servers, plugins, apps, hooks, and imports. Add Codex settings and usage commands, warnings, and conversation controls. Add Prompt History and a project file picker for all Agent backends.

## v0.66.0 - 2026-12-02

Ctrl+Tab focuses the new tab's prompt: where focus came from is read before the tab strip is synced, which moves it. Shift+Escape stops the running task.

Codex goals (`thread/goal/*`, followed across the turns Codex starts itself, paused by Stop), reviews (`review/start`), side chats (`thread/fork` without a boundary), speed (`serviceTier`), skill input items, background terminals, token activity (`account/usage/read`), MCP servers from `config.toml` in Connected Tools, and ten slash commands over features BlindPilot already had. A goal or review puts the tab's permissions on the conversation with `thread/settings/update` first, and does not start if Codex refuses them.

Session Status reports a credit balance for every backend. Codex (`rateLimits/read` credits) and Claude Code (`get_usage` usage credits) already returned one that was dropped; Command Code uses its billing endpoint, Copilot `account.getQuota`, Antigravity `agy -p /credits`, Hermes `hermes usage --json`, and FreeBuff its existing credit line, now labelled Credit balance. A signed-in backend that reports none says so.

## v0.65.2 - 2026-12-02

Tab moves directly from either Agent transcript view to Prompt, then to Attach, Slash, and Send. The focus log identifies both transcript controls as Responses (GitHub #157).

## v0.65.1 - 2026-12-01

Alt+Tab back to BlindPilot could still land focus on Attach under JAWS 2027, intermittently and after waking from sleep (Forgejo #25, GitHub #157). The settle now re-asserts focus repeatedly for about a second instead of checking once, and waking from sleep re-runs the restore with a longer settle. Preferences has a new "Record focus changes in the log" setting, off by default, so the next failure leaves a trace in blindpilot.log.

## v0.65.0 - 2026-11-30

Gate Claude Fable subscription turns by plan and stop when Claude Code reports usage credits without approval for that turn. Keep the latest weekly Fable allowance in Session Status. Packaged builds identify their commit and date in About and bug reports. Enter from Claude's read-only plan or permission text takes the safe default.

## v0.64.6 - 2026-11-30

Remember the last focused child while BlindPilot is active. If Windows has cleared keyboard focus by the time deactivation arrives, the delayed restore can still return focus to the Agent prompt instead of leaving it on Attach (Forgejo #25, GitHub #157).

## v0.64.5 - 2026-11-30

Switching back to BlindPilot could still land focus on Attach under JAWS 2027 (Forgejo #25, GitHub #157). wx finishes activation after the activation handler returns and can overwrite the focus restored by that handler. BlindPilot now restores focus after activation and checks it again after 150 ms to account for delayed focus changes. The restore runs only while BlindPilot is active, and repeated activation events share a single queued restore. Regression tests cover the ordering, repeated activation, and the delayed focus check.

## v0.64.4 - 2026-11-28

GitHub Copilot CLI turns start again: on Python 3.12, which the packaged build runs, `Path.is_file` re-raises errors outside its short ignore list, and a PATH entry behind an untrusted mount point (the Codex app's `bin`, WinError 448) escaped the CLI search, so every turn ended "BlindPilot stopped reading GitHub Copilot CLI". `process_utils.which_without_cwd` and `find_backend_cli` now use `os.path.isfile`, which never raises. On Windows a bare name is no longer matched to an extensionless file (npm's sh shim `copilot` beside `copilot.cmd`, WinError 193); it resolves through PATHEXT. Regression tests in tests/test_which_without_cwd.py. The v0.64.2 and v0.64.3 tags were never published: the new shim test faked `platform.system` on Linux and macOS, where the drive-letter check then skips every `/` PATH entry; it now runs on Windows only.

## v0.64.1 - 2026-11-28

Updates restart again: on Windows `faulthandler` runs on handled exceptions too (the RPC_E_CANTCALLOUT_ININPUTSYNCCALL 0x8001010d a screen reader's in-process COM helper raises), and with `all_threads=True` it walked the frames of threads still running, so a thread busy importing made it read freed memory and kill the process (`python312.dll` in `_Py_DumpTracebackThreads`, three crash dumps at the same offset). The copy an update restarted died a second after starting, so choosing Restart now closed BlindPilot and nothing came back; `diagnostics.start_logging` now dumps only the faulting thread on Windows. v0.64.0 was published with `APP_VERSION` still 0.63.0, so the installed copy kept offering itself the same update; `release.yml` now fails a tag build whose tag is not `v` + `APP_VERSION`. Two updater tests no longer leave a helper `.ps1` in the real temp folder.

## v0.64.0 - 2026-11-28

Usage limits, answered like the ChatGPT app: Codex banked rate-limit reset credits are read from `account/rateLimits/read` and named in Session Status with count and expiry (`/usage reset` reads them aloud and asks before spending one with `account/rateLimitResetCredit/consume`, a fresh idempotency key per spend; reset history stays on the web at chatgpt.com/settings/usage). Claude Code has no manual reset on any surface, so nothing is offered there. A turn a five-hour or weekly usage limit stops is held and sent again when the limit resets (Preferences "Auto-continue...", on by default; Stop, a new conversation or a manual send cancels the hold), with `limit_resume.py` holding the wait, failure recognition and the ten-percent gate for automatic banked spending (Preferences "Let the assistant spend...", off by default).

## v0.63.0 - 2026-11-28

Codex browser use: `codex_browser.py` hosts the browser access check Codex's `unified-computer-use` plugin (`cua_repl`) makes before any browser call, which only the ChatGPT app answered, so a Codex started by BlindPilot reported "The browser access host is unavailable". A named pipe per BlindPilot process (4-byte length + JSON-RPC `browser/access`), answers signed with a throwaway Ed25519 key, passed to the app-server as `BROWSER_USE_ACCESS_PIPE_PATH`, `BROWSER_USE_ACCESS_EXECUTOR_ID` and `BROWSER_USE_ACCESS_VERIFYING_IDENTITY`; Preferences "Let Codex use your web browser" (on by default) is read per request, and off answers a signed no. Windows only; new dependency `cryptography` (Windows). The Chat Place parity through its main of 2026-11-28: suggested messages (`--prompt-suggestions true` plus `CLAUDE_CODE_ENABLE_PROMPT_SUGGESTION=1`, the `prompt_suggestion` event kept out of the late-turn stream and put selected in an empty message box; Preferences, off by default; never on API credits); Run as agent in Model and Effort for Claude tabs (agents from Claude Code's `initialize` answer, `--agent`, a read-only Agent description box; a change restarts the tab's process); Approve, don't start in the plan dialog (a deny with `PLAN_HELD_MESSAGE`, mode unchanged); `seven_day_overage_included` named Weekly Fable limit and `overage` Usage credit limit; the formatted view's page allows `script-src 'unsafe-eval'` so Command+C copies on macOS (exports unchanged); number boxes named in both parts on macOS (`name_number_box`).

## v0.62.0 - 2026-11-24

The Chat Place API-credits parity finished: Codex tabs on API credits (an OpenAI key in the credential store, its own app-server on a `blindpilot-api-credits` model provider with `base_url` https://api.openai.com/v1 and `env_key` BLINDPILOT_OPENAI_API_KEY, pooled by a hash of the key, so the ChatGPT sign-in is untouched); Codex cost estimated per turn from `thread/tokenUsage/updated` `last` reports for this turn and a fixed OpenAI price table, "Cost: an estimated X", and a price-unknown model says its tokens and counts the whole per-message limit; a per-message limit ($2 to start) for Claude and Codex that stops the reply partway once the usage it has reported reaches it (Claude from each response's usage and a fixed Anthropic price table, deduplicated by message id; the reported total is still what is counted); Claude and Codex keep separate keys, limits and totals (0.61's Claude figures carried over). A Claude turn stopped with Stop on API credits is now counted. Tests in tests/test_api_credits.py.

## v0.61.1 - 2026-11-24

Window activation focus (issue #25, István Tábor): the main frame records the control that had focus when it is deactivated and restores it on activation, falling back to the mode's starting control (the prompt) when nothing restorable remains — Alt+Tab back into the window no longer lands on the Attach button. Regression tests in tests/test_window_activation_focus.py.

## v0.61.0 - 2026-11-23

Linux x64 ships again (`BlindPilot-Linux-x64.tar.gz`, GitHub `ubuntu-24.04` runner with the wxPython 4.3 wheel, published on Forgejo; ADR 0004 second amendment) and self-updates through a folder-swap helper (`_LINUX_HELPER`). The Chat Place parity through 0.6.3: Claude in Chrome (`--chrome`/`--no-chrome`, Preferences "Let Claude use Chrome", on by default); Claude Code tabs on API credits (`api_credits.py`: key in the credential store, redirects stripped from the env, per-reply cost from the `total_cost_usd` delta, overall limit $20, first-send confirmation, Conversation, Find and Browse, API Credits); a once-per-tab warning when an API key would bill a subscription tab; Codex messages over 32,000 characters sent as a temporary file; local file links in the Links list with Open and Open Containing Folder (code-running types folder/copy only). Command Code quick tier: first stealth model in the catalog wins, then any free model, then the shortlist; retired `:free` ids are no longer reported missing.

## v0.60.0 - 2026-11-23

FastChat parity (masonasons/FastChat through b966df2). Chat accounts without tools of their own get BlindPilot's read-only `web_search` (DuckDuckGo HTML), `fetch_page` and `current_time`, on by default with a profile "Web tools" checkbox; a model that refuses tools is retried without them. The Messages and Responses protocols gained tool loops. The Responses API takes attachments (they were refused), streams reasoning summaries as thinking, sends the profile's thinking effort for OpenAI, and drops refused reasoning options once per model. Gemini and OpenCode Go no longer drop tools and the local executor; computer use passes a callable executor (its first action used to fail). Linux computer use through AT-SPI (`computer_use_linux.py`, ctypes on libatspi).

From muse.ai: VoLlama JSON import (`history_backup.import_vollama`); attachments decoded from any encoding (BOM, UTF-8, cp1252) with binary files sent as base64 up to 100 KB on Messages instead of mojibake; Linux Speech Dispatcher voices in `system_speech.py`. `test_ci_workflows` recognises the `xcode-27` macOS runner.

## v0.59.6 - 2026-11-19

Hermes: a fresh Windows install is found. Its venv is now PM-built under `<home>\installs\<key>` and recorded in `facts.json`, and its default home is `%LOCALAPPDATA%\hermes` (BlindPilot and its history reader both assumed `~\.hermes`). `prompt.submit` falls back to no `submission_id` when the stdio gateway rejects it (the always-on gateway requires it), which fixes every message failing with "Extra inputs are not permitted". Reads of `state.db` retry on the transient "disk I/O error" a gateway leaves on exit, which had emptied Recent Conversations of Hermes chats. The Model dialog preselects the model `model.options` names, not the current provider's first one. The slash picker reads `complete.slash` instead of a stale built-in list.

muse.ai: the main chat id is looked up once per run. The `museai_cli_patch` watch stream and `tasks.run` route now apply to every muse-cli version; chunk reassembly stays 0.3.2 only. In the muse.ai dialogs, Refresh stays enabled, the selection survives a refresh, approval decisions and schedule times read as words, disabled schedules and the heartbeat are named, and Feed counts "feed posts". Token reuse in muse-cli itself is upstream as nikships/muse-cli#20.

## v0.59.5 - 2026-11-19

"Send with Ctrl+Enter" now works in Chat as well as in Agent mode. Chat's Message field ignored the preference: Enter always made a new line and only Ctrl+Enter sent, so switching the setting on or off seemed to do nothing. It now follows the setting the same way the Agent prompt does. Shift+Enter, and Enter when it makes a new line, now insert a real line break in both places; the rich edit control was putting in an invisible vertical tab character instead, which went out in the message.

## v0.59.4 - 2026-11-18

Preferences gains "Send with Ctrl+Enter (Enter inserts a new line instead of sending)", off by default. With it on, a stray Enter can no longer send a half-typed prompt: Enter and Shift+Enter insert a new line, and only Ctrl+Enter or the Send button sends; Ctrl+Shift+Enter still saves as a prompt and sends. The prompt hint and the keyboard shortcuts list follow the setting. Requested by István Tábor, a screen reader user who kept sending unfinished messages by accident.

## v0.59.3 - 2026-11-17

A console window no longer flashes up and takes focus when you send a Hermes prompt, so NVDA stops announcing the Hermes python.exe window mid-turn. A new test fails if any code starts a process without hiding its console.

## v0.59.2 - 2026-11-16

Help, About is its own dialog: GitHub, Forgejo, the projects site, Telegram and the full credits are each a control Tab reaches and Enter or Space opens, instead of text inside the description.

## v0.59.1 - 2026-11-16

Help, About names the author and links GitHub, Forgejo, the projects site and the Telegram channel, and points to the new CREDITS.md, which credits Claude Code Reader, AccessibleAI, the upstream code BlindPilot uses and its contributors. The README follows the shared layout, and the Freebuff turn-deadline test no longer fails on a busy machine.

## v0.59.0 - 2026-11-14

Finishes the reference-app comparison's agent controls for Claude Code. Conversation, Find and Browse, Stop Background Task lists the agents and background commands Claude is running and stops only the chosen one through the CLI's stop_task control, leaving the turn and the other tasks running. Conversation Copies, Put Files Back Before Here returns the files Claude changed with its edit tools since the selected message, after a confirmation, using Claude Code's file checkpoints, which BlindPilot now turns on for every Claude process it starts; shell-command changes are not undone and the conversation is unchanged. Both were checked live against Claude Code 2.1.325. Also: the AccessibleAI import message is said once rather than on every new chat tab, sound pack import works when the temp folder is on another filesystem, and Computer Use no longer leaves an app it launched running when no window appears.

## v0.58.0 - 2026-11-14

Chat mode has tabs like Agent mode: Ctrl+T (File, New Chat) opens another chat in its own tab, Ctrl+W (Close Chat) closes it, Ctrl+Tab, Ctrl+Shift+Tab and Ctrl+1 to Ctrl+9 move between chats, and the shared tab strip, named Chat tabs in Chat mode, lists them by conversation title. Each tab keeps its own conversation, account, model and generation, and switching back to Agent mode restores the session tabs untouched.

## v0.57.12 - 2026-11-14

Computer Use moved once more, at the request to keep it out of the Chat menu: it now sits in Conversation, Find and Browse as an agent item, beside Queued Messages and the other session tools. In Chat mode it opens the same opt-in dialog; in Agent mode it explains computer use is Chat-only. The history list's context menu still carries it too.

## v0.57.11 - 2026-11-14

Chat menu reachable Computer Use: the opt-in lived only on the history list's context menu, which is hard to find with a screen reader, so Computer Use… is now also in the Chat menu. No behavior changes.

## v0.57.10 - 2026-11-14

macOS computer use: the opt-in per-conversation control from 0.57.8 now runs on the Mac too, driving other apps through their accessibility trees (numbered controls, press and set-value actions; peer validation before every action; BlindPilot itself cannot be operated; no coordinates). Automatic actions need Accessibility permission, requested once when starting; without it the app says exactly where to enable it. The global stop key is Windows-only in this release, so on macOS the Ask-before-each-action mode is recommended; in-window Stop always works.

## v0.57.9 - 2026-11-14

Test-only fix that the macOS release build exposed: a queued sound's player thread counted as a worker in the GitHub picker test, failing the macOS suite. The test now isolates unrelated sound spawns the same way the CLI-discovery test already did. No product behavior changes.

## v0.57.8 - 2026-11-14

Automatic computer use on Windows, the final parity stage. A new Computer Use entry in the Chat history menu opts a conversation in: the model acts on another application through its accessibility tree (numbered controls, press and set-text actions), never coordinates. Actions run automatically by default, with an ask-before-acting option. A Ctrl+Shift+F12 stop key works with another app in front, an in-window Stop does the same thing, and stopping cancels pending work until the user explicitly resumes by re-enabling it. BlindPilot itself cannot be operated (checked by process), each action re-validates its target, and turns are bounded at 25 actions. macOS computer use follows in a later release.

## v0.57.7 - 2026-11-14

Speech and sound customization, the sixth stage of the reference-app comparison. Options, Sounds gains Choose Sound Pack and Custom Cue Sounds: sound packs import from a zip of files named after the cues (unknown names are reported, never installed) and chosen packs take precedence over the built-in sounds, while per-cue files win over the pack. Options gains System Speech, an independent SAPI voice with its own voice, rate and volume for speaking complete responses, separate from screen-reader narration, with a per-conversation inherit/on/off override. Stopping playback interrupts the independent voice.

## v0.57.6 - 2026-11-14

Connected tools and context, the fifth stage of the reference-app comparison. Conversation, Find and Browse gains Connected Tools, which lists the MCP servers the known configs define (Claude's project .mcp.json, Copilot's mcp-config.json) with each server's transport and source file; enabling, disabling and sign-in stay with the backend that owns the file, and the dialog says so in words. Open Sessions lists the sessions open in BlindPilot now, flagging running ones; a running or open conversation cannot be hidden from there. What every backend keeps about you (instructions, memories, skills, agents, commands) was already browsable under Model, and stays so.

## v0.57.5 - 2026-11-14

Agent controls, the fourth stage of the reference-app comparison. Conversation, Find and Browse gains Queued Messages, which lists the current session's standby messages with remove, clear, pause and resume; queue state was previously reachable only through slash commands. Fallback-model switches are now announced when the backend switches models mid-route, matching how permission-mode changes already were announced. Per-task stop and file-checkpoint restore are not offered: the installed backends' worker protocol has no per-task stop, and installed Claude exposes no file-checkpoint flag, so claiming them would have been inaccurate.

## v0.57.3 - 2026-11-14

Provider information and long chats, the third stage of the reference-app comparison. Chat, Usage Report checks an account and reads its usage, limit and balance when the provider publishes them; values a provider does not publish stay unknown rather than estimated. Accounts gain Ollama (local) for models served on this machine, needing no API key, with discovery from Ollama's own catalog. Chat history items gain Compact Conversation, which summarizes older messages on a worker while keeping the newest ones and leaving the original conversation untouched; editing a message now carries a test that attachment bytes survive.

## v0.57.2 - 2026-11-14

History protection and import, the second stage of the reference-app comparison. File, Recent Conversations gains Back Up BlindPilot, which saves the Chat database and settings to one archive with a manifest and a preview; API keys and tokens live in the credential store and are never included. Restore from Backup validates the archive first, keeps current history aside under a timestamped name, and only then installs, without touching credentials. Kept Transcripts automatically saves read-only copies of conversations you open or complete, lists storage use, lets you delete copies with confirmation (originals are never deleted), and can be switched off. Import Conversation now accepts Basilisk .bskc files and BlindPilot interchange JSON, reporting every field it could not carry over instead of dropping it silently.

## v0.57.1 - 2026-11-14

Conversation copies and separate questions, informed by The Chat Place and FastChat. Branch from Here keeps a conversation prefix; Retry from Here restores the selected question and retained attachments without sending it or changing the original. Claude and Codex use native forks when saved boundary IDs are available, with a labeled text-context copy otherwise. Chat copies atomically preserve messages and attachment bytes. Ask Aside sends completed conversation text to an explicitly chosen Chat account with all tools disabled, including account-provided tools and ChatGPT's usual built-in tools. It leaves source history and drafts alone.

File, Recent Conversations now includes Export Conversations for selected saved Agent and Chat histories as Markdown, HTML or plain text. It preserves existing files, numbers duplicate names, reports failures, and keeps completed files when cancelled. Textual exports name attachments rather than exporting their binary contents. Chat requests retry transient failures up to twice before content or accepted work begins, with cancellable delays; partial responses and accepted batches are never replayed.

The Windows updater explicitly imports the archive module supplied with its own PowerShell host, fixing extraction when Python carries a PowerShell 7 module path into Windows PowerShell 5.1. Command Code's retired Beam free-model entry is replaced by the current Inkling 2 Small entry. Download instructions now match the Apple Silicon macOS artifact and source-only Linux support. Automatic computer use and the remaining parity stages are planned work, not part of this release.

## v0.56.1 - 2026-11-12

Hermes messages now include the submission identifier required by current Hermes gateways. Sending a message such as "Hello" no longer fails with invalid_params because that identifier was missing. Each worker turn gets its own UUID, and resubmitting that turn keeps the same identifier so Hermes can recognize a retry. JSON-RPC request IDs remain separate. Reported by Brandon; fix based on Codex's diagnosis. This change targets current Hermes gateways; older gateways that reject submission_id must be updated before use.

## v0.56.0 - 2026-11-11

Muse Code now runs natively on Windows only. Meta ships a native Windows build (irm https://dev.meta.ai/install.ps1 | iex, into %LOCALAPPDATA%\Programs\muse or $MUSE_INSTALL_DIR); BlindPilot runs its active muse-bin-<version>.exe directly, so there is one owned process and no PowerShell start per call, and asks for the version through muse.cmd so the launcher's hourly update check keeps running. Credentials, the session index, session logs and the live museHome probe read the native ~/.config/muse and ~/.local/share/muse. The WSL route is removed completely: no wsl.exe probe for a launcher, credentials, the session index or logs, no --cd translation of the workspace, and no /mnt path translation of attachments. A Windows desktop without the native install now reports Muse Code as not installed and offers install.ps1. The installer and updater run install.ps1 on Windows. The model picker no longer caches an empty catalog for 15 minutes (a fresh host answers an empty bundled catalog until a turn has fetched the provider's), and says to send a turn first.

## v0.55.20 - 2026-11-10

Fix for Chat mode forgetting an Account's API key: the test suite deleted it. Test databases number their Accounts from 1, the same as the installed app, and a chat key in Windows Credential Manager is named only by that number. Two account-deletion tests went through the real credential store, so every test run, including the one the pre-push hook makes, removed the real Account 1's key - the OpenRouter key, on the machine where this was found. Every test now gets an in-memory credential store; the store's own tests still exercise it against stand-in backends. The app's saving of keys and settings was audited and needed no change. The Windows updater's final cleanup no longer fails a finished update: Windows PowerShell 5.1 lets "Access is denied" from a recursive delete of the staging folder escape -ErrorAction SilentlyContinue, so a successful update exited 1 and left its archive, log and helper script behind. Each leftover is now removed on its own and a failure is ignored.

## v0.55.19 - 2026-11-10

Fix for attaching to a Hermes gateway already running on this computer: every attach failed with "refused the connection key (HTTP 403). Check the key in Remote Hermes settings", although the local attach uses no key at all. websocket-client sends an Origin header by default, and the gateway refuses a loopback attach ticket whenever an Origin is present (an Origin means a browser, which gets the web app's gate instead). The local attach now opens its WebSocket with suppress_origin, and a refusal on that path is reported as the local gateway refusing the connection rather than as a wrong key. Diagnosed by Codex; verified live against the running gateway, where the old code got HTTP 403 and the fixed code attaches.

Command Code routing: Poolside's free Laguna S 2.1 is gone from the installed CLI's model catalog, so the quick tier and the free fallback now use Beam 1.0 (reflection/beam:free), the catalog's current free model for coding and agentic work. Test isolation fixes found while releasing: the Hermes model-selection tests no longer attach to a gateway running on the developer's machine, the history tests no longer read a native Muse store under ~/.local/share/muse, and the FreeBuff Desktop import tests close their SQLite connections. The macOS release workflow now builds with a read-only token and attaches from a separate job, runs ruff, and fails on the first failing command.

## v0.55.18 - 2026-11-09

The in-app updater now checks Forgejo (git.serrebiradio.com/serrebi/BlindPilot) instead of GitHub for new releases. Forgejo attachments carry no digest field, so verification goes through the .sha256 sidecar asset published beside each archive; the SHA-256 verification behavior is otherwise unchanged, and downloads are only trusted from the Forgejo host. Report a Bug still files issues on GitHub.

## v0.55.17 - 2026-11-08

FreeBuff Desktop history import (Farhan Khan, PR #155): Recent Conversations gains Import Desktop transcript beside the unchanged read-only Open for FreeBuff Desktop conversations. It starts a new conversation on the selected backend - the original Desktop conversation is never resumed or modified - with paged turn selection, an editable prepared context, a background/continue intent choice, and a required fresh instruction. load_desktop_import reads only user and assistant rows, stops at the 20,000-message cap, and reports partial only when importable text was omitted, probing 1,000 rows past the cap so later text cannot be dropped silently; a partial transcript needs separate approval before sending.

## v0.55.16 - 2026-11-07

Backend worker options routed through the backend registry (Farhan Khan, PR #154): a new worker_options factory helper constructs the selected backend's typed options from the registry, removing the app's duplicate backend-to-options table in SessionPanel._worker_request. A PyInstaller hook bundles all registry-selected worker modules in frozen builds. StdioTransport.close now discards queued Hermes frames, and the stdout reader no longer queues frames after close. Tests cover option routing for every backend, Muse.ai follow-up cursor routing, the build hook, and the transport close regression. No intended user-visible change.

## v0.55.15 - 2026-11-07

Backend worker construction unified behind a typed interface (Farhan Khan, PR #153): a typed WorkerRequest with callbacks, an exhaustive lazy factory in the new backend_workers package, and the Codex, Freebuff and OpenCode worker implementations relocated into it; agent_backends.py is now the authentication, account and usage adapter only. The legacy selector and construction shims are removed, with contract and factory tests added. No intended user-visible change.

## v0.55.14 - 2026-11-07

Farhan Khan's restructuring and hardening release (PR #152): the backend integrations and parts of the window code were split into their own modules, and a full code scan's findings were fixed. The user-visible ones: a cancelled sign-in can no longer leave the CLI process running on its own; CLI discovery no longer picks an executable out of the current directory; a damaged settings file is reported instead of being silently replaced by defaults; deleting an account and deleting a conversation are now announced, and deleting a conversation no longer moves focus; the first switch to Chat no longer copies the legacy database on the GUI thread; creating a worktree no longer stalls the New Session dialog; and Remote Control records no longer accumulate in the settings file. CI now runs the suite in parallel and no longer runs the same matrix twice per pull request.

Release shape: v0.55.13 was tagged but never published — its first build run failed on the two new artifacts PR #152's ADR 0004 added. By Brandon's decision the same day, macOS ships arm64-only again (the universal2 build cannot collect the single-architecture C extension that pyte's wcwidth dependency ships) and the Linux x64 artifact is withdrawn until the test suite passes under the distribution's wxPython 4.2.1 (it errors and crashes there; the suite is green against the wxPython 4.3.2 wheel CI uses). ADR 0004 carries an amendment recording this.

## v0.55.12 - 2026-11-06

Fix for issue #150: on Windows, a plain `npm install -g @openai/codex` left the Codex backend unable to launch at all — every turn failed with "Failed to launch Codex: [WinError 5] Access denied". BlindPilot launches Codex's native executable rather than the npm wrapper, but it only looked for that executable nested inside the @openai/codex package. npm hoists the platform package beside @openai/codex instead, so the search found nothing and fell back to the codex.cmd wrapper, which CreateProcess cannot run. The hoisted location is searched now (a nested copy still wins when one exists), and the model-catalog probe resolves the native executable the same way instead of silently failing against the wrapper.

## v0.55.3 - 2026-11-04

- The 50 ms GUI budget from spec #125 is now enforced across the app: a blocking contract names the operations that may never run on the GUI thread (process starts, network reads, file scans, synchronous speech calls) and a guard test fails if a GUI callback reaches one. The remaining slow actions run on workers instead: GitHub clone, desktop-shortcut creation, setup CLI checks, history resume, changed-file and Claude file views, Hermes session actions, Muse.ai actions, and quitting, which now ends owned backend process trees off-thread; backend processes are pooled so starting one is not paid on the GUI thread either. Farhan Khan's PRs #128 and #129 landed as replacement #130, which also restores the `search_all_conversations` helper shipped in v0.55.1 (#126) that the branch had inlined away, and makes the branch's Windows-only test seams pass cross-platform. Landing note: the branch predated v0.55.1/v0.55.2 and carried APP_VERSION 0.55.0; the version regression was caught at release time and this release sets 0.55.3 directly - the Hermes running-gateway attach from v0.55.2 is present and unchanged.

## v0.55.2 - 2026-11-04

- Connecting to a local Hermes no longer spawns a second gateway when one is already running for the profile's home. `running_gateway_target` runs Hermes' own client bootstrap (`ui-tui/scripts/gateway_bootstrap.py`) under Hermes' interpreter to discover the running gateway and mint its session ticket, and `local_transport` attaches to it over its WebSocket with the ticket as a subprotocol; the session catalog, the model picker and the worker all take that path. When nothing is running -- or the installed Hermes predates the bootstrap -- a private gateway is spawned exactly as before. If a spawn still loses the race, the raw `[gateway-exit]` refusal is translated into an actionable message. The WSL path keeps spawning (its interpreter is not visible from Windows) and gets the translated message. Issue #127, reported by Devin Prater.

## v0.55.1 - 2026-11-03

- Find in All Conversations (Ctrl+Shift+S) no longer searches on the GUI thread. `search_all_conversations` collects the rows as a pure function and `_find_in_all_conversations` runs it on a worker, returning results through `_call_after_alive`; progress pulses through the progress dialog, aborting it cancels the search, and a generation counter drops a superseded search's results. Regression tests cover row collection, per-entry progress, and cancellation. Issue #126, first slice of the 50 ms GUI budget spec in #125.

## v0.55.0 - 2026-11-03

- Codex's model list is now read from the refreshed catalog (`codex debug models`) instead of the copy bundled inside the installed CLI (`--bundled`), which skipped the refresh. A model OpenAI retired stayed on offer until the Codex CLI itself was updated, and a new one stayed hidden until then. Models Codex marks hidden are no longer offered either — its own internal codex-auto-review was — and when the service cannot be reached the installed copy is used, with a spoken note that the list may be out of date.
- A window left open re-reads each tab's model list on a timer and says which models were added or dropped, so a model retired mid-session is heard about rather than discovered when /model is next opened. The interval is in Preferences, 15 minutes by default; 0 turns the background read off. Command Code and opencode already read their lists live.

## v0.54.4 - 2026-11-03

A fix from Devin Prater (PR #122, landed as #123): the Hermes worker released a streamed answer the moment a sentence end reached the end of its buffer, so any token whose dot landed on a fragment boundary — a version number, a date, a file name, a list marker — was emitted mid-token and torn across two rows. The worker now uses the live-edge rule the other workers already use: while the stream is growing, a stop needs an actual following space before anything is released. The final text is unchanged.

## v0.54.1 - 2026-11-02

Fix: a Copilot turn could never start. The Copilot worker stored its own "started" flag under the name threading.Thread uses for its internal Event, so starting the worker thread raised AttributeError and the turn died before it ran. The flag now uses the same name as the other workers, and regression tests cover it.

## v0.54.0 - 2026-11-01

The Muser backend added in v0.53.0 is removed again, at the owner's request, for now. The muse.ai backend is unchanged, and no other backend is affected; Muser no longer appears as a backend to pick, install, update or sign in to, and its conversations no longer appear in Recent Conversations.

## v0.53.0 - 2026-11-01

New backend: Muser (https://github.com/nyarurant/muser), the muse.ai coding agent that runs on your own PC — full agent mode, unlike the muse.ai backend, whose agent runs on Meta's machine and can only chat. Windows only; the wizard installs it with npm (Node.js 22 or later), updates it, and signs it in with `muser login`, which covers both the muse.ai web sign-in and registering the PC as a Muse device. Turns run as `muser exec --json`, one process per message, resumed by session id; tool steps are announced as they happen and the answer arrives whole at the end of the turn, with cited sources listed. Permission modes map onto Muser's (Plan read-only, Accept edits is auto-edit, Auto and Bypass run with everything automatic — Muser has no reviewer mode). Muse picks its own model, so there is no model picker. Its conversations are in Recent Conversations with their task lists, its weekly muse.ai usage shows in Session Status, and its settings, instructions, skills and agent types are in Backend Settings and What Agents Know.

## v0.52.6 - 2026-10-30

CPU audit of agent mode on Windows. Two polling loops were far hotter than they needed to be: the hidden-console watchers swept every window on the desktop 200 times a second for the first 8 seconds of each agent run (now 40 times a second, still fast enough to catch a console as it appears), and the terminal output reader polled its pipe 100 times a second for as long as a session sat idle (now it backs off to 20 times a second once the terminal has been quiet for a second). Chat mode measured clean: no CPU at idle, and streamed replies are parsed incrementally rather than re-parsed per chunk.

## v0.52.5 - 2026-10-28

The 0.52.4 build was published and then pulled within the hour: the release workflow shipped it while the full test workflow was red — type errors (mypy) in the new hand-off and Chat Permissions code on Windows, and one timing failure on Linux. The features were fine; the gate was not run before tagging. 0.52.5 is the same release with the type errors fixed and the whole suite green on all three platforms before the tag.

## v0.52.4 - 2026-10-28 (pulled)

Another audit of The Chat Place (formerly AIChat, now at 0.3.3) against BlindPilot. Four of its newer ideas fit BlindPilot's tab GUI and are in; the rest of its recent work is its single live session list, which BlindPilot covers differently (tabs, Recent Conversations, background notifications).

- Chat Permissions, in Find and Browse: what this conversation's agent may do without asking — the session approvals granted in this app, remembered here, plus the allow, ask and deny rules and extra folders from Claude's settings files, each line naming the file it came from. Nothing is written to any settings file.
- Question dialogs show a Preview box when an option carries one, following the option you pick — Claude's AskUserQuestion can attach a preview (code, a layout) to a choice.
- Agent conversations can ask before each hand-off: turn on "Ask me before each hand-off" and a reply waits instead of being delivered; Pass On the Waiting Reply in Find and Browse sends it on, edited first if you want.
- Links collected from a response can be copied as Markdown, pasting as the link's words over its address. Properties also reports Remote Control on or off for Claude conversations.

## v0.52.3 - 2026-10-28

- Command Code sign-in now asks the server whether the key still works: the check runs `whoami` instead of `status`, which only read the credential file, so a key the server has revoked no longer reads as verified and then fails every turn. Only a definitive refusal (401 / not authenticated) counts as signed out; an offline machine still falls back to the credential file. Signing in now clears the stale credential first (`logout` before `login`), so a revoked key can actually be replaced from the wizard. Thanks to Farhan Khan.

## v0.52.2 - 2026-10-27

Installing Muse or muse.ai on a fresh computer works again, on Windows, macOS and Linux:

- On Windows, installing Muse Code was refused unless Muse was already installed inside WSL, so a first install could never start. WSL itself is now the only prerequisite.
- On macOS and Linux, Muse's installer puts its launcher in ~/.local/bin and only fixes the PATH of shells opened afterwards; BlindPilot looked on PATH alone and reported even a successful install as missing. The installer's folder (and $MUSE_INSTALL_DIR) is now checked directly.
- muse.ai's client, muse-cli, installs with uv or pip, and a fresh computer has neither. BlindPilot now installs uv with its official installer first, then muse-cli through it. The python.exe a fresh Windows offers is the Microsoft Store stub and is no longer mistaken for a Python; a uv already installed per-user is found even when the app's PATH does not include it.

## v0.52.1 - 2026-10-27

- The 0.52.0 build was never published: the macOS build crashed in its tests (a bus error, then a segmentation fault at a different test) because every main window started a one-second timer for handed-over session links, and it fired in windows the tests had built and macOS was still tearing down. The timer now starts only once the real window is shown, and stops when it closes.

## v0.52.0 - 2026-10-27

The last of The Chat Place features: Remote Control, other machines, session links and groups.

- Remote Control (Conversation, Find and Browse) for Claude Code tabs, after a confirmation that says the conversation goes to claude.ai and stays there. It sends Claude Code's `remote_control` control request (named, `keep_session_on_exit`, `reattach_session_id`) once per held process before the next message; the answer's `bridge_session_id` and `session_url` are kept per conversation in the config, so a reopened conversation joins the same claude.ai session. Choosing it again copies the address or turns it off. A refusal is said once.
- Other Machines (Ctrl+Shift+U), in a Claude Code tab with Remote Control on, lists your sessions on other computers from the latest ListAgents result in the conversation, read loosely, and Refresh asks Claude to call ListAgents. A message goes as a turn asking Claude to use SendMessage with your words fenced and unchanged; a name two sessions share is sent with its ref.
- Copy Session Link copies `[title](blindpilot://open/<backend>/<session id>)`. The installer registers `blindpilot://` for the user (removed on uninstall); a link opening while BlindPilot runs is handed over through a file in its data folder, checked every second. A link only reopens a conversation, or selects the tab it is already in, and anything else is refused.
- Recent Conversations has groups: Groups (Alt+G, Ctrl+G in the list) sets the selected conversation's groups or makes a new one, Group (Alt+U) shows one group, and each line names its groups. They are kept in the config as `conversation_groups`; empty groups vanish.

## v0.51.0 - 2026-10-27

The rest of The Chat Place audit, built: GitHub Copilot CLI as a backend, and the lists, roles and automatic review that make sense here.

- GitHub Copilot CLI is the eleventh backend (`npm install -g @github/copilot`, run as `copilot`). A turn is one prompt-mode process with JSON events: the prompt goes in on stdin, `--session-id` names the conversation (BlindPilot picks the id of a new one and every later turn passes it back), and `--no-ask-user --no-auto-update --allow-all-tools` let it run unattended; Bypass adds `--allow-all`, Plan `--mode plan`, Auto `--assisted-approval`. The answer streams from `assistant.message_delta`, steps from `tool.execution_start`/`complete`, subagents from `subagent.*`, and a subagent's own messages stay out of the answer. Sign-in reads `lastLoggedInUser` from Copilot's config.json, a token variable, or `gh auth status`; `copilot login` runs in a terminal for its device code. Copilot's "Access denied by policy settings" is read out with where to fix it. Recent Conversations and Find in All Conversations read `~/.copilot/session-state/*/events.jsonl`; What Agents Know lists Copilot's instructions, skills and custom agents, and new agents are written as `.agent.md`. Copilot's update_todo checklist feeds the Task List. Event names are from the Copilot SDK's session-events typings and saved sessions, measured against 1.0.104.
- Codex's Auto permission mode now uses Codex's automatic approval review (`approvalsReviewer: auto_review` on thread/start and turn/start, codex-cli 0.164.0): the approval policy is on-request, so a step outside the workspace sandbox is judged by Codex's reviewer instead of failing. Each `item/autoApprovalReview/completed` is announced with what was asked, the verdict, the risk level and the rationale. Don't ask keeps the old never-ask policy.
- Commands (Ctrl+Shift+X) lists each command the agent ran, newest first, as done, failed or no result yet, with its output. Decisions (Ctrl+Shift+Y) lists every question and permission request put to you, with your answer. Properties (Alt+Enter) lists the session's title, backend, folder, model, effort, permission mode, session ID, counts and task progress. All three are in Conversation, Find and Browse.
- Agent conversations gained a Kind of conversation (Builder and reviewer, Second opinion, Debate, Plan and do) that fills in each session's role, editable role fields, and an optional third agent; replies go round in order. Each agent is told once, before its first message, who else is in it, that their messages are not the person's, its role, and to end with DONE, and a reply ending in DONE ends the conversation.
- Reopening a Claude Code or Copilot conversation restores its task list from the transcript: Claude's TaskCreate, TaskUpdate and TodoWrite calls are replayed with their results, failed calls skipped, and Copilot's last checklist applied.

## v0.50.2 - 2026-10-27

- Send Response to Another Session no longer fails after the message goes: it moved to the receiving session with `GetPageIndex`, which the session book does not have, so the switch and any agent conversation never started. It uses `FindPage`. Found by the Windows type check against wxPython 4.3.2's stubs; New Session's worktree controls are typed as present where they are laid out.

## v0.50.1 - 2026-10-27

- The 0.50.0 build was never published: the startup-window cleanup it added swept every top-level window after the event loop, which in the release workflow's test order reached windows left by other tests and a stand-in application without `ExitMainLoop`. It now frees only the main window `main()` created, matched by identity. 0.50.1 carries everything listed under 0.50.0.

## v0.50.0 - 2026-10-26

Seven features from a second audit of The Chat Place (TheIdeaPlace/AIChat, through its 0.3.0).

- Task List (Ctrl+Shift+J, Conversation, Find and Browse) lists the agent's own task list, each step as to do, in progress or done. Claude Code's TaskCreate and TaskUpdate calls and the older TodoWrite are applied only once their result says they worked; Codex's turn/plan/updated replaces the list whole. A newly finished step is announced as "Task done", and Turn Status says how far along the list is. A new conversation starts with no list.
- Find in All Conversations (Ctrl+Shift+S, Conversation, Find and Browse) searches the messages of every past conversation from every backend, not only their titles, with a progress dialog that can be cancelled. Each match names the conversation, its backend, its age and the words around the match; Open Conversation reopens it in a new tab with the matching response selected.
- Send Response to Another Session (Ctrl+Shift+O, Conversation, Find and Browse) hands the selected answer, or the newest, to another tab, labelled with which backend and session wrote it and editable before it goes. A busy session is refused rather than interrupted, and a draft in its prompt is kept.
- Agent conversations: ticking Keep passing replies between the two tabs makes each session's next answer go to the other by itself, up to a hand-off limit (6 by default). It stops at the limit, on an empty or repeated reply, on a failed or stopped turn, or when a session is closed, and says why. Every relayed message starts with who wrote it, so a reply that begins with a slash command cannot run it in the other session.
- New Session remembers the folders it opened, newest first, in a combo box that starts on the last one; folders that no longer exist are left out.
- New Session can clone from GitHub (Alt+H) through the GitHub CLI into the projects folder, and can work in a new git worktree (Alt+W) on a named branch, made beside the repository as `<repo>-<branch>`; an existing branch is checked out, a new name is created, and git's refusal is shown in the dialog.
- Ctrl+Shift+Enter in the prompt saves the message as a saved prompt, asking for its name, then sends it. Escape at the name neither saves nor sends.
- Command Code's quick routing tier names `xiaomi/mimo-v2.6-flash`: Command Code 1.88.0 retired MiMo 2.5 from its catalog.
- The packaged startup check no longer ends with wxWidgets' "UnregisterClass failed ... Class still has open windows": a window destroyed as the event loop ended was only queued for deletion, so one more idle pass now frees it before the app is torn down.

## v0.49.1 - 2026-10-20

- Quitting ends the process, not just the window: Alt+F4 closed the window but could leave BlindPilot running in the background, because a wx application leaves its event loop only when the last top-level window is destroyed and nothing made the ending certain. The close handler now destroys any other top-level window and asks the event loop to end outright, and an exit watchdog armed at the entry point gives the process a bounded fifteen-second grace after the loop returns before ending it, so a library thread that was never made a daemon can no longer hold BlindPilot open indefinitely. Thanks to Farhan Khan for reporting it.

## v0.49.0 - 2026-10-19

- Answers are spoken as they are written instead of waiting for a whole message: Claude is now started with `--include-partial-messages` and Codex answer deltas are released sentence by sentence as they arrive, so the first words of a long reply are heard about as soon as a terminal would show them. A Claude CLI too old for the flag is detected from its error and the turn is retried without it for the rest of the session.
- Long streamed answers no longer slow down as they grow: Command Code, Muse Code, Gemini/Google, and Hermes used to re-join and re-scan the whole answer on every token, so work grew with the square of the answer's length. A shared `SentenceStreamer` now keeps only the unspoken tail and releases finished sentences on exactly the old rule, so nothing half-written is read aloud.

## v0.48.2 - 2026-10-19

- Codex conversations with rollout files larger than 64 MiB can be reopened again: history now loads from Codex's database first, and the file-size guard applies only when falling back to reading the rollout file itself. Thanks to pitermach for PR #101.

## v0.48.1 - 2026-10-18

- The response-menu callbacks for Code Blocks and Links now have explicit parameter types, fixing the Windows CI type-inference failure reported after 0.48.0 was packaged. The shared source and callback behavior are unchanged.

## v0.48.0 - 2026-10-18

- Code Blocks (Ctrl+Shift+B) and Links (Ctrl+Shift+L), under Conversation, Find and Browse, provide searchable lists in Agent and Chat mode. Read an item, copy its complete text, or deliberately open a valid web link; other destinations are copy-only. Agent response menus can restrict the list to one response. Code extraction retains the original Markdown before speech cleanup, and interrupted or replayed replies retain their browseable content. Streaming no longer inserts an extra blank line when a chunk already ends with a newline.

## v0.47.14 - 2026-10-18

- Demon Route is now a built-in Chat provider: pick it under Chat, Accounts and enter one Demon Route API key, with no base URL to type in. It routes to open-weight text models over an OpenAI-compatible endpoint, billed prepaid. It is text only and has no server-side tools, so chats that need tools stay on the providers that offer them.

## v0.47.13 - 2026-10-17

- Command Code autorouter: per-model outcome feedback over rolling weeks. A model that fails on provider infrastructure twice in a week is now withheld from routing until one success on it clears the record, and `model_leaderboard()` / `leaderboard()` expose which models are on the board week by week. Outcomes are recorded automatically from each turn (success on completion, infra failure on a capacity stop).

## v0.47.12 - 2026-10-17

- CodeQL security analysis restored and widened: the workflow file that PR #93 meant to add never reached main (its merge landed only the dependency-review workflow), and the default setup it replaced had been switched off, leaving the repo with no scanning. The new workflow analyzes both the Python source and the GitHub Actions workflows, on push, pull requests, and a weekly schedule. No app behaviour changes.

## v0.47.11 - 2026-10-17

- wxPython updated to 4.3.2 on every platform: Windows and macOS from PyPI, Linux from the official distro wheel wxPython publishes for Ubuntu 24.04, since PyPI ships no Linux wheel. Same approach as the 4.3.1 bump in #92.

## v0.47.10 - 2026-10-17

- Setup wizard now checks whether a backend CLI has an update available: npm-backed backends report the latest version, official-installer backends report installed status only, with bounded caching and a manual refresh. Updates stay manual. Thanks to Farhan Khan.

## v0.47.9 - 2026-10-17

- CodeQL static analysis now runs from a workflow in the repo (push, pull request, and a weekly schedule), replacing GitHub's default setup, and pull requests get a dependency review that fails if a change introduces a known-vulnerable dependency. No app behaviour changes. Thanks to Farhan Khan.

## v0.47.8 - 2026-10-16

- wxPython updated to 4.3.1 on every platform: Windows and macOS from PyPI, Linux from the official distro wheel wxPython publishes for Ubuntu 24.04, since PyPI ships no Linux wheel. Completes the Dependabot bump in #90 without leaving Linux behind. Also carries the ruff and hypothesis updates from #89 and #91.

## v0.47.7 - 2026-10-16

- CI and release workflows now pin every GitHub Action to a full commit SHA instead of a mutable tag, and Dependabot is configured to keep those pins updated. No app behaviour changes. Thanks to Farhan Khan for the hardening.

## v0.47.6 - 2026-10-16

- Command Code Auto routing and its free fallback now filter the priced catalog by the CLI's current --list-models before choosing, so a model the CLI no longer offers is never routed to. Stop cancels an in-progress model-list check on every route, retry, and fallback path, and the cancel-during-probe test no longer counts the login-shell PATH probe as a launch (it failed macOS CI).

## v0.47.5 - 2026-10-15

- Command Code Auto's free fallback is now capability-gated: it only picks free models the router already considers fit for work (never training-data models), reads the account plan from the COMMANDCODE_PLAN environment variable when the CLI plan can't be read, and a new catalog coverage check flags tier candidates the installed CLI no longer offers.

## v0.47.4 - 2026-10-15

- What Agents Know now lists and edits global Codex, Command Code, and OpenCode agents, with separate project-agent lists. Adding a Command Code agent rejects the built-in names `explore`, `plan`, `review`, and `general`, which the CLI ignores. The macOS updater preserves its existing backup if a process ID is reused.
- Command Code Auto checks the CLI's current model list in the background before each turn and retry, selecting only priced eligible models still listed there. If the check fails, it uses the CLI default instead of a stale bundled route. The check no longer holds up the BlindPilot window, and Stop cancels an in-progress check before the prompt launches.
- Command Code Auto skips Ling 3.1 Flash's retired free tier even when the installed CLI's bundled catalog still lists it as free; Laguna S 2.1 remains available for quick tasks and safe credit-limit retries.
- History loading scans the providers in parallel, so opening history is faster when several backends have stored conversations.

## v0.47.3 - 2026-10-14

- Tab and Shift+Tab reach the conversation list in Agent mode's Recent Conversations again. Arrows worked inside the list, but Windows' Tab traversal walked past it in both directions, because the drawn list never carried the tab-stop style Windows looks for. The Hermes conversations and slash command pickers use the same list and are fixed with it. Reported by Kaveinthran.

- The Gemini and Antigravity workers no longer break on Python 3.13 and later, where threading.Thread claims the name their frame handler used. Released builds run on 3.12 and were not affected; running from source on a newer Python was.

- A ChatGPT plan test no longer passes or fails on test order: generate() reads the model catalogue once per process, and the first test to run spent a mocked request on it. This cost the 0.47.1 tag its macOS build. The console-window test also waits up to two seconds for a new window to show, instead of reading it the instant the process starts.

- The Command Code discovery test that freezes the clock now freezes it only for its own thread. It patched the process-wide time.monotonic, so another thread could take the first reading, push the deadline past the frozen time, and spin the lookup until pytest's timeout. That hang cost the 0.47.2 tag its Windows build, so neither 0.47.1 nor 0.47.2 was published.

## v0.47.0 - 2026-10-14

- Command Code Auto uses a catalog-confirmed free model for any task during a recorded rate or credit cooldown, and announces that choice. It also says when routing is unavailable, no free route is confirmed, or a limit cannot be retried safely. The cooldown is now shared across processes and matches the model id regardless of case, and a provider-capacity stop gets one announced retry on the next paid model.

- The backends are hardened: the Muse log is read without a shell, Hermes refuses a cleartext login, a Code exit-3 result wins over later frames, FreeBuff's cache is replaced atomically and probe caches are set only on success, and a process group that is ended gets a bounded wait with its pipes closed.

- All three workers guard against completing a turn twice after a cancel, compaction, replay or result, subagent rows are counted, and Muse reasoning is buffered into one row instead of many.

- Settings save failures are now always spoken, once, including failed credential writes. Callbacks that arrive after the app has closed are dropped, an empty turn that exits cleanly leaves no blank row, and the update-status file now lives in the per-user data folder instead of shared temporary storage.

## v0.46.0 - 2026-10-14

- A ChatGPT plan account can now look things up the way ChatGPT does. Web search is always available to it, and the model decides when to search. Before, it searched only when the conversation profile had OpenRouter's Web search ticked, so a profile set up for OpenRouter's other tools left it answering that it could not search. The model can also read the pages it finds and check the local date and time, through two tools BlindPilot runs itself. A turn can search, read and search again for up to eight rounds before it must answer. Page reading only reads public http and https addresses, never this computer or the local network, so a page cannot steer it inward. Every step is announced: each search with what it searched for, each page opened or read, and the clock. The sources are listed at the end, as before.

## v0.45.0 - 2026-10-14

- A ChatGPT plan account now takes the conversation profile's choices instead of only answering. Thinking effort is sent as the request's reasoning effort, with a new Extra high level beside Maximum. A level the chosen model does not offer falls back to that model's own default and says so, rather than failing. The plan models refuse No thinking and Minimal, for example, and the model list now records which levels each model offers. "Read the thinking as it arrives" asks for OpenAI's thinking summary, which is read out as it streams, one heading per part. Web search, ticked in the profile's tool list, runs on the plan with the profile's search depth: each search is announced with what it searched for, and the pages the answer cites are listed at the end. A new Answer length setting (Short, Standard or Long) sets how long plan answers are. All of this was measured live against a signed-in plan, which also showed that web search is the only server tool plan usage runs, so the tool list's label and tooltip now say so.

## v0.44.0 - 2026-10-14

- Chat mode has a new account type, ChatGPT plan, that pays for chats with your ChatGPT subscription instead of an API key. In Chat, Accounts, add an account, pick ChatGPT plan, and choose Continue with ChatGPT: your browser opens OpenAI's sign-in, you allow BlindPilot to use your plan, and the browser hands the answer back to BlindPilot on a listener that only accepts connections from this computer. It follows OpenAI's guide for open-source apps: PKCE, a fresh state and nonce on every attempt, the ID token checked against OpenAI's published signing keys, the issued client id kept and reused, a returning sign-in refused if it comes back for another registration or another person, and the refresh token rotated on every refresh and revoked on Sign out or when the account is deleted. Only the client id, e-mail, ChatGPT account id and refresh token are stored, in the system password store; the access token stays in memory. Requests go to the Responses API unstored and streamed, system prompts become instructions, images, PDFs and text files can be attached, and audio and video are refused before anything is sent. A usage-limit answer names the limit and points at chatgpt.com/settings/usage, where you can review it. The first sign-in on an account says, once, that chats now use your plan.

## v0.43.12 - 2026-10-14

- Command Code task routing now treats a lookup phrased as a question ("how does the router pick") as a quick task. A rate or credit stop (the CLI's exit 5 or 10) is recorded, and while it is in effect paid models are withheld: a quick task runs on a free model, a heavier task keeps the CLI's configured model, and the spoken route says Command Code is cooling down.

- Hermes "Don't ask" mode now declines an approval prompt instead of approving it: the picker's text for the mode is "Approval prompts are declined instead of interrupting the run", and the mode no longer tells the gateway to bypass approvals either. A Hermes turn that crashes now says so instead of ending with Send re-enabled and nothing announced. Cancelling a Hermes turn drops the held connection only while the turn did not end cleanly, so a late cancel cannot close the connection the next turn has already adopted, and a subagent list resized mid-cancel can no longer kill the interrupt before it is sent.

- A Command Code result frame the protocol does not name as success or max-turns now fails the turn instead of being announced as a finished answer. The slash-command lookup shuts its `command-code acp` process down on every path, including the unexpected ones, and a stderr reader whose pipe is closed under it is tolerated rather than dying mid-turn.

- A muse.ai child process that survives a kill is reaped with a second bounded wait, so a wedged turn cannot leave Send disabled with no error. FreeBuff's usage probe verifies against the packaged trust store like every other outbound call, an unknown backend is no longer reported as signed in without a check, and a chat API key saved on Windows persists to the per-machine store the code names rather than the broader enterprise one. Update downloads write through the temporary file's own descriptor instead of reopening it by name.

## v0.43.11 - 2026-10-14

- Command Code effort levels now come from each model's own list, spelled as the model spells them. Auto routing (and the static fallback routes) translated levels into one vocabulary -- "max" and "high" became "xhigh" -- but the current CLI validates per model, so a level many models do not take (Kimi K3 takes low, high, max) was refused and the turn rerun with no effort. The router now sends the strongest name on the chosen model's own list; across the bundled catalog it never names a level the model does not list.
- A turn whose effort the CLI refuses now retries with the strongest level from the CLI's own "Supported:" list instead of dropping the effort; only a refusal that names no levels (a model with no adjustable effort) still retries bare. The model picker's effort list again offers the full union of names (low, medium, high, xhigh, max).

## v0.43.10 - 2026-10-14

- Pitched send cues now keep separate cache files for different source paths, so a cue from another session cannot replace the current one.

- Free-model retry notices are spoken without hiding the completed answer, including when live activity rows are off. Concurrency tasks now route to the deep tier.

- An Auto-routed Command Code turn that hits a rate or credit limit before producing an answer or running a tool gets one announced retry on a coding-focused free model. The installed CLI catalog must confirm the model is free; Ling 3.1 Flash is preferred, with Laguna S 2.1 as the alternate. Manual model choices are not switched.

- Command Code task routing is off by default: leave Model blank to preserve the CLI's configured model and its privacy choice. Select “Auto (choose for each task)” under Model, or type `/model auto`, to opt a tab in; a hand-picked model and effort still override it. A short lookup or small text/label edit runs on the cheapest eligible model (free included); security, accessibility, migration, release or refactor work runs on a stronger one. Prices come from the installed CLI's bundled catalog, with a hand-picked table only when that cannot be read. The route is spoken only when it changes and remains in Status. The terminal router's usage-cooldown awareness is not ported yet -- Command Code's own limit handling still applies.

## v0.43.9 - 2026-10-14

- The packaged macOS icon's Retina entries now match the dimensions the icon generator declares for each ICNS type; a test verifies every packaged entry against the generator's size table.

## v0.43.8 - 2026-10-14

- Command Code turns no longer fail with `No session "<id>" found to resume` when the saved conversation is gone -- cleaned up, or saved in a different folder. The prompt runs once more as a fresh conversation, the new session id is adopted by the tab, and the old conversation's history is said to be lost rather than the turn dying. A retry that also dies on the model's effort level is still retried bare; the two retries now work in whatever order Command Code refuses them.
- The tab adopts a Command Code session id that replaces the one it held, which also makes `/compact` take effect: the compacted replacement session is resumed instead of the uncompacted original. Restoring a conversation whose session no longer exists continues as fresh from the first message instead of forking a new orphan session per message.
- Compacting a conversation that no longer exists fails with "The conversation to compact could not be found ... Nothing was changed" instead of saving a content-free summary and reporting success.
- A clean exit with no result reports its exit code, and an error result with no message falls back to Command Code's stderr.

## v0.43.7 - 2026-10-12

- FreeBuff 0.2.27 sign-in and credit usage work when its token lives in the system's secure credential store rather than `credentials.json`. BlindPilot reads the existing token without copying it into the file and still supports older file-based accounts.
- FreeBuff prompts and custom question answers use terminal paste events, preserving newlines, accented characters, and emoji that raw keystrokes discarded.
- FreeBuff follow-ups wait in BlindPilot's queue while a turn runs. Steer stops the current turn and resumes the same conversation with the new instruction, because writing into a busy terminal could report success while losing the instruction. Stop pauses pending messages; `/queue list`, `/queue clear`, and `/queue resume` manage them.
- FreeBuff `/history` and `/usage` open BlindPilot's conversation history and credit status instead of being sent as model prompts.

## v0.43.6 - 2026-10-12

- FreeBuff conversations stay with the terminal that created them. BlindPilot now checks the process ID in FreeBuff's own boot log rather than taking whichever new chat folder appeared most recently, so another tab cannot take over a new conversation. Resuming a missing chat or one from another folder is refused before the CLI starts: current FreeBuff silently falls back to a different recent conversation when it cannot find the requested ID. FreeBuff Desktop conversations therefore open in a read-only viewer, where the transcript can still be read and copied, instead of being passed to the CLI as though it could continue them.
- FreeBuff startup and continuation use the boot log from the actual terminal launch, including a terminal started ahead of time. An empty resumed log no longer means the CLI is ready, the finished sign-in milestone clears the disconnect written during boot, and a replacement terminal handles its own model picker afresh. An answer that repeats words from the prompt no longer moves the reading boundary past earlier paragraphs. Recent Conversations also includes chats in FreeBuff's older unbucketed folder and reads small Desktop threads from large shared databases.
- FreeBuff's Windows terminal releases its pipes and pseudoconsole when launching fails, closes its output before shutting down the pseudoconsole so older Windows versions cannot hang, and never checks a released process handle after closing. Stopping also ends background children such as detached MCP servers. Batch launchers preserve spaces and literal shell characters in folder names, including ampersands and percent signs, instead of splitting or expanding them as commands.
- FreeBuff model settings are preserved when the existing file is damaged or cannot be read, and failure to save BlindPilot's selected model is reported instead of being swallowed. The selected model is saved atomically. Invalid catalog-cache timestamps become cache misses, and cyclic aliases in a compiled model catalog are ignored instead of crashing the model picker.

## v0.43.5 - 2026-10-12

- FreeBuff no longer opens a terminal window -- for real this time. The previous release removed BlindPilot's own console claim, but the library that created FreeBuff's pseudo-terminal (pywinpty) allocates a console in its host process on the way: a windowless BlindPilot gained a real console window, titled with its own executable, at every FreeBuff launch, hidden again by the console watcher only after it had appeared and taken screen-reader focus (NVDA announces it as "terminal"). BlindPilot now creates the pseudoconsole itself through `CreatePseudoConsole`, which allocates nothing in this process; pywinpty is gone from the build. A watcher still hides any console FreeBuff's own tools raise. Measured live in a windowless process: the console handle is 0 before, during, and after a FreeBuff launch and a full turn.
- FreeBuff messages are no longer lost at launch. Current FreeBuff paints its composer about a second before it can accept input, and keystrokes typed in that window vanish; it also no longer writes the "Reconnection detected" log line the message hold waited for, and a launch whose chat folder had not appeared yet counted as ready. The hold now releases on the boot milestone both measured releases (0.0.180 and 0.2.26) write -- the sign-in fingerprint line in the chat's own log -- or on a visible reconnection, and a launch with no chat yet counts as still starting. Live check: a turn that previously died with "FreeBuff dropped its session" now answers in about thirteen seconds.

## v0.43.4 - 2026-10-12

- FreeBuff no longer opens a terminal window. BlindPilot used to claim a console for itself before starting FreeBuff's hidden terminal, and Windows creates that console already visible -- a window titled with BlindPilot's own executable flashed at start-up, when switching to FreeBuff, and at the first message, and could take screen-reader focus with it. A pseudo-terminal (ConPTY) creates no window at all, so no console is claimed any more; a watcher still hides any console FreeBuff's own tools raise. Nothing about how FreeBuff is driven changes: upstream still offers no headless or JSON mode (the request, CodebuffAI/freebuff#947, is still open), so the hidden terminal drives its TUI while the finished answer is read from the chat files FreeBuff writes.
- FreeBuff now starts with `--trust-agents`, upstream's opt-in for unattended runs. A project carrying `.agents` or `mcp.json` files otherwise stops on FreeBuff's trust prompt inside the hidden terminal, where nobody can answer it, and the message died after two silent minutes. BlindPilot already runs every agent in the chosen folder without asking, so the prompt is answered at launch instead.

## v0.43.3 - 2026-10-11

- Recent Conversations (Ctrl+Shift+H): opening the window and changing the backend or folder no longer freeze BlindPilot while history is read. The window opens with a loading message and stays usable while the scan runs in the background, then announces the conversation count or an error. Results from an older folder or backend choice are ignored, and closing during loading is safe. Large history stores can still take time to finish loading.
- Recent Conversations: arrowing through the list once again tells screen readers which conversation is selected. The Last exchange preview handler had consumed the selection event before the list could send its accessibility notifications. Those notifications now happen before a dialog's selection handler, fixing the same silence in the Hermes conversation picker while keeping the preview and running-turn warning working.
- Recent Conversations: closing the dialog immediately invalidates pending history and preview results, including on macOS where the native window can remain alive until a later event-loop pass. A result queued before closing cannot announce a conversation count or schedule another preview after closing.

## v0.43.1 - 2026-10-10

- muse.ai: the conversation now shows what muse.ai is actually doing, as it happens. BlindPilot follows muse.ai's live Activity feed alongside the chat, so each task it starts ("muse.ai started a task: Check disk and uptime"), what it says it is doing in it, and every tool call (the command it runs, the file it writes or deletes) becomes a row the moment muse.ai reports it, with the command named. Only work by the conversation's own chat agent is shown. A turn also says "Connecting to muse.ai." and "Connected to muse.ai." before it sends.
- muse.ai: steps such as "muse.ai: Verifying ports" stopped reaching the conversation. muse.ai's live stream does not arrive in order, and when the reply's first status beat the echo of the sent message, the reply was taken for older work and none of its steps were kept. A reply now counts as the turn's when its first status is stamped after the message was sent, and steps that arrive early wait for the echo.
- muse.ai: status messages the agent posts while it works ("## Status ...") reach the conversation the moment they are finished, from the live stream, instead of on the next history read a few seconds later. A message is never shown twice, whichever source sees it first.

## v0.43.0 - 2026-10-09

- Claude Code: when a turn reports that one of your plan's limits (five-hour, weekly, or a model's weekly) has passed its warning level or been reached, BlindPilot says so once, in every narration mode, with how full it is and when it resets ("Claude Code Weekly limit: 92% used, resets Mon 12 Oct 14:00 (in 2 days 22 hours)."). It is said again only for a new window or when the limit is reached. Before, the figures were only in Session Status, so a limit could run out mid-task with no warning.
- Recent Conversations: a Last exchange box (Alt+T) under the list shows the selected conversation's last message and the answer to it, read in the background a moment after the selection settles, so arrowing stays quick. Long text is cut at about 1,200 characters. Works for every backend Recent Conversations lists.
- Linux: switching between Agent and Chat mode no longer trips wxGTK's "invalid menu item" assertion on the muse.ai submenu while it is out of the Model menu.

## v0.42.0 - 2026-10-09

- Saved Prompts (Conversation menu, Ctrl+Shift+P): a library of messages you send often, each with a name. Enter or Use puts the selected prompt into the prompt box at the caret, replacing any selected text, ready to edit and send. New starts from what is already typed in the prompt box, with its first few words as the name, so saving the message you just wrote takes two keystrokes. Edit, Delete (asks first), Move Up and Move Down manage the list, and every change is saved at once in BlindPilot's config. Works with every backend.

## v0.41.0 - 2026-10-08

- muse.ai: the status line and live status row now show what the agent says it is doing while it works ("Searching", "Fetching release", "is responding"), as the muse.ai web app does, instead of only a step count. The compatibility hook for muse-cli 0.3.2 lets `muse-cli watch` subscribe to the conversation's chat the way the web client does and stream each update as it arrives; muse-cli's own watch never saw side-chat activity and printed nothing until it ended. Works for the main chat, side chats, and followed chats. Statuses replayed from before the turn are ignored, and the step count returns if the live stream ends.
- muse.ai: each real step the agent reports ("Searching", "Fetching issues") is also added to the conversation as a row and read out, while general "is working"/"is responding" notices stay on the status line. Rows start only once the sent message itself comes through the live stream, past the chat as read just before sending, so a job left running after Stop or a quick retry of the same words cannot record old steps under the new reply. Rows are live only; muse.ai history does not keep them.

## v0.40.0 - 2026-10-08

- muse.ai: Feed can open article and social links, prepare a discussion in chat, and run linked ideas. Ideas can run the whole idea or selected parts, then open the execution chat. Discussion drafts include the item's details and stay unsent until you press Send.
- muse.ai: Schedules can run enabled tasks immediately and read run history, including summaries and errors. The compatibility hook adds the current web client's Run now route missing from upstream muse-cli 0.3.2.
- muse.ai: Goals is now in the Model menu. Read goals, child goals, and updates, discuss them, edit title and description, change status, delete with confirmation, and accept or dismiss suggestions. Accepting a suggestion starts its work.
- muse.ai: restored chat history carries its sequence into the watcher so an action's quick reply is not lost before the first follow-up check.

## v0.39.0 - 2026-10-08

- muse.ai: the main conversation now appears as Main chat in Recent Conversations (Ctrl+Shift+H), alongside your side chats. Selecting the muse.ai backend or opening an unnamed tab with it selected loads the main chat and its history, ready to continue. New Conversation still starts a separate side chat, and reopening an existing chat continues that chat. If the main chat cannot be found, your prompt stays unsent rather than going to a new side chat.
- Python CLI probes now use UTF-8 output, matching how BlindPilot reads them. On Windows, muse.ai history containing arrows and other Unicode characters could fail to print and appear empty.
- muse.ai: Model now offers Approvals, Schedules, Feed, and Ideas in place of its unavailable permission modes. Native lists and readers show pending and recent approvals, scheduled tasks with cadence and next run, complete feed text, and idea details. Pending approvals can be allowed once or denied, and are also surfaced during running turns. Bypass mode never silently approves Sentinel actions; stopping leaves them undecided.
- muse.ai: a compatibility fix for muse-cli 0.3.2 reassembles large incoming gateway replies before decoding them. Approval lists and other larger responses previously failed with a corrupt wire-format error. The fix is limited to muse-cli processes launched by BlindPilot and ships inside the application.

## v0.38.0 - 2026-10-08

- Command Code: every slash command works, as in its console. The picker adds the commands Command Code's agent offers in the folder (skills, mod commands, /loop, /peek; read over `command-code acp`, cached per folder), sent as typed, and the console's built-ins from `command-code --help`. A console-only command (/context, /usage, /status, /export, /todos, ...) runs in Command Code's console off screen on the same conversation (`--resume <id> "/command"` in a hidden pseudo-terminal), and what it shows is added to the conversation. Menus list their choices. Requested by a BlindPilot user on Telegram.
- muse.ai: progress is the last row of the conversation, changed in place (not spoken, no selection move), as well as on the status line; removed when the turn ends.
- muse.ai: a turn stays open after muse.ai answers until the chat has been quiet for 45 seconds, so a "still on it" answer no longer ends it, and an open muse.ai tab checks the chat every 30 seconds while idle and follows it again when muse.ai posts or works.

## v0.37.3 - 2026-10-08

- muse.ai progress on the status line: while muse.ai works (a sent message or a followed chat), the tab's status line says how many steps it has taken and when the latest was, and the progress report (what is it doing) says the same. Nothing is spoken or added to the conversation for it.
- Fixed: a muse.ai message could be taken while its text was still arriving, cutting an answer short. A message is now used only once two reads agree on its text.

## v0.37.2 - 2026-10-08

- Reopening a muse.ai chat that muse.ai is still working on follows it: BlindPilot says so, reads each status update as it is posted, and shows the answer when it comes, instead of leaving a blank response. Stop ends the following, not the work. Nothing is sent to the chat.

## v0.37.1 - 2026-10-08

- Fixed: Recent Conversations (Ctrl+Shift+H) did not open at all. Its picker grid was declared two rows high and the Sort picker made three, which wx refused, so nothing in the dialog could be used, for any backend, muse.ai included.

## v0.37.0 - 2026-10-08

- New backend: muse.ai, Meta's personal agent on its own cloud machine (not Muse Code), driven through muse-cli (`uv tool install muse-cli`, sign in with `muse-cli auth export`). Each conversation is a muse.ai side chat; every status update the agent posts during a turn goes into the conversation, then the answer. Connection notices are left out. Messages sent mid-turn queue.
- The Backend menu and every backend list are in alphabetical order. Each backend's send sound keeps its pitch.
- Recent Conversations lists muse.ai side chats, Codex conversations from its new SQLite store (Codex moved them out of ~/.codex/sessions, so none were listed; the Codex desktop app's threads come with them), FreeBuff Desktop threads, and Claude Desktop's Cowork sessions. Command Code Desktop's threads were already listed. Claude Desktop's ordinary chats live on claude.ai and cannot be read here.

## v0.36.0 - 2026-10-08

- Everything What Agents Know (Ctrl+Shift+I) lists can be edited in place: Edit (Alt+E) in the list or in the reading view makes the text editable, Save or Ctrl+S writes it back (a whole file, one Command Code taste line, or one Hermes entry), and closing with unsaved changes asks. An emptied taste or Hermes entry is refused in favour of Delete.

## v0.35.0 - 2026-10-08

- What Claude Knows is now What Agents Know (Ctrl+Shift+I): every backend's memories, tastes, instructions, skills, agents and settings, grouped by backend and kind with counts (Claude Code, Codex, Hermes, Command Code, Gemini CLI, opencode, and the settings of the rest).
- Add and delete, after asking: Claude Code memories (front-matter file plus its MEMORY.md line, which deleting also removes), Command Code tastes (one bullet of taste/<category>/taste.md, new categories allowed), and Hermes memories (one §-separated entry of MEMORY.md or USER.md). Delete key and Alt+A in the list.
- Front-matter descriptions in double quotes are decoded, so quotes read as quotes.

## v0.34.1 - 2026-10-08

- What Claude Knows lists the skills, agents, commands and rules in the .claude folders above a nested tab folder, up to the repository root, and lists AGENTS.md with the CLAUDE.md files. Settings still come from the working folder only (#74, from Codex review of #73).

## v0.34.0 - 2026-10-08

- What Claude Knows (Ctrl+Shift+I, Model menu) lists Claude Code's instructions, memories, skills, agents, commands and settings by kind with counts, for the config folder and the tab's project. Enter reads a file; Edit in Your Editor opens it. Memories and skills are labelled from their front-matter name and description. BlindPilot never writes these files. Modelled on The Chat Place (#73).
- Fixed: every Claude Code send failed with a TypeError in 0.33.1, because the permission handler reached the worker twice. The Claude turn's own weakly held handler now replaces the default (#73).

## v0.33.1 - 2026-10-08

- Codex permission prompts in Default mode: the tool request now opens the permission dialog (naming Codex as the asker) instead of being silently declined. Other modes keep their automatic answers. The dialog itself is backend-neutral now.

## v0.33.0 - 2026-10-08

Seventeen features from an audit of The Chat Place (kellylford/AIChat), PRs #56 to #72.

- Claude Code permission prompts are answered instead of silently denied outside Bypass permissions: Allow, Allow for this session (kept in memory, never written to a settings file), or Deny with a reason. Plan mode's plan can be approved into Accept edits or Default, or sent back with what to change (#62).
- Changed Files (Ctrl+Shift+D) lists what differs from the last commit in the tab's git repository, and reads each file's changes as Added, Removed and Unchanged lines. Same for every backend (#61).
- Session Status says how full the context is for Claude Code and Codex, and BlindPilot warns once past 80% (#60).
- Turn Status (Ctrl+Shift+T): how long the running turn has worked, its last step, and what is queued; attached Hermes turns are counted from the attach (#58).
- A system notification when a turn finishes, fails, asks a question or wants permission while BlindPilot is in the background; choosing it brings the tab forward. Off in Preferences (#59).
- Export Conversation (Ctrl+E) as Markdown, a web page, or plain text (#57). Shift+Enter reads a whole response as a formatted page for browse mode, fetching nothing (#66).
- Repeat Last Announcement (Ctrl+Shift+R) (#56). Your message is read back as it is sent, code blocks left out; off in Preferences (#65).
- F3 and Shift+F3 step through matches of the last search (#63). F6 and Shift+F6 move between the tab strip, responses, prompt and status bar (#64). Ctrl+Shift+C copies a response's last code block (#67).
- Recent Conversations can be sorted, renamed (F2) and hidden (Delete), in BlindPilot's own config (#70).
- Only one copy runs at a time; on Windows a second launch brings the first forward (#68).
- Help, Report a Bug (#69) and Help, Keyboard Shortcuts (F1) (#72).
- Help, Check for Updates asks before an install would stop a running turn or lose an unsent message (#71).

## v0.32.1 - 2026-10-06

- A Gemini CLI turn refused because Google no longer serves personal Google accounts there (IneligibleTierError, since June 2026) now says so and points to Antigravity CLI, instead of reading a Node stack-frame line. The setup wizard's Gemini sign-in page warns about it up front. Stack frames are never taken as a turn's error detail.
- Streamed answers no longer end with a blank row: a whitespace-only tail is not emitted. Shared by Antigravity, Gemini CLI, Command Code and Muse.
- Chat mode's Gemini model list leaves out native-audio models (gemini-2.5-flash-native-audio-*), which Google's model list returns but which cannot chat. Found live with a real AI Studio key.
- Antigravity CLI rechecked live at 1.3.0: a tool-using turn and a resumed turn run end to end through the worker.

## v0.32.0 - 2026-10-06

- A research and integration design document for "Continue with ChatGPT" sign-in is added to the repository's docs, covering OpenAI's Sign-in with ChatGPT protocol, OAuth 2.0 with PKCE, ID-token validation against OpenAI JWKS, and how a ChatGPT-plan account would share its lifecycle between the chat subsystem and the pooled Codex process. No product code changed; the design awaits review.

## v0.31.0 - 2026-10-05

- Gemini CLI and Antigravity CLI are agent backends. Both are driven headless, one process per message: Gemini CLI with its prompt on stdin and `--output-format stream-json`, resumed with `--resume <session id>` (measured at 0.62.0); agy with `--input-format stream-json --output-format stream-json`, resumed with `--conversation <id>` (measured at 1.2.17). agy's plain `-p` waits on a sign-in a windowed run cannot give, where stream-json input fails at once with a result naming the problem, so that form is used. Tool steps are phrased the way Claude Code's are, from each CLI's tool names, and failures are reduced to the API's own message.
- Both sign in with a Google account, through each CLI's own sign-in: the wizard opens the CLI in a visible terminal (`gemini --screen-reader`, `agy`), the CLI opens the browser, and the credentials it caches are what headless turns run on. Neither CLI exits after signing in, so instead of waiting for the terminal to close the wizard polls the CLI's signed-in check -- Gemini CLI's chosen `oauth-personal` method plus its cached `oauth_creds.json`, agy's `models` list -- and moves on when it says yes. Agent mode hands neither CLI an API key; keys are Chat mode's.
- Gemini models that cannot hold a conversation (speech, image, video, embedding, live) are left out of Chat mode's model list.

## v0.30.0 - 2026-09-29

- Pressing Stop no longer sounds like it did nothing on Muse Code, Command Code and FreeBuff. Each of them reports a stopped turn through the same callback as a finished one, and the window read that as "the turn beat the cancellation": it switched narration back on, played the received cue and read the partial answer aloud, which is exactly what a Stop that failed sounds like. The turn had in fact stopped -- measured live against Muse 1.4.1, mid-tool and before the first token, with the tool cancelled and its file never written. A completion that arrives after Stop is now dropped, decided on the worker's thread as it lands, so an answer that really did finish first is still delivered, and what streamed stays in the transcript. Claude Code, Codex, Hermes and opencode already ignored their own completion after Stop.
- Stop now stops the subagents a task started, on every backend that has them. A turn's own interrupt ends the turn and leaves its children working, so each worker now names them: Claude Code gets a `stop_task` control request per running agent before the interrupt, Muse gets `subagent/stop` per native subagent and `workflow/cancel` per workflow run, Hermes gets `subagent.interrupt` per delegated child, Codex interrupts each spawned agent's own thread, and opencode aborts each child session its task tool opened. Command Code and FreeBuff end the whole process tree, which already took their agents with it. Verified live on Muse: a subagent running a 45-second command was stopped and never wrote its marker.
- A Subagents running list shows what a task's agents are doing, the way a terminal agent shows its fan-out. It sits between the tab strip and the responses and is in the tab order only while an agent runs; each row gives the agent's name, its state, and the last thing it did, and Enter opens the agent's activity in a read-only edit field that keeps up with it while open. Each backend's own reports feed it, taken from its documentation and checked against the installed CLI or source: Claude Code's `task_started`, `task_progress` and `task_notification` events and the messages its agents mark with `parent_tool_use_id`; Codex's `collabAgentToolCall` items, with each spawned agent's thread now read on the turn's inbox; Hermes' `subagent.*` events relayed on the parent session; Muse's `subagent_spawn` and `subagent_wait` tool calls, which is how 1.4.1 was measured running children, plus the `subagent` and `workflow` items its schema describes; opencode's task tool and the child session it opens; Command Code's `subagent_start`, `subagent_progress` and `subagent_stop` frames; and FreeBuff's agent blocks in its saved chat. Agents that finish leave the list with the next turn; Claude Code's background agents stay listed across turns until they report.
- Codex agents' own questions are answered instead of declined unread. A spawned agent runs on a thread of its own, and nothing was reading it, so its approval requests were refused without a word and it worked on without them; they are now answered under the tab's permission mode, as the conversation's own are. opencode's child sessions ask their permissions on the same stream and are now answered too, and a child's text and idle signal can no longer leak into the parent turn's answer or end it early.
- The test suite no longer ends with wxWidgets' "UnregisterClass failed ... Class still has open windows". Destroyed windows are only freed when the event loop idles, which a test run never let it do; the session fixture now runs one idle pass at the end.

## v0.29.30 - 2026-09-29

- The Command Code effort picker offers the levels the CLI accepts. Upstream narrowed the vocabulary to low, medium, and xhigh, so the high and max the picker offered failed the turn with "Unknown effort"; both are gone, measured against 1.69.0 on the default model and a named one. A level sent to a model that takes no effort at all -- Kimi-class models answer that they have no adjustable reasoning effort -- used to end the run before it started; the turn now runs again once without the flag and says so, and only a run that produced nothing is ever rerun, so a mid-turn mention of effort can never spend the prompt twice. The finish path joins the stderr reader before it decides anything, because stdout can end while the refusal line is still in the other pipe.
- Command Code names its newest withheld tool, and its events are re-verified. schedule_wakeup joined the headless denylist after the list was measured, so its refusal now explains why no mode can grant it like the other nine. The whole event surface was re-measured at 1.69.0 -- permission modes, model catalog, stream shapes -- and a full worker turn was run live to prove it.
- opencode attachments travel as file parts the model reads. Pictures and text files used to arrive as bare paths in the prompt text; the server takes file parts with inline bytes, measured with a PNG round-tripped through prompt_async, so images and readable text now travel as data URLs and anything else is named by path. A live worker turn delivered an image the model named, and a file-only prompt carrying a text file was read and answered. Steering sends its own message without the turn's attachments, and replayed prompts name their files back, including a message of bare files.
- opencode turns say what they changed and what they delegated. Patch and subtask parts fell through the event reader in silence -- hundreds of them in an ordinary database, each naming changed files or a delegated run -- so turns now announce them once each, alongside files the turn produces and a generic line for any part kind a newer opencode streams that this BlindPilot has never heard of. Step lifecycle stays quiet, and the user's own file parts are left to the prompt row.

## v0.29.29 - 2026-09-29

- Muse Code conversations now list in Recent Conversations and reopen like every other backend's. Muse was the only backend with no history reader, so a past Muse conversation could only be continued by pasting its session id. BlindPilot now reads Muse's session index for the listing -- title, folder, recency -- and replays each conversation from its session log's run events, with the same folder filter the other backends have. On Windows both live inside the WSL distribution Muse runs in, so they are read through WSL: the index with a WAL-safe query of the kind Hermes' history uses, and the log with a capped fetch whose parser tolerates the cut. When none of the known store locations holds an index, a live host is asked where its data lives, which survives a layout nobody has seen; macOS keeps its sessions under the same `~/.local/share/muse` path, confirmed by third-party indexers.
- A permission mode picked mid-conversation now reaches the Muse session it belongs to, and a reopened conversation parked on a question or an approval is asked again instead of staying wedged. The mode used to be sent at session start only, so every later turn ran under the first turn's mode; a resumed session is now switched onto the window's mode, measured working, with a spoken line when the host refuses. The pending list is drained after every resume, and a prompt can arrive three ways at once -- the server request, its notification twin, and the pending list -- so all three are answered once. Long or compacted conversations, which the host serves without inline history, are replayed by paging the view instead of coming back empty.
- Attached images now travel to Muse as pictures the model sees, and the slash picker lists Muse's own skills for the folder. An image used to arrive as a bare path in the prompt text, which named a file the model could not open -- on Windows it named a path inside a distribution the host cannot see. Pictures now travel as base64 parts, verified live with the model describing the attached image, while other files are named by paths translated for the host. Typing a leading `/skill` the CLI lists submits a real skill call with the typed line kept as the transcript text; anything else starting with a slash stays plain text.
- The status report for Muse now carries the subscription window the last turn observed, and says the version instead of a warning. `usage/read` answers what its own host process has seen, so a fresh host asked out of nowhere observes nothing; each turn now stashes what its live host saw, and the report reads the five-hour and weekly windows back until both reset. The version line ran a bare `muse`, which starts the interactive agent and prints a workspace-trust warning, instead of `muse --version`; it now passes the flag.
- Stopping a Muse turn uses the runtime's priority lane, and clipped outputs are fetched whole. Both `turn/interrupt` and `turn/cancel` were measured ending the turn as cancelled with instant acknowledgements, mid-stream and before the first token alike; the stop button now sends the interrupt the protocol reserves for it, without a retract, which was measured never to come back as an event. A tool result past the view's ~64KB budget arrives clipped with a reference to its full bytes, and BlindPilot now fetches those bytes -- text or base64 -- up to a megabyte, marked when the fetch itself stops short; a clipped answer, which has no such reference, is completed from the durable session log, merged only when the log extends what streamed.
- Backend Settings for Muse points at its real settings and project rules. It listed `auth.json`, which configures nothing and invites breaking the sign-in by editing it; it now lists the global `settings.json` and the folder's `AGENTS.md`.

## v0.29.28 - 2026-09-27

- Updating Hermes no longer reports a finished update as a failure with a number like "exited with code 4294901760". BlindPilot updates Hermes by running its official PowerShell installer through `iex`, and that installer deliberately never calls `exit` itself, so it cannot close the window it was typed into; the process exit code is therefore whatever the last native command inside the installer happened to return, and a negative one arrives unsigned -- 4294901760 is plain -65536, measured against Windows PowerShell. The installer's own failure guard does not reach the process code either, so the exit code carried no verdict at all, while the update path failed on any code that was not zero -- against its own written rule, and against the install path, both of which measure success by the working launcher afterwards. The verdict now comes from the only fact that does mean something: BlindPilot reads the version Hermes reports before running the installer and again after it. A newer version is announced with the number it now reports, whatever the installer process exited with. The same version with an installer that did not finish cleanly says the update may not have completed, points at the installer output above, and says to try again, which is safe. A missing launcher is still named.

## v0.29.27 - 2026-09-27

- Installing Hermes no longer dies at "Downloading Python" on a computer whose AppData is synced. A first-run install stopped with "Failed to create Python minor version link directory ... (os error 448)", the installer then exited 0, and all BlindPilot could say was that `hermes` was not found afterwards. Hermes' installer bootstraps a Python with uv, and uv keeps the interpreters it downloads in `%APPDATA%\uv\python` -- the roaming folder, which is exactly the one a cloud-sync client or a roaming profile turns into a reparse point that Windows refuses to place a program underneath. BlindPilot now asks for `%LOCALAPPDATA%\uv\python` instead, where uv already keeps its cache and no sync client goes, for both Install and Update; a folder chosen by hand with `UV_PYTHON_INSTALL_DIR` is left alone, and when the roaming folder is recognisably synced the new location is also written to the user's environment so that the same bootstrap run later from a terminal by `hermes update` finds it. If an install still ends with no `hermes`, BlindPilot now says that Windows refused to put Hermes' Python in a synced folder and which setting to change, rather than leaving the installer's translated error -- on the reporting machine it was in Polish -- as the only explanation.

## v0.29.26 - 2026-09-25

- Muse Code in bypass mode can reach your network and Windows. BlindPilot started `muse serve` with Muse's shell sandbox left on, and that sandbox is fixed when the host starts, so asking for bypass could not lift it. Every command Muse ran had no local network, could not start Windows programs from WSL, could not write to its home folder, and lost anything saved in /tmp by the next message, so a request such as "set this app as the home screen on my TV" failed on the first turn and died outright on the second, when the adb it had downloaded was gone. In bypass mode BlindPilot now starts Muse with `--disable-sandbox --trust-workspace`, the same two things Muse's own `--yolo` turns off. The other permission modes keep the sandbox.

## v0.29.25 - 2026-09-25

- Command Code no longer opens console windows on Windows while it builds or runs things. Its background commands, such as builds and dev servers, are started detached, which on Windows leaves them without a console, so every console program they ran (cmd, PowerShell, compilers, npm) popped up a window of its own and could take focus away from BlindPilot. BlindPilot now hands Command Code a small Node preload that keeps any command it asked to hide on the hidden console BlindPilot started it with.

## v0.29.24 - 2026-09-25

- Claude Code's model picker says which version each choice is. The list only offered aliases such as "opus" and "sonnet", so people looking for Opus 5.5 could not find it. Each entry now names the model it currently resolves to, such as "opus: Opus 5.5", "sonnet: Sonnet 5", "haiku: Haiku 4.5" and "fable: Fable 5.1", read from the installed Claude Code rather than written into BlindPilot, so a new model shows up the day Claude Code ships it. Picking an entry still hands Claude Code the alias, and a full model ID can still be typed.

## v0.29.23 - 2026-09-25

- Command Code tool steps read the way Claude's and Codex's do. A step said the raw tool name and the whole absolute path, such as "read_file: C:\Users\...\a.txt"; it now says "Reading a.txt", "Editing a.txt, 1 line added, 1 removed", "Running: git status" or "Listing src", using the same wording Claude's steps have always used.
- Command Code results show the tool's output on its own, as on Claude and Codex, instead of repeating the tool's name in front of it.
- Command Code's thinking, when shown, is one row per thought rather than one row per word.
- Command Code's narration between tool calls is its own paragraph and is said before the tool runs. Each message's heading or line was held back waiting for a sentence end and then glued onto the next one, such as "## Reading a.txt## Editing a.txt".
- A streamed answer on Command Code or Muse is no longer split mid-word at a full stop that the next chunk carries on, such as "*." then "txt".
- Command Code's partial tool output no longer adds a bare "tool_update" row.

## v0.29.22 - 2026-09-24

- Streamed answers from Muse Code, Hermes and Command Code keep their Markdown shape. Each sentence was parsed as a row of its own, so numbered lists lost their numbers and lines split at their colons. Sentences are still spoken as they arrive, but a row is added only once its paragraph, list or heading is finished, and rows are only appended, so the list never rebuilds under the reader.
- Hermes keeps the spaces and paragraph breaks between streamed sentences instead of running paragraphs together.
- Muse tool rows name what they are about: search shows its pattern, and write_todos lists its items instead of reading out its bookkeeping JSON.

## v0.29.21 - 2026-09-24

- Muse Code no longer says it refused a permission you gave. Under load Muse 1.3.0 answers a permission choice with an internal error even though it has already saved the choice and the command runs, so BlindPilot read out a refusal that never happened. BlindPilot now sends the same choice once more with the same command id, which Muse answers with its first result, so you only hear a refusal if the second try fails as well. That also covers the rare case where Muse really did lose the choice, which would otherwise have left the turn waiting.
- Answering a Muse question in your own words works. A typed answer was sent as though it were one of the listed options, which Muse rejects, and the turn then waited on the question forever. It is now sent as your own text.
- Closing a Muse question without answering it, or pressing Stop while one is open, tells Muse the question was declined. Before, an empty answer was sent, Muse rejected it, and the turn stayed stuck.
- BlindPilot now sends Muse the short acknowledgement Muse's protocol requires when it shows a question or a permission request.
- Two requests sent at the same moment, for example pressing Stop while a turn is sending its own request, can no longer be given the same number, on Hermes or Muse.

## v0.29.20 - 2026-09-24

- Muse Code no longer hangs when it asks permission. Allow, Reject, Stop and steering were sent in a form Muse 1.3.0 silently ignores, so any turn that needed approval waited forever and Stop stopped nothing. They now reach Muse, and if Muse refuses one, the refusal is read out instead of lost.
- The Muse permission menu offers Muse's own choices. BlindPilot used to show a fixed Allow once, Allow for this conversation, Deny menu, but Muse 1.3.0 offers Allow once, Always allow in this workspace, and Reject, so two of the three old answers were invalid. The dialog now lists exactly what Muse offers, in its own words.
- Piped commands such as git status piped into head run under Muse. Muse approves each stage of a pipe separately, and only the first stage was ever answered, so the command stalled.
- Muse's thinking is read as thinking, not as its answer. Its reasoning summary was spoken and saved as though it were the reply.
- Muse answers are spoken once. Each message was read as it streamed in and then read again when it finished, and when a turn had more than one message only the last was kept as the answer.
- Muse's internal housekeeping is no longer read out. Every turn used to say "agentMessage" and "Reminder child session" twice.
- A model picked for a reopened Muse conversation is now used. The model was only ever sent when a conversation started, so changing it later did nothing. The picker also lists Muse's model ids, which is what gets sent back.
- Muse's max reasoning effort is offered now that Muse accepts it.
- A blank piece of a streamed answer no longer makes the screen reader say just the backend's name, on any backend.

## v0.29.19 - 2026-09-24

- The macOS download is built for Apple Silicon only. The release notes shipped with this version were still those of 0.29.18.

## v0.29.18 - 2026-09-22

- Each tab keeps its own backend. The backend was one app-wide setting, so choosing Codex for a new tab moved every other tab to Codex too, and the next message typed into a Claude tab silently started a Codex conversation. Model, Backend now changes the visible tab only; a new tab starts on the backend of the tab in front, the menu follows the tab you switch to, and resuming a past conversation puts only its own tab on that conversation's backend. While the open tabs use more than one backend, each says where it sends: the tab name starts with the backend, the prompt is called "Codex prompt" and so on, switching tabs announces it, and the send sound is pitched per backend. With a single backend nothing reads or sounds any different. Suggested by a user who sent a message to the wrong place.
- The version inside the app is right again. 0.29.17 was released still calling itself 0.29.16.

## v0.29.17 - 2026-09-22

- The three JSONL transcript formats (Claude Code, Codex, Command Code) are read by one reader instead of three copies. No behaviour change. Contributed by blindndangerous in #53.

## v0.29.16 - 2026-09-21

- FreeBuff's message divider is no longer read out as the answer. 0.0.180 draws each message in the transcript under a divider carrying the time it was sent - `[05:23 PM]` - so a message is two lines rather than one. The prompt's divider sits above the reading's boundary and went unread by accident; a steer's sits below it, so removing the steer's own line left the divider behind and it was spoken on its own, and joined onto the front of the next row. The divider above a matched line is now part of that message's span, recognised by shape so that a release which stops drawing dividers takes nothing with it. Found by running the backend against the installed FreeBuff 0.0.180 rather than by reading it: the steered turn put the person's own instruction in front of them as the model's words, copy marker and all, and repeated the same thinking paragraph four times as the section the reading compares against shifted underneath it. The same run confirmed what had only ever been assumed - the catalog scan reads all five of 0.0.180's models out of its executable, the boot hold, the reasoning split, session discovery and completion all work on a release the suite has never seen, and after the fix a steered turn reads `pong` and `kumquat`, one row each, with no echo of the message that asked for them. Also records the live measurements in `docs/code-audit/freebuff.md`.

## v0.29.15 - 2026-09-21

- A steered FreeBuff message is no longer read out as part of the answer. Steering types a second message into the same composer the prompt went through, and FreeBuff writes it into the transcript exactly as it writes the reply - plain text, with nothing to say whose words they are - which is why the reading cuts the transcript at the echo of what was typed. Only the prompt was ever looked for, so a steer's echo landed inside the section that gets spoken and the person heard their own instruction read back as though the model had said it. Moving the boundary to the newer echo would have cost the answer above it, and on the path where no saved chat can be found that is the first half of the turn's work, so the echoes are taken out instead: every message typed this turn is remembered, and the lines each one covers are skipped when the reading is built. By span rather than by the one matched line, because an echo the terminal had to wrap is taller than one line, which fixes the older half of the same bug - a long prompt's wrapped tail was read as the answer too. The last open item from `docs/code-audit/freebuff.md`.

## v0.29.14 - 2026-09-21

- The update dialog's worker test no longer calls GitHub. Its stand-in carried a `check` that nothing read, a leftover from the injectable check that went in 0.29.9: `UpdateDialog._check_worker` asks the module's own `fetch_latest_release`, so every run made an unauthenticated request to the GitHub API. On a machine that has spent its anonymous rate limit that answers 403, and the `HTTPError` holds an unopened response body that warns when it is collected - which `-W error`, the command CI and the release workflow both run, turns into a failure in a test about what the dialog does after `wx.App` is gone. The answer is stubbed at the seam the worker actually uses, the dead field is gone, and the test still fails if `_call_after`'s no-application guard is removed. No product change.

## v0.29.13 - 2026-09-21

- A FreeBuff turn that runs on a model you did not pick now says so out loud. FreeBuff drops models between releases, and when the chosen one is gone from the picker there is no card to walk to, so after five seconds BlindPilot presses Enter on whatever is highlighted and runs the turn on that. The row announcing the swap was filed as agent activity, and Narration, Keep up drops every kind but "assistant" and "notice" - so the one mode where an answer unlike the chosen model's is least likely to be noticed was the mode that never heard why. It is a notice now, the kind that is spoken whatever the narration mode, as the boot hold and the mid-turn drop beside it already were.
- A reopened FreeBuff conversation keeps its own id when its chat folder cannot be found. A chat deleted since the history list was drawn, or filed under a bucket this release no longer uses, leaves the turn in the state a brand-new conversation is in - no chat path - and the rule that learns a new conversation's id was armed on it: whatever appeared under FreeBuff's projects since the turn began. A folder created by another tab's FreeBuff turn is exactly that, so the id was overwritten and the next message resumed a conversation nobody had opened. It happened twice over, once in the watching loop and once where the turn decides what to prewarm for the next message; both now ask one helper, which answers only for a turn that began without an id. The watching loop also stopped walking every project bucket once a second for the whole of a resumed turn that could never succeed at it.
- Help, About BlindPilot names all seven backends again. The sentence listed five and had already been corrected by hand once, when opencode and Hermes were added; Muse Code and Command Code were both shipped without it, in text a screen reader reads aloud. It is built from the backend table now, so the next backend cannot go missing from it, and a test holds it there the way the README's own has since the same thing happened to the README.
- The FreeBuff surface was audited end to end; the report is `docs/code-audit/freebuff.md`. It also records what was checked and deliberately left alone - the prewarm lock held across a spawn, the `saw_busy` gate on the only completion reading that does not open the chat file, a `not self._cancelled` that reads as dead and is not - and one open item: a steered message may be read out as part of the answer, which needs a captured frame from a real steered turn to settle and was not guessed at.

## v0.29.12 - 2026-09-20

- A current Hermes' blocking prompts reach you now instead of the agent waiting them out. Its clarify, dangerous-command approval and password or secret prompts moved from events onto JSON-RPC server-to-client requests: the gateway writes a request carrying an id of its own and holds it open until a response frame with that id comes back, and it only asks a client that has announced it answers them - `client.capabilities {server_requests: true}`. BlindPilot announced nothing, so on a current Hermes the agent stopped on the first question it had, and sat out its whole deadline on one nobody had been shown. The worker announces the capability as it connects, answers all four kinds on the request's own id, and declines the seven it has no window to serve - reading Hermes' in-app terminal, its browser preview or a native window, driving a tour, and the password-manager prompts - with an error rather than silence, because the gateway settles an error response exactly as it settles an answer. A resume hands back the requests that were still open, so reopening the conversation parked on a question now answers it rather than attaching to a session this window could not unblock. Verified against the Hermes installed here (0.21.3) over BlindPilot's own local pipe: the greeting arrives, the capability is accepted, and the reply names all twelve request methods. A Hermes that predates this keeps working - the event-and-respond half of every prompt is still read and still answered.
- The sentence said when a bypass turn has a tool refused named things bypass does not actually refuse. It told the listener bypass still refuses "a destructive shell command", which bypass runs - the only removal that still stops for confirmation is one of the filesystem root or the home directory - and it recited the tools a headless run withholds, which the refusal itself already names, one tool at a time. It now says the two things a bypass turn is genuinely still held to, an ask rule and that removal, both measured at 1.58.1, and the withheld tools keep their naming where it applies.
- A Command Code turn that stops at a tool needing an approval no headless run can give no longer loses the work it had done. A denial Command Code can hand back to the model - a `permissions.deny` match, a mode gate, a tool name that does not exist - is a policy denial, and the turn carries on from it; a denial from anywhere else ends the whole run instead, which is what a prompt becomes when nobody can answer it: a `permissions.ask` rule (which prompts in bypass exactly as it does in default), the root and home deletion breaker, a hook, or a permission check that threw. Measured against the CLI installed here: a bypass run whose ask rule matched a call exits **0** and hands the text the turn had produced back on stdout, and BlindPilot threw that text away and reported the turn as a failure - so the files written and the tests run under it disappeared behind an error, and the reason the run stopped was on no stream BlindPilot kept at all. The answer is kept now and said to be cut off rather than finished, in a notice that is spoken whatever the narration mode - the treatment a turn out of turns already gets - and it names the tool that was refused, taken from the refusal the tool events already spelled out. Only a stop with nothing to hand back is still reported as a failure.

## v0.29.11 - 2026-09-20

- A Hermes on another computer behind a load balancer or an authenticating proxy is no longer refused the WebSocket for want of a cookie. The login bought its ticket with a throwaway cookie jar that was dropped the moment the ticket came back, so the upgrade that followed carried no cookie at all - while every client that works (the dashboard in a browser, Hermes' own desktop app, the other apps reaching the same address) sends the session it was just given. A ticket is known only to the process that minted it, so a load balancer that places the upgrade by an affinity cookie, or a proxy that decides by its own session cookie, refused the connection it had just let through for the browser. One jar now spans the login, the ticket and the upgrade, and the cookies are matched the way a browser matches them: another host's cookie is never handed over, an expired one is dropped, and a Secure one is withheld from an unencrypted `ws://`. Verified against a real gated `hermes serve`: the upgrade carries Hermes' session cookies and is accepted.
- A refused upgrade now says which layer refused it, instead of repeating the one thing the reporter had already checked. Hermes answers an upgrade it turns down with an empty 403 and no body (measured against `hermes serve`), while anything else writes its own error page and names itself in a `Server` header; that difference is read and reported now. When the refusal is Hermes' own - which is what a ticket it never issued looks like - the message says the WebSocket has to reach the same Hermes that signed the user in, the case a load balancer in front of several needs session affinity for. The README's remote-Hermes section says the same.
- A Command Code turn that runs out of turns keeps what it produced. Print mode caps its loop at 100 turns, which is the budget for a script that pipes a question in and reads an answer out, and nothing asked it for more - so a piece of work that spends a turn on each of its steps (read, edit, run the tests, read again) stopped mid-task, where the same task in a terminal runs to the end. Worse, when the cap was reached Command Code returned the partial answer and exited 8, and BlindPilot threw that answer away and reported a failure, so the files written and the tests run in that turn disappeared behind an error. The limit is 500 turns now, a runaway guard rather than the budget for real work, and a turn that reaches it keeps its answer and says so in a notice, which is the kind that is spoken whatever the narration mode - the treatment a FreeBuff turn cut off at its hour already got.

## v0.29.10 - 2026-09-20

- Muse Code now reaches its host through the same stdio transport Hermes uses instead of a private copy of it (PR #52). `MuseTransport` is gone, and so is the third stdio client that lived inside `muse_model_catalog`; both build a `StdioTransport` over `muse_command(cwd)`, and the request numbering and frame shapes the two workers duplicated are now one `JsonRpcCalls` mixin. Hermes' launch branches, timeouts, frames and user-facing sentences are unchanged. Two Muse behaviours change deliberately: on macOS and Linux `muse serve` now starts in the conversation's folder rather than wherever BlindPilot was launched, which is what Windows already got through WSL's `--cd` and what the catalog already did; and a Muse turn that fails quotes the last six stderr lines one per line as Hermes does, rather than the last three joined with semicolons. One latent defect goes with the copy: the old transport reported itself connected until its pipe closed on its own, so a `muse serve` that died was waited on until the deadline ran out - the shared transport polls the process.
- The suite's one `wx.App` now lives for the whole run. A per-module fixture re-made the app each time one was collected, and two New Session fixtures created and destroyed an app of their own; a second `wx.App` replaces the first and collecting it leaves no current app at all, so a later dialog could be built without one. wxGTK reports that as `PyNoAppError` while wxMSW tolerates it, which is why four unrelated tests in `test_preferences_dialog` went red on the Linux runner only. The fixture is session-scoped now, and the two New Session fixtures destroy only an app they made. No product change.
- The Codex, FreeBuff and opencode turn workers share one `_TurnWorker` base instead of three written-out copies of the same 14-keyword constructor, callback block, accepting-input test, one-failure-only guard, and run/teardown order (PR #54). Each keeps its own `_do_run`, a `_setup` hook for its own fields, and its own `_teardown` - Codex releasing its place in the app server's routing tables, FreeBuff closing its terminal, opencode closing its event stream - in the order the copies ran them. `_fail` reads the backend from a class attribute, so the diagnostics record and the crash sentence still name the right provider, and FreeBuff, which took a permission mode and an effort and stored neither, records the same n/a its old `_fail` hard-coded. The four question builders (Codex, opencode, Claude Code, and the shared option helper) each walked a list of dicts into `Question` objects by hand; one `_questions` takes the provider's flag names, and each provider's vocabulary stays declared in one line. The three opencode auth writes share `_opencode_write` (invalidation included, so a write cannot forget to drop the stale provider cache); the two FreeBuff queue pumps are one `_drain_to_queue`; `CodexServer.expect` takes `binds_thread` instead of hiding it behind two methods; and the finished-sentence release Muse and Command Code each carried is `release_finished`/`release_remainder` beside `complete_sentences` in `markdown_rows`. The Hermes, Muse and Command Code workers stay as they are - none files a diagnostics record, Hermes swallows crashes its own run() would report, and sharing Hermes' sentence release would change what Muse and Command Code speak. Behaviour, callback order, and every user-facing string are unchanged.

## v0.29.9 - 2026-09-19

- Thirty-four pieces of code nothing called are gone, from a whole-repo over-engineering audit (PR #50). `BACKEND_IDS` and `BACKEND_LABELS` were hand-written copies of what `BACKENDS` already holds and are now derived from it, with the same names and order; `BackendInfo.supports_steering` was `True` for all seven backends and read nowhere, so the field and its seven values are gone. Parameters no caller varies went too: `invalidate_backend_cache` and `invalidate_model_options` no longer accept a missing backend meaning "every backend", `freebuff_model_options` returns three values instead of a five-tuple whose last two were always empty, and a tab-title limit, a fetch timeout, a mode-picker `speak`, an account-editor password flag, a conversation-list limit and the three generate methods' `endpoint`/`extra_headers` are gone. Dead code followed: `MUSE_CREDENTIAL_RELPATH`, `SERVER_TOOL_SUBAGENT`, `_OPENCODE_AGENTS`, `ChatPanel.regenerate_item`, `CodexServer.inbox()` and `stderr_lines()`, `backend_pool.stop_reaper`, `muse_popen_wrapper`, the `end_hidden_terminal`/`_kill_pty` pair under one name, and three function-local re-imports in `muse_backend`. The three settings toggles in the main window and the two enable/disable loops in Accounts share one helper each, and every announced sentence is byte-identical. The update dialog's injectable check and its unannounced-state flag went with them. `CREDITS.md` now names all seven backends it drives.
- The test suite's stand-ins live in one place instead of a copy per file (PR #51). `tests/doubles.py` holds the Earcons recorder, `Button`, `Prompt`, `KeyEvent` and the SessionPanel stub nine files had each built by hand; `tests/conftest.py` gains the module-scoped `wx_app` fixture ten files repeated and the `frame` fixture six repeated; the twelve `log_dir` patches in the diagnostics tests and the fourteen `Path.home` patches in the backends tests are a requested fixture each; and the two dialog-key files that differed only in the dialog class became one parametrised file. 303 lines fewer across 35 files, with the same tests. No behaviour change.

## v0.29.8 - 2026-09-19

- The working design and task plan for the held Claude Code process are gone from `docs/claude-session/`, now that the work they describe shipped in 0.22.1 (PR #39). `01-design.md` was the design approved 2026-09-05, and `02-plan.md` was the eight-task plan an agent followed, with every test body written out ahead of the code; both describe an intention the code now realises, and `applied.md` already keeps the record of what shipped and what was left out. Git history keeps both files. No code, spoken wording, or key changed.

## v0.29.7 - 2026-09-19

- A turn that finished its work and signed off by offering the next step no longer opens the question dialog. Since 0.29.4 a question written into an answer opens the same dialog a question tool does, which on Command Code is the only way a question can arrive at all - but the judgement was "the turn ends on a question mark", and that is how most turns end. "Want me to run the tests too?", "Should I commit this?", "Anything else?": every one of them put a modal over an answer that was still being read, for a question that was holding nothing up, and whose reply would have been the next message whenever it was typed. `is_an_offer_to_carry_on` now reads the question alone and literally - the phrasing an offer or a closing courtesy is put in - rather than guessing at intent, because a dialog opened over a finished turn is exactly the interruption this is meant to spare.
- A question only you can settle still opens the dialog, on every backend: "Which name do you prefer?", "What should the config file be called?", "How many retries do you want?" So does an offer that names a fork - "Should I use tabs or spaces?" is an offer by its grammar and a decision by its content, and which way the work goes from there is not something a turn can pick for itself. Questions a backend asks through its own question tool are untouched, and the Options switch that turns written questions off altogether is unchanged.

## v0.29.6 - 2026-09-19

- `HERMES_HOME` is now resolved one way, so a tilde in it names one directory. Three parts of BlindPilot read that setting and two of them disagreed: the Hermes launcher and the session history stripped the value and expanded a leading `~`, while the status report and the Settings menu took it exactly as written. With `HERMES_HOME=~/alt`, the launcher and the history used the real directory while the other two looked for `auth.json` and `config.yaml` under a folder literally named `~`, so a Hermes that was signed in could be reported as signed out of it. All three now resolve it through `hermes_backend.hermes_home`. Every test until now set an absolute path, which is why the two halves never disagreed in the suite; the new one sets a tilde.
- Dead code and duplicate helpers found by a whole-repo audit are gone, with no change for any caller that exists: a `certificates` import in `muse_backend` kept only "for symmetry" (Muse is local-only and makes no TLS call), an unused `_no_window()` alias and `_wsl_available()`, two Chat-panel history-view handlers that nothing bound, and two helpers in the main window that were copies of `agent_backends.no_window_kwargs` and `app_updater.version_tuple`, both of which the module already imports. The one parser difference is in BlindPilot's favour: the kept `version_tuple` reads `v1.2.3` as `(1, 2, 3)` where the deleted copy read `(2, 3)`, and every caller passes either a bare version or a versions-directory name, where the two agreed.
- A bare `pytest` now collects only `tests/`. It used to walk the whole tree, and an untracked scratch folder under `docs/` holding a `uv` cache took collection into a `RecursionError` before a single test ran - invisible to CI, which never sees a gitignored folder, and worked around by hand with `--ignore=docs` in the pre-commit hook. That flag goes with its cause, and explicit paths still win, so `pytest tests/test_foo.py` and CI's bare invocation are unchanged.
- The setup-helper test's sentinel now means what its own comment claims. Its stand-in app writes two trace files and the test waits for the second, on the reasoning that a file closed before the next one exists has been released - which covered the first file but not the second, because a file exists from `CreateTextFile` onward, not from `Close`. Under load the teardown could then collide with Windows Script Host still holding it. The sentinel is written under a temporary name and renamed into place once closed, so its appearance means the handle is gone. Found while running the suite for the audit, not by the audit.

## v0.29.5 - 2026-09-18

- A Hermes on another computer now says why it refused the connection instead of always blaming the password. Every refused WebSocket upgrade was reported as "refused the connection key. Check the key", so a Hermes that refused for a reason of its own sent the user back to re-type a password it had just accepted - and the user could see it was correct, because it was. The HTTP status Hermes refused with is now read, and it decides the message: a sign-in that already succeeded is never reported as a wrong key, a 404 or a 502 is named as the address or the proxy rather than the key, and a Hermes given the wrong kind of credential says which one it wants.
- Hermes never announces which credential arrangement it is running, and the two take different credentials: a Hermes bound to a public address refuses a session token outright, and one bound to localhost has no login to offer and refuses a ticket. BlindPilot asks the provider route which one it is talking to, so a token refused by a server that requires a sign-in is answered with "choose Username and password" and a password refused by a server that wants a token with "choose Session token", instead of both arriving as a wrong key.
- A 400 from the login is reported as the address fault it is. Hermes answers 400 to a Host it was not told about, which is exactly what a reverse proxy sending its own Host produces; it was reported as a bare "HTTP 400" that read like a credential problem. The message now names `dashboard.public_url`, which is the setting that fixes it.
- Verified against a real `hermes serve`, bound both ways and reached over plain `ws` and over TLS through a reverse proxy: the working arrangements still connect, and each refusal now names its own cause.

## v0.29.4 - 2026-09-18

- A turn that ends by asking you something now opens the question dialog, even when it never used a question tool. Every backend's dialog was opened by a structured event and nothing else - Claude Code's `AskUserQuestion`, Codex's `request_user_input`, opencode's question, Hermes' clarify, Muse's userInput - so a model that wrote its question into its answer instead announced nothing and showed nothing: the turn just ended, with no sign an answer was wanted. This is what a skill that interviews you does as a matter of course, "grill me" among them, and on Command Code, which withholds `ask_user_question` from headless runs, it was the only way a question ever arrived. The end of each answer is now read, and a turn that ends on a question opens the same dialog on every backend; what you type is sent as your next message. Under Options, and on by default.
- The reading is deliberately narrow, because a dialog nobody asked for interrupts for nothing: the question mark has to be near the end, code blocks are not read, and a question the answer then goes on to answer itself is left alone.
- Claude Code and Codex are now told to ask through their question tool rather than writing the question out. Claude Code takes it as `--append-system-prompt`; Codex takes it as `developer_instructions`, added behind your own rather than replacing them, since `-c` overwrites a key rather than adding to it.
- Answering a written question sends your answer through the message box, and anything you had typed there while the turn was running is put back afterwards rather than lost. Your own Codex `developer_instructions` reach Codex intact even when they contain an emoji: the value is no longer written with escapes that Codex's TOML parser refuses.

## v0.29.3 - 2026-09-16

- The README now names Muse Code wherever it names the other backends: the opening sentence, the agent count (seven, not six), the wizard paragraph, the by-hand setup block with its one-line install and `muse login`, the Backends table with its columns read off Muse's BackendInfo and the compaction map, and a paragraph on how BlindPilot reaches it over MSP through WSL on Windows. Muse Code became the sixth backend in 0.26 and the README was never updated for it; Command Code in 0.28 was, which is why the prose said six while the Backend menu offered seven.
- A new test reads the README the way a person does and fails the moment a backend or Chat provider exists in the code without a mention: it checks every backend label against the opening sentence, the by-hand setup block and the Backends table, checks the stated count in words against the number of backends the code ships, and checks every Chat provider label against the supported-providers sentence. Written against main first, it named all five places Muse Code was missing.
- The sound-cue tests no longer read the developer's own config.json. Their Earcons fixture pins the master switch, every cue, and the working-loop mode, so a machine with the working cue switched off can no longer make the loop-starts test fail and the loop-stays-off test pass for the wrong reason.

## v0.29.2 - 2026-09-15

- A tool Claude Code refused is no longer read out as though it were the tool's output. A `permissions.deny` rule, a disabled tool and a PreToolUse hook all refuse in `bypassPermissions` exactly as they do in any other mode, and each one comes back as an ordinary tool result carrying `is_error` — which was announced as "Result: Permission to use Bash ... has been denied", indistinguishable by ear from the command output it never produced. A refusal now names the tool and the reason, a call that merely failed is told apart from one that was refused, and the full text still gets its own row. In bypass, one sentence follows the first refusal saying what bypass does not cover.
- Verified against the installed Claude Code rather than assumed: in `bypassPermissions` the CLI sends no permission prompt at all and Read, Write, Edit, Bash, Glob and Grep all run, so BlindPilot's own refusal of anything left to a prompt never fires in that mode. The refusals that do get through come from deny rules, disabled tools and hooks.

## v0.29.1 - 2026-09-15

- Command Code's bypass mode now actually bypasses what it can, and names what it cannot. `-p` withholds nine tools from the model outright, so a call to one came back "No tool named ... exists" — a refusal no permission mode lifts, bypass included. `todo_write` and `taste` are now asked back with `--tools-enable`; the tools that would answer a question or approve a plan with nobody watching stay withheld on purpose.
- A refused tool is said out loud. `tool_denied`, `tool_errored` and `tool_hook_blocked` arrived through the unknown-event path as the bare words "tool_denied" and "tool_hook_blocked", naming neither the tool nor the reason. Each now names the tool, its subject, and the reason the hook or gate gave, and a bypass turn adds one sentence saying what bypass does not cover: a `permissions.deny` match, a `permissions.ask` match and a destructive shell command are all checked before the mode is.
- A turn Command Code stopped over a permission is reported as that. A refusal that did not come from a permission rule ends the whole turn, and a headless run has nobody to approve it; the turn used to finish with "Finished with nothing to say."
- A bypass turn says up front what the settings will still refuse. `permissions.disableBypass` switches `--yolo` off with one line on stderr that a windowed run never shows anybody, and `permissions.deny` and `permissions.ask` rules apply in bypass exactly as they do in default. All three are now read out of Command Code's own settings layers and announced before the turn starts.

## v0.29.0 - 2026-09-14

- Chat mode has a new built-in provider: Command Code's Provider API. One account reaches every model Command Code sells - Claude, GPT, Gemini and the open models - at their underlying rates. Claude models are sent to the Anthropic Messages protocol and every other model to Chat Completions, chosen per model as the request is built, because the service rejects a model sent to the wrong protocol. Enter a name and the API key from Command Code Studio; the addresses are built in.
- File attachments now work on every chat account, not only OpenRouter's. The panel no longer refuses to send them for other providers: images and PDFs travel as the protocol's own content blocks on the Messages protocol (which also gains them on OpenAI accounts set to Messages), and text files go in as their text everywhere, as they already did on Chat Completions. Accounts left on OpenAI's Responses API still decline attachments with a clear sentence, because that protocol has no file block BlindPilot can serve.

## v0.28.4 - 2026-09-14

- Command Code can now be steered and queued. `-p` answers one query and exits, so a message typed while a turn was running used to be refused with "still finishing"; it is now queued and sent the moment that turn drains, in order and with its own attachments. Steer stops the running turn and resumes the conversation with the new instruction, Stop pauses the queue, and `/queue list`, `/queue clear` and `/queue resume` manage it. `/help` explains the flow.
- Command Code's own commands now have frontend equivalents: `/effort`, `/mode` and the `/mode:name` forms, `/plan [task]`, `/add-dir`, `/copy`, `/sessions`, `/quit`, `/config`, `/login`, `/connect`, `/update`, `/init`, `/review` and `/pr-comments`. A command that only exists in its terminal UI is explained when typed instead of being sent to the model as ordinary text.
- `/compact` works for Command Code: it summarizes the conversation into a new saved session, and the original stays selected unless the replacement session is saved first.
- Command Code no longer starts its own background updater. Even `--version`, `status` and `--list-models` could spawn its detached updater, which put a console window on screen mid-use. Every Command Code process BlindPilot starts now runs with `COMMANDCODE_SKIP_UPDATES` set, and npm installs and updates run hidden and non-interactively with their output logged.

## v0.28.3 - 2026-09-13

- Command Code's sign-in no longer puts a console window on screen. v0.28.2 ran it in the same off-screen pseudo-terminal FreeBuff uses, but making that terminal calls `AllocConsole`, which hands back a console that has *already* appeared — hiding it is the next thing that happens, and that frame of a window, titled with BlindPilot's own executable, is what was still being seen. Windows now creates the sign-in's console hidden from the start (`CREATE_NEW_CONSOLE` with the startup show flag set), so there is no window to hide and nothing to flash; the same watcher still hides any console Windows raises anyway. Verified end to end on Windows: the CLI runs in that console, exits 0, and no console window in the process tree is ever visible.
- The rest of v0.28.2 stands: the wizard waits for the sign-in to finish and reports whether it landed.

## v0.28.2 - 2026-09-13

- Command Code's sign-in no longer opens a console window. The wizard now runs `command-code login` in an off-screen terminal — the same hidden pseudo-terminal FreeBuff runs in — because the CLI's Ink UI needs a real terminal but has nothing in it for anyone to read or answer: the sign-in is the browser page it opens. The wizard then waits for the command to end and asks the CLI whether the sign-in landed, so it reports the result itself rather than leaving a window to tab past and an "Already Signed In" to choose by hand.
- Fixed `test_pool_contract.py` failing with `ModuleNotFoundError: No module named 'tests.test_claude_session'` on any machine whose Python has another `tests` package installed. argostranslate ships one into site-packages, and a directory without an `__init__.py` is only a namespace package, which loses to a regular package of the same name later on `sys.path`. The import uses the bare sibling name every other test in the suite already uses.

## v0.28.1 - 2026-09-13

- Command Code's sign-in from the setup wizard now opens a real terminal window instead of running the CLI hidden. `cmd login` mounts an Ink terminal UI for its authentication spinner, and Ink refuses to start when its input is not a terminal ("Raw mode is not supported on the current process.stdin, which Ink uses as input stream by default"), so the hidden attempt died on that mount before it reached the browser — no sign-in page ever opened, and the crash's own Ink documentation URL was read out as the address to sign in at. A console gives Ink the terminal it needs, which is how Hermes' setup already runs.
- The wizard's sign-in page for Command Code no longer says BlindPilot needs it "to have a provider and model configured" — that is Hermes' wording for a different thing. Command Code signs in to an account, and its page now says so.

## v0.28.0 - 2026-09-13

- Command Code is now a backend BlindPilot can drive. It is installed from npm and driven through its non-interactive mode: `command-code -p --output-format json` writes one event per line, the answer is spoken a sentence at a time with tool calls and results shown as they happen, and the next message resumes the conversation by the session id the CLI reports.
- The model picker reads `command-code --list-models` and opens on the model and effort Command Code's own config records. Permission modes map onto its `default`, `auto-accept`, `plan`, `dont-ask`, and launch-only `--yolo`; the setup wizard installs, updates, and signs it in; `/status` names the account; and past conversations are listed from `~/.commandcode/projects` by the id they resume with.
- Compaction is not offered, and a headless prompt of `/compact` is treated as text by the CLI (measured at 1.53.1) — the backend reports that instead of pretending. A running turn cannot be steered either, because `-p` answers one query and exits.
- Codex sign-in now opens the sign-in page from BlindPilot itself, because the CLI's own browser launch does not reliably arrive when `codex login` runs hidden. Codex's `http://localhost:1455` callback line is no longer read out as the address to visit, which had sent at least one person to a local port that cannot sign them in.

## v0.27.5 - 2026-09-11

- Muse Code now detects Meta's HTTP 402 Spark-inference refusal in its live session log and reports that the signed-in account needs Muse Spark access. Previously Muse retried internally without publishing an MSP error, leaving a BlindPilot turn apparently stuck.

## v0.27.4 - 2026-09-11

- FreeBuff's Windows pseudo-terminal console is now disabled and marked as a no-activate tool window before it is hidden and moved off-screen. It cannot become an interactive BlindPilot.exe window or take focus while FreeBuff starts or stops.

## v0.27.3 - 2026-09-11

- Chat's Newest first order now uses the release timestamp OpenRouter supplies for each model, rather than comparing version numbers across unrelated model families. Meta Muse Voice Transcribe 1.0, for example, correctly appears ahead of older 5.x models when OpenRouter lists it as newer.

## v0.27.2 - 2026-09-11

- Codex now interrupts a turn whose id arrives just after the Stop wait expired. The id was recorded as abandoned but no interrupt was sent in that timing window, leaving the turn running; this was exposed by the Intel macOS release test.

## v0.27.1 - 2026-09-11

- Chat's Newest first and Oldest first orders now sort the generation, revision, and dated build numbers in model IDs before any catalog tie-breaker. The first release gave all models discovered in one refresh the same timestamp, so most of a catalog still fell back to alphabetic order.

## v0.27.0 - 2026-09-11

- Chat's editable Model field is now a native list. It only offers models in the selected account's catalog, so a mistyped or retired model cannot be sent by accident. Chat, Model order lets you choose newest first (the default), oldest first, A to Z, or Z to A; the order is remembered and changing it keeps the selected model. Newest and oldest use the first refresh on which each model appeared in that account's catalog, because providers do not consistently publish model release dates.

## v0.26.1 - 2026-09-08

- The Muse backend starts sessions again. MSP validates `session/start`'s command id as UUIDv7 — a random v4, which every other command tolerated, is refused with `invalid session/start commandId: expected UUIDv7` before any conversation begins. Ids are v7 now.
- The same live probing found the approval mode the wire advertises is sealed by the host at startup and cannot be lifted from the client, so a default host only ever accepts `promptUnmatched` and `denyUnmatched` — the bypass mode BlindPilot asked for was rejected outright, killing the session before it began. The worker starts in `promptUnmatched` and, when the window is in bypass, answers each approval itself instead of asking; a decision must also pick from the approval's own `availableChoices` ids rather than a fixed word, and a cancel pressed while the dialog is up beats a stale answer.
- `workspaceRoot` must be absolute on the wire too; a relative one is refused. It is already translated and absolutised in the WSL bridge, so only the fallback path needed it.

## v0.26.0 - 2026-09-08

- Muse Code, Meta's terminal coding agent, is now a backend BlindPilot can drive. Its CLI ships for macOS and Linux, so on Windows it is reached inside WSL through the same bridge Hermes uses: the working directory is translated on the way over and always handed over absolute, because WSL's own `--cd` rejects a relative one (measured: `Wsl/E_INVALIDARG`, printed on the stream the protocol reads). Turns ride Muse's own host protocol, MSP — JSON-RPC 2.0 over the stdio of `muse serve` — with the answer streamed a fragment at a time and spoken only in whole sentences, steering and cancelling mid-turn, tool approvals and the agent's own clarifying questions put in front of the person, compaction on request, and past conversations reopened by session id.
- The setup wizard installs Muse through its official script (inside WSL on Windows, where the script cannot run natively) and signs you in through its device flow: the sign-in page is opened in your browser and the wizard reports whether the CLI came back signed in. `/status` names the launcher, its version, and the account Muse stored at sign-in, and the settings dialog points at Muse's own credential file.
- The model picker reads Muse's live catalog from a real `muse serve` host — the same request a mid-conversation model switch is served by — and offers the reasoning-effort levels the CLI documents, filtered to the vocabulary MSP itself accepts so a tier the protocol would refuse is never offered.

## v0.25.0 - 2026-09-07

- A Chat conversation belongs to the profile it was started on. A profile restored as the default was shown but never applied, so the first conversation of every session was created on the wrong account and model while being recorded against a profile naming another; and a conversation re-read its temperature, token limit and OpenRouter tools from the profile on every request while keeping the system prompt it started with, so editing a profile changed a conversation half way through. Both fixed (PR #43).
- Chat mode can open a past conversation again. The conversations table had been written on every conversation since Chat mode shipped and never read: no list, no get, and nothing in the window to reach one. Chat menu, Recent conversations, with a filter, message counts, the profile and account each ran on, and Delete. Opening one restores the profile, system prompt, account and model it was started on.

## v0.24.0 - 2026-09-07

- Chat mode opens on the account and conversation profile you chose. A Use as default checkbox sits under the list in Accounts and in Conversation profiles; each row says "default" in its own text, and unticking leaves none marked, which opens on the first account and no profile as before (PR #42).
- The Chat menu could not be opened from the keyboard: it shared Alt+C with the Conversation menu, and Windows gives a shared access key to the first menu only. It is Alt+T now. Three chat buttons that were shadowed the same way move too - Stop generation to Alt+G, Clear all to Alt+L, Remove selected to Alt+E.
- An empty History list announced "unknown" and answered no arrow key, having no item for focus to land on. It holds one "No messages yet" row now, which is not an entry and goes when a message arrives.
- Chat mode no longer starts with focus inside the hidden Agent page, where Tab and Shift+Tab moved around a panel that was not on screen until something later moved focus back.

## v0.23.0 - 2026-09-07

- Session Status reports how much of the account's allowance is left and when it comes back, for every backend that meters one: Claude Code and Codex in the five-hour and weekly windows they report, FreeBuff in the credits it counts off a balance, and Hermes in the pooled provider credentials it has stopped spending. opencode meters nothing of its own and reports nothing (PR #41).
- A Hermes tab's status named opencode's connected providers as its own, having no branch of its own in the report. It now names the providers Hermes holds credentials for, and the one it is set to use.

## v0.22.1 - 2026-09-06

- Claude Code keeps one process per tab between turns instead of starting a fresh one for every message, so the agents a turn leaves running survive the turn's end (PR #39).

## v0.22.0 - 2026-09-06

- Chat mode can start new conversations again. The menu's Start New Conversation item was built as an agent-only command, so switching to Chat mode greyed it out and left its Ctrl+Shift+N chord dead; every message sent afterwards kept landing in the same conversation. The item is now enabled in both modes, and the handler routes to whichever mode is showing.
- The Responses list wraps long rows to the window's width again, drawn by a list that carries its own accessible object on Windows; on Linux and macOS, where the toolkit has no accessible object to give, a native list stands in so the screen reader still reads it (PR #37).
- A pre-commit configuration runs the same checks CI does - ruff, the formatter and mypy on every commit, the test suite on push - so a lint error is caught before a run is spent on it (PR #38).

## v0.21.6 - 2026-09-05

- Bypass permissions now works on Hermes. The gateway has no yolo parameter on session.create, so the one BlindPilot sent was silently ignored; the bypass is applied the way Hermes' own /yolo command does it, per session, on every turn, and a mode picked between messages takes effect.
- A Hermes approval request is now answerable. The reply was sent with a key and values the gateway does not read, so every answer — including the automatic ones in bypass mode — landed as a denial and the command could not be run. In the asking modes the request is put in front of the person with the gateway's own once, session, always, and deny choices instead of being denied unheard.
- Visual pass 1 from a sighted contributor: a real app icon with display-scaling awareness, menu layouts that match what they announce, the error cue and update dialog made presentable, packaging checks for the icon and manifest, and ruff's formatter scoped out of the docs' code samples.
- Visual pass 2: the windows follow the system's dark mode, or light or dark can be chosen in Preferences. wxWidgets applies the choice before the first window exists, so the dialog says it takes effect at the next start, and a wxPython without the appearance API carries on as it was.

## v0.21.5 - 2026-09-05

- Stopping Codex or opencode on Windows ends their whole process tree instead of leaving every MCP child orphaned, and the taskkill path is built for Windows separators so the tree kill works wherever it runs.
- A Codex that cannot resume a conversation costs that tab its session, and the next message starts a new conversation, instead of taking the shared app-server down with it and breaking every other tab.
- Installing or updating Codex drops the held app-server first, because Windows refuses to overwrite a running exe.
- A prewarmed FreeBuff terminal nobody claims is closed when its fifteen-minute TTL runs out.
- A Hermes question with no preset options can now be answered; the text box is offered from the start.
- Enter on a Hermes conversation dialog's Cancel button opened that conversation instead of doing nothing.
- A Chat mode that cannot open falls back to Agent mode completely instead of leaving the window half switched, and agent-only commands are greyed out in Chat mode instead of acting on the hidden notebook.
- A resumed Claude CLI can emit a result for a leftover turn before ours; the worker took that as the end of our turn, closed stdin with the prompt still queued, then killed the CLI after thirty seconds and reported the kill as the answer. It now reads on while turns are still queued.
- The silent updater quotes the installer's /DIR= and /LOG= paths, so an account name with a space no longer breaks updates, and a failed update's status file survives accented characters.
- Remote Hermes connections verify certificates through the packaged trust store, and a held connection is dropped after an abnormal end instead of being reused.
- Chat answers cut off at the model's length limit say so, per-choice OpenRouter errors are raised instead of swallowed, and HTML blocks and markdown tables are read as rows.
- Tests no longer write into the real %APPDATA%, damaged AccessibleAI databases are skipped without leaving a half copy, and the warning-clean sweep compiles only the repository's own sources.
- README rewritten without stale claims, CHANGELOG cut from 19,000 words to 4,400 keeping every version, the macOS icon's retina sizes corrected, and the September audit reports kept in docs/code-audit/.

## v0.21.4 - 2026-09-04

- Codex keeps one app server running for the whole window instead of starting a new process for every message. The first message starts it, later messages and other tabs reuse it, and it is stopped when BlindPilot quits.
- Stop interrupts only the current Codex turn instead of killing the shared process. If Codex does not confirm the interrupt, only this tab's conversation is dropped, and the next message resumes it from Codex's own record. Escape pressed right after Send now prevents the turn from starting at all.
- A Codex idle for fifteen minutes is closed to free memory, with the announcement "Codex was idle and has been closed. The next message will restart it." A Codex that crashed or was killed is restarted with "Codex had stopped running. Restarting it, which takes a moment." Idle means no turn running or waiting on a question.
- A FreeBuff turn no longer dies with "string index out of range". pyte, the terminal emulator FreeBuff is read through, left an empty cell after a redraw over an emoji or CJK character, and reading it raised IndexError. Those cells are repaired before the screen is read.

## v0.21.3 - 2026-09-04

- FreeBuff messages sent during or just after startup no longer get stuck. On macOS and Linux the terminal is read from launch, so an unread output buffer cannot stall startup. Sending adopts the terminal already being started and cancels stale delayed starts, so two FreeBuff processes cannot compete for one message.
- Turn completion and session drops are detected from FreeBuff's log event names rather than by searching the log text, so a word in your prompt or its answer can no longer end a turn early or release a held message.

## v0.21.2 - 2026-09-04

- FreeBuff's normal startup line, "session over; holding queued messages until rejoin", no longer fails the turn. 0.21.1 treated it as a dropped session, which failed every first message after launch one second in. The message is now held until the log shows FreeBuff has reconnected, with a one-time "FreeBuff is still starting; holding the message until it is ready".
- A session drop seen mid-turn is watched for thirty seconds for FreeBuff's automatic rejoin before the turn is failed.

## v0.21.1 - 2026-09-04

- FreeBuff 0.0.168 changed its welcome screen, so the model picker chose the wrong card and ran GPT-5.6 Luna when GLM 5.3 Flash was selected. The picker is now read by position and navigation counts real steps.
- A FreeBuff session that logs "session over" and never answers is reported with the remedy (quit and reopen FreeBuff, then resend) instead of being waited out for an hour.
- Composer readiness is recognised from the "Describe your task" placeholder, so a message is no longer held through a two-minute silence.

## v0.21.0 - 2026-09-04

- Shortcuts that collided with macOS changed everywhere. Recent Conversations is Ctrl+Shift+H (Ctrl+H was Hide), Model and Effort is Ctrl+Shift+E (Ctrl+M was Minimize), and Next and Previous Session are Cmd+Shift+] and Cmd+Shift+[ on macOS (Cmd+Tab is the application switcher). Menu notes say Cmd on macOS.
- macOS settings move from `~/.config/blindpilot` and `~/.local/share/blindpilot` to `~/Library/Application Support/BlindPilot` on first launch. Nothing already there is overwritten, and a failed move does not stop the launch.
- Preferences (Cmd+,) opens every Options-menu setting in one dialog. About uses the native macOS panel, Create Desktop Shortcut works on macOS, and the build ships a real icon, bundle identifier, and minimum macOS version (10.15) from `BlindPilot.spec`.

## v0.20.9 - 2026-09-04

- HTTPS requests from the Mac build can verify certificates again. PyInstaller froze a certificate path that exists only on the build machine, so update checks, Node.js installs, and npm-based backend installs all failed with CERTIFICATE_VERIFY_FAILED. certifi's root list is used only when OpenSSL's own store is empty; `SSL_CERT_FILE` and system stores still win.

## v0.20.8 - 2026-09-03

- Hermes slash commands are run as commands instead of being sent to the model as text. The picker lists Hermes' own commands, asks Hermes which it recognises, and reads the output back.
- A Hermes turn that asks a question no longer ends there. Hermes' `clarify`, `sudo`, and `secret` requests are shown in the question dialog and answered by id. Passwords and secrets are never echoed into the transcript.

## v0.20.7 - 2026-09-02

- A Hermes turn that is waiting says why. Hermes' own "Still starting the agent" notice is shown and spoken, a turn silent for two minutes gets a one-time diagnosis naming the likely cause (a rate-limited or out-of-credit provider) and the remedy (pick another model with /model), and terminal decorations such as the warning emoji are stripped from fallback notices.

## v0.20.6 - 2026-09-02

- The New Session dialog says what it is doing, once. The name-field help reads "Leave it empty to let the first message name it", the remote-mode explanation is spoken when the dialog opens, and a refused folder is announced once instead of twice.
- The test suite no longer reads the machine's own Hermes history when Hermes is installed, and an unclosed response body in `mint_ws_ticket` is closed. The suite is green under `-W error`.

## v0.20.5 - 2026-09-02

- A session on a remote Hermes can be named. New Session in remote mode asks for a name and an optional folder on that computer as free text, sends the path as typed, and says so when Hermes could not use the folder and ran the conversation elsewhere.
- A session keeps the name it was given instead of being renamed after its first message. The name is dropped only when the tab becomes a different conversation.
- Transport fakes in the test suite follow the real `Transport` rules, so a closed stream reports disconnected and a closed transport refuses writes.

## v0.20.4 - 2026-09-02

- Hermes is found after its own installer installs it. Discovery checks `%LOCALAPPDATA%\hermes\bin`, the Windows venv layout (`Scripts\hermes.exe`), and the default `HERMES_HOME` on disk when the environment variable is stale.

## v0.20.3 - 2026-09-02

- The setup wizard installs and updates Hermes on Windows, macOS, and Linux through Hermes' official installers (PowerShell on Windows, curl on the others). No administrator rights or Node.js are needed, the installer's output streams into the log, and the install folder is added to PATH. Update re-runs the installer instead of falling through to npm.

## v0.20.2 - 2026-09-02

- The wizard no longer offers to install a backend that is not on npm, and no longer reports "npm could not be installed" on a machine that has npm. A backend BlindPilot cannot install shows where its instructions are and a Check Again button. Failure messages are built from whole sentences.

## v0.20.1 - 2026-09-02

- The warning-clean sweep test excludes virtualenv and build folders by name prefix rather than a fixed list, so a virtualenv called `.venv-win` or a folder called `dist_new` is no longer compiled as thousands of test cases. Diagnosed by michaldziwisz.

## v0.20.0 - 2026-09-02

- Hermes Agent is a fifth backend, chosen from Model, Backend. It streams answers a sentence at a time, shows its reasoning and tool calls as rows, reopens past conversations, compacts in place, can be steered or stopped, and receives attached files as uploads so a Hermes in WSL or on another machine gets the file itself.
- Options, Remote Hermes drives a Hermes on another computer with a host, port, and a session token or username and password, with a Test connection button. Hermes Conversations (Ctrl+G) lists every conversation that Hermes knows, including running ones, and joins a running turn. A Hermes installed in WSL is found and run from Windows.
- One Hermes connection is kept per conversation and read continuously, so a quiet stretch of several minutes no longer drops it, a dead connection is noticed within seconds, and a quiet turn reports what it is doing about once a minute. Steer and Stop on a remote Hermes reach the live session.
- The working sound can be continuous, every few seconds (default ten, adjustable from two to a hundred and twenty), or off, from Options.
- Up in the prompt moves the caret instead of leaving the field. The responses are reached by Ctrl+R, Shift+Tab, or Ctrl+Up.
- The permission picker, effort levels, compaction, and the wizard summary are decided by what each backend reports it supports rather than by backend name. A backend whose sign-in needs a keyboard opens a real terminal window instead of failing hidden.

## v0.19.2 - 2026-09-02

- Shift+Tab into the session tab strip works. Arrowing along the strip keeps focus on it and the native control announces the tab. A Tab that BlindPilot routes but cannot move is handed back to Windows instead of being swallowed, and Tab out of the strip lands in the Prompt when the responses list cannot take focus.

## v0.19.1 - 2026-09-02

- Choosing a backend in the setup wizard is announced once, by the control itself, instead of a second time by BlindPilot.

## v0.19.0 - 2026-09-02

- The first-run wizard no longer repeats on every launch when the settings file cannot be written. The failure is logged and the wizard says its settings were not saved. The settings write is atomic, so an interrupted write cannot reset every setting.
- A CLI started in a project folder can no longer run a program committed to that folder. `NoDefaultCurrentDirectoryInExePath` is set for every CLI and everything it starts. The release workflow's write token is held only by the job that publishes.
- Closing a tab mid-turn no longer freezes the window, and the working sound stops when the tab closes. A FreeBuff turn cut off at its hour says so instead of presenting a partial answer as the whole. A failing Codex turn waits up to one second for stderr's last line so the reason is kept.
- Claude Code edits are narrated with their size, such as "Editing server.py, 3 lines added, 1 removed". Model, Session Status runs `/status` from the menu bar. Model, Backend Settings lists the settings files each CLI reads for the current folder and opens the chosen one in your editor.

## v0.18.0 - 2026-09-02

- Four things spoken at the wrong moment, from an accessibility audit (PR #23). The row being read is no longer re-announced on every streamed batch, a dictated prompt is read back once and typed text is not, a search with no hits is announced instead of going to the status bar, and Enter on Cancel in Recent Conversations cancels instead of opening.
- The append fast path from that rewrite falls back to a full rebuild whenever the control's row count disagrees with the record, so Start New Conversation clears the screen and switching to the text view is not blank.

## v0.17.0 - 2026-09-02

- BlindPilot no longer kills a Claude Code that has already answered and then reports "it had not finished shutting down 30 seconds after it went quiet". A finished turn leaves the process to exit on its own and a reaper thread collects it, so session files and MCP servers shut down cleanly. The thirty-second wait remains on the failure path only.

## v0.16.0 - 2026-09-02

- FreeBuff no longer cuts a word at the wrong letter when reading the end of an answer. `casefold()` changes string length for characters such as German ß, and the position list did not account for it. Found with property-based tests, which are kept for this file.

## v0.15.0 - 2026-09-02

- Tests time out at 60 seconds each and CI jobs at 20 minutes, so a hung test fails in a minute instead of six hours. Test order is shuffled with `pytest-randomly` to expose order coupling; `-p no:randomly` restores fixed order. ruff moves from 0.15.10 to 0.16.5.

## v0.14.0 - 2026-09-02

- mypy runs in CI, pinned, with `platform = win32` so both halves of every platform split are checked consistently. It found that `steer` was missing from the `AgentWorker` Protocol even though the window calls it, and a test now holds every worker to the whole contract. The remaining 21 errors were fixed or ignored with a reason beside each.

## v0.13.0 - 2026-09-02

- Every dependency in `requirements.txt` has an upper bound at the next major version, because pywinpty and markdown-it-py had each drifted a major version under an open floor and a release build resolves fresh.
- Keep up narration is measured by a test. Five agents at eight steps each is 85 spoken lines in Follow everything and one in Keep up, and every step is still a row.

## v0.12.0 - 2026-09-02

- Options, Narration has two modes. Follow everything, the default, speaks every tool call, result, and subagent line. Keep up speaks your message, the answer, and BlindPilot's own notices, and leaves the steps in the list unspoken.
- A failed turn has a sound, using the platform's own error sound (MessageBeep on Windows, Basso on macOS, none on Linux), as a fourth switch under Options, Sounds. Narration stops when Stop is pressed.
- macOS announcements no longer all post at high priority, which cut off the previous line; only errors do now. Verified with a real FreeBuff that ending a turn on "Main prompt finished" does not cut agents short.

## v0.11.1 - 2026-09-02

- BlindPilot no longer kills Claude Code five seconds after a turn and then reports "Claude Code exited with code 1", an exit code it caused itself. The wait watches for thirty seconds of silence instead, and when BlindPilot does stop the CLI it says so in those words.
- A result event with no `subagent_stats` no longer ends a run with background agents still working, a `started_in_background: true` no longer counts as an agent, and a late error result keeps the answer that already arrived.

## v0.11.0 - 2026-09-01

- BlindPilot keeps talking after the screen reader connection drops or the reader starts after BlindPilot. A failed announcement rebuilds the speech output and repeats the line, throttled to once every five seconds. Startup logs when there is no speech output at all.
- A rotating log, `sys.excepthook`, `threading.excepthook`, and `faulthandler` record every crash and unfinished turn for every backend, in `%LOCALAPPDATA%\BlindPilot\Logs`, `~/Library/Logs/BlindPilot`, or `$XDG_STATE_HOME/blindpilot`, four files of a megabyte at most, with Help, Open Log Folder to reach them. Prompt text, answers, file contents, and credentials are never written at any level.
- The startup smoke check no longer shows a window or steals focus, and the hidden console is claimed only when FreeBuff is the backend.

## v0.10.0 - 2026-09-01

- A Model menu carries Backend, Model and Effort, Permission Mode, Manage Backends, and Connect a Provider. The File menu is split into File (sessions, tabs, the application) and Conversation (what happens inside one). No chord changed.

## v0.9.2 - 2026-09-01

- Each sound cue can be turned off on its own from a new Options, Sounds submenu, greyed out while Play sound cues is off. Turning off the working cue stops a loop that is already playing.

## v0.9.1 - 2026-09-01

- Enter no longer starts a turn while the last one's events are still being applied, which could write the old answer into the new turn or leave a backend process unstoppable. A run counts as in progress until the window has been told it ended.
- Tests run on every push and pull request, on Windows, macOS, and Linux (under xvfb), and CI starts the application through both startup smoke flags instead of only importing it.

## v0.9.0 - 2026-09-01

- `/status` is answered by every backend. Claude Code and Codex are asked through their own status commands, FreeBuff and opencode are read from their stored credentials, and the report says the model, effort, permission mode, folder, and whether the next message continues this conversation.
- Chat mode reaches OpenRouter's twelve server-side tools (web search, web fetch, date and time, image generation, apply patch, shell, bash, fusion, advisor, subagent, tool search, model search) as a checklist on the conversation profile, beside a thinking budget and a PDF reader. Tool calls are spoken as they run and cited pages become a numbered Sources list.
- A reasoning model's thinking arrives as its own History entry with a length line, is not saved with the conversation, and can be copied with Ctrl+C. Conversation profiles from earlier releases still open.

## v0.8.1 - 2026-09-01

- A Codex, FreeBuff, or opencode turn that crashes says so instead of ending silently. Every FreeBuff turn closes its pseudo-terminal handle. Ten error messages that went only to the status bar are spoken.
- Enter sends the answer in the question dialog's Other box. Sign-in addresses are opened only when they are `http` or `https`; anything else is spoken and shown for opening by hand.

## v0.8.0 - 2026-09-01

- A Mode combo box switches the window between Agent and a new Chat mode, which integrates AccessibleAI's chat stack (OpenRouter, OpenAI, Claude, Gemini, Z.AI, Moonshot AI, Kimi, DeepSeek, OpenCode Go, and OpenAI-compatible accounts, with stored keys, profiles, streaming, attachments, regeneration, and diagnostics). An existing AccessibleAI database is imported once. Chat's management row moved into a Chat menu.
- Sessions are a native tab strip instead of a combo box. Ctrl+Tab and Ctrl+Shift+Tab move between them, and the tab control announces the conversation name and position itself. Focus order in Agent mode is Mode, Session tabs, Responses, Prompt, actions, Permission mode, with no transient "tab control" or "unknown" announcements.
- The updater is one accessible dialog with readable release notes, a named progress gauge, 10-percent announcements, cancellation, checksum verification, and an explicit restart step. Startup checks can be turned off and no longer steal focus.

## v0.7.2 - 2026-09-01

- Claude Code runs stay open until every background agent has finished, with the count of remaining agents announced. Stderr is drained continuously, malformed UTF-8 is replaced, and a turn that exits without a result leaves its details in `claude-worker.log`.
- Sound cues can be turned off from Options, Play sound cues.

## v0.7.1 - 2026-08-31

- A FreeBuff that starts and then paints nothing is reported after two minutes of silence instead of an hour. FreeBuff's preferred model is GLM 5.3 Flash (`z-ai/glm-5.3-flash`), since FreeBuff dropped DeepSeek V4 Pro; a release without it falls back to a model FreeBuff offers.

## v0.7.0 - 2026-08-28

- Linux announcements reach Orca through an off-screen GTK accessible without stealing focus. macOS self-updates reject translocated or unwritable bundles, remove quarantine from verified updates, restore the previous copy if replacement fails, and reopen the result. The opencode backend works on Python 3.13.

## v0.6.3 - 2026-08-28

- Every backend starts with the PATH a login shell would have, so a CLI launched from the macOS Dock can find Node. FreeBuff, which passed no environment at all, runs on a Mac for the first time.
- CLIs that are npm launchers start in their own process group and are stopped as one, so the real agent does not outlive the launcher. FreeBuff's model picker no longer selects the wrong model when a remembered model has been dropped from the catalogue. The progress earcon plays once instead of overlapping.

## v0.6.2 - 2026-08-28

- Sign In works for every backend. Claude Code is signed in with `claude auth login` instead of the slash command, the CLI's output is read as it arrives so the sign-in address is found, spoken, and opened, and an Open Sign-in Page button reopens it. A code prompt written with no trailing newline is detected and a box pastes the code to the CLI.
- Whether a sign-in worked is checked by asking the backend afterwards rather than trusting the exit code. Closing the wizard, pressing Escape, or switching backends stops a running sign-in.

## v0.6.1 - 2026-08-27

- An opencode conversation survives the questions it asked. When the provider refuses the stored question step with "Invalid assistant message", the broken step is deleted and the message is resent, once per turn, and the transcript row stays.

## v0.6.0 - 2026-08-27

- A backend that stops to ask a multiple-choice question gets a dialog with one radio button per answer, checkboxes where several are allowed, and an Other box. Claude Code's AskUserQuestion, Codex's `request_user_input`, opencode's `question.asked`, and FreeBuff's terminal question box are all answered natively. Closing the dialog declines the question so the turn is never left waiting.
- FreeBuff reaches its composer again after FreeBuff stopped labelling the start-screen model "RECOMMENDED".

## v0.5.1 - 2026-08-20

- A clean computer can install every backend from the setup wizard. BlindPilot downloads Node.js LTS, verifies its SHA-256, installs the CLI into a per-user prefix, adds both to PATH, and checks that the CLI starts.
- FreeBuff sign-in opens the URL its CLI prints. FreeBuff's `off_peak_only` availability marker keeps a model in the picker, and a partial FreeBuff credential file no longer counts as signed in.

## v0.5.0 - 2026-08-20

- Sessions are real tabs, announced as "tab 2 of 4" with the conversation's name, and Ctrl+Tab and Ctrl+Shift+Tab move between them. A tab is named after its conversation's first message.
- Every backend starts in Bypass permissions mode, so a run never stops to ask. Existing installations are moved onto it once. Background tabs no longer speak over the tab being read, and the permission picker is greyed out from what a backend reports it supports.

## v0.4.0 - 2026-08-19

- opencode is a backend with streaming answers, steering, stopping, permission modes, compaction, and reopening past conversations. BlindPilot drives it through its own headless server, one per run shared by every tab, on loopback behind a generated password.
- `/model` lists every model opencode can reach with its reasoning variants, `/connect` and Connect a Provider connect providers by key or browser sign-in, and opencode's own slash commands run as commands. Past conversations are read from opencode's SQLite database, read-only.
- Permission modes reach opencode as rules it enforces. Plan mode selects opencode's plan agent and denies edits, and accept-edits allows edits while shell commands keep their safeguard.

## v0.3.14 - 2026-08-12

- A type checker was run over the shipped modules and 32 findings were settled. No behaviour changed.

## v0.3.13 - 2026-08-12

- The setup program run by hand closes programs that refuse to close, so a manual upgrade no longer stops on "DeleteFile failed; code 5".

## v0.3.12 - 2026-08-12

- Installed updates work again after 0.3.10 broke them with "code 5". BlindPilot no longer hands its library folder to child processes, closes programs that have its libraries loaded before the installer runs, checks every file can be opened first, and reports what went wrong with the installer's log beside it. Two BlindPilot windows no longer race to update the same folder.

## v0.3.11 - 2026-08-12

- Down on the newest row stays in the responses; Tab is the way to the prompt. The row being read is kept when streamed output rebuilds the list, and output is applied in small batches so arrow keys stay responsive.
- FreeBuff stays on DeepSeek V4 Pro after FreeBuff dated the model's display name, and the chosen model is re-applied before a terminal is replaced mid-message.

## v0.3.10 - 2026-08-10

- Updates install at all. No update since 0.3.0 had been applied, because the helper was started in a way that made PowerShell exit without running it. The installed folder's contents are replaced in place, every running process from that folder is waited for, moves are retried, the previous version is restored on failure, and the reason for a failed update is read out at the next start.

## v0.3.9 - 2026-08-10

- Reopen a past conversation from any backend and carry on, from File, Recent Conversations (Ctrl+H), filtered as you type and titled by the first message. Compact a conversation in place (Ctrl+Shift+K) and start a fresh one in the current tab (Ctrl+Shift+N). FreeBuff says plainly that it cannot compact.

## v0.3.8 - 2026-08-09

- A FreeBuff answer is read off its own screen as it is written, a sentence at a time, and anything that scrolled away is read from the saved chat once. A FreeBuff terminal is kept waiting so a message reaches it in under a second.

## v0.3.7 - 2026-08-09

- BlindPilot claims its console at startup, hidden and off screen, so creating a terminal has none left to show.

## v0.3.6 - 2026-08-09

- The console a pseudo-terminal attaches is hidden for the whole run. Updates run the new installer silently instead of replacing the program directory. The installer offers a desktop shortcut, and File, Create Desktop Shortcut does the same for unpacked copies. Reasoning is read without "Thinking" in front.

## v0.3.5 - 2026-08-09

- The console host FreeBuff needs ships in the packaged build, so FreeBuff runs and no stray command windows appear. A terminal that closes before FreeBuff is ready is reported. The backend's reasoning is left out of the activity by default, with an Options setting to include it.

## v0.3.4 - 2026-08-09

- Claude Code and every backend helper run without a terminal window. A Stop button and File, Stop Task (Ctrl+period) end a task and keep what it produced. FreeBuff's second and later answers are shown, its model stays on DeepSeek 4 Pro, and its interruption marker is not read out.

## v0.3.3 - 2026-08-09

- After an update is verified, the main window shuts down normally so its files can be replaced. A complete new installation is staged, swapped in after the old process exits, and rolled back if replacement or startup fails.

## v0.3.2 - 2026-08-09

- The selected FreeBuff model is kept by navigating FreeBuff's runtime picker to it, instead of accepting the Flash model it recommends.

## v0.3.1 - 2026-08-09

- Agent and tool activity and a heartbeat every thirty seconds are reported, so a long FreeBuff task does not appear frozen. FreeBuff's structured chat state is read for reasoning and answers, completion is detected from its per-chat log, a new session id is saved at once, and advertisements and tool cards are no longer mistaken for the answer.

## v0.3.0 - 2026-08-09

- Claude Code, Codex, and FreeBuff backends with matching conversation features, runtime model discovery, automatic narration after a message is sent, a silent-until-response mode, and a GitHub release updater with SHA-256 verification.
