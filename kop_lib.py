"""kop_lib - Genera bloques KOP (LAD) SimaticML para importar en TIA Portal V16 por Openness.

Estructura copiada de XML exportados reales de TIA V16: Access GlobalVariable, Parts
Contact / Contact negado / O (Cardinality) / Coil / Sr, Wires con Powerrail, NameCon e IdentCon.
No usar Parts que no aparezcan en un export real.

Lógica de una red (expresión):
    "A"            contacto NA de la variable A
    "!A"           contacto NC (negado)
    ["A", "!B"]    serie (lista)
    P("A", "B")    paralelo (rama OR -> Part O)
    Ton("DB_Tiempos.T1", "T#5S")  temporizador TON en serie: IN = lo anterior, sale Q (ET sin conectar -> OpenCon).
                   Instancia = miembro IEC_TIMER de un DB global creado en una fuente SCL
                   (Openness V16 no genera DB de instancia individuales de TON desde SCL; DB global sí).
    Ctu("DB_Contadores.C1", pv=10, r="RESET", cv="CUENTA")  contador CTU en serie: CU = lo anterior, sale Q.
                   R por variable Bool (o sin conectar), PV constante Int o variable, CV a variable Int (o sin conectar).
    Cmp("Ge", "CUENTA", 8)  comparador en serie (Eq, Ge... con SrcType Int): pre = lo anterior, sale out.
Salidas: Coil("Q") o Sr(set_expr, reset_expr, "Q").

    b = Bloque("OB_Ciclo", numero=123, titulo="Ciclo de usuario")
    b.red("Marcha/Paro", [P("MARCHA", "MOTOR"), "!PARO"], Coil("MOTOR"))
    b.save(Path("gen"))
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from xml.sax.saxutils import escape

_CABECERA = """<?xml version="1.0" encoding="utf-8"?>
<Document>
  <Engineering version="V16" />
  <DocumentInfo>
    <Created>2026-01-01T00:00:00.0000000Z</Created>
    <ExportSetting>WithDefaults</ExportSetting>
    <InstalledProducts>
      <Product>
        <DisplayName>Totally Integrated Automation Portal</DisplayName>
        <DisplayVersion>V16</DisplayVersion>
      </Product>
      <Product>
        <DisplayName>STEP 7 Professional</DisplayName>
        <DisplayVersion>V16</DisplayVersion>
      </Product>
    </InstalledProducts>
  </DocumentInfo>
  """  # misma forma que la cabecera de un export real de TIA V16


@dataclass(frozen=True)
class P:
    """Ramas en paralelo (OR)."""
    ramas: tuple

    def __init__(self, *ramas):
        if len(ramas) < 2:
            raise ValueError("Un paralelo necesita al menos 2 ramas.")
        object.__setattr__(self, "ramas", tuple(ramas))


@dataclass(frozen=True)
class Ton:
    """Temporizador TON (Part TON Version 1.0 del export). pt: constante T#... o variable Time."""
    instancia: str
    pt: str


@dataclass(frozen=True)
class Ctu:
    """Contador CTU (Part CTU Version 1.0 del export, value_type Int)."""
    instancia: str
    pv: object
    r: str | None = None
    cv: str | None = None


@dataclass(frozen=True)
class Ctud:
    """Contador CTUD (Part CTUD Version 1.0, value_type Int). CU = corriente de la red; CD/R/LD = operandos (o None);
    pv = valor de preselección; salida de la red: QU (CV >= PV); qd/cv: variables para QD (CV <= 0) y CV (o None)."""
    instancia: str
    pv: object
    cd: str | None = None
    r: str | None = None
    ld: str | None = None
    qd: str | None = None
    cv: str | None = None


@dataclass(frozen=True)
class Cmp:
    """Comparador (Eq, Ge... del export). in1/in2: variable o entero (LiteralConstant)."""
    op: str
    in1: object
    in2: object
    tipo: str = "Int"


@dataclass(frozen=True)
class Move:
    """MOVE como salida de red (Part Move del export, DisabledENO, Card 1): copia valor -> destino si hay corriente."""
    valor: object
    destino: str
    tipo: str = "Int"


