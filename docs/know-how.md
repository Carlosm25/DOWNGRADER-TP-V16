# Migrador TIA → V16: know-how

Cómo funciona el migrador, por qué está hecho así, qué falla y qué se ha probado.

## 1. El problema

- TIA Portal no baja de versión: un `.ap18` / `.zap18` no se abre en V16 y no hay función oficial para guardarlo en una
  versión anterior.
- Openness V16 solo importa SimaticML con `<Engineering version="V16"/>` y sus namespaces. Un XML de V18 da
  "engineering version not supported" o "The namespace … is incorrect".
- **Viajan**: bloques (OB/FC/FB/DB), tipos (UDT) y tablas de variables. **No viajan**: hardware y sus parámetros (CPU,
  marcas de sistema y de ciclo, OPC UA, IP), HMI, objetos tecnológicos, alarmas y librerías.

## 2. Qué se ha probado

| Prueba | Resultado |
|---|---|
| Vía C con dos proyectos `.ap18` reales (formato del `.plf` = 1800) | `exportar` sin errores; importado con `Migrar-V18aV16.ps1 -Import` en un proyecto V16 con CPU S7-1500 y compilado: **0 errores** |
| Vía A con XML sintéticos (exports de V16 con `<Engineering version="V18"/>`, Interface v5 y FlgNet v5) | Traducción a V16 y validación XSD correctas en seco |
| `<Namespace/>` vacío, `<Namespace>` con valor y `Scope="NamedValueConstant"` (sintéticos) | Se quita / se bloquea / se bloquea, con descarte transitivo de lo que los usa |
| Inventario de `.zapNN` y `.apNN` | Detecta `.zap` no legible y carpetas sin `PEData.idx` |

**No probado**: XML o fuentes reales exportados de V18, y **cualquier proyecto de V17, V19, V20 o V21**. Los scripts
aceptan esas versiones (inventario y `<Engineering version>`), pero eso no garantiza que funcionen.

## 3. Archivos

| Archivo | Qué hace |
|---|---|
| `tools/Migrar-V18aV16.ps1` | Orquestador (PS 5.1). Sin XML ni fuentes: inventario de `.apNN/.zapNN/.zip`. Con XML/fuentes: análisis en seco. `-Import -Id <id>`: importa en `<WorkRoot>\<id>` |
| `tools/TraducirSimaticML.ps1` | `ConvertTo-SimaticV16` (traduce el texto) y `Test-SimaticV16` (valida cada sección con los XSD de V16). Se carga con dot-sourcing |
| `tools/plf_kop.py` | Lector del `PEData.plf` sin TIA. `listar` vuelca todas las redes; `exportar <carpeta> [--out dir]` escribe `gen/*.xml`, `plc/DBs.scl`, `plc/inst_*.scl`, `plc/variables.csv` e `informe.md` |
| `kop_lib.py` | Genera bloques KOP en SimaticML V16 con la estructura de exports reales de TIA V16 |
| `TiaCommon.ps1` | Conexión a TIA, búsqueda del PLC, `Import-TiaXml` (guarda antes y después), compilación |
| `tools/MigradorGUI.ps1` | Ventana WinForms (PS 5.1 -STA), solo lanzador: Analizar, Importar y Redes KOP, como procesos ocultos |
| `tools/Instalar-MigradorEscritorio.ps1 [-Quitar]` | Acceso directo "Migrador V18 a V16" en el escritorio |

## 4. Vía A por dentro (XML)

**Traducción (`ConvertTo-SimaticV16`)**, solo con tablas explícitas, nunca con un reemplazo global:

| En el XML de origen | Qué se hace |
|---|---|
| `<Engineering version="V17..V21"/>` | → `V16` |
| `xmlns=".../SW/Interface/vN"` y secciones `NetworkSource/FlgNet`, `StructuredText`, `Graph`, `StatementList` | → la versión de V16: Interface v4, FlgNet v4, StructuredText v3, Graph v5, STL v4 |
| Namespace de sección desconocido | bloqueo ("namespace desconocido") |
| Namespace anterior al de V16 | bloqueo ("exportar desde V16+") |
| `<Namespace/>` vacío en el AttributeList (Software Units) | se quita |
| `<Namespace>valor</Namespace>` | bloqueo: V16 no tiene namespaces |
| `Scope="NamedValueConstant"` (Named Value Types) | bloqueo: sin equivalente |

Los números de versión de los namespaces de origen (v5…) **no están comprobados con XML reales de V18 ni posteriores**.

**Validación (`Test-SimaticV16`)**: los XSD de V16 no tienen `targetNamespace` (usan `include`). Se valida una copia
de cada sección sin namespace y el error se devuelve con la línea del archivo original. Un atributo de bloque no visto
en exports de V16 solo genera aviso.

**XSD válido ≠ importable**: instrucciones o versiones nuevas solo las detecta TIA V16 al importar o compilar.

**Plan e importación**

1. `Get-XmlInfo`: tipo, nombre, número, lenguaje, versión y referencias (Datatype `"x"`, `CallInfo`, `Instance` y
   `Access` globales) de cada XML.
