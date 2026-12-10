# Set up Britannia Relit Voice Studio on Windows.
#
#     Right-click setup.ps1 > Run with PowerShell
#
# Installs uv (a Python installer) when it is missing, then a private Python
# with everything the studio needs in .venv\ next to this file. Nothing else
# on the system is changed. Run it again to update; it is safe to repeat.
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Host '== Installing uv (https://docs.astral.sh/uv/)'
    powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
    $env:Path = "$env:USERPROFILE\.local\bin;$env:Path"
}

Write-Host '== Python 3.12 in .venv'
uv venv --python 3.12 --allow-existing .venv
if ($LASTEXITCODE) { throw 'uv venv failed' }

if (Get-Command nvidia-smi -ErrorAction SilentlyContinue) {
    Write-Host '== PyTorch for NVIDIA (CUDA 12.8)'
    uv pip install --python .venv torch torchaudio --index-url https://download.pytorch.org/whl/cu128
} else {
    Write-Host '!! No NVIDIA card found (nvidia-smi is missing). Installing the CPU build:'
    Write-Host '!! it works, but making the whole game''s voices this way takes weeks.'
    uv pip install --python .venv torch torchaudio --index-url https://download.pytorch.org/whl/cpu
}
if ($LASTEXITCODE) { throw 'installing PyTorch failed' }

Write-Host '== The voice models'' libraries and the studio'
uv pip install --python .venv -e .
if ($LASTEXITCODE) { throw 'installing the studio failed' }

Write-Host ''
.venv\Scripts\python -m relit_voices check
Write-Host ''
Write-Host 'Done. Next, in this folder:  .\voices extract --game "C:\path\to\ULTIMA7"'
Write-Host '                        or:  double-click "Voice Studio.cmd"'
Read-Host 'Press Enter to close'
