<#
  MigradorGUI.ps1 - Ventana de escritorio para el migrador TIA V17..V21 -> V16 (Windows PowerShell 5.1, -STA).
  Solo es un lanzador: ejecuta tools\Migrar-V18aV16.ps1 y tools\plf_kop.py como procesos hijos y muestra su salida;
  no cambia su lógica ni las reglas de Openness (importar exige el proyecto <carpeta>\<id> abierto, offline y guardado).
  Acceso directo en el escritorio: tools\Instalar-MigradorEscritorio.ps1
#>
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
[Windows.Forms.Application]::EnableVisualStyles()
# Oculta la consola negra si es solo nuestra (doble clic / acceso directo); no la de un terminal desde el que se lanzó
Add-Type -Name Win -Namespace Consola -MemberDefinition @"
[DllImport("kernel32.dll")] public static extern IntPtr GetConsoleWindow();
[DllImport("kernel32.dll")] public static extern uint GetConsoleProcessList(uint[] lista, uint n);
[DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int modo);
"@
if ([Consola.Win]::GetConsoleProcessList((New-Object 'uint32[]' 4), 4) -le 1) { [void][Consola.Win]::ShowWindow([Consola.Win]::GetConsoleWindow(), 0) }

$root = Split-Path -Parent $PSScriptRoot
$migrar = Join-Path $PSScriptRoot 'Migrar-V18aV16.ps1'
$plf = Join-Path $PSScriptRoot 'plf_kop.py'
$cfgDir = Join-Path $env:APPDATA 'MigradorV16'
$cfgFile = Join-Path $cfgDir 'migrador.json'
$extProyecto = '.ap17', '.ap18', '.ap19', '.ap20', '.ap21', '.zap17', '.zap18', '.zap19', '.zap20', '.zap21', '.zip'

# ---------- estado ----------
$script:proc = $null; $script:outFile = $null; $script:errFile = $null; $script:leidos = 0; $script:informe = $null

function Get-Cfg {
  if (Test-Path -LiteralPath $cfgFile) { try { return Get-Content -Raw -Encoding utf8 -LiteralPath $cfgFile | ConvertFrom-Json } catch {} }
  [pscustomobject]@{ Origen = ''; Id = '99_migrado'; Destino = (Join-Path $root 'work') }
}
function Save-Cfg {
  New-Item -ItemType Directory -Force $cfgDir | Out-Null
  [pscustomobject]@{ Origen = $txtOrigen.Text; Id = $txtId.Text; Destino = $txtDestino.Text } | ConvertTo-Json | Out-File -Encoding utf8 -LiteralPath $cfgFile
}
function Add-Salida([string]$texto, [Drawing.Color]$color) {
  $txtSalida.SelectionStart = $txtSalida.TextLength
  $txtSalida.SelectionLength = 0
  $txtSalida.SelectionColor = $color
  $txtSalida.AppendText($texto)
  $txtSalida.ScrollToCaret()
}
function Quote-PS([string]$s) { "'" + $s.Replace("'", "''") + "'" }
function Show-Aviso([string]$texto) { [void][Windows.Forms.MessageBox]::Show($texto, 'Migrador') }

