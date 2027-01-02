# BlindPilot 0.86.2

- Completed more Italian and Polish translations across Chat, desktop import previews, bug reports, computer use, Remote Control, Brynify, and voice prompts.
- Codex automatic review decisions now appear in the Decisions list in every language, not only English.
- Closing a tab or window no longer errors when a queued prompt-focus callback runs after the session panel has already been deleted.

# BlindPilot 0.86.1

- BlindPilot checks installed agents for updates shortly after startup and every six hours. Running tasks finish first. If you send a message during an update, it waits until the update finishes. To opt out, clear **Keep installed agents updated automatically** in Preferences, Agents. SerrebiOS continues to manage its own packages.
- An old Codex can make GPT-6.3 Astra look unavailable on your ChatGPT account. BlindPilot checks for a newer Codex when this happens. When you hear that Codex has updated, send the message again. Manage Backends also offers manual updates for all eleven agents.
- Chat keeps partial replies after Stop or an error. Search Models filters the list as you type. Ctrl+F9 changes thinking effort, and Ctrl+I reports usage when available. You can copy code blocks, hear sound cues and enable automatic titles in Preferences, General. Titles use an extra request per chat.
- Claude Chat can give longer answers. DeepSeek follow-ups keep the reasoning the service requires. Chat remembers your compaction threshold and uses the model’s context size when available.
- Claude Code announces retries, model and permission changes, connected tool problems and expiring sign-ins. You can answer a connected tool’s form or review a website request. Session Status can tell you what fills the context.
- Changed Files works outside Git for edits reported by Claude Code or Codex. New worktrees can start on the latest default branch from origin. Ctrl+Shift+4 and other shifted number shortcuts work on Linux.
- Italian and Polish now cover more than 5,000 interface messages each. Update buttons, Remote Control choices and menu ordering work across languages.

# BlindPilot 0.85.3

- **Polish:** BlindPilot's windows and menus are available in Polish.
- **Long Claude Code conversations:** a conversation with a transcript over 64 MiB now opens from Recent Conversations instead of looking empty.

# BlindPilot 0.85.2

- **SerrebiOS and other systems that install BlindPilot from the SerrebiOS DNF repository:** BlindPilot no longer updates itself there. New versions come with your system's software updates, and Help, Check for Updates says so. Before, its own updater replaced files that belong to the system package. Nothing changes on Windows, on the Mac, or for a copy you downloaded yourself.

# BlindPilot 0.85.1

- **GPT-6.3 Astra**. Chat checks for newly available OpenAI and ChatGPT models when you open an account. Codex checks again after a failed refresh. A rejected thinking setting on one account no longer disables thinking on another. API credit estimates now include the higher Astra rate above 272,000 input tokens.

- **Letters in combo boxes on Linux:** typing a letter now goes to the next item that starts with it, such as a model in Chat's Model box, with the list closed or open. Type several letters quickly for a longer match. Before, combo boxes on Linux ignored letters.

# BlindPilot 0.85.0

- **Shorter slash command list:** Ctrl+/ now opens on the everyday commands, about twenty at most, instead of up to 200 at once. Tab to Show for the rest and for your skills, or to the search box, which looks through all of them. Nothing was removed.
- **Claude Code's own commands:** the list now includes what your Claude Code offers, such as `/goal`, `/recap` and `/code-review`, plus your skills and your project's commands.
- **Commands that used to need a terminal:** `/copy`, `/diff`, `/export`, `/rename`, `/fork`, `/permissions`, `/plan`, `/effort`, `/memory`, `/skills`, `/mcp`, `/settings`, `/login` and `/help` now work in Claude Code, Muse Code, opencode, Antigravity, Gemini and Copilot sessions, where the agent has the feature. Claude Code also gets `/rewind` and `/tasks`. `/prompts` opens your saved prompts with every agent.
- **Every command of Claude Code, Codex and Muse Code is covered:** the ones that only work in the agent's own terminal, such as `/hooks` or `/theme`, are in a group of their own. Send one, and BlindPilot offers to open this conversation in a terminal, where you type it. `/terminal` does the same with every agent, and so does Conversation, Send and Export, Open in the Agent's Terminal.
- **More folders:** `/add-dir` and a folder lets Claude Code, Antigravity, Gemini and Copilot work in that folder too.
- **muse.ai:** a schedule's Actions now has Recent runs, and Account has Avatar.
- **Tidier menus:** in Options, the four settings for what you hear during a run are now under Live Activity. In Model, muse.ai, the windows are grouped into Chats and Messages, Connections, and Account and Voice. In Chat, a message's menu has its compacting choices under Compacting. Shortcuts are unchanged.
- **Topics:** ask something separate in the same tab, without sending the agent everything said before. Conversation, Topics, New Topic. F8 and Shift+F8 move between topics. Every agent except muse.ai.
- **Favorite messages:** Ctrl+D marks a message. Conversation, Browse, Favorite Messages lists them from every conversation.
- **Your own keyboard shortcuts:** Help, Customize Keyboard Shortcuts gives any command another key, or none.
- **More sounds:** you now hear a sound when an agent needs your answer. Four more are off until you choose them in Options, Sounds, More Sounds. Hear and Change Sounds plays each one.
- **Backups by themselves:** every day or every week, while BlindPilot is open. File, Import, Export and Back Up, Backup Schedule. These backups are not encrypted.
- **Instructions for one tab:** in Model and Effort, for Claude Code and Codex. Claude Code sessions can also have an output style.
- **Shorter lines:** in Recent Conversations and Express, What Each Line Says chooses what is read and in what order.
- **Queued messages:** edit one, or send it next.
- **New sessions:** Preferences, Agents can start them with your last model and effort, and start Codex in Plan mode, which only reads.
- **Codex:** before a tool's sign-in page opens, you hear its address and can say no. Decisions now also lists what Codex's automatic review decided.
- **Clearer dialogs:** Escape now answers No to a Yes or No question on Windows. Close, Cancel, titles and Alt letters follow one pattern in every window.
- The new texts are translated into Italian.

# BlindPilot 0.84.1

- **"The 'gpt-6.3-astra' model is not supported when using Codex with a ChatGPT account":** this error means the Codex that BlindPilot ran is too old, not that your plan lacks the model. OpenAI asks for Codex 0.177.1 or later for GPT-6.3 Astra. BlindPilot can run its own copy of Codex, so updating the one in your terminal may not help. The error now says which Codex version ran, where it is, and how to update it: Model, Manage Backends, choose Codex, then Update Codex.
- **New models in Chat:** with a ChatGPT plan account, Chat now reads the model list again by itself, once each time BlindPilot runs. Before, a new model was missing until you chose Refresh Models, and if it was your default model, Chat used the first model in the list instead.
- **API credits:** BlindPilot now knows the price of GPT-6.3 Astra, so its cost is estimated instead of unknown.
- **BlindPilot remote:** when an answer was regenerated or a message was edited, the other computer kept showing the old text. It now updates. Both computers need this version.
- **Chats used from two computers:** if a message from the other computer starts a reply while you are deleting or editing a message, the delete now stops and says so, and your edit is saved without disturbing the reply.

# BlindPilot 0.84.0

- **Much more of muse.ai:** Model, muse.ai now also has Chats, Search Messages, Messages in This Chat, Files in This Chat, Activity, Connected Services, Mail, People, Spaces, Devices, Travelers, Voices, and Account. Each is a list. Enter reads an item, and Actions or the context menu has what you can do with it: reply to one message, rename, pin, archive or delete a chat, save files and mail attachments to the muse.ai folder in Downloads, sign in to a service again, or choose Muse's voice. Anything that deletes, publishes or connects asks first.
- **Files for muse.ai:** attach files to a muse.ai message, up to 25 MB each.
- **Stop now stops muse.ai:** before, Stop only ended the wait and muse.ai kept working. If muse.ai can't be told to stop, BlindPilot says so.
- **Schedules, Feed and Goals:** pause, resume or delete a schedule, react to a feed item, ask for a new feed, read or change what your feed is about, and read a goal's activity.
- **muse.ai fixes:** a message is no longer sent twice when the sign-in runs out while you wait for the answer. Two things that need the sign-in renewed at once now share one renewal. Editing a goal without a description no longer puts "None" in it.
- **Focus stays in muse.ai lists:** while a muse.ai window loaded, keyboard focus fell out of the list, on Linux onto Close, so Enter closed the window instead of reading an item.
- **Claude Code fixes:** when Claude Code takes back a question or permission request, for example because it was answered elsewhere, its dialog closes by itself. An answer whose stream restarts partway is read once and whole. An unexpected line from Claude Code no longer ends the reply.
- The new texts are translated into Italian.

# BlindPilot 0.83.2

- On Windows, BlindPilot now announces when it opens in the background. If Windows blocks a second launch from bringing the existing window forward, BlindPilot tells you how to switch to it with Alt+Tab.
- Options now offers relative and absolute message times in both modes. Find “Responses as a read-only text field” under Options, Answer Detail.
- Chat can compact at a percentage of an estimated context window. Chat queues text sent during a reply. Ctrl+Shift+Backspace takes the last queued message back. Delete and Shift+Delete in Chat History remove one message or the rest of the conversation after confirmation.
- Agent gains Ctrl+P to pin recent conversations, Antigravity history and previews, and workspace suggestions for Codex and Antigravity. Compact Conversation now reaches the backend without calling itself, including Antigravity.
- To share saved Chat messages, open BlindPilot remote, Devices and sharing, and confirm “Include all saved Chat conversations in remote access”. It starts off. View users can read past and future messages. Control users can rename, pin, send and stop. Sending may use credits. Remote users with Control can start a Chat with the default account and model. Send with files accepts up to five files of 20 MiB each. Remote sessions gain conversation actions and a confirmed option to remove another computer from your account.

# BlindPilot 0.83.1

- **Automatic muse.ai sign-in refresh:** When your muse.ai sign-in expires or is missing, BlindPilot now tries to refresh it automatically from Firefox or from a running Brave, Chrome, Edge, or Chromium browser that has remote debugging enabled, both during use and in the setup wizard. It verifies the refreshed cookies before keeping them (so an expired Firefox cookie no longer replaces a working sign-in in another browser), and falls back to the terminal sign-in instructions only if none succeed. On Chrome, Brave, Edge, and Chromium on Windows or Linux, the browser still requires remote debugging to be enabled and may ask you to click Allow.

# BlindPilot 0.83.0

- **Interface translations, the framework:** BlindPilot now chooses its interface language at startup from your system locale, and the BLINDPILOT_LANGUAGE environment variable overrides it. Text that has no translation yet stays in English. The main menus and the “Ready” status are the first text routed through the new localization module, contributed by dreinn. No translated catalogues are included in this release; they can now be added one language at a time.

