import pytest

from citrusdesk.risk.approve import Answer, Elevator, Gate, NotApproved, Request, uac_argv
from citrusdesk.risk.audit import AuditError, AuditLog, read
from citrusdesk.risk.rules import RiskResult


def _risk(level, score):
    return RiskResult(command="x", score=score, level=level, reasons=["r"])


class Asker:
    def __init__(self, *answers):
        self.answers = list(answers)
        self.asked = []

    def __call__(self, req):
        self.asked.append(req)
        return self.answers.pop(0)


def gate(tmp_path, asker, setting="by_risk"):
    return Gate(AuditLog(tmp_path / "audit.jsonl"), asker, setting=setting)


def test_read_runs_without_asking(tmp_path):
    a = Asker()
    g = gate(tmp_path, a)
    assert g.check(Request("file_read", "read", "read a.txt", command="cat a.txt")) == "cat a.txt"
    assert a.asked == []
    assert read(g.audit.path)[0]["by"] == "setting"


def test_send_always_asks_even_with_never(tmp_path):
    a = Asker(Answer("approved", always=True))
    g = gate(tmp_path, a, setting="never")
    g.check(Request("gmail_send", "send", "email Dana", target="dana@example.com"))
    g2 = Asker(Answer("approved"))
    g.prompter = g2
    g.check(Request("gmail_send", "send", "email Dana again", target="dana@example.com"))
    assert len(g2.asked) == 1  # "always" was not kept for send
    events = [e["event"] for e in read(g.audit.path)]
    assert events.count("send") == 2


def test_high_and_critical_are_one_time(tmp_path):
    a = Asker(Answer("approved", always=True), Answer("approved", always=True))
    g = gate(tmp_path, a, setting="never")
    for _ in range(2):
        g.check(Request("shell", "exec", "run", command="x", risk=_risk("critical", 90)))
    assert len(a.asked) == 2
    assert "shell" not in g.allowed_always


def test_always_allow_for_medium(tmp_path):
    a = Asker(Answer("approved", always=True))
    g = gate(tmp_path, a)
    g.check(Request("file_write", "write", "write a"))
    g.check(Request("file_write", "write", "write b"))
    assert len(a.asked) == 1


def test_edited_command_is_returned_and_logged(tmp_path):
    a = Asker(Answer("edited", edited_command="Remove-Item .\\a.txt"))
    g = gate(tmp_path, a)
    out = g.check(Request("shell", "exec", "run", command="Remove-Item C:\\a.txt", risk=_risk("high", 60)))
    assert out == "Remove-Item .\\a.txt"
    approval = [e for e in read(g.audit.path) if e["event"] == "approval"][0]
    assert approval["result"] == "edited" and approval["edited_command"] == "Remove-Item .\\a.txt"


def test_rejected_does_not_run(tmp_path):
    g = gate(tmp_path, Asker(Answer("rejected")))
    with pytest.raises(NotApproved):
        g.check(Request("shell", "exec", "run", command="x", risk=_risk("high", 60)))
    assert [e["event"] for e in read(g.audit.path)] == ["risk_check", "approval"]


def test_exec_without_score_is_high(tmp_path):
    a = Asker(Answer("approved"))
    gate(tmp_path, a).check(Request("shell", "exec", "run", command="x"))
    assert a.asked[0].level == "high"


def test_gate_stops_when_log_fails(tmp_path):
    blocker = tmp_path / "f"
    blocker.write_text("x")
    g = Gate(AuditLog(blocker / "a.jsonl"), Asker())
    with pytest.raises(AuditError):
        g.check(Request("file_read", "read", "read"))


def test_admin_needs_exact_approval_and_is_one_time(tmp_path):
    calls = []
    e = Elevator(AuditLog(tmp_path / "a.jsonl"), runner=lambda argv: calls.append(argv) or 0)
    with pytest.raises(NotApproved):
        e.run("Set-Service x -StartupType Manual")
    e.approve("Set-Service x -StartupType Manual")
    with pytest.raises(NotApproved):
        e.run("Set-Service y -StartupType Manual")  # a different command
    assert e.run("Set-Service x -StartupType Manual") == 0
    with pytest.raises(NotApproved):
        e.run("Set-Service x -StartupType Manual")  # used up
    assert len(calls) == 1
    assert "-Verb RunAs" in calls[0][-1]
    log = read(tmp_path / "a.jsonl")
    admin = [x for x in log if x["event"] == "admin_action"]
    assert [x["result"] for x in admin] == ["requested", "ok"]
    assert admin[1]["exit_code"] == 0


def test_admin_failure_exit_code_logged(tmp_path):
    e = Elevator(AuditLog(tmp_path / "a.jsonl"), runner=lambda argv: 1223)  # UAC cancelled
    e.approve("x")
    assert e.run("x") == 1223
    assert read(tmp_path / "a.jsonl")[-1]["result"] == "failed"


def test_uac_quotes_single_quotes():
    argv = uac_argv("Write-Output 'it''s'")
    assert argv[0] == "powershell.exe"
    assert "''" in argv[-1]
