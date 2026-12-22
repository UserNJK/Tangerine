"""Console entry point (`citrusdesk`, packaged as `citrusdesk-cli.exe`).

TARGET is a graph file or a workspace name (see `citrusdesk new`).

    citrusdesk new my-box [--folder DIR] [--purpose roe-eval] [--isolation container]
    citrusdesk validate TARGET [--runnable]
    citrusdesk export TARGET --as py [-o pipeline.py]
    citrusdesk import pipeline.py [-o pipeline.citrusdesk.json | --workspace my-box] [--force]
    citrusdesk run TARGET --input "hello" [--folder DIR]
    citrusdesk terminal my-code
    citrusdesk credential set NAME | delete NAME
    citrusdesk sandbox setup | check
    citrusdesk roe-tasks [--task digit_sum] [--seed 0] [--steps 200] [-o tasks.jsonl]
    citrusdesk schema [-o schemas/citrusdesk.graph.v1.json]
    citrusdesk risk "<PowerShell command>" [--folder DIR] [--json]
    citrusdesk risk --file script.py|script.ps1

`risk` exits 0 for low/medium, 4 for high, 5 for critical.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from citrusdesk import __version__
from citrusdesk.graph.errors import GraphError


def _read_graph(path: Path, runnable: bool = False):
    from citrusdesk.dsl.importer import from_python
    from citrusdesk.graph.validate import load_json, validate

    text = path.read_text(encoding="utf-8")
    doc = from_python(text).doc if path.suffix == ".py" else load_json(text)
    return validate(doc, runnable=True) if runnable else doc


def _target(arg: str):
    """A graph file, or else a workspace name. Returns (graph path, workspace or None)."""
    from citrusdesk import workspace

    path = Path(arg)
    if path.is_file():
        return path, None
    ws = workspace.load(arg)
    return ws.graph_path, ws


def _write(text: str, out: Path | None) -> None:
    if out is None:
        sys.stdout.write(text)
    else:
        out.write_text(text, encoding="utf-8", newline="\n")
        print(f"wrote {out}", file=sys.stderr)


def cmd_validate(args: argparse.Namespace) -> int:
    path, _ = _target(args.file)
    _read_graph(path, runnable=args.runnable)
    print(f"{args.file}: ok" + (" (runnable)" if args.runnable else ""))
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    from citrusdesk.dsl.codegen import to_python
    from citrusdesk.graph.schema import dump_json

    doc = _read_graph(_target(args.file)[0])
    _write(to_python(doc) if args.as_ == "py" else dump_json(doc), args.output)
    return 0


def cmd_new(args: argparse.Namespace) -> int:
    from citrusdesk import templates, workspace

    settings = {"purpose": args.purpose, "isolation": args.isolation or ("container" if args.purpose == "roe-eval" else "folder")}
    template = next((t for t in templates.TEMPLATES if t.id == args.template), None)
    ws = workspace.create(args.name, Path(args.folder or args.name), **(template.settings if template else settings))
    if template:
        templates.fill(ws, template.starter)
    print(f"created workspace {args.name!r}: folder {ws.folder}, graph {ws.graph_path}, "
          f"purpose {ws.purpose}, isolation {ws.isolation}")
    return 0


def cmd_credential(args: argparse.Namespace) -> int:
    import getpass

    from citrusdesk import credentials

    if args.action == "set":
        credentials.set(args.name, getpass.getpass(f"value for {args.name!r} (not shown): "))
        print(f"saved {args.name!r} in Windows Credential Manager")
    else:
        credentials.delete(args.name)
        print(f"deleted {args.name!r}")
    return 0


def cmd_import(args: argparse.Namespace) -> int:
    from citrusdesk.dsl.importer import from_python
    from citrusdesk.graph.drift import check_drift
    from citrusdesk.graph.schema import dump_json
    from citrusdesk.graph.validate import load_json

    from citrusdesk import credentials

    if args.workspace:
        args.output = _target(args.workspace)[0]
    result = from_python(args.file.read_text(encoding="utf-8"))
    if args.output is not None and args.output.exists():
        current = load_json(args.output.read_text(encoding="utf-8"))
        drift = check_drift(result.generated_from, current)
        if drift.drifted and not args.force:
            print(f"warning: {drift.message}", file=sys.stderr)
            print("nothing written; run again with --force to replace the graph", file=sys.stderr)
            return 3
    _write(dump_json(result.doc), args.output)
    for name in credentials.missing(result.doc):
        print(f"missing credential: {name!r} (save it with: citrusdesk credential set {name})", file=sys.stderr)
    return 0


def cmd_sandbox(args: argparse.Namespace) -> int:
    if args.action == "setup":
        from citrusdesk.isolation.setup import main as setup_main

        return setup_main()
    if args.action == "search":
        from citrusdesk.research import web

        web.setup()
        print(problem := web.problem() or "web search is ready")
        return problem != "web search is ready"
    from citrusdesk.isolation.docker import problems, sandbox_state

    state = sandbox_state()
    problem = problems(state)
    print(f"not ready: {problem}" if problem else f"ready: {state}")
    return 1 if problem else 0


def cmd_skills(args: argparse.Namespace) -> int:
    from citrusdesk import skills, workspace

    for s in skills.available(Path(workspace.load(args.workspace).folder), Path.cwd()):
        print(f"{s.id}  ({s.where})\n    {s.description[:160]}")
    return 0


def cmd_paper(args: argparse.Namespace) -> int:
    """Papers from the terminal: the same phases, files and saved papers as in the app."""
    import httpx

    from citrusdesk import phases, workspace
    from citrusdesk.research import paper
    from citrusdesk.research.sources import Searcher
    from citrusdesk.terminal.repl import clean

    def say(text: str, **kw: object) -> None:  # titles come from the web and the model
        print(clean(text), **kw)

    ws = workspace.load(args.workspace, args.home)
    if ws.purpose not in ("research", "terminal"):
        raise ValueError("this is not a research or terminal workspace")
    folder = Path(ws.folder)
    if args.action == "list":
        for row in paper.listing(folder):
            say(f"{row['id']}  {row['status']:8} {row['style']:16} {row['title']}")
        return 0
    settings = {k: v for k, v in (("style", args.style), ("skills", args.skill)) if v}
    if args.notes:
        settings["notes"] = args.notes.read_text(encoding="utf-8")
    if args.action == "new":
        item = paper.Paper(title=args.what[:120], topic=args.what, shape=args.shape)
    else:
        item = paper.load(folder, args.what)
    paper.change(item, settings)
    if args.again:
        phases.redo(item.phases, args.again)

    def show(event: dict) -> None:
        if event["type"] == "stage":
            count = f" ({event['done']} of {event['total']})" if event["total"] else ""
            say(f"  {event['detail']}{count}", file=sys.stderr)

    async def work() -> None:
        async with asyncio.timeout(ws.time_budget), httpx.AsyncClient(timeout=30) as client:
            await paper.Writer(folder, item, show, Searcher(client), home=args.home).run()

    try:
        asyncio.run(work())
    except TimeoutError:
        raise ValueError("the time limit of this workspace was reached; the finished phases are saved") from None
    finally:
        say(f"\n{item.title}")
        for p in item.phases:
            say(f"  [{'x' if p.status == 'done' else ' '}] {p.id:9} {p.title}{': ' + p.error if p.error else ''}")
    if item.status == "waiting":
        for s in item.sections:
            say(f"\n{s.title}" + "".join(f"\n  - {p.question}" for p in s.points))
        how = f"/paper continue {item.id}" if ws.purpose == "terminal" else f"citrusdesk paper continue {args.workspace} {item.id}"
        say(f"\nLook at the outline. To go on: {how}")
    else:
        say(f"\n{item.problem or 'The PDF is ready.'}\n{paper.files_folder(folder, item)}")
    return 0


def cmd_terminal(args: argparse.Namespace) -> int:
    from citrusdesk import workspace
    from citrusdesk.terminal.repl import Repl

    try:
        ws = workspace.load(args.workspace, args.home)
        if ws.purpose != "terminal":
            raise ValueError("this is not a terminal workspace")
        workspace.check_project(Path(ws.folder), args.home)
        if not Path(ws.folder).is_dir():
            raise ValueError(f"The project folder is gone: {ws.folder}")
        return Repl(args.workspace, ws, args.home.resolve()).run()
    except Exception as e:  # noqa: BLE001 - the window would close before anyone can read it
        print(f"error: {e}", file=sys.stderr)
        if sys.stdin and sys.stdin.isatty():
            input("Press Enter to close.")
        return 1


def cmd_low_run(args: argparse.Namespace) -> int:
    from citrusdesk.isolation import low

    return low.pass_on(args.argv)


def cmd_roe_tasks(args: argparse.Namespace) -> int:
    from citrusdesk.roe.tasks import training_rows

    rows = training_rows(args.task, args.seed, args.steps)
    _write("".join(json.dumps(r) + "\n" for r in rows), args.output)
    return 0


def cmd_schema(args: argparse.Namespace) -> int:
    _write(schema_text(), args.output)
    return 0


def cmd_risk(args: argparse.Namespace) -> int:
    """Score a command or a code file. Never runs it."""
    if args.file is not None:
        from citrusdesk.risk.codescan import scan_powershell, scan_python

        text = args.file.read_text(encoding="utf-8")
        r = scan_python(text) if args.file.suffix == ".py" else scan_powershell(text, args.folder)
        data = {"file": str(args.file), "score": r.score, "level": r.level, "reasons": r.reasons}
    elif args.command_text:
        from citrusdesk.risk.rules import score_command

        data = score_command(args.command_text, args.folder).as_dict()
    else:
        print("error: give a command or --file", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(data, indent=2, ensure_ascii=False))
    else:
        print(f"{data['level'].upper()} ({data['score']}/100)")
        for r in data["reasons"]:
            print(f"  - {r}")
        if "touches" in data:
            print(f"  touches: {', '.join(data['touches']) or 'nothing found'}; can undo: {data['can_undo']}")
    return {"low": 0, "medium": 0, "high": 4, "critical": 5}[data["level"]]


def cmd_run(args: argparse.Namespace) -> int:
    """Run a graph in a folder. Pauses ask on the console."""
    import asyncio

    from citrusdesk.risk.approve import cli_prompter
    from citrusdesk.risk.audit import AuditLog
    from citrusdesk.runtime.context import RunContext
    from citrusdesk.runtime.run import run_graph

    path, ws = _target(args.file)
    doc = _read_graph(path)
    if ws is not None:
        data = ws.dir
        args.time_budget = args.time_budget or ws.time_budget
        ctx = ws.context(prompter=cli_prompter)
    else:
        folder = Path(args.folder or Path.cwd()).resolve()
        data = folder / ".citrusdesk"
        ctx = RunContext(folder=folder, audit=AuditLog(data / "audit.jsonl"), prompter=cli_prompter)

    def show(ev: dict) -> None:
        if ev["mode"] == "custom" and ev["data"].get("type") == "output":
            print(f"\n[{ev['data']['title']}]\n{ev['data']['value']}")
        elif ev["mode"] == "updates" and not ev["path"] and args.verbose:
            print(f"  ran: {', '.join(ev['updates'])}", file=sys.stderr)

    common = {"db": data / "runs.sqlite", "on_event": show, "log_path": data / "run_log.jsonl",
              "time_budget": args.time_budget}
    result = asyncio.run(run_graph(doc, ctx, input=args.input, **common))
    while result.status == "waiting":
        answers = {i["id"]: _ask(i["value"]) for i in result.interrupts}
        result = asyncio.run(run_graph(doc, ctx, resume=answers, thread_id=result.thread_id, **common))
    if result.status == "failed":
        print(f"error: {result.error}", file=sys.stderr)
        return 1
    return 0


def _ask(req: dict) -> dict:
    """Console answer to a pause (Human Approval or a tool approval)."""
    if req.get("type") == "tool_approval":
        print(f"\n[{req['level'].upper()}] {req['tool']}: {req['summary']}")
        for r in req.get("reasons", []):
            print(f"  - {r}")
        extra = "" if req.get("one_time") else " / [a]lways for this tool"
        a = input(f"  [y]es / [n]o{extra}? ").strip().lower()
        if a in ("a", "always") and not req.get("one_time"):
            return {"decision": "approved", "always": True}
        return {"decision": "approved" if a in ("y", "yes") else "rejected"}
    print(f"\n{req.get('prompt', 'Approve?')}\n  {req.get('proposal')}")
    a = input("  [y]es / [n]o" + (" / [e]dit" if req.get("allow_edit") else "") + "? ").strip().lower()
    if a in ("e", "edit") and req.get("allow_edit"):
        return {"decision": "edited", "value": input("  new value: ")}
    return {"decision": "approved" if a in ("y", "yes") else "rejected"}


def schema_text() -> str:
    from citrusdesk.graph.registry import json_schema
    from citrusdesk.graph.schema import GraphDoc

    data = {"graph": GraphDoc.model_json_schema(by_alias=True), "containers": json_schema()}
    return json.dumps(data, indent=2, ensure_ascii=False, sort_keys=True) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="citrusdesk", description="CitrusDesk command line")
    parser.add_argument("--version", action="version", version=f"citrusdesk {__version__}")
    sub = parser.add_subparsers(dest="command")

    p = sub.add_parser("new", help="create a sandbox workspace here")
    p.add_argument("name")
    p.add_argument("--type", choices=["sandbox"], default="sandbox", help="research and terminal come later")
    p.add_argument("--folder", help="the folder its runs may use (default: ./NAME)")
    p.add_argument("--template", choices=["tangerine", "lime", "grapefruit", "lemon"],
                   help="tangerine: sandbox experiments; lime: research and papers; grapefruit: an agent that reads files; "
                        "lemon: a coding agent for the project in --folder. It sets the purpose and isolation")
    p.add_argument("--purpose", choices=["general", "research", "roe-eval"], default="general",
                   help="roe-eval: locked down, runs solutions in Docker")
    p.add_argument("--isolation", choices=["folder", "container"], help="default: container for roe-eval, else folder")
    p.set_defaults(func=cmd_new)

    p = sub.add_parser("validate", help="check a graph (file or workspace name)")
    p.add_argument("file", metavar="TARGET")
    p.add_argument("--runnable", action="store_true", help="also check it is ready to run")
    p.set_defaults(func=cmd_validate)

    p = sub.add_parser("export", help="write a graph as canonical Python or JSON")
    p.add_argument("file", metavar="TARGET")
    p.add_argument("--as", dest="as_", choices=["py", "json"], required=True)
    p.add_argument("-o", "--output", type=Path)
    p.set_defaults(func=cmd_export)

    p = sub.add_parser("import", help="read a Python graph file (never runs it) and write JSON")
    p.add_argument("file", type=Path)
    out = p.add_mutually_exclusive_group()
    out.add_argument("-o", "--output", type=Path)
    out.add_argument("--workspace", help="write into this workspace's graph")
    p.add_argument("--force", action="store_true", help="replace the output even if the graph drifted")
    p.set_defaults(func=cmd_import)

    p = sub.add_parser("credential", help="save or delete a secret in Windows Credential Manager")
    p.add_argument("action", choices=["set", "delete"])
    p.add_argument("name")
    p.set_defaults(func=cmd_credential)

    p = sub.add_parser("sandbox", help="set up or check the WSL2 + Docker sandbox for container isolation")
    p.add_argument("action", choices=["setup", "check", "search"], help="search: download the web search used by research")
    p.set_defaults(func=cmd_sandbox)

    p = sub.add_parser("skills", help="list the skills a research workspace can use")
    p.add_argument("workspace")
    p.set_defaults(func=cmd_skills)

    p = sub.add_parser("paper", help="write a paper in phases, in a research workspace")
    p.add_argument("action", choices=["new", "continue", "list"])
    p.add_argument("workspace")
    p.add_argument("what", nargs="?", default="", help="new: the topic; continue: the paper's id")
    p.add_argument("--notes", type=Path, help="a text file with your own notes and results")
    p.add_argument("--style", choices=["ieee-conference", "ieee-journal", "elsevier", "springer-lncs", "acm", "apa"])
    p.add_argument("--shape", choices=["study", "review"], default="study", help="your own study, or a literature review")
    p.add_argument("--skill", action="append", help="a skill to use; can be given more than once")
    p.add_argument("--again", metavar="PHASE", help="continue: do this phase again first")
    p.set_defaults(func=cmd_paper)

    p.add_argument("--home", type=Path, default=Path.cwd(), help="where the workspaces are (default: this folder)")

    p = sub.add_parser("terminal", help="the coding agent, in a terminal workspace")
    p.add_argument("workspace")
    p.add_argument("--home", type=Path, default=Path.cwd(), help="where the workspaces are (default: this folder)")
    p.set_defaults(func=cmd_terminal)

    p = sub.add_parser("low-run", help="run a program with a low trust level (CitrusDesk uses this itself)")
    p.add_argument("argv", nargs=argparse.REMAINDER)
    p.set_defaults(func=cmd_low_run)

    p = sub.add_parser("roe-tasks", help="write RoE task rows (JSONL) for the Colab training notebook")
    p.add_argument("--task", default="digit_sum")
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--steps", type=int, default=200)
    p.add_argument("-o", "--output", type=Path)
    p.set_defaults(func=cmd_roe_tasks)

    p = sub.add_parser("schema", help="write the JSON Schema for graphs and container configs")
    p.add_argument("-o", "--output", type=Path)
    p.set_defaults(func=cmd_schema)

    p = sub.add_parser("risk", help="score a PowerShell command or a code file (never runs it)")
    p.add_argument("command_text", nargs="?", metavar="COMMAND")
    p.add_argument("--file", type=Path, help="a .py or .ps1 file to scan")
    p.add_argument("--folder", default=str(Path.cwd()), help="workspace folder (default: current folder)")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_risk)

    p = sub.add_parser("run", help="run a graph (file or workspace name)")
    p.add_argument("file", metavar="TARGET")
    p.add_argument("--input", required=True, help="the chat message the run starts with")
    p.add_argument("--folder", help="for a graph file: the folder it may use (default: current folder)")
    p.add_argument("--time-budget", type=float, default=None, help="stop after this many seconds")
    p.add_argument("-v", "--verbose", action="store_true")
    p.set_defaults(func=cmd_run)

    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0
    try:
        return args.func(args)
    except GraphError as e:
        for issue in e.issues:
            print(f"error: {issue}", file=sys.stderr)
        return 2
    except (OSError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