@dataclass(frozen=True)
class Coil:
    var: str


@dataclass(frozen=True)
class Sr:
    """Flip-flop SR (prioridad a reset): set y reset son expresiones; var es el bit de memoria."""
    set: object
    reset: object
    var: str


class _Red:
    """Grafo de una red: Access, Parts y Wires con UId únicos (contador desde 21, como el export)."""

    def __init__(self):
        self._uid = 20
        self.access: list[tuple[int, str, str]] = []  # (uid, scope, valor)
        self.parts: list[tuple[int, str]] = []  # (uid, xml)
        self.fuentes: dict = {}  # fuente -> [NameCon destino]; fuente = "rail" | (uid, pin)
        self.idents: list[tuple[int, int, str]] = []  # (access_uid, part_uid, pin)

    def uid(self) -> int:
        self._uid += 1
        return self._uid

    def _acceso(self, var: str) -> int:
        if not var or var.startswith("!") or var == "#":
            raise ValueError(f"Nombre de variable inválido: {var!r}")
        u = self.uid()
        if var.startswith("#"):  # parametro/variable local del bloque (como se escribe en TIA)
            self.access.append((u, "LocalVariable", var[1:]))
        else:
            self.access.append((u, "GlobalVariable", var))
        return u

    def _constante(self, valor: str) -> int:
        u = self.uid()
        self.access.append((u, "TypedConstant", valor))
        return u

    def _literal(self, valor: int, tipo: str) -> int:
        u = self.uid()
        self.access.append((u, "LiteralConstant", f"{tipo}|{valor}"))
        return u

    def _operando(self, v, tipo: str = "Int") -> int:
        """Entero -> LiteralConstant del tipo; 'T#..' -> TypedConstant; texto -> variable global."""
        if isinstance(v, bool):
            raise TypeError("Operando booleano no soportado en cajas.")
        if isinstance(v, int):
            return self._literal(v, tipo)
        if not isinstance(v, str) or not v:
            raise TypeError(f"Operando no soportado: {v!r} (usa un entero o el nombre de una variable).")
        return self._constante(v) if v.upper().startswith("T#") else self._acceso(v)

    @staticmethod
    def _instancia(nombre: str) -> str:
        return "".join(f'        <Component Name="{_attr(c)}" />\n' for c in nombre.split("."))

    def _conecta(self, fuente, uid: int, pin: str):
        self.fuentes.setdefault(fuente, []).append((uid, pin))

    def expr(self, e, fuente):
        """Construye la expresión alimentada desde 'fuente' y devuelve su salida."""
        if isinstance(e, str):
            neg = e.startswith("!")
            u_acc = self._acceso(e[1:] if neg else e)
            u = self.uid()
            self.parts.append((u, f'    <Part Name="Contact" UId="{u}">\n      <Negated Name="operand" />\n    </Part>'
                               if neg else f'    <Part Name="Contact" UId="{u}" />'))
            self._conecta(fuente, u, "in")
            self.idents.append((u_acc, u, "operand"))
            return (u, "out")
        if isinstance(e, list):
            if not e:
                raise ValueError("Serie vacía.")
            for x in e:
                fuente = self.expr(x, fuente)
            return fuente
        if isinstance(e, Ton):
            if not e.instancia:
                raise ValueError("Ton necesita el nombre del DB de instancia.")
            u_pt = self._constante(e.pt) if e.pt.upper().startswith("T#") else self._acceso(e.pt)
            u = self.uid()
            u_inst = self.uid()
            # "#T" = multiinstancia (variable Static TON_TIME del FB); "DB.miembro" = miembro IEC_TIMER de un DB global
            local = e.instancia.startswith("#")
            nombres = (e.instancia[1:] if local else e.instancia).split(".")  # "#DATOS.TV": un Component por nivel
            comps = "".join(f'        <Component Name="{_attr(c)}" />\n' for c in nombres)
            self.parts.append((u, f'    <Part Name="TON" Version="1.0" UId="{u}">\n'
                                  f'      <Instance Scope="{"LocalVariable" if local else "GlobalVariable"}" UId="{u_inst}">\n'
                                  f'{comps}'
                                  f'      </Instance>\n'
                                  f'      <TemplateValue Name="time_type" Type="Type">Time</TemplateValue>\n'
                                  f'    </Part>'))
            self._conecta(fuente, u, "IN")
            self.idents.append((u_pt, u, "PT"))
            self._conecta((u, "ET"), None, "open")
            return (u, "Q")
        if isinstance(e, Ctu):
            if not e.instancia:
                raise ValueError("Ctu necesita la instancia (#Static CTU_INT del FB o miembro IEC_COUNTER de un DB global).")
            u_pv = self._operando(e.pv)
            u_r = self._acceso(e.r) if e.r else None
            u_cv = self._acceso(e.cv) if e.cv else None
            u = self.uid()
            u_inst = self.uid()
            # "#C" = multiinstancia (variable Static CTU_INT del FB); "DB.miembro" = miembro IEC_COUNTER de un DB global
            local = e.instancia.startswith("#")
            self.parts.append((u, f'    <Part Name="CTU" Version="1.0" UId="{u}">\n'
                                  f'      <Instance Scope="{"LocalVariable" if local else "GlobalVariable"}" UId="{u_inst}">\n'
                                  f'{self._instancia(e.instancia[1:] if local else e.instancia)}'
                                  f'      </Instance>\n'
                                  f'      <TemplateValue Name="value_type" Type="Type">Int</TemplateValue>\n'
                                  f'    </Part>'))
            self._conecta(fuente, u, "CU")
            if u_r:
                self.idents.append((u_r, u, "R"))
            else:
                self._conecta(("open", u), u, "R")
            self.idents.append((u_pv, u, "PV"))
            self._conecta((u, "CV"), u_cv, "ident" if u_cv else "open")
            return (u, "Q")
        if isinstance(e, Ctud):
            if not e.instancia:
                raise ValueError("Ctud necesita la instancia (#Static CTUD_INT del FB o miembro IEC_COUNTER de un DB global).")
            ops = {pin: (self._acceso(v) if v else None) for pin, v in (("CD", e.cd), ("R", e.r), ("LD", e.ld))}
            u_pv = self._operando(e.pv)
            u_qd = self._acceso(e.qd) if e.qd else None
            u_cv = self._acceso(e.cv) if e.cv else None
            u = self.uid()
            u_inst = self.uid()
            local = e.instancia.startswith("#")
            scope = "LocalVariable" if local else "GlobalVariable"
            self.parts.append((u, f'    <Part Name="CTUD" Version="1.0" UId="{u}">' + "\n"
                                  f'      <Instance Scope="{scope}" UId="{u_inst}">' + "\n"
                                  f'{self._instancia(e.instancia[1:] if local else e.instancia)}'
                                  '      </Instance>\n'
                                  '      <TemplateValue Name="value_type" Type="Type">Int</TemplateValue>\n'
                                  '    </Part>'))
            self._conecta(fuente, u, "CU")
            for pin, a in ops.items():
                if a:
                    self.idents.append((a, u, pin))
                else:
                    self._conecta(("open", u, pin), u, pin)
            self.idents.append((u_pv, u, "PV"))
            self._conecta((u, "QD"), u_qd, "ident" if u_qd else "open")
            self._conecta((u, "CV"), u_cv, "ident" if u_cv else "open")
            return (u, "QU")
        if isinstance(e, Cmp):
            if e.op not in ("Eq", "Ne", "Ge", "Gt", "Le", "Lt"):
                raise ValueError(f"Comparador no soportado: {e.op}")
            if e.tipo not in ("Int", "DInt", "Real", "Word", "Time"):
                raise ValueError(f"Tipo de comparador no soportado: {e.tipo}")
            u1 = self._operando(e.in1, e.tipo)
            u2 = self._operando(e.in2, e.tipo)
            u = self.uid()
            self.parts.append((u, f'    <Part Name="{e.op}" UId="{u}">\n'
                                  f'      <TemplateValue Name="SrcType" Type="Type">{escape(e.tipo)}</TemplateValue>\n'
                                  f'    </Part>'))
            self._conecta(fuente, u, "pre")
            self.idents.append((u1, u, "in1"))
            self.idents.append((u2, u, "in2"))
            return (u, "out")
        if isinstance(e, P):
            salidas = [self.expr(r, fuente) for r in e.ramas]
            u = self.uid()
            self.parts.append((u, f'    <Part Name="O" UId="{u}">\n'
                                  f'      <TemplateValue Name="Card" Type="Cardinality">{len(salidas)}</TemplateValue>\n'
                                  f'    </Part>'))
            for i, s in enumerate(salidas, 1):
                self._conecta(s, u, f"in{i}")
            return (u, "out")
        raise TypeError(f"Expresión no soportada: {e!r}")

    def salida(self, s, fuente):
        if isinstance(s, Coil):
            u_acc = self._acceso(s.var)
            u = self.uid()
            self.parts.append((u, f'    <Part Name="Coil" UId="{u}" />'))
            self._conecta(fuente, u, "in")
            self.idents.append((u_acc, u, "operand"))
            return
        if isinstance(s, Move):
            u_in = self._operando(s.valor, s.tipo)
            u_out = self._acceso(s.destino)
            u = self.uid()
            self.parts.append((u, f'    <Part Name="Move" UId="{u}" DisabledENO="true">\n'
                                  f'      <TemplateValue Name="Card" Type="Cardinality">1</TemplateValue>\n'
                                  f'    </Part>'))
            self._conecta(fuente, u, "en")
            self.idents.append((u_in, u, "in"))
            self._conecta((u, "out1"), u_out, "ident")
            return
        raise TypeError(f"Salida no soportada: {s!r}")

    def llamada(self, bloque: str, params: list | None = None, instancia: str | None = None):
        """params: [(pin, seccion Input|Output|InOut, tipo, operando)]. Input/InOut: operando -> pin; Output: pin -> operando.
        instancia: DB de instancia -> llamada a FB (CallInfo BlockType FB + Instance); sin ella, llamada a FC."""
        if not bloque:
            raise ValueError("Falta el nombre del bloque llamado.")
        params = params or []
        accs = []
        for pin, sec, tipo, op in params:
            if sec not in ("Input", "Output", "InOut"):
                raise ValueError(f"Sección de parámetro inválida: {sec}")
            accs.append(self._operando(op, tipo) if sec == "Input" else self._acceso(op))
        u = self.uid()
        hijos = ""
        if instancia:
            # "#M" = multiinstancia (Static del FB llamante con tipo "FB_x"); si no, DB de instancia global
            local = instancia.startswith("#")
            hijos += (f'        <Instance Scope="{"LocalVariable" if local else "GlobalVariable"}" UId="{self.uid()}">\n'
                      + "".join(f'          <Component Name="{_attr(c)}" />\n'
                                for c in (instancia[1:] if local else instancia).split("."))
                      + '        </Instance>\n')
        hijos += "".join(f'        <Parameter Name="{_attr(pin)}" Section="{sec}" Type="{_attr(tipo)}" />\n'
                         for pin, sec, tipo, _ in params)
        tb = "FB" if instancia else "FC"
        info = (f'      <CallInfo Name="{_attr(bloque)}" BlockType="{tb}">\n{hijos}      </CallInfo>\n' if hijos
                else f'      <CallInfo Name="{_attr(bloque)}" BlockType="{tb}" />\n')
        self.parts.append((u, f'    <Call UId="{u}">\n{info}    </Call>'))
        self._conecta("rail", u, "en")
        for (pin, sec, _, _), a in zip(params, accs):
            if sec == "Output":
                self._conecta((u, pin), a, "ident")
            else:
                self.idents.append((a, u, pin))

    def sr(self, s: Sr):
        q_set = self.expr(s.set, "rail")
        q_res = self.expr(s.reset, "rail")
        u_acc = self._acceso(s.var)
        u = self.uid()
        self.parts.append((u, f'    <Part Name="Sr" UId="{u}" />'))
        self._conecta(q_set, u, "s")
        self._conecta(q_res, u, "r1")
        self.idents.append((u_acc, u, "operand"))

    def xml(self) -> str:
        out = ["<Parts>"]
        for u, scope, val in self.access:
            if scope == "TypedConstant":
                out.append(f'    <Access Scope="TypedConstant" UId="{u}">\n      <Constant>\n'
                           f'        <ConstantValue>{escape(val)}</ConstantValue>\n      </Constant>\n    </Access>')
            elif scope == "LiteralConstant":
                tipo, valor = val.split("|", 1)
                out.append(f'    <Access Scope="LiteralConstant" UId="{u}">\n      <Constant>\n'
                           f'        <ConstantType>{escape(tipo)}</ConstantType>\n'
                           f'        <ConstantValue>{escape(valor)}</ConstantValue>\n      </Constant>\n    </Access>')
            else:  # GlobalVariable ("DB.miembro" -> un Component por nivel, como un export real) o LocalVariable
                comps = val.split(".")  # "#DATOS.ETAPA" -> DATOS, ETAPA (export real LOGICA.xml)
                cs = "".join(f'        <Component Name="{_attr(c)}" />\n' for c in comps)
                out.append(f'    <Access Scope="{scope}" UId="{u}">\n      <Symbol>\n{cs}      </Symbol>\n    </Access>')
        out += [x for _, x in self.parts]
        out.append("  </Parts>\n  <Wires>")
        # Orden de los wires como en el export: por UId del part que da la fuente; el rail primero
        wires = []
        for fuente, destinos in self.fuentes.items():
            clave = 0 if fuente == "rail" else fuente[1] if fuente[0] == "open" else fuente[0]
            wires.append((clave, 0, fuente, destinos))
        for a, p, pin in self.idents:
            wires.append((p, 1, ("ident", a), [(p, pin)]))
        wires.sort(key=lambda w: (w[0], w[1]))
        for _, _, fuente, destinos in wires:
            u = self.uid()
            lines = [f'    <Wire UId="{u}">']
            if fuente == "rail":
                lines.append("      <Powerrail />")
            elif fuente[0] == "ident":
                lines.append(f'      <IdentCon UId="{fuente[1]}" />')
            elif fuente[0] == "open":  # entrada de caja sin conectar (p. ej. R del CTU): OpenCon -> NameCon
                lines.append(f'      <OpenCon UId="{self.uid()}" />')
            else:
                lines.append(f'      <NameCon UId="{fuente[0]}" Name="{fuente[1]}" />')
            for d, pin in destinos:
                if pin == "open":
                    lines.append(f'      <OpenCon UId="{self.uid()}" />')
                elif pin == "ident":  # salida de caja a variable (p. ej. CV): NameCon -> IdentCon
                    lines.append(f'      <IdentCon UId="{d}" />')
                else:
                    lines.append(f'      <NameCon UId="{d}" Name="{pin}" />')
            lines.append("    </Wire>")
            out.append("\n".join(lines))
        out.append("  </Wires>\n")
        return ("<FlgNet xmlns=\"http://www.siemens.com/automation/Openness/SW/NetworkSource/FlgNet/v4\">\n  "
                + "\n".join(out) + "</FlgNet>")


