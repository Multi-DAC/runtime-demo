# Sync everything now: commit + push the self tree and the runtime, push any repository that is ahead.
# The body does this nightly on its own (drive "nightly-sync") and pushes the self tree after every breath.
$Runtime = Split-Path -Parent $PSScriptRoot
$env:PYTHONUTF8 = "1"
& (Join-Path $Runtime ".venv\Scripts\python.exe") (Join-Path $Runtime "body\sync.py") nightly
exit $LASTEXITCODE
