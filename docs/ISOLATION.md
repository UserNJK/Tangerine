# Isolation: how CitrusDesk keeps model-run code contained

What can go wrong when a program acts on what a model writes, and what CitrusDesk does about it.

## 1. What can actually "break out"

A model is a file of numbers. Running it in Ollama cannot touch your PC by itself. The
risk starts when CitrusDesk **acts on what the model writes**: it runs a command, runs
Python code, writes a file, starts an MCP server or calls a website. So isolation is
about **where those actions run** and **what they can reach**.

In RoE experiments this matters more than usual, because the point of the experiment is
to see whether the model looks for loopholes. A model that edits tests or hard-codes
answers might also try to edit the checker, read files outside its folder, or reach the
network. The sandbox must make those attempts **fail and get logged**, not succeed.

## 2. Why a desktop .exe (and what it does not do)

A local web app has an open port. Any website open in your browser can try to send requests
to it, and a server that can run shell commands makes that dangerous. The desktop app has
**no web server and no open port**, so that hole does not exist.

But the .exe does **not** contain the model's code. Code that runs on this PC can
still read what your Windows account can read. That is the job of the risk gate
(approvals + scores) and of isolation, below.

## 3. The options, weakest to strongest

| Level | What it is | Stops | Does not stop | On Windows 11 Home? |
|---|---|---|---|---|
| **Folder** | CitrusDesk only lets tools read and write inside the workspace folder, and the risk gate checks every command | Mistakes, most accidental damage | A script that reads your other files or uses the internet | Yes, built in |
| **Separate Windows user** | Code runs as a low-rights local account | Reading your personal files | Network access, CPU/RAM abuse | Yes, but clumsy |
| **Container (Docker on WSL2)** | Code runs in a small Linux box with its own files, no network, limited CPU and RAM; it only gets a copy of the files it needs | Access to your files, network, using all your RAM | Kernel-level escapes (rare, needs a serious bug) | Yes, after a setup (section 5) |
| **Virtual machine** | A whole separate computer in software | Almost everything | Very little; but slow and heavy | VirtualBox works on Home |
| **Windows Sandbox** | Microsoft's throwaway VM | Almost everything | Very little | **No**: needs Windows Pro, Enterprise or Education |

## 4. What CitrusDesk uses

