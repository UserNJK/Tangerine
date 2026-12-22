import os
import subprocess
import sys

import pytest

import citrusdesk
from citrusdesk.cli import main


def test_version_string():
    assert citrusdesk.__version__ == "0.0.1"


def test_cli_version(capsys):
    with pytest.raises(SystemExit) as exit_info:
        main(["--version"])
    assert exit_info.value.code == 0
    assert "citrusdesk 0.0.1" in capsys.readouterr().out


def test_module_entry_point():
    out = subprocess.run(
        [sys.executable, "-m", "citrusdesk", "--version"], capture_output=True, text=True, check=True
    )
    assert out.stdout.strip() == "citrusdesk 0.0.1"


@pytest.mark.skipif(
    sys.platform != "win32" or not __import__("os").environ.get("CITRUSDESK_GUI_TESTS"),
    reason="opens a real window; set CITRUSDESK_GUI_TESTS=1 on Windows",
)
def test_desktop_bridge_selftest(tmp_path):
    out = tmp_path / "selftest.txt"
    subprocess.run(
        [sys.executable, "-m", "citrusdesk.app.app", "--selftest", str(out), "--home", str(tmp_path)],
        timeout=60, check=True,
    )
    assert out.read_text(encoding="utf-8") == "0.0.1 ui WinVaultKeyring web pdf"  # bridge works, React rendered


def test_runs_are_never_uploaded_to_langsmith():
    names = ("LANGSMITH_TRACING_V2", "LANGSMITH_TRACING", "LANGCHAIN_TRACING_V2", "LANGCHAIN_TRACING")
    code = "import citrusdesk; from langsmith.utils import tracing_is_enabled; print(tracing_is_enabled())"
    done = subprocess.run([sys.executable, "-c", code], env={**os.environ, **dict.fromkeys(names, "true")},
                          capture_output=True, text=True, check=True)
    assert done.stdout.strip() == "False"
