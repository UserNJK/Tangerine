# Lemon: the terminal

Lemon is a coding helper that runs on your own PC with `qwen2.5:7b`. It works in one project folder.

## Start

In the app: click **Lemon**, choose the project folder, press **Start**, then **Open the terminal**. Or:

```
citrusdesk new my-code --template lemon --folder C:\code\my-project
citrusdesk terminal my-code
```

Type what you want in plain words. Ctrl+C stops it. `/quit` closes it.

## Commands

| Command | What it does |
|---|---|
| `/plan TASK` | Looks at the project, makes a plan of 1 to 6 phases, and shows it. Say yes, or type what to change |
| `/continue`, `/redo N` | Go on with the open phases, also on another day. Do one phase again, and what depends on it |
| `/skills [WORD]`, `/skill NAME` | List the skills. Turn one on or off |
| `/research TEXT` | A research answer with sources |
| `/paper TOPIC`, `/paper list`, `/paper continue ID` | Write a paper in phases ([`PAPERS.md`](PAPERS.md)) |
| `/sandbox on`, `/sandbox off` | Where commands run (see below) |
| `/sessions`, `/resume N` | Earlier conversations |
| `/compact`, `/clear` | Shorten the conversation. Start a new one |

Put notes that should always count, such as "use tabs", in a file `CITRUSDESK.md` in the project folder.

## What it may do

- **Read:** every text file in the project folder, without asking. It can't read or change anything outside it.
- **Change files:** only after you see the change and say yes. "All" says yes to all changes until you close the
  terminal, but code that looks risky still asks. It can never change files in `.git`.
- **Run commands, sandbox on (the start setting):** they run in the Linux sandbox, on a copy of the project, without
  internet. They can't change your files, so they don't ask. The sandbox has Python 3.11 with the standard library only,
  so a project that needs more packages can't run its tests there. The project may be 40 MB at most.
- **Run commands, sandbox off:** they run on your PC in PowerShell. They can read your files and use the internet, but change files
  only in the project folder.
  Every single one asks, also those with a low risk score.
- **Never CitrusDesk itself:** with the sandbox on or off, it can't read or change the program or its source code
  ([how](ISOLATION.md#citrusdesks-own-files)). You can't choose that folder as a project either.
- Everything it asks and does is in the workspace's log. If the log can't be written, it stops.

## Limits

- With the sandbox off, some tools that write outside the project fail, such as `pip install`, and so do the Linux tools of Git
  for Windows (`ls`, `grep`, `bash`). PowerShell, Python and `git` itself work.
- It is a small model. Give it small jobs, read each change, and use git so that you can go back.
- The model itself has no internet. Only `/research` and `/paper` search the web, when you type them.
- Not there yet: tools that it writes for itself, MCP servers, `/graph` and `/model`.
