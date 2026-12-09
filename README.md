# Traffic Control (/traffic-control)

Traffic Control keeps parallel Codex and Claude Code tasks in separate folders (git worktrees) and helps you bring finished work together.

## Why I made this

I found myself opening multiple coding chats in Claude Code and Codex for the same project... sometimes with overlapping code (bad practice, I know). Once several were going, it was hard to remember where each set of changes lived and how to bring them back together. Traffic Control generates a "dashboard" (maybe a better way to describe it is a "map"?) that shows you all the worktrees and helps you keep your git history clean.

**Example dashboard:**

<img width="882" height="620" alt="image" src="https://github.com/user-attachments/assets/2262d30b-8961-4157-a537-789ab5e27940" />

## For vibecoders like moi, what's a worktree?

A git worktree is an extra copy of your repo in its own folder, on its own branch, so two chats can work at the same time without overwriting each other's files.

## Use it

In Claude Code, say:

> `/tc start "Onboarding flow"`

In Codex, say:

> `$tc start "Onboarding flow"`


The skill tells you which folder to open for the coding conversation and suggests the same name for the chat. Ask it to **resume** a feature when opening another conversation about it. It reuses the same folder for sequential work. Ask it to **start a parallel attempt** only when two agents will edit at the same time or try different solutions.

To see that task in your browser, say:

> `$tc preview "Onboarding flow"`

Traffic Control sets up that task's folder, starts its dev server, and gives you a link such as `http://127.0.0.1:5173/`. A second task gets a different link. You can ask for `preview "Onboarding flow" --status` to find the link again or `preview "Onboarding flow" --stop` when you are done. In Claude Code, use `/tc` instead of `$tc`. Previews start only when you ask for them.

When you are happy with a feature, say:

> `$tc merge "Onboarding flow"`

It reviews the changes, runs the project's checks, and checks for merge problems before merging locally. Merging brings the committed changes into your main branch and leaves the task folder in place. To keep working on the same task, continue in that folder or say `$tc resume "Onboarding flow"` in a new conversation. When you have more changes ready, merge the task again. If your project uses GitHub pull requests, it follows that process instead.

When you have finished branches lying around, say:

> `$tc clean`

It lists the finished branches and their folders, says which ones it is keeping and why, and deletes them only after you say yes to that list. Branches on GitHub, your main branch and your chats are not touched. To choose some, name them: `clean "Onboarding flow"`.

Some branches are listed separately, under "Already in main as separate copies (check first, then delete)". Their changes reached main another way, for example through a squash merge, so main has the same files but not their commits. These are never deleted unless you name them, and it is worth asking the branch's chat first to confirm nothing is left to add. The list shows a command that brings each one back if you change your mind.

When several chats work at once, only one of them brings work together: you ask one chat to take that role (it runs `integrate --claim`), and only it merges, updates main on GitHub and releases. If nobody has the role yet, the first chat to complete a merge takes it. Other chats commit on their own branch and finish with `report`, which lists the files they changed and which other tasks change the same files. Say `integrate` to see which chat holds the role.

Traffic Control does not require a coordinator chat or a dashboard. It does not use or show the contents of other conversations. Use a handoff note when moving work from one conversation to another.

If a task's folder was built on another branch that isn't in main yet, or your main project folder is sitting on a feature branch, `start` and `resume` say so. That is the usual way work from one chat leaks into the next.

## How to bring finished work together

Open a new chat in your main project folder to "integrate" all your worktrees. This chat's job is to coordinate and bring finished tasks into main. Ask it to take the role (it runs `integrate --claim`); from then on it is the only chat that merges, updates main on GitHub and releases.

1. Say `/tc map` (`$tc map` in Codex). It shows every task, a recommended merge order, and any shared files.
2. Merge the first task in that order: `/tc merge "Onboarding flow"`. It reviews the changes, runs your project's checks, and looks for merge problems before merging locally.
3. Go to the next task and repeat. The map updates as main changes, so you can see which tasks now overlap with what you just merged.

Your other chats just work and commit on their own branch. When one finishes, it says which files it changed and which other tasks change the same files, so the integration chat knows what to watch for. Merging leaves each task's folder and branch in place, so you can keep working on a task and merge it again later. When you're done, say `/tc clean` to remove the finished branches and folders.

