"""plf_kop.py - Lee las redes KOP de un proyecto TIA V17+ (.ap17..ap21) SIN TIA y las traduce a SimaticML V16.

Formato descifrado de System/PEData.plf (base de datos interna de TIA, comprobado con un .ap18):
  - Cabecera de 64 bytes: UInt32 en 0x18 = versión del formato (1800 en V18, 2000 en V20); `version_formato()`.
  - Páginas comprimidas con zlib (cabecera 78 01/5E/9C/DA, 4096 bytes descomprimidos y seguidas) y registros en claro.
  - Cada red KOP es un XML interno <FlgNet xmlns=".../2015/FunctionLadderDiagram">: Part Gate="Contact|Coil|Eq|Move|O.."
    (Negated PinName=, TemplateValue), ORef UId/RefId = operando, CRef = llamada, LRef = instrucción con instancia (TON),
    Wires con Powerrail, PCon (pin de caja) y OCon (operando). Un ORef sin RefId es un pin sin conectar.
  - Los operandos de un bloque están en <IdentXmlPart> (a menudo repartidos en varios fragmentos): cada entrada tiene
    RID (= RefId) y <C NID="red" UID="UId del ORef">. Tipos: SimpleAccess (variable PLC: SAD R=Input/Output/Memory,
    SSD AO = desplazamiento en bits), GlobalAccess (miembro de DB: AO N = DB, miembro...), InterfaceAccess (#local,
    SSD S = I/O/S/D...), LiteralConstant (CB T, SV codificado _xHHHH_), MultInstAccess, FCBlock/Instruction (llamadas).
  - Títulos/comentarios de red: registros "Visible" con texto (longitud + UTF-8) justo antes de su FlgNet.
  - La base guarda versiones antiguas de páginas: hay varias versiones de una misma red. `listar` las muestra todas;
    `exportar` elige las vigentes con System/PEData.idx (clase Vigente).
Límites: solo LAD (Contact, Coil, O, Eq/Ne/Gt/Ge/Lt/Le, Move, TON); las llamadas (CRef) se rehacen con kop_lib.llamada.
Las redes vacías no se guardan como FlgNet.

Uso:
    python tools/plf_kop.py listar <carpeta .ap18 | PEData.plf> [--informe archivo.md]
    python tools/plf_kop.py exportar <carpeta .ap18 | PEData.plf> [--out dir]   (por defecto ./export_v16)
API:
    pr = Proyecto(ruta); net = pr.red(pos); pr.titulos(net); pr.flgnet_v16(net) -> texto FlgNet v4 para kop_lib
"""
from __future__ import annotations

import bisect
import collections
import re
import struct
import sys
import zlib
import xml.etree.ElementTree as ET
from pathlib import Path
from xml.sax.saxutils import escape

OPERANDOS = ("SimpleAccess", "GlobalAccess", "InterfaceAccess", "LiteralConstant", "MultInstAccess")
GATES = {"Contact", "Coil", "O", "Eq", "Ne", "Gt", "Ge", "Lt", "Le", "Move", "PBox"}
CMP = {"Eq": "=", "Ne": "<>", "Gt": ">", "Ge": ">=", "Lt": "<", "Le": "<="}


def _xmldec(s: str) -> str:
    return re.sub(r"_x([0-9A-Fa-f]{4})_", lambda m: chr(int(m.group(1), 16)), s or "")


def _attr(v: str) -> str:
    return escape(v, {'"': "&quot;"})


def _sin_ns(x: str) -> str:
    return re.sub(r'\sxmlns="[^"]*"', "", x, count=1)


def ruta_plf(ruta) -> Path:
    p = Path(ruta)
    if p.is_dir():
        c = list(p.rglob("PEData.plf"))
        if len(c) != 1:
            raise FileNotFoundError(f"Se esperaba un System/PEData.plf en {p} (encontrados {len(c)}).")
        return c[0]
    return p


