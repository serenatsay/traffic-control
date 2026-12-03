# Traffic Control

Traffic Control keeps parallel Codex and Claude Code tasks in separate folders and helps you bring finished work together. You name a feature in plain English; the skill finds or creates its worktree and branch.

## Why I made this

I found myself opening multiple coding chats in Claude Code and Codex for the same project... sometimes with overlapping code (bad practice, I know). Once several were going, it was hard to remember where each set of changes lived and how to bring them back together. Traffic Control gives each task a name and its own place to work, then helps you merge it when ready.

## Use it

In Claude Code, say:

> `/traffic-control start "Grammar quiz"`

In Codex, say:

> `$traffic-control start "Grammar quiz"`


The skill tells you which folder to open for the coding conversation and suggests the same name for the chat. Ask it to **resume** a feature when opening another conversation about it. It reuses the same folder for sequential work. Ask it to **start a parallel attempt** only when two agents will edit at the same time or try different solutions.

To see that task in your browser, say:

> `$traffic-control preview "Grammar quiz"`

Traffic Control sets up that task's folder, starts its dev server, and gives you a link such as `http://127.0.0.1:5173/`. A second task gets a different link. You can ask for `preview "Grammar quiz" --status` to find the link again or `preview "Grammar quiz" --stop` when you are done. In Claude Code, use `/traffic-control` instead of `$traffic-control`. Previews start only when you ask for them.

When you are happy with a feature, say:

> `$traffic-control merge "Grammar quiz"`

It reviews the changes, runs the project's checks, and checks for merge problems before merging locally. Merging brings the committed changes into your main branch and leaves the task folder in place. To keep working on the same task, continue in that folder or say `$traffic-control resume "Grammar quiz"` in a new conversation. When you have more changes ready, merge the task again. If your project uses GitHub pull requests, it follows that process instead.

Traffic Control does not require a coordinator chat or a dashboard. It does not use or show the contents of other conversations. Use a handoff note when moving work from one conversation to another.

## Dashboard

Say `/traffic-control map` (`$traffic-control map` in Codex) to open a one-page branch map of this project: your next step, a numbered merge order, worktrees, new and missing commits, shared files, how much of each task is uploaded to GitHub, and the git tree. It checks for changes every 10 seconds for up to 8 hours; say `map stop` to end it sooner.

Each task shows one message to paste when there is something you can do now. If uncommitted work matches main, another branch or another folder, the map says so and asks for a comparison before anything is committed. It also says when a task's commits are already in main as separate copies.

The map also shows which chat belongs to each branch, so you know where to paste. Chats link themselves when they use Traffic Control inside a task's folder. For any other branch, say `/traffic-control link "Grammar quiz"` (or the branch name) in the chat that is working on it. Nothing is guessed: until a chat links itself, the map says "Chat not linked". For linked chats, Traffic Control looks up only the name and whether the chat is archived, in the Codex and Claude apps' own files on your Mac. It never changes those files.

If the project deploys to Cloudflare Pages through a GitHub Actions workflow, and you are signed in to the GitHub CLI, the map also shows a **Live site** row. It names a live commit only when the public site's files match that deploy's build; otherwise it says "Not verified". It checks about once a minute and never deploys.

## Install

With a recent GitHub CLI that supports `gh skill install`:

```sh
gh skill install serenatsay/traffic-control traffic-control --agent codex --scope user
gh skill install serenatsay/traffic-control traffic-control --agent claude-code --scope user
```

For a manual install, download or clone this repository, then copy the entire `skills/traffic-control` folder to:

| Agent | Personal skills folder |
| --- | --- |
| Codex | `~/.agents/skills/traffic-control` |
| Claude Code | `~/.claude/skills/traffic-control` |

The skill needs Git 2.38 or newer and Python 3.10 or newer. Git 2.38 added the conflict preview used before a local merge. No Python packages are required.

## What happens behind the scenes

- `start` uses the project's current linked worktree when there is one. Otherwise it creates a branch such as `traffic/grammar-quiz` and a sibling folder such as `perrito-traffic-control/grammar-quiz`. It fetches `origin` when available and starts from the default branch, using your local copy if it has unpushed commits. If the local and `origin` copies have diverged, it stops and asks you to choose.
- Repeating `start` with the same feature name returns its existing folder, even after a merge. An explicit parallel attempt gets another branch and folder.
- A small task list lives in the repository's Git metadata. It is shared by the repository's local worktrees and is not added to your source files.
- `link`, and `start`, `resume` and `handoff` when run from the task's folder, save the chat's ID next to the task list. A branch can have several chats; the newest link that is not archived is the one the map names.
- `preview` currently recognizes npm projects whose dev script runs Vite. It installs dependencies in the task worktree when needed, chooses a free localhost port, waits for the server to respond, and records its process and log in local Git metadata. Repeating the command returns the existing link. `--stop` stops only the server Traffic Control started for that task.
- `merge` first checks that the feature and destination have no uncommitted changes, the destination is current with its last fetched remote state, and Git sees no text conflicts. The read-only preview does not contact the network. `merge --apply` fetches `origin` and repeats those checks immediately before changing the destination. The skill runs your project's relevant checks before it applies a local merge. New commits in the same task folder can be merged again; repeating a merge without new changes makes no commit.
- If the work was already merged outside Traffic Control, including a squash merge with the same resulting files, `merge --apply` records that result without changing the main branch. After a squash merge it also joins the task branch to main's history so later edits to the same files can merge correctly.
- Traffic Control does not push, remove worktrees, rename other conversations, or overwrite uncommitted files.

The helper can also be used directly from a terminal:

```sh
python3 skills/traffic-control/scripts/traffic_control.py start "Grammar quiz"
python3 skills/traffic-control/scripts/traffic_control.py status
python3 skills/traffic-control/scripts/traffic_control.py resume "Grammar quiz"
python3 skills/traffic-control/scripts/traffic_control.py link "Grammar quiz"   # only from inside a chat
python3 skills/traffic-control/scripts/traffic_control.py preview "Grammar quiz"
python3 skills/traffic-control/scripts/traffic_control.py preview "Grammar quiz" --stop
python3 skills/traffic-control/scripts/traffic_control.py merge "Grammar quiz"
```

Run those commands from inside the project you want to work on. `merge` without `--apply` only checks readiness.

## Limits

Traffic Control manages **local Git projects**. If a task was started in a cloud workspace or another computer, its local worktree will not appear here. The skill cannot move an already open Codex or Claude conversation into a new folder; open a new conversation in the folder it returns. App-specific chat renaming is best effort.

Managed previews currently need macOS or Linux, npm, and a Vite dev script. Other projects can use their usual dev command. [Codex local environments](https://learn.chatgpt.com/docs/environments/local-environment) also offer project setup scripts and Run actions; [Claude Desktop](https://code.claude.com/docs/en/desktop) has a built-in Preview. Those app features can be used independently of Traffic Control.

## Development

Run the isolated Git tests with `python3 -m unittest discover -s tests -v` and validate the skill with Codex's `quick_validate.py`.

Licensed under MIT. Contributions and bug reports are welcome.
