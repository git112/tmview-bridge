$ErrorActionPreference = "Stop"
Remove-Item -Recurse -Force package, function.zip -ErrorAction SilentlyContinue
$python = if ($env:BUILD_PYTHON) { $env:BUILD_PYTHON } else { "python" }
& $python -m pip install -r requirements.txt -t package --platform manylinux2014_x86_64 --only-binary=:all: --python-version 3.12
if ($LASTEXITCODE -ne 0 -or -not (Test-Path package\requests)) { throw "pip install failed; set BUILD_PYTHON to a Python with pip" }
Copy-Item handler.py package\
Compress-Archive -Path package\* -DestinationPath function.zip -Force
Write-Host "Built function.zip"