## Dashboard

Say `/tc map` (`$tc map` in Codex) to open a one-page branch map of this project: your next step, a numbered merge order, worktrees, new and missing commits, shared files, branches that were built on top of other unfinished branches, how much of each task is uploaded to GitHub, and the git tree. It checks for changes every 10 seconds for up to 8 hours; say `map stop` to end it sooner.

Each task shows one message to paste when there is something you can do now. If uncommitted work matches main, another branch or another folder, the map says so and asks for a comparison before anything is committed. It also says when a task's commits are already in main as separate copies. "Nothing left to add to main" means merging the branch would change no files; it does not mean the branch is safe to delete, because some of its commits may exist only on your Mac.

The map also shows which chat belongs to each branch, so you know where to paste. Chats link themselves when they use Traffic Control inside a task's folder. For any other branch, say `/tc link "Onboarding flow"` (or the branch name) in the chat that is working on it. A Codex chat that works in exactly a task's folder shows up without linking, marked "in this folder". Chats in your main project folder never do, because many share it, and Claude chats still need to link. Nothing is guessed: otherwise the map says "Chat not linked". Traffic Control looks up only each chat's folder (Codex only), name and whether it is archived, in the Codex and Claude apps' own files on your Mac. It never changes those files.

If the project is on GitHub and you are signed in to the GitHub CLI, each branch with a pull request shows its number and state, such as **PR #4 open**, linked to GitHub. It checks about once a minute and only reads.

If the project deploys to Cloudflare Pages through a GitHub Actions workflow, and you are signed in to the GitHub CLI, the map also shows a **Live site** row. It names a live commit only when the public site's files match that deploy's build; otherwise it says "Not verified". It checks about once a minute and never deploys.

## Install

**Install with your agent (easiest).** Paste this into Claude Code or Codex:

> Install the Traffic Control skill from https://github.com/serenatsay/traffic-control for me. Copy both `skills/traffic-control` and `skills/tc` into my personal skills folder for this agent, then confirm they are installed and tell me how to start.

Your agent needs to be able to run commands and reach GitHub. If it can't, use one of the options below.

`tc` is a small shortcut skill so you can type `/tc` (or `$tc` in Codex) instead of `/traffic-control`. Both names work.

**With the GitHub CLI.** With a recent GitHub CLI that supports `gh skill install`:

```sh
gh skill install serenatsay/traffic-control traffic-control --agent codex --scope user
gh skill install serenatsay/traffic-control tc --agent codex --scope user
gh skill install serenatsay/traffic-control traffic-control --agent claude-code --scope user
gh skill install serenatsay/traffic-control tc --agent claude-code --scope user
```

**Manually.** Download or clone this repository, then copy the entire `skills/traffic-control` folder and the `skills/tc` folder to:

| Agent | Personal skills folder |
| --- | --- |
| Codex | `~/.agents/skills/traffic-control` and `~/.agents/skills/tc` |
| Claude Code | `~/.claude/skills/traffic-control` and `~/.claude/skills/tc` |

The skill needs Git 2.38 or newer and Python 3.10 or newer. Git 2.38 added the conflict preview used before a local merge. No Python packages are required.

## What happens behind the scenes

