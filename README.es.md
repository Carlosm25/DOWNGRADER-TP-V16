# Migrador TIA Portal → V16

[English](README.md) | **Español**

Pasa el programa de PLC (bloques OB/FC/FB/DB, tipos UDT y tablas de variables) de proyectos de TIA Portal más nuevos
a **TIA Portal V16**, que no sabe abrir proyectos de versiones posteriores.

> **Estado: solo probado con proyectos de TIA Portal V18.** Los scripts aceptan V17–V21 en el inventario y en la
> traducción, pero con esas versiones **no se ha probado nada**. Úsalo con otras versiones bajo tu responsabilidad y
> revisa el resultado en TIA V16.

**Lo que viaja**: bloques, tipos y tablas de variables.
**Lo que no viaja**: hardware y sus parámetros (CPU, marcas de sistema y de ciclo, OPC UA, IP), HMI, objetos
tecnológicos, alarmas y librerías. Eso se rehace a mano en V16.

**Límites de la vía C** (leer el `.ap18` directamente):

- Solo LAD. FUP, SCL, AWL y GRAPH no están soportados.
- Solo tipos `Bool`, `Byte`, `Word`, `Int`, `Time` y temporizadores IEC (`TON`). `Real`, `DInt`, `String`, arrays, structs y UDT dan error.
- De los OB, solo se exporta el OB1.
- Los valores de arranque, la remanencia y el número original de los DB **no se conservan**: revísalos a mano.

Los bloques de seguridad (F) y los protegidos con know-how no se han probado. No uses esta herramienta con programas de
seguridad. Compilar sin errores no demuestra que el comportamiento sea idéntico: compara con el original y prueba en
simulación antes de cargarlo en una máquina real.

## Tres vías

| Vía | Necesitas | Entrada | Herramienta | Estado |
|---|---|---|---|---|
| **A. XML** | Un TIA nuevo para exportar | Carpeta de XML SimaticML | `tools/Migrar-V18aV16.ps1` | Solo con XML sintéticos (exports de V16 con versión y namespaces cambiados). **Sin XML reales de V18** |
| **B. Fuentes** | Un TIA nuevo ("Generar fuente desde bloques") | `.scl` `.db` `.udt` | `tools/Migrar-V18aV16.ps1` | Solo con fuentes `.scl` de DB generadas por `plf_kop`. **Sin fuentes reales de V18** |
| **C. Binario** | Solo la carpeta del proyecto `.ap18` | `System/PEData.plf` + `System/PEData.idx` | `tools/plf_kop.py` + `tools/Migrar-V18aV16.ps1` | **Probada con dos proyectos `.ap18` reales**: importa y compila en V16 sin errores |

## Requisitos

- Windows con **TIA Portal V16** y **TIA Portal Openness V16**. Tu usuario debe estar en el grupo `Siemens TIA Openness`.
- **Windows PowerShell 5.1** (`powershell.exe`). No funciona con PowerShell 7 (`pwsh`).
- **Python 3.9+** para la vía C. Solo biblioteca estándar.
- El análisis en seco usa los XSD de V16 en
  `C:\Program Files\Siemens\Automation\Portal V16\PublicAPI\V16\Schemas` (vienen con TIA V16).

## Estructura

```
tools/
  MigradorGUI.ps1                  Ventana de escritorio (WinForms): lanza los scripts de abajo
  Instalar-MigradorEscritorio.ps1  Crea o quita el acceso directo "Migrador V18 a V16"
  Migrar-V18aV16.ps1               Inventario, análisis en seco e importación en TIA V16
  TraducirSimaticML.ps1            Traduce SimaticML al formato V16 y lo valida con los XSD de V16
  plf_kop.py                       Vía C: lee las redes KOP del PEData.plf sin TIA y las exporta a SimaticML V16
TiaCommon.ps1                      Funciones Openness (conexión, importación, compilación)
kop_lib.py                         Generador de bloques KOP en SimaticML V16 (lo usa plf_kop)
tests/test_plf_kop.py              Tests sin TIA
docs/know-how.md                   Formatos, decisiones, trampas y estado por versión
```

## Uso

### Ventana de escritorio

```powershell
powershell -NoProfile -File tools\Instalar-MigradorEscritorio.ps1          # crea el acceso directo
powershell -NoProfile -File tools\Instalar-MigradorEscritorio.ps1 -Quitar  # lo quita
powershell -STA -NoProfile -File tools\MigradorGUI.ps1                     # o abrirla directamente
```

