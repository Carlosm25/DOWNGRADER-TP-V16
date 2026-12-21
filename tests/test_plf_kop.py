"""Pruebas de tools/plf_kop.py y kop_lib.py sin TIA (python -m unittest discover -s tests)."""
import struct
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
import kop_lib  # noqa: E402
import plf_kop  # noqa: E402

class Formato(unittest.TestCase):
    def _plf(self, tmp, version, n=64):
        d = bytearray(n)
        if n >= 0x1C:
            struct.pack_into("<I", d, 0x18, version)
        p = Path(tmp) / "PEData.plf"
        p.write_bytes(bytes(d))
        return p

    def test_version_v18(self):
        with tempfile.TemporaryDirectory() as tmp:
            pr = plf_kop.Proyecto(self._plf(tmp, 1800))
            self.assertEqual(pr.version_formato(), 1800)
            self.assertIsNone(pr.aviso_formato())

    def test_fuera_de_rango_avisa(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIn("9999", plf_kop.Proyecto(self._plf(tmp, 9999)).aviso_formato())

    def test_cabecera_truncada_es_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                plf_kop.Proyecto(self._plf(tmp, 1800, n=20)).version_formato()

    def test_sin_idx_es_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(FileNotFoundError):
                plf_kop.Vigente(self._plf(tmp, 1800))


def _vigente(regs):
    """Vigente con registros sintéticos {oid: (tipo, bytes)}, sin .plf ni .idx."""
    v = plf_kop.Vigente.__new__(plf_kop.Vigente)
    v.pr = type("P", (), {"_d": b"".join(r for _, r in regs.values()), "nets": [], "ilegibles": [], "idents": []})()
    v.obj, v.avisos, v.errores, v._cache, pos = {}, [], [], {}, 0
    for oid, (t, r) in regs.items():
        v.obj[oid] = (pos, len(r), t)
        pos += len(r)
    return v


class Registros(unittest.TestCase):
    CAB = b"PLUSBLOCK" + b"\0" * 20
    DB = (CAB + b"\x01\x01\x07S71200\x08Default\x05%DB1g\0\0" + b"\x01\x01\x03DB\x06DB_IO! \0\0"
          + b"DB1-639330203397851746")
    GET = CAB + b"\x01\x01\x01\rGET_SFB_PART\x04SFB! \0\0" + b"\x17ProgramResourcesFolder"

    def test_nombre_de_db_no_es_la_familia_de_cpu(self):
        self.assertEqual(_vigente({1: (plf_kop.T_DB, self.DB)})._cabecera(1), ("DB_IO", "DB", 1))

    def test_nombre_sin_tipo(self):
        ob = self.CAB + b"\x01\x01\x05Main\x10OB.ProgramCycle" + b"OB1-639330203397851746"
        self.assertEqual(_vigente({1: (plf_kop.T_BLOQUE, ob)})._cabecera(1), ("Main", "OB", 1))

    def test_instruccion_de_sistema_se_omite_con_aviso(self):
        v = _vigente({1: (plf_kop.T_BLOQUE, self.GET), 2: (plf_kop.T_DB, self.DB)})
        self.assertEqual([b["nombre"] for b in v.bloques()], ["DB_IO"])
        self.assertTrue(any(a.startswith("GET:") for a in v.avisos))

    def test_bloque_de_usuario_ilegible_sigue_siendo_error(self):
        with self.assertRaises(ValueError):
            _vigente({1: (plf_kop.T_BLOQUE, self.CAB + b"FC1-639330203397851746")}).bloques()

    def test_red_solo_con_openbranch_es_vacia(self):
        fc = self.CAB + b"\x01\x01\x03FC\x03F1" + b"FC1-639330203397851746"
        fc += struct.pack("<IIII", plf_kop.R_RED, plf_kop.T_RED, 2, 0)
        for partes, vacia in (("", True), ('<Part UId="1" Gate="Coil" />', False)):
            v = _vigente({1: (plf_kop.T_BLOQUE, fc), 2: (plf_kop.T_RED, b"\0" * 40)})
            root = ET.fromstring(f"<FlgNet><Parts>{partes}</Parts><Wires><Wire><Powerrail /><Openbranch /></Wire></Wires></FlgNet>")
            v.pr.nets = [{"pos": len(fc) + 5, "root": root}]
            redes = v.bloques()[0]["redes"]
            self.assertEqual([n is None for _, n in redes], [vacia])

    def test_tipos_byte_y_word(self):
        v = _vigente({})
        self.assertEqual([v.tipo_de("DB", "x", r, {}) for r in (0x02000002, 0x02000004)], ["Byte", "Word"])
        with self.assertRaises(ValueError):
            v.tipo_de("DB", "x", 0x02000099, {})

    def test_pbox(self):
        pr = plf_kop.Proyecto.__new__(plf_kop.Proyecto)
        root = ET.fromstring('<FlgNet><Parts><Part UId="21" Gate="PBox" /></Parts><Wires><Wire UId="22"><Powerrail />'
                             '<PCon UId="21" PinName="in" /></Wire></Wires></FlgNet>')
        x = pr.flgnet_v16({"pos": 0, "root": root, "_op": (1, {}, {})})
        self.assertIn('<Part Name="PBox" UId="21" />', x)


class KopLib(unittest.TestCase):
    def test_bloque_valida_contra_estructura(self):
        from kop_lib import Bloque
        b = Bloque("OB_Ciclo", numero=123, titulo="Ciclo de usuario")
        b.red("Marcha/Paro", ["MARCHA", "!PARO"], kop_lib.Coil("MOTOR"))
        root = ET.fromstring(b.xml().encode("utf-8"))
        self.assertEqual(root.find("Engineering").get("version"), "V16")
        self.assertEqual(root.find("SW.Blocks.OB/AttributeList/Name").text, "OB_Ciclo")


if __name__ == "__main__":
    unittest.main()
