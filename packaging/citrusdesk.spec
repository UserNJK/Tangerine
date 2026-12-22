# PyInstaller spec: one-folder build with two programs sharing one folder.
#   dist/CitrusDesk/CitrusDesk.exe      desktop app (no console window)
#   dist/CitrusDesk/citrusdesk-cli.exe  console app
# Windows file names ignore case, so the console program can't be called
# citrusdesk.exe next to CitrusDesk.exe.
# Build:  pyinstaller packaging/citrusdesk.spec --noconfirm

from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files

root = Path(SPECPATH).parent
risk = root / "citrusdesk" / "risk"
risk_files = [(str(risk / "ps_helper.ps1"), "citrusdesk/risk"), (str(risk / "rules.toml"), "citrusdesk/risk")]
# copied into the sandbox as a plain file, so it must be on disk next to the programs
risk_files += [(str(p), f"citrusdesk/skills/{p.parent.name}") for p in (root / "citrusdesk" / "skills").glob("*/SKILL.md")]
risk_files.append((str(root / "citrusdesk" / "roe" / "runtests.py"), "citrusdesk/roe"))
assets = [(str(root / "citrusdesk" / "app" / "ui"), "citrusdesk/app/ui"), *risk_files,
          *collect_data_files("trafilatura")]  # its settings.cfg; without it no web page can be read

gui_a = Analysis([str(root / "packaging" / "gui_entry.py")], pathex=[str(root)], datas=assets,
                 hiddenimports=["citrusdesk.risk.rules", "citrusdesk.risk.approve", "citrusdesk.risk.codescan"])
runtime_imports = ["citrusdesk.runtime.run", "citrusdesk.runtime.compiler", "aiosqlite",
                   "langgraph.checkpoint.sqlite.aio", "langchain_ollama", "keyring.backends.Windows",
                   "citrusdesk.runtime.pyrun"]
cli_a = Analysis([str(root / "packaging" / "cli_entry.py")], pathex=[str(root)], datas=risk_files,
                 hiddenimports=runtime_imports)

gui_pyz = PYZ(gui_a.pure)
cli_pyz = PYZ(cli_a.pure)

icon = str(root / "packaging" / "citrusdesk.ico")  # Windows also uses the exe's icon for the app window
gui_exe = EXE(gui_pyz, gui_a.scripts, exclude_binaries=True, name="CitrusDesk", console=False, icon=icon)
cli_exe = EXE(cli_pyz, cli_a.scripts, exclude_binaries=True, name="citrusdesk-cli", console=True, icon=icon)

COLLECT(
    gui_exe, gui_a.binaries, gui_a.datas,
    cli_exe, cli_a.binaries, cli_a.datas,
    name="CitrusDesk",
)