- **Analizar (seco)**: inventario y análisis sin tocar TIA.
- **Importar en TIA V16**: importa en el proyecto `<destino>\<Id>` abierto en TIA V16 (pide confirmación).
  Acepta directamente el proyecto `.ap18`: antes lo exporta por la vía C y, si hay errores, para sin tocar TIA. En línea
  de comandos, `-Import` hace lo mismo.
- **Redes KOP del .ap18**: lista las redes del proyecto (`plf_kop.py listar`).

El informe se guarda en `<destino>\_migrar_*.md` o `_kop_*.md`. La configuración, en `%APPDATA%\MigradorV16\migrador.json`.

### Vía C: solo tienes el `.ap18`

El proyecto tiene que estar **descomprimido**: una carpeta con `System\PEData.plf` y `System\PEData.idx`. Un `.zap18`
hay que recuperarlo antes en TIA V18.

```powershell
# 1) Ver las redes (opcional)
python tools\plf_kop.py listar "C:\proyectos\MiProyecto" --informe redes.md

# 2) Exportar a SimaticML V16
python tools\plf_kop.py exportar "C:\proyectos\MiProyecto" --out C:\migrado\MiProyecto

# 3) Revisar en seco e importar (ver "Importar" más abajo)
.\tools\Migrar-V18aV16.ps1 -Origen C:\migrado\MiProyecto
.\tools\Migrar-V18aV16.ps1 -Origen C:\migrado\MiProyecto -Import -Id MiProyecto -WorkRoot C:\v16
```

`exportar` escribe `gen\*.xml` (bloques), `plc\DBs.scl` (DB globales), `plc\inst_*.scl` (DB de instancia),
`plc\variables.csv` (variables PLC usadas en el programa) e `informe.md`. Sale con código 2 si hay errores. **Si
`informe.md` tiene la sección "Errores", no importes todavía**: los bloques afectados faltan o están incompletos.

Solo LAD: contactos, bobinas, O, comparadores, MOVE, TON y llamadas a FC/FB (también multiinstancia). FUP, SCL, AWL y
GRAPH no están soportados: dan error por red, nunca XML inventado.

### Vías A/B: tienes un TIA nuevo (experimental)

Sin probar con XML ni fuentes reales de V18. Las fuentes se ordenan por extensión (`.udt`, `.scl`, `.db`) y no se
analizan sus dependencias, salvo los DB de instancia de un FB que viene en XML.

Exporta desde TIA V18 los bloques, tipos y tablas de variables a XML (vía A) o genera fuentes desde los bloques (vía B),
todo en una carpeta.

```powershell
.\tools\Migrar-V18aV16.ps1 -Origen C:\exports\MiProyecto -Informe informe.md      # análisis en seco
.\tools\Migrar-V18aV16.ps1 -Origen C:\exports\MiProyecto -Import -Id MiProyecto   # importar
```

Con una carpeta que solo tiene proyectos (`.apNN`, `.zapNN`, `.zip`), el script hace un inventario.

### Importar

1. Crea en TIA V16 un proyecto **nuevo y vacío** con la CPU en `<WorkRoot>\<Id>` (por defecto `work\<Id>` junto al
   repositorio). La importación sobrescribe los bloques con el mismo nombre.
2. Si el programa usa `FirstScan` u otras marcas de sistema, actívalas en la CPU (Propiedades → Marcas de sistema y de ciclo).
3. Déjalo **abierto, offline y guardado**. Una importación fallida puede cerrar TIA.
4. Lanza `-Import`. El script busca el proyecto en todos los TIA abiertos y exige una sola coincidencia.
5. Compila en TIA V16.

Orden de importación: variables de `variables.csv` (en la tabla de variables estándar, salvo las que ya existan en otra), fuentes, XML en orden de
dependencias y, al final, las fuentes de DB de instancia de FB que vienen en XML. Se trabaja sobre copias traducidas en
`<WorkRoot>\<Id>\_migrar\`: los originales no se tocan. Lo no traducible, y todo lo que lo usa, se salta y se informa.

## Limitaciones conocidas

- Un XML que valida contra los XSD de V16 puede fallar al importar o compilar: instrucciones o versiones nuevas solo
  las detecta TIA V16.
- Software Units (`<Namespace>` con valor) y Named Value Types (`Scope="NamedValueConstant"`) no existen en V16: el
  bloque se salta.
- Vía C: comentarios de red parciales; las redes vacías no se exportan.

## Tests

```powershell
python -m unittest discover -s tests -v
```

No necesitan TIA ni proyectos reales.

## Licencia

[MIT](LICENSE). TIA Portal, Openness y SIMATIC son marcas de Siemens AG. Este proyecto no está afiliado a Siemens y no
incluye DLL ni esquemas de Siemens.
