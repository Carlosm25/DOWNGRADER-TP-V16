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
