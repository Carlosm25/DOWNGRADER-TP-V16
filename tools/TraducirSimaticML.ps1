<#
  TraducirSimaticML.ps1 - Traduce XML SimaticML de TIA V17..V21 al formato V16 y lo valida con los XSD de V16.
  Se carga con dot-sourcing desde tools/Migrar-V18aV16.ps1. Windows PowerShell 5.1, .NET puro.

  Cambios entre versiones que se traducen:
    - <Engineering version="V17..V20"/>                -> V16 (V16 rechaza otra version)
    - xmlns de seccion Interface/FlgNet/ST/Graph/STL vN -> la version que trae V16 (tabla $SimaticNsV16)
    - <Namespace/> VACIO en el AttributeList del bloque (V18+, Software Units) -> se quita
  Lo que NO tiene equivalente en V16 se marca como no traducible y no se toca:
    - <Namespace> con valor (bloque dentro de un namespace de Software Unit)
    - Scope="NamedValueConstant" (V19+, Named Value Types) y todo lo que el XSD de V16 rechace
  XSD valido != importable: instrucciones y versiones de librerias nuevas solo las detecta TIA V16 al importar/compilar.
#>

$script:SchemaDirV16 = 'C:\Program Files\Siemens\Automation\Portal V16\PublicAPI\V16\Schemas'
$script:NsBase = 'http://www.siemens.com/automation/Openness/SW/'
# Seccion -> version del namespace en V16 y XSD que la valida (XSD "chameleon": sin targetNamespace, solo include)
$script:SimaticNsV16 = [ordered]@{
  'Interface'                    = @{ V = 4; Xsd = 'SW.InterfaceSections_v4.xsd' }
  'NetworkSource/FlgNet'         = @{ V = 4; Xsd = 'SW.PlcBlocks.LADFBD_v4.xsd' }
  'NetworkSource/StructuredText' = @{ V = 3; Xsd = 'SW.PlcBlocks.SCL_v3.xsd' }
  'NetworkSource/Graph'          = @{ V = 5; Xsd = 'SW.PlcBlocks.Graph_v5.xsd' }
  'NetworkSource/StatementList'  = @{ V = 4; Xsd = 'SW.PlcBlocks.STL_v4.xsd' }
}
# Atributos de bloque vistos en exportaciones V16: uno distinto solo se avisa (puede ser valido en V16)
$script:AtributosV16 = 'AutoNumber', 'CyclicTime', 'DBAccessibleFromOPCUA', 'DBAccessibleFromWebserver', 'DownloadWithoutReinit',
'HeaderAuthor', 'HeaderFamily', 'HeaderName', 'HeaderVersion', 'InstanceOfName', 'InstanceOfType', 'Interface',
'IsIECCheckEnabled', 'IsOnlyStoredInLoadMemory', 'IsRetainMemResEnabled', 'IsWriteProtectedInAS', 'MemoryLayout',
'MemoryReserve', 'Name', 'Number', 'OfSystemLibElement', 'OfSystemLibVersion', 'PriorityNumber', 'ProgrammingLanguage',
'SecondaryType', 'SetENOAutomatically', 'UDABlockProperties', 'UDAEnableTagReadback', 'EventClass', 'ParameterPassing', 'IsFailsafeCompliant'
$script:SchemaCache = @{}

function Get-SchemaSetV16([string]$xsd) {
  if (-not $script:SchemaCache.ContainsKey($xsd)) {
    $set = New-Object Xml.Schema.XmlSchemaSet
    $set.XmlResolver = New-Object Xml.XmlUrlResolver   # resuelve los include relativos
    [void]$set.Add($null, (Join-Path $script:SchemaDirV16 $xsd))
    $set.Compile()
    $script:SchemaCache[$xsd] = $set
  }
  $script:SchemaCache[$xsd]
}

function ConvertTo-SimaticV16([string]$txt) {
  # Devuelve @{ Texto; Cambios; Bloqueos }. Bloqueos = motivos por los que el bloque no es traducible.
  $cambios = New-Object 'System.Collections.Generic.List[string]'
  $bloqueos = New-Object 'System.Collections.Generic.List[string]'
  $m = [regex]::Match($txt, '<Engineering version="(V[\d.]+)"\s*/>')
  if ($m.Success -and $m.Groups[1].Value -ne 'V16') {
    $txt = $txt.Remove($m.Index, $m.Length).Insert($m.Index, '<Engineering version="V16" />')
    $cambios.Add("version $($m.Groups[1].Value)->V16")
  }
  # Solo declaraciones xmlns de las secciones conocidas (tabla explicita), nunca un reemplazo global
  $txt = [regex]::Replace($txt, 'xmlns="' + [regex]::Escape($script:NsBase) + '([A-Za-z/]+)/v(\d+)"', {
      param($mm)
      $sec = $mm.Groups[1].Value; $v = [int]$mm.Groups[2].Value
      $dst = $script:SimaticNsV16[$sec]
      if (-not $dst) { $bloqueos.Add("namespace desconocido en V16: $sec/v$v"); return $mm.Value }
      if ($v -lt $dst.V) { $bloqueos.Add("namespace $sec/v$v anterior a V16 (v$($dst.V)): exportar desde V16+"); return $mm.Value }
      if ($v -ne $dst.V) { $cambios.Add("$sec v$v->v$($dst.V)") }
      'xmlns="' + $script:NsBase + $sec + '/v' + $dst.V + '"'
    })
  # <Namespace/> del bloque: vacio se quita; con valor no hay equivalente en V16
  $ns = [regex]::Matches($txt, '(?s)[ \t]*<Namespace\s*/>\r?\n?|[ \t]*<Namespace>(.*?)</Namespace>\r?\n?')
  for ($i = $ns.Count - 1; $i -ge 0; $i--) {
    $n = $ns[$i]
    if ($n.Groups[1].Success -and $n.Groups[1].Value.Trim()) { $bloqueos.Add("Namespace '$($n.Groups[1].Value.Trim())' (Software Unit): V16 no tiene namespaces"); continue }
    $txt = $txt.Remove($n.Index, $n.Length); $cambios.Add('Namespace vacio quitado')
  }
  if ($txt -match 'NamedValueConstant') { $bloqueos.Add('Scope NamedValueConstant (Named Value Types, V19+): sin equivalente en V16') }
  @{ Texto = $txt; Cambios = @($cambios | Sort-Object -Unique); Bloqueos = @($bloqueos | Sort-Object -Unique) }
}