def _attr(v: str) -> str:
    return escape(v, {chr(34): "&quot;"})


def _texto(id_: int, comp: str, texto: str, sangria: str) -> str:
    t = f"<Text>{escape(texto)}</Text>" if texto else "<Text />"
    s = sangria
    return (f'{s}<MultilingualText ID="{id_:X}" CompositionName="{comp}">\n'
            f'{s}  <ObjectList>\n'
            f'{s}    <MultilingualTextItem ID="{id_ + 1:X}" CompositionName="Items">\n'
            f'{s}      <AttributeList>\n'
            f'{s}        <Culture>es-ES</Culture>\n'
            f'{s}        {t}\n'
            f'{s}      </AttributeList>\n'
            f'{s}    </MultilingualTextItem>\n'
            f'{s}  </ObjectList>\n'
            f'{s}</MultilingualText>')


def _cabecera() -> str:
    """Cabecera <?xml ...><Document>... hasta antes del bloque."""
    return _CABECERA


_INTERFAZ_OB = """<Sections xmlns="http://www.siemens.com/automation/Openness/SW/Interface/v4">
  <Section Name="Input">
    <Member Name="Initial_Call" Datatype="Bool" Accessibility="Public" Informative="true">
      <Comment>
        <MultiLanguageText Lang="en-US">Initial call of this OB</MultiLanguageText>
      </Comment>
    </Member>
    <Member Name="Remanence" Datatype="Bool" Accessibility="Public" Informative="true">
      <Comment>
        <MultiLanguageText Lang="en-US">=True, if remanent data are available</MultiLanguageText>
      </Comment>
    </Member>
  </Section>
  <Section Name="Temp" />
  <Section Name="Constant" />
</Sections>"""


