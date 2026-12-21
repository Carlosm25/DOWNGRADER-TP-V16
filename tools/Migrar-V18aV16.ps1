<#
  Migrar-V18aV16.ps1 - Pasa bloques, tipos y tablas de variables de proyectos TIA V18 a V16 a traves de XML (Openness).
  Windows PowerShell 5.1. SIN PROBAR con XML reales de V18 (V18 no instalado): probado con XML V16 "subidos" a V18.
  La traduccion V17..V20 -> V16 (version, namespaces, <Namespace/>) y la validacion con los XSD de V16 estan en
  tools/TraducirSimaticML.ps1. XSD valido no garantiza importacion: instrucciones nuevas las detecta TIA V16.

  Un .ap18 / .zap18 no se puede abrir en V16. Camino:
    1) En un equipo con TIA V18 (licencia de prueba de 21 dias), exportar cada bloque/tipo/tabla a XML por Openness
       (o a mano: clic derecho > Exportar). Resultado: una carpeta de XML con <Engineering version="V18" />.
    2) Este script, en seco (por defecto), inventaria lo que hay y avisa de lo que no se puede migrar.
    3) Con -Import, importa las copias traducidas a V16 en orden de dependencias en el proyecto de work\ abierto
       (desechable: se guarda antes de cada importacion). Lo no traducible y lo que depende de ello se salta y se informa.
  Camino alternativo (SCL/DB/UDT): en V18 "Generar fuente desde bloques" -> .scl/.db/.udt en la carpeta de origen;
  con -Import se crean como fuentes externas en V16 y se generan los bloques (el texto cambia poco entre versiones).

  Uso:
    .\tools\Migrar-V18aV16.ps1 -Origen C:\proyectos\MiProyecto        # inventario de .ap18/.zap18/.zip (seco)
    .\tools\Migrar-V18aV16.ps1 -Origen C:\exports\Proyecto          # analiza una carpeta de XML exportados (seco)
    .\tools\Migrar-V18aV16.ps1 -Origen C:\exports\Proyecto -Import -Id 99_migrado   # importa en work\99_migrado
    .\tools\Migrar-V18aV16.ps1 -Origen C:\proyectos\MiProyecto -Import -Id 99_migrado  # .ap18: exporta con plf_kop.py e importa
  -Informe archivo.md: guarda el informe (por defecto solo pantalla).
#>
param(
  [Parameter(Mandatory)][string]$Origen,
  [switch]$Import,
  [string]$Id,
  [string]$Informe,
  [string]$WorkRoot = ''   # carpeta de los proyectos TIA (por defecto <repo>\work)
)
$ErrorActionPreference = 'Stop'
# El Id es una carpeta dentro de WorkRoot: sin rutas ni '..' (Override sustituye bloques en el proyecto encontrado)
if ($Id -and $Id -notmatch '^[\w\-]+$') { throw "Id no valido: '$Id' (solo letras, numeros, _ y -)." }
$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$log = New-Object 'System.Collections.Generic.List[string]'
function Out-Log([string]$s) { $log.Add($s); Write-Host $s }
if (-not (Test-Path -LiteralPath $Origen)) { throw "No existe $Origen" }
$Origen = (Resolve-Path -LiteralPath $Origen).Path
. (Join-Path $PSScriptRoot 'TraducirSimaticML.ps1')

# Orden de importacion: tipos -> tablas -> DB globales -> FC/FB -> DB de instancia -> OB (cada uno necesita los anteriores)
$orden = @{ 'SW.Types.PlcStruct' = 1; 'SW.Tags.PlcTagTable' = 2; 'SW.Blocks.GlobalDB' = 3; 'SW.Blocks.FC' = 4;
  'SW.Blocks.FB' = 5; 'SW.Blocks.InstanceDB' = 6; 'SW.Blocks.OB' = 7 }

