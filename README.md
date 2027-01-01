# BlindPilot

A screen-reader-first desktop app for AI coding agents. It runs Claude Code, Codex, FreeBuff, opencode, Hermes, Muse Code, muse.ai, Command Code, Gemini CLI, Antigravity CLI, and GitHub Copilot CLI in normal windows, so NVDA, JAWS, and VoiceOver read real buttons, lists and edit boxes instead of a terminal. It runs on Windows, macOS, and Linux. Linux gets the least testing of the three.

[![Join SerrebiProjects on Telegram](https://img.shields.io/badge/Telegram-SerrebiProjects-2CA5E0?style=for-the-badge&logo=telegram&logoColor=white)](https://t.me/SerrebiProjects)
[![License: MIT](https://img.shields.io/badge/License-MIT-green?style=for-the-badge)](LICENSE)

**Questions, bugs, or release news?** Join the [SerrebiProjects Telegram group](https://t.me/SerrebiProjects). That's the fastest way to reach me. Bug reports and feature requests can also go in [Issues](https://github.com/serrebidev/BlindPilot/issues).

More serrebi projects: [projects.serrebiradio.com](https://projects.serrebiradio.com)

## Why this exists

Coding agents live in terminals, and terminals are miserable with a screen reader. Output scrolls past, the screen redraws under you, and you can't tell if the thing is working, stuck, or waiting on you. BlindPilot puts the agent in a window your screen reader understands. Every answer is a list you can arrow through, and it tells you when something happens.

BlindPilot is vibe-coded. I use it every day. It started as a fork of [Claude Code Reader](https://github.com/doubletaponair/claude-code-reader) by doubletaponair, and it keeps that app's accessibility design. See [CREDITS.md](CREDITS.md).

## What it does

- Runs eleven coding agents. Pick one per tab under Model, Backend. New tabs start on whatever agent the tab you're in uses. If your tabs use different agents, each tab's name, its prompt, and its send sound tell you which one you're talking to.
- Doesn't stop to ask permission for every little thing. Backends with permission modes start in Bypass permissions mode. FreeBuff has no permission mode, and muse.ai manages its own approvals. For supported backends, choose another mode under Model, Permission Mode if you want to approve actions yourself.
- Splits every answer into rows: one per heading, paragraph, list item, quote, code block, thought, and tool step. Arrow through them like any list.
- Reads answers out as they arrive, or stays quiet until the whole answer is in. Your choice.
- Reads your message back when you send it ("Sent: fix the build"), so you know what dictation or a paste actually sent. Turn it off in Preferences.
- Speaks every step the agent takes, or just your message, the answer, and anything important. See Narration below.
- Reopens old conversations from any agent so you can keep going. Shrinks a long one so the agent has room to carry on.
- Runs several conversations at once, one tab each, each with its own folder, model, and permission mode.
- When the agent asks you a multiple-choice question, you get a normal dialog with radio buttons, checkboxes, and an Other box.
- Lets you redirect a running task with a new message, or stop it and keep what it did. Stop also stops any helper agents it started.
- Shows the helper agents (subagents) a task has running, and what each one is doing.
- Attaches files and pasted pictures.
- Keeps a list of messages you send all the time, by name, so you can drop one into the prompt with one key.
- Searches answers. Copies a code block, an answer, or the whole conversation. Saves a conversation as Markdown, a web page, or plain text. The Links list can also copy a link as Markdown, words and address together.
- Lists the models and effort levels each agent offers.
- Warns you once when a Claude Code plan limit (five-hour or weekly) is getting close or has run out, with how full it is and when it resets.
- Plays sounds for sent, working, answered, and failed, if you want them.
- Pops up a system notification when a task finishes, fails, or needs you while BlindPilot is in the background. Choosing it takes you to that tab. Turn it off in Preferences.
- Installs, updates, and signs in to any agent from a setup wizard. No admin rights needed.
- Has a Chat mode that talks to an AI service directly. No agent, no access to your files.
- Can drive a Hermes running on another computer.
- Updates itself, and checks the download is the real one before installing.
- Keeps a log of what it did. Never what you or the AI said.

## Download and install

Get the latest build from the [Releases page](https://github.com/serrebidev/BlindPilot/releases). What changed in each version is in the [changelog](CHANGELOG.md).

**Windows installer (recommended)**

1. Download `BlindPilot-Setup-x64.exe`.
2. Run it. It installs just for you, so there's no admin prompt. It adds a Start Menu entry, and closes BlindPilot first if it's running.

**Windows portable**

1. Download `BlindPilot-Windows-x64.zip`.
2. Unzip it anywhere and run `BlindPilot.exe`.

**macOS**

Download `BlindPilot-macOS-arm64.zip`. It runs on Apple Silicon Macs and needs macOS 11 or later. The app isn't notarized by Apple, so the first time you open it you may have to allow it in System Settings, Privacy & Security.

**Linux**

Download `BlindPilot-Linux-x64.tar.gz`, unpack it with `tar -xzf BlindPilot-Linux-x64.tar.gz` in a folder you own, and run `BlindPilot/BlindPilot`. It updates itself in place. It needs GTK 3 and its AT-SPI bridge, which most desktop distributions already have; Orca announces from the same tree. If GTK is missing, install the distribution's `libgtk-3-0` (and `at-spi2-core` for announcements).

Only one copy runs at a time. Start it again on Windows and it brings the open one to the front.

Your settings are kept in `%APPDATA%\BlindPilot` on Windows, `~/Library/Application Support/BlindPilot` on macOS, and `~/.config/blindpilot` on Linux. If you used Claude Code Reader before, its settings are copied over once and left alone.

## Set up an agent

The first time you run BlindPilot, a wizard walks you through it. You can get back to it any time from Model, Manage Backends. It finds, installs, updates, and signs in to any of the eleven backends. If an agent needs Node.js and you don't have it, the wizard installs that too. Nothing needs admin rights.

Sign In runs the agent's own sign-in, reads out the web address, and opens your browser. If the site gives you a code, BlindPilot asks for it and passes it on. Hermes asks its setup questions in a terminal, so for Hermes, Sign In opens a terminal window. Answer the questions there, then choose Already Signed In.

Gemini CLI and Antigravity CLI sign in with your Google account. Sign In opens them in a terminal window and starts Google's sign-in in your browser. In Gemini CLI, choose Sign in with Google if it asks. The wizard notices when you're signed in and moves on, then you can close the terminal. Heads up: Google stopped letting personal Google accounts use Gemini CLI on 18 June 2026, so a personal account may be refused. Work accounts on Gemini Code Assist Standard or Enterprise still work.

opencode needs an AI provider hooked up to it. Use Model, Connect a Provider, or type `/connect`. Pick a provider, then paste a key or sign in through your browser.

Rather use a terminal? To do it by hand:

```powershell
# Claude Code
claude --version
claude auth login

# OpenAI Codex
npm install -g @openai/codex
codex login

# FreeBuff
npm install -g freebuff
freebuff login

# opencode 2
npm install -g @opencode/cli
opencode auth login

# Command Code
npm install -g command-code
command-code login

# Gemini CLI
npm install -g @google/gemini-cli
gemini --screen-reader   # choose Sign in with Google, finish in the browser, then /quit

# Antigravity CLI, see https://antigravity.google/docs/cli/install/
irm https://antigravity.google/cli/install.ps1 | iex
agy                      # signs in with your Google account in the browser

# GitHub Copilot CLI
npm install -g @github/copilot
copilot login           # type the code it shows at github.com/login/device

# Muse Code, see https://developer.meta.com/ai/products/muse-code/
irm https://dev.meta.ai/install.ps1 | iex      # Windows (PowerShell), native
curl -fsSL https://dev.meta.ai/install.sh | bash   # macOS and Linux
muse login

# muse.ai, Meta's personal agent, see https://muse.ai/
uv tool install muse-cli
muse-cli auth export     # copies your muse.ai sign-in out of Chrome

# Hermes Agent, see https://hermes-agent.nousresearch.com/docs
hermes status     # shows the provider and model it will use
hermes model      # pick one, if none is set yet
```

Type `/status`, or use Model, Session Status, to hear which agent and model you're on, the permission mode, the folder, whether your next message carries on this conversation, how full the conversation is, which account you're signed in as, how much of its limits you've used, and your credit balance. If an agent can't report a balance, the report says so and, where there is one, gives the page to check. When a conversation gets past 80% full, BlindPilot tells you once and suggests Compact Conversation.

## Using it

The window has three parts: the tabs, the answers, and the prompt. F6 and Shift+F6 move between them, and read the status bar on the way past.

Tab goes in the same order in both modes: Mode, the tabs, the conversation, where you type, Send and the buttons that go with it, then the settings. In Agent mode the setting is Permission mode; in Chat mode they are Model, Account and Profile. Add to Prompt (Alt+A) has Attach Files, Slash Command, Saved Prompts, Prompt History, Mention a File and Queued Messages. Steer Task and Stop Task join the order while a task runs, and Chat's Remove Selected and Clear All while files are attached.

Type in the prompt and press Enter to send. Shift+Enter starts a new line. Ctrl+Up takes you into the newest answer. Arrow through it, and press Tab to get back to the prompt.

Everything is in the menu bar, so if you forget a key, it's there.

- **File:** New Session (Ctrl+T), Recent Conversations (Ctrl+O), Hermes Conversations (Ctrl+G, only when Hermes is the agent), Find in All Conversations (Ctrl+Shift+S), Import, Export and Back Up, Open Sessions, Next and Previous Session, Close Session (Ctrl+W), Quit (Ctrl+Q).
- **Conversation:** Stop Task (Ctrl+.), Compact Conversation (Ctrl+Shift+K), Start New Conversation (Ctrl+Shift+N), Find in Responses (Ctrl+F), Jump to Latest Response (Ctrl+R), and five submenus:
  - **Prompt:** Attach Files (Ctrl+Shift+A), Slash Command (Ctrl+/), Saved Prompts (Ctrl+Shift+P), Prompt History, Mention a File, Queued Messages.
  - **Topics:** New Topic, Reply in This Topic, Go to Topic, Next Topic (F8), Previous Topic (Shift+F8), Rename Topic, Export Topic.
  - **Browse:** Code Blocks (Ctrl+Shift+B), Links (Ctrl+Shift+L), Commands (Ctrl+Shift+X), Decisions (Ctrl+Shift+Y), Task List (Ctrl+Shift+J), Favorite Messages, Repeat Last Announcement (Ctrl+Shift+R).
  - **Branch and Rewind:** Branch from Here, Retry from Here, Rewind Before Here, Ask Aside, Side Chat in This Folder.
  - **Send and Export:** Send Response to Another Session (Ctrl+Shift+O), Pass On the Waiting Reply, Copy Session Link, Export Conversation (Ctrl+E), Open in the Agent's Terminal.
- **Projects:** Open Project, New Project, Continue Last Conversation, Changed Files (Ctrl+Shift+D), Show Projects Folder, Set Projects Folder. Agent mode only.
- **Utilities:** Assistant, Voice Input, Call Muse (Ctrl+Shift+G), What Agents Know (Ctrl+Shift+I), Connected Tools, Computer Use, Background Tasks, Usage Limits and Spending (Ctrl+Shift+4, or Cmd+Option+4 on a Mac), Create Desktop Shortcut. Claude Code sessions also have Claude Code Tools here: Send to Background (Ctrl+B), Remote Control, Other Machines (Ctrl+Shift+U), API Credits, Claude MCP Servers. Codex sessions have Codex Tools instead.
- **BlindPilot remote:** Sign in, Devices and sharing, Listen for requests, Open a BlindPilot remote conversation, Project Launcher, Remote Hermes.
- **Voice Input on each system:** Windows uses its own speech engine. macOS uses Apple's on-device recognition and asks once for the microphone and speech recognition; its shortcut is Ctrl+Command+V, because Ctrl+Option belongs to VoiceOver. Linux uses Sherpa-onnx with a 57 MB English model that BlindPilot downloads once after you agree, records through pw-record, parec or arecord, and binds Ctrl+Alt+V through the desktop's global shortcuts portal; double taps are Windows and macOS only.
- **Computer Use on each system:** Ctrl+Shift+F12 stops it from any app on Windows and macOS; on Linux the desktop portal asks you to confirm the same key. Pictures come from GDI on Windows, `screencapture` on macOS (needs Screen Recording permission), and grim, ImageMagick or the desktop's screenshot portal on Linux. macOS also needs Accessibility permission.
- **Model:** Backend, Model and Effort (Ctrl+Shift+E), Permission Mode, Chat Permissions, Session Status, Turn Status (Ctrl+Shift+T), Properties (Alt+Enter), Backend Settings, Manage Backends, Connect a Provider. Agent mode only.
- **Options:** Live Activity (what is listed and spoken while a run is working), Message times in lists, Answer Detail, Narration, Sounds (with the working sound), System Speech, and Preferences (Ctrl+Comma). Preferences has four tabs: Reading, Agents, Sounds and General. Ctrl+1 to Ctrl+4 go to one. On a Mac, Preferences is in the app menu on Cmd+Comma like every other Mac app.
- **Chat:** accounts, profiles, models, usage and logs. In Chat mode it takes the place of Model and Projects.
- **Help:** Keyboard Shortcuts (F1), Customize Keyboard Shortcuts, Check for Updates, Open Log Folder, Report a Bug, About.

Report a Bug asks what happened, what you expected, and how to make it happen. It shows you exactly what else goes in the report (versions and settings, never anything from your conversations), then opens GitHub with it filled in or copies it for you.

### Topics

A topic is a separate question in the same tab. Conversation, Topics, New Topic starts one: the earlier messages stay in the list, but the agent is not sent them. F8 and Shift+F8 move between topic titles. Reply in This Topic sends your next message to the topic of the selected message, which carries on where it was. Topics work with every agent except muse.ai.

### Favorite messages

Ctrl+D on a message makes it a favorite, or takes it off. Conversation, Browse, Favorite Messages lists them from every conversation. Enter goes to the message, and opens its conversation if it is closed.

### Queued messages

A message sent while the agent works waits its turn. Conversation, Prompt, Queued Messages lists the waiting ones: Edit puts one back in the prompt, Send Next moves it to the front, and Delete removes it.

### Instructions and output style

In Model and Effort (Ctrl+Shift+E), Instructions and Style gives this tab instructions of its own, such as "Answer in British English". They work with Claude Code and Codex. For Claude Code you can also choose an output style. Both are kept until the tab closes.

### Your own keyboard shortcuts

Help, Customize Keyboard Shortcuts lists every command with its key and its menu. Type in Filter to find one. Enter changes its key: press the keys you want, and you hear which command has them now. Delete takes the key away, and Reset to Default gives it back. The menus show your keys, and F1 lists them first.

### Sounds

Options, Sounds has a switch for each sound. More Sounds adds five: an agent needs your answer (on), and a queued message, a stopped turn, a tool step and a compacted conversation (off until you choose them). Hear and Change Sounds lists every sound: Space plays one, even with sounds off, and Choose File gives it a file of your own.

### Backups by themselves

File, Import, Export and Back Up, Backup Schedule backs up every day or every week while BlindPilot is open. Choose a folder, and how many backups to keep. Each backup is checked before an older one is deleted, and only backups this computer made this way are ever deleted. They are not encrypted.

### What each line says

In Recent Conversations and Express, the menu on a row (Applications key) has What Each Line Says. Space reads a part or leaves it out, and Alt+Up and Alt+Down move it. Put Status first in Express, for example, to hear who needs you before the title.

### Express

Press Ctrl+0 in Agent mode to hear what each tab is doing. A reply received on another tab is marked new until you visit it. The list updates every five seconds while active. F5 refreshes and reapplies the sort order. Alt+O chooses tab order, status, newest or oldest activity, title, or folder. Alt+S combines backend, status, new reply and Remote Control filters. Reset includes every tab. BlindPilot remembers the order and filter.

Enter switches tabs. Shift+Enter reads the last reply, Ctrl+C copies it with its original formatting, and Alt+Enter opens Properties. Ctrl+Shift+L lists the links in it, and Ctrl+Shift+B the code blocks. Alt+R replies without switching. Delete closes the tab and keeps you in Express; a tab that is working or needs you asks first. The Applications key or Shift+F10 opens a menu of all of these. Ctrl+0 again or Escape returns to your draft.

### Recent Conversations

Ctrl+O (or Ctrl+Shift+H) lists your old conversations and starts on the first one. Sort them newest first, oldest first, by title, or by folder. To narrow the list, press Tab once for Search and type part of a title, folder, group or backend; Down goes to the results. Show chooses this folder or all folders. After Search, Last exchange (Alt+T) shows your last message in the selected conversation and the answer to it, so you can tell apart two that started the same way. Enter opens one in a new tab.

Ctrl+Shift+V opens Filter Sessions. Use the arrows and Space to choose backends, conversation types, groups, Remote Control and visibility. A conversation needs one checked match in each list. Tab to Count to review the result. OK searches across backends within the chosen folder scope and remembers the categories. Reset returns to current conversations and excludes hidden ones. More Filters does the same as the key. Ctrl+F selects the search text.

Actions (Alt+A, or the Applications key in the list) has everything you can do to the selected conversation: Open, Rename, Groups, and Hide. It also has Export Shown, which lets you select from the filtered results, and Show Hidden Conversations.

For a FreeBuff Desktop conversation, Open shows its transcript read only; a transcript over the reader's 20,000-message limit stops there. Import Desktop Transcript, in Actions, starts a new conversation using your selected backend. Review the transcript, choose turns, edit the context, and enter a fresh instruction before approving what gets sent. If the transcript went past that limit, BlindPilot identifies the partial text and asks you to approve that partial context separately.

F2 renames a conversation. Leave the name blank to go back to the original. Delete hides one, and Show Hidden Conversations, in Actions, lists it again so Delete can bring it back. Groups (Ctrl+G in the list) puts the selected conversation in one or more groups, or a new one; More Filters shows only the groups you check, and each conversation's line says its groups. A group with nothing left in it disappears. Names, hidden conversations and groups are BlindPilot's own; the agents' files aren't touched.

Ctrl+Shift+S searches the messages of every past conversation, from every backend, not just their titles. Each match says the conversation, its backend, how old it is, and the words around the match. Open Conversation (Enter) reopens it in a new tab with the matching response selected.

### New Session

The folder box starts on the folder you opened last, and Up and Down go through the others you've used, newest first. From GitHub (Alt+H) lists your GitHub repositories, or lets you type owner/name, and clones it into your projects folder if it isn't there yet; it needs the GitHub CLI (gh), signed in. Tick Work in a new git worktree (Alt+W) and type a branch name to work on a copy of the repository on that branch, next to the original, so your own folder is left alone. An existing branch is checked out; a new name makes the branch. For a new branch, choose whether to start from the current checkout or the latest default branch on origin. If BlindPilot cannot fetch that branch, it starts from the current checkout and tells you why.

After Claude Code or Codex edits files, live activity includes a summary before the answer. Press Ctrl+Shift+D for Changed Files. Outside a Git repository, the list covers edits the agent reported in this tab. It cannot detect other changes on disk.

### Agent conversations

Ctrl+Shift+O hands the selected answer, or the newest, to another session: a Codex tab can review what Claude Code just wrote, or the other way round. You pick the session and can change the message before it goes; it starts with who wrote it. Tick Keep passing replies between the two sessions to make it an agent conversation: each session's next answer goes to the other by itself, up to the number of hand-offs you choose (6 to start with). Each hand-off is announced. It stops at the limit, when a reply is empty or repeats the last one, when an agent ends its reply with DONE, when a turn fails, or when you press Stop in any of its sessions. Permission prompts and questions still come to you.

Tick Ask me before each hand-off to hold every reply instead: when an agent answers, you hear that its reply is waiting, and Pass On the Waiting Reply (Conversation, Send and Export) shows it to you, lets you change it, and sends it on. The hand-off counts only once it goes.

Kind of conversation (Alt+D) fills in a role for each session: Builder and reviewer, Second opinion, Debate, or Plan and do. Change the roles or write your own in Role of this session (Alt+R) and Role of the receiving session (Alt+V). Third agent (Alt+G) brings in one more session, with a role of its own: replies then go round from this session to the receiving one, to the third, and back. Each agent is told once, before its first message, who else is in the conversation, that their messages aren't yours, its role, and to end with DONE when they all agree the work is finished.

### Task List

Ctrl+Shift+J lists the agent's task list for a longer job: each step, and whether it's to do, in progress, or done. Claude Code, Codex and GitHub Copilot CLI keep one. When a step is finished you hear "Task done" and its name, and Turn Status (Ctrl+Shift+T) says how far along the list is. Reopening a Claude Code or Copilot conversation from Recent Conversations brings its task list back.

### Commands, Decisions and Properties

Ctrl+Shift+X lists every command the agent ran in this conversation, newest first, each with done, failed or no result yet; Enter reads the command and its output. Ctrl+Shift+Y lists every question an agent asked you and every permission it asked for, with how you answered. Alt+Enter, Properties, lists this session one line at a time: its title, backend, folder, model, effort, permission mode and session ID, then how many messages, responses, tool steps, commands, code blocks, links and decisions it has, and how far along its task list is. The first two are under Conversation, Browse, and Properties is under Model. All three copy like the other lists. Commands come from the steps in the list, so they need live activity on in Preferences.

Background Tasks, under Utilities, lists the agents and background commands Claude is running in a Claude Code session, and stops only the one you choose. The turn and the other tasks keep running. In a Codex session it lists Codex's background terminals.

### Slash commands

Ctrl+/ opens the slash commands of the agent in this tab. The list opens on Everyday commands, about twenty at most. Tab to Show for More commands, Skills and your own commands, or Everything, each with its count. Tab again to search all of them at once: type a word, then press Enter for the first match, or go back to the list. Enter puts the command in the prompt; nothing is sent until you press Enter there. In a Claude Code session the list has Claude Code's own commands, your skills and your project's commands, read from Claude Code itself.

Some commands only work in an agent's own terminal, so BlindPilot does them itself. In Claude Code, Muse Code, opencode, Antigravity, Gemini and Copilot sessions:

- **`/copy`**, **`/export`**, **`/rename [name]`** and **`/fork`** copy the last response, export, rename or branch this conversation.
- **`/diff`** opens Changed Files, **`/permissions`** opens Chat Permissions, and **`/permissions [mode]`** sets the mode.
- **`/plan [task]`** turns on plan mode (Muse Code has its own), and **`/effort [level]`** sets the effort where the agent has one.
- **`/add-dir [folder]`** adds another folder in Claude Code, Antigravity, Gemini and Copilot sessions. **`/init`** and **`/recap`** ask for project instructions or a short summary where the agent doesn't do it itself.
- **`/usage`**, **`/voice`**, **`/keymap`** and **`/stop`** open your usage, voice input and the keyboard shortcuts, and stop the running task.
- **`/memory`** and **`/skills`** open What Agents Know, **`/mcp`** the connected tools, **`/settings`** the agent's settings files, and **`/login`** Manage Backends.
- **`/rewind`** goes back to before the selected message. In Claude Code, **`/tasks`** opens Background Tasks and **`/remote-control`** opens Remote Control.

A few commands draw their own screen or change the agent's terminal, such as `/hooks` and `/theme` in Claude Code or `/goal` in Muse Code. They are in the list under Commands for the agent's own terminal. Choose one and send it, and BlindPilot offers to open this conversation in a terminal window, where you type the command. **`/terminal`**, or Conversation, Send and Export, Open in the Agent's Terminal, does the same at any time. Close the agent in the terminal before you send from BlindPilot again; your next message carries on from there, but what was said in the terminal isn't added to the list in this tab.

**`/prompts`** opens your saved prompts with every agent, and **`/help`** opens this list. If you have a skill or command of your own with one of these names, yours runs once the list has been opened in that folder.

### Codex goals, reviews and speed

These work in Codex sessions. Type them in the prompt, or pick them from Slash Command (Ctrl+/). Set Codex Goal and Review Changes with Codex are also under Utilities, Codex Tools.

- **`/goal` and an objective** gives Codex something to keep working on, turn after turn, until it is done. Say how it can tell that it's done. You hear when the goal is complete, blocked, or stopped by a usage limit. `/goal` alone says where it stands and what it has used; `/goal pause`, `/goal resume`, `/goal edit` and `/goal clear` do what they say. Stop pauses the goal. A long goal uses a lot of your allowance.
- **`/review`** asks what to review: uncommitted changes, changes against a base branch, one commit, or your own instructions. `/review` followed by instructions starts straight away.
- **`/side` and a message** opens a new tab with a copy of this conversation, even while Codex is working, so you can ask about it without disturbing it.
- **`/fast`** and **`/ultrafast`** turn a faster speed on or off for this tab, where your model and account offer it. They use more allowance. Session Status says when one is on, and choosing another model goes back to Standard.
- **`/ps`** lists Codex's background terminals so you can stop one; **`/stop`** stops them all.
- **`/diff`**, **`/copy`**, **`/export`**, and **`/fork`** open Changed Files, copy the last response, export the conversation, and branch from the selected message. **`/init`** asks Codex to write AGENTS.md, and **`/recap`** asks for a short summary.
- **Skills** are in the Slash Command list as `$name`. Put `$name` anywhere in a message to use one.

### Codex tools and settings

- **`/mcp`**, **`/plugins`**, **`/apps`**, **`/hooks`**, and **`/import`** open the corresponding Codex lists. These are also under Utilities, Codex Tools. From Apps, choose an app to insert its mention in the draft.
- **`/plan [task]`** uses Codex Plan mode. When Codex proposes a plan, BlindPilot asks whether to implement it or keep planning. **`/permissions profile [name]`** lists or selects named permission profiles. **`/approve`** lets you approve one retry of a step Codex's automatic review denied.
- **`/undo`** takes back a selected message and all later messages. It leaves file changes in place. **`/archive`**, **`/unarchive`**, **`/delete`**, and **`/rename [name]`** manage Codex conversations. **`/app`** opens the conversation in the Codex app.
- **`/cd <folder>`** changes the working folder. **`/pwd`** and **`/cwd`** say which folder is in use. **`/add-dir <folder>`** lets Codex also write in another folder from the next message, whenever its sandbox lets it write; bare **`/add-dir`** lists them. Start your message with **`!`** to run a shell command directly outside Codex's sandbox.
- **`/warnings`** reads recent Codex notices for this tab. **`/debug-config`** shows which keys come from each config layer. **`/experimental`**, **`/memories`**, **`/skills`**, and **`/search`** manage Codex features, memories, skills, and web search. **`/usage daily`**, **`/usage weekly`**, and **`/usage cumulative`** report token use.
- **`/feedback`** opens a form for sending feedback to OpenAI. **`/logout`** signs out. On Windows, **`/setup-default-sandbox`** checks the sandbox and offers to set it up.

Chat Permissions, under Model, lists what this session may do without asking: its permission mode, the rules you granted it with Allow for this session (kept with the conversation, so they are still listed after you reopen it), and, for Claude Code, the rules in Claude Code's own settings files that apply to this folder, each named with the file it came from. BlindPilot only reads those files; change them in Claude Code, for example with /permissions.

On Linux, Codex can drive Brave through [Playwright MCP](https://github.com/microsoft/playwright-mcp). With Node.js and Brave installed, run this as the user who runs BlindPilot:

```sh
codex mcp add playwright -- npx --yes @playwright/mcp@0.0.86 --executable-path "$(command -v brave-browser)"
```

Restart BlindPilot, open a Codex tab, and ask it to use Playwright. Playwright opens a separate Brave profile. In a remote desktop session, run BlindPilot on that desktop so Brave can use its display. OpenAI's [native desktop Computer Use](https://learn.chatgpt.com/docs/computer-use) is available on Windows and macOS.

### Remote Control, other machines and session links

Remote Control, in Utilities, Claude Code Tools, lets you reach a Claude Code session from claude.ai or the Claude app during a turn and, on a subscription, between turns. It asks first, because turning it on copies the conversation to claude.ai, where it stays, and anyone signed in to your Claude account can then type into it or answer its questions there. It starts with your next message, and the same claude.ai session is joined every turn, even after you reopen the conversation from Recent Conversations. Choose Remote Control again to copy its claude.ai address or turn it off.

Newly enabled subscription sessions stay online for up to three hours after each successful reply by default. For an older saved bridge, turn Remote Control off and on again to allow the extra time. A message from another Claude session appears with its sender’s name. You can change the hours (0 to 24) and the number of tabs kept open (1 to 20, initially 3) in Preferences. Changes apply after the next successful reply.

BlindPilot also keeps subscription tabs open for Claude’s scheduled checks and watches. Claude runs the checks. Leave the tab open and the computer awake. Loop checks have ten minutes of grace, and cron jobs and watches can keep a process for up to seven days. A Remote Control tab uses its online window instead. Check Turn Status (Ctrl+Shift+T) or Properties (Alt+Enter) for details. Stop (Ctrl+period) while idle ends the local process. Closing the tab or quitting also ends local waits. API-credit turns get no extended wait.

Other Machines (Ctrl+Shift+U) reaches your Claude Code sessions on other computers through Claude, in a Claude Code tab with Remote Control on; they need it on too. The first time, choose Refresh the list, and Claude looks them up. After that the list shows each session's name and whether it's idle, working or offline. Offline often only means between turns. Pick one, type your message, and Claude sends it word for word; a reply comes back into this conversation.

Copy Session Link copies a Markdown link that reopens this conversation in BlindPilot, to paste into a note or another session. With the installer's copy on Windows, opening the link brings BlindPilot forward, starting it if it isn't running, and reopens the conversation in a tab. A link only ever reopens a conversation: it never sends anything.

### BlindPilot remote

The BlindPilot remote menu drives this computer's conversations from your other computers, and theirs from here. Sign in with a Brynify account (account.brynify.me/register), register this computer under Devices and sharing, and turn on Listen for requests: your other signed-in computers then see the open tabs, can watch a conversation answer, send messages, stop it, and answer its questions and permission prompts from there. Sharing this computer as View lets someone only watch; as Control they can also act. Open remote conversation drives a conversation on another computer from a window here, and the Android app drives it from Menu, Remote conversations. Nothing is sent anywhere until you sign in, register, and listen. Select a remote Agent conversation and use Actions to rename it, change its model or reasoning effort, compact it or regenerate the last response. F2 renames and Enter opens. In Devices and sharing, “Include all saved Chat conversations in remote access” is off by default. Confirm it to let everyone with remote access to this computer read past and future saved Chat messages. Control users can also rename and pin chats, send messages using the saved account and model, start a chat using the host’s default account and model, and stop replies. Send with files accepts up to five files of 20 MiB each. This can use credits. A remote send opens a closed chat in the background. Remote readers get message text without attachment files, account credentials or the saved system prompt. Clear the checkbox to block further access. Previously delivered text remains on the receiving computer. Signing in again resets the checkbox.

In Devices and sharing, Delete removes another computer you own after confirmation, signs it out and ends sharing. Conversations stay on that computer.

### Saved Prompts

Prompt History, under Conversation, Prompt, lets you search messages you sent in the current conversation. Select a prompt and press Enter to insert it at the cursor. Mention a File in the same menu inserts a path from the working folder. You can also type `/mention` or `@` by itself and press Enter to open the file picker. Both features work with every Agent backend.

Ctrl+Shift+P opens your saved prompts: messages you send a lot, each with a name. Arrow through them and the full text shows underneath. Enter puts the prompt where your cursor is in the prompt box, ready to change and send. Nothing is sent until you press Enter.

New starts from whatever's already in the prompt box, so to save what you just typed, press Ctrl+Shift+P, then New, then OK. Or press Ctrl+Shift+Enter in the prompt: it asks for a name, saves the message, and sends it. Escape at the name does neither. Edit changes one, Delete removes one after asking, and Move Up and Move Down put them in your order. Everything saves straight away.

### Narration

Follow everything, the default, speaks every step the agent takes. Keep up speaks only your message, the answer, and BlindPilot's own notices, like why a task is waiting or how it ended. The steps still show up in the list; they just aren't spoken.

Switch to Keep up when an agent runs a pile of steps at once and your screen reader falls behind. BlindPilot can't shorten your screen reader's speech queue, so this is how you keep up.

The System Speech voice list (under Options) includes the platform voices plus, when they ship with the build, the 32-bit SAPI voices on Windows (marked 32-bit SAPI, spoken by a small helper process) and Prism voices on every platform (marked Prism: the backend, spoken through whichever screen reader or synthesizer is running, VoiceOver included on macOS).

### Questions and permissions

Claude Code names the subagent asking for permission when it supplies a name. A connected tool can ask you to fill in a form or open a page. Check the site and address before allowing it. Escape declines the request. In Chat Permissions, BlindPilot separates project rules that Claude Code ignores until you trust the folder.

When an agent asks you something, you get a dialog. If it writes a question into its answer instead of asking properly, BlindPilot notices that too and opens the same dialog. What you type goes back as your next message. A friendly "Want me to run the tests too?" at the end of a finished task is left alone. Turn the whole thing off under Options if you'd rather a task just end. With several questions, Send answers stops once at any you have not been to and says the answer it would send.

Some answers carry a preview: a longer sketch of what choosing that one would mean. When any answer in a question has one, a Preview box under the answers shows the preview of the answer you are on, and follows as you move.

If you're not in Bypass permissions and Claude Code wants to do something it needs your OK for, you get the whole request to read line by line, then Allow, Allow for this session, or Deny. Deny is the default, and you can tell Claude why. In Plan mode the plan opens the same way: approve it, or keep planning and say what to change. Escape denies. Closing a dialog never allows anything.

## Keyboard

Help, Keyboard Shortcuts (F1) shows all of this inside the app.

- Ctrl+L: go to the prompt. Ctrl+T: new session, or a new chat in Chat mode. Ctrl+W: close it.
- F6 and Shift+F6: move between the tabs, the answers, and the prompt.
- Ctrl+Tab and Ctrl+Shift+Tab, or Ctrl+Shift+] and Ctrl+Shift+[: next and previous tab. Ctrl+1 to Ctrl+9: jump to a tab.
- Ctrl+S: in a muse.ai session, start a new side chat in its own tab.
- Ctrl+O or Ctrl+Shift+H: reopen an old conversation. Ctrl+G: Hermes conversations, including ones still running.
- Ctrl+Shift+K: shrink this conversation. Ctrl+Shift+N: start a fresh one.
- Ctrl+F: search the answers. F3 and Shift+F3: next and previous match. Ctrl+R: jump to the latest answer. F8 and Shift+F8: next and previous topic. Ctrl+D: make the selected message a favorite, or take it off.
- Ctrl+Shift+B: browse all code blocks. Ctrl+Shift+L: browse links. Both work in Agent and Chat mode, under Conversation, Browse. Filter searches full item text; Read Item reads it, and Copy preserves the code or address. Open Link opens a selected web link only when requested. In the Agent answers, the row's actions menu can limit either list to that response.
- Ctrl+Shift+R: say the last announcement again, if a keypress cut it off.
- Ctrl+E: save the conversation as Markdown, a web page, or plain text.
- Ctrl+Shift+T: how long the current task has been running, what it did last, how many messages are waiting, and how far along its task list is. Ctrl+Shift+J: the task list itself.
- Ctrl+Shift+X: commands the agent ran. Ctrl+Shift+Y: questions and permission requests, with your answers. Alt+Enter: this session's properties. Ctrl+Shift+U: your Claude Code sessions on other computers.
- Ctrl+Shift+S: search every past conversation's messages. Ctrl+Shift+O: send an answer to another session, once or as an agent conversation.
- Ctrl+Shift+D: files changed in this folder since the last git commit, with lines added and removed. Enter reads the changes.
- Ctrl+Shift+I: what the agents know about you: their memories, instructions, skills and settings. Enter reads one. Alt+E edits it right there, and Ctrl+S saves. Alt+A adds a Claude Code memory, Command Code taste, or Hermes memory, and Delete removes one after asking.
- Ctrl+Shift+G: call Muse, or hang up.
- Ctrl+Shift+E: model and effort. Ctrl+Shift+M: cycle permission modes.
- Ctrl+/: slash commands. Ctrl+Shift+P: saved prompts. Ctrl+Shift+A: attach files. Ctrl+V: paste a picture as an attachment, or console output as a code block.
- Ctrl+. or Shift+Escape: stop the running task.
- Enter: send. Shift+Enter: new line. Ctrl+Shift+Enter: save as a prompt, then send. Ctrl+Up or Alt+Up: into the newest answer.
- In the answers: Enter reads a row in full. Shift+Enter opens the whole answer as a web page, so you can jump by heading, list, table and link; Escape comes back. C copies the whole answer without your message, Shift+C one row, and Ctrl+Shift+C its last code block. Tab goes back to the prompt.
- While helper agents are running, a Subagents running list appears above the answers. Enter on one follows what it's doing, live.

On a Mac, Ctrl is Cmd. One key is different so macOS doesn't eat it: Model and Effort is Cmd+Shift+E (Cmd+M minimizes). Use Cmd+Shift+] and Cmd+Shift+[ to change tabs, since Cmd+Tab belongs to macOS.

## Answers without code or tool steps

Options, Answer Detail has four choices: Everything, One line per tool, Replies without tools, and Replies without tools or code. The last one leaves only the words of each answer, in the list and in what is read out as it arrives. The same choice is in Preferences (Ctrl+Comma), on the Reading tab.

Nothing is deleted. Ctrl+Shift+B still lists the code blocks, Find still searches everything, and copying a whole answer includes its code.

## Usage Limits and Spending

To check how much you can still do before a limit, press Ctrl+Shift+4 (Cmd+Option+4 on a Mac). Utilities, Usage Limits and Spending lists the usage limits of every agent you have installed, whichever tab you are in. Each line names its agent, how much is used, how much is left and when it resets, like "Five-hour limit: 73% used, 27% left, resets Tue 05 Jan 14:00 (in 2 hours)". No agent reports how many more prompts that is, so the percent left and the reset time are the answer. Reading them doesn't start a turn. F5 reads them again.

It also shows what your tabs on API credits have cost. Set Starting Balance takes the credit you have now, in dollars, and from then on the list says about how much is left. Only spending in BlindPilot on this computer is counted; the Claude Console and the OpenAI dashboard show the bill.

## Things to know about each agent

Claude Code announces retries, model changes and permission mode changes. Turn Status repeats a pending retry. Session Status includes a breakdown of context use when Claude provides it. If Claude reports an end date for your sign-in, BlindPilot warns you up to five days ahead. Run `claude auth login` in a terminal to renew it.

**Automatic switching is on by default for coding sessions.** When a backend reports exhausted credits or a plan limit, BlindPilot checks other installed backends for a sign-in and permission controls. It retries once in the same tab and folder. The new provider receives the request, its attachments, excerpts from up to four recent exchanges and available partial output. It may charge your account. BlindPilot asks the new agent to check existing work before repeating actions. Review any external actions the first agent may already have taken.

Press Stop during the check to cancel. To turn switching off, clear **Switch to another signed-in backend when credits run out** in Preferences. Drafts stay in the prompt. Queued messages stay paused on their original backend. Slash commands and agent relays do not switch automatically. The separate Auto-continue preference controls waiting for Claude Code or Codex when switching is off or no alternative is available.

- **Claude Code:** warns you before a plan limit runs out, as well as when the conversation gets full. If no switch takes place after a usage limit, the turn is held and sent again when the limit resets (unless you turn Auto-continue off in Preferences; Stop cancels the hold). There is no manual reset for Claude: only waiting, usage credits on API rates, or switching account.
- **Codex:** one copy runs for all your tabs. It shuts down after fifteen minutes doing nothing, and starts again with your next message. BlindPilot tells you when. Session Status also names the banked usage resets your account holds, and `/usage reset` says what they are and asks before spending one. These figures are for the account Codex itself is signed in to, even when a tab runs on a ChatGPT account from Chat; reset history is kept on the web at chatgpt.com/settings/usage. A turn a usage limit stops is held the same way as Claude Code's.
- **FreeBuff:** has no proper way for other apps to talk to it, so BlindPilot reads its screen behind the scenes and filters out the ads. If you send before it's ready, BlindPilot holds your message and sends it when it can. Messages sent while it works are queued; Steer stops the turn and resumes with your new instruction. Stop pauses the queue; `/queue list`, `/queue clear`, and `/queue resume` manage it. `/history` opens Recent Conversations and `/usage` shows the Freebucks you have left. The model list is the one your account can use. Continue a CLI conversation from its original folder. FreeBuff Desktop conversations remain read only; you can review and import their visible text as context for a new conversation. A transcript over the reader's 20,000-message limit stops there, and import identifies the partial text and asks for separate approval.
- **opencode:** opencode 2 only, and one copy runs for all your tabs. When it asks to use something, Default and Accept Edits put the question to you; your answer counts once. By default it asks for very little: `permission` in your `opencode.json` decides what. Needs a provider connected first. If BlindPilot finds opencode 1, it says so and will not start it: upgrade with `opencode upgrade --major`, or with BlindPilot's own Install or Update, which replaces a managed opencode 1 copy with opencode 2. Before opencode 2 first upgrades a version 1 database, BlindPilot backs that database up beside itself as `opencode.db.pre-v2-backup` and then lets opencode 2 migrate it in place, keeping your sessions.
- **Hermes:** keeps one connection open for the whole conversation. Its questions, approvals, and password requests come to you as dialogs.
- **Muse Code:** Meta's coding agent. On Windows it runs natively; a Muse installed only inside WSL still works.
- **muse.ai:** Meta's personal agent. It runs on Meta's computers, not yours, so it can't see your files; attach what it needs, up to 25 MB a file. Picking it opens your main chat. New Conversation starts a side chat in this tab, and Ctrl+S (Model, muse.ai, New Side Chat) starts one in a new tab. Replies can take minutes, so BlindPilot waits up to an hour. Stop tells muse.ai to stop working in that chat. Closing the tab only ends the wait; the answer still lands in your muse.ai chat. Model, muse.ai has Approvals, Schedules, Feed, Ideas, Goals, Chats, Search Messages, Messages in This Chat, Files in This Chat, Activity, Connected Services, Mail, People, Spaces, Devices, Travelers, Voices, and Account. Each is a list: Enter reads an item, and Actions or the context menu has what you can do with it, such as replying to one message, renaming, pinning or deleting a chat, saving a file to the muse.ai folder in Downloads, pausing a schedule, or choosing Muse's voice. Anything that deletes, publishes or connects asks first. Ctrl+Shift+G, or Projects, Call Muse, calls Muse through your microphone and speakers from any tab; the same key hangs up. The first call installs voice support for muse-cli, which needs Python 3.11 or newer. Muse's own voice is kept out of your microphone, but your screen reader's is not, so use headphones. Voice Input is off during a call, and closing BlindPilot hangs up.
- **Command Code:** it changes files and runs commands only in Bypass permissions mode. In every other mode it can only read, because Command Code refuses the rest when it runs outside its own terminal. Background commands and agents end with the reply that started them. Messages sent while it's working are queued and sent in order when it finishes. `/queue list`, `/queue clear` and `/queue resume` manage them. Every one of its slash commands works. Model follows your Command Code CLI setting by default. Choose **Auto (choose for each task)** under Model, or type `/model auto`, to let BlindPilot switch models and providers for this tab, including free models; Model, Session Status reports the latest route. Before each turn and retry, Auto checks the CLI's current `--list-models` in the background and selects only priced, eligible entries. Stop cancels a model-list check in progress before the prompt starts. If the check fails, it uses the CLI default; list membership does not guarantee server acceptance. If an Auto turn hits a rate or credit limit before answering or running a tool, BlindPilot announces one retry on a model the live list and installed catalog confirm is free. During the recorded cooldown, Auto also chooses a confirmed free model for later tasks, including heavier ones, and says when it makes that tradeoff. If no free model can be confirmed or routing fails, Auto says it is using the Command Code default. If a limit cannot be retried because work already started or no free model is confirmed, BlindPilot says why. Manual model choices never switch automatically.
- **Gemini CLI** and **Antigravity CLI:** sign in with Google. Antigravity can compact a session with /compact. Gemini CLI does not support compaction.
- **GitHub Copilot CLI:** sign in with `copilot login`, which shows a code to type at github.com/login/device; a GitHub CLI (gh) sign-in or a `GH_TOKEN` works too. Your GitHub account needs a Copilot plan that allows Copilot CLI (Copilot Free is enough); without one, Copilot refuses every message with "Access denied by policy settings", and BlindPilot says where to check. Messages sent while it works are queued. In Auto, Copilot's own assisted approval judges each risky step. Its past conversations are in Recent Conversations, and custom agents you add under What Agents Know are saved as `.agent.md` files it reads. It doesn't shrink conversations.
- **Codex in Auto:** steps that need to leave the sandbox go to Codex's automatic approval review instead of failing or asking you. Each decision is announced, with its risk level and reason.

## Reading long messages

Left and Right switch message groups in the Agent and Chat lists. Return to All for the usual view. Full history in Agent includes hidden tool rows. Long rows and automatic announcements preview the first 1,024 characters. Enter opens a complete message. Escape returns to the list. Copy and search still use the original text.

## Chat mode

Choose Chat, Search Models to filter by name or by details such as context size, price or image support. Press Down to reach the matches, then Enter to choose. Ctrl+F9 opens Thinking Effort for the current model. The choices depend on the account and model.

Stop keeps the part of the answer you received and marks it stopped. A reply cut short by an error is marked failed. Both stay in the conversation for follow-up questions. Use the History context menu to copy a code block. Chat follows your sound settings and can read live replies a sentence at a time.

To have the model name new chats, open Preferences, General and enable short titles. This sends the start of each new conversation to the same account in an extra request that can cost credits. A name you type yourself takes precedence.

Options, Message times in lists offers relative or local clock times in both modes. Times are off by default. Restored Agent transcripts without individual timestamps omit them.

In Agent and Chat Recent Conversations, Ctrl+P pins or unpins the selected conversation. Pinned conversations sort first. New Session suggests folders from Codex or Antigravity history after recent folders when using that backend. Antigravity sessions can be previewed and reopened in Recent Conversations.

In Chat, sending text during a reply queues it for the next turn. Ctrl+Shift+Backspace in the message box takes the last queued message back. Stop, a failed reply, or a change of account or model returns pending text to the draft. In the History list, Delete removes one saved message and Shift+Delete removes it and all later messages, including attachments. Both require confirmation.

In Chat, Alt+M focuses History and Alt+W focuses the message box. Ctrl+Shift+C copies the last reply. Ctrl+I reports the selected account, model, history count and speech mode. It also reports timing, tokens, context use and cost when available. Read the full message for details about one reply. ChatGPT plan replies have no dollar estimate. Ctrl+K compacts a saved chat. The History context menu lets you choose live, completion-only or silent response speech and opt into compaction after 100 entries or at a percentage of the model’s context window. Choose a percentage. If the model has no known window size, enter it in tokens first. This estimates one token per four characters of message and system text, excluding attachments. Automatic compaction waits until there are at least eight entries for the percentage option. The compaction threshold is saved with the conversation. Compaction sends history to the saved account for summarization and can cost credits. The original stays in Recent Conversations.

Ctrl+Shift+F attaches files. You can also drop files on the prompt or paste files or an image. Alt+N focuses Chat attachments. Delete removes selected files. In Chat Recent Conversations, F2 renames a chat and Ctrl+P pins or unpins it. Pinned chats appear first.


Chat mode has tabs like Agent mode. Ctrl+T opens a new chat in its own tab, Ctrl+W closes it, Ctrl+Tab and Ctrl+Shift+Tab move between chats, and Ctrl+1 to Ctrl+9 jump to one. Each tab is named after its conversation. The tab strip (Chat tabs) sits above the chat, and switching to Agent mode puts the session tabs back.

### Conversation copies, separate questions, and export

Conversation, Branch and Rewind offers Branch from Here, Retry from Here, Rewind Before Here, Ask Aside, and Side Chat in This Folder. Putting files back with Rewind (Claude Code sessions) asks first, then returns every file Claude changed with its edit tools since the selected message to how it was; changes made by shell commands are not undone, and the conversation itself is unchanged. It works for turns BlindPilot ran from 0.59.0 on, which is when it started keeping Claude Code file checkpoints. Select a message first. Branch keeps the conversation up to that point; Retry puts the selected question back in a copy's prompt, ready to edit. Neither sends automatically, changes the original conversation, or puts workspace files back. Branch and Retry also appear on the message's context menu. In Agent mode, choose a completed turn; when several user rows share one response, choose its answer. Retry restores locally retained attachment references; Chat copies preserve stored attachment bytes.

Claude and Codex use native forks when saved history identifies the boundary. Otherwise the new tab says it is a context copy and sends the earlier text with your first new instruction. An agent copy is saved when you first Send. Chat copies are saved immediately in Recent Conversations. Save or send a Chat draft before copying so it is not replaced.

Ask Aside opens a separate question about completed messages. Choose the Chat account and model that should receive the text copy, then Ask. It uses no tools, including those in account settings, and leaves the original history and draft alone. Stop and Close cancel only that question. Add a Chat account and refresh its models first if none are available.

File, Import, Export and Back Up, Export Conversations exports selected saved Agent and Chat conversations as Markdown, HTML or plain text. Filter and select conversations, choose a format, then choose a folder. Existing files are kept and duplicate names get numbers. Cancel keeps completed exports and removes unfinished files. Textual exports name attachments; their binary contents are not exported. If source history changes while the dialog is open, reopen it to refresh the list.

In Chat mode, File, Recent Conversations (Ctrl+O) reopens a saved chat. It starts on the list, and Tab goes to Search. Delete removes the selected one, and Clear All removes every saved chat and its messages after asking; neither can be undone. A chat that is open in a tab carries on as a new conversation with your next message.

Chat requests retry transient connection or service failures at most twice, with cancellable delays. Requests are not replayed after answer text, thinking, tool activity or an accepted batch. Partial failures remain visible so you can decide what to do next.

### Accounts and profiles

Chat talks to an AI service directly. No agent, and it can't touch your files.

Set the Mode box to Chat, add an account and key under Chat, Accounts, then Chat, Refresh models, and pick one. Supported providers are OpenRouter, OpenAI, ChatGPT plan (sign in with your ChatGPT account instead of an API key), Claude, Gemini, Z.AI, Moonshot AI, Kimi, DeepSeek, Groq, Mistral, xAI, Ollama Cloud, Demon Route, Venice AI, Command Code, OpenCode Go, Ollama (local), and any OpenAI-compatible endpoint. Keys are kept in your system's password store, not a text file.

Profiles hold a system prompt, a default account and model, temperature, token limit, and whether to stream. You can attach pictures, PDFs, and text files. OpenRouter accounts also get web search, image generation and its other server tools, plus thinking controls. Those tools run on OpenRouter's servers, not your computer.

If you used AccessibleAI before, its chat history is copied over once.

## Hermes on another computer

Turn on BlindPilot remote, Remote Hermes, and point it at the other machine. Test connection checks it before anything is sent.

If Hermes is on the same machine and only listening locally, a session token is enough:

```bash
HERMES_DASHBOARD_SESSION_TOKEN=pick-a-long-random-string hermes serve --port 9119
```

If other machines need to reach it, Hermes makes you set a username and password first:

```bash
hermes config set dashboard.basic_auth.username your-name
# Hermes prints the hash to store; run this from its own installation:
python -c "from plugins.dashboard_auth.basic import hash_password; print(hash_password('your-password'))"
hermes config set dashboard.basic_auth.password_hash 'the-hash-it-printed'
hermes serve --port 9119 --host 0.0.0.0
```

Then pick Username and password in Remote Hermes.

Which one to pick:

- **Hermes open to the network** (`--host 0.0.0.0`): Username and password. It refuses a session token.
- **Hermes only listening locally**, reached through a tunnel or a reverse proxy: Session token. It has no login to offer.

Behind a reverse proxy, tell Hermes the address you connect to, or it refuses you before checking anything:

```bash
hermes config set dashboard.public_url https://hermes.example.com
```

When Hermes says no, BlindPilot tells you why, and whether it was Hermes or something in front of it that refused.

## Updates

Help, Check for Updates downloads the new version, checks it's the real file, and restarts into it. If a task is running or you've got an unsent message, it asks first, and No is the default. Check for updates at startup does the same quietly and only speaks up when there's something new.

To have updates install by themselves, tick Install updates automatically in that window. From then on BlindPilot checks the moment it starts, installs a new version straight away, closes, reopens, and says which version is open. An open conversation closes too, and stays in Recent Conversations. Only a running task, an unsent message, an open window or a call holds the update back, and it installs as soon as they are finished. If a version fails to install, BlindPilot tells you and doesn't try that one by itself again. To stop automatic updates, untick Install updates automatically, without asking, on the General tab in Preferences. On Linux, a copy in a folder you can't write to, such as /opt, still asks for your password.

Your agents are kept current too. BlindPilot looks for new versions shortly after it starts and every six hours, updates every agent you have installed, and says which one changed. It waits for a running task to finish, and a message you send during an update goes right after it. To turn this off, clear Keep installed agents updated automatically on the Agents tab in Preferences.

## Privacy

BlindPilot has no accounts, tracking, or analytics of its own. It talks to the agents and AI services you set up, each under their own privacy policy, and to GitHub to check for updates. Its log records what the app did, never your prompts, the answers, your files, or your passwords.

## Contributing

Pull requests are welcome. If BlindPilot has been useful to you, send a fix or a feature and I'll review it. If you want something that changes how the app works for everyone, ask in Telegram or Issues first.

---

## For developers

Everything below is technical.

### Run from source

1. Install Python 3.12. It is the version used by CI and releases; the Linux wxPython wheel is built for CPython 3.12.
2. `pip install -r requirements.txt`
3. `python blind_pilot.py`

`blind_pilot.py` is the entry point; nearly all of the app is in `blindpilot_app.py`, with the backends in `agent_backends.py` and the per-backend `*_backend.py` / `*_worker.py` modules. The UI is wxPython, using native controls so MSAA/UIA, AT-SPI and NSAccessibility expose them.

### Tests and checks

Run these before opening a pull request. CI runs the same on Windows, macOS, and Linux.

```powershell
python -m pytest -q -W error
python -m ruff check .
python -m ruff format --check .
python -m mypy
```

### Build

```powershell
python -m pip install -r requirements-build.txt
python -m PyInstaller --noconfirm --clean BlindPilot.spec
```

`BlindPilot.spec` reads the version from `APP_VERSION` in `blindpilot_app.py` and carries the bundle identifier, minimum macOS version, and icon (`tools/make_icon.py` generates the icon files into `packaging/`). The one-directory layout is what lets the updater replace the app after it exits. The Windows installer is `installer/BlindPilot.iss` (Inno Setup).

Push a `v*` tag, then start `.github/workflows/release.yml` on GitHub runners with `gh workflow run release.yml --repo serrebidev/BlindPilot --ref vX.Y.Z`. It runs the tests and the packaged startup checks (`--startup-smoke`, `--startup-gui-smoke`), then publishes the Windows installer, the Windows zip, the Apple Silicon macOS zip, the Linux x64 tarball, and a SHA-256 file for each on Forgejo. The updater verifies that SHA-256 before installing. macOS builds are ad-hoc signed, not notarized.

### How each backend is driven

| Backend | How BlindPilot talks to it | Model and effort | Permission modes | Compaction | Asks questions |
|---|---|---|---|---|---|
| Claude Code | Streaming JSON CLI | Yes | Yes | Yes | Yes |
| Codex | app-server protocol, one shared process | Yes, with reasoning effort | Yes | Yes | Yes |
| FreeBuff | Hidden pseudo-terminal | Model yes, effort no. FreeBuff's recommended model by default | Managed by FreeBuff | Yes | Yes |
| opencode | Its headless HTTP server, one shared process | Yes, with per-model reasoning variants | Yes | Yes | Yes |
| Hermes | Gateway JSON-RPC over a local pipe or the network | Yes | Yes | Yes | Yes |
| Muse Code | MSP JSON-RPC over the stdio of `muse serve` (native on Windows, WSL as a fallback) | Yes, with reasoning effort | Yes | Yes | Yes |
| muse.ai | `muse-cli send` to the main chat or a side chat, one process per message | No, muse.ai picks its own | No, it runs on its own machine | No | In writing only |
| Command Code | Headless JSON CLI, one process per message | Yes, with reasoning effort | Yes, but it changes files and runs commands only in Bypass permissions | Yes | In writing only |
| Gemini CLI | Headless stream-json CLI, one process per message | Model yes (its auto, pro, flash and flash-lite choices), effort no | Yes | No | In writing only |
| Antigravity CLI | Agent Client Protocol through agy acp | Yes, with reasoning effort | Yes | Yes | In writing only |
| GitHub Copilot CLI | Prompt mode with JSON events, one process per message | Model yes (auto or any model id), with reasoning effort up to max | Yes. Auto turns on Copilot's assisted approval | No | In writing only |

"In writing only" means the backend has no question tool BlindPilot can intercept (Command Code withholds it from headless runs), so questions are detected from the end of the answer text. Claude Code and Codex are told in their system instructions to use their question tool; on Codex this is appended to your own `developer_instructions`.

Notes per backend:

- **Claude Code:** `claude -p` with stream-json in and out, kept alive per tab. Permission prompts arrive as `can_use_tool` control requests. `rate_limit_event` drives the plan-limit warnings; `modelUsage.contextWindow` from the result drives the context-fill line.
- **Codex:** one `codex app-server` shared by every tab, started on first message, closed after fifteen idle minutes.
- **FreeBuff:** no JSON or headless API (upstream request CodebuffAI/freebuff#947 is still open; the CLI surface is `login`, `--continue`, `--cwd`, `--trust-agents`). Its TUI runs in a hidden pseudo-terminal -- on Windows a ConPTY BlindPilot creates itself through `CreatePseudoConsole`, which creates no window and allocates no console in BlindPilot (the pseudo-terminal library it replaced allocated one in its host process on the way). The PTY only drives the TUI: the finished answer and the end of the turn are read from the chat files FreeBuff writes (`chat-messages.json`, `log.jsonl`), and the screen is scraped a sentence at a time only for live narration, with redraws and ads filtered. Launched with `--trust-agents`, upstream's opt-in for unattended runs, so a project's `.agents` trust prompt cannot stall a hidden terminal.
- **opencode:** one `opencode serve` on loopback behind a per-run generated password. History is read from its database, read-only. Images and text files go as file parts; other files are named by path.
- **Hermes:** `tui_gateway` JSON-RPC, one connection per conversation. BlindPilot announces the capability for blocking prompts, so questions, dangerous-command approvals and secret requests arrive as requests this window answers. Reopening a conversation parked on a question hands it back. Prompts with no UI here (Hermes' in-app terminal or browser preview, password-manager entries) are declined. The reasoning channel carries a spinner, so it's filtered.
- **Muse Code:** on Windows BlindPilot runs the native install from `install.ps1` (`%LOCALAPPDATA%\Programs\muse`), starting its active `muse-bin` exe directly; a desktop with Muse only inside WSL reaches it through the same bridge Hermes uses, with the working directory translated. Turns run over MSP. A Muse Spark access refusal is reported instead of hanging the turn.
- **muse.ai:** through `muse-cli`, one process per message, waiting up to an hour. A compatibility hook lets `muse-cli watch` subscribe the way the web client does, for live activity. API contracts are in [`docs/museai-gateway.md`](docs/museai-gateway.md).
- **Command Code:** `-p` per message, resumed by the session id it reports. BlindPilot adds queueing, Steer (stop and resume with the new instruction), and runs console-only commands (`/context`, `/usage`, `/status`, `/export`, `/todos`) in the console off screen against the same conversation. `/compact` writes a new session and leaves the original listed.
- **Remote Hermes:** Hermes issues a short-lived single-use ticket per WebSocket connection; BlindPilot logs in and fetches one each time. The login session is sent with the connection so cookie-affinity load balancers and authenticating proxies land it on the process that issued the ticket. `websocket-client` is only needed for this path; if it's missing BlindPilot says so and keeps running.

### Settings, data and logs

- Settings: `config.json` in `%APPDATA%\BlindPilot`, `~/Library/Application Support/BlindPilot`, or `~/.config/blindpilot`. Saved prompts, conversation names and hidden conversations live here. On macOS, settings from older versions are moved once, never overwriting.
- Chat data: `chat.sqlite3` beside the config. Keys are in the OS credential store.
- Logs: a rotating `blindpilot.log` (four files of one megabyte) and `blindpilot-crash.log` for native crashes, in `%LOCALAPPDATA%\BlindPilot\Logs`, `~/Library/Logs/BlindPilot`, or `$XDG_STATE_HOME/blindpilot`. Help, Open Log Folder opens it.
- Log level is INFO. Set `BLINDPILOT_LOG_LEVEL=DEBUG` for a bug report. Prompts, answers, file contents and credentials are never logged at any level. On Windows the crash log also records first-chance COM exceptions from screen-reader interop; those are noise, not crashes.
- Only one instance runs: on Windows a second launch brings the first forward, setup wizard included; on Linux, and macOS from source, the second copy says so and exits.

## License and credits

MIT. See [LICENSE](LICENSE). Use it, change it, share it, or package it, no permission needed. Every source file carries an `SPDX-License-Identifier: MIT` header.

Copyright (c) 2026 doubletaponair and BlindPilot contributors. BlindPilot was written with AI coding help. Claude Code Reader is credited here, in the About dialog, in the source headers, in [CREDITS.md](CREDITS.md), and in the original specification kept at [`original-claude-code-reader-spec.html`](original-claude-code-reader-spec.html).

## Credits

See [CREDITS.md](CREDITS.md) for where the ideas behind this project came from, and the third-party projects it builds on.