function Get-CarpetaAp([string]$o) {
  # plf_kop lee la carpeta del proyecto (.apNN) o su System\PEData.plf; un .zapNN hay que descomprimirlo antes
  if (-not (Test-Path -LiteralPath $o -PathType Leaf)) { return $o.TrimEnd('\') }
  if ([IO.Path]::GetExtension($o) -match '^\.ap\d\d$') { return Split-Path -Parent $o }
  Show-Aviso 'Se necesita un proyecto descomprimido (.ap17..ap21) o su carpeta. Descomprime antes el .zapNN.'
}

function Get-Python {
  $py = Get-Command python.exe -ErrorAction SilentlyContinue
  if ($py) { return $py.Source }
  Show-Aviso 'No se encuentra python.exe en el PATH.'
}

function Test-Origen {
  $o = $txtOrigen.Text.Trim('"', ' ')
  if (-not $o -or -not (Test-Path -LiteralPath $o)) { Show-Aviso 'Elige un origen que exista (carpeta o archivo).'; return $null }
  if ((Test-Path -LiteralPath $o -PathType Leaf) -and ([IO.Path]::GetExtension($o).ToLower() -notin $extProyecto)) {
    Show-Aviso "Archivo no admitido. Usa una carpeta de XML/fuentes o un proyecto ($($extProyecto -join ' '))."; return $null
  }
  $o
}

function Get-Destino {
  # Carpeta donde se crean los proyectos TIA V16 (<destino>\<id>) y los informes; se crea si no existe
  $d = $txtDestino.Text.Trim('"', ' ')
  if (-not $d -or -not [IO.Path]::IsPathRooted($d)) { Show-Aviso 'Elige la carpeta donde guardar los proyectos de TIA Portal (ruta completa).'; return $null }
  try { New-Item -ItemType Directory -Force $d | Out-Null } catch { Show-Aviso "No se puede crear la carpeta:`n$d`n`n$($_.Exception.Message)"; return $null }
  $d.TrimEnd('\')
}

function Set-Ocupado([bool]$ocupado) {
  foreach ($b in $btnAnalizar, $btnImportar, $btnKop, $btnCarpeta, $btnArchivo, $btnDestino) { $b.Enabled = -not $ocupado }
  $btnParar.Enabled = $ocupado
  $lblEstado.Text = if ($ocupado) { 'Ejecutando...' } else { 'Listo' }
}

function Start-Hijo([string]$exe, [string]$argumentos, [string]$titulo) {
  # Proceso hijo oculto con salida a archivos temporales; un Timer los lee (la ventana no se congela)
  Save-Cfg
  $script:outFile = [IO.Path]::GetTempFileName(); $script:errFile = [IO.Path]::GetTempFileName(); $script:leidos = 0
  Add-Salida ("`r`n=== $titulo ($(Get-Date -f 'HH:mm:ss')) ===`r`n") ([Drawing.Color]::DarkBlue)
  $env:PYTHONIOENCODING = 'utf-8'
  $script:proc = Start-Process -FilePath $exe -ArgumentList $argumentos -WorkingDirectory $root -WindowStyle Hidden -PassThru `
    -RedirectStandardOutput $script:outFile -RedirectStandardError $script:errFile
  Set-Ocupado $true
  $timer.Start()
}

function Read-Nuevo {
  # Lee lo añadido al archivo de salida desde la última vez (compartido: el hijo sigue escribiendo)
  if (-not $script:outFile) { return }
  try {
    $fs = [IO.File]::Open($script:outFile, 'Open', 'Read', 'ReadWrite')
    try {
      if ($fs.Length -gt $script:leidos) {
        [void]$fs.Seek($script:leidos, 'Begin')
        $buf = New-Object byte[] ($fs.Length - $script:leidos)
        $n = $fs.Read($buf, 0, $buf.Length)
        # no cortar un carácter UTF-8 a medias: retroceder hasta el último byte de inicio completo
        $fin = $n
        while ($fin -gt 0 -and ($buf[$fin - 1] -band 0xC0) -eq 0x80) { $fin-- }
        if ($fin -gt 0 -and $buf[$fin - 1] -ge 0xC0) { $fin-- }
        if ($fin -eq 0) { $fin = $n }
        $script:leidos += $fin
        Add-Salida ([Text.Encoding]::UTF8.GetString($buf, 0, $fin)) ([Drawing.Color]::Black)
      }
    } finally { $fs.Dispose() }
  } catch {}
}

function Stop-Hijo([bool]$cancelado) {
  $timer.Stop()
  Read-Nuevo
  $p = $script:proc
  if ($cancelado -and $p -and -not $p.HasExited) {
    & taskkill.exe /PID $p.Id /T /F | Out-Null
    $p.WaitForExit(5000) | Out-Null
  }
  $err = ''
  if ($script:errFile -and (Test-Path -LiteralPath $script:errFile)) { $err = [IO.File]::ReadAllText($script:errFile, [Text.Encoding]::UTF8).Trim() }
  if ($err) { Add-Salida ("`r`n" + $err + "`r`n") ([Drawing.Color]::Firebrick) }
  if ($cancelado) { Add-Salida "`r`n=== Parado por el usuario ===`r`n" ([Drawing.Color]::Firebrick) }
  elseif ($p) {
    $p.WaitForExit()
    $ok = $p.ExitCode -eq 0
    Add-Salida ("`r`n=== Fin: " + $(if ($ok) { 'correcto' } else { "error (código $($p.ExitCode))" }) + " ===`r`n") $(if ($ok) { [Drawing.Color]::DarkGreen } else { [Drawing.Color]::Firebrick })
  }
  foreach ($f in $script:outFile, $script:errFile) { if ($f) { Remove-Item -LiteralPath $f -Force -ErrorAction SilentlyContinue } }
  $script:proc = $null; $script:outFile = $null; $script:errFile = $null
  Set-Ocupado $false
  $btnInforme.Enabled = [bool]($script:informe -and (Test-Path -LiteralPath $script:informe))
}

function Start-Migrador([bool]$importar) {
  $o = Test-Origen; if (-not $o) { return }
  $dest = Get-Destino; if (-not $dest) { return }
  $cmd = "[Console]::OutputEncoding = [Text.Encoding]::UTF8; & $(Quote-PS $migrar) -Origen $(Quote-PS $o) -WorkRoot $(Quote-PS $dest)"
  if ($importar) {
    $id = $txtId.Text.Trim()
    if ($id -notmatch '^[\w\-]+$') { Show-Aviso 'Escribe el Id del proyecto (letras, números, _ y -).'; return }
    $msg = "Se importará en el proyecto $dest\$id abierto en TIA V16.`n`n" +
      "- Debe estar abierto, en OFFLINE y guardado.`n- Una importación fallida CIERRA TIA y pierde lo no guardado.`n`n¿Continuar?"
    if ([Windows.Forms.MessageBox]::Show($msg, 'Importar en TIA V16', 'YesNo', 'Warning') -ne 'Yes') { return }
    $cmd += " -Import -Id $(Quote-PS $id)"
  }
  $script:informe = $null
  if ($chkInforme.Checked) {
    $script:informe = Join-Path $dest ("_migrar_{0:yyyyMMdd_HHmmss}.md" -f (Get-Date))
    $cmd += " -Informe $(Quote-PS $script:informe)"
  }
  $cmd += '; exit [int](-not $?)'
  $titulo = if ($importar) { 'Importar en TIA V16' } else { 'Analizar (seco)' }
  Start-Hijo 'powershell.exe' ("-NoProfile -ExecutionPolicy Bypass -Command `"& { $($cmd.Replace('"', '\"')) }`"") $titulo
}

function Start-Kop {
  $o = Test-Origen; if (-not $o) { return }
  $dest = Get-Destino; if (-not $dest) { return }
  $o = Get-CarpetaAp $o; if (-not $o) { return }
  $py = Get-Python; if (-not $py) { return }
  $a = "`"$plf`" listar `"$o`""
  $script:informe = $null
  if ($chkInforme.Checked) {
    $script:informe = Join-Path $dest ("_kop_{0:yyyyMMdd_HHmmss}.md" -f (Get-Date))
    $a += " --informe `"$script:informe`""
  }
  Start-Hijo $py $a 'Redes KOP del proyecto (sin TIA)'
}

# ---------- ventana ----------
$cfg = Get-Cfg
$form = New-Object Windows.Forms.Form
$form.Text = 'Migrador TIA V18 -> V16'
$form.Size = New-Object Drawing.Size(900, 640)
$form.MinimumSize = New-Object Drawing.Size(700, 450)
$form.StartPosition = 'CenterScreen'
$form.Font = New-Object Drawing.Font('Segoe UI', 9)
$form.Icon = [Drawing.Icon]::ExtractAssociatedIcon((Get-Command powershell.exe).Source)

$lbl = New-Object Windows.Forms.Label
$lbl.Text = 'Origen (carpeta de XML/fuentes exportados de V17..V21, o proyecto .ap17..ap21/.zapNN/.zip):'
$lbl.Location = '12,12'; $lbl.AutoSize = $true
$txtOrigen = New-Object Windows.Forms.TextBox
$txtOrigen.Location = '12,32'; $txtOrigen.Width = 640; $txtOrigen.Anchor = 'Top,Left,Right'; $txtOrigen.Text = $cfg.Origen
$txtOrigen.AllowDrop = $true
$txtOrigen.Add_DragEnter({ if ($_.Data.GetDataPresent([Windows.Forms.DataFormats]::FileDrop)) { $_.Effect = 'Copy' } })
$txtOrigen.Add_DragDrop({ $txtOrigen.Text = @($_.Data.GetData([Windows.Forms.DataFormats]::FileDrop))[0] })
$btnCarpeta = New-Object Windows.Forms.Button
$btnCarpeta.Text = 'Carpeta...'; $btnCarpeta.Location = '660,30'; $btnCarpeta.Width = 100; $btnCarpeta.Anchor = 'Top,Right'
$btnArchivo = New-Object Windows.Forms.Button
$btnArchivo.Text = 'Archivo...'; $btnArchivo.Location = '766,30'; $btnArchivo.Width = 100; $btnArchivo.Anchor = 'Top,Right'

$lblId = New-Object Windows.Forms.Label
$lblId.Text = 'Id (nombre del proyecto):'; $lblId.Location = '12,66'; $lblId.AutoSize = $true
$txtId = New-Object Windows.Forms.TextBox
$txtId.Location = '250,63'; $txtId.Width = 150; $txtId.Text = $cfg.Id
$chkInforme = New-Object Windows.Forms.CheckBox
$chkInforme.Text = 'Guardar informe'; $chkInforme.Location = '420,64'; $chkInforme.AutoSize = $true; $chkInforme.Checked = $true

$lblDestino = New-Object Windows.Forms.Label
$lblDestino.Text = 'Guardar proyectos TIA V16 en:'; $lblDestino.Location = '12,99'; $lblDestino.AutoSize = $true
$txtDestino = New-Object Windows.Forms.TextBox
$txtDestino.Location = '200,96'; $txtDestino.Width = 560; $txtDestino.Anchor = 'Top,Left,Right'
$txtDestino.Text = if ($cfg.Destino) { $cfg.Destino } else { Join-Path $root 'work' }
$btnDestino = New-Object Windows.Forms.Button
$btnDestino.Text = 'Elegir...'; $btnDestino.Location = '766,94'; $btnDestino.Width = 100; $btnDestino.Anchor = 'Top,Right'

$btnAnalizar = New-Object Windows.Forms.Button
$btnAnalizar.Text = 'Analizar (seco)'; $btnAnalizar.Location = '12,128'; $btnAnalizar.Size = '140,32'
$btnImportar = New-Object Windows.Forms.Button
$btnImportar.Text = 'Importar en TIA V16'; $btnImportar.Location = '160,128'; $btnImportar.Size = '150,32'
$btnKop = New-Object Windows.Forms.Button
$btnKop.Text = 'Redes KOP del .ap18'; $btnKop.Location = '318,128'; $btnKop.Size = '150,32'
$btnParar = New-Object Windows.Forms.Button
$btnParar.Text = 'Parar'; $btnParar.Location = '476,128'; $btnParar.Size = '80,32'; $btnParar.Enabled = $false
$btnInforme = New-Object Windows.Forms.Button
$btnInforme.Text = 'Abrir informe'; $btnInforme.Location = '564,128'; $btnInforme.Size = '110,32'; $btnInforme.Enabled = $false
$btnCopiar = New-Object Windows.Forms.Button
$btnCopiar.Text = 'Copiar salida'; $btnCopiar.Location = '682,128'; $btnCopiar.Size = '110,32'

$txtSalida = New-Object Windows.Forms.RichTextBox
$txtSalida.Location = '12,170'; $txtSalida.Size = '860,398'; $txtSalida.Anchor = 'Top,Bottom,Left,Right'
$txtSalida.ReadOnly = $true; $txtSalida.BackColor = [Drawing.Color]::White; $txtSalida.WordWrap = $false
$txtSalida.Font = New-Object Drawing.Font('Consolas', 9)
$txtSalida.Text = "1) Sin TIA V18: 'Analizar' sobre el .ap18/.zap18 hace inventario; 'Redes KOP' lee las redes del .ap18.`r`n" +
  "2) Con los XML exportados de V18: 'Analizar' traduce a V16 en seco e informa de lo no migrable.`r`n" +
  "3) 'Importar' acepta el .ap18 o los XML, y los mete en <carpeta>\<id> abierto en TIA V16 (proyecto nuevo, con su CPU).`r`n"

$lblEstado = New-Object Windows.Forms.Label
$lblEstado.Text = 'Listo'; $lblEstado.Location = '12,576'; $lblEstado.AutoSize = $true; $lblEstado.Anchor = 'Bottom,Left'

$form.Controls.AddRange(@($lbl, $txtOrigen, $btnCarpeta, $btnArchivo, $lblId, $txtId, $chkInforme, $lblDestino, $txtDestino, $btnDestino, $btnAnalizar, $btnImportar,
    $btnKop, $btnParar, $btnInforme, $btnCopiar, $txtSalida, $lblEstado))

$timer = New-Object Windows.Forms.Timer
$timer.Interval = 300
$timer.Add_Tick({ Read-Nuevo; if ($script:proc -and $script:proc.HasExited) { Stop-Hijo $false } })

$btnCarpeta.Add_Click({
    $d = New-Object Windows.Forms.FolderBrowserDialog
    $d.Description = 'Carpeta con los XML/fuentes exportados (o la del proyecto .ap18)'
    if ($txtOrigen.Text -and (Test-Path -LiteralPath $txtOrigen.Text -PathType Container)) { $d.SelectedPath = $txtOrigen.Text }
    if ($d.ShowDialog($form) -eq 'OK') { $txtOrigen.Text = $d.SelectedPath }
  })
$btnArchivo.Add_Click({
    $d = New-Object Windows.Forms.OpenFileDialog
    $d.Filter = 'Proyectos TIA V17..V21 (*.ap1*;*.ap2*;*.zap1*;*.zap2*;*.zip)|*.ap1*;*.ap2*;*.zap1*;*.zap2*;*.zip|Todos (*.*)|*.*'
    if ($d.ShowDialog($form) -eq 'OK') { $txtOrigen.Text = $d.FileName }
  })
$btnDestino.Add_Click({
    $d = New-Object Windows.Forms.FolderBrowserDialog
    $d.Description = 'Carpeta donde guardar los proyectos de TIA Portal V16'
    if ($txtDestino.Text -and (Test-Path -LiteralPath $txtDestino.Text -PathType Container)) { $d.SelectedPath = $txtDestino.Text }
    if ($d.ShowDialog($form) -eq 'OK') { $txtDestino.Text = $d.SelectedPath }
  })
$btnAnalizar.Add_Click({ Start-Migrador $false })
$btnImportar.Add_Click({ Start-Migrador $true })
$btnKop.Add_Click({ Start-Kop })
$btnParar.Add_Click({ Stop-Hijo $true })
$btnInforme.Add_Click({ if ($script:informe -and (Test-Path -LiteralPath $script:informe)) { Start-Process -FilePath $script:informe } })
$btnCopiar.Add_Click({ if ($txtSalida.TextLength) { [Windows.Forms.Clipboard]::SetText($txtSalida.Text) } })
$form.Add_FormClosing({
    if ($script:proc -and -not $script:proc.HasExited) {
      if ([Windows.Forms.MessageBox]::Show('Hay un proceso en marcha. ¿Pararlo y salir?', 'Migrador', 'YesNo') -ne 'Yes') { $_.Cancel = $true; return }
      Stop-Hijo $true
    }
    Save-Cfg
  })

[void]$form.ShowDialog()