- `start` uses the project's current linked worktree when there is one. Otherwise it creates a branch such as `traffic/onboarding-flow` and a sibling folder such as `perrito-traffic-control/onboarding-flow`. It fetches `origin` when available and starts from the default branch, using your local copy if it has unpushed commits. If the local and `origin` copies have diverged, it stops and asks you to choose.
- Repeating `start` with the same feature name returns its existing folder, even after a merge. An explicit parallel attempt gets another branch and folder.
- A small task list lives in the repository's Git metadata. It is shared by the repository's local worktrees and is not added to your source files.
- `link`, and `start`, `resume` and `handoff` when run from the task's folder, save the chat's ID next to the task list. A branch can have several chats; the newest link that is not archived is the one the map names.
- `preview` currently recognizes npm projects whose dev script runs Vite. It installs dependencies in the task worktree when needed, chooses a free localhost port, waits for the server to respond, and records its process and log in local Git metadata. Repeating the command returns the existing link. `--stop` stops only the server Traffic Control started for that task.
- `merge` first checks that the feature and destination have no uncommitted changes, the destination is current with its last fetched remote state, and Git sees no text conflicts. The read-only preview does not contact the network. `merge --apply` fetches `origin` and repeats those checks immediately before changing the destination. The skill runs your project's relevant checks before it applies a local merge. New commits in the same task folder can be merged again; repeating a merge without new changes makes no commit.
- If the work was already merged outside Traffic Control, including a squash merge with the same resulting files, `merge --apply` records that result without changing the main branch. After a squash merge it also joins the task branch to main's history so later edits to the same files can merge correctly.
- `clean` lists finished branches: your Mac has nothing uncommitted for them, and GitHub's main branch holds all their commits. A branch that never had commits of its own counts too, unless it was made in the last day, since a chat may be about to use it. Deleting needs the plan ID from that list and stops if anything has changed since. It then removes each folder with `git worktree remove` and each local branch with `git branch -d`, without force, and prints each commit so a branch can be brought back.
- Work that was squash-merged is listed apart, as separate copies: merging it into GitHub's main would change no files, but main does not have its commits, so `git branch -d` refuses it. Such a branch is deleted only if you name it (`clean -- BRANCH`) and say yes to a list that shows it. Just before deleting it, `clean` fetches GitHub again, tries the merge once more, and checks the branch has not moved; only then does it use `git branch -D`. Its commits stay on your Mac for a while, until Git next tidies up, and the printed `git branch` command brings it back.
- `clean` keeps a branch when its chat, or a Codex chat found in its folder, is open, its preview is running, a program is using its folder, its folder is locked or holds a submodule, or a merge or rebase is in progress. It also keeps folders holding another Git project at any depth, even inside `node_modules`, and folders with ignored files that are not clearly regenerable, such as `.env`, `.wrangler` or `build`, unless the main folder has an identical copy.
- A folder called `dist` that Git ignores as a whole does not keep a branch. The list says when one goes to the Trash, and after your yes `clean` moves it there before removing the rest. It stays there until you empty the Trash. This needs macOS 15 or newer and a project on the same disk as your home folder; anywhere else the branch is kept.
- Apart from `clean`, Traffic Control never deletes a worktree or branch. It does not push, rename other conversations, or overwrite uncommitted files.

The helper can also be used directly from a terminal:

```sh
python3 skills/traffic-control/scripts/traffic_control.py start "Onboarding flow"
python3 skills/traffic-control/scripts/traffic_control.py status
python3 skills/traffic-control/scripts/traffic_control.py resume "Onboarding flow"
python3 skills/traffic-control/scripts/traffic_control.py link "Onboarding flow"   # only from inside a chat
python3 skills/traffic-control/scripts/traffic_control.py preview "Onboarding flow"
python3 skills/traffic-control/scripts/traffic_control.py preview "Onboarding flow" --stop
python3 skills/traffic-control/scripts/traffic_control.py report "Onboarding flow"   # files changed and shared with other tasks
python3 skills/traffic-control/scripts/traffic_control.py integrate              # which chat merges and releases
python3 skills/traffic-control/scripts/traffic_control.py merge "Onboarding flow"
python3 skills/traffic-control/scripts/traffic_control.py clean   # lists only
```

Run those commands from inside the project you want to work on. `merge` without `--apply` only checks readiness.

## Limits

Traffic Control manages **local Git projects**. If a task was started in a cloud workspace or another computer, its local worktree will not appear here. The skill cannot move an already open Codex or Claude conversation into a new folder; open a new conversation in the folder it returns. App-specific chat renaming is best effort.

Managed previews currently need macOS or Linux, npm, and a Vite dev script. Other projects can use their usual dev command. [Codex local environments](https://learn.chatgpt.com/docs/environments/local-environment) also offer project setup scripts and Run actions; [Claude Desktop](https://code.claude.com/docs/en/desktop) has a built-in Preview. Those app features can be used independently of Traffic Control.

## Development

Run the isolated Git tests with `python3 -m unittest discover -s tests -v` and validate the skill with Codex's `quick_validate.py`.

Licensed under MIT. Contributions and bug reports are welcome.