class Proyecto:
    def __init__(self, ruta):
        self.plf = ruta_plf(ruta)
        d = self.plf.read_bytes()
        self._d = d
        pages = []
        for m in re.finditer(rb"\x78[\x01\x5e\x9c\xda]", d):
            try:
                b = zlib.decompressobj().decompress(d[m.start():m.start() + 4000000])
            except zlib.error:
                continue
            if len(b) >= 50:
                pages.append((m.start(), b))
        acc, self._ini, self._off = 0, [], []
        for off, b in pages:
            self._ini.append(acc); self._off.append(off); acc += len(b)
        self._tz = b"".join(b for _, b in pages).decode("latin-1")
        self._traw = d.decode("latin-1")
        self.idents = [self._ident(p, x) for p, x in self._docs("IdentXmlPart")]
        self.idents = [i for i in self.idents if i]
        self.nets, self.ilegibles = [], []   # ilegibles: pos de FlgNet que no son XML válido (copias viejas o cortadas)
        for p, x in self._docs("FlgNet"):
            try:
                self.nets.append({"pos": p, "root": ET.fromstring(_sin_ns(x))})
            except ET.ParseError:
                self.ilegibles.append(p)
        self._textos = self._leer_textos()

    # ------------------------------------------------------------------ lectura
    def version_formato(self) -> int:
        """UInt32 en 0x18 de la cabecera de 64 bytes: 1800 = V18, 2000 = V20."""
        if len(self._d) < 64:
            raise ValueError(f"{self.plf}: cabecera truncada ({len(self._d)} bytes): archivo dañado o incompleto")
        return struct.unpack_from("<I", self._d, 0x18)[0]

    def aviso_formato(self):
        """Texto de aviso si la versión del formato no es de V17..V21 (comprobados V18 y V20); None si es conocida."""
        v = self.version_formato()
        return None if 1700 <= v <= 2100 else f"formato {v} fuera de V17..V21 (1700..2100): resultado sin garantías"

    def _fpos(self, p):
        i = bisect.bisect_right(self._ini, p) - 1
        return self._off[i]

    def _docs(self, tag):
        for txt, fp in ((self._tz, self._fpos), (self._traw, lambda p: p)):
            for m in re.finditer(r"<%s[ >].*?</%s>" % (tag, tag), txt, re.S):
                yield fp(m.start()), m.group().encode("latin-1").replace(b"\x00", b"").decode("utf-8", "replace")

    def _ident(self, pos, raw):
        try:
            root = ET.fromstring(_sin_ns(raw))
        except ET.ParseError:
            return None
        ents = []
        for el in root:
            idn = el.find("ID")
            if idn is None:
                continue
            cs = [(c.get("NID"), c.get("UID")) for c in idn.find("CS")] if idn.find("CS") is not None else []
            ssd = el.find("SSD")
            e = {"kind": el.tag, "rid": idn.get("RID"), "name": idn.get("N"), "cs": cs,
                 "aos": [(a.get("N"), int(a.get("BO") or 0)) for a in el.iter("AO")],
                 "sect": ssd.get("S") if ssd is not None else "", "ao": int(ssd.get("AO") or 0) if ssd is not None else 0}
            td = el.find("OD/TD")
            e["typ"] = td.get("T").split(":")[-1] if td is not None else ""
            cb = el.find(".//CB")
            if cb is not None:
                e["ctype"], e["sv"] = cb.get("T"), _xmldec(cb.get("SV"))
            sad = el.find("SAD")
            if sad is not None:
                e["area"] = {"Input": "I", "Output": "Q", "Memory": "M"}.get(sad.get("R"), "?")
            ents.append(e)
        return {"pos": pos, "ents": ents}

    def _leer_textos(self):
        """(pos, texto) de los registros 'Visible' con texto de red (título/comentario), en el archivo en claro."""
        out = []
        for m in re.finditer(rb"\xff\xff\xff\xff\x01\x00\x00\x00\t\x04\x16\x00\x00\x00(....)", self._d, re.S):
            n = struct.unpack("<I", m.group(1))[0]
            if 0 < n < 2000:
                out.append((m.start(), self._d[m.end():m.end() + n].decode("utf-8", "replace").rstrip()))
        return out

    # ------------------------------------------------------------------ consulta
    def red(self, pos: int):
        for n in self.nets:
            if n["pos"] == pos:
                return n
        raise KeyError(f"No hay FlgNet en pos={pos}")

    def titulos(self, net, ventana=2000):
        """Textos situados justo antes de la red (título, comentario) en el archivo."""
        return [t for p, t in self._textos if net["pos"] - ventana < p < net["pos"]
                and not any(net["pos"] > n["pos"] > p for n in self.nets)]

    @staticmethod
    def _refs(root):
        return [(el.get("UId"), el.get("RefId")) for el in root.iter()
                if el.tag in ("ORef", "CRef", "LRef", "CodeBlock", "Instance") and el.get("RefId")]

    def _cubre(self, k, nid, refs, solo_op):
        got = {}
        for e in self.idents[k]["ents"]:
            if solo_op and e["kind"] not in OPERANDOS:
                continue
            for n, cu in e["cs"]:
                if n == nid:
                    for uid, rid in refs:
                        if cu == uid and e["rid"] == rid:
                            got[(uid, rid)] = e
        return got

    def operandos(self, net):
        """-> (nid, {(uid, rid): entrada}, ambiguos). Une fragmentos cercanos; lo que falte, si todos coinciden."""
        if "_op" in net:
            return net["_op"]
        refs = self._refs(net["root"])
        orefs = {(o.get("UId"), o.get("RefId")) for o in net["root"].iter("ORef") if o.get("RefId")}
        best = None
        ks = net.get("_ks") or range(len(self.idents))   # _ks: solo los fragmentos vigentes del bloque (bloques())
        for k in ks:
            for nid in {n for e in self.idents[k]["ents"] for n, _ in e["cs"]}:
                got = self._cubre(k, nid, refs, False)
                if not got:
                    continue
                used = [k]
                for j in sorted(ks, key=lambda j: abs(self.idents[j]["pos"] - self.idents[k]["pos"])):
                    if len(got) == len(refs) or abs(self.idents[j]["pos"] - self.idents[k]["pos"]) > 60000 and not net.get("_ks"):
                        break
                    if j != k:
                        g2 = self._cubre(j, nid, [r for r in refs if r not in got], False)
                        if g2:
                            got.update(g2); used.append(j)
                sc = (len(got) == len(refs), len(got), -sum(abs(self.idents[j]["pos"] - net["pos"]) for j in used))
                if best is None or sc > best[0]:
                    best = (sc, nid, got)
        if best is None:
            net["_op"] = (None, {}, {})
            return net["_op"]
        _, nid, got = best
        # un ORef solo puede ser un operando (no la dependencia de DB ni una llamada)
        for r in list(got):
            if r in orefs and got[r]["kind"] not in OPERANDOS:
                del got[r]
        amb = {}
        for r in refs:
            if r in got:
                continue
            cands = {}
            for j in ks:
                for e in self._cubre(j, nid, [r], r in orefs).values():
                    cands.setdefault(self.texto_op(e), e)
            if len(cands) == 1:
                got[r] = next(iter(cands.values()))
            elif cands:
                amb[r] = sorted(cands)
        net["_op"] = (nid, got, amb)
        return net["_op"]

    @staticmethod
    def texto_op(e):
        k = e["kind"]
        if k == "SimpleAccess":
            return f'"{e["name"]}"'
        if k == "GlobalAccess":
            a = [n for n, _ in e["aos"]]
            return f'"{a[0]}".' + ".".join(a[1:])
        if k in ("InterfaceAccess", "MultInstAccess"):
            return "#" + (".".join(n for n, _ in e["aos"]) or e["name"])
        if k == "LiteralConstant":
            return e.get("sv", "?")
        return e["name"] or k

    # ------------------------------------------------------------------ texto legible
    def logica(self, net):
        nid, got, amb = self.operandos(net)
        byrid = {rid: e for (_, rid), e in got.items()}
        root = net["root"]
        opnd, parts = {}, {}
        for el in root.find("Parts"):
            u = el.get("UId")
            if el.tag == "ORef":
                e = byrid.get(el.get("RefId"))
                opnd[u] = self.texto_op(e) if e else ("..." if not el.get("RefId") else f"?R{el.get('RefId')}")
            elif el.tag == "Part":
                parts[u] = (el.get("Gate"), {n.get("PinName") for n in el.findall("Negated")},
                            {t.get("Name"): t.text for t in el.findall("TemplateValue")})
            elif el.tag in ("CRef", "LRef"):
                e = byrid.get(el.get("RefId")); cb = el.find("CodeBlock"); ins = el.find("Instance")
                nm = self.texto_op(byrid[cb.get("RefId")]) if cb is not None and cb.get("RefId") in byrid else (e["name"] if e else "?")
                it = self.texto_op(byrid[ins.get("RefId")]) if ins is not None and ins.get("RefId") in byrid else None
                parts[u] = ("CALL", set(), {"name": nm, "inst": it})
        src, outs = {}, collections.defaultdict(list)
        for w in root.find("Wires"):
            ch = list(w); f = ch[0]
            s = ("PWR",) if f.tag == "Powerrail" else ("OP", f.get("UId")) if f.tag == "OCon" else (f.get("UId"), f.get("PinName"))
            for c in ch[1:]:
                if c.tag == "PCon":
                    src[(c.get("UId"), c.get("PinName"))] = s
                elif c.tag == "OCon":
                    outs[s].append(opnd.get(c.get("UId"), "?"))

        def val(s):
            if s is None: return "?"
            if s[0] == "PWR": return "TRUE"
            if s[0] == "OP": return opnd.get(s[1], "?")
            return out(*s)

        def y(a, b):
            if a == "TRUE": return b
            if b == "TRUE": return a
            return f"{a if ' OR ' not in a else '(' + a + ')'} AND {b if ' OR ' not in b else '(' + b + ')'}"

        def out(u, pin):
            g, neg, tv = parts.get(u, ("?", set(), {}))
            if g == "Contact":
                op = val(src.get((u, "operand")))
                return y(val(src.get((u, "in"))), ("NOT " + op) if "operand" in neg else op)
            if g == "O":
                return " OR ".join(val(src.get((u, f"in{i}"))) for i in range(1, int(tv.get("Card", 2)) + 1))
            if g in CMP:
                return y(val(src.get((u, "pre"))), f"{val(src.get((u, 'in1')))} {CMP[g]} {val(src.get((u, 'in2')))}")
            if g == "PBox":
                return f"FLANCO_P({val(src.get((u, 'in')))}, {val(src.get((u, 'bit')))})"
            if g == "CALL":
                return f"{tv['inst'] or tv['name']}.{pin}"
            return f"?{g}.{pin}"

        st = []
        for u, (g, neg, tv) in parts.items():
            if g == "Coil":
                c = val(src.get((u, "in")))
                st.append(f"{val(src.get((u, 'operand')))} := {'NOT (' + c + ')' if 'operand' in neg else c}")
            elif g == "Move":
                d = [x for i in range(1, int(tv.get("Card", 1)) + 1) for x in outs.get((u, f"out{i}"), [])]
                st.append(f"SI {val(src.get((u, 'en')))} ENTONCES {', '.join(d)} := {val(src.get((u, 'in')))}")
            elif g == "CALL":
                ps = [f"{p} := {val(s)}" for (uu, p), s in src.items() if uu == u and p not in ("en",)]
                ps += [f"{p} => {', '.join(ds)}" for (uu, p), ds in outs.items() if uu == u]
                st.append(f"LLAMA {tv['name']}{' [' + tv['inst'] + ']' if tv['inst'] else ''}({', '.join(ps)})")
        for r, c in amb.items():
            st.append(f"AMBIGUO RefId {r[1]}: {c}")
        return nid, st

    # ------------------------------------------------------------------ traducción a SimaticML V16
    def flgnet_v16(self, net, interfaces=None, renombrar=None) -> str:
        """FlgNet v4 de Openness V16 con la misma topología (UId originales). Estructuras como kop_lib/export real.
        interfaces: {bloque: {"tipo": "FB"|"FC", "secciones": {...}}} -> traduce también las llamadas (CRef) como
        kop_lib.llamada. renombrar: {DB global: [componentes]} (p. ej. un DB de instancia de TON -> miembro de un DB)."""
        nid, got, amb = self.operandos(net)
        if amb:
            raise ValueError(f"Red pos={net['pos']}: operandos ambiguos {amb}")
        byrid = {rid: e for (_, rid), e in got.items()}
        root = net["root"]
        acc, parts, sueltos = [], [], set()
        for el in root.find("Parts"):
            u = el.get("UId")
            if el.tag == "ORef":
                if not el.get("RefId"):
                    sueltos.add(u); continue
                e = byrid.get(el.get("RefId"))
                if e is None:
                    raise ValueError(f"Red pos={net['pos']}: operando RefId {el.get('RefId')} sin resolver")
                acc.append(self._access(u, e, renombrar))
            elif el.tag == "Part":
                g = el.get("Gate")
                if g not in GATES:
                    raise ValueError(f"Red pos={net['pos']}: instrucción {g} no soportada")
                hijos = [f'      <Negated Name="{_attr(n.get("PinName"))}" />' for n in el.findall("Negated")]
                hijos += [f'      <TemplateValue Name="{_attr(t.get("Name"))}" Type="{_attr(t.get("Type"))}">{escape(t.text or "")}</TemplateValue>'
                          for t in el.findall("TemplateValue")]
                extra = ' DisabledENO="true"' if el.get("DisableENO") == "true" else ""
                parts.append(f'    <Part Name="{g}" UId="{u}"{extra}>\n' + "\n".join(hijos) + "\n    </Part>"
                             if hijos else f'    <Part Name="{g}" UId="{u}"{extra} />')
            elif el.tag == "LRef":
                e = byrid.get(el.get("RefId")); ins = el.find("Instance")
                if not e or e["name"] != "TON" or ins is None or ins.get("RefId") not in byrid:
                    raise ValueError(f"Red pos={net['pos']}: solo se traduce TON con instancia ({e and e['name']})")
                ie = byrid[ins.get("RefId")]
                local = ie["kind"] in ("InterfaceAccess", "MultInstAccess")
                comps = [n for n, _ in ie["aos"]] or [ie["name"]]
                if not local and renombrar and comps[0] in renombrar:
                    comps = renombrar[comps[0]] + comps[1:]
                cs = "".join(f'        <Component Name="{_attr(c)}" />\n' for c in comps)
                parts.append(f'    <Part Name="TON" Version="1.0" UId="{u}">\n'
                             f'      <Instance Scope="{"LocalVariable" if local else "GlobalVariable"}" UId="{ins.get("UId")}">\n{cs}'
                             f'      </Instance>\n      <TemplateValue Name="time_type" Type="Type">Time</TemplateValue>\n    </Part>')
            elif el.tag == "CRef" and interfaces is not None:
                parts.append(self._call_v16(net, el, byrid, interfaces))
            else:
                raise ValueError(f"Red pos={net['pos']}: {el.tag} no soportado (las llamadas se hacen con kop_lib.llamada)")
        wires = []
        for w in root.find("Wires"):
            lin = [f'    <Wire UId="{w.get("UId")}">']
            for c in w:
                if c.tag == "Powerrail":
                    lin.append("      <Powerrail />")
                elif c.tag == "PCon":
                    lin.append(f'      <NameCon UId="{c.get("UId")}" Name="{_attr(c.get("PinName"))}" />')
                elif c.tag == "OCon":
                    lin.append(f'      <OpenCon UId="{c.get("UId")}" />' if c.get("UId") in sueltos
                               else f'      <IdentCon UId="{c.get("UId")}" />')
                else:
                    raise ValueError(f"Red pos={net['pos']}: conector {c.tag} no soportado")
            lin.append("    </Wire>")
            wires.append("\n".join(lin))
        return ('<FlgNet xmlns="http://www.siemens.com/automation/Openness/SW/NetworkSource/FlgNet/v4">\n  <Parts>\n'
                + "\n".join(acc + parts) + "\n  </Parts>\n  <Wires>\n" + "\n".join(wires) + "\n  </Wires>\n</FlgNet>")

    def _call_v16(self, net, el, byrid, interfaces) -> str:
        """Part Call de V16 como kop_lib.llamada (estructura de un export real de TIA V16): CallInfo con la
        instancia (multiinstancia -> LocalVariable, DB -> GlobalVariable) y TODOS los parámetros de la interfaz."""
        cb, ins = el.find("CodeBlock"), el.find("Instance")
        ce = byrid.get(cb.get("RefId")) if cb is not None else None
        if ce is None:
            raise ValueError(f"Red pos={net['pos']}: llamada sin bloque resuelto")
        nombre = ce["name"]
        if nombre not in interfaces:
            raise ValueError(f"Red pos={net['pos']}: llamada a {nombre}, bloque que no está en el proyecto")
        itf = interfaces[nombre]
        hijos = ""
        if itf["tipo"] == "FB":
            ie = byrid.get(ins.get("RefId")) if ins is not None else None
            if ie is None:
                raise ValueError(f"Red pos={net['pos']}: llamada al FB {nombre} sin instancia")
            local = ie["kind"] in ("InterfaceAccess", "MultInstAccess")
            comps = [n for n, _ in ie["aos"]] or [ie["name"]]
            cs = "".join(f'          <Component Name="{_attr(c)}" />\n' for c in comps)
            hijos += (f'        <Instance Scope="{"LocalVariable" if local else "GlobalVariable"}" UId="{ins.get("UId")}">\n'
                      f'{cs}        </Instance>\n')
        for sec in ("Input", "Output", "InOut"):
            for pin, tipo in itf["secciones"].get(sec, []):
                hijos += f'        <Parameter Name="{_attr(pin)}" Section="{sec}" Type="{_attr(tipo)}" />\n'
        tb = itf["tipo"]
        info = (f'      <CallInfo Name="{_attr(nombre)}" BlockType="{tb}">\n{hijos}      </CallInfo>\n' if hijos
                else f'      <CallInfo Name="{_attr(nombre)}" BlockType="{tb}" />\n')
        return f'    <Call UId="{el.get("UId")}">\n{info}    </Call>'

    @staticmethod
    def _access(u, e, renombrar=None):
        k = e["kind"]
        if k == "LiteralConstant":
            if e.get("ctype") == "Time" or e.get("sv", "").upper().startswith("T#"):
                return (f'    <Access Scope="TypedConstant" UId="{u}">\n      <Constant>\n'
                        f'        <ConstantValue>{escape(e["sv"])}</ConstantValue>\n      </Constant>\n    </Access>')
            return (f'    <Access Scope="LiteralConstant" UId="{u}">\n      <Constant>\n'
                    f'        <ConstantType>{escape(e["ctype"])}</ConstantType>\n'
                    f'        <ConstantValue>{escape(e["sv"])}</ConstantValue>\n      </Constant>\n    </Access>')
        if k == "SimpleAccess":
            scope, comps = "GlobalVariable", [e["name"]]
        elif k == "GlobalAccess":
            scope, comps = "GlobalVariable", [n for n, _ in e["aos"]]
            if renombrar and comps and comps[0] in renombrar:
                comps = renombrar[comps[0]] + comps[1:]
        else:
            scope, comps = "LocalVariable", [n for n, _ in e["aos"]] or [e["name"]]
        cs = "".join(f'        <Component Name="{_attr(c)}" />\n' for c in comps)
        return f'    <Access Scope="{scope}" UId="{u}">\n      <Symbol>\n{cs}      </Symbol>\n    </Access>'

    # ------------------------------------------------------------------ variables
    def variables(self):
        """{nombre: (direccion, tipo)} de las variables PLC usadas (SimpleAccess, AO = desplazamiento en bits)."""
        r = {}
        for i in self.idents:
            for e in i["ents"]:
                if e["kind"] == "SimpleAccess" and e["typ"] == "Bool":
                    r[e["name"]] = (f'%{e["area"]}{e["ao"] // 8}.{e["ao"] % 8}', e["typ"])
        return r


