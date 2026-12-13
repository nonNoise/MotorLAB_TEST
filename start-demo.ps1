param([int]$Port = 8876)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$demoPython = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $demoPython)) {
    throw 'README.mdのセットアップ手順で仮想環境を作成してください。'
}
Write-Host "MotorLab DEMO: http://127.0.0.1:$Port  (終了: Ctrl+C)"
& $demoPython -m motorlab --port $Port
