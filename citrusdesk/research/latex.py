"""A Paper as LaTeX files for each publisher, and as a PDF when LaTeX is installed.

All text comes from a model, a web page or the person, so every character that LaTeX could
read as a command is escaped. LaTeX itself runs without shell access.
"""

from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from citrusdesk import workspace
from citrusdesk.research.report import Block, bibtex, cite_key
from citrusdesk.research.tex import escape

if TYPE_CHECKING:
    from citrusdesk.research.paper import Paper


@dataclass(frozen=True)
class Style:
    label: str
    klass: str  # the \documentclass line
    needs: str  # the file that must be installed
    bib: str  # bibliography style, or "biber" for biblatex
    disclosure: str  # heading for the note on AI use


STYLES = {
    "ieee-conference": Style("IEEE conference", r"\documentclass[conference]{IEEEtran}", "IEEEtran.cls", "IEEEtran", "Acknowledgment"),
    "ieee-journal": Style("IEEE journal", r"\documentclass[journal]{IEEEtran}", "IEEEtran.cls", "IEEEtran", "Acknowledgment"),
    "elsevier": Style("Elsevier journal", r"\documentclass[preprint,12pt]{elsarticle}", "elsarticle.cls", "elsarticle-num",
                      "Declaration of generative AI and AI-assisted technologies in the manuscript preparation process"),
    "springer-lncs": Style("Springer LNCS", r"\documentclass[runningheads]{llncs}", "llncs.cls", "splncs04", "Acknowledgments"),
    "acm": Style("ACM conference", r"\documentclass[sigconf,nonacm]{acmart}", "acmart.cls", "ACM-Reference-Format", "Acknowledgments"),
    "apa": Style("APA 7", r"\documentclass[man]{apa7}", "apa7.cls", "biber", "Author Note on AI Use"),
}
CITE = r"\IfFileExists{cite.sty}{\usepackage{cite}}{}"  # sorts [2, 1] into [1, 2]; nice to have


def _paragraph(block: Block, keys: dict[int, str], cite: str) -> str:
    out = []
    for c in block.claims:
        if c.mark == "unsupported":
            out.append(f"\n% LEFT OUT, {escape(c.why)}: {escape(c.text)}\n")  # escape() leaves no line break to end the comment
            continue
        used = [keys[n] for n in c.cites if n in keys]
        text = escape(c.text)
        if used:
            text = re.sub(r"([.!?]?)$", lambda m: f"~\\{cite}{{{','.join(used)}}}{m[1]}", text, count=1)
        out.append(text)
    return re.sub(r" *\n+ *", "\n", " ".join(out)).strip()


def source(paper: Paper) -> str:
    """The whole .tex file."""
    style = STYLES[paper.style]
    keys = {s.n: cite_key(s) for s in paper.sources}
    title, abstract, words = escape(paper.title), escape(paper.abstract), [escape(k) for k in paper.keywords]
    names = [(escape(a.name), escape(a.affiliation), escape(a.email)) for a in paper.authors] or [("[TO FILL: author]", "[TO FILL: affiliation]", "")]
    head, top = [style.klass, r"\usepackage[utf8]{inputenc}", r"\usepackage[T1]{fontenc}"], []
    kw, line, both, sep = ", ".join(words), "\\\\ ", r" \and ", r" \sep "  # 3.11 allows no backslash inside {} of an f-string
    if paper.style.startswith("ieee"):
        head.append(CITE)
        who = "\n\\and\n".join(rf"\IEEEauthorblockN{{{n}}}" + "\n" + rf"\IEEEauthorblockA{{{a}{line + e if e else ''}}}" for n, a, e in names)
        if paper.style == "ieee-journal":
            who = ", ".join(n for n, _, _ in names) + r"\thanks{" + "; ".join(f"{n}: {a}{', ' + e if e else ''}" for n, a, e in names) + "}"
        head += [rf"\title{{{title}}}", rf"\author{{{who}}}"]
        top = [r"\maketitle", rf"\begin{{abstract}}{abstract}\end{{abstract}}", rf"\begin{{IEEEkeywords}}{kw}\end{{IEEEkeywords}}"]
    elif paper.style == "elsevier":
        head.append(r"\usepackage[hidelinks]{hyperref}")  # without it a link with a _ is an error
        front = [r"\begin{frontmatter}", rf"\title{{{title}}}"]
        for i, (n, a, e) in enumerate(names):
            front += [rf"\author[a{i}]{{{n}}}", rf"\affiliation[a{i}]{{organization={{{a}}}}}"] + ([rf"\ead{{{e}}}"] if e else [])
        top = [*front, rf"\begin{{abstract}}{abstract}\end{{abstract}}",
               rf"\begin{{keyword}}{sep.join(words)}\end{{keyword}}", r"\end{frontmatter}"]
    elif paper.style == "springer-lncs":
        inst = [n + rf"\inst{{{i}}}" for i, (n, _, _) in enumerate(names, 1)]
        places = [a + (line + rf"\email{{{e}}}" if e else "") for _, a, e in names]
        head += [CITE, r"\usepackage{lmodern}"]  # its default font is a bitmap without extra packages
        head += [rf"\title{{{title}}}", rf"\author{{{both.join(inst)}}}",
                 rf"\authorrunning{{{names[0][0]}{' et al.' if len(names) > 1 else ''}}}",
                 rf"\institute{{{both.join(places)}}}"]
        top = [r"\maketitle", rf"\begin{{abstract}}{abstract}" + "\n" + rf"\keywords{{{both.join(words)}}}" + "\n" + r"\end{abstract}"]
    elif paper.style == "acm":
        head = [style.klass, rf"\title{{{title}}}"]  # acmart sets its own fonts and encoding
        for n, a, e in names:
            head += [rf"\author{{{n}}}", rf"\affiliation{{\institution{{{a}}}\country{{}}}}"] + ([rf"\email{{{e}}}"] if e else [])
        top = [rf"\begin{{abstract}}{abstract}\end{{abstract}}", rf"\keywords{{{kw}}}", r"\maketitle"]
    else:
        head += [r"\usepackage[american]{babel}", r"\usepackage{csquotes}", r"\usepackage[style=apa,backend=biber]{biblatex}",
                 r"\addbibresource{refs.bib}", rf"\title{{{title}}}", rf"\shorttitle{{{escape(paper.title[:50])}}}",
                 rf"\authorsnames{{{','.join('{' + n + '}' for n, _, _ in names)}}}",
                 rf"\authorsaffiliations{{{','.join('{' + a + '}' for _, a, _ in names)}}}",
                 rf"\abstract{{{abstract}}}", rf"\keywords{{{kw}}}"]
        top = [r"\maketitle"]
    body = []
    for s in paper.sections:
        body.append(rf"\section{{{escape(s.title)}}}")
        body += [rf"\subsection{{{escape(b.text)}}}" if b.type == "heading" else _paragraph(b, keys, "parencite" if style.bib == "biber" else "cite")
                 for b in s.blocks]
    body += [rf"\section*{{{style.disclosure}}}", escape(paper.disclosure())]
    cited = any(n in keys for s in paper.sections for b in s.blocks for c in b.claims if c.mark != "unsupported" for n in c.cites)
    end = [] if not cited else [r"\printbibliography"] if style.bib == "biber" else [rf"\bibliographystyle{{{style.bib}}}", r"\bibliography{refs}"]
    if style.bib in ("IEEEtran", "splncs04"):  # these print links as plain text, where a _ is an error; the others load a link package
        head += [r"\usepackage{url}", r"\providecommand{\doi}[1]{\url{https://doi.org/#1}}"]
    return "\n\n".join(["\n".join(head), r"\begin{document}", *top, *(b for b in body if b), *end, r"\end{document}"]) + "\n"