function Get-XmlInfo([string]$path) {
  # Lee solo lo necesario: version, tipo de objeto, nombre, lenguaje y referencias a otros bloques/tipos
  $x = New-Object Xml.XmlDocument
  try { $x.Load($path) } catch { return [pscustomobject]@{ Archivo = $path; Error = "XML no valido: $($_.Exception.Message)" } }
  $tr = ConvertTo-SimaticV16 ([IO.File]::ReadAllText($path))
  $val = Test-SimaticV16 $tr.Texto
  $ver = $x.Document.Engineering.version
  $obj = $x.Document.ChildNodes | Where-Object { $_.LocalName -like 'SW.*' } | Select-Object -First 1
  if (-not $obj) { return [pscustomobject]@{ Archivo = $path; Version = $ver; Error = 'No es un bloque, tipo o tabla de PLC (SW.*).' } }
  $attr = $obj.AttributeList
  $refs = @([regex]::Matches($x.OuterXml, 'Datatype="&quot;([^&]+)&quot;"|<CallInfo Name="([^"]+)"|<Instance Scope="GlobalVariable"[^>]*>\s*<Component Name="([^"]+)"|<Access Scope="GlobalVariable"[^>]*>\s*<Symbol>\s*<Component Name="([^"]+)"') |
    ForEach-Object { ($_.Groups[1..4] | Where-Object Success | Select-Object -First 1).Value } | Sort-Object -Unique)
  # Lo que define el documento ademas de su nombre: variables de una tabla de variables
  $define = @($x.SelectNodes("//*[local-name()='SW.Tags.PlcTag']/*[local-name()='AttributeList']/*[local-name()='Name']") | ForEach-Object { $_.InnerText })
  [pscustomobject]@{
    Archivo = $path; Version = $ver; Tipo = $obj.LocalName; Nombre = $attr.Name
    Lenguaje = $attr.ProgrammingLanguage; Numero = $attr.Number; Refs = $refs; Define = $define; Orden = $orden[$obj.LocalName]; Error = $null
    TextoV16 = $tr.Texto; Cambios = $tr.Cambios; NoTraducible = @($tr.Bloqueos + @($val.Errores)); Avisos = $val.Avisos
  }
}

function Show-Inventario {
  # Proyectos completos V17..V21: via C (plf_kop.py exportar, solo KOP) si estan descomprimidos con System\PEData.idx
  $soportado = '^\.z?ap(1[7-9]|2[01])$'
  $items = @()
  if (Test-Path -LiteralPath $Origen -PathType Leaf) { $items = @(Get-Item -LiteralPath $Origen) }
  else { $items = @(Get-ChildItem -LiteralPath $Origen -Recurse -File | Where-Object { $_.Extension -match $soportado -or $_.Extension -eq '.zip' }) }
  Out-Log "## Inventario de $Origen"
  Out-Log '| Proyecto | Tipo | Tamano | Modificado | Que se puede hacer sin TIA nuevo |'
  Out-Log '|---|---|---|---|---|'
  Add-Type -AssemblyName System.IO.Compression.FileSystem
  foreach ($it in $items) {
    $ext = $it.Extension.ToLower()
    if ($ext -match '^\.ap\d\d$') {
      $dir = $it.Directory.FullName
      $mb = [math]::Round(((Get-ChildItem -LiteralPath $dir -Recurse -File | Measure-Object Length -Sum).Sum) / 1MB, 1)
      $que = if ($ext -notmatch $soportado) { 'version no soportada (V17..V21)' }
      elseif (Test-Path -LiteralPath (Join-Path $dir 'System\PEData.idx')) { 'via C (solo KOP): importar directamente (-Import o boton Importar)' }
      else { 'carpeta incompleta (falta System\PEData.idx): copiar el proyecto entero' }
      Out-Log ("| {0} | {1} | {2} MB | {3:yyyy-MM-dd} | {4} |" -f $it.BaseName, $ext, $mb, $it.LastWriteTime, $que)
      continue
    }
    try {
      $z = [IO.Compression.ZipFile]::OpenRead($it.FullName)
      $ap = @($z.Entries | Where-Object { $_.Name -match '\.ap\d\d$' } | ForEach-Object { $_.Name })
      $xml = @($z.Entries | Where-Object { $_.Name -like '*.xml' }).Count
      $z.Dispose()
      $que = if ($ap) { "contiene $($ap.Count) proyecto(s): $($ap -join ', '); descomprimir y repetir sobre la carpeta (V17..V21)" }
      elseif ($xml) { "$xml XML: descomprimir y analizar la carpeta" } else { 'ningun proyecto TIA ni XML' }
    } catch { $que = 'archivo de TIA (.zapNN) no legible como ZIP: recuperarlo en su version de TIA y repetir sobre la carpeta' }
    Out-Log ("| {0} | {1} | {2} MB | {3:yyyy-MM-dd} | {4} |" -f $it.Name, $ext, [math]::Round($it.Length / 1MB, 1), $it.LastWriteTime, $que)
  }
  if (-not $items) { Out-Log '(sin .ap17..ap21, .zap17..zap21 ni .zip)' }
  Out-Log ''
  Out-Log 'Siguiente paso: sin TIA nuevo, via C (solo KOP; hardware, HMI y objetos tecnologicos se rehacen en V16).'
  Out-Log 'Con TIA V17..V21: exportar a XML/fuentes (bloques, tipos de datos PLC y tablas de variables) y repetir con -Origen <carpeta>.'
}

