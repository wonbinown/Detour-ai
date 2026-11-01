# DETOUR AI를 로그인 모드로 켠다(D-041). 로컬 연구 도구(로그인 없음)로 쓰려면 이 스크립트 대신
#   .venv\Scripts\python.exe -m src.web_app
# 사용:
#   .\start_service.ps1                         # http://127.0.0.1:5000, 로그인·가입이 보인다
#   .\start_service.ps1 -Owner me@example.com   # 그 계정을 관리자로: 사이트 심사·제공 검토, '이 컴퓨터의 기록'을 내 공간으로 연결
# 서명 키는 처음 한 번 만들어 .detour_secret에 두고 화면에 출력하지 않는다(Git에 올리지 않음).
param([string]$Owner = "")

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$keyFile = Join-Path $PSScriptRoot ".detour_secret"
if (-not (Test-Path $keyFile)) {
    $bytes = New-Object byte[] 48
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    [Convert]::ToBase64String($bytes) | Set-Content -NoNewline -Encoding ascii $keyFile
}
$env:DETOUR_AUTH = "on"
$env:DETOUR_SECRET_KEY = (Get-Content -Raw $keyFile).Trim()
if ($Owner) {
    $env:DETOUR_PLATFORM_ADMINS = $Owner
    $env:DETOUR_LOCAL_OPERATORS = $Owner
}
$env:PYTHONIOENCODING = "utf-8"
Write-Host "DETOUR AI (로그인 모드) → http://127.0.0.1:5000"
& "$PSScriptRoot\.venv\Scripts\python.exe" -m src.web_app
