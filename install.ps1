# WWE 2K25 한글패치 설치 (Steam 빌드 20915020 기준)
# 패치 파일은 설치하는 PC의 게임 파일로 직접 만듭니다 (게임 원본 데이터는 배포본에 들어 있지 않습니다).
# 사용법: 설치.bat 실행 또는  powershell -ExecutionPolicy Bypass -File install.ps1 [-GameDir "게임 폴더"]
param([string]$GameDir)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
. (Join-Path $root 'tools\common.ps1')

$GameDir = Find-GameDir $GameDir
$py = Find-Python
Write-Host "게임 폴더: $GameDir"
Write-Host "Python: $py"
if (-not $env:KOPATCH_TEST_FAKE_GAME -and (Get-Process -Name 'WWE2K25_x64' -ErrorAction SilentlyContinue)) { throw '게임이 실행 중입니다. 게임을 종료한 뒤 다시 실행하세요.' }

$manifest = Join-Path $root 'data\manifest.tsv'
$bk = Join-Path $GameDir '_KoreanPatch_backup'
Write-Host '설치 전 게임 파일 확인 중... (몇 분 걸릴 수 있습니다)'
& $py -I (Join-Path $root 'tools\kopatch_check.py') $GameDir $manifest
$state = $LASTEXITCODE
if ($state -eq 2) { Write-Host '이 버전의 한글패치가 이미 설치되어 있습니다.'; exit 0 }
$old = @(Get-ChildItem -LiteralPath $bk -Filter '*.kobak' -ErrorAction SilentlyContinue)
if ($old) {
  # an earlier version of the patch is installed: put the original files back first
  Write-Host '이전 버전 한글패치를 먼저 제거합니다...'
  foreach ($f in $old) {
    $cakeFile = Join-Path $GameDir ($f.Name -replace '\.kobak$', '')
    & $py -I (Join-Path $root 'tools\cakepatch.py') restore --cake $cakeFile --backup $f.FullName | Out-Null
    if ($LASTEXITCODE) { throw "이전 패치 제거 실패: $cakeFile (Steam에서 게임 파일 무결성 확인 후 다시 설치하세요)" }
    Remove-Item -LiteralPath $f.FullName -Force
  }
  & $py -I (Join-Path $root 'tools\kopatch_check.py') $GameDir $manifest
  $state = $LASTEXITCODE
}
if ($state -ne 0) { throw '게임 파일이 예상한 버전과 다릅니다. Steam에서 [게임 파일 무결성 확인] 후 다시 시도하세요.' }

$need = 1100MB
$drive = (Get-Item -LiteralPath $GameDir).PSDrive
if ($drive.Free -lt $need) { throw ('디스크 여유 공간이 부족합니다 (필요: 약 1.1GB, 현재: {0:N0}MB)' -f ($drive.Free / 1MB)) }

# build the patch files from this PC's game files
$work = Join-Path $GameDir '_KoreanPatch_build'
if (Test-Path -LiteralPath $work) { Remove-Item -LiteralPath $work -Recurse -Force }
New-Item -ItemType Directory $work | Out-Null
Write-Host '게임 파일로 한글 문자열표와 글꼴을 만드는 중... (몇 분 걸릴 수 있습니다)'
& $py -I (Join-Path $root 'tools\kobuild.py') $GameDir $root $work
if ($LASTEXITCODE) { Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue; throw '패치 파일 생성 실패' }

if (-not (Test-Path -LiteralPath $bk)) { New-Item -ItemType Directory $bk | Out-Null }
$rows = Import-Csv -LiteralPath (Join-Path $work 'manifest.tsv') -Delimiter "`t"
$done = @()
try {
  foreach ($cake in '03', '01', '62') {
    $cakeFile = Join-Path $GameDir "bakedfile$cake.cak"
    $args1 = @('-I', (Join-Path $root 'tools\cakepatch.py'), 'inplace', '--cake', $cakeFile,
               '--backup', (Join-Path $bk "bakedfile$cake.cak.kobak"), '--oodle', (Join-Path $GameDir 'oo2core_9_win64.dll'))
    $n = 0
    foreach ($r in ($rows | Where-Object { $_.cake -eq $cake })) {
      $args1 += @('--replace', ('{0}={1}' -f $r.asset, $r.local)); $n++
    }
    Write-Host "bakedfile$cake.cak 패치 중 (${n}개 파일)..."
    & $py @args1 | Out-Null
    if ($LASTEXITCODE) { throw "bakedfile$cake.cak 패치 실패" }
    $done += $cake
  }
} catch {
  Write-Host "오류: $_" -ForegroundColor Red
  Write-Host '이미 패치한 파일을 원래대로 되돌립니다...'
  foreach ($cake in $done) {
    & $py -I (Join-Path $root 'tools\cakepatch.py') restore --cake (Join-Path $GameDir "bakedfile$cake.cak") --backup (Join-Path $bk "bakedfile$cake.cak.kobak") | Out-Null
    Remove-Item -LiteralPath (Join-Path $bk "bakedfile$cake.cak.kobak") -Force
  }
  $partial = Join-Path $bk "bakedfile$cake.cak.kobak"
  if (Test-Path -LiteralPath $partial) {
    & $py -I (Join-Path $root 'tools\cakepatch.py') restore --cake (Join-Path $GameDir "bakedfile$cake.cak") --backup $partial | Out-Null
    Remove-Item -LiteralPath $partial -Force
  }
  Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
  throw
}
Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
Write-Host '설치 결과 확인 중...'
& $py -I (Join-Path $root 'tools\kopatch_check.py') $GameDir $manifest
if ($LASTEXITCODE -ne 2) { throw '설치 후 확인에 실패했습니다. 복원.bat을 실행하세요.' }
Write-Host ''
Write-Host '한글패치 설치 완료. 되돌리려면 복원.bat을 실행하세요.' -ForegroundColor Green
Write-Host 'Steam 업데이트나 무결성 확인 뒤에는 패치가 지워지므로 다시 설치해야 합니다.'
