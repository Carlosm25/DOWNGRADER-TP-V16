<#
  Instalar-MigradorEscritorio.ps1 - Crea (o quita con -Quitar) el acceso directo "Migrador V18 a V16" en el escritorio
  del usuario actual. Abre tools\MigradorGUI.ps1 con Windows PowerShell 5.1 en modo STA y sin consola.
  Uso: powershell -NoProfile -File tools\Instalar-MigradorEscritorio.ps1 [-Quitar]
#>
param([switch]$Quitar)
$ErrorActionPreference = 'Stop'
$lnk = Join-Path ([Environment]::GetFolderPath('Desktop')) 'Migrador V18 a V16.lnk'
if ($Quitar) {
  if (Test-Path -LiteralPath $lnk) { Remove-Item -LiteralPath $lnk -Force; "Quitado: $lnk" } else { "No existe: $lnk" }
  return
}
$ps = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
if (-not (Test-Path -LiteralPath $ps)) { throw "No se encuentra Windows PowerShell 5.1 en $ps" }
$gui = Join-Path $PSScriptRoot 'MigradorGUI.ps1'
if (-not (Test-Path -LiteralPath $gui)) { throw "No se encuentra $gui" }
$sh = New-Object -ComObject WScript.Shell
$s = $sh.CreateShortcut($lnk)
$s.TargetPath = $ps
$s.Arguments = "-NoProfile -STA -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$gui`""
$s.WindowStyle = 7   # minimizada: la consola no llega a verse antes de que la GUI la oculte
$s.WorkingDirectory = Split-Path -Parent $PSScriptRoot
$s.IconLocation = "$ps,0"
$s.Description = 'Migrador de proyectos TIA V17..V21 a V16'
$s.Save()
"Creado: $lnk"
