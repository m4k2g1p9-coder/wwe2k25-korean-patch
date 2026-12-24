function Test-GameDir([string]$d) {
  if (-not $d) { return $false }
  try {
    foreach ($n in 'WWE2K25_x64.exe', 'bakedfile62.cak') { if (-not [IO.File]::Exists([IO.Path]::Combine($d, $n))) { return $false } }
    return $true
  } catch { return $false }
}

# 폴더를 직접 지정하면 그 폴더만 본다. 지정하지 않으면 Steam 라이브러리에서 찾는다.
function Find-GameDir([string]$given) {
  if ($given) {
    $g = $given.Trim().Trim('"').Trim()
    if (Test-GameDir $g) { return (Get-Item -LiteralPath $g).FullName.TrimEnd('\') }
    throw "지정한 폴더에서 WWE 2K25 게임 파일(WWE2K25_x64.exe, bakedfile62.cak)을 찾지 못했습니다: $g"
  }
  $roots = @()
  foreach ($k in 'HKCU:\Software\Valve\Steam', 'HKLM:\SOFTWARE\WOW6432Node\Valve\Steam') {
    try { $p = Get-ItemProperty $k -ErrorAction Stop; foreach ($n in 'SteamPath', 'InstallPath') { if ($p.$n) { $roots += ($p.$n -replace '/', '\') } } } catch { }
  }
  foreach ($v in ${env:ProgramFiles(x86)}, $env:ProgramFiles) { if ($v) { $roots += [IO.Path]::Combine($v, 'Steam') } }
  foreach ($d in [IO.DriveInfo]::GetDrives()) {
    try { if ($d.DriveType -eq 'Fixed' -and $d.IsReady) { $roots += ($d.Name + 'Steam'), ($d.Name + 'SteamLibrary') } } catch { }
  }
  foreach ($r in ($roots | Select-Object -Unique)) {
    $libs = @($r)
    $vdf = [IO.Path]::Combine($r, 'steamapps\libraryfolders.vdf')
    if ([IO.File]::Exists($vdf)) {
      foreach ($m in [regex]::Matches([IO.File]::ReadAllText($vdf), '"path"\s+"([^"]+)"')) { $libs += ($m.Groups[1].Value -replace '\\\\', '\') }
    }
    foreach ($l in $libs) {
      $c = [IO.Path]::Combine($l, 'steamapps\common\WWE 2K25')
      if (Test-GameDir $c) { return (Get-Item -LiteralPath $c).FullName }
    }
  }
  throw 'WWE 2K25 설치 폴더를 찾지 못했습니다. 설치.bat을 실행해 [찾아보기]로 게임 폴더를 고르세요.'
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
