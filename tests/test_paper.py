import asyncio
import re
import shutil

import pytest
from langchain_core.messages import AIMessage

from citrusdesk import phases, skills
from citrusdesk.phases import Phase
from citrusdesk.research import latex, paper, sources, web
from citrusdesk.research.paper import Author, Paper, Point, Section, Writer
from citrusdesk.research.report import Block, Claim
from citrusdesk.research.sources import Source
from citrusdesk.research.tex import escape
from tests.test_research import FakeEmbeddings, FakeModel


def example(style="ieee-conference"):
    s = Source(n=1, title="Tests & 100% _real_ results", authors=["Ana Müller"], year=2024, venue="Journal of Examples",
               url="https://example.org/a_b", doi="10.0000/a_b", passage="x")
    claims = [Claim(text="Checks help α ≥ 5% of cases.", cites=[1], mark="weak"),
              Claim(text="Invented \\input{secret} claim.", mark="unsupported", why="The passage\ndoes not say this.")]
    return Paper(title="A Study of $Checks$ & Balances", topic="t", style=style, abstract="Short_abstract with 50%.", keywords=["checks", "tests"],
                 authors=[Author(name="A. Author", affiliation="Uni & Co", email="a_b@example.org"), Author(name="B. Author", affiliation="Lab")],
                 sources=[s], sections=[Section(id="s1", title="Introduction", kind="sources", blocks=[Block(type="paragraph", claims=claims)])])


def test_text_can_never_become_a_latex_command():
    assert escape("\\write18{del} $x$ 100% a_b #1 ~^") == (
        r"\textbackslash{}write18\{del\} \$x\$ 100\% a\_b \#1 \textasciitilde{}\textasciicircum{}")
    assert escape("α Σ É 中 ϛ") == "$\\alpha$ $\\Sigma$ É ? ?"
    tex = latex.source(example())
    assert "\\input" not in tex and "~\\cite{muller2024_1}." in tex
    left_out = next(line for line in tex.splitlines() if "Invented" in line)
    assert left_out.startswith("% LEFT OUT")  # one comment line, also when the reason has a line break


@pytest.mark.skipif(not shutil.which("pdflatex"), reason="needs LaTeX")
@pytest.mark.parametrize("style", latex.STYLES)
def test_every_style_makes_a_pdf_with_its_reference(tmp_path, style):
    from pypdf import PdfReader

    problem = latex.write(example(style), tmp_path)
    if "not found" in problem:
        pytest.skip(problem)  # this PC's LaTeX lacks a package
    assert problem == ""
    text = " ".join(page.extract_text() for page in PdfReader(tmp_path / "paper.pdf").pages)
    # titles may be in small capitals or hyphenated, so compare letters only
    letters = re.sub(r"[^a-z]", "", text.lower())
    assert "introduction" in letters and "journalofexamples" in letters and "drafted" in letters
    assert "[?]" not in text and "Invented" not in text


@pytest.mark.skipif(not shutil.which("pdflatex"), reason="needs LaTeX")
def test_a_paper_can_change_to_another_format(tmp_path):
    for style in ("elsevier", "apa", "ieee-conference"):
        problem = latex.write(example(style), tmp_path)
        if "not found" in problem:
            pytest.skip(problem)
        assert problem == "", style


def test_without_latex_the_files_are_still_written(tmp_path, monkeypatch):
    monkeypatch.setattr(latex.shutil, "which", lambda name: None)
    assert "not installed" in latex.write(example(), tmp_path)
    assert (tmp_path / "paper.tex").is_file() and (tmp_path / "refs.bib").is_file()


def test_phases_stop_go_on_and_repeat():
    done, saved = [], []
    todo = [Phase(id="a", title="A", pause=True), Phase(id="b", title="B", needs=["a"]), Phase(id="c", title="C", needs=["b"]), Phase(id="d", title="D")]

    async def do(p):
        done.append(p.id)
        if done == ["a", "b"]:
            raise ValueError("broken")

    def go():
        return asyncio.run(phases.run(todo, do, lambda: saved.append([p.status for p in todo])))

    assert go() is False and done == ["a"]
    with pytest.raises(ValueError):
        go()
    assert todo[1].status == "failed" and todo[1].error == "broken"
    assert go() is True and done == ["a", "b", "b", "c", "d"]
    phases.redo(todo, "b")
    assert [p.status for p in todo] == ["done", "waiting", "waiting", "done"]