# BlindPilot 0.82.0

- **Answers without code:** Options, Answer Detail now has a fourth choice, "Replies without tools or code". It leaves only the words of each answer, in the list and in everything read out as it arrives, at the end of a turn, and through system speech. The same choice is on the Reading tab of Preferences. Nothing is deleted: Ctrl+Shift+B still lists the code, Find still searches it, and copying an answer still includes it. Before, the closest choice left the code rows in the list and named each code block out loud.
- **Usage Limits and Spending:** Utilities, Usage and Spending is renamed, and every limit line now says how much is left as well as how much is used, like "Five-hour limit: 73% used, 27% left, resets Tue 05 Jan 14:00 (in 2 hours)". Press Ctrl+Shift+4 to check, F5 in the dialog to read again. No agent reports how many more prompts a percent is, so the percent left and the reset time are what there is to go by.

# BlindPilot 0.81.9

- **Computer use on Mac:** the app being used now comes to the front before a picture or a click. Before, the picture could show another app's window.
- **Network drives:** a folder on a drive that does not answer no longer freezes BlindPilot in New Session, at startup, in `/add-dir`, or when you open a past conversation. If a check in New Session takes more than a second, you hear "Checking the folder".
- **Command Code:** a message you send while a console command such as `/context` is running now waits in the queue and goes out when the command ends.

# BlindPilot 0.81.8

This release fixes problems found by reading the rest of BlindPilot's code.

- **Setup wizard:** if you stop a sign-in and choose another agent, the old sign-in no longer reports its result on the new one.
- **GitHub Copilot:** a turn is no longer reported as failed after an error that Copilot recovered from.
- **Claude Code:** some errors that had nothing to do with signing in told you to sign in. They now say what went wrong.
- **Computer use:** when a window is not responding, BlindPilot says so. Before, it said the window had disappeared.
- **API credits:** limits only accept real amounts. The warning about a key that would bill a subscription tab also works when you have moved Claude Code's folder.
- **BlindPilot remote:** very long reasoning no longer makes a reply too big to send.
- **Permission requests and memories:** accented letters are shown as letters, not codes.
- **Hermes install on Windows:** folders that are links to another place are recognised.

# BlindPilot 0.81.7

**FreeBuff works in your home folder.** If a tab was in your home folder, FreeBuff never answered. After two minutes you heard "FreeBuff stopped short of a prompt and printed nothing for 120 seconds". FreeBuff was asking which project folder to use, on a screen BlindPilot did not recognise. BlindPilot now opens the tab's folder for you.

# BlindPilot 0.81.6

**FreeBuff answers no longer stop in the middle of a sentence.** Sometimes the end of an answer was missing, although FreeBuff had written it. BlindPilot now gets the whole answer. Old conversations that were cut are complete when you open them again from Recent Conversations, if FreeBuff's log still has the text.

**Text in angle brackets is read.** Words like `<url>` or `<name>` in an answer were left out. Now you hear them.

**Chat.** The model you picked stays picked after you close Accounts. After you edit a profile, that profile stays selected.

**Also fixed:**

- When a Muse or muse.ai update fails, BlindPilot says so. Before, it said everything was up to date.
- Recent Conversations finds Codex and Claude Code conversations when you have moved their folders with `CODEX_HOME` or `CLAUDE_CONFIG_DIR`.
- Hermes in WSL is found even when WSL is slow to start.
- In System Speech, Test voice and then Close no longer keeps settings you did not save.
- BlindPilot remote keeps listening after an error in one request.

# BlindPilot 0.81.5

**An answer given without web search now says so in History.** When a model will not take web search tools, BlindPilot answers from the model alone and tells you at the time. That notice used to vanish once it had been spoken; now the reply carries an "Answered without web search" line in History, so when you read the answer back later you can still tell nothing was looked up. This came from a request in the Serrebi projects group.

# BlindPilot 0.81.4

This release fixes problems found by testing FreeBuff, Claude Code, Codex, Command Code and opencode from start to finish.

**Three fixes to know about first.**

- Command Code could run PowerShell commands without asking in Default, Accept Edits and Auto. It no longer can. Command Code changes files and runs commands only in Bypass permissions mode, and BlindPilot now says so when something is blocked.
- Claude Code could edit files in Plan mode, if you had approved a plan earlier and then chose Plan again.
- Checking your Codex limits could sign out a ChatGPT account you added in Chat. If yours stopped working, sign in to it again.

**opencode.** You hear the answer while it is being written. In Default and Accept Edits, opencode's permission requests now come to you; before, they were refused and the reply ended there. Files attached to a slash command are sent. Agents started by other agents can ask you things too. If a conversation no longer exists, BlindPilot says so and starts a new one.

**Command Code.** The slash command list is complete again. The first slash command in a folder no longer freezes the window. Errors are read once, retries say why, and an agent that stops with the reply is no longer shown as running.

**Codex.** Questions open a dialog on current models, agents are listed, and Accept Edits asks about commands instead of refusing them. Compact no longer waits for ever. The plugin list opens. Approving a file change shows the change.

**Claude Code.** Switching between your subscription and API credits takes effect at once. BlindPilot recognises session limits, so it can wait for the reset. You hear summaries of Claude's thinking.

**FreeBuff.** The model you choose is the one it uses. A message that ends with an @ mention is sent. Answers are no longer read twice. Usage shows your Freebucks, and Compact works.

**"The input line is too long" is gone** for Claude Code, Codex, Command Code and opencode on Windows.

# BlindPilot 0.81.3

**FreeBuff works on computers where it never got past starting.** BlindPilot said FreeBuff was still starting, then that it had dropped its session, although FreeBuff was ready. BlindPilot did not recognise how FreeBuff starts on some computers. Now your message is sent.

**FreeBuff's status line is no longer read as part of the answer.**

**BlindPilot tells you when FreeBuff uses a different model.** FreeBuff can replace the model you chose, for example when it no longer offers it. You now hear which model it used.

**Automatic updates install when BlindPilot starts.** If you chose to install updates automatically, BlindPilot checks as soon as it opens and installs the update once it is downloaded. An open conversation no longer delays it, and you can reopen it from Recent Conversations. A running task, an unsent message, a call or an open window still delays it until you finish.

# BlindPilot 0.81.2

**You stay in the conversation while you wait for a reply.** If you had queued a message or steered the task, BlindPilot sent it when the reply before it finished, and moved you from the conversation to the prompt. Now only a message you send yourself takes you to the prompt. This applies to muse.ai and every other agent.

**Picking an option keeps you in the conversation.** When you press Enter on an option in a muse.ai question, you stay on it, ready to read the reply.

**Other fixes for focus.** If something other than you moves focus out of the conversation while a task runs, BlindPilot takes you back to the conversation, not to the prompt. A Tab pressed right after you switch back to BlindPilot is no longer undone. Alt+E reaches Permission mode while a task runs; before, you were sent straight back to the prompt.

# BlindPilot 0.81.1

**Questions from muse.ai are no longer read as one long line.** When you reopened a muse.ai chat, a question and all its options were a single row. Now each option has its own row, in older questions too.

**You can answer a waiting question after reopening the chat.** Go to the option you want and press Enter to send it. Before, that worked only if BlindPilot was open when the question arrived.

# BlindPilot 0.81.0

**Shorter menus that fit what you are doing.** Related commands now sit together. Conversation has Prompt, Browse, Branch and Rewind, and Send and Export. The tools for Claude Code and Codex are in Utilities and appear only when that agent is in use. In Chat mode, the Model and Projects menus make way for a Chat menu.

**Recent Conversations opens on the list.** Press Ctrl+O, in Agent or Chat mode, and you hear how many conversations there are and the first one. Enter opens it. Tab goes to Search. In Agent mode, Search also looks at the folder, group and agent, and everything you can do to a conversation is in one Actions menu, on the Applications key too. Ctrl+Shift+H still opens Recent Conversations.

**Ctrl+S starts a new muse.ai side chat in its own tab.** Your first message creates it. Side Chat in This Folder used to open your main muse.ai chat again; now it opens a side chat.

**The main window has one order in both modes.** Tab goes through Mode, the tabs, the conversation, where you type, Send and its buttons, then the settings. In Chat mode, Model, Account and Profile now come last, and F6 moves between the main parts, as it does in Agent mode.

**Add to Prompt replaces the Attach and Slash buttons.** Press Alt+A for files, slash commands, saved prompts, prompt history, mentioning a file and queued messages. Agent mode's buttons have Alt letters now: Alt+S sends, Alt+T steers the task, Alt+K stops it, and Alt+E goes to Permission mode. Alt+D goes to Mode.

**Chat has fewer buttons.** Remove Selected and Clear All appear only when files are attached. The New Conversation button is gone; Ctrl+Shift+N does the same.

# BlindPilot 0.80.2

**Ctrl+Tab works everywhere in Chat mode.** From the message box or any other control, it changed the chat, but focus landed on nothing and nothing was said. Now you hear which chat you are in, and you are in its message box.

**Other fixes for moving between tabs.** With one tab open, Ctrl+Tab says so instead of doing nothing. In Agent mode, Shift+F6 no longer gets stuck in the prompt when the conversation is empty; it goes on to the tabs. On a Mac, Control+Tab now moves between tabs.

**An update that fails no longer leaves a broken BlindPilot, if you installed it with Setup.** Setup keeps the old version until the new one is in place, and puts it back if anything goes wrong. If the new version installs but will not start, the old one comes back too. When BlindPilot reopens after a failed update, it tells you why.

**Setup removes the previous version's files.** Each update used to leave old ones behind, which took up space and could be loaded by mistake. Your own files in the BlindPilot folder stay.

**Updates work on Windows computers with an ARM processor.** They were refused before.

**If your account may not change the BlindPilot folder, you are told before BlindPilot closes,** not after.

# BlindPilot 0.80.1

**If BlindPilot closes for an update and never comes back, install this version yourself.** Updates are put in place by the version you already have, so the fixes below start working with the update after this one. Download the file for your computer from this release: run the Setup file on Windows, or unpack the archive over your old copy elsewhere.

**BlindPilot opens again after an update.** On Windows it tries several ways to reopen, no longer depends on the folder it was started from, and if the new version will not start, puts the old one back and says why. If PowerShell is blocked on your computer, the installer now does the whole job itself. On Linux, the updated copy could fail to start with a missing library error; that is fixed.

**Linux updates in /opt and other protected folders work properly.** The files stay owned by root, BlindPilot reopens as you with your own settings, and your own files in the folder are kept. Before, 0.79.11 could reopen BlindPilot as root.

