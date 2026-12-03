function Find-GameDir([string]$given) {
  $cands = @()
  if ($given) { $cands += $given }
  try {
    $steam = (Get-ItemProperty 'HKCU:\Software\Valve\Steam' -ErrorAction Stop).SteamPath -replace '/', '\'
    $cands += (Join-Path $steam 'steamapps\common\WWE 2K25')
    $vdf = Join-Path $steam 'steamapps\libraryfolders.vdf'
    if (Test-Path $vdf) {
      foreach ($m in [regex]::Matches((Get-Content $vdf -Raw), '"path"\s+"([^"]+)"')) {
        $cands += (Join-Path ($m.Groups[1].Value -replace '\\\\', '\') 'steamapps\common\WWE 2K25')
      }
    }
  } catch { }
  $cands += 'F:\Steam\steamapps\common\WWE 2K25', 'C:\Program Files (x86)\Steam\steamapps\common\WWE 2K25'
  foreach ($c in $cands) {
    if ($c -and (Test-Path (Join-Path $c 'WWE2K25_x64.exe')) -and (Test-Path (Join-Path $c 'bakedfile62.cak'))) { return (Resolve-Path $c).Path }
  }
  throw 'WWE 2K25 설치 폴더를 찾지 못했습니다. -GameDir "게임 폴더" 로 지정하세요.'
}

function Find-Python {
  $cands = @()
  foreach ($n in 'py', 'python', 'python3') {
    $c = Get-Command $n -ErrorAction SilentlyContinue
    if ($c -and $c.Source -notmatch 'WindowsApps') { $cands += $c.Source }
  }
  $cands += Get-ChildItem (Join-Path $env:LOCALAPPDATA 'Programs\Python') -Recurse -Filter python.exe -ErrorAction SilentlyContinue | ForEach-Object FullName
  $cands += Get-ChildItem (Join-Path $env:LOCALAPPDATA 'antigravity\python') -Recurse -Depth 1 -Filter python.exe -ErrorAction SilentlyContinue | ForEach-Object FullName
  foreach ($c in $cands) {
    try {
      $v = & $c -c "import sys;print(sys.version_info[0]*100+sys.version_info[1])" 2>$null
      if ([int]$v -ge 308) { return $c }
    } catch { }
  }
  throw 'Python 3.8 이상이 필요합니다. https://www.python.org 에서 설치한 뒤 다시 실행하세요.'
}