def test_skills_are_read_as_text_and_the_closest_wins(tmp_path, monkeypatch):
    monkeypatch.setattr(skills.Path, "home", lambda: tmp_path / "me")
    for place, text in (("me/.claude/skills/related-work", "from Claude"), ("ws/skills/related-work", "mine"), ("ws/skills/broken", None)):
        (tmp_path / place).mkdir(parents=True)
        body = f"---\nname: x\ndescription: >\n  two\n  lines\n---\n{text}\n" if text else "no front matter"
        (tmp_path / place / "SKILL.md").write_text(body, encoding="utf-8")
    found = {s.id: s for s in skills.available(tmp_path / "ws", tmp_path)}
    assert set(found) == {"related-work", "clear-academic-writing", "methods-and-results"}
    assert (found["related-work"].where, found["related-work"].text, found["related-work"].description) == ("This workspace", "mine", "two lines")
    long = [s.model_copy(update={"text": "x" * 9000}) for s in found.values()]
    assert len(skills.prompt(long)) < skills.MAX_TEXT + 300 and skills.prompt([]) == ""


def test_numbers_that_are_not_in_the_notes_are_found():
    assert paper.strange_numbers("We ran 1,200 tests and 12.5% failed.", "1200 tests, 12.5 percent failed") == []
    assert paper.strange_numbers("Accuracy rose to 93%.", "accuracy rose") == ["93"]


@pytest.fixture
def writer(tmp_path, monkeypatch):
    async def search(_searcher, words, rows):
        return [Source(title=t, passage=f"{t} says checks help 7 teams.", url=f"https://example.org/{t}") for t in "AB"]

    monkeypatch.setattr(sources, "SEARCH", {"arxiv": search})
    monkeypatch.setattr(web, "problem", lambda: "off")
    monkeypatch.setattr(latex, "write", lambda p, folder: "")
    prompts = []

    def reply(messages):
        text = messages[-1].text
        prompts.append(text)
        if '"sections": ["..."]' in text:
            return AIMessage('{"title": "Checks", "sections": []}')
        if "Plan the section" in text:
            name = re.search(r"Plan the section '(.*?)'", text)[1]
            return AIMessage(f'{{"parts": [{{"question": "What about {name}?", "search": "checks"}}]}}')
        if "Does the passage state the claim?" in text:
            return AIMessage('{"why": "", "supports": true}')
        if "Write the abstract" in text:
            return AIMessage('{"abstract": "Checks help. They saved 99 hours.", "keywords": ["checks"]}')
        if "section 'Method'" in text:
            return AIMessage("We ran 40 tests [1]. We used 93 machines [1].")
        if "section 'Results'" in text:
            return AIMessage("NO ANSWER")
        return AIMessage("Checks help 7 teams [1, 2].")

    def make(p):
        return Writer(tmp_path, p, lambda e: None, None, lambda js: FakeModel(responder=reply), FakeEmbeddings(), home=tmp_path)

    make.prompts, make.folder = prompts, tmp_path
    return make


