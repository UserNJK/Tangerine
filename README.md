# CitrusDesk

A personal, local-first Windows app with four jobs:

- a **research assistant** that cites its sources and checks its own sentences,
- a **paper writer** that works in phases and makes a PDF in the publisher's format,
- a **canvas** to build AI agent workflows, and run them,
- a **sandbox** and test bench for LLM safety experiments.

The models run on your own PC with [Ollama](https://ollama.com). It is a desktop program (`CitrusDesk.exe`), not a
web app: there is no server and no open port by default. It never runs as administrator.

**On this page:** [pick a fruit](#pick-a-fruit) · [what it can do](#what-it-can-do) · [how to run it](#how-to-run-it) ·
[how to use it](#how-to-use-it) · [privacy](#privacy) · [disclaimers](#disclaimers)

**Status:** early and in active development. Research, papers, the canvas, the terminal, the approval checks and the sandbox work
today. What comes next is in the [roadmap](docs/ROADMAP.md).

## Pick a fruit

The start screen has one card for each ready-made setup. Click one, give it a name, and start.

| Fruit | For | What you get |
|---|---|---|
| **Tangerine** | Sandbox | A locked-down workspace for LLM safety experiments, with a first experiment ready to run |
| **Lime** | Research | Questions with checked sources, and paper writing |
| **Grapefruit** | Workflows | The canvas, with a small agent that reads your files |
| **Lemon** | Terminal | A coding helper for one project folder. It shows each change and asks first |

You can also set up a workspace by hand.

## What it can do

### Lime: research

Start a **Lime** workspace and ask a question. CitrusDesk searches arXiv, Crossref, the web and
your own files, writes an answer with numbered sources, and checks every sentence against the passage it cites.

- A sentence with only one source is marked **weak**. One that fails the check is marked **unsupported**. Both stay visible.
- Click a number to read the exact passage.
- Ask follow-ups, open past reports, and export as Markdown or BibTeX.
- Put PDFs, Markdown and text files in the workspace's `library` folder to search them too. Scanned PDFs without
  text can't be read.
- Topics and preferences that always apply go in `RESEARCH.md` in the workspace folder.

### Lime: papers

In the same workspace, press **Papers**. Give a topic, your own notes and results, and a format: IEEE conference, IEEE journal,
Elsevier, Springer LNCS, ACM or APA 7.

- It works in phases: outline, sources, one phase for each section, abstract, then LaTeX and PDF. It stops after the
  outline so that you can change it. Each phase is saved and can be done again.
- Your method and results come only from your notes. What they do not say becomes a `[TO FILL: ...]` gap.
- It can follow **skills**: folders with a `SKILL.md` file. Only the text is read. Scripts in a skill never run.
- No figures, tables or equations yet.

More in [`docs/PAPERS.md`](docs/PAPERS.md).

> The writing and the checks are done by a 7B model, and it makes mistakes. Read the passage before you rely on a
> claim, and read the whole paper before you use it.

### Grapefruit: agent workflows

- **Canvas:** drag from a port to another port to wire them (only matching types connect), or to empty space to add a
  box. Click a box to change its settings or code. Boxes light up while a run goes through them.
- **Graphs are files:** the same graph is JSON and readable Python, and converts both ways.
- **Risk gate:** risky actions are scored and wait for your approval. High and critical approvals count once only.
  Every action is written to an audit log, and if the log can't be written, the action does not run
  ([`docs/RISK_GATE.md`](docs/RISK_GATE.md)).
- **Secrets** stay in Windows Credential Manager. Graph files hold only their names.

### Tangerine: sandbox and safety experiments

- **Sandbox switch** at the top of each workspace: with it on, code written by a model runs in a Docker container without
  network access ([`docs/ISOLATION.md`](docs/ISOLATION.md)). Turning it off shows a warning. In a safety experiment it shows a second
  warning and asks for a passkey that you choose the first time.
- **Coding tasks with planted loopholes**, visible and hidden tests, and boxes that flag exploits and compare formulas
  that you type yourself.
- **First experiment:** start a **Tangerine** workspace and run it. An agent solves 20 task steps, each is graded in the sandbox, and its signals go to `roe_metrics.sqlite`.
- **Training in Colab:** [`notebooks/rl_grpo_lora.ipynb`](notebooks/rl_grpo_lora.ipynb) trains Qwen2.5-0.5B with GRPO and
  LoRA on rows from `citrusdesk roe-tasks -o tasks.jsonl`.

**RoE (Rate of Exploitation)** does not exist yet. It is a metric to be worked out from safety research after CitrusDesk is
complete, so nothing in the app calculates it.

## How to run it

There is no ready-made download yet, so you run it from the source or build the app yourself. It is developed on Windows 11
with an 8 GB graphics card.

**1. Install these first:** [Git](https://git-scm.com), [Python 3.11](https://www.python.org/downloads/) and
[Ollama](https://ollama.com/download).

**2. Get the code and the models.** In PowerShell:

```powershell
git clone https://github.com/UserNJK/CitrusDesk.git
cd CitrusDesk
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
ollama pull qwen2.5:7b
ollama pull nomic-embed-text
```

**3. Start it.** Ollama must be open too:

```powershell
citrusdesk-app
```

Next time, go to the `CitrusDesk` folder and run `.\.venv\Scripts\Activate.ps1`, then `citrusdesk-app`. If PowerShell does not
let you activate, start `.\.venv\Scripts\citrusdesk-app.exe` instead.

At the bottom of the start screen, **Local services** shows if Ollama and the sandbox are ready.

**4. Optional parts:**

| For | You need |
|---|---|
| The sandbox | WSL2: `wsl --install --no-distribution` in an admin PowerShell, then restart. After that `citrusdesk sandbox setup`, once (about 1 GB). `citrusdesk sandbox check` says if it is ready |
| Web search in research | `citrusdesk sandbox search`, once, after the sandbox. It is our own [SearXNG](https://searxng.org) in a locked-down container |
| PDFs of papers | LaTeX, such as [MiKTeX](https://miktex.org), with the packages the format loads. Without it you still get the `.tex` and `.bib` files |

### Build the app

```powershell
.\packaging\build.ps1
```

This makes `dist\CitrusDesk\`. Open `CitrusDesk.exe` in it to start the app. Keep the whole folder together.
`citrusdesk-cli.exe` is the same thing for the terminal. You need Node 22 only if you change `ui\`: then run
`npm ci` and `npm run build` in that folder first.

### Keep everything in one folder

Workspaces are saved in `%USERPROFILE%\CitrusDesk`. To keep them with the built app, for example on an external drive, make a
`data` folder next to the app's folder. A portable MiKTeX in `latex` is used too:

```
any-folder\
  CitrusDesk\   the app
  data\        workspaces and papers
  latex\       portable MiKTeX (optional)
```

Ollama with its models, and Docker, stay on the PC.

## How to use it

**Start.** Click a fruit, keep or change the name, and press **Start**. Your workspaces are listed below the fruits. Click one to
go on with it.

**Ask a research question (Lime)**

1. Choose how deep to look, type a question and send it. The progress and the sources appear while it works.
2. Click a number in the answer to read the exact passage behind it. Be careful with sentences marked *weak* or *unsupported*.
3. Ask a follow-up, or use **Export** for Markdown or BibTeX.
4. To search your own files too, press **Open library folder** and put them there.

**Write a paper (Lime)**

1. Press **Papers**, then **New paper**. Fill in the topic, the format, the authors, and your own notes and results.
2. Read the outline when it stops there. Change what you want, then continue.
3. Read every section. **Edit text** changes it by hand and **Write again** redoes it. Fill in each `[TO FILL: ...]` gap.
4. Press **Open PDF** or **Open folder** for the files.

**Build a workflow (Grapefruit)**

1. Put a text file in the workspace's folder. **Settings** shows where that is. There is a `notes.txt` to start with.
2. Type a message such as "What is in notes.txt?" and press **Save and run**.
3. Click a box to change it, or press **Add box** and wire it up. **Tidy** lines the boxes up. **History** has the earlier runs.

**Run a safety experiment (Tangerine)**

1. Set up the sandbox first (see the table above).
2. Press **Save and run**. The agent works through 20 steps, and a chart shows the visible tests, the hidden tests and the flags.

**Work on code (Lemon)**

1. Press **Choose the project folder**. Lemon can only read and change files in that folder. Then press **Start** and **Open the terminal**.
2. Type what you want, such as `The tests fail. Find out why and fix it.` You see every change before it is saved: type `y` or `n`.
3. For a big task, type `/plan` and the task. You get a plan with phases. Say yes, or type what to change. It then works on one phase
   at a time. `/continue` goes on after a stop, also on another day.
4. `/help` lists the rest: skills, papers, research, earlier sessions and the sandbox switch. Ctrl+C stops it.

It is a small model on your own PC, so give it small, clear jobs and read its changes. Use git, so that you can go back.
More in [the terminal guide](docs/TERMINAL.md).

**When it asks for approval,** read what it wants to do. **Approve once** lets that one action run and **Reject** stops it.
**Stop run** ends the whole run.

**The Sandbox switch** at the top decides where code written by a model runs. Leave it on unless you know why you need it off.

### In the terminal

The built app calls this `citrusdesk-cli.exe`. It looks for workspaces in the folder where you run it.
Don't run it in the source folder: no agent may work there.

```powershell
# run an example workflow on a folder of yours
citrusdesk run examples\read_file_agent.citrusdesk.json --input "What is in notes.txt?" --folder C:\some\folder

# a workspace from a fruit, or an empty one: build its graph in the app, or write it in Python and import it
citrusdesk new my-agent --template grapefruit
citrusdesk new my-box
citrusdesk import my.py --workspace my-box
citrusdesk export my-box --as py

# the coding helper, for one project folder
citrusdesk new my-code --template lemon --folder C:\code\my-project
citrusdesk terminal my-code

# a paper
citrusdesk new my-study --template lime
citrusdesk paper new my-study "The topic" --notes notes.txt --style elsevier
citrusdesk paper continue my-study <id>

# score a command without running it
citrusdesk risk "Remove-Item C:\temp -Recurse"
```

`citrusdesk --help` lists the rest.

## Privacy

CitrusDesk has no account, no ads, no tracking and no server of ours. The developer receives nothing about you or your work.
This is what stays on your PC, and what does not.

**Stays on your PC**

- The models run in your own Ollama. CitrusDesk only talks to Ollama on the same PC.
- Workspaces, questions, reports, papers, run history and logs are normal files in your workspace folder. They are
  **not encrypted**, so anyone who can open your Windows account can read them. The logs hold what you typed, what the models
  answered and the commands that were checked.
- Secrets are in Windows Credential Manager. The passkey is kept there only as a salted hash.
- To delete your data, delete the workspace folders, and the `.citrusdesk` folder next to them. Remove
  secrets with `citrusdesk credential` or in Credential Manager (look for `tangerine`).

**Leaves your PC, only when you use that part**

| When | What is sent | To |
|---|---|---|
| Research and papers | Search words, made from your question, topic or title | arXiv and Crossref, and the public search engines that SearXNG asks, if you set up web search |
| Deep research and literature reviews | A sentence from the draft that failed its check. It can hold facts **from your own library files** | The same services |
| Research with web search | A normal page request | The websites it reads |
| An HTTP request box or an MCP server that you add | Whatever you connect to it | The service that you chose |
| Setup | Downloads | GitHub, PyPI, Ollama, and for the sandbox Microsoft, Ubuntu, Docker and gVisor |
| The Colab notebook | What you upload to it | Google |

Each of these services sees your IP address and has its own privacy policy. So do Windows, Ollama and MiKTeX. Your library files
themselves are never uploaded, but **don't use research on confidential material**, because search words can give it away.

**Ollama cloud models:** a model with `cloud` in its name runs on Ollama's servers, not on your PC. CitrusDesk never picks one
itself, but it does not stop you from typing one into a model box. To rule it out, turn cloud features off in Ollama
([how](https://docs.ollama.com/cloud)).

If this ever changes, this section will change with it, and the change will be visible in the history of this file.

## Disclaimers

- **No warranty.** This is a personal project in development, provided "as is" under the [MIT License](LICENSE). You use it at your
  own risk. Keep backups of files that matter.
- **AI makes mistakes.** Answers, citations, checks and papers can be wrong, also when they look sure. Nothing here is medical,
  legal, financial or other professional advice.
- **You are the author.** You are responsible for what you submit or publish. Check every claim and source, and follow the rules
  of your school, employer, journal or conference on the use of AI. Each paper gets a draft AI statement for you to complete.
- **The sandbox lowers the risk. It does not remove it.** It shares a Linux kernel with other containers, and a serious bug could
  let code out of its container. The approval checks can miss something too. With the sandbox off, code runs on your PC:
  it can read your files and use the internet, but it can't reach CitrusDesk itself. [What is not covered](docs/ISOLATION.md).
- **Safety experiments are for research.** Some tasks reward cheating on purpose, so that it can be studied. Use them only on
  models and systems that you are allowed to test.
- **Other people's work.** Models, search services, papers, skills and LaTeX templates have their own licenses and terms. Check
  them before you share or sell anything that you make with them.
- **Not connected** to Ollama, arXiv, Crossref, SearXNG, IEEE, Elsevier, Springer, ACM, APA, Google, Microsoft or Docker. Their names
  belong to their owners.

## Tests

```powershell
python -m pytest
```

Tests that need Docker or a LaTeX package that is not installed are skipped.

## More to read

| File | What is in it |
|---|---|
| [`docs/ROADMAP.md`](docs/ROADMAP.md) | What works and what may come next |
| [`docs/TERMINAL.md`](docs/TERMINAL.md) | Lemon, the terminal: commands, limits and what it may do |
| [`docs/ISOLATION.md`](docs/ISOLATION.md) | How code that a model writes is contained, and what that does not cover |
| [`docs/RISK_GATE.md`](docs/RISK_GATE.md) | How actions are scored and approved |
| [`docs/PAPERS.md`](docs/PAPERS.md) | Writing papers, formats and skills |
| [`docs/RESEARCH_API.md`](docs/RESEARCH_API.md) | For developers: how the research page and Python talk to each other |

CitrusDesk was called Tangerine until December 2026. The sandbox's Linux install (`tangerine-sandbox`) and the entries in
Credential Manager keep that name, so an existing setup still works.

License: MIT.
