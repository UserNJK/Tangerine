# The risk gate, in simple words

Before CitrusDesk runs a command or code that a model wrote, the risk gate looks
at it, gives it a score from 0 to 100, and decides whether a person must approve it.
It never runs the command to find out.

## How a command is checked

1. **Parse.** A PowerShell helper process (started once, kept running) reads the
   command with PowerShell's own parser. So `iwr`, `IWR` and `I`w`r` are all seen as
   `Invoke-WebRequest`, and `a; b`, `a | b` are split into separate commands.
2. **Score.** Fixed rules in `citrusdesk/risk/rules.toml` add up what the command does:
   download, delete outside the folder, change security settings, start at boot, read
   passwords, and so on. The biggest one counts fully; the others add a third of theirs.
3. **Level.** 0-24 low, 25-49 medium, 50-74 high, 75-100 critical.
4. **Explain.** Each result lists the reasons, the paths it touches, and whether it can be undone.

If the command can't be parsed, or the helper is down, it scores **high**.
An LLM review can raise a score, never lower it.

Try it (it only scores, it never runs anything):

```powershell
.\dist\CitrusDesk\citrusdesk-cli.exe risk "Remove-Item C:\Users\me\Documents -Recurse"
```

## Who has to approve

| Tool class | Level | Asks a person? |
|---|---|---|
| read | low | only if the tools slot is set to "always" |
| write, network | medium | yes with "by_risk"; "always allow" is allowed |
| send (email, post, delete) | — | always, every time |
| exec (commands, code) | from the score | high and critical: always, one time only |

Admin actions run only after a person approves that exact command, once, through
the Windows UAC prompt. CitrusDesk itself never runs as admin.

## The audit log

Every check, approval, admin action, send, credential use and pinned output is
written to an append-only file, one JSON line each. Each line holds a hash of the
line before it, so changing or removing a line shows up. **If the log can't be
written, the action does not run.**

## Limits (be honest about these)

- The score is a guide, not a guarantee. A clever command can look harmless.
- The rules know common Windows tricks; they don't know everything. The labelled test
  set (`tests/risk/labelled_set.py`) is where new tricks should be added as they are found.
- Folder-only isolation can't stop code that is already running. That is why model-written
  code runs in Docker when the sandbox is on (see [`ISOLATION.md`](ISOLATION.md)).
