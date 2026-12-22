"""Phase 8: the research engine, with a scripted model and made-up papers. No internet, no Ollama."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
import pytest
from langchain_core.messages import AIMessage

from citrusdesk import workspace
from citrusdesk.app.app import Api
from citrusdesk.research import engine, library, report, sources, web
from citrusdesk.research.report import Claim, Report, Turn, parse_draft
from citrusdesk.research.sources import Searcher, Source, keywords, parse_arxiv, parse_crossref
from tests.runtime.fakes import FakeEmbeddings, FakeModel
from tests.test_app import Pushes

ARXIV = b"""<feed xmlns="http://www.w3.org/2005/Atom"><entry>
<id>http://arxiv.org/abs/0000.00001v1</id><title>Example
  paper A</title><summary>Tasks were &lt;b&gt;measured&lt;/b&gt; three times.</summary>
<published>2024-05-01T00:00:00Z</published><author><name>Ann Example</name></author></entry>
<entry><id>javascript:alert(1)</id><title>Bad link</title><summary>x</summary></entry></feed>"""
CROSSREF = json.dumps({"message": {"items": [
    {"DOI": "10.0000/b", "title": ["Example paper B"], "abstract": "<jats:p>Results changed when repeated.</jats:p>",
     "author": [{"given": "Bo", "family": "\u00c9xample"}, {"name": "Example Group"}], "issued": {"date-parts": [[None]]},
     "container-title": ["Journal of Examples & Tests"]},
    {"DOI": "10.0000/c", "title": ["No abstract"]}]}}).encode()


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr(web, "problem", lambda: "off")  # no test starts the real web search
    monkeypatch.setattr(sources, "SPACING", dict.fromkeys(sources.SPACING, 0.0))


def paper(title: str, passage: str) -> Source:
    return Source(title=title, passage=passage, url="https://example.org/" + title)


def run(tmp_path: Path, monkeypatch, *, mode="deep", draft="", verdicts=None, found=None, gap=None, old=None):
    """One turn. `verdicts`: claim text -> titles that support it. `gap`: what a second search finds."""
    events, searches = [], []

    async def search(_searcher, words, rows):
        searches.append(words)
        return [s.model_copy() for s in (gap or [] if rows == 6 else found or [])]

    monkeypatch.setattr(sources, "SEARCH", {"arxiv": search})

    def reply(messages):
        text = messages[-1].text
        if "smaller question(s)" in text:
            return AIMessage('{"parts": [{"question": "one example question", "search": "words"}]}')
        if "Does the passage state" in text:
            claim, title = text.split("Claim: ")[1].split("\n")[0], text.split("Passage: ")[1][0]
            return AIMessage(json.dumps({"why": "It says something else.", "supports": title in (verdicts or {}).get(claim, "")}))
        return AIMessage(draft)

    r = old or Report(title="q", mode=mode)
    asyncio.run(engine.Research(tmp_path, r, events.append, None, lambda js: FakeModel(responder=reply),
                                FakeEmbeddings()).turn("a question"))
    return report.load(tmp_path, r.id), events, searches


def saved_n(r: Report, title: str) -> int:
    return next(s.n for s in r.sources if s.title == title)


def test_papers_are_read_as_plain_text_and_bad_ones_are_dropped():
    [a] = parse_arxiv(ARXIV)
    assert (a.title, a.passage, a.year) == ("Example paper A", "Tasks were measured three times.", 2024)
    assert a.url == "https://arxiv.org/abs/0000.00001v1"
    [b] = parse_crossref(CROSSREF)
    assert (b.passage, b.authors, b.year) == ("Results changed when repeated.", ["Bo \u00c9xample", "Example Group"], None)


def test_only_search_words_are_sent():
    seen = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, content=ARXIV if "arxiv" in request.url.host else CROSSREF)

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as client:
            s = Searcher(client)
            await s.arxiv(keywords("How is the example measured?"), 5)
            await s.crossref(keywords("How is the example measured?"), 5)

    asyncio.run(go())
    assert seen[0].url.params["search_query"] == "all:example AND all:measured"
    assert seen[1].url.params["query.bibliographic"] == "example measured"
    for r in seen:
        assert "mailto" not in str(r.url) and "citrusdesk" not in (str(r.url) + str(r.headers)).lower()


def test_a_busy_service_is_asked_again_then_given_up(monkeypatch):
    calls = []

    async def no_sleep(_seconds):
        pass

    monkeypatch.setattr(sources.asyncio, "sleep", no_sleep)

    async def go():
        transport = httpx.MockTransport(lambda r: calls.append(1) or httpx.Response(429))
        async with httpx.AsyncClient(transport=transport) as client:
            await Searcher(client).crossref(["x"], 1)

    with pytest.raises(ValueError, match="busy"):
        asyncio.run(go())
    assert len(calls) == 3


def test_draft_becomes_claims():
    blocks = parse_draft("## Part one\nTasks were measured [1]. They changed. [2, 3]\n\n- **No** source here.")
    assert blocks[0].type == "heading" and blocks[0].text == "Part one"
    assert [(c.text, c.cites) for c in blocks[1].claims] == [("Tasks were measured.", [1]), ("They changed.", [2, 3])]
    assert [(c.text, c.cites) for c in blocks[2].claims] == [("No source here.", [])]
    assert Claim(text="x").mark == "unsupported"  # until a check says otherwise


def test_every_claim_is_marked_and_a_failed_one_stays(tmp_path, monkeypatch):
    draft = "Both say this [1, 2]. One says this [1, 2]. Nobody says this [1]. No number here. Made-up number [9]."
    saved, events, _ = run(tmp_path, monkeypatch, draft=draft, found=[paper("A", "a"), paper("B", "b")],
                           verdicts={"Both say this.": "AB", "One says this.": "B", "Made-up number.": "AB"})
    claims = saved.turns[0].blocks[0].claims
    assert [c.mark for c in claims] == ["supported", "weak", "unsupported", "unsupported", "unsupported"]
    assert claims[1].cites == [saved_n(saved, "B")]  # A does not say it, so it is no longer cited
    assert claims[2].why == "It says something else." and claims[4].cites == []
    assert saved.status == "done" and events[-1]["type"] == "report"
    assert "Nobody says this. [1] **(unsupported: It says something else.)**" in report.markdown(saved)


def test_a_failed_claim_is_searched_once_more(tmp_path, monkeypatch):
    saved, _, searches = run(tmp_path, monkeypatch, draft="Tasks were measured twice [1].", found=[paper("A", "a")],
                             gap=[paper("C", "c")], verdicts={"Tasks were measured twice.": "AC"})
    assert len(searches) == 2  # the question and its one part; supported by [1], so no second look

    saved, _, searches = run(tmp_path, monkeypatch, draft="Tasks were measured twice.", found=[paper("A", "a")],
                             gap=[paper("C", "c")], verdicts={"Tasks were measured twice.": "AC"})
    assert searches[2] == ["tasks", "measured", "twice"]
    [claim] = saved.turns[0].blocks[0].claims
    assert (claim.mark, claim.cites, saved.sources[1].title) == ("weak", [2], "C")


def test_an_unclear_check_never_counts_as_support(tmp_path):
    r = engine.Research(tmp_path, Report(title="q", mode="quick"), lambda e: None, None,
                        lambda js: FakeModel(responder=lambda m: AIMessage("Yes, supported!")), FakeEmbeddings())
    claim = Claim(text="x", cites=[1])
    asyncio.run(r._check(claim, [paper("A", "a")]))
    assert claim.mark == "unsupported" and claim.why == "The check gave no clear answer."


def test_sections_do_not_share_sources(tmp_path, monkeypatch):
    monkeypatch.setitem(engine.BUDGETS, "deep", engine.Budget(2, 10, 1, 0))
    seen = []

    def reply(messages):
        text = messages[-1].text
        if "smaller question(s)" in text:
            return AIMessage('{"parts": [{"question": "P1", "search": "x"}, {"question": "P2", "search": "y"}]}')
        if "Passages:" in text:
            seen.append(text.split("Passages:\n[")[1][0])
        return AIMessage("Something [1].")

    async def search(_searcher, words, rows):
        return [paper("A", "a"), paper("B", "b")]

    monkeypatch.setattr(sources, "SEARCH", {"arxiv": search})
    r = Report(title="q", mode="deep")
    asyncio.run(engine.Research(tmp_path, r, lambda e: None, None, lambda js: FakeModel(responder=reply),
                                FakeEmbeddings()).turn("q"))
    assert seen == ["1", "2"] and [b.text for b in r.turns[0].blocks if b.type == "heading"] == ["P1", "P2"]


def test_follow_up_keeps_source_numbers(tmp_path, monkeypatch):
    first, *_ = run(tmp_path, monkeypatch, draft="One [1].", found=[paper("A", "a"), paper("B", "b")])
    before = {s.title: s.n for s in first.sources}
    second, *_ = run(tmp_path, monkeypatch, draft="Two [3].", found=[paper("B", "b"), paper("C", "c")], old=first)
    assert {s.title: s.n for s in second.sources} == {**before, "C": 3}
    assert len(second.turns) == 2 and [x["id"] for x in report.listing(tmp_path)] == [first.id]


def test_a_follow_up_about_a_numbered_source_gets_that_source_first(tmp_path, monkeypatch):
    monkeypatch.setitem(engine.BUDGETS, "quick", engine.Budget(1, 10, 2, 0))
    seen = []

    def reply(messages):
        text = messages[-1].text
        if "smaller question(s)" in text:
            assert "[2] B" in text
            return AIMessage('{"parts": [{"question": "What does B find?", "search": "x"}], "about": [2, 99]}')
        if "Passages:" in text:
            seen.append(text.split("Passages:\n")[1][:5])
        return AIMessage("Something [2].")

    async def search(_searcher, words, rows):
        return [paper(t, t) for t in "CDEFGH"]

    monkeypatch.setattr(sources, "SEARCH", {"arxiv": search})
    r = Report(title="q", mode="quick", sources=[paper("A", "a"), paper("B", "b")], turns=[Turn(question="q")])
    r.sources[0].n, r.sources[1].n = 1, 2
    asyncio.run(engine.Research(tmp_path, r, lambda e: None, None, lambda js: FakeModel(responder=reply),
                                FakeEmbeddings()).turn("Tell me more about the second paper"))
    assert seen == ["[2] B"] and [s.n for s in r.sources] == [1, 2, 3]


def test_a_quick_answer_keeps_the_whole_question_and_gives_the_library_a_place(tmp_path, monkeypatch):
    monkeypatch.setitem(engine.BUDGETS, "quick", engine.Budget(1, 10, 2, 0))
    prompts = []

    def reply(messages):
        text = messages[-1].text
        prompts.append(text)
        if "smaller question(s)" in text:
            return AIMessage('{"parts": [{"question": "Only half?", "search": "x"}]}')
        return AIMessage("Something [1].")

    class ByLetter(FakeEmbeddings):  # A is closest, then B, C, D
        async def aembed_documents(self, texts):
            return [[1.0, "ABCD".find(t[17]) / 9 if t.startswith("search_document") else 0.0] for t in texts]

    own = paper("C", "mine")
    own.kind = "library"

    async def search(_searcher, words, rows):
        return [paper("D", "d"), own, paper("B", "b"), paper("A", "a")]

    monkeypatch.setattr(sources, "SEARCH", {"arxiv": search})
    r = Report(title="q", mode="quick")
    asyncio.run(engine.Research(tmp_path, r, lambda e: None, None, lambda js: FakeModel(responder=reply), ByLetter()).turn("Both halves?"))
    assert "Question: Both halves?" in next(p for p in prompts if "Passages:" in p)
    assert [s.title for s in r.sources] == ["A", "B", "C"]


def test_a_part_without_an_answer_becomes_a_note_and_not_a_claim(tmp_path, monkeypatch):
    monkeypatch.setitem(engine.BUDGETS, "deep", engine.Budget(2, 10, 1, 0))

    def reply(messages):
        text = messages[-1].text
        if "smaller question(s)" in text:
            return AIMessage('{"parts": [{"question": "P1", "search": "x"}, {"question": "P2", "search": "y"}]}')
        if "Does the passage state the claim?" in text:
            return AIMessage('{"why": "", "supports": true}')
        return AIMessage("NO ANSWER" if "Question: P1" in text else "Something [2].")

    async def search(_searcher, words, rows):
        return [paper(t, t) for t in "AB"]

    monkeypatch.setattr(sources, "SEARCH", {"arxiv": search})
    r = Report(title="q", mode="deep")
    asyncio.run(engine.Research(tmp_path, r, lambda e: None, None, lambda js: FakeModel(responder=reply), FakeEmbeddings()).turn("q"))
    turn = r.turns[0]
    assert [b.text for b in turn.blocks if b.type == "heading"] == ["P2"]
    assert turn.notes == ["The sources found do not answer this: P1"]


def test_report_ids_cannot_leave_the_folder(tmp_path):
    for bad in ("../secret", "0" * 11, "C:/Windows/win.ini", ""):
        with pytest.raises(ValueError, match="nothing is saved"):
            report.load(tmp_path, bad)


def test_bibtex_escapes_text():
    r = Report(title="q", mode="quick", sources=[parse_crossref(CROSSREF)[0]])
    r.sources[0].n = 1
    r.sources[0].title = "100% {real}\\input"
    text = report.bibtex(r)
    assert text.startswith("@article{example_1,") and "100\\% \\{real\\}\\textbackslash{}input" in text
    assert "Journal of Examples \\& Tests" in text and "doi = {10.0000/b}" in text


@pytest.fixture
def api(tmp_path, monkeypatch):
    workspace.create("lab", tmp_path / "files", base=tmp_path, purpose="research")
    monkeypatch.setattr(engine, "embeddings", lambda name: FakeEmbeddings())
    monkeypatch.setattr(Api, "readiness", lambda self, service: "Ready")
    pushes = Pushes()
    return Api(tmp_path, pushes), pushes


def test_bridge_runs_a_question_and_reopens_it(api, monkeypatch):
    app, pushes = api

    async def search(_searcher, words, rows):
        return [paper("A", "a")]

    monkeypatch.setattr(sources, "SEARCH", {"arxiv": search})
    monkeypatch.setattr(engine, "local_model", lambda js: FakeModel(
        responder=lambda m: AIMessage('{"why": "", "supports": true}' if js else "A says this [1].")))
    run_id = app.research_start("lab", "What does A say?", "quick", "")
    done = pushes.wait("finished")
    assert (done["run"], done["status"], done["error"]) == (run_id, "done", None)
    [item] = app.research_reports("lab")
    assert item["title"] == "What does A say?"
    assert app.research_report("lab", item["id"])["turns"][0]["blocks"][0]["claims"][0]["mark"] == "weak"
    assert "A says this." in app.research_export("lab", item["id"], "markdown")
    with pytest.raises(ValueError, match="nothing is saved"):
        app.research_report("lab", "../workspace")


def test_stop_keeps_the_sources_but_not_the_draft(api, monkeypatch):
    app, pushes = api

    async def search(_searcher, words, rows):
        return [paper("A", "a")]

    monkeypatch.setattr(sources, "SEARCH", {"arxiv": search})
    monkeypatch.setattr(engine, "local_model", lambda js: FakeModel(responder=lambda m: AIMessage("A [1]."), delay=0 if js else 30))
    run_id = app.research_start("lab", "What does A say?", "quick", "")
    while pushes.wait("research")["event"].get("stage") != "write":
        pass
    app.stop_run(run_id)
    assert pushes.wait("finished", 10)["status"] == "stopped"
    sent = [m["event"]["report"] for m in pushes.items if m.get("event", {}).get("type") == "report"]
    assert [r["status"] for r in sent] == ["stopped"]
    [item] = app.research_reports("lab")
    saved = app.research_report("lab", item["id"])
    assert item["status"] == "stopped" and saved["turns"][0]["blocks"] == [] and saved["sources"][0]["title"] == "A"


def test_no_internet_says_so(api, monkeypatch):
    app, pushes = api

    async def search(_searcher, words, rows):
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(sources, "SEARCH", {"arxiv": search})
    monkeypatch.setattr(engine, "local_model", lambda js: FakeModel(responder=lambda m: AIMessage("{}")))
    app.research_start("lab", "Anything?", "quick", "")
    done = pushes.wait("finished")
    assert done["status"] == "failed" and "internet connection" in done["error"]


# ------------------------------------------------------------------ library and web


def pdf(*pages: str) -> bytes:
    """A small PDF with one line of text on each page."""
    objects = ["<</Type/Catalog/Pages 2 0 R>>",
               f"<</Type/Pages/Count {len(pages)}/Kids[{' '.join(f'{4 + 2 * i} 0 R' for i in range(len(pages)))}]>>",
               "<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"]
    for i, text in enumerate(pages):
        objects.append(f"<</Type/Page/Parent 2 0 R/MediaBox[0 0 600 800]/Resources<</Font<</F 3 0 R>>>>/Contents {5 + 2 * i} 0 R>>")
        stream = f"BT /F 12 Tf 20 700 Td ({text}) Tj ET"
        objects.append(f"<</Length {len(stream)}>>stream\n{stream}\nendstream")
    out, offsets = "%PDF-1.4\n", []
    for i, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj{body}endobj\n"
    table = "".join(f"{o:010d} 00000 n \n" for o in offsets)
    return (f"{out}xref\n0 {len(objects) + 1}\n0000000000 65535 f \n{table}"
            f"trailer<</Size {len(objects) + 1}/Root 1 0 R>>\nstartxref\n{len(out)}\n%%EOF").encode()


@pytest.fixture
def shelf(tmp_path):
    root = tmp_path / "library"
    root.mkdir()
    (root / "paper.pdf").write_bytes(pdf("Tasks were measured three times in the first example study.",
                                         "Tasks were measured three times in the second example study."))
    (root / "broken.pdf").write_bytes(b"not a pdf")
    (root / "skip.exe").write_bytes(b"MZ")
    return tmp_path


def test_two_pages_of_one_pdf_are_only_one_witness(shelf, monkeypatch):
    saved, *_ = run(shelf, monkeypatch, draft="Tasks were measured [1, 2].", verdicts={"Tasks were measured.": "p"})
    assert [(s.kind, s.title, s.n) for s in saved.sources] == [("library", "paper.pdf", 1), ("library", "paper.pdf", 2)]
    assert {s.venue for s in saved.sources} == {"page 1", "page 2"}
    claim = saved.turns[0].blocks[0].claims[0]
    assert (claim.mark, claim.cites) == ("weak", [1, 2])
    assert saved.turns[0].notes == ["No readable text in these library files: broken.pdf."]


def test_a_library_file_is_read_once_until_it_changes(shelf, monkeypatch):
    run(shelf, monkeypatch, draft="x")
    monkeypatch.setattr(library, "_parts", lambda path: [("", "new text " * 10)] if path.name == "note.md" else 1 / 0)
    (shelf / "library" / "note.md").write_text("changed", encoding="utf-8")
    index, _ = library.update(shelf)
    assert index["paper.pdf"]["vectors"] and index["note.md"]["vectors"] is None


def test_chunks_lose_no_words():
    text = "One sentence with several words in it. " * 100 + "x" * 4000
    got = library.chunks(text)
    assert max(map(len, got)) <= sources.MAX_PASSAGE
    assert "".join(got).replace(" ", "") == text.replace(" ", "")


@pytest.mark.parametrize("url", ["http://127.0.0.1:11434/api/tags", "http://localhost/", "http://192.168.1.1/", "http://[::1]/",
                                 "http://169.254.169.254/latest", "file:///C:/Windows/win.ini", "https:///x"])
def test_pages_on_this_pc_or_the_home_network_are_not_read(url):
    def answer(request):
        raise AssertionError("asked")

    async def go(start):
        async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as client:
            return await web.read(client, start)

    assert asyncio.run(go(url)) == ""


def test_a_redirect_to_a_private_address_is_refused():
    asked = []

    def answer(request):
        asked.append(str(request.url))
        return httpx.Response(302, headers={"location": "http://127.0.0.1:11434/api/tags"})

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as client:
            return await web.read(client, "http://93.184.215.14/")

    assert asyncio.run(go()) == "" and asked == ["http://93.184.215.14/"]


@pytest.mark.parametrize("text, kept", [("Real text about tasks. " * 30, True), ("Checking your browser.", False)])
def test_a_page_is_read_as_plain_text(text, kept):
    body = f"<html><body><nav>Menu</nav><article><p>{text}</p><script>alert(1)</script></article></body></html>"

    async def go():
        transport = httpx.MockTransport(lambda r: httpx.Response(200, html=body))
        async with httpx.AsyncClient(transport=transport) as client:
            return await web.read(client, "http://93.184.215.14/")

    got = asyncio.run(go())
    assert bool(got) == kept and "alert" not in got and "<" not in got


def test_web_results_give_a_passage_and_arxiv_goes_through_its_api(tmp_path, monkeypatch):
    stopped, asked = [], []

    async def nothing():
        pass

    async def find(query):
        asked.append(query)
        return [{"url": "https://arxiv.org/pdf/0000.00001v1", "title": "in a browser"},
                {"url": "https://example.org/page", "title": "A <b>page</b>", "content": "short", "publishedDate": "2025-02-01"},
                {"url": "https://example.org/dead", "title": "Dead page", "content": "The short text of a dead page."}]

    async def read(_client, url):
        if "dead" in url:
            raise httpx.ReadTimeout("slow")
        return "The page has one long enough sentence about tasks that were measured."

    class Papers:
        client = None

        async def arxiv_ids(self, ids):
            asked.append(ids)
            return parse_arxiv(ARXIV)

    for name, value in {"problem": lambda: None, "start": nothing, "stop": lambda: stopped.append(1), "find": find, "read": read}.items():
        monkeypatch.setattr(web, name, value)
    monkeypatch.setattr(sources, "SEARCH", {})
    r = Report(title="q", mode="quick")
    asyncio.run(engine.Research(tmp_path, r, lambda e: None, Papers(), lambda js: FakeModel(
        responder=lambda m: AIMessage("No [1].")), FakeEmbeddings()).turn("Which tasks were measured?"))
    assert asked[:2] == ["Which tasks were measured?", ["0000.00001"]] and len(asked) == 2 and stopped == [1]
    got = {s.title: s for s in r.sources}
    assert got["Example paper A"].kind == "paper" and got["Dead page"].passage == "The short text of a dead page."
    assert (got["A page"].year, got["A page"].venue, got["A page"].passage[:12]) == (2025, "example.org", "The page has")


def test_the_search_container_is_locked_down():
    for flag in ("--read-only", "--cap-drop ALL", "no-new-privileges", "--user searxng", "--pull never", "@sha256:"):
        assert flag in web.START
    command = web.START.split("exec docker run")[1]
    assert " -p " not in command and "--publish" not in command and "/mnt/" not in command