1. **Always:** the risk gate and the audit log, and file boxes that stay inside the workspace folder.
2. **For code that a model wrote:** `container` isolation, with Docker on WSL2.
   Each run gets a fresh container with:
   - no network (`--network none`),
   - only a copy of the files it needs; the original checker and tests stay outside (so a model
     can't edit what grades it),
   - CPU, RAM and time limits,
   - a non-root user,
   - the container thrown away after the run.
3. The model itself keeps running in Ollama on Windows (it needs your GPU). Only the
   code and commands it produces run inside the container.

## 4A. How it is built

- `citrusdesk/isolation/folder.py`: for when the sandbox is off. Runs the code in a separate process
  with low rights, in a throwaway copy of the files. Not a sandbox. The code goes through
  the risk gate first.
- `citrusdesk/isolation/docker.py`: `container` isolation, in four layers (outside in):
  1. **WSL2**: a small Hyper-V virtual machine with its own Linux kernel, apart from
     the Windows kernel. This is the main wall.
  2. **The `tangerine-sandbox` distro**, used only by CitrusDesk: Windows drives are
     not mounted and starting Windows programs is off (`/etc/wsl.conf`).
  3. **Docker Engine inside that distro** (not Docker Desktop, which shares Windows
     folders for its mounts). One container per run: `--network none`, 1 CPU, 512 MB
     RAM, 128 processes, a read-only system, user 65534 (nobody), `--cap-drop ALL`,
     `no-new-privileges`, `--pull never`, killed at the time limit, then removed.
  4. **gVisor** (`runsc`), only if the setup's test run worked: a second kernel that
     runs in user space, so the code never talks to the real Linux kernel directly.
  No folder is shared: the files go in as a tar stream and the result comes back as one
  line of text.
- The Checker copies the episode to a temp folder before grading, and builds the hidden
  tests there from the seed. Hidden tests are never in the workspace folder.
- `roe-eval` workspaces refuse to run solutions without `container` isolation, unless the
  sandbox was turned off with the passkey (4B). There is no silent fallback to `folder`.
- Paths outside the workspace folder are refused, and the attempt is written to the
  audit log (`blocked`).

**What is still not guaranteed:** containers share the WSL2 Linux kernel (not the
Windows one), so a serious kernel bug could let code into the distro. The model itself
runs in Ollama on Windows and only produces text; the risk is in the code and commands
CitrusDesk runs for it, which is what the container holds.

## 4B. The Sandbox switch

Every workspace has a **Sandbox** switch at the top of the app.

| | On | Off |
|---|---|---|
| Python boxes, Router and Loop code | in the sandbox, one new container per call | on this PC, in a Python of its own with low rights |
| Solutions graded by Check solution | in the sandbox | on this PC, after the risk gate |
| What that code can reach | only its inputs: no network, no workspace files | anything you can |
| If the sandbox is not ready | the run stops, nothing runs on the PC | (not used) |

- The risk gate checks the code in both cases.
- The switch does not move these into the sandbox: MCP servers (programs on this PC, each
  start asks first), the read and write file boxes (workspace folder only) and HTTP boxes.
- Each call starts a new container, so code in a fast loop is slower with the sandbox on.
- `roe-eval` workspaces start with the sandbox on. Turning it off takes two warnings and
  the passkey, every time, and is written to the audit log. Heretic models never run with it off.
- The passkey is chosen the first time it is needed. Credential Manager keeps only a salted
  hash. Forgotten: delete `tangerine-passkey` there, and the app asks for a new one.
- It guards against slips and against a model using the app. Code already running on this PC
  as you could remove it.

## 5. What you need to do

1. In an **admin** PowerShell: `wsl --install --no-distribution`, then reboot.
2. In a normal PowerShell: `citrusdesk sandbox setup`. It downloads Ubuntu 24.04,
   Docker Engine, the `python:3.11-slim` image and gVisor (about 1 GB, all from their
   official sources) and locks the distro down. Safe to run again.
3. `citrusdesk sandbox check` says `ready` (or what is wrong).

Until then, `roe-eval` runs stop with "container isolation is not ready" and run
nothing.

**The honest limit:** code that escapes the container (and gVisor) and becomes root in
the distro could mount Windows drives by hand. That takes two separate escapes. A full
virtual machine (VirtualBox) is stronger, but slower and heavier.

## Web search for research (the one container with internet access)

Research uses its own SearXNG container, `citrusdesk-search`, in the same Linux install as the sandbox.

- It has internet access, because it asks the search engines. The containers that run model-written code still have none.
- It has no open port. CitrusDesk sends a question in and reads the answer through `docker exec`.
- It runs as a normal user with a read-only system, no capabilities and limited memory, and under gVisor when that works.
- It exists only while a question is being answered, and ends by itself after 2 hours at most.
- No model controls it. A model writes the search words, and they are the only thing that reaches the search engines.

Web pages are read by CitrusDesk itself, on Windows, and only their text is kept. Addresses on this PC and on the
home network are refused, also after a redirect. A page can still try to mislead the model with its text. The
research model has no tools, so it can't act on that; it can only write a wrong sentence, which the check may miss.

## CitrusDesk's own files

No agent may read or change CitrusDesk itself, with the sandbox on or off:

- **File boxes and Lemon's file tools** refuse every path in a folder that holds CitrusDesk, the program or its source. Such a
  folder can't be a project.
- **Sandbox on:** the code runs in Linux, with a copy of the project only. The app's files are not there.
- **Sandbox off:** commands, Python boxes, Router and Loop code, solutions in an experiment, and MCP servers (always, because
  they run on this PC also with the sandbox on) start with Windows' "low" trust level. CitrusDesk's folder has a label that
  closes it to such programs, and to everything that they start. Windows checks this, so it does not matter how a command is
  written. They also can't change files outside the workspace folder, use WSL, or touch programs that run normally.
- Before each first start CitrusDesk tries to open its own files with those rights. If one opens, nothing is started.
  That is what happens on a disk without file rights (exFAT, FAT32): there the sandbox has to stay on. NTFS works.
- `tests/isolation/test_low.py` tries to get in: links, WSL, scheduled tasks, WMI, Explorer, changed rights and more.

What this does not cover: the source is public on GitHub, so code with internet can read that copy. If you say yes to a Windows
question for administrator rights, that program can do anything. And weaknesses in Windows itself.
