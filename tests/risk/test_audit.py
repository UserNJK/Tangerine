import json

import pytest

from citrusdesk.risk.audit import EVENT_TYPES, AuditError, AuditLog, read, verify


@pytest.mark.parametrize("event", sorted(EVENT_TYPES))
def test_each_event_type_is_written(tmp_path, event):
    log = AuditLog(tmp_path / "audit.jsonl")
    log.record(event, run_id="r1", container_id="c1", result="ok", detail="x")
    [entry] = read(log.path)
    assert entry["event"] == event
    assert entry["run_id"] == "r1" and entry["container_id"] == "c1" and entry["result"] == "ok"
    assert entry["time"]


def test_unknown_event_is_refused(tmp_path):
    with pytest.raises(AuditError):
        AuditLog(tmp_path / "a.jsonl").record("whatever", result="ok")


def test_secret_values_are_refused(tmp_path):
    with pytest.raises(AuditError):
        AuditLog(tmp_path / "a.jsonl").record("credential_use", result="ok", name="gh", value="hunter2")


def test_chain_verifies_and_survives_reopen(tmp_path):
    path = tmp_path / "a.jsonl"
    for i in range(3):
        AuditLog(path).record("risk_check", result=str(i))  # a new object each time re-reads the tail
    assert verify(path) == []


def test_tampering_is_found(tmp_path):
    path = tmp_path / "a.jsonl"
    log = AuditLog(path)
    for i in range(4):
        log.record("approval", result="approved", n=i)
    lines = path.read_text(encoding="utf-8").splitlines()
    entry = json.loads(lines[1])
    entry["result"] = "rejected"
    lines[1] = json.dumps(entry)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert verify(path)  # line 3 no longer matches

    del lines[2]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert verify(path)


def test_no_log_no_action(tmp_path):
    """If the log can't be written, the action does not run."""
    blocker = tmp_path / "not-a-folder"
    blocker.write_text("x")
    log = AuditLog(blocker / "audit.jsonl")  # parent is a file, so writing fails
    ran = []

    def action():
        log.record("admin_action", result="requested", command="x")
        ran.append(True)

    with pytest.raises(AuditError):
        action()
    assert ran == []