def test_a_paper_is_written_in_phases_and_invents_nothing(writer):
    p = Paper(title="t", topic="checks", notes="We ran 40 tests on one machine, and it took a day to finish them all.", skills=["related-work"])
    asyncio.run(writer(p).run())
    assert p.status == "waiting" and [s.title for s in p.sections][:3] == ["Introduction", "Related Work", "Method"]
    p = paper.load(writer.folder, p.id)  # as after a restart
    asyncio.run(writer(p).run())
    assert p.status == "done" and all(x.status == "done" for x in p.phases)
    by = {s.title: s for s in p.sections}
    assert by["Introduction"].blocks[0].claims[0].cites == [1, 2]
    method = by["Method"].blocks[0].claims
    assert (method[0].mark, method[0].cites) == ("supported", [])
    assert method[1].mark == "unsupported" and "93" in method[1].why  # an invented number
    assert by["Results"].blocks[0].claims[0].text.startswith("[TO FILL: What about Results?")
    assert p.abstract == "Checks help." and "99 hours" in p.abstract_notes[0]
    assert any("Compare them" in x for x in writer.prompts)  # the chosen skill reached the model
    assert not any("Plan the section 'Conclusion'" in x for x in writer.prompts)


def test_without_notes_the_own_sections_are_gaps_and_no_model_writes_them(writer):
    p = Paper(title="t", topic="checks")
    for _ in range(2):
        asyncio.run(writer(p).run())
    assert all(c.text.startswith("[TO FILL") for s in p.sections if s.kind == "notes" for b in s.blocks for c in b.claims)
    assert not any("section 'Method' of the paper" in x for x in writer.prompts)


def test_a_related_work_question_the_model_gives_up_on_is_asked_more_simply(writer, monkeypatch):
    p = Paper(title="t", topic="checks")
    w = writer(p)
    first = w.model

    def model(js):
        real = first(js).responder
        return FakeModel(responder=lambda m: AIMessage("NO ANSWER") if "Question: What about Related Work?" in m[-1].text else real(m))

    w.model = model
    asyncio.run(w.run())
    asyncio.run(w.run())
    related = p.sections[1]
    assert related.blocks[0].claims[0].text == "Checks help 7 teams." and related.notes == []


def test_an_abstract_sentence_the_paper_does_not_say_is_left_out(writer):
    p = Paper(title="t", topic="checks")
    w = writer(p)
    first = w.model

    def model(js):
        real = first(js).responder

        def reply(m):
            if "Write the abstract" in m[-1].text:
                return AIMessage('{"abstract": "Checks help. They fail on full papers.", "keywords": []}')
            return AIMessage('{"why": "not said", "supports": false}') if "Claim: They fail" in m[-1].text else real(m)
        return FakeModel(responder=reply)

    w.model = model
    asyncio.run(w.run())
    asyncio.run(w.run())
    assert p.abstract == "Checks help." and p.abstract_notes == ["Left out, because the paper does not say it: They fail on full papers."]


def test_changing_the_outline_repeats_only_what_changed(writer):
    p = Paper(title="t", topic="checks", notes="We ran 40 tests on one machine, and it took a day to finish them all.")
    for _ in range(2):
        asyncio.run(writer(p).run())
    new = [s.model_copy(deep=True) for s in p.sections]
    new[2].points = [Point(question="Which machine?")]
    paper.edit_outline(p, "New title", new)
    waiting = {x.id for x in p.phases if x.status == "waiting"}
    assert waiting == {"s3", "s6", "abstract", "files"}  # Method, the conclusion that uses it, and what follows
    with pytest.raises(ValueError):
        paper.edit_outline(p, "t", [new[0], new[0]])


def test_own_text_is_kept_and_only_real_sources_are_cited(writer):
    p = example()
    paper.plan_phases(p)
    paper.edit_section(p, "s1", "My own words [1]. More [9].")
    claims = p.sections[0].blocks[0].claims
    assert [(c.text, c.cites) for c in claims] == [("My own words.", [1]), ("More.", [])]
    assert paper.section_text(p.sections[0]) == "My own words [1]. More."
    assert next(x for x in p.phases if x.id == "s1").status == "done" and p.phases[-1].status == "waiting"
    assert "Introduction" not in p.disclosure()