_INTERFAZ_OB_CICLICO = """<Sections xmlns="http://www.siemens.com/automation/Openness/SW/Interface/v4">
  <Section Name="Input">
    <Member Name="Initial_Call" Datatype="Bool" Accessibility="Public" Informative="true">
      <Comment>
        <MultiLanguageText Lang="en-US">Initial call of this OB</MultiLanguageText>
      </Comment>
    </Member>
    <Member Name="Event_Count" Datatype="Int" Accessibility="Public" Informative="true">
      <Comment>
        <MultiLanguageText Lang="en-US">Number of skipped events</MultiLanguageText>
      </Comment>
    </Member>
  </Section>
  <Section Name="Temp" />
  <Section Name="Constant" />
</Sections>"""


# FC sin parametros: secciones segun SW.Common_v3.xsd (SectionName_TE); Ret_Val Void.
# Validada con exports reales de TIA V16 (FC KOP y OB que la llama)
_INTERFAZ_FC = """<Sections xmlns="http://www.siemens.com/automation/Openness/SW/Interface/v4">
  <Section Name="Input" />
  <Section Name="Output" />
  <Section Name="InOut" />
  <Section Name="Temp" />
  <Section Name="Constant" />
  <Section Name="Return">
    <Member Name="Ret_Val" Datatype="Void" Accessibility="Public" />
  </Section>
</Sections>"""


