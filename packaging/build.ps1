# Build the one-folder Windows app into dist\CitrusDesk\ and zip it.
# Run from the repo root with the venv active:  .\packaging\build.ps1
# The UI bundle in citrusdesk\app\ui is committed; rebuild it first if you changed ui\.
python -m PyInstaller packaging\citrusdesk.spec --noconfirm --clean
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed (exit $LASTEXITCODE)" }
$ErrorActionPreference = "Stop"
$version = (python -c "import citrusdesk; print(citrusdesk.__version__)").Trim()
$zip = "dist\CitrusDesk-$version-windows.zip"
Compress-Archive -Path dist\CitrusDesk -DestinationPath $zip -Force
Write-Host "Built: dist\CitrusDesk\CitrusDesk.exe, dist\CitrusDesk\citrusdesk-cli.exe and $zip"
