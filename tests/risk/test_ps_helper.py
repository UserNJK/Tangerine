import pytest

from citrusdesk.risk.ps_parser import HelperUnavailable, PowerShellHelper
from tests.risk.conftest import needs_powershell

pytestmark = needs_powershell


def test_ping_and_parse(helper):
    r = helper.parse("Get-ChildItem -Path C:\\x | Remove-Item -Recurse")
    assert r["ok"] is True
    names = [c["resolved"] for c in r["commands"]]
    assert names == ["Get-ChildItem", "Remove-Item"]


@pytest.mark.parametrize(("alias", "real"), [("iwr", "Invoke-WebRequest"), ("del", "Remove-Item"),
                                              ("ls", "Get-ChildItem"), ("iex", "Invoke-Expression")])
def test_aliases_resolve(helper, alias, real):
    assert helper.parse(alias)["commands"][0]["resolved"] == real


def test_parse_error_is_reported(helper):
    r = helper.parse("echo (\"unclosed")
    assert r["ok"] is False and r["errors"]


def test_dynamic_invoke_is_marked(helper):
    r = helper.parse("& $foo")
    assert r["commands"][0]["dynamic"] is True


def test_members_and_types(helper):
    r = helper.parse("[Convert]::FromBase64String('aGk=')")
    assert any(m["member"] == "FromBase64String" for m in r["members"])


def test_signature_of_a_windows_program(helper):
    import os
    sig = helper.signature(os.path.join(os.environ["SystemRoot"], "System32", "notepad.exe"))
    assert sig["status"] == "Valid"
    assert sig["os_binary"] is True


def test_restarts_after_being_killed():
    h = PowerShellHelper(timeout=20)
    try:
        h.parse("Get-Date")
        h._proc.kill()
        h._proc.wait()
        # the first request may notice the dead process; either way the next one works
        try:
            h.parse("Get-Date")
        except HelperUnavailable:
            pass
        assert h.parse("Get-Date")["ok"] is True
    finally:
        h.close()


def test_timeout_raises_and_kills():
    h = PowerShellHelper(timeout=20)
    try:
        h.parse("Get-Date")  # started
        import queue
        h._lines = queue.Queue()  # answers now go nowhere, like a stuck helper
        h.timeout = 0.5
        with pytest.raises(HelperUnavailable):
            h.parse("Get-Date")
        assert not h.alive()
    finally:
        h.close()


def test_missing_powershell():
    h = PowerShellHelper(exe=None)
    h.exe = None
    with pytest.raises(HelperUnavailable):
        h.parse("Get-Date")
