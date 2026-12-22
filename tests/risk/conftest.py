import sys

import pytest

from citrusdesk.risk.ps_parser import PowerShellHelper, find_powershell

needs_powershell = pytest.mark.skipif(
    sys.platform != "win32" or find_powershell() is None, reason="needs Windows PowerShell 5.1"
)


@pytest.fixture(scope="session")
def helper():
    h = PowerShellHelper(timeout=20)
    yield h
    h.close()