function Get-ExportFiles([string[]]$ext) {
  # Archivos exportados: se ignoran los que viven dentro de la carpeta de un proyecto TIA (archivos internos de TIA)
  if (Test-Path -LiteralPath $Origen -PathType Leaf) { return @() }
  $proy = @(Get-ChildItem -LiteralPath $Origen -Recurse -File | Where-Object { $_.Extension -match '^\.ap\d\d$' } | ForEach-Object { $_.Directory.FullName + '\' })
  @(Get-ChildItem -LiteralPath $Origen -Recurse -File | Where-Object {
      $x = $_.FullName; $_.Extension -in $ext -and -not ($proy | Where-Object { $x.StartsWith($_, [StringComparison]::OrdinalIgnoreCase) }) })
}

function Get-Fuentes {
  # Fuentes de V18 ("Generar fuente"): tipos primero, luego codigo, luego DB (las instancias necesitan su FB)
  $prio = @{ '.udt' = 1; '.scl' = 2; '.db' = 3 }
  @(Get-ExportFiles '.udt', '.scl', '.db' | Sort-Object { $prio[$_.Extension.ToLower()] }, Name)
}

function Get-NombresFuentes {
  # Bloques y tipos que definen las fuentes (TYPE / DATA_BLOCK / FUNCTION / FUNCTION_BLOCK / ORGANIZATION_BLOCK "x")
  @(Get-Fuentes | ForEach-Object {
      [regex]::Matches([IO.File]::ReadAllText($_.FullName), '(?im)^\s*(?:TYPE|DATA_BLOCK|FUNCTION_BLOCK|FUNCTION|ORGANIZATION_BLOCK)\s+"([^"]+)"') |
        ForEach-Object { $_.Groups[1].Value } })
}

function Get-Descartes($items) {
  # Nombre -> motivo: no traducibles y, por cierre transitivo, los que los usan (cadena en el motivo)
  $malos = @{}
  foreach ($i in $items | Where-Object { $_.NoTraducible.Count }) { $malos[$i.Nombre] = 'no traducible: ' + (($i.NoTraducible | Select-Object -First 2) -join ' | ') }
  do {
    $nuevo = $false
    foreach ($i in $items | Where-Object { -not $malos.ContainsKey($_.Nombre) }) {
      $dep = $i.Refs | Where-Object { $malos.ContainsKey($_) -and $_ -ne $i.Nombre } | Select-Object -First 1
      if ($dep) { $malos[$i.Nombre] = "usa $dep, que se salta"; $nuevo = $true }
    }
  } while ($nuevo)
  $malos
}

function Resolve-ImportOrder($items) {
  # Orden topologico por las referencias detectadas (un bloque despues de lo que usa); a igualdad, por tipo y nombre.
  # Un ciclo (p. ej. dos bloques que se llaman entre si) no se puede importar por partes: se para con diagnostico.
  $items = @($items | Sort-Object Orden, Nombre)
  $nombres = @($items | ForEach-Object { $_.Nombre })
  $hecho = New-Object 'System.Collections.Generic.HashSet[string]'
  $res = New-Object 'System.Collections.Generic.List[object]'
  while ($res.Count -lt $items.Count) {
    $sig = $items | Where-Object { -not $res.Contains($_) } |
      Where-Object { $i = $_; -not ($i.Refs | Where-Object { $_ -in $nombres -and $_ -ne $i.Nombre -and -not $hecho.Contains($_) }) } |
      Select-Object -First 1
    if (-not $sig) {
      $resto = @($items | Where-Object { -not $res.Contains($_) } | ForEach-Object { $_.Nombre })
      throw "Dependencias circulares entre: $($resto -join ', ')"
    }
    $res.Add($sig)
    # un nombre cuenta como hecho cuando estan todos los que lo llevan (los repetidos se avisan aparte)
    if (-not ($items | Where-Object { $_.Nombre -eq $sig.Nombre -and -not $res.Contains($_) })) { [void]$hecho.Add($sig.Nombre) }
  }
  return $res.ToArray()
}

function Get-Plan {
  $xmls = @(Get-ExportFiles '.xml')
  $info = @($xmls | ForEach-Object { Get-XmlInfo $_.FullName })
  $ok = @(Resolve-ImportOrder ($info | Where-Object { -not $_.Error -and $_.Orden }))
  $mal = @($info | Where-Object { $_.Error -or -not $_.Orden })
  Out-Log "## Analisis de XML en $Origen ($($xmls.Count) archivos)"
  Out-Log '| Orden | Tipo | Nombre | Num | Lenguaje | Version | Referencias sin XML | Traduccion a V16 |'
  Out-Log '|---|---|---|---|---|---|---|---|'
  $descartes = Get-Descartes $ok
  $nombres = @($ok | ForEach-Object { $_.Nombre; $_.Define }) + @(Get-NombresFuentes)
  # Referencias que no estan en la carpeta: si son de sistema (IEC_TIMER, TON_TIME...) existen en V16; si no, faltan
  $sistema = 'IEC_TIMER', 'IEC_COUNTER', 'TON_TIME', 'TOF_TIME', 'TP_TIME', 'CTU_INT', 'CTD_INT', 'CTUD_INT', 'TON', 'TOF', 'TP', 'CTU', 'CTD', 'CTUD'
  foreach ($i in $ok) {
    $faltan = @($i.Refs | Where-Object { $_ -notin $nombres -and $_ -notin $sistema -and $_ -ne $i.Nombre })
    $trad = if ($descartes.ContainsKey($i.Nombre)) { 'SE SALTA: ' + $descartes[$i.Nombre] } elseif ($i.Cambios.Count) { $i.Cambios -join '; ' } else { 'sin cambios' }
    if ($i.Avisos.Count) { $trad += ' (aviso: ' + ($i.Avisos -join '; ') + ')' }
    Out-Log ("| {0} | {1} | {2} | {3} | {4} | {5} | {6} | {7} |" -f $i.Orden, $i.Tipo, $i.Nombre, $i.Numero, $i.Lenguaje, $i.Version, ($faltan -join ', '), $trad)
  }
  foreach ($i in $ok | Where-Object { $_.NoTraducible.Count }) {
    Out-Log "- No traducible $($i.Nombre) ($(Split-Path -Leaf $i.Archivo)):"
    $i.NoTraducible | Select-Object -First 5 | ForEach-Object { Out-Log "    - $_" }
  }
  foreach ($m in $mal) {
    $motivo = if ($m.Error) { $m.Error } else { "Tipo $($m.Tipo) no soportado por el migrador (HMI, hardware, objetos tecnologicos...)" }
    Out-Log "- No se migra: $(Split-Path -Leaf $m.Archivo): $motivo"
  }
  $dup = @($ok | Group-Object Nombre | Where-Object Count -gt 1 | ForEach-Object Name)
  if ($dup) { Out-Log "- Aviso: nombres repetidos (la segunda importacion sustituiria a la primera; -Import se niega): $($dup -join ', ')" }
  $v = @($ok | Where-Object { $_.Version -notmatch '^V(1[6-9]|2[01])$' })
  if ($v) { Out-Log "- Aviso: $($v.Count) documento(s) de version fuera de V16..V21:$((($v | ForEach-Object { $_.Version }) | Sort-Object -Unique) -join ', ')" }
  Out-Log ''
  Out-Log 'La traduccion valida la estructura con los XSD de V16 (XSD valido no es lo mismo que importable).'
  Out-Log 'Riesgos conocidos (no se comprueban en seco): instrucciones o versiones de librerias que no existen en V16 (p. ej. versiones nuevas de'
  Out-Log 'TON/CTU, tipos de datos de V17+), objetos tecnologicos y hardware (no van en estos XML). Los detecta la importacion o la compilacion en V16.'
  return $ok
}

function Find-WorkProject([string]$workDir) {
  # Busca el proyecto de work\<id> en TODOS los TIA abiertos; exige exactamente una coincidencia
  $hits = @()
  foreach ($proc in [Siemens.Engineering.TiaPortal]::GetProcesses()) {
    $t = $proc.Attach()
    $ps = @($t.Projects | Where-Object { $_.Path.FullName.StartsWith($workDir + '\', [StringComparison]::OrdinalIgnoreCase) })
    if ($ps.Count) { $hits += [pscustomobject]@{ Tia = $t; Proyectos = $ps } } else { $t.Dispose() }
  }
  $n = @($hits | ForEach-Object { $_.Proyectos }).Count
  if ($n -eq 1) { return $hits[0] }
  $hits | ForEach-Object { $_.Tia.Dispose() }
  if ($n -eq 0) { throw "El proyecto de $workDir no esta abierto en ningun TIA V16 (crea el proyecto en esa carpeta y abrelo)." }
  throw "Hay $n proyectos de $workDir abiertos (en uno o varios TIA): deja abierto solo uno."
}

function Export-Proyecto {
  # Via C automatica: exporta el unico proyecto .apNN del origen con plf_kop.py y devuelve la carpeta exportada
  $aps = @(Get-ChildItem -LiteralPath $Origen -Recurse -File | Where-Object {
      $_.Extension -match '^\.ap(1[7-9]|2[01])$' -and (Test-Path -LiteralPath (Join-Path $_.Directory.FullName 'System\PEData.idx')) })
  if (-not $aps.Count) { throw 'No hay nada que importar en el origen: ni XML, ni fuentes (.scl/.db/.udt), ni un proyecto .ap17..ap21 descomprimido con System\PEData.idx.' }
  if ($aps.Count -gt 1) { throw "Hay $($aps.Count) proyectos en el origen; elige uno: $(($aps | ForEach-Object { $_.FullName }) -join ', ')" }
  if (-not (Get-Command python.exe -ErrorAction SilentlyContinue)) { throw 'No se encuentra python.exe en el PATH (hace falta para leer el proyecto .apNN).' }
  $out = Join-Path ([IO.Path]::GetTempPath()) "migrador_$([guid]::NewGuid().ToString('N'))"
  Write-Host "Exportando $($aps[0].Name) a $out ..."
  & python.exe (Join-Path $PSScriptRoot 'plf_kop.py') exportar $aps[0].Directory.FullName --out $out | ForEach-Object { Out-Log $_ }
  if ($LASTEXITCODE -ne 0) { throw "La exportacion de $($aps[0].Name) tiene errores (ver arriba): no se ha importado nada en TIA." }
  $out
}

function Find-Tag($grupo, [string]$nombre) {
  # Los nombres de variable son unicos en el PLC: se buscan en todas las tablas y subgrupos
  foreach ($t in $grupo.TagTables) { $x = $t.Tags.Find($nombre); if ($x) { return $x } }
  foreach ($g in $grupo.Groups) { $x = Find-Tag $g $nombre; if ($x) { return $x } }
}

$xmls = @(Get-ExportFiles '.xml'); $fuentes = @(Get-Fuentes)
if ($Import -and -not $xmls.Count -and -not $fuentes.Count) {
  $Origen = Export-Proyecto
  $xmls = @(Get-ExportFiles '.xml'); $fuentes = @(Get-Fuentes)
}
if (-not $xmls.Count -and -not $fuentes.Count) {
  if ($Import) { throw 'El proyecto no contiene bloques que importar.' }
  Show-Inventario
} else {
  $plan = @(); $descartes = @{}
  if ($xmls.Count) { $plan = @(Get-Plan); $descartes = Get-Descartes $plan }
  if ($fuentes.Count) {
    Out-Log "## Fuentes ($($fuentes.Count)): se generan en V16 con GenerateBlocksFromSource, en este orden"
    $fuentes | ForEach-Object { Out-Log "- $($_.Name)" }
  }
  if ($Import) {
    if (-not $Id) { throw '-Import necesita -Id: el proyecto de work\<id> abierto en TIA V16 (desechable).' }
    if (@($plan | Group-Object Nombre | Where-Object Count -gt 1).Count) { throw 'Hay nombres repetidos en el origen: separa los XML por proyecto.' }
    $aImportar = @($plan | Where-Object { -not $descartes.ContainsKey($_.Nombre) })
    if (-not $aImportar.Count -and -not $fuentes.Count) { throw 'Nada importable: todo es no traducible (ver informe).' }
    . (Join-Path $root 'TiaCommon.ps1')
    $workDir = Join-Path $(if ($WorkRoot) { $WorkRoot } else { Join-Path $root 'work' }) $Id
    $hit = Find-WorkProject $workDir
    $tia = $hit.Tia; $p = $hit.Proyectos[0]
    try {
      $sw = Get-PlcSoftware $p
      $tmp = Join-Path $workDir '_migrar'
      New-Item -ItemType Directory -Force $tmp | Out-Null
      # Variables PLC de plf_kop exportar (variables.csv: Nombre;Tipo;Direccion;Comentario) en la tabla estandar
      foreach ($csv in @(Get-ExportFiles '.csv' | Where-Object Name -eq 'variables.csv')) {
        $tt = @($sw.TagTableGroup.TagTables | Where-Object IsDefault)[0]
        Out-Log "Creando variables de $($csv.Name) en '$($tt.Name)' ..."
        foreach ($ln in [IO.File]::ReadAllLines($csv.FullName)) {
          $f = @($ln.Split(';') | ForEach-Object { $_.Trim() })
          if (-not $ln.Trim() -or $ln.TrimStart().StartsWith('#')) { continue }
          if ($f.Count -lt 3 -or -not $f[0] -or -not $f[1] -or -not $f[2]) { throw "Fila invalida en $($csv.FullName): '$ln'" }
          $tg = Find-Tag $sw.TagTableGroup $f[0]
          if (-not $tg) { $tg = $tt.Tags.Create($f[0], $f[1], $f[2]) } else { $tg.DataTypeName = $f[1]; $tg.LogicalAddress = $f[2] }
        }
        $p.Save()
      }
      # DB de instancia (DATA_BLOCK "x" + linea "FB") de un FB que viene en XML: se generan despues de importar los XML
      $nombresXml = @($aImportar | ForEach-Object { $_.Nombre })
      $deInstancia = {
        param($f) [regex]::Matches([IO.File]::ReadAllText($f.FullName), '(?im)^\s*"([^"]+)"\s*$') |
          Where-Object { $_.Groups[1].Value -in $nombresXml } | Select-Object -First 1
      }
      $antes = @($fuentes | Where-Object { -not (& $deInstancia $_) })
      $despues = @($fuentes | Where-Object { & $deInstancia $_ })
      $generar = {
        param($f)
        # Fuente externa: se sustituye si ya existe una con el mismo nombre
        $col = $sw.ExternalSourceGroup.ExternalSources
        $old = $col.Find($f.Name); if ($old) { $old.Delete() }
        $p.Save()
        Out-Log "Generando desde fuente $($f.Name) ..."
        $src = $col.CreateFromFile($f.Name, $f.FullName)
        $src.GenerateBlocksFromSource()
        $p.Save()
      }
      foreach ($f in $antes) { & $generar $f }
      foreach ($i in $aImportar) {
        # Copia traducida a V16; el original no se toca
        $dst = Join-Path $tmp (Split-Path -Leaf $i.Archivo)
        [IO.File]::WriteAllText($dst, $i.TextoV16, [Text.UTF8Encoding]::new($true))
        # Asignar dentro de cada rama: devolverla desde el switch desenrolla la coleccion (vacia -> $null)
        if ($i.Tipo -like 'SW.Types.*') { $coleccion = $sw.TypeGroup.Types }
        elseif ($i.Tipo -like 'SW.Tags.*') { $coleccion = $sw.TagTableGroup.TagTables }
        else { $coleccion = $sw.BlockGroup.Blocks }
        Out-Log "Importando $($i.Tipo) $($i.Nombre) ($(if ($i.Cambios.Count) { $i.Cambios -join '; ' } else { 'sin cambios' })) ..."
        Import-TiaXml $coleccion $dst $p   # se para en el primer error: el resto depende de lo anterior
      }
      foreach ($f in $despues) { & $generar $f }
      $saltados = @($plan | Where-Object { $descartes.ContainsKey($_.Nombre) })
      Out-Log "Importados $($aImportar.Count) XML y $($fuentes.Count) fuentes; saltados $($saltados.Count): $(($saltados | ForEach-Object { $_.Nombre }) -join ', ')"
      if (($aImportar | ForEach-Object { $_.Refs }) -contains 'FirstScan' -and -not (Find-Tag $sw.TagTableGroup 'FirstScan')) {
        Out-Log 'AVISO: el programa usa FirstScan. Activa en la CPU Marcas de sistema y de ciclo > Bytes de marcas de sistema (MB1) antes de compilar.'
      }
      Out-Log "Siguiente paso: compila el proyecto en TIA V16 (Compilar > Software)."
    } finally { $tia.Dispose() }
  } else { Out-Log 'Modo seco: no se ha tocado TIA. Para importar: -Import -Id <id de work\>.' }
}
if ($Informe) { $log | Out-File -LiteralPath $Informe -Encoding utf8; Write-Host "Informe: $Informe" }
