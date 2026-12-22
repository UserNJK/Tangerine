# Writing a paper

In a **Lime** (research) workspace, press **Papers**. CitrusDesk writes the paper in phases on your
own PC. Every phase is saved. You can stop, continue later, or do one phase again.

| Phase | What happens |
|---|---|
| Outline | A title, the sections, and the questions each section answers. **It stops here for you.** Change what you like. |
| Find sources | Searches arXiv, Crossref, the web and your library folder. Only these sources can be cited. |
| One phase for each section | Writes the section, then checks each sentence against the text it cites. |
| Abstract | Written last, from the checked text. A sentence that the paper does not say is left out and shown to you. |
| LaTeX and PDF | `paper.tex`, `refs.bib` and `paper.pdf`, in `papers/<id>/` in the workspace folder. |

## Where the text comes from

- **What others found** comes only from the sources. A sentence that its source does not support stays out of
  the files. In `paper.tex` it is a comment that starts with `% LEFT OUT`.
- **What you did and found** comes only from your notes. What the notes do not say becomes `[TO FILL: ...]`.
  A number that is not in your notes is never used.
- Text you write yourself is not checked.

The check is done by a small model and it makes mistakes. **Read the whole paper before you use it.**

## Formats

IEEE conference, IEEE journal, Elsevier, Springer LNCS, ACM and APA 7. Each uses the publisher's own LaTeX
class. The PDF needs LaTeX (MiKTeX or TeX Live) with the packages the class loads. Without them you still get
`paper.tex` and `refs.bib`, and a message that names the missing file. `-no-shell-escape` is always on, and
text can never become a LaTeX command.

Each format has a short text that says which sections AI wrote, in the place the publisher asks for. Finish it
yourself: only you can say that you checked the paper. Publishers change these rules, so look at the rules of
your journal or conference.

## One folder that you can move

The built app looks next to its own folder:

```
any-folder\
  CitrusDesk\   the app
  data\        your workspaces and papers
  latex\       LaTeX for the PDFs (portable MiKTeX)
```

If `data` is not there, workspaces go to `CitrusDesk` in your user folder. If `latex` is not there, the LaTeX
installed on the PC is used. In the terminal, run `citrusdesk-cli.exe` from inside `data` to use the same workspaces.
Ollama with its models, and Docker, are programs of the PC. They do not move with the folder.

## Skills

A skill is a folder with a `SKILL.md` file: a short header with `name` and `description`, then instructions.
CitrusDesk looks in these places. If two skills have the same folder name, the last one wins:

1. the skills built into CitrusDesk
2. `~/.claude/skills` (your Claude skills)
3. `.citrusdesk/skills` in the CitrusDesk folder
4. `skills` in the workspace folder

Only the text is used. Scripts in a skill never run. All chosen skills share 6000 characters, because the
local model has little room, so pick a few short ones.

## In the terminal

In a Lemon workspace, type `/paper` and the topic. `/skill` turns on skills first. Or use the commands:

```
citrusdesk skills my-study
citrusdesk paper new my-study "The topic" --notes notes.txt --style elsevier --skill related-work
citrusdesk paper continue my-study <id>
citrusdesk paper continue my-study <id> --again s3
citrusdesk paper list my-study
```

## Limits

No figures, tables or equations yet: add them in `paper.tex`. If the last phase runs again, your edited file
is kept as `paper-edited-<time>.tex` and a new `paper.tex` is made. The two are not joined, so make text
changes in the app first and add figures last.