def _find(program: str) -> str | None:
    """The program from the LaTeX next to the app, or else from the one installed on this PC."""
    top = workspace.beside_app()
    own = top and shutil.which(program, path=str(top / "latex" / "texmfs" / "install" / "miktex" / "bin" / "x64"))
    return own or shutil.which(program)


def _run(folder: Path, *command: str) -> bool:
    return subprocess.run([_find(command[0]) or command[0], *command[1:]], cwd=folder, stdin=subprocess.DEVNULL,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120, check=False,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).returncode == 0


def _stamp(text: str) -> str:
    return f"% Made by CitrusDesk {hashlib.sha256(text.encode()).hexdigest()[:16]}\n"


def _keep_edited(path: Path) -> None:
    """A file that the person changed is renamed, never overwritten."""
    if not path.exists():
        return
    old = path.read_text(encoding="utf-8", errors="replace")
    if not old.startswith(_stamp(old.partition("\n")[2])):
        path.rename(path.with_name(f"{path.stem}-edited-{time.strftime('%Y%m%d-%H%M%S')}{path.suffix}"))


def _clean(folder: Path, *more: str) -> None:
    for end in (".aux", ".out", ".blg", ".bcf", ".run.xml", ".spl", ".ttt", ".fff", *more):
        (folder / f"paper{end}").unlink(missing_ok=True)


def write(paper: Paper, folder: Path) -> str:
    """Writes paper.tex, refs.bib and, when it can, paper.pdf. Returns what is wrong, or ""."""
    folder.mkdir(parents=True, exist_ok=True)
    try:
        for name, text in (("paper.tex", source(paper)), ("refs.bib", bibtex(paper))):
            _keep_edited(folder / name)
            (folder / name).write_text(_stamp(text) + text, encoding="utf-8", newline="\n")
    except OSError:
        return "Close paper.tex and refs.bib in the other program, then do this phase again."
    pdf, style = folder / "paper.pdf", STYLES[paper.style]
    try:
        pdf.unlink(missing_ok=True)  # an old PDF must not pass for this version
        _clean(folder, ".bbl")  # another format's leftovers stop LaTeX
    except OSError:
        return "Close paper.pdf in the other program, then do this phase again."
    if not (pdflatex := _find("pdflatex")):
        return "LaTeX is not installed, so there is no PDF. paper.tex and refs.bib are ready to use, for example in Overleaf."
    latex = ["pdflatex", "-no-shell-escape", "-interaction=nonstopmode", "-halt-on-error"]
    if "miktex" in pdflatex.lower():
        latex.append("--disable-installer")  # no downloads that nobody asked for
    try:
        good = _run(folder, *latex, "paper.tex")
        if good:
            _run(folder, "biber" if style.bib == "biber" else "bibtex", "paper")
            good = _run(folder, *latex, "paper.tex") and _run(folder, *latex, "paper.tex")
    except (OSError, subprocess.TimeoutExpired):
        good = False
    if good and pdf.is_file():
        _clean(folder)
        return ""
    log = folder / "paper.log"
    lines = log.read_text(encoding="utf-8", errors="replace").splitlines() if log.is_file() else []
    why = next((line[2:].strip() for line in lines if line.startswith("! ")), "see paper.log")
    pdf.unlink(missing_ok=True)
    return f"LaTeX could not make the PDF ({why}). paper.tex and refs.bib are saved."