**Updates can install by themselves.** Tick "Install updates automatically from now on, without asking" in the update window. From then on BlindPilot downloads the update, installs it, reopens and says which version is open, with nothing to press. It waits for a running task, an unsent message, an open conversation or a call. Turn it off again in Preferences, on the General tab.

**Usage and Spending lists every agent's limits in one place.** Options, Usage and Spending, or Ctrl+Shift+4 (Cmd+Option+4 on a Mac). It asks every agent you have installed, without using any of your allowance, and shows what API credits have cost. Set Starting Balance takes the credit you have now and tells you about how much is left.

**Continuing a subscription conversation on API credits no longer counts what it cost before.** Its whole earlier cost was added to your API spending, which could use up your limit at once. You were never charged for it; only BlindPilot's own total was wrong. If yours is too high, choose Reset the total spent in API Credits.

**Console output you paste goes in as a code block.** Copy a command and its error from a terminal, press Ctrl+V in the prompt, and it is trimmed and marked as code. You hear that it was. Ordinary text pastes as it is.

**Do more from Express.** On a tab in the Ctrl+0 list, the Applications key opens a menu, Ctrl+Shift+L and Ctrl+Shift+B list the links and code blocks in its latest reply, and Delete closes it. You stay in Express. A tab that is working or needs you asks first.

**Preferences has tabs.** Reading, Agents, Sounds and General, instead of one long page. Ctrl+Tab moves between them, and Ctrl+1 to Ctrl+4 go straight to one. Every setting is still there.

**Send answers no longer sends a question you have not been to.** The first press names it and its answer and takes you there; press again to send. When you may pick several, you can now leave them all unchecked, which answers "None of these".

**On Linux, you can hear Muse in voice calls.** Calls took on the volume the system remembered for another program, `aplay`. If that had ever been turned down, Muse heard you but you could not hear Muse. Calls now have a volume of their own, named Muse call.

**C in the responses list copies only the response.** Your own message, the thinking and the tool steps are left out. Shift+C still copies one row, and Copy whole response in the row's menu still copies everything.

**BlindPilot now uses wxPython 4.4.0 on every system,** the newest version of the toolkit behind its windows. The Linux download had an older one.

**A message Codex refuses comes back to the prompt with its attachments,** so you can send it again.

# BlindPilot 0.79.11

**Linux installs in /opt, and other folders you cannot write to, update themselves.** Before, the updater refused and told you to unpack the new release there yourself. Now it asks for your password through the system authorisation prompt (pkexec) and installs as root: the download is checked against the release's SHA-256 first, and only that verified copy is put in place. Decline the prompt and nothing changes. BlindPilot reopens as you afterwards, not as root.

# BlindPilot 0.79.10

**On Linux, BlindPilot now speaks through Linda.** Its own voice (announcements and spoken responses) uses Linda's voice and rate, like everything else on the machine, and follows Linda's settings as they change. If Linda is unavailable, or reports that nothing could be heard, Speech Dispatcher speaks instead. A voice you pick in BlindPilot still uses Speech Dispatcher. One thing to know: on the laptop this was tested with, `linda say` currently fails to load its reloqC synthesizer (a Linda-side problem, reported with evidence), so until Linda is fixed the Speech Dispatcher fallback, which speaks with the same reloq voice at Linda's rate, is what you will hear.

