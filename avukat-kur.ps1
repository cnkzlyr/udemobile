# ⚖️ Avukat Asistanı — tek satır kurulum (Windows 10/11)
#   irm https://raw.githubusercontent.com/cnkzlyr/udemobile/main/avukat-kur.ps1 | iex
# Git ve Python yoksa winget ile kurar; depodan yalnızca asistan klasörünü indirir.
$ErrorActionPreference = 'Stop'
$Hedef = if ($env:AVUKAT_DIZIN) { $env:AVUKAT_DIZIN } else { Join-Path $env:USERPROFILE 'udemobile' }
$Dal = if ($env:AVUKAT_DAL) { $env:AVUKAT_DAL } else { 'main' }
$Alt = 'asistan/moduller/avukatasistan'

function Yenile-Path { $env:Path = [Environment]::GetEnvironmentVariable('Path','Machine') + ';' + [Environment]::GetEnvironmentVariable('Path','User') }
if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
  Write-Host '==> Git kuruluyor (winget)'; winget install -e --id Git.Git --silent --accept-package-agreements --accept-source-agreements | Out-Null; Yenile-Path }
$py = Get-Command py -ErrorAction SilentlyContinue
if (-not $py) {
  Write-Host '==> Python 3.12 kuruluyor (winget)'; winget install -e --id Python.Python.3.12 --silent --accept-package-agreements --accept-source-agreements | Out-Null; Yenile-Path }

if (Test-Path (Join-Path $Hedef '.git')) {
  git -C $Hedef fetch --depth 1 origin $Dal | Out-Null; git -C $Hedef checkout -q -B $Dal FETCH_HEAD
} else {
  git clone --depth 1 --filter=blob:none --sparse -b $Dal https://github.com/cnkzlyr/udemobile $Hedef
  git -C $Hedef sparse-checkout set $Alt asistan/moduller/evrak
}
$Dizin = Join-Path $Hedef $Alt
# Masaüstü kısayolları: Avukat Asistanı (komut) + Ayarlar (sihirbaz)
$ws = New-Object -ComObject WScript.Shell
foreach ($k in @(@{Ad='Avukat Asistanı - Ayarlar'; Arg='-3 kurulum.py'}, @{Ad='Avukat Asistanı - Bağlantı Testi'; Arg='-3 kurulum.py --dogrula'})) {
  $l = $ws.CreateShortcut((Join-Path ([Environment]::GetFolderPath('Desktop')) ($k.Ad + '.lnk')))
  $l.TargetPath = 'cmd.exe'; $l.Arguments = "/k py $($k.Arg)"; $l.WorkingDirectory = $Dizin; $l.Save()
}
Set-Location $Dizin
py -3 kurulum.py
