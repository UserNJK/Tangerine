# Research workspace: what the page and Python say to each other

The Python side is `citrusdesk/research/` and `Api` in `citrusdesk/app/app.py`. The page is `ui/src/`.
This file is the contract between them: change it together with both sides.
A full example is in `tests/fixtures/research_example.json` (made-up sources).

A workspace with `purpose: "research"` opens on the research chat. The canvas stays one click away.

## Methods on `window.pywebview.api`

| Method | Returns |
|---|---|
| `research_services()` | `[{id, label, state, hint}]`. `state`: `ready`, `off` (needs a key or setup) or `error`. `hint` says what to do |
| `research_start(ws, question, mode, report_id)` | the run id. `mode`: `quick`, `deep` or `review`. `report_id`: `""` for a new report, or the report a follow-up belongs to |
| `stop_run(run)` | already there; it also stops research. What was found so far is saved, with status `stopped` |
| `research_reports(ws)` | `[{id, title, mode, status, created, updated}]`, newest first |
| `research_report(ws, id)` | one Report |
| `research_export(ws, id, format)` | text. `format`: `markdown` or `bibtex` |
| `research_library(ws, show)` | names of the files in the workspace's library folder (the person's own PDFs and notes). `show: true` also opens that folder in Explorer |
| `open_external(url)` | already there; the only way to open a source |

Errors arrive as a rejected promise whose message is in plain words. Show it.
Until Python has a method, it is missing from `api`: check for it and say "not available yet".

## Events, through `window.__citrusdesk_event`

`{kind: "research", run, event}` while it works, then the usual
`{kind: "finished", run, status, error}` with status `done`, `stopped` or `failed`.

| `event.type` | Fields |
|---|---|
| `stage` | `stage`: `plan`, `search`, `read`, `write`, `check` or `gap`; `detail`: text; `done` and `total`: numbers or null |
| `questions` | `items`: the sub-questions |
| `source` | `source`: one Source, as it is found |
| `text` | `text`: the next piece of the draft, with `## ` heading lines. It is not checked yet, so show it as a draft |
| `report` | `report`: the whole Report, checked. It replaces the draft. Always sent before `finished`, also after a stop or a failure: then the last turn has no `blocks`, and `notes` or `error` say why |

## Report

```
{id, title, mode, status, created, updated,      times are seconds since 1970
 turns: [{question, blocks: [Block], notes: [text]}],
 sources: [Source]}

Block  = {type: "heading", text} | {type: "paragraph", claims: [Claim]}
Claim  = {text, cites: [n], mark, why}
Source = {n, kind, title, authors: [text], year, venue, url, doi, passage}
```

- `mark`: `supported`; `weak` (one source only, or a weak one); `unsupported` (failed the citation
  check). `why` explains a mark in one sentence. A marked claim is never hidden.
- `cites` holds the `n` of the sources that passed the check. If none did, it holds the ones the draft named, so
  the person can see what was checked. `n` never changes inside a report, also after follow-ups.
- `kind`: `paper`, `web` or `library`. `year`, `venue`, `url` and `doi` may be null. For `library`,
  `title` is the file name and `venue` the page.
- `passage` is the text the check used. All text here is untrusted: show it as plain text.

## Papers

What it does is in [`PAPERS.md`](PAPERS.md). The types `Paper`, `Section`, `Point` and `Phase` are in
`citrusdesk/research/paper.py` and `citrusdesk/phases.py`.

| Method | Returns |
|---|---|
| `paper_choices(ws)` | `{styles: {id: label}, skills: [{id, description, where}]}` |
| `papers(ws)`, `paper(ws, id)` | the list, newest first; one Paper |
| `paper_start(ws, settings)` | the run id. `settings`: `topic`, `notes`, `shape` (`study` or `review`), `style`, `authors`, `skills` |
| `paper_run(ws, id, again)` | the run id. Goes on with the phases that are not done. `again`: a phase id to do again first, or `""` |
| `paper_edit(ws, id, what, value)` | the changed Paper. `what`: `outline` (`title`, `sections`), `section` (`id`, `text`) or `settings` |
| `paper_text(ws, id, section)` | a section as text to edit, with `[n]` for its sources |
| `paper_open(ws, id, what)` | opens the `folder` or the `pdf` |
| `skills_folder(ws)` | opens the workspace's skills folder |

Events have `kind: "paper"`. Types: `stage` and `source` as above, `text` with the `section` it belongs to, and
`paper` with the whole Paper after every change of a phase. Then the usual `finished`.