**A voice call that goes wrong now leaves evidence.** The call engine's errors are kept in a muse-call.log file beside BlindPilot's log, and the log records how each call went (its states, how it ended, the engine's exit code), so a silent call can be diagnosed instead of guessed at. The call audio path itself was checked on the laptop and plays correctly.

# BlindPilot 0.79.8

**JAWS users hear live announcements again.** BlindPilot builds its screen-reader speaker on a background thread that never initialized COM, and the JAWS output is a COM object: it could not be created there, so it was silently left out, and JAWS users heard nothing while work was happening. NVDA was unaffected because its connection is a plain DLL. The background thread now initializes COM before speaking. This has not yet been heard with a real JAWS (the test machine has none); it is proven with the SAPI voice, the other COM output, which failed the same way and now works.

# BlindPilot 0.79.7

**Steering a muse.ai conversation works while it is working on the server.** Type your instruction and press Steer: it queues and goes out when the current work ends. Before, the instruction was dropped and you were told the run had already finished when it had not.

**The muse.ai approvals warning now says what actually failed, and only after it keeps failing.** One failed check is treated as a hiccup and retried quietly; three in a row raise the warning, with the exit code and error included.

# BlindPilot 0.79.6

**C in the responses list now copies the whole response.** It used to copy only the paragraph under the cursor. Shift+C copies just the row, as before but swapped.

# BlindPilot 0.79.5

**A voice call with Muse now fills the responses list while you talk.** Before, nothing appeared until Muse had finished speaking, and what you said came late or not at all.

- What you say appears as your own message when you stop speaking.
- What Muse says appears phrase by phrase while it speaks. Your position in the list does not move.
- Each thing you say starts a response of its own, so you can jump to it or copy its answer.
- The working sound does not play during a call, and the last answer is not read again after you hang up.
- If you interrupt Muse, its answer is not shown twice.
- A message you type during a call is sent after the current answer.
- If you reopen a muse.ai chat that is still waiting for an answer, your last message is no longer shown twice.

Keep the muse.ai main chat open in a tab during the call. The call appears there.

# BlindPilot 0.79.4

**On a voice call, only the conversation speaks, and the list now holds both sides of it.** Two speech paths slipped past the quiet that 0.79.2 put around a call: status announcements such as "Receiving response" were still spoken over the conversation, and the responses list was read out as it updated, including through the separate system voice that reads finished responses. While a call runs, all of that is silent now; it waits in the list and on the status line, and normal speech resumes when the call ends. The assistant's replies in the call, the greeting and the farewell speak as before.

What you say in a call also reaches the responses list now, as your own messages, in order, including the first thing you said; before, only the assistant's responses ever landed there. And an assistant response enters the list as it starts speaking and grows in place while the turn goes on, instead of appearing only once the speech has finished.

# BlindPilot 0.79.3

This release fixes bugs found by reading the parts of BlindPilot the last check had not reached.

**Agents**

- Antigravity answers finish right away instead of ten seconds late. If it cannot reopen an old conversation, BlindPilot tells you. Updating Antigravity works.
- Stop works while opencode 2 is still starting.
- In Codex, a command you run with an exclamation mark no longer stays in the prompt.

**Conversations**

- When a step's text changes, the list and the text view both show the new text.
- Commands the Agent Ran includes commands that are still running.
- Ctrl+Shift+N also clears the search filter.
- If one agent's history is damaged, you still see the conversations of all the others.
- What Agents Know no longer overwrites or deletes from a file that changed after you opened it.

**Linux with Linda**

- After you jump to another response, the arrow keys go on from there. Before, they went on from the row you left.
- A question from an agent opens on its choices, so you hear the question first.
- API Credits no longer freezes BlindPilot while the keyring asks for its password.
- Linda uses letters to search in lists, so H, C, 2 and the other single keys do not reach the responses list. Turn off First-letter navigation in Linda's keyboard settings, or choose Options, Responses as a read-only text field.

**Sessions and windows**

- Model and Effort opens for every Claude account. If your plan did not include Fable, it could fail without saying anything.
- If you cancel a GitHub clone, BlindPilot no longer treats the half-finished folder as complete.
- Worktrees work for big repositories, and use the model you picked.
- A model name you typed yourself stays when you refresh the model list.
- Escape in a muse.ai approval you opened from the list leaves it for later. Before, it denied it.
- Setup stays where you are if you press Back during sign-in.
- The desktop shortcut goes to your real Desktop folder, also when OneDrive has moved it.
- On a Mac, sign-in works when a folder name contains spaces. On Linux, sign-in opens in a terminal that Orca can read, such as MATE Terminal.
- In Chat, the model order you choose applies to every tab. BlindPilot asks before installing an update if a Chat tab is answering or has text you have not sent.

# BlindPilot 0.79.2

**A voice call is yours now: no dialogs over it, and no event chatter under it.** If a backend asks a question while you are on a call, BlindPilot no longer opens the question dialog on top of the call. The question is announced and put in the responses list with its options spelled out, and the backend is told it went unanswered, so nothing waits on a dialog you never saw; read it and answer in words after you hang up. While a call lasts, BlindPilot also stops reading out the event stream (notices, tool steps, results, thinking) over the conversation. Those lines still land in the list and on the status line. What Muse says to you, and the call's own announcements, still speak as before.

# BlindPilot 0.79.1

**muse.ai's activity lines are announcements now, not rows in the list.** While muse.ai worked, lines about what it was doing (a web search reporting how many results it found, a task starting, a command running) landed in the message list under the answer. They are spoken as announcements now and never become rows; the list holds messages only, and the status line still follows the work as it happens.

# BlindPilot 0.79.0

You can now call Muse. Press Ctrl+Shift+G in any tab, or choose Projects, Call Muse. The same key hangs up. BlindPilot tells you when it is calling, when Muse is connected, and why a call ended.

- The first call installs voice support for muse-cli. After that, calls start right away.
- Use headphones. Muse's own voice is kept out of your microphone, but your screen reader's is not.
- Voice Input is off during a call. Closing BlindPilot hangs up.

Fixed on the Mac: after you closed the backup window, Command+Q and Quit did nothing. The same happened after eight other windows, such as Import Conversation, Kept Transcripts and Usage.

This release also goes through the rest of BlindPilot.

**Speech and sounds**

- Stop, Shift+Escape, now silences the independent voice that reads responses. Before, it kept talking to the end.
- Test voice, voice replies and conversations set to "Speak here" use the voice, rate and volume you chose, even when the general switch is off.
- Your own Error sound is played, whether you picked a file or it comes with a sound pack. A new Message sent sound now works in all tabs.
- On Windows, sounds have to be WAV files. Other kinds could be chosen but were silent. If you had picked one, you now hear the normal sound instead.
- A damaged or password-protected sound pack says what is wrong.

**Agent tabs**

- After a turn failed, messages you queued later could wait forever. They are sent now.
- Removing a message from the queue removes the one you selected, even if the queue moved on while the window was open.
- Pasting from Excel or Word pastes the text instead of attaching a picture. This also applies to Chat.
- API credits count Opus 5.6 and Sonnet 5.6 at their own prices.
- Open config folder in Connected Tools opens the folder of the selected server, also on Mac and Linux.

**Chat**

- Compacting a conversation keeps your profile's instructions, and the summary from an earlier compacting.
- OpenAI answers that were cut off because they got too long say so.
- Saved Conversations shows all of them. It stopped at 500.
- If you changed a ChatGPT plan account into a custom server without entering a key, your ChatGPT sign-in was sent to that server as the key. This no longer happens. If you did that, disconnect BlindPilot in ChatGPT's settings and sign in again.

**Settings**

- If another program had the settings file locked when BlindPilot saved, all your other settings could be lost. The save now fails and tells you instead.

**BlindPilot remote**

- Redoing or editing a message from another computer no longer deletes what you were typing here.

# BlindPilot 0.78.18

When Muse asks you to choose and you type an answer instead of picking an option, the question and its options no longer stay at the bottom of the message list. They stay with the message that asked, which now says "You answered in your own words." This also works when you answered in the muse.ai app, and when you reopen the chat. Only a question that is still waiting for you sits at the bottom.

# BlindPilot 0.78.17

This release goes through everything in muse.ai, Hermes and opencode.

**muse.ai**

- The tab waits for the real answer. It used to finish as soon as Muse said something like "Let me look", and when a later answer quoted an earlier message, the tab could stay busy for up to an hour.
- New messages in an open chat are no longer hidden by an old question you never answered, and sending a message no longer asks those old questions again.
- Messages appear in the order Muse wrote them, and one that Muse was still writing when you opened the chat is no longer lost.
- When Muse sends a file or a picture, the list says so and gives its name. BlindPilot does not open it; it is in the muse.ai app.
- You can paste in long texts, up to about 60 KB. On Windows, anything over 32 KB failed. Longer ones are refused with a clear message.
- If the connection drops after your message arrived, BlindPilot keeps following the chat instead of saying the message was not taken, so you don't send it twice.
- A chat that can't be loaded says so, instead of opening as if it were empty.
- Run history for schedules shows your own local time in words.

**Hermes**

- A conversation you reopened and continued can be reopened again later. It also uses the model you picked.
- When Hermes finishes background work between your messages, its report is shown as that, and no longer taken for the answer to your next message.
- The conversation list leaves out sessions Hermes makes for its own use, names untitled conversations after their first message, and finds older conversations in a folder.

**opencode**

- Reopened conversations from opencode 2 show opencode's answers. Only your own messages were shown before.
- Bypass permissions mode no longer saves permanent permissions in opencode. Earlier versions did, and those stay saved for each project you used that way. If you want opencode to ask again there, remove them in opencode.

# BlindPilot 0.78.16

This release goes through everything in backup, restore and kept transcripts.

**Backups work even if you have never used Chat mode.** Back Up BlindPilot stopped with "Backup failed: no such table: accounts" for anyone who had only used the coding agents, because the Chat history it saves did not exist yet. The backup now goes through, with your settings and, if you choose, your kept transcripts. If it failed for you before, just run it again; there is nothing to clean up.

**Backups**

- Large backups can be restored. BlindPilot used to make them and then refuse to read them back. If you have one that was refused, it should restore now.
- A message that arrives while the backup runs no longer makes it fail.
- API keys you typed into an account's custom HTTP headers stay out of the backup, and so does text from chats you deleted. Backups made with earlier versions can contain both, so keep those private.
- Saving over an existing file asks first.

**Restoring**

- If anything goes wrong, your history and your settings are both put back.
- A backup that holds no settings leaves yours alone, and you can restore over a damaged history file.
- When you restore a backup from another computer, its accounts can no longer pick up an API key that belongs to a different service on this one. You enter the key for such an account again.
- Open Chat tabs start a new conversation after a restore, so your next message cannot land in the wrong one. A message you had not sent yet stays in the box.
- What the backup contains is now spoken as soon as it has been read, and you are told to restart BlindPilot to use the restored settings.

**Kept transcripts**

- When two tabs finished at the same moment, one of their copies could go missing from the list. It no longer does.
- Copies of Hermes and opencode histories could be damaged or miss the newest messages. New copies are complete.
- A conversation that only grows keeps its newest copy instead of one more after every answer.

# BlindPilot 0.78.14

**The newest muse.ai question now sits at the bottom of the list, and the list holds messages only.** When Muse asked a question with options and more messages arrived after it, the question and its options stayed above them, while the bottom of the list is where the newest message is read. The newest question and its options now move to the very bottom, in a live chat and in a reopened one; older questions stay with their messages, and a waiting question's options are still answered with Enter. Connection and progress lines (Connecting to muse.ai, Waiting for its reply, and the like) are announcements only now, not rows in the list. And a response's header row now begins with the response's own words instead of only its number, updating in place as the text arrives, so the newest message at the bottom is its actual text.

# BlindPilot 0.78.13

**muse.ai answers posted to an open chat arrive sooner.** When muse.ai posted an answer or follow-up work in a conversation you had open (for example, work started on your phone), it could take five to ten seconds to appear here after other devices already showed it. The open tab now checks for new work every three seconds, and once it notices, a finished answer is taken at once instead of after two more slow checks.

# BlindPilot 0.78.12

**muse.ai decisions in a reopened chat now read normally.** Reopening a muse.ai conversation showed a raw placeholder code wherever Muse had asked a question with options, because the history the chat was loaded from carried the code and not the choices. The chat is now loaded from the full history: a decision shows its question and its options, and one you answered on your phone or in the browser shows which option you picked.

# BlindPilot 0.78.11

**muse.ai questions with options are now answerable in BlindPilot.** When Muse asks you to choose, its message is followed in the list by one row per option. Press Enter on an option to send it as your reply, the same answer a tap sends in the muse.ai app. If you answered on your phone or in the browser instead, the option shows as answered here. Typing your own reply works as always and replaces the choice.

# BlindPilot 0.78.10

**muse.ai content shows up sooner.** BlindPilot used to read a working muse.ai chat every five seconds, and take a message only once two reads agreed on it, so an update could sit for ten seconds after muse.ai posted it, long after it showed in the browser. The chat is now read every two seconds, so updates land within a few seconds. Work muse.ai posts after its answer is noticed within ten seconds instead of thirty. Nothing about what is shown changes, only how soon it gets here.

# BlindPilot 0.78.9

**The message list opens at the latest message, and keeps your place after that.** In muse.ai and every other agent backend, moving into the responses list with the keyboard now puts you at the start of the latest message instead of the top of the list. That happens on your first visit, and again when a message has arrived since you left. Otherwise you come back to the row you were on. The Chat list follows the same rule with your latest sent message; in 0.78.8 it moved you there every time. Nothing moves you while you are in the list, including messages arriving or switching to another window and back.

# BlindPilot 0.78.8

**The message list starts where you left the conversation.** Tabbing or Shift+Tabbing into History now puts the cursor on your latest sent message, at the bottom of the exchange, instead of the top of the list. The list used to open on its first row, so getting back to the message you just sent meant arrowing down the whole conversation. In a group that shows none of your messages, such as Responses, the cursor lands on the last row, and opening a message to read it, or editing one, still brings you back to that same message.

# BlindPilot 0.78.7

**muse.ai answers land when they are ready.** A muse.ai turn now ends the moment its reply is complete, so the response appears in the list and the tab stops showing muse.ai as responding right away. The turn used to stay open until the whole chat went quiet, which could leave a finished answer out of the list for as long as the agent kept posting follow-up work. Anything muse.ai posts after its answer is still followed while the window is open.

# BlindPilot 0.78.6

**muse.ai.** Setting up muse.ai from the wizard now finishes the job on Windows and Linux. Installing muse-cli also installs the reader it uses to copy your sign-in out of Chrome, which used to be a manual Node.js step that left the sign-in failing in its terminal. The sign-in page now spells out what your browser needs first: in Chrome, sign in to muse.ai, turn on remote debugging at chrome://inspect/#remote-debugging, and leave the muse.ai tab in front; in Firefox there is nothing extra to set up. The sign-in terminal also stays open when the copy finishes, so you can read what it did, and run the command again in that same window if it asks for something first.

# BlindPilot 0.78.5

**Message lists keep their names.** Switching message groups with Left and Right no longer renames the responses list or the Chat history list. The group is still announced when you switch; the list itself keeps the name it has always had, so returning to the window with focus on the list sounds the same as it did before 0.76.0.

# BlindPilot 0.78.4

A bug-fix release, from an audit of the app and its own error logs.

**Chat.** Web search and page reading in Chat mode work again with providers that stream tool requests the standard way. The search words arrived after the tool's name and were lost, so the tool ran with nothing to look for. OpenRouter's own tools are no longer run a second time by BlindPilot, and what a model says before using a tool now stays in the conversation it is shown. Usage for an OpenRouter account now reports its balance.

**Responses list.** Pressing Home in an empty list no longer raises an error.

**Backups.** Kept transcripts are listed again after a restore, from new and older backups alike, and a restore adds to the transcripts already kept rather than replacing the list. Two transcripts with the same file name kept in the same second no longer overwrite each other. The BlindPilot remote sign-in is left out of backups, and restoring one leaves this computer signed in.

**BlindPilot remote.** A finished answer now appears on the other computer, which used to stay on "working". A message always goes to the conversation it was written for, even after another tab closes. A question you dismiss no longer reopens at once, a dropped connection no longer stops this computer listening, and turning Listen off no longer freezes the window. Files on queued messages with the same name are kept apart. In the remote window, new text leaves your reading position alone, the window can be reopened after Close, and Escape closes the devices and permission dialogs. An access level BlindPilot does not recognize is now refused.

# BlindPilot 0.78.2

**BlindPilot remote.** The remote-sessions feature has a name of its own now: the Brynify menu is the BlindPilot remote menu (still Alt+B), and its windows and messages call themselves BlindPilot remote. The account behind it is unchanged — a Brynify account, registered at account.brynify.me — and the windows still say so where they talk about the service itself.

**Registering and signing in work against a real account.** The first live test against account.brynify.me found that registering a computer always failed: the server wants the device's own id sent with the registration, and answers with the device nested where the app looked for a plain id, so the app reported a successful registration as one without an id and saved nothing. Sign-in had the mirror bug: it succeeded, then read the token back through a freshly rebuilt signed-out client and saved an empty one, so the next launch was signed out again. Both are fixed, and the remote conversation window opens properly now too — it used to crash partway through building itself on an invalid sizer flag and appear as a blank frame with its controls piled in the corner — and at its intended size rather than a default squeeze, as does the devices and sharing dialog, where the Register button now shows at full size. A message that fails to send to the other computer is put back in the message box for a retry instead of being lost, and forgetting your own device no longer leaves an empty stub device behind on the account.

# BlindPilot 0.78.1

**Brynify remote sessions.** The Brynify menu connects your computers: sign in, register this computer, and turn on Listen for requests, and your other signed-in computers (and the Android app, Menu, Remote conversations) can watch its conversations answer, send messages, stop responses, and answer questions and permission prompts. Sharing as View is watch-only. Open remote conversation drives another computer's BlindPilot from a window here, prompts included.

**More system voices.** The System Speech list now includes the 32-bit SAPI voices on Windows (marked 32-bit SAPI), spoken through a small helper process, and Prism voices on every platform (marked Prism: the backend), spoken through whichever screen reader or synthesizer is running. On macOS that gives System Speech a voice where there was none. Voices you already picked keep working.

# BlindPilot 0.77.0

**Antigravity over ACP.** Antigravity turns now run over the Agent Client Protocol instead of print mode, so permission questions arrive while the turn is running. Bypass mode allows for the session, accept-edits allows once, plan refuses, and the other modes ask you, with Allow, Allow always and Deny answers like other agent tools. Streamed answers, tool steps and subagents are reported as before. A conversation Antigravity no longer knows opens a fresh one instead of failing the turn.

# BlindPilot 0.76.1

**Faster message review.** Long messages now give a preview of up to 1,024 characters. Press Enter to read the whole message and Escape to return. Left and Right switch message groups in both lists. Streaming skips repeated work on old messages and on the hidden Chat transcript.

**Chat controls.** F2 renames and Ctrl+P pins a saved chat. Ctrl+Shift+F attaches files. You can also paste files or images and drop files onto the prompt. Alt+N focuses attachments and Delete removes the selection. Ctrl+Shift+C copies the latest reply. Ctrl+I reports chat information.

**Response speech and context.** In the History context menu, choose live speech, speech on completion or silence. Optional automatic compaction after 100 entries uses the saved account and may cost credits. The original stays in Recent Conversations. Ctrl+K compacts manually.

**Shutdown.** A worktree that finishes after the window closes no longer tries to open a session.

**Accounts.** Added built-in Groq, Mistral, xAI and Ollama Cloud accounts. Antigravity Session Status includes quota windows when the CLI reports them.

# BlindPilot 0.75.1

**Resuming after a usage limit.** BlindPilot recognizes more usage-limit errors. When your weekly allowance runs out but your five-hour allowance still has room, BlindPilot waits for the weekly reset.

**Banked Codex resets.** A model-specific limit alone can no longer trigger automatic spending. Turning off automatic continuation or reset spending during the usage check prevents a spend. BlindPilot reports the outcome once, including when a reset was already redeemed.

# BlindPilot 0.75.0

**Coding sessions can continue when credits run out.** BlindPilot tries another signed-in backend once in the same tab. It shares the request, its attachments, recent conversation excerpts and available partial work. The new provider may charge you. To opt out, clear **Switch to another signed-in backend when credits run out** in Preferences. Press Stop during the check to cancel.

**Long conversations on Windows.** Fixed an error wrapping text with emoji and other Unicode characters. Reading a row with a screen reader no longer copies the entire list. A resumed request leaves your draft and its attachments alone.

# BlindPilot 0.74.2

**The Microsoft Store copy works like the download.** The agents BlindPilot installs can now find their files, Codex can use a ChatGPT plan account, and Create Desktop Shortcut makes a shortcut that opens BlindPilot. Check for Updates opens the Store's updates page, because the Store updates that copy. Copies from the website are unchanged.

# BlindPilot 0.74.1

**Claude sign-in on Linux works without a code.** Choosing Sign In for Claude Code now opens Claude in a terminal window. Press Enter, then press 1 and Enter, then press 1 again. Your browser asks you to approve or deny the sign-in; approve it and the wizard moves on by itself once you are signed in, with no code to paste. Windows and macOS sign-in is unchanged.

# BlindPilot 0.74.0

**Find the conversations you want.** In Recent Conversations, Ctrl+Shift+V combines backend, type, group, Remote Control and visibility. Space checks an item. Tab to Count to hear how many match. Alt+X opens Export shown for just those results.

**Follow background replies.** Ctrl+0 opens Express. Alt+S filters tabs, including tabs with new replies. Alt+O sorts them. Ctrl+C copies the complete reply, Alt+Enter opens Properties and F5 refreshes. The list updates every five seconds while active.

**Claude can answer between turns.** Newly enabled Remote Control sessions on a subscription stay online for up to three hours after a successful reply. For a bridge saved by an older version, turn Remote Control off and on to allow this. Anyone signed in to your Claude account can interact with the tab while it is online. Set the hours to zero in Preferences to disconnect after each reply.

**Scheduled checks and watches.** BlindPilot can keep three subscription tabs open by default. Preferences changes that limit. Leave BlindPilot running and the computer awake. The Remote Control window takes precedence over a longer check. Use Ctrl+Shift+T to hear what is waiting. Ctrl+period on an idle waiting tab disconnects it and ends local checks.

# BlindPilot 0.73.2

**Linux fixes, found by listening with Orca.** On Linux, Orca now reads the whole text of BlindPilot's question boxes, not just "Question": the speech model download ask, voice confirmations and Computer Use approvals all speak in full. Announcements in quick succession no longer lose their second line, so "No conversation to continue in this folder" and "Opened alpha" are heard. The Voice Input and Computer Use dialogs open with the first control focused, so the first arrow key works. Show Projects Folder now says whether it opened the folder.

**Installers on Linux work again.** The packaged app handed its own bundled libraries to every program it started, so the system curl crashed and installs that download a program, such as Install Claude Code in Setup, reported success with nothing installed. Programs BlindPilot starts now get your system's libraries.

**Linux clicks stay in their window.** A Computer Use click by point now waits until the target window is in front, and is refused with a spoken reason when another window covers the point, instead of landing in BlindPilot's own window.

# BlindPilot 0.73.0

**Voice input on macOS and Linux.** Projects, Voice Input now works on all three systems. On the Mac it uses Apple's on-device speech recognition; macOS asks once for the microphone and for speech recognition. The Mac shortcut is Ctrl+Command+V (add Shift to keep listening), because Ctrl+Option is VoiceOver's key and VoiceOver never passes it on; double tap Control or Shift also works. On Linux BlindPilot uses Sherpa-onnx, which runs on your computer: the first time you turn voice input on, it asks before downloading a 57 MB English model. It records with pw-record, parec or arecord, and Ctrl+Alt+V comes from your desktop's global shortcuts setting, which asks you to confirm it.

**Computer Use can see and click.** The model can ask for a picture of the window it is driving and click a control by number or a point in that picture, with the left, right or middle button, once or twice. Every click names what it is for, stays inside the target window, and is refused when another window covers the point or the window changed size since the picture. Pictures go to Claude Code tabs; in Chat the model clicks by control number. This works on Windows, macOS and Linux; on the Mac, pictures need Screen Recording permission for BlindPilot.

**Computer Use starts on the Mac.** It never could: the permission check needed a package BlindPilot does not ship, so it always said Accessibility was missing. The stop key also registered Command+Shift+F12 on the Mac instead of Ctrl+Shift+F12. Both are fixed, and Ctrl+Shift+F12 now stops Computer Use on Windows, macOS and, through the desktop portal, Linux. Browse in the Computer Use dialog now opens Applications on the Mac and /usr/bin on Linux instead of a Windows folder.

**Honest gaps.** Tested live on a Mac with VoiceOver running: voice input heard a spoken question and Claude answered it; Ctrl+Command+V started listening; Computer Use took pictures, listed TextEdit's controls, typed into it and clicked by number and by point; Ctrl+Shift+F12 fired. On Linux the speech engine was tested under WSL with the model's sample recording, not a microphone, and the portal shortcuts and portal screenshots were tested with stand-ins, not on a real GNOME or KDE desktop. Linux clicks could not be tested under WSL. JAWS, Orca and NVDA have not been heard on the new parts. Please tell us what you hear.

# BlindPilot 0.72.0

**A Projects menu.** Open Project and New Project pick or create a folder inside your Projects folder and open a tab there. Continue Last Conversation resumes the newest conversation in the current folder, skipping hidden ones and ones that cannot be resumed. Show Projects Folder opens it in the file manager.

**Talk to BlindPilot (Windows).** Projects, Voice Input sets up dictation through the Windows speech engine, so audio stays on your computer. Listen once, listen continuously, or listen for "Hey BlindPilot". An optional global shortcut (double tap Control, double tap Shift, or Ctrl+Alt+V) starts listening from any app. Say "talk to" and a tab name to choose a tab, or "talk to the assistant". The Assistant is a separate tab for general questions; it always starts in Plan mode and never takes a project's permission setting. Spoken replies can be read with System Speech. Use headphones so a spoken reply cannot become a new prompt. Say "stop listening" to stop.

**Start Claude sessions from your phone.** Projects, Project Launcher runs Claude Code's Remote Control for folders you choose and confirm, so the Claude app on your phone can start sessions in them while BlindPilot is open. Each folder runs as its own process and stops with BlindPilot or when you remove it.

**Claude MCP servers.** Projects, Claude MCP Servers lists the servers in the running Claude Code session, with their tools and state. Enable, disable or reconnect one, and refresh the list. Sign-in and adding servers stay in Claude Code.

**Claude background tasks.** Ctrl+B asks Claude Code to move waiting commands and agents to the background. Conversation, Find and Browse, Background Tasks reads a task's output or stops just that task, and lists recent background work.

**Rewind before here.** On a Claude message, Conversation Copies, Rewind Before Here rewinds the conversation, puts back the files Claude edited, or does both. Putting files back asks first and only runs when the saved history still matches.

**Computer Use can drive desktop apps for Claude.** Claude Code tabs can now use Computer Use too. You can open an app or find a window by title, approve each action, or rehearse, where the model reads controls and only describes what it would change. On Windows the stop key works again.

**Faster reading of answers.** In the answers list, H moves to the next message, 2 to the next reply or thought, 3 to your next message, 4 to the next tool or system message, I to the next list item and L to the next list. Add Shift to go back. K chooses a link in the selected response. List items are now their own rows.

**Tool detail.** Options, Tool detail shows tools and results, one line per tool, or replies only. Hidden rows are still found by Find.

**Honest gaps.** Voice input was tested with synthetic speech and Windows hotkey events, not a live microphone. Project Launcher was not tested with a live phone session. Rewind was not tested against a live Claude checkpoint, and Computer Use for Claude was not tested in a live model turn. NVDA read the new dialogs, navigation keys, rewind choices, MCP list, task output and Computer Use dialog in testing; JAWS and VoiceOver have not been heard. Please tell us what you hear.

# BlindPilot 0.71.0

**Codex can write in more than one folder.** Type `/add-dir` and a folder in a Codex tab, and Codex may also write there from your next message, beside the tab's own folder. Typing `/add-dir` alone lists the folders you added. It works whenever Codex's sandbox lets it write, so not in Plan mode or under a named permission profile. Command Code's `/add-dir` works as before.

**Venice AI in Chat.** Venice AI is a built-in Chat provider. Choose it under Chat, Accounts and enter your Venice API key; there is no address to type.

**VoiceOver can read the status bar.** On the Mac, wx draws the status bar itself, so VoiceOver could not find it. It now holds a text VoiceOver reads at the bottom of the window (VO+End). F6 still speaks it on every platform.

**Honest gaps.** The status bar change has not yet been heard with VoiceOver, and `/add-dir` for Codex and Venice AI were tested with stand-ins, not a live Codex turn or a Venice key. Please tell us what you hear.

# BlindPilot 0.70.0

**opencode works again, and it is opencode 2.** opencode replaced version 1 with version 2 and stopped shipping version 1, and the two do not share a database or a server language, so an opencode that had been upgraded showed BlindPilot an empty provider list. BlindPilot now speaks opencode 2, tested against a real opencode 2.5.1 server: providers and models, sign-in, sessions, streaming replies, tools, permissions, questions, slash commands, Stop, steering, compaction, plan mode, subagents, and your session history. Version 1 support is removed, because upstream superseded it. (GitHub #158, Forgejo #26.)

**What to do.** If BlindPilot installed opencode for you, use BlindPilot's Install or Update for opencode: it removes the old package and installs opencode 2 in its place. If you installed opencode yourself and it is still version 1, run `opencode upgrade --major`. BlindPilot says this in words when it finds version 1, instead of showing an empty list. Sign-in is now `opencode auth login`, which is the command version 2 has.

**Your database is backed up first.** opencode 2 upgrades your existing opencode database in place, keeping your sessions. Before BlindPilot first starts opencode 2 against a version 1 database, it copies that database beside itself (opencode.db.pre-v2-backup) and never overwrites an earlier backup. If the database cannot be read, BlindPilot refuses to start opencode against it and changes nothing. History still reads older conversations.

**Honest gaps.** The opencode 2 path was tested live with the free models that need no sign-in, and sign-in was tested with a fake key, so a real provider sign-in, a real version 1 database migration, and a Windows run still want a real user. The new messages have not yet been heard with NVDA, JAWS or VoiceOver. Please tell us what you hear.

# BlindPilot 0.69.2

This release carries the 0.69.1 changes below. 0.69.1 was never published because two tests failed on the macOS build machine; only those tests changed.

# BlindPilot 0.69.1

**System Speech opens again.** Options, System Speech did nothing on any platform: its rate and volume sliders were built with the wrong arguments. It opens now, with both sliders named.

**Open Sessions opens.** Conversation, Find and Browse, Open Sessions crashed before it showed. It now lists your open tabs and has a Close button.

**Clear all Chat conversations.** Chat, Recent conversations has Clear All (Alt+A). It asks first, then deletes every saved chat and its messages. A chat still open in a tab carries on as a new conversation with your next message.

**Linux keeps chats with your settings.** Chats, kept transcripts and backups now live in ~/.config/blindpilot beside config.json. The first launch moves them from ~/.config/BlindPilot, without overwriting anything.

**Linux screen readers hear more.** Tested with Linda. Lists say their label, and lists in choice dialogs say the question they answer. Read-only texts such as Keyboard Shortcuts and Session Status, and sliders, say their names. The Mode, Effort and note-place pickers are one Tab stop each. Tab no longer stops on an empty panel under the tab strip. The Chat Model box is labelled. Preferences opens on Narration.

**No repeated Alt letters.** Every menu now has its own letter for each item, and so do Express, Remote Hermes, Back Up, Import and the custom cue sounds dialog. In Express, Alt+R replies to the selected tab.

**Smaller fixes.** Usage Report puts focus on its result, says when no API key is saved, and says when the key is rejected without reading out a web address. Sound Pack starts on Built-in instead of a blank box. When a ChatGPT plan token does not arrive, BlindPilot says the keyring may be locked instead of reading out a command line.

# BlindPilot 0.69.0

**Express: every tab in one list (Ctrl+0).** Press Ctrl+0 to hear all your Agent tabs at once: each tab's name, its backend, whether it needs you, is working or is idle, and its newest line. A summary line at the top says how many need you and how many are working. Enter switches to a tab. Shift+Enter reads its whole latest reply. R replies to it from a box named for that tab, without opening it: Ctrl+Enter sends, Enter starts a new line, and slash commands work there as they do in the tab's own Prompt. Press Ctrl+0 again to go back to exactly where you were, with your draft and caret as you left them.

**About models.** In the Model and Effort dialog (Ctrl+Shift+E) and in New Session, About models lists every model your backend offers: what each is for, which version it is (for example "Opus (currently Opus 5.5)"), the effort levels it takes and, on API credits, its price. Use selected model chooses one. Refresh model list asks the backend again and sends nothing. Claude's older versions are listed too and can be chosen. Effort now offers only the levels the chosen model takes where the backend reports them per model, and the dialog says changing model keeps your effort level, or the backend default applies where the new model does not take it. The dialogs are labelled "Model for <tab>:" and mark the current choice "(now)".

**Answers take more than one line.** In your own answer to a question, in a reason for Deny, and in a plan's note, Enter starts a new line and Ctrl+Enter sends, as in the Prompt. A secret answer still sends on Enter. When nothing is waiting, BlindPilot now says where to type your reply instead of a bare "nothing pending".

**Replies read clean.** A completed reply is announced without markdown marks: a code block is spoken as "Code block, Python, 3 lines", list items read as sentences, and a leading heading ends with a full stop so it does not run into the text.

**Connected Tools, when there are none.** The connected-tools dialog now says there are no tools set up, where Claude Code, Codex and Copilot tools come from, and how to add one. Refresh reads the config files again without reopening, and keeps you on the same tool when its place in the list changes.

**A turn Windows ended says so.** When Windows restarts or signs out, a turn it closes is reported in words instead of a bare exit code.

# BlindPilot 0.68.3

**Send is the first Tab stop after the Agent prompt.** From Prompt, press Tab to reach Send. Attach and Slash come next, followed by Steer and Stop when available, then Permission mode. Ctrl+Enter still sends directly from the prompt. Thanks to István Tábor for the suggestion.

# BlindPilot 0.68.2

**Codex reports the full tool error.** When a browser, computer-use, or other MCP tool returns an error message, BlindPilot includes it in the conversation. This helps you tell a browser connection error from an error inside the tool.

**Brave on Linux.** The README explains how to connect Codex to Brave through Playwright MCP. It uses a separate browser profile. The Windows Computer Use and Brave browser connection continue to use the OpenAI tools.

# BlindPilot 0.68.1

**The send-time focus fix, released.** 0.68.0 was never published, so its changes below reach you in this version: focus stays on the prompt after sending, a finished turn returns focus there, and Ctrl+Enter sends from anywhere on the bottom row.

**Tab works along the bottom row during a turn.** Tab and Shift+Tab move through Attach, Slash, Send, Steer, Stop, and Permission mode while a turn runs, so Stop can be reached from the keyboard.

**The focus log says what moved focus.** With "Record focus changes in the log" on in Preferences, every focus change says whether BlindPilot moved it or Windows did, and every Tab and Enter key is noted. It still never records what you typed. Thanks to István Tábor for the detailed logs.

# BlindPilot 0.68.0

**Focus stays on the prompt while a turn runs.** After sending, focus slid away from the prompt by itself -- through Attach, Slash, Send, and Permission mode, one step a second, with no keys pressed -- and Ctrl+Enter in the prompt landed on Attach instead of sending, so a second Ctrl+Enter opened the Attach menu. The prompt was never disabled by the app, but nothing held focus there either, so whatever moved it won. Now a move onto the bottom row during a run, with no Tab and no click behind it, goes straight back to the prompt. Sending puts focus on the prompt, and a finished turn returns it there. Ctrl+Enter sends from anywhere on the bottom row, so it can no longer open Attach by accident.

**The prompt stays editable during a turn.** Type or edit the next message while Claude is working; focus stays where you are typing.

# BlindPilot 0.67.0

In a Codex session, find MCP Servers, Plugins, Apps, Hooks, Import, Undo, and Approve a Denied Step under Conversation, Find and Browse, Codex Tools. `/plan` switches to Codex Plan mode and asks you what to do when Codex proposes a plan. Undo works on Codex conversations that use paginated history and leaves file changes in place. The Slash Command picker lists new commands for managing conversations, permissions, configuration, skills, memories, and usage.

Prompt History and Mention a File are under Conversation, Find and Browse for every Agent backend. Both insert text into the draft for you to edit before sending.

# BlindPilot 0.66.0

**Ctrl+Tab goes to the prompt again.** Moving to another tab left focus on a bare panel in the tab strip, and the session was not announced. Shift+Escape now stops the running task too, for when a screen reader add-on uses Ctrl+. itself.

**Codex goals, reviews, side chats, speed, skills and background terminals.** In a Codex session, `/goal` gives Codex an objective it keeps working on until it is done, `/review` reviews your changes, `/side` asks in a copy of the conversation while the original goes on, `/fast` turns the faster speed on or off, and `/ps` and `/stop` handle background terminals. Codex skills are in Slash Command (Ctrl+/) as `$name`. Set Codex Goal and Review Changes with Codex are under Conversation, Find and Browse. `/diff`, `/copy`, `/export`, `/mcp`, `/permissions`, `/plan`, `/rename`, `/fork`, `/init` and `/recap` work too. Connected Tools lists Codex's MCP servers, and Session Status says how many tokens the account has used. In a Codex session, Stop Background Task lists those terminals.

**Credit balance in Session Status.** Type `/status`, or use Model, Session Status, to hear your credit balance beside your usage limits. It is read for Claude Code, Codex, FreeBuff, Command Code, GitHub Copilot CLI, Antigravity CLI, and the provider Hermes is set to use, when that account reports one. opencode, Muse Code, muse.ai, and Gemini CLI do not give other apps a balance, so the report says so, with the page to check where there is one.

# BlindPilot 0.65.2

**Tab from Responses to Prompt.** In Agent mode, press Tab once from either transcript view to return to Prompt. The next stops are Attach, Slash, and Send. When focus logging is enabled, both transcript views appear in the log as Responses. Thanks to István Tábor for the report.

# BlindPilot 0.65.1

**Focus after switching back, and after waking from sleep.** Switching back to BlindPilot could still land on the Attach button under JAWS, sometimes and not others, and after the computer woke from sleep. The focus restore now checks repeatedly for about a second instead of once, so a late screen-reader focus pass no longer wins by arriving after the check. Waking from sleep re-runs the restore too, with a longer check, because a Modern Standby wake does not always deliver a fresh activation event.

**Focus logging.** Preferences has a new "Record focus changes in the log (for troubleshooting focus problems)" setting, off by default. Turn it on, reproduce the problem, and send the log — on Windows it is %LOCALAPPDATA%\BlindPilot\Logs\blindpilot.log. It records which control focus was on at each switch, sleep, and restore, and never records what you typed or what the assistant said.

# BlindPilot 0.65.0

**Claude Fable and usage credits.** Fable appears in the model list on verified Max and Ultra subscriptions and on tabs set to charge an Anthropic API key. When Claude Code reports that Fable has started using subscription usage credits, BlindPilot stops the turn. The request that crossed the limit may have been charged. Once BlindPilot knows credits are in use, each manual Send asks for approval for that turn. The latest reported weekly Fable allowance is available in Session Status.

**Enter in Claude requests and plans.** While focus is in the read-only request, Enter chooses Deny. While focus is in the plan text, Enter chooses Keep Planning. Use Tab to reach the approval buttons.

**Build details.** About and the bug report preview show the source commit and build date in packaged releases.

# BlindPilot 0.64.6

BlindPilot remembers the last focused control before Windows can clear focus during a window switch. This addresses a case where Alt+Tab back to BlindPilot could land on Attach even though you left the cursor in the Agent prompt.

The prompt restore was checked with NVDA on Windows. Confirmation with JAWS 2027 is pending in [issue #157](https://github.com/serrebidev/BlindPilot/issues/157).

# BlindPilot 0.64.5

This release updates how BlindPilot restores keyboard focus when you switch back to its window. With JAWS, Alt+Tab could land on Attach even when you left the cursor in the Agent prompt.

BlindPilot now restores the last focused control after the window finishes activating and checks focus again after a short delay. If there is no control to restore, focus goes to the Agent prompt or the Chat message field, depending on your mode.

# BlindPilot 0.64.4

This release fixes GitHub Copilot CLI on Windows. Sending a message to a Copilot tab could fail straight away with "BlindPilot stopped reading GitHub Copilot CLI: The path cannot be traversed because it contains an untrusted mount point".

## GitHub Copilot CLI

**Copilot tabs work again.** To find Copilot, BlindPilot looks through every folder on your PATH. The ChatGPT app adds a folder of its own there that Windows does not let other programs look inside, and BlindPilot treated that refusal as a failure of the whole turn. A folder it cannot look in is now simply skipped, so the search goes on to the Copilot you installed.

**The right Copilot file is started.** npm installs Copilot as two files side by side: a Windows launcher, copilot.cmd, and a script for other systems called just copilot, which Windows cannot run. BlindPilot could pick the second one and fail to start Copilot. It now always picks the Windows launcher. The same applies to every backend found this way.

# BlindPilot 0.64.1

This release fixes updating on Windows. Choosing Restart now after an update closed BlindPilot, and nothing came back.

## Updates

**BlindPilot comes back after an update.** The update itself was installed every time. The copy it restarted then closed about a second later, before its window appeared. BlindPilot keeps a record of native crashes, and on Windows that recorder also wakes up for small errors that are handled and harmless, such as the ones a screen reader's helper raises while it talks to the application. Each time, it wrote out what every part of BlindPilot was doing, including parts still busy starting up, and reading those mid-change crashed the program. Starting fresh after an update is exactly when the most is starting up, so that is when it hit. The recorder now writes out only the part that actually failed, which is safe.

**0.64.0 no longer offers itself again.** Version 0.64.0 went out still calling itself 0.63.0 inside, so once installed it kept offering the same update. 0.64.1 has the right number, and a release can no longer be built when its number and its tag disagree.

If BlindPilot did not come back after updating, open it from the Start menu as usual. The next update installs 0.64.1 and restarts properly.

# BlindPilot 0.64.0

This release makes usage limits something you can act on without leaving BlindPilot: banked Codex resets can be read and spent in the app, and a turn a usage limit stops is held and sent again when the limit is back.

## Codex

**Banked usage resets.** Some ChatGPT accounts hold banked, one-time usage resets OpenAI granted them. Session Status now names how many your account holds, with when each was granted and when it expires, and `/usage reset` reads those aloud and asks before spending one. Reset history lives on the web at chatgpt.com/settings/usage. Claude Code has no manual reset of any kind, so nothing is offered for it.

## Claude Code and Codex

**Auto-continue at a usage limit.** When a usage limit stops a turn, BlindPilot holds that turn and sends it again once the limit resets, instead of leaving you to re-send it by hand five hours later. This is on by default; Preferences, "Auto-continue a turn stopped by a usage limit when the limit resets", turns it off. Pressing Stop, starting a new conversation, or sending a different message cancels the hold.

**Let the assistant spend a banked reset.** Preferences also has "Let the assistant spend a banked Codex usage reset when a limit stops the turn". It is off, because a banked reset is spent once; turn it on and BlindPilot may spend one itself, only when an allowance sits below ten percent remaining, the same gate the ChatGPT app uses.

# BlindPilot 0.63.0

This release lets Codex use your web browser, and brings BlindPilot up to date with what The Chat Place has added since 0.6.3.

## Codex

**Codex can use your web browser.** Asking Codex to do something in your browser used to get "browser use is disabled", although computer use worked. Codex checks with the ChatGPT app before it touches a browser, and only the ChatGPT app answered that check. BlindPilot now answers it itself, so Codex tabs can use your browser through the ChatGPT browser extension: open pages, read them, click and type, in the browser and profile you are already signed in with. You need the ChatGPT app installed, which provides Codex's computer use plugin, and the ChatGPT browser extension in your browser. Preferences, "Let Codex use your web browser", turns it off, and that takes effect from Codex's next browser step. Windows only for now.

## Claude Code

**Suggested messages.** After a reply, Claude can suggest what you might send next. Turn it on with Preferences, "Suggest what to send next after each Claude reply"; it is off at first, because each suggestion uses a little of your plan. The suggestion is put in your empty message box, selected, and you hear "Suggested message in the message box". Type to replace it, or press Enter to send it as it is. Your own text is never replaced, and not every reply has a suggestion. It is not used on API credits.

**Run as an agent.** Model and Effort (Ctrl+Shift+E) in a Claude Code tab now has "Run as agent": the tab can run as one of the agents Claude Code knows for its folder, such as Explore, Plan or your own, with that agent's instructions and tools. The list names each agent, and an agent that always uses its own model says so. The Agent description box under it (Alt+P) holds the chosen agent's whole description, to read line by line, and changes as you choose another agent. A change takes effect from the tab's next message.

**Approve, don't start.** Claude's plan dialog has a new button, "Approve, don't start" (Alt+D). It tells Claude the plan is right but not to build it yet, and the tab stays in plan mode. Anything typed in the box goes with it. Keep planning is still the default button, so Enter never approves anything.

**The weekly Fable limit, by Claude Code's name.** Usage and limit warnings now name the window only Fable turns report "Weekly Fable limit", and the usage credits a plan can spend past its limits "Usage credit limit", as Claude Code does.

## Mac

**Command+C copies from the formatted view.** Copying from a response opened in the formatted view did nothing on a Mac: the page's security policy refused the script wx uses to copy. The viewer now allows only that; scripts in an answer are still never run, and exported pages are unchanged.

**Number boxes are named for VoiceOver.** On a Mac a number box is a text box and a stepper, and Tab stops on each. The stepper was read as just "stepper"; both parts now carry the box's name, in Preferences, Remote Hermes and agent hand-offs.

# BlindPilot 0.62.0

This release finishes API credits from The Chat Place: Codex tabs can now be charged to an OpenAI API key, and both Claude Code and Codex get a spending limit for each message.

**Codex on API credits.** A Codex tab can now be charged to an OpenAI API key instead of your ChatGPT plan. Open Conversation, Find and Browse, API Credits in a Codex tab, add your key, and choose "Charge this tab to API credits". The key is kept in this computer's credential store and goes only to api.openai.com. Codex runs a separate copy of itself for API credits, so your ChatGPT sign-in and your other Codex tabs are not touched. It takes effect from the tab's next message.

**What a Codex reply cost.** Codex reports the tokens it used, not dollars, so each reply ends with an estimate from OpenAI's prices, for example "Cost: an estimated 3 cents". If BlindPilot does not know a model's price, it says the tokens instead, for example "Cost: unknown, 12,400 tokens", and counts the whole per-message limit against your overall limit, so unpriced messages still run it down.

**A limit for each message.** Claude Code and Codex on API credits now stop a reply partway once it reaches the per-message limit, $2 to start. You hear "Stopped at the $2.00 per-message limit for API credits", then what the message cost, and you can send another message straight away. A message can go a little over, by the cost of one request to the AI. Change the limit in API Credits.

**Claude and Codex are counted separately.** Each has its own key, its own per-message and overall limits, and its own total. What you had already spent on Claude is kept. A Claude reply you stopped with Stop is now counted too; before, its cost was left out of the total.

As before, every figure is BlindPilot's own count on this computer. The Claude Console and the OpenAI dashboard show what you are actually billed.

# BlindPilot 0.61.1

**Focus comes back with you.** Switching away from the BlindPilot window and back (for example with Alt+Tab) could leave keyboard focus on the Attach button instead of where you left it, so every message started with a hunt for the prompt field. The window now remembers which control had focus when you left it and puts focus back there when you return; if there is nothing to restore, focus starts in the prompt. Reported by István Tábor — thank you.

# BlindPilot 0.61.0

This release brings BlindPilot up to date with The Chat Place 0.6.3, ships a Linux download again, and makes Command Code's quick tasks use a stealth model when one is offered.

## Linux

**BlindPilot is released for Linux again.** Every release now has `BlindPilot-Linux-x64.tar.gz` beside the Windows and Mac downloads. All three are built on GitHub's runners and published on Forgejo. Unpack it in a folder you own and run `BlindPilot/BlindPilot`. Help, Check for Updates installs new versions in place: it waits for BlindPilot to close, swaps in the new folder, and puts the old one back if anything goes wrong. The Linux build needs GTK 3 and AT-SPI from your distribution, which most desktops already have. Linux was withdrawn earlier because the test suite failed under the distribution's older wxPython. The build now uses wxPython 4.3, where the suite passes.

## Claude Code

**Claude in Chrome.** Claude can now use Chrome or Edge in Claude Code tabs: open pages, read them, fill in forms and click. You need the Claude in Chrome extension, signed in to the same claude.ai account as Claude Code. Each website asks your permission first. Preferences, "Let Claude use Chrome", turns it off. A change takes effect from each tab's next message.

**API credits.** A Claude Code tab can now be charged to an Anthropic API key instead of your Claude subscription. To set it up, open Conversation, Find and Browse, API Credits, add your key, and choose "Charge this tab to API credits". The key is kept in this computer's credential store. BlindPilot removes any redirect from Claude Code's environment, so the key goes only to Anthropic.

Before the tab's first message on API credits, BlindPilot asks "Send on API credits?". After you send, you hear "Sent on API credits", and each reply ends with what it cost, for example "Cost: 6 cents". The cost is what Claude Code reports for that reply.

An overall limit, $20 to start, stops sending once it is spent. Your message stays in the box. Raise the limit or reset the total in the same dialog. The totals are BlindPilot's own count on this computer, and the Claude Console shows what you are actually billed. Claude in Chrome is off on API credits, because Claude Code turns it off when it runs with a key.

**A warning when your subscription would be billed to a key.** If an API key in your environment, or an apiKeyHelper or key in a Claude Code settings file, would make Claude Code charge a subscription tab to that key, BlindPilot now tells you once per tab before the first message. A `claude setup-token` sign-in belongs to your subscription and does not trigger it.

## Codex

**Long messages go through.** Codex takes at most 32,000 characters in a message, so a longer one, such as a pasted build log, used to fail. BlindPilot now saves it to a temporary file and asks Codex to read the file. You hear that it was given to Codex as a file, and the file is deleted when the turn ends.

## Links

**Open files named in a reply.** The Links list (Ctrl+Shift+L) now finds files on this computer as well as web addresses. That includes links to files, file paths in code, and a code block that holds just a path. Relative paths are taken from the tab's folder. A file gets Open, which opens it in its usual app, and Open Containing Folder. Programs, scripts and shortcuts only offer the folder and Copy, so a reply can never start a program with one key. A file that isn't there is Copy only. Each row says which of these applies, and the file is checked again just before it opens.

## Command Code

**Quick tasks use a stealth model first.** Command Code retired the free Inkling 2 Small model. The quick tier no longer depends on one free model's name. It takes the first stealth model the installed Command Code offers. If there is none, it takes a free one, and only then the paid shortlist. Stealth models are previews whose providers may train on what you send.

# BlindPilot 0.60.0

This release brings over the features FastChat added since BlindPilot last caught up with it. Chat conversations on any account can now search the web and read pages, OpenAI accounts can take attachments and show the model's thinking, and Linux gets computer use and a voice of its own. Half of the work was done by muse.ai, the other half by Claude.

## Chat

**Every account can search the web.** Until now, only OpenRouter and ChatGPT plan accounts could look anything up, because their providers run search themselves. Every other account, such as OpenAI with an API key, Claude, Gemini, DeepSeek, Ollama or a custom endpoint, now gets three tools that BlindPilot runs itself: a web search through DuckDuckGo, which needs no key; reading one public web page as text; and checking the date and time on this computer. They only read, so nothing stops to ask permission. The model decides when to use them, and you hear "Searching the web", "Reading a web page" or "Checking the date and time" when it does. They are on by default. To turn them off for a conversation, clear "Web tools" in its profile. A model that cannot take tools at all, which includes many local Ollama models, still answers without them. BlindPilot tells you it answered without web search instead of failing the message.

**OpenAI accounts take attachments.** An OpenAI account uses OpenAI's Responses API, and until now that refused every attached file and asked you to switch the account to Chat Completions. Pictures, PDFs, text and other files now go through on the Responses API too.

**OpenAI shows the model's thinking.** A reasoning model's thinking summary now arrives as thinking, the same as on a ChatGPT plan, and the profile's thinking effort is sent. Models that take no thinking settings, like gpt-4o, and organizations OpenAI has not verified for summaries are retried once without them. BlindPilot then remembers that for the rest of the session, so later messages do not pay for a refused request.

**Tools work on every protocol.** Before this release, only the Chat Completions protocol could run a tool and carry on with the answer. Claude's Messages protocol and OpenAI's Responses protocol now can too. Gemini and OpenCode Go accounts were quietly losing their tools on the way to the provider; they keep them now.

**Computer use no longer fails on its first action.** Computer use passed its action runner in a form the providers could not call, so the first press or typed text ended the turn with an error. This is fixed.

**Attachments in any encoding.** A text file saved in UTF-16, with a byte order mark, or in the older Windows encoding used to reach the model as garbled characters. It now arrives as readable text. A file that is not text at all, sent to a Claude account, used to arrive as a page of nonsense characters. Now it goes as base64 if it is 100 KB or less. A larger one is named, and the model is told it was too large to include.

**Import VoLlama conversations.** History, Import now reads VoLlama JSON saves, as well as Basilisk conversations and BlindPilot's own exports. A save without a system message keeps your default system prompt. A JSON file that is not a VoLlama save is refused, and nothing is created.

## Linux

**Computer use on Linux.** A Chat conversation can now operate another app on Linux, as it already could on Windows and the Mac. It works through the app's accessibility tree, the same tree Orca reads, and never by screen position. BlindPilot asks before each action, because Linux has no global stop key yet. It was tested by filling in and confirming a real dialog.

**A voice of its own on Linux.** Sound and speech settings can now use Speech Dispatcher voices directly on Linux, with their own voice, rate and volume, separate from Orca's. Voices are listed by name, speech module and language, with your own language first. BlindPilot's sentences wait their turn instead of cutting each other off, and Orca does not interrupt them. Stopping speech stops only BlindPilot's voice. This needs the python3-speechd package. Without it, there are no voices and nothing breaks.

## Fixed in testing

The release checks failed to find the macOS test run after the move to GitHub's newer macOS runner image, because that image is named after its Xcode version. They now recognise it.

# BlindPilot 0.59.6

This release fixes Hermes for people who install it fresh, makes Hermes messages work again, and makes muse.ai quicker and easier to read. Every Hermes and muse.ai dialog was tested against real accounts before release.

## Hermes

**Hermes is found after a fresh install.** On Windows, a new install from the Hermes docs made BlindPilot say Hermes was not installed. Hermes now builds its Python environment in a different place, under `%LOCALAPPDATA%\hermes\installs`, and BlindPilot only looked in the old one. BlindPilot also assumed Hermes lived in `.hermes` in your user folder, but its real home on Windows is `%LOCALAPPDATA%\hermes`. Both are fixed. If you set Hermes up before this change, BlindPilot now uses Hermes' current environment rather than the old copy left behind.

**Hermes messages work again.** Every message failed with "submission_id: Extra inputs are not permitted" when no Hermes gateway was already running. The always-on Hermes gateway needs that identifier, but the private gateway BlindPilot starts on its own refuses it. BlindPilot now sends it, and resends without it when Hermes says that is the problem.

**Recent Conversations keeps your Hermes chats.** Right after BlindPilot had talked to Hermes, Recent Conversations could show no Hermes conversations at all. Hermes' history file is unreadable for a moment as its gateway closes, and BlindPilot gave up instead of trying again. It now waits briefly and reads it again.

**The Model dialog starts on the model you actually use.** It used to preselect the first model on the list (for Anthropic that was Fable 5.2) instead of the one in your Hermes settings.

**The slash command list comes from Hermes.** BlindPilot's own copy had fallen behind. It still offered five commands Hermes no longer has, and it was missing 78, including /model, /new, /resume, /compact and /status. The picker now asks your Hermes for its list, and falls back to the built-in one when Hermes cannot be asked.

## muse.ai

**Faster.** Switching to muse.ai's main chat now takes about 3 seconds instead of 6 to 12, and Recent Conversations lists muse.ai chats in about 1 second instead of 3 to 5. BlindPilot asks for the main chat's id once per session instead of every time. The rest of the speedup comes from a muse-cli change: each muse-cli command used to fetch three sign-in tokens before it could connect, which took about 2.3 seconds. That change has been sent to muse-cli as a pull request. Once it is released, choose Update for muse.ai in Manage Backends to get it.

**Live status works with current muse-cli.** BlindPilot's live "what muse.ai is doing now" lines and activity rows only worked with muse-cli 0.3.2. With anything newer they went quiet. They now work with every version.

**Clearer muse.ai dialogs.**
- The Refresh button in Approvals, Schedules, Feed, Ideas and Goals was disabled after the first load. It now stays usable.
- After you pause, resume or edit a goal, the list stays on that goal. It used to jump back to the top of a list that can have 80 goals.
- Past approvals read "Allow always" and "Timed out" instead of "allow_always" and "timed_out".
- A disabled schedule's title starts with "Disabled", which explains why Run now is unavailable.
- The heartbeat schedule is called "Heartbeat" instead of "Untitled".
- A schedule's next run is a date and time instead of a ten-digit number.
- The Feed count says "feed posts".

# BlindPilot 0.59.5

This release makes the "Send with Ctrl+Enter" setting from 0.59.4 work everywhere you type a message.

The setting only reached the Agent prompt. Chat's Message field had its own fixed keys: Enter always started a new line and only Ctrl+Enter sent, whichever way the checkbox was set. In Chat, turning the setting on or off seemed to do nothing. Chat now follows the setting too. With it off, Enter sends and Shift+Enter starts a new line, the same as the Agent prompt. With it on, Enter and Shift+Enter start a new line, and only Ctrl+Enter or the Send button sends. Ctrl+Enter sends in both modes.

Shift+Enter also inserts a real line break now. The text field was quietly adding an invisible vertical tab character instead of a new line, and that character went out with your message. The same fix covers Enter when it starts a new line.

# BlindPilot 0.59.4

This release adds a setting that stops Enter from sending your message by accident.

In Preferences, turn on "Send with Ctrl+Enter (Enter inserts a new line instead of sending)". With it on, pressing Enter in the prompt just starts a new line, like Shift+Enter does today. Your message goes only when you press Ctrl+Enter, or when you Tab to the Send button and press Enter there. Ctrl+Shift+Enter still saves the message as a prompt and sends it. The setting is off by default, so nothing changes unless you turn it on.

Thank you to István Tábor for asking for this: typing quickly with a screen reader, it is easy to hit Enter before a message is finished, and until now that sent it.

# BlindPilot 0.59.3

This release stops a console window from stealing focus when you send a Hermes prompt.

Before each Hermes prompt, BlindPilot checks whether a Hermes gateway is already running. That check started Hermes' Python without hiding its console, so Windows opened a console window for a moment, moved focus to it and NVDA read out its title and "terminal" before focus came back. The check now runs hidden. Nothing about the reply changes.

An audit of every place BlindPilot starts a process found no other Windows launch that opens a console. The only ones that do are the ones meant to: the interactive sign-in terminal and an app you ask BlindPilot to open. A new test fails if any process is started without hiding its console.