# ====================================================================== proyecto VIGENTE (System/PEData.idx)
# Comprobado con proyectos .ap18 reales: el .idx tiene entradas de 38 bytes
#   00 | oid u32 | 0 u32 | guid 16 | 00 | pos u32 | ver u32 | flag (00/80)
# y `pos` apunta a la cabecera de un registro del .plf: [L u32][tipo u32][oid u32][0 u32][ver u32]...
# El .idx va en orden: la ÚLTIMA entrada de cada oid es la versión vigente (las viejas siguen en el .plf).
# Registros: bloque de código 0x221001 / DB 0x221002 (nombre "01 01 03 'FB' <n+1> nombre", "FB2-<ticks>;..." con el
# número vigente primero), red 0x221016, interfaz 0x22160C, sección 0x22160B ("BI:InputSection:<bloque>/",
# <Member Name RID>), raíz de operandos 0x221202 y fragmento 0x221201 (IdentXmlPart).
# Relaciones dentro del registro: (rel u32, tipo u32, oid u32, 0 u32).
T_BLOQUE, T_DB, T_RED, T_ITF, T_SEC, T_IDR, T_IDF = 0x221001, 0x221002, 0x221016, 0x22160C, 0x22160B, 0x221202, 0x221201
R_RED, R_ITF, R_SEC, R_IDR, R_IDF = 0x02204D, 0x22260A, 0x22260F, 0x222202, 0x222203
# RID de <Member>: Bool, Int, Time y TON_TIME comprobados contra el programa compilado en V16; Byte y Word deducidos del
# código de tipo S7 y del tamaño (StdO) en un .ap18 real; otro -> error claro
RID_TIPOS = {0x02000001: "Bool", 0x02000002: "Byte", 0x02000004: "Word", 0x02000005: "Int", 0x0200000B: "Time", 0x0200001F: "TON_TIME"}
SECCIONES = {"InputSection": "Input", "OutputSection": "Output", "InOutSection": "InOut",
             "StaticSection": "Static", "TempSection": "Temp"}