2. Orden base: UDT → tablas → DB globales → FC → FB → DB de instancia → OB. Encima, orden topológico por referencias
   (`Resolve-ImportOrder`). Un ciclo de dependencias para con diagnóstico.
3. Descartes transitivos (`Get-Descartes`): lo no traducible y todo lo que lo usa se salta y se informa.
4. `-Import`: busca el proyecto de `<WorkRoot>\<id>` en todos los TIA abiertos (una sola coincidencia). Crea las
   variables de `variables.csv` en la tabla estándar (si el nombre ya existe en otra tabla, actualiza esa), genera las fuentes, importa las copias traducidas
   (`<WorkRoot>\<id>\_migrar\`) con `ImportOptions.Override` y genera al final las fuentes de DB de instancia cuyo FB
   viene en XML. Se para en el primer error. Si el origen es un proyecto `.apNN` sin XML ni fuentes, antes lo exporta
   con `plf_kop.py` a una carpeta temporal; si la exportación da errores, no toca TIA.

## 5. Vía C por dentro (`PEData.plf`, sin TIA nuevo)

Formato visto en proyectos `.ap18`:

- Cabecera de 64 bytes; en 0x18 (UInt32) va la versión del formato: `1800` en V18. `plf_kop` avisa fuera de 1700–2100.
- Datos en páginas zlib (cabecera `78 01/5E/9C/DA`, 4096 bytes descomprimidos, seguidas) y registros en claro.
- Cada red KOP es un XML interno `<FlgNet xmlns=".../2015/FunctionLadderDiagram">`: `Part Gate="Contact|Coil|O|Eq|Move…"`,
  `ORef` (operando, `RefId`), `CRef` (llamada), `LRef` (instrucción con instancia: TON), cables con `Powerrail`, `PCon`
  (pin) y `OCon` (operando). Un `ORef` sin `RefId` es un pin sin conectar.
- Operandos en fragmentos `<IdentXmlPart>`: cada entrada tiene `RID` (= RefId) y `<C NID="red" UID="UId del ORef">`.
  Tipos: `SimpleAccess` (variable PLC, área en `SAD R`, dirección en bits en `SSD AO`), `GlobalAccess` (miembro de DB),
  `InterfaceAccess` (#local), `LiteralConstant` (valor codificado `_xHHHH_`), `MultInstAccess`, `FCBlock`/`Instruction`.
- Títulos de red: registros "Visible" con texto (longitud + UTF-8) justo antes de su FlgNet.
- La base guarda **versiones antiguas** de las redes. `listar` las muestra todas.
- **`PEData.idx` dice cuál es la vigente** (clase `Vigente`): entradas de 38 bytes `00 | oid u32 | 0 u32 | guid16 | 00 |
  pos u32 | ver u32 | flag`. `pos` apunta a la cabecera de registro `[L][tipo][oid][0][ver]` del `.plf`; la última
  entrada de cada oid es la vigente. Registros: bloque de código 0x221001, DB 0x221002, red 0x221016, interfaz 0x22160C,
  sección 0x22160B. Tipos de miembro reconocidos: 0x02000001 Bool, 0x02000002 Byte, 0x02000004 Word (estos dos, sin importar aún en V16), 0x02000005 Int, 0x0200000B Time, 0x0200001F
  TON_TIME, 0x930000nn multiinstancia del FB nn. Otro tipo da error claro.
- `exportar` reconstruye bloques, números, interfaces, redes en orden, llamadas (FC/FB, multiinstancia, DB global) y DB
  globales. Los TON con DB de instancia pasan a miembros `IEC_TIMER` de `DB_TEMPORIZADORES` (V16 no genera DB de
  instancia de TON desde fuente). Lo no soportado da error por red, sin XML inventado.
- Las instrucciones de sistema usadas (GET, PUT: registro 0x221001 con `<nombre>_SFB_PART`) se omiten con un aviso.
- En un DB, el nombre va tras `01 01 03 'DB'`; antes puede aparecer la familia de CPU (`S71200` + `Default`).
- Límites: solo LAD (sin FUP, SCL, AWL ni GRAPH), comentarios de red parciales, redes vacías no exportadas.

## 6. Trampas aprendidas

- PS 5.1: `$x = switch (...) { 'a' { $coleccionTia } }` desenrolla la colección (vacía → `$null`): asignar dentro de cada rama.
- Una importación fallida cierra TIA y pierde lo no guardado: se guarda antes de cada importación; el proyecto de
  destino es desechable.
- Nombres repetidos en el origen (dos proyectos mezclados): `-Import` se niega.
- `FirstScan` y demás marcas de sistema son hardware: hay que activarlas en la CPU de destino.
- Fuentes SCL: CRLF obligatorio y `TITLE = "..."` con comillas dobles.
- Un DB de instancia generado desde fuente necesita su FB ya en el proyecto.

## 7. Trabajo pendiente

1. Probar la vía A y la B con XML y fuentes reales exportados de V18.
2. Probar cualquier otra versión (V17, V19, V20, V21) y ajustar la tabla de namespaces con lo que se encuentre.
3. Vía C: FUP y SCL (buscar en el `.plf` el XML interno de esos lenguajes con un proyecto real que los tenga).
