<#
  TiaCommon.ps1 - Funciones Openness comunes (TIA Portal V16). Se carga con dot-sourcing:
    . (Join-Path $PSScriptRoot 'TiaCommon.ps1')
  Solo Windows PowerShell 5.1. Lo usa tools\Migrar-V18aV16.ps1 para importar en TIA V16.
#>
if ($PSVersionTable.PSEdition -eq 'Core') { throw 'Usa Windows PowerShell 5.1 (powershell.exe), no pwsh.' }

$script:TiaApi = 'C:\Program Files\Siemens\Automation\Portal V16\PublicAPI\V16'
foreach ($dll in 'Siemens.Engineering.dll', 'Siemens.Engineering.Hmi.dll') {
  [void][Reflection.Assembly]::LoadFrom((Join-Path $script:TiaApi $dll))
}

function Get-TiaService($obj, [type]$type) {
  $m = [Siemens.Engineering.IEngineeringServiceProvider].GetMethod('GetService').MakeGenericMethod($type)
  return $m.Invoke($obj, $null)
}

$script:TiaStarted = $false
function Connect-Tia([switch]$Start) {
  $procs = [Siemens.Engineering.TiaPortal]::GetProcesses()
  if ($procs.Count -gt 0) {
    Write-Host 'Conectando a TIA (acepta el aviso de Openness si aparece)...'
    return $procs[0].Attach()
  }
  if (-not $Start) { throw 'No hay ningun TIA Portal V16 abierto.' }
  Write-Host 'Arrancando TIA V16 con interfaz (tarda)...'
  $script:TiaStarted = $true   # no hacer Dispose: cerraria el TIA arrancado
  return New-Object Siemens.Engineering.TiaPortal([Siemens.Engineering.TiaPortalMode]::WithUserInterface)
}

function Close-TiaProjects($tia) {
  $open = @($tia.Projects)
  $mod = $open | Where-Object { $_.IsModified } | Select-Object -First 1
  if ($mod) { throw "El proyecto abierto '$($mod.Name)' tiene cambios sin guardar. Guardalo o cierralo y repite." }
  foreach ($p in $open) { Write-Host "Cerrando $($p.Name)"; $p.Close() }
}

function Get-AllDevices($project) {
  foreach ($d in $project.Devices) { $d }
  function WalkGroups($groups) { foreach ($g in $groups) { foreach ($d in $g.Devices) { $d }; WalkGroups $g.Groups } }
  WalkGroups $project.DeviceGroups
}

function Get-Software($project, [type]$swType) {
  function WalkItems($items, $dev) {
    foreach ($di in $items) {
      $sc = Get-TiaService $di ([Siemens.Engineering.HW.Features.SoftwareContainer])
      if ($sc -and $sc.Software -is $swType) { $script:swFound += [pscustomobject]@{ Device = $dev; Software = $sc.Software } }
      WalkItems $di.DeviceItems $dev
    }
  }
  $script:swFound = @()
  foreach ($d in Get-AllDevices $project) { WalkItems $d.DeviceItems $d.Name }
  return $script:swFound
}

function Get-PlcSoftware($project, [string]$name) {
  $all = @(Get-Software $project ([Siemens.Engineering.SW.PlcSoftware]))
  if (-not $all) { throw 'No hay ningun PLC en el proyecto.' }
  if ($name) {
    $sel = $all | Where-Object { $_.Software.Name -eq $name -or $_.Device -eq $name } | Select-Object -First 1
    if (-not $sel) { throw "PLC '$name' no encontrado. Disponibles: $(($all | ForEach-Object { $_.Software.Name }) -join ', ')" }
    return $sel.Software
  }
  if ($all.Count -gt 1) { Write-Warning "Varios PLC; uso '$($all[0].Software.Name)'." }
  return $all[0].Software
}

function Get-HmiTarget($project, [string]$name) {
  $all = @(Get-Software $project ([Siemens.Engineering.Hmi.HmiTarget]))
  if (-not $all) { throw 'No hay ningun HMI en el proyecto.' }
  if ($name) {
    $sel = $all | Where-Object { $_.Software.Name -eq $name -or $_.Device -eq $name } | Select-Object -First 1
    if (-not $sel) { throw "HMI '$name' no encontrado. Disponibles: $(($all | ForEach-Object { $_.Software.Name }) -join ', ')" }
    return $sel.Software
  }
  if ($all.Count -gt 1) { Write-Warning "Varios HMI; uso '$($all[0].Software.Name)'." }
  return $all[0].Software
}

function Find-PlcBlock($group, [string]$name) {
  $b = $group.Blocks.Find($name)
  if ($b) { return $b }
  foreach ($g in $group.Groups) { $b = Find-PlcBlock $g $name; if ($b) { return $b } }
  return $null
}

function Import-TiaXml($composition, [string]$path, $project) {
  # Una importacion fallida puede cerrar TIA: se guarda antes y despues.
  $project.Save()
  $fi = [IO.FileInfo](Resolve-Path -LiteralPath $path).Path
  [void]$composition.Import($fi, [Siemens.Engineering.ImportOptions]::Override)
  $project.Save()
  Write-Host "  importado: $($fi.Name)"
}

function Write-CompilerMessages($messages, [int]$depth, [System.Collections.Generic.List[string]]$log) {
  foreach ($m in $messages) {
    $log.Add(('{0}[{1}] {2} {3}' -f ('  ' * $depth), $m.State, $m.Path, $m.Description))
    Write-CompilerMessages $m.Messages ($depth + 1) $log
  }
}

function Invoke-TiaCompile($software, [string]$label, [System.Collections.Generic.List[string]]$log) {
  $c = Get-TiaService $software ([Siemens.Engineering.Compiler.ICompilable])
  if (-not $c) { throw "$label no admite compilacion por Openness." }
  Write-Host "Compilando $label..."
  $r = $c.Compile()
  $log.Add("== $label : $($r.State)  errores=$($r.ErrorCount) avisos=$($r.WarningCount)")
  Write-CompilerMessages $r.Messages 1 $log
  Write-Host "  $($r.State): $($r.ErrorCount) errores, $($r.WarningCount) avisos"
  return $r
}