TON_MIEMBROS = {"ST", "PT", "ET", "RU", "IN", "Q"}
DB_TEMPORIZADORES = "DB_TEMPORIZADORES"
SISTEMA = {"FirstScan", "DiagStatusUpdate", "AlwaysTRUE", "AlwaysFALSE"}


class Vigente:
    """Proyecto tal y como está guardado (solo versiones vigentes), a partir de PEData.plf + PEData.idx."""

    def __init__(self, ruta):
        self.pr = pr = Proyecto(ruta)
        idx = pr.plf.with_suffix(".idx")
        if not idx.exists():
            raise FileNotFoundError(f"Falta {idx}: copia la carpeta completa del proyecto (System/PEData.idx).")
        d, data = pr._d, idx.read_bytes()
        self.obj, self.avisos, self.errores, maxver = {}, [], [], {}
        for m in re.finditer(rb"(?=\x00(....)\x00\x00\x00\x00.{16}\x00(....)(....)[\x00\x80])", data, re.S):
            oid, pos, ver = struct.unpack("<III", m.group(1) + m.group(2) + m.group(3))
            if not 64 <= pos <= len(d) - 20:
                continue
            L, t, o2, z, v2 = struct.unpack("<IIIII", d[pos:pos + 20])
            if o2 != oid or v2 != ver or z or pos + L > len(d):
                continue
            if ver < maxver.get(oid, 0):
                self.avisos.append(f"oid {oid}: versión {ver} después de la {maxver[oid]} en el .idx")
            maxver[oid] = max(ver, maxver.get(oid, 0))
            self.obj[oid] = (pos, L, t)
        if not self.obj:
            raise ValueError(f"{idx}: no se reconoce ninguna entrada (¿formato distinto de V17-V20?).")
        self._cache = {}

    # ------------------------------------------------------------------ registros
    def _rec(self, oid) -> bytes:
        p, L, _ = self.obj[oid]
        return self.pr._d[p:p + L]

    def carga(self, oid) -> str:
        """Texto del registro: parte en claro + flujos zlib que contiene."""
        if oid not in self._cache:
            rec, partes = self._rec(oid), []
            partes.append(rec.decode("latin-1"))
            for m in re.finditer(rb"\x78[\x01\x5e\x9c\xda]", rec):
                try:
                    partes.append(zlib.decompressobj().decompress(rec[m.start():]).decode("latin-1"))
                except zlib.error:
                    pass
            self._cache[oid] = "\n".join(partes).encode("latin-1").replace(b"\x00", b"").decode("utf-8", "replace")
        return self._cache[oid]

    def rels(self, oid, rel=None):
        rec, out = self._rec(oid), []
        for m in re.finditer(rb"(?=(....)(....)(....)\x00\x00\x00\x00)", rec[20:], re.S):
            r, ty, o = struct.unpack("<III", m.group(1) + m.group(2) + m.group(3))
            if o != oid and o in self.obj and self.obj[o][2] == ty and (rel is None or r == rel):
                if (r, o) not in [(a, b) for a, _, b in out]:
                    out.append((r, ty, o))
        return out

    def _dentro(self, oid, pos):
        p, L, _ = self.obj[oid]
        return p <= pos < p + L

    @staticmethod
    def _miembros(txt):
        return [(n, int(r, 16)) for n, r in re.findall(r'<Member ID="\d+" Name="([^"]+)" RID="(0x[0-9A-Fa-f]+)"', txt)]

    def _cabecera(self, oid):
        rec = self._rec(oid)
        nombre = None
        # la entrada con tipo ("\x03DB" + nombre) manda: antes puede ir la familia de CPU ("S71200" + "Default")
        for m in (list(re.finditer(rb"\x01\x01\x03(?:OB|FB|FC|DB)([\x02-\x80])", rec[:600]))
                  or re.finditer(rb"\x01\x01([\x02-\x80])(?!S7\d+\x08Default)", rec[:600])):
            n = m.group(1)[0] - 1
            cand = rec[m.end():m.end() + n]
            if len(cand) == n and all(32 <= c < 127 for c in cand) and not cand.startswith(b"0."):
                nombre = cand.decode("ascii")
                break
        k = re.search(rb"(OB|FB|FC|DB)(\d+)-\d{10,}", rec)
        if not nombre or not k:
            raise ValueError(f"Bloque oid {oid}: no se lee el nombre o el número")
        return nombre, k.group(1).decode(), int(k.group(2))

    def _de_sistema(self, oid):
        """Nombre de la instrucción de sistema (GET, PUT...) si el registro no es un bloque del usuario; si no, None."""
        rec = self._rec(oid)
        m = re.search(rb"([A-Z][A-Z0-9_]*)_SFB_PART", rec[:600])
        if m and b"ProgramResourcesFolder" in rec and not re.search(rb"(?:OB|FB|FC|DB)\d+-\d{10,}", rec):
            return m.group(1).decode("ascii")
        return None

    # ------------------------------------------------------------------ modelo
    def bloques(self):
        """[{oid, nombre, tipo OB/FC/FB/DB, numero, secciones, itf, redes[(oid, net|None)], instancia_de, miembros}]"""
        if "_bloques" in self._cache:
            return self._cache["_bloques"]
        bl = []
        for oid, (p, L, t) in sorted(self.obj.items(), key=lambda kv: kv[1][0]):
            if t not in (T_BLOQUE, T_DB) or b"PLUSBLOCK" not in self._rec(oid):
                continue
            sis = self._de_sistema(oid)
            if sis:
                self.avisos.append(f"{sis}: instrucción de sistema de TIA, no se exporta (V16 trae la suya)")
                continue
            nombre, tipo, num = self._cabecera(oid)
            b = {"oid": oid, "nombre": nombre, "tipo": tipo, "numero": num, "secciones": {}, "itf": None,
                 "redes": [], "instancia_de": None, "miembros": [], "ks": []}
            itf = [o for _, _, o in self.rels(oid, R_ITF)]
            if itf:
                b["itf"] = itf[0]
                for _, _, so in self.rels(itf[0], R_SEC):
                    c = self.carga(so)
                    k = re.search(r"BI:(\w+):", c)
                    if k and k.group(1) in SECCIONES:
                        b["secciones"].setdefault(SECCIONES[k.group(1)], []).extend(self._miembros(c))
                    elif k and k.group(1) not in ("Values",) and self._miembros(c):
                        self.avisos.append(f"{nombre}: sección {k.group(1)} no soportada (se ignora)")
                if tipo == "DB":
                    b["miembros"] = self._miembros(self.carga(itf[0]))
            # redes en orden
            for _, _, ro in self.rels(oid, R_RED):
                nets = [n for n in self.pr.nets if self._dentro(ro, n["pos"])]
                if not nets and any(self._dentro(ro, p) for p in self.pr.ilegibles):
                    self.errores.append(f"{nombre}: red oid {ro} con FlgNet ilegible (no se exporta vacía)")
                net = nets[-1] if nets else None
                if net is not None and not len(net["root"].find("Parts")):   # solo raíl + Openbranch: red vacía
                    net = None
                b["redes"].append((ro, net))
            # fragmentos de operandos propios
            recs = [fo for _, _, r in self.rels(oid, R_IDR) for _, _, fo in self.rels(r, R_IDF)]
            b["ks"] = [i for i, f in enumerate(self.pr.idents) if any(self._dentro(fo, f["pos"]) for fo in recs)]
            bl.append(b)
        # DB de instancia: la interfaz del DB enlaza la interfaz de un FB, o la de un TON (IEC_TIMER)
        por_itf = {b["itf"]: b for b in bl if b["tipo"] == "FB" and b["itf"]}
        for b in bl:
            if b["tipo"] != "DB" or b["miembros"] or not b["itf"]:
                continue
            for _, ty, o in self.rels(b["itf"]):
                if ty != T_ITF:
                    continue
                if o in por_itf:
                    b["instancia_de"] = por_itf[o]["nombre"]
                elif {n for n, _ in self._miembros(self.carga(o))} == TON_MIEMBROS:
                    b["instancia_de"] = "TON"
        self._cache["_bloques"] = bl
        return bl

    def tipo_de(self, bloque, nombre, rid, multi):
        if rid in RID_TIPOS:
            return RID_TIPOS[rid]
        if rid >> 24 == 0x93 and nombre in multi:
            return f'"{multi[nombre]}"'
        raise ValueError(f'{bloque}: tipo de "{nombre}" no soportado (RID {rid:#010x})')