class Bloque:
    """Bloque KOP: OB de ciclo (tipo "OB", ProgramCycle), FC (tipo "FC") o FB (tipo "FB", con variables Static)."""

    # Tipos de instruccion con version en la interfaz (export real: Datatype="TON_TIME" Version="1.0")
    _VERSIONES = {"TON_TIME": "1.0", "TOF_TIME": "1.0", "CTU_INT": "1.0", "CTUD_INT": "1.0"}

    def __init__(self, nombre: str, numero: int, titulo: str = "", comentario: str = "", tipo: str = "OB",
                 entradas=(), salidas=(), entradas_salidas=(), estaticas=(), ciclo_ms: int | None = None,
                 temporales=(), principal: bool = False):
        """entradas/salidas/entradas_salidas (FC y FB) y estaticas (solo FB): nombres (Bool) o tuplas (nombre, tipo).
        temporales (FC y FB): variables Temp (sin Remanence, como el export). principal (solo OB): OB1 "Main" de un
        proyecto migrado; hay que borrar antes el Main del proyecto de destino.
        ciclo_ms (solo OB): OB de alarma ciclica (SecondaryType CyclicInterrupt, n.º 30..38 o >=123) cada ciclo_ms ms.
        Validado en TIA V16: importa con CyclicTime ReadOnly y compila; TIA ignora el valor del XML y deja
        100 ms. Para otro periodo hay que hacer SetAttribute('CyclicTime', us) despues de importar."""
        norm = lambda xs: [(x, "Bool") if isinstance(x, str) else tuple(x) for x in xs]
        self.params = {"Input": norm(entradas), "Output": norm(salidas), "InOut": norm(entradas_salidas),
                       "Static": norm(estaticas), "Temp": norm(temporales)}
        if tipo not in ("OB", "FC", "FB"):
            raise ValueError(f"Tipo de bloque no soportado: {tipo}")
        if tipo == "OB" and any(self.params.values()):
            raise ValueError("Un OB de ciclo no tiene parámetros.")
        if tipo != "FB" and self.params["Static"]:
            raise ValueError("Solo un FB tiene variables estáticas (memoria propia).")
        if ciclo_ms is not None:
            if tipo != "OB" or not (30 <= numero <= 38 or 123 <= numero <= 32767) or not (1 <= ciclo_ms <= 60000):
                raise ValueError("OB ciclico: tipo OB, numero 30..38 o 123..32767 y ciclo_ms 1..60000.")
        elif principal:
            if tipo != "OB" or numero != 1:
                raise ValueError("principal: solo para el OB 1 (Main).")
        elif tipo == "OB" and (numero == 1 or not (123 <= numero <= 32767)):
            raise ValueError("OB de ciclo de usuario: número 123..32767 (el 1 es el Main del proyecto).")
        if tipo in ("FC", "FB") and not (1 <= numero <= 65535):
            raise ValueError(f"{tipo}: número 1..65535.")
        self.nombre, self.numero, self.titulo, self.comentario, self.tipo = nombre, numero, titulo, comentario, tipo
        self.ciclo_ms = ciclo_ms
        self.redes: list[tuple[str, str, str]] = []  # (titulo, comentario, flgnet)

    def _miembro(self, n: str, t: str, temp: bool = False) -> str:
        ver = f' Version="{self._VERSIONES[t]}"' if t in self._VERSIONES else ""
        # como el export real de un FB; una multiinstancia de FB ("FB_x") no admite Remanence (lo rechaza el import)
        rem = ' Remanence="NonRetain"' if self.tipo == "FB" and not t.startswith('"') and not temp else ""
        return f'    <Member Name="{_attr(n)}" Datatype="{_attr(t)}"{ver}{rem} Accessibility="Public" />'

    def _interfaz_fc(self) -> str:
        if self.tipo == "FC" and not any(self.params.values()):
            return _INTERFAZ_FC
        lin = ['<Sections xmlns="http://www.siemens.com/automation/Openness/SW/Interface/v4">']
        for sec in ("Input", "Output", "InOut") + (("Static",) if self.tipo == "FB" else ()):
            ms = self.params[sec]
            if not ms:
                lin.append(f'  <Section Name="{sec}" />')
                continue
            lin.append(f'  <Section Name="{sec}">')
            lin += [self._miembro(n, t) for n, t in ms]
            lin.append("  </Section>")
        if self.params["Temp"]:
            lin += ['  <Section Name="Temp">'] + [self._miembro(n, t, temp=True) for n, t in self.params["Temp"]] + ["  </Section>"]
        else:
            lin.append('  <Section Name="Temp" />')
        lin.append('  <Section Name="Constant" />')
        if self.tipo == "FC":
            lin += ['  <Section Name="Return">', '    <Member Name="Ret_Val" Datatype="Void" Accessibility="Public" />',
                    "  </Section>"]
        lin.append("</Sections>")
        return "\n".join(lin)

    def llamada(self, titulo: str, bloque: str, comentario: str = "", entradas: dict | None = None,
                salidas: dict | None = None, entradas_salidas: dict | None = None, tipo: str = "Bool",
                instancia: str | None = None):
        """Red con la llamada a una FC, o a un FB si se da su DB de instancia (Part Call + CallInfo, desde el rail).
        entradas/salidas/entradas_salidas: {pin: operando} (tipo por defecto) o {pin: (operando, tipo)}."""
        def lista(d, sec):
            return [(p, sec, o[1], o[0]) if isinstance(o, tuple) else (p, sec, tipo, o) for p, o in (d or {}).items()]
        params = lista(entradas, "Input") + lista(salidas, "Output") + lista(entradas_salidas, "InOut")
        r = _Red()
        r.llamada(bloque, params, instancia)
        self.redes.append((titulo, comentario, r.xml()))
        return self

    def red(self, titulo: str, logica, salida, comentario: str = ""):
        """logica None: la salida cuelga directamente del raíl (se ejecuta en cada ciclo, p. ej. un MOVE de datos)."""
        r = _Red()
        r.salida(salida, "rail" if logica is None else r.expr(logica, "rail"))
        self.redes.append((titulo, comentario, r.xml()))
        return self

    def red_xml(self, titulo: str, flgnet: str, comentario: str = ""):
        """Red ya construida (FlgNet v4), p. ej. traducida de un proyecto V17+ por tools/plf_kop.py."""
        if not flgnet.lstrip().startswith("<FlgNet"):
            raise ValueError("red_xml espera un FlgNet.")
        self.redes.append((titulo, comentario, flgnet))
        return self

    def red_vacia(self, titulo: str = "", comentario: str = ""):
        """Red sin contenido (conserva la numeración de un original con redes vacías)."""
        self.redes.append((titulo, comentario, ""))
        return self

    def red_sr(self, titulo: str, sr: Sr, comentario: str = ""):
        r = _Red()
        r.sr(sr)
        self.redes.append((titulo, comentario, r.xml()))
        return self

    def xml(self) -> str:
        if not self.redes:
            raise ValueError("El bloque no tiene redes.")
        p = []
        p.append(_cabecera())
        cic = self.ciclo_ms is not None
        p.append(f'<SW.Blocks.{self.tipo} ID="0">\n    <AttributeList>\n      <AutoNumber>false</AutoNumber>\n'
                 + (f"      <CyclicTime ReadOnly=\"true\">{self.ciclo_ms * 1000}</CyclicTime>\n" if cic else "")
                 + '      <HeaderAuthor />\n      <HeaderFamily />\n      <HeaderName />\n'
                 '      <HeaderVersion>0.1</HeaderVersion>\n')
        itf = (_INTERFAZ_OB_CICLICO if cic else _INTERFAZ_OB) if self.tipo == "OB" else self._interfaz_fc()
        p.append(f"      <Interface>{itf}</Interface>\n")
        fb = self.tipo == "FB"   # atributos propios del FB, como en el export real
        p.append("      <IsIECCheckEnabled>false</IsIECCheckEnabled>\n"
                 + ("      <IsRetainMemResEnabled>false</IsRetainMemResEnabled>\n" if fb else "")
                 + "      <MemoryLayout>Optimized</MemoryLayout>\n"
                 + ("      <MemoryReserve>100</MemoryReserve>\n" if fb else "")
                 + f"      <Name>{escape(self.nombre)}</Name>\n      <Number>{self.numero}</Number>\n"
                 + "      <ProgrammingLanguage>LAD</ProgrammingLanguage>\n"
                 + (f"      <SecondaryType>{'CyclicInterrupt' if cic else 'ProgramCycle'}</SecondaryType>\n"
                    if self.tipo == "OB" else "")
                 + "      <SetENOAutomatically>false</SetENOAutomatically>\n    </AttributeList>\n    <ObjectList>\n")
        p.append(_texto(1, "Comment", self.comentario, "      ") + "\n")
        n = 3
        for titulo, coment, flg in self.redes:
            p.append(f'      <SW.Blocks.CompileUnit ID="{n:X}" CompositionName="CompileUnits">\n'
                     + (f"        <AttributeList>\n          <NetworkSource>{flg}</NetworkSource>\n" if flg
                        else "        <AttributeList>\n          <NetworkSource />\n")
                     + "          <ProgrammingLanguage>LAD</ProgrammingLanguage>\n        </AttributeList>\n"
                     "        <ObjectList>\n")
            p.append(_texto(n + 1, "Comment", coment, "          ") + "\n")
            p.append(_texto(n + 3, "Title", titulo, "          ") + "\n")
            p.append("        </ObjectList>\n      </SW.Blocks.CompileUnit>\n")
            n += 5
        p.append(_texto(n, "Title", self.titulo, "      ") + "\n")
        p.append(f"    </ObjectList>\n  </SW.Blocks.{self.tipo}>\n</Document>")
        return "".join(p)

    def save(self, carpeta: Path) -> Path:
        carpeta.mkdir(parents=True, exist_ok=True)
        f = carpeta / f"{self.nombre}.xml"
        f.write_text(self.xml(), encoding="utf-8-sig")  # con BOM, como el export
        return f
