$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) {
    uv venv --python 3.12 .venv
    if ($LASTEXITCODE -ne 0) { throw 'Unable to create Python environment' }
}
& $python -c "import fastapi, uvicorn, jinja2, itsdangerous, multipart, pypdf, pdfplumber, pypdfium2, openpyxl, httpx, reportlab, PIL, dotenv, cryptography; raise SystemExit(0 if pypdf.__version__.startswith('6.') else 1)"
$needsInstall = $LASTEXITCODE -ne 0
if (-not $needsInstall) {
    & $python -c "from dotenv import load_dotenv; import os, importlib; load_dotenv('.env', interpolate=False); any(os.getenv(k,'').startswith(('postgres:', 'postgresql:')) for k in ('DATABASE_URL','PROCUREMENT_SQL')) and importlib.import_module('psycopg'); os.getenv('GMAIL_CLIENT_ID') and importlib.import_module('google.auth.transport.requests')"
    $needsInstall = $LASTEXITCODE -ne 0
}
if ($needsInstall) {
    uv pip install --python $python -r requirements.txt
    if ($LASTEXITCODE -ne 0) { throw 'Unable to install dependencies' }
}
# Add src/ to PYTHONPATH so uvicorn imports zamp_ap.app cleanly without editable install.
$env:PYTHONPATH = Join-Path $PSScriptRoot 'src'
Write-Host 'Invoice desk will be available at http://127.0.0.1:8765'
& $python -m uvicorn zamp_ap.app:app --host 127.0.0.1 --port 8765 --no-access-log