def _scl_db(nombre, miembros, titulo):
    lin = [f'DATA_BLOCK "{nombre}"', f'TITLE = "{titulo}"', "{ S7_Optimized_Access := 'TRUE' }", "VERSION : 0.1",
           "NON_RETAIN", "   VAR "]
    lin += [f'      "{n}" : {t};' if not re.fullmatch(r"[A-Za-z_]\w*", n) else f"      {n} : {t};" for n, t in miembros]
    lin += ["   END_VAR", "", "", "BEGIN", "", "END_DATA_BLOCK", ""]
    return "\r\n".join(lin)


def exportar(ruta, out, nombres_ob1="Main"):
    """Exporta el proyecto vigente a SimaticML V16 + fuentes SCL. Devuelve (orden de importación, errores, informe)."""
    from kop_lib import Bloque  # noqa: E402 (kop_lib está en la raíz del repo)
    v = Vigente(ruta)
    pr, out = v.pr, Path(out)
    gen, plc = out / "gen", out / "plc"
    bl = v.bloques()   # antes de copiar errores y avisos: los rellena
    errores, avisos, inf = list(v.errores), list(v.avisos) + [a for a in [pr.aviso_formato()] if a], []
    nombres = [b["nombre"] for b in bl]
    dup = {n for n in nombres if nombres.count(n) > 1}
    if dup:
        raise ValueError(f"Nombres de bloque repetidos en el proyecto: {sorted(dup)}")
    codigo = {b["nombre"]: b for b in bl if b["tipo"] in ("OB", "FC", "FB")}
    # multiinstancias: tipo del FB por las llamadas (CRef con instancia local) de cada bloque
    for b in codigo.values():
        for _, net in b["redes"]:
            if net is not None:
                net["_ks"] = b["ks"]
    multi = {}
    for b in codigo.values():
        multi[b["nombre"]] = {}
        for _, net in b["redes"]:
            if net is None:
                continue
            _, got, _ = pr.operandos(net)
            byrid = {rid: e for (_, rid), e in got.items()}
            for cr in net["root"].iter("CRef"):
                cb, ins = cr.find("CodeBlock"), cr.find("Instance")
                if cb is None or ins is None or cb.get("RefId") not in byrid or ins.get("RefId") not in byrid:
                    continue
                ie = byrid[ins.get("RefId")]
                if ie["kind"] == "MultInstAccess":
                    multi[b["nombre"]][ie["name"]] = byrid[cb.get("RefId")]["name"]
    interfaces = {}
    for b in codigo.values():
        secs = {}
        for sec, ms in b["secciones"].items():
            lst = []
            for n, rid in ms:
                if b["tipo"] in ("FC", "OB") and rid == 0x02000000:   # Ret_Val Void
                    continue
                if b["tipo"] == "OB":
                    continue                                           # interfaz de OB: la pone kop_lib
                try:
                    lst.append((n, v.tipo_de(b["nombre"], n, rid, multi[b["nombre"]])))
                except ValueError as e:
                    errores.append(str(e))
            if lst:
                secs[sec] = lst
        interfaces[b["nombre"]] = {"tipo": b["tipo"], "secciones": secs}
    # DB de instancia de TON: V16 no los crea desde fuente -> miembro IEC_TIMER de un DB global
    timers = [b["nombre"] for b in bl if b["instancia_de"] == "TON"]
    renombrar = {t: [DB_TEMPORIZADORES, t] for t in timers}
    if timers:
        avisos.append(f"DB de instancia de TON {timers} -> miembros IEC_TIMER de \"{DB_TEMPORIZADORES}\" "
                      "(TIA V16 no crea DB de instancia de TON desde fuente); los accesos se reescriben.")
    # orden: FC, FB por dependencias (llamadas y multiinstancias), OB al final
    deps = {n: set() for n in codigo}
    for b in codigo.values():
        for _, net in b["redes"]:
            if net is None:
                continue
            _, got, _ = pr.operandos(net)
            for e in got.values():
                if e["kind"] in ("FBBlock", "FCBlock") and e["name"] in codigo and e["name"] != b["nombre"]:
                    deps[b["nombre"]].add(e["name"])
        deps[b["nombre"]] |= {f for f in multi[b["nombre"]].values() if f in codigo}
    orden, hecho = [], set()
    def visita(n, pila=()):
        if n in hecho:
            return
        if n in pila:
            raise ValueError(f"Ciclo de llamadas: {' -> '.join(pila + (n,))}")
        for d in sorted(deps[n], key=lambda x: (codigo[x]["tipo"] != "FC", codigo[x]["numero"])):
            visita(d, pila + (n,))
        hecho.add(n); orden.append(n)
    for n in sorted(codigo, key=lambda x: ({"FC": 0, "FB": 1, "OB": 2}[codigo[x]["tipo"]], codigo[x]["numero"])):
        visita(n)
    # bloques de código
    xmls, inst_db = [], {}
    for b in bl:
        if b["instancia_de"] and b["instancia_de"] != "TON":
            inst_db.setdefault(b["instancia_de"], []).append(b["nombre"])
    gen.mkdir(parents=True, exist_ok=True); plc.mkdir(parents=True, exist_ok=True)
    for n in orden:
        b, itf = codigo[n], interfaces[n]["secciones"]
        try:
            if b["tipo"] == "OB":
                if b["numero"] != 1:
                    raise ValueError(f"OB {n} ({b['numero']}): solo se exporta el OB1 de ciclo")
                k = Bloque(n, 1, "Main Program Sweep (Cycle)", principal=True)
            else:
                k = Bloque(n, b["numero"], tipo=b["tipo"], entradas=itf.get("Input", ()), salidas=itf.get("Output", ()),
                           entradas_salidas=itf.get("InOut", ()), estaticas=itf.get("Static", ()),
                           temporales=itf.get("Temp", ()))
            for i, (ro, net) in enumerate(b["redes"], 1):
                if net is None:
                    k.red_vacia(); inf.append(f"| {n} | {i} | (vacía) | |"); continue
                tit = pr.titulos(net)
                k.red_xml(tit[0] if tit else "", pr.flgnet_v16(net, interfaces, renombrar), tit[1] if len(tit) > 1 else "")
                inf.append(f"| {n} | {i} | {tit[0] if tit else ''} | pos {net['pos']} |")
            if not b["redes"]:
                k.red_vacia()
            k.save(gen)
            xmls.append(f"gen/{n}.xml")
            for db in inst_db.get(n, []):
                f = plc / f"inst_{db}.scl"
                f.write_bytes((f'DATA_BLOCK "{db}"\r\nTITLE = "DB de instancia de {n}"\r\n'
                               "{ S7_Optimized_Access := 'TRUE' }\r\nVERSION : 0.1\r\nNON_RETAIN\r\n"
                               f'"{n}"\r\n\r\nBEGIN\r\n\r\nEND_DATA_BLOCK\r\n').encode("utf-8"))
                xmls.append(f"plc/{f.name}")
        except ValueError as e:
            errores.append(f"{n}: {e}")
    # DB globales: miembros y tipos de su interfaz vigente
    dbs = []
    for b in bl:
        if b["tipo"] != "DB" or b["instancia_de"]:
            continue
        ms = []
        for nm, rid in b["miembros"]:
            try:
                ms.append((nm, v.tipo_de(b["nombre"], nm, rid, {})))
            except ValueError as e:
                errores.append(str(e))
        if not ms:
            errores.append(f'DB "{b["nombre"]}" sin miembros legibles')
        dbs.append(_scl_db(b["nombre"], ms, f"DB global migrado de {pr.plf.parent.parent.name}"))
    if timers:
        dbs.append(_scl_db(DB_TEMPORIZADORES, [(t, "IEC_TIMER") for t in timers], "Temporizadores (antes DB de instancia)"))
    (plc / "DBs.scl").write_bytes("\r\n".join(dbs).encode("utf-8"))
    # variables PLC usadas (sin las de sistema, que se activan en la CPU de destino)
    var = [f"{n};{t};{a};" for n, (a, t) in sorted(pr.variables().items(), key=lambda x: x[1][0]) if n not in SISTEMA]
    fcsv = plc / "variables.csv"
    if fcsv.exists():   # con comentarios a mano: solo se comprueba que nombre/tipo/dirección coinciden
        hay = {tuple(l.split(";")[:3]) for l in fcsv.read_text(encoding="utf-8-sig").splitlines() if l.strip()}
        if hay != {tuple(l.split(";")[:3]) for l in var}:
            errores.append(f"{fcsv} no coincide con las variables del proyecto (bórralo para regenerarlo)")
    else:
        fcsv.write_text("\n".join(var) + "\n", encoding="utf-8")
    sistema = sorted(n for n in pr.variables() if n in SISTEMA)
    txt = [f"# Exportación V16 de {pr.plf.parent.parent}", "", f"Formato del .plf: {pr.version_formato()}", "",
           "Bloques: " + ", ".join(f"{b['tipo']}{b['numero']} {b['nombre']}" for b in bl), "",
           "Orden de importación: " + ", ".join(xmls), "",
           f"Variables de sistema usadas (activar marcas de sistema en la CPU): {', '.join(sistema) or '-'}", ""]
    txt += ["## Errores (lo afectado NO es importable)"] + [f"- {e}" for e in errores] + [""] if errores else []
    txt += ["## Avisos"] + [f"- {a}" for a in avisos] + [""] if avisos else []
    txt += ["## Redes", "| Bloque | Red | Título | Origen |", "|---|---|---|---|"] + inf
    (out / "informe.md").write_text("\n".join(txt) + "\n", encoding="utf-8")
    return xmls, errores, "\n".join(txt)