def test_the_app_starts_edits_and_reopens_a_paper(writer, tmp_path, monkeypatch):
    from citrusdesk import workspace
    from citrusdesk.app.app import Api
    from citrusdesk.research import engine
    from tests.test_app import Pushes

    workspace.create("lab", tmp_path / "lab", tmp_path, purpose="research")
    model = writer(Paper(title="t", topic="t")).model
    monkeypatch.setattr(engine, "local_model", model)
    monkeypatch.setattr(engine, "embeddings", lambda name: FakeEmbeddings())
    pushes = Pushes()
    app = Api(tmp_path, pushes)
    assert "elsevier" in app.paper_choices("lab")["styles"]
    with pytest.raises(ValueError, match="format"):
        app.paper_start("lab", {"topic": "checks", "style": "word"})
    app.paper_start("lab", {"topic": "checks", "style": "elsevier", "authors": [{"name": "A"}], "skills": ["related-work"]})
    assert pushes.wait("finished")["status"] == "done"
    [row] = app.papers("lab")
    assert (row["status"], row["style"]) == ("waiting", "elsevier")
    saved = app.paper("lab", row["id"])
    app.paper_edit("lab", row["id"], "outline", {"title": "Better", "sections": saved["sections"][:3]})
    app.paper_run("lab", row["id"])
    assert pushes.wait("finished")["status"] == "done"
    assert app.paper_text("lab", row["id"], "s1") == "Checks help 7 teams [1] [2]."
    after = app.paper_edit("lab", row["id"], "settings", {"notes": "We ran 40 tests."})
    assert {p["id"] for p in after["phases"] if p["status"] == "waiting"} == {"s3", "abstract", "files"}
    assert app.paper_edit("lab", row["id"], "section", {"id": "s3", "text": "Mine."})["title"] == "Better"


def test_a_repeated_sentence_is_dropped_but_a_new_number_is_kept():
    said = ["The model judged 17 out of 18 pairs correctly.", "The test sets were small."]
    assert paper.said_before("The model judged 17 of 18 pairs correctly.", said)
    assert not paper.said_before("The model judged 10 out of 15 pairs correctly.", said)
    assert not paper.said_before("One person labelled the test sets.", said)


def test_a_file_the_person_edited_is_never_overwritten(tmp_path, monkeypatch):
    monkeypatch.setattr(latex.shutil, "which", lambda name: None)
    for _ in range(2):
        latex.write(example(), tmp_path)
    assert len(list(tmp_path.iterdir())) == 2  # not edited, so nothing is kept
    tex = tmp_path / "paper.tex"
    tex.write_text(tex.read_text(encoding="utf-8") + "% my figure", encoding="utf-8")
    latex.write(example(), tmp_path)
    [kept] = tmp_path.glob("paper-edited-*.tex")
    assert kept.read_text(encoding="utf-8").endswith("% my figure") and "% my figure" not in tex.read_text(encoding="utf-8")


def test_an_abstract_without_keywords_is_kept():
    assert paper.Front.model_validate_json('{"abstract": "Checks help."}').abstract == "Checks help."


def test_a_workspace_still_opens_after_its_home_folder_moved(tmp_path, monkeypatch):
    from citrusdesk import workspace

    old, new = tmp_path / "old", tmp_path / "ssd"
    workspace.create("lab", old / "lab", old, purpose="research")
    workspace.create("far", tmp_path / "elsewhere", old)
    old.rename(new)
    assert workspace.load("lab", new).folder == str((new / "lab").resolve())
    assert workspace.load("far", new).folder == str((tmp_path / "elsewhere").resolve())  # outside the home folder: unchanged

    monkeypatch.setattr(workspace.sys, "frozen", True, raising=False)
    monkeypatch.setattr(workspace.sys, "executable", str(new / "CitrusDesk" / "CitrusDesk.exe"))
    monkeypatch.setattr(workspace.Path, "home", lambda: tmp_path / "me")
    assert workspace.default_home() == tmp_path / "me" / "CitrusDesk"
    (new / "data").mkdir()
    assert workspace.default_home() == (new / "data").resolve()
    program = new / "latex/texmfs/install/miktex/bin/x64/pdflatex.exe"
    program.parent.mkdir(parents=True)
    program.write_bytes(b"")
    assert latex._find("pdflatex").lower() == str(program.resolve()).lower()
