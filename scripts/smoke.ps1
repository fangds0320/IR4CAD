$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root '.venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $python)) { throw 'Create .venv and install pip install -e ".[cad,dev]" first' }
& $python -m pytest -q
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $python -m ir4cad run (Join-Path $root 'examples/plate_hole.ir.json') --output (Join-Path $root 'runs/smoke_plate') --backends cadquery freecad
exit $LASTEXITCODE