function Test-SimaticV16([string]$txt) {
  # Valida cada seccion con namespace conocido contra su XSD V16; devuelve errores "linea:col mensaje" (linea del archivo).
  # Ademas avisa de atributos de bloque no vistos en V16 (no es error: TIA decide al importar).
  $err = New-Object 'System.Collections.Generic.List[string]'
  $avisos = New-Object 'System.Collections.Generic.List[string]'
  $doc = New-Object Xml.XmlDocument
  $doc.PreserveWhitespace = $true
  try { $doc.LoadXml($txt) } catch { $err.Add("XML no valido: $($_.Exception.Message)"); return @{ Errores = $err; Avisos = $avisos } }
  $obj = $doc.Document.ChildNodes | Where-Object { $_.LocalName -like 'SW.*' } | Select-Object -First 1
  if ($obj -and $obj.AttributeList) {
    foreach ($a in $obj.AttributeList.ChildNodes | Where-Object { $_.NodeType -eq 'Element' }) {
      if ($a.LocalName -notin $script:AtributosV16) { $avisos.Add("atributo de bloque no visto en V16: $($a.LocalName)") }
    }
  }
  # Linea de inicio de cada seccion en el archivo, en orden de aparicion
  $lineas = @{}
  $rd = [Xml.XmlReader]::Create((New-Object IO.StringReader $txt))
  while ($rd.Read()) {
    if ($rd.NodeType -eq 'Element' -and $rd.NamespaceURI.StartsWith($script:NsBase) -and $rd.LocalName -in 'Sections', 'FlgNet', 'StructuredText', 'Graph', 'StatementList') {
      $k = $rd.NamespaceURI + '|' + $rd.LocalName
      if (-not $lineas[$k]) { $lineas[$k] = New-Object 'System.Collections.Generic.Queue[int]' }
      $lineas[$k].Enqueue(([Xml.IXmlLineInfo]$rd).LineNumber)
    }
  }
  $rd.Close()
  $nsm = New-Object Xml.XmlNamespaceManager $doc.NameTable
  foreach ($sec in $script:SimaticNsV16.Keys) {
    $uri = $script:NsBase + $sec + '/v' + $script:SimaticNsV16[$sec].V
    foreach ($nodo in @($doc.SelectNodes("//*[namespace-uri()='$uri' and not(namespace-uri(..)='$uri')]", $nsm))) {
      $k = $uri + '|' + $nodo.LocalName
      $base = if ($lineas[$k] -and $lineas[$k].Count) { $lineas[$k].Dequeue() - 1 } else { 0 }
      # Copia sin namespace (el XSD no lo declara); el salto de linea inicial mantiene el desfase de lineas
      $frag = [regex]::Replace($nodo.OuterXml, '\s+xmlns="[^"]*"', '')
      $set = Get-SchemaSetV16 $script:SimaticNsV16[$sec].Xsd
      $cfg = New-Object Xml.XmlReaderSettings
      $cfg.ValidationType = 'Schema'; $cfg.Schemas = $set
      $cfg.ValidationFlags = $cfg.ValidationFlags -bor [Xml.Schema.XmlSchemaValidationFlags]::ReportValidationWarnings
      $lista = $err
      $cfg.add_ValidationEventHandler({ param($s, $e) $lista.Add(('{0}:{1} [{2}] {3}' -f ($base + $e.Exception.LineNumber), $e.Exception.LinePosition, $nodo.LocalName, $e.Message)) }.GetNewClosure())
      $vr = [Xml.XmlReader]::Create((New-Object IO.StringReader $frag), $cfg)
      try { while ($vr.Read()) { } } catch { $err.Add("$($base + 1):0 [$($nodo.LocalName)] $($_.Exception.Message)") } finally { $vr.Close() }
    }
  }
  @{ Errores = $err; Avisos = $avisos }
}
