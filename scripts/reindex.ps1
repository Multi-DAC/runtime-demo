# Distil today's and yesterday's session transcripts into memory/sessions/, then rebuild the index.
# Where the home is comes from the environment or .env (body/paths.py).
$Runtime = Split-Path -Parent $PSScriptRoot
$env:PYTHONUTF8 = "1"
$py = Join-Path $Runtime ".venv\Scripts\python.exe"
& $py (Join-Path $Runtime "memory_mcp\sessions.py") (Get-Date).ToString("yyyy-MM-dd")
& $py (Join-Path $Runtime "memory_mcp\sessions.py") (Get-Date).AddDays(-1).ToString("yyyy-MM-dd")
& $py (Join-Path $Runtime "memory_mcp\index.py") build
exit $LASTEXITCODE