def listar(ruta, informe=None):
    pr = Proyecto(ruta)
    out = [f"# Redes de {pr.plf}", f"Formato: {pr.version_formato()}  FlgNet: {len(pr.nets)} (ilegibles: {len(pr.ilegibles)})  IdentXmlPart: {len(pr.idents)}"]
    out += [f"AVISO: {a}" for a in [pr.aviso_formato()] if a] + [""]
    for n in sorted(pr.nets, key=lambda n: n["pos"]):
        nid, st = pr.logica(n)
        out.append(f"## pos={n['pos']} Red {nid}  {' | '.join(pr.titulos(n))}")
        out += ["    " + s for s in st] + [""]
    out.append("## Variables PLC")
    out += [f"    {k:24} {a} {t}" for k, (a, t) in sorted(pr.variables().items(), key=lambda x: x[1][0])]
    txt = "\n".join(out)
    if informe:
        Path(informe).write_text(txt, encoding="utf-8")
    return txt


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "exportar":
        sys.stdout.reconfigure(encoding="utf-8")
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        dest = sys.argv[sys.argv.index("--out") + 1] if "--out" in sys.argv else "export_v16"
        xmls, errs, txt = exportar(sys.argv[2], dest)
        print(txt)
        sys.exit(2 if errs else 0)
    if len(sys.argv) < 3 or sys.argv[1] != "listar":
        print(__doc__); sys.exit(1)
    inf = sys.argv[sys.argv.index("--informe") + 1] if "--informe" in sys.argv else None
    sys.stdout.reconfigure(encoding="utf-8")
    print(listar(sys.argv[2], inf))
