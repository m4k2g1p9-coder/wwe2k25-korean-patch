# WWE 2K25 한글패치 제거 (설치 때 만든 백업으로 원래 게임 파일 복원)
param([string]$GameDir)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
. (Join-Path $root 'tools\common.ps1')

$GameDir = Find-GameDir $GameDir
$py = Find-Python
if (-not $env:KOPATCH_TEST_FAKE_GAME -and (Get-Process -Name 'WWE2K25_x64' -ErrorAction SilentlyContinue)) { throw '게임이 실행 중입니다. 게임을 종료한 뒤 다시 실행하세요.' }
$bk = Join-Path $GameDir '_KoreanPatch_backup'
$files = @(Get-ChildItem -LiteralPath $bk -Filter '*.kobak' -ErrorAction SilentlyContinue)
if (-not $files) { Write-Host "복원할 백업이 없습니다 ($bk)."; exit 0 }
foreach ($f in $files) {
  $cake = Join-Path $GameDir ($f.Name -replace '\.kobak$', '')
  Write-Host "$($f.Name -replace '\.kobak$','') 복원 중..."
  & $py -I (Join-Path $root 'tools\cakepatch.py') restore --cake $cake --backup $f.FullName | Out-Null
  if ($LASTEXITCODE) { throw "복원 실패: $cake (Steam에서 게임 파일 무결성 확인으로 복구할 수 있습니다)" }
  Remove-Item -LiteralPath $f.FullName -Force
}
Remove-Item -LiteralPath $bk -Force -ErrorAction SilentlyContinue
& $py -I (Join-Path $root 'tools\kopatch_check.py') $GameDir (Join-Path $root 'data\manifest.tsv')
if ($LASTEXITCODE -eq 0) { Write-Host '원본 상태로 복원했습니다.' -ForegroundColor Green }
else { Write-Host '일부 파일이 원본과 다릅니다. Steam에서 게임 파일 무결성 확인을 실행하세요.' -ForegroundColor Yellow }
