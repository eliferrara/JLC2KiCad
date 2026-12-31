"""Offline tests: python -m unittest discover tests"""

import json
import os
import re
import socket
import sys
import tempfile
import threading
import unittest
from math import hypot
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import install
from JLC2KiCad import geometry, ipc, library, sexpr
from JLC2KiCad.api import ApiError, Client, Drawing, Part
from JLC2KiCad.footprint import render_footprint
from JLC2KiCad.library import Library
from JLC2KiCad.model3d import find_model, obj_to_wrl
from JLC2KiCad.symbol import render_symbol

PIN = (
    "P~show~1~{0}~350~290~180~gge18~0^^350~290^^M 350 290 h 10~#880000^^1~363.7~294~0~"
    "{1}~start~~~#0000FF^^1~359.5~289~0~{0}~end~~~#0000FF^^0~357~290^^0~M 0 0"
)


def resistor(lcsc="C25804", **changes):
    fields = dict(
        lcsc=lcsc, mpn="0603WAF1002T5E", package="0603", prefix="R",
        attributes={"Resistance": "10kΩ", "part": "clash"}, stock="5",
    )  # fmt: skip
    return Part(**{**fields, **changes})


class TempDir(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.dir = Path(holder.name)


class SexprTest(unittest.TestCase):
    def test_children_ignores_nested_lists_and_parentheses_in_strings(self):
        text = '(root (lib (name "a)(") (lib x)) (library y)\n\t( lib (name b)))'
        found = [text[s:e] for s, e in sexpr.children(text, "lib")]
        self.assertEqual(found, ['(lib (name "a)(") (lib x))', "( lib (name b))"])
        self.assertEqual([sexpr.value(f, "name") for f in found], ["a)(", "b"])

    def test_quote_round_trip(self):
        text = 'a "b" \\ c'
        self.assertEqual(sexpr.value(f"(x (name {sexpr.quote(text)}))", "name"), text)

    def test_num(self):
        self.assertEqual([sexpr.num(v) for v in (-0.0, 2.54, 10, 1e-9)], ["0", "2.54", "10", "0"])


class GeometryTest(unittest.TestCase):
    def test_arc_passes_through_its_ends_on_the_right_side(self):
        for sweep, y in ((1, -10), (0, 10)):
            arc = geometry.Arc((0, 0), 10, 10, 0, 0, sweep, (20, 0))
            for got, want in zip(arc.point(1) + arc.point(0.5), (20, 0, 10, y)):
                self.assertAlmostEqual(got, want)

    def test_large_arc(self):
        arc = geometry.Arc((0, 0), 10, 10, 0, 1, 1, (10, 10))
        self.assertAlmostEqual(hypot(arc.point(0.5)[0] - arc.cx, arc.point(0.5)[1] - arc.cy), 10)
        self.assertGreater(abs(arc.delta), 3.15)

    def test_outline_without_spaces(self):
        self.assertEqual(geometry.outline("M10,20L30 40H5V-1e1Z"), [(10, 20), (30, 40), (5, 40), (5, -10)])


class PartTest(unittest.TestCase):
    def test_passive_is_named_like_the_pcm_library(self):
        self.assertEqual((resistor().symbol_name, resistor().value), ("0603,10kΩ", "10kΩ"))
        self.assertEqual(Part("C1", mpn="NE555DR").symbol_name, "NE555DR")

    def test_no_duplicate_fields(self):
        names = [n.lower() for n, _ in resistor().properties()]
        self.assertEqual(len(names), len(set(names)))


class SymbolTest(unittest.TestCase):
    def drawing(self, name="A", pre="U?"):
        return Drawing("t", [PIN.format(1, name)], (350, 290), {"pre": pre})

    def test_pin(self):
        text = render_symbol("X", resistor(), [self.drawing('A"B')], "L:F")
        self.assertIn("(pin input line (at 0 0 0) (length 2.54)", text)
        self.assertIn(r'(name "A\"B"', text)
        self.assertNotIn("hide)\n", text.split("(property")[0])

    def test_units(self):
        drawings = [self.drawing(), self.drawing(pre="U.1?"), self.drawing(pre="U.2?")]
        text = render_symbol("X", resistor(), drawings, "")
        self.assertEqual(re.findall(r'\(symbol "(X_\d_\d)"', text), ["X_1_1", "X_2_1"])
        self.assertEqual(sexpr.value(text, "property", "Reference"), "U")


class FootprintTest(unittest.TestCase):
    def test_pads_layers_and_model(self):
        node = {"attrs": {"uuid": "u", "c_origin": "110,100", "z": "0", "c_rotation": "0,0,90"}}
        drawing = Drawing(
            "F",
            [
                "PAD~OVAL~100~100~10~20~11~~1~2~~0~id~12~~Y",
                "PAD~RECT~110~100~4~6~1~~2~0~~90~id~0~~Y",
                "TRACK~1~4~~100 100 110 100~id",
                "SVGNODE~" + json.dumps(node),
            ],
            (100, 100),
            {},
        )
        text = render_footprint("F", "C1", drawing, find_model(drawing), "m.step")
        self.assertIn('(pad "1" thru_hole oval (at 0 0) (size 2.54 5.08) (drill oval 1.016 3.048)', text)
        self.assertIn('(pad "2" smd rect (at 2.54 0 90)', text)
        self.assertIn('(layer "B.SilkS")', text)
        self.assertIn("(attr through_hole)", text)
        self.assertIn("(offset (xyz 2.54 0 0)) (scale (xyz 1 1 1)) (rotate (xyz 0 0 -90))", text)

    def test_wrl(self):
        wrl = obj_to_wrl("newmtl 1\nKd 1 0 0\nd 0\nendmtl\nv 2.54 0 0\nv 0 2.54 0\nv 0 0 0\nusemtl 1\nf 1//1 2//2 3//3\n")
        self.assertIn("point [ 1.0 0.0 0.0, 0.0 1.0 0.0, 0.0 0.0 0.0 ]", wrl)
        self.assertIn("coordIndex [ 0,1,2,-1 ]", wrl)


class LibraryTest(TempDir):
    def add(self, lib, part, **options):
        return lib.add_symbol(part.symbol_name, part.lcsc, lambda n: render_symbol(n, part, [], ""), **options)

    def symbols(self, lib):
        text = lib.symbol_file.read_text("utf-8")
        return [sexpr.value(text[s:e], "symbol") for s, e in sexpr.children(text, "symbol")]

    def test_parts_sharing_a_name_do_not_overwrite_each_other(self):
        lib = Library.for_project(self.dir)
        self.assertEqual(self.add(lib, resistor()), "0603,10kΩ")
        self.assertEqual(self.add(lib, resistor("C2")), "0603,10kΩ,(2)")
        self.assertEqual(self.add(lib, resistor("C2", stock="77")), "0603,10kΩ,(2)")
        self.assertEqual(self.symbols(lib), ["0603,10kΩ", "0603,10kΩ,(2)"])
        self.assertIn('"77"', lib.symbol_file.read_text("utf-8"))
        self.add(lib, resistor("C2", stock="88"), skip_existing=True)
        self.assertNotIn('"88"', lib.symbol_file.read_text("utf-8"))

    def test_remove_keeps_what_other_parts_use(self):
        lib = Library.for_project(self.dir)
        for lcsc, footprint in (("C1", "shared"), ("C2", "shared"), ("C3", "own")):
            part = resistor(lcsc, mpn=lcsc, prefix="U")
            ref = lib.footprint_ref(footprint)
            lib.add_symbol(lcsc, lcsc, lambda n: render_symbol(n, part, [], ref))
            for path in (lib.footprint_file(footprint), lib.model_file(f"{footprint}.step")):
                sexpr.write_atomic(path, "x")
        (self.dir / "a.kicad_sch").write_text('(symbol (lib_id "JLC2KiCad:C3"))')
        (self.dir / "a.kicad_pcb").write_text('(footprint "JLC2KiCad:shared" (layer "F.Cu"))')
        self.assertEqual(lib.used_in(lib.find("C3"), self.dir), ["a.kicad_sch"])
        self.assertEqual(lib.used_in(lib.find("C1"), self.dir), [])

        lib.remove("C1")
        self.assertEqual(self.symbols(lib), ["C2", "C3"])
        self.assertTrue(lib.footprint_file("shared").exists())
        lib.remove("C3")
        self.assertFalse(lib.footprint_file("own").exists())
        self.assertFalse(lib.model_file("own.step").exists())
        lib.remove("C2")
        self.assertFalse(lib.footprint_file("shared").exists())
        self.assertIsNone(lib.find("C2"))
        self.assertEqual(lib.symbol_file.read_text("utf-8").split(), library.LIBRARY_HEADER.split())

    def test_remove_refuses_to_orphan_a_derived_symbol(self):
        lib = Library.for_project(self.dir)
        self.add(lib, resistor())
        text = sexpr.append(lib.symbol_file.read_text("utf-8"), '(symbol "Mine" (extends "0603,10kΩ"))')
        lib.symbol_file.write_text(text, "utf-8")
        self.assertRaises(ValueError, lib.remove, "C25804")
        self.assertEqual(lib.symbol_file.read_text("utf-8"), text)

    def test_tables_in_kicads_own_formatting_get_no_duplicate_rows(self):
        table = self.dir / "sym-lib-table"
        old = '\t(lib (name "JLC2KiCad") (type "KiCad") (uri "old") (options "") (descr "a (b)"))\n'
        other = '\t(lib (name "Mine") (type "KiCad") (uri "x") (options "") (descr ""))\n'
        table.write_text(f"(sym_lib_table\n\t(version 7)\n{old}{other}{old})\n")
        lib = Library.for_project(self.dir)
        self.assertTrue(lib.register())
        self.assertFalse(lib.register())
        text = table.read_text()
        self.assertEqual(text.count('"JLC2KiCad"'), 1)
        self.assertIn("${KIPRJMOD}/lib/JLC2KiCad/JLC2KiCad.kicad_sym", text)
        self.assertIn(other, text)
        self.assertIn("JLC2KiCad.pretty", (self.dir / "fp-lib-table").read_text())

    def test_global_tables_are_in_the_config_directory(self):
        config, data = self.dir / "config/9.0", self.dir / "data/kicad/9.0"
        config.mkdir(parents=True)
        env = {"KICAD_CONFIG_HOME": str(config.parent), "KICAD_DOCUMENTS_HOME": str(self.dir / "data")}
        with mock.patch.dict(os.environ, env), mock.patch.dict(sys.modules):
            sys.modules.pop("pcbnew", None)
            lib = Library.for_all_projects()
            if sys.platform.startswith("linux"):
                self.assertEqual(lib.root.parent.parent, data)
            self.assertRaises(FileNotFoundError, lib.register)  # KiCad never set up
            for kind in ("sym", "fp"):
                (config / f"{kind}-lib-table").write_text(f"({kind}_lib_table\n  (version 7)\n)\n")
            self.assertTrue(lib.register())
            self.add(lib, resistor())
            self.assertEqual(library.find_part("C25804", None), [("JLC2KiCad_Global", "0603,10kΩ")])
            self.assertEqual(library.find_part("C2580", None), [])


class ClientTest(TempDir):
    def test_failures_are_not_cached(self):
        client = Client(self.dir, delay=0)
        replies = [b'{"success": false}', b'{"success": true, "result": [{"component_uuid": "a"}]}']
        with mock.patch.object(client, "_request", side_effect=replies) as request:
            self.assertRaises(ApiError, client.uuids, "C1")
            self.assertEqual(client.uuids("C1"), ["a"])
            self.assertEqual(client.uuids("C1"), ["a"])
            self.assertEqual(request.call_count, 2)


@unittest.skipIf(sys.platform == "win32", "uses a Unix socket")
class OpenProjectTest(TempDir):
    def ask(self, document):
        """Answer one request the way KiCad 10 does, and return what the plugin makes of it."""
        path = str(self.dir / "api.sock")
        server = socket.socket(socket.AF_UNIX)
        self.addCleanup(server.close)
        server.bind(path)
        server.listen()
        field = ipc._field

        def serve():
            peer = server.accept()[0]
            with peer:
                peer.sendall(b"\0SP\0\0\x31\0\0")
                ipc._receive(peer, 8)
                size = int.from_bytes(ipc._receive(peer, 9)[1:], "big")
                request = ipc._receive(peer, size)
                self.assertEqual(ipc._get(request[4:], 1, 1), b"token")
                body = field(1, field(1, 1) + document)
                reply = request[:4] + field(2, field(1, 1)) + field(3, field(2, body))
                peer.sendall(b"\1" + len(reply).to_bytes(8, "big") + reply)

        thread = threading.Thread(target=serve)
        thread.start()
        env = {"KICAD_API_SOCKET": f"ipc://{path}", "KICAD_API_TOKEN": "token"}
        with mock.patch.dict(os.environ, env), mock.patch.object(
            ipc, "_parent_directory", return_value=self.dir
        ):
            result = ipc.open_project()
        thread.join()
        return result

    def test_directory_is_used_only_if_it_holds_the_open_schematic(self):
        (self.dir / "a.kicad_pro").touch()
        (self.dir / "a.kicad_sch").touch()
        self.assertEqual(self.ask(ipc._field(4, "a.kicad_sch")), (self.dir, "a.kicad_sch"))

    def test_other_directory(self):
        (self.dir / "a.kicad_pro").touch()
        self.assertEqual(self.ask(ipc._field(4, "b.kicad_sch")), (None, "b.kicad_sch"))

    def test_path_from_kicad_wins(self):
        project = ipc._field(5, ipc._field(2, "/x/" + "y" * 200))
        self.assertEqual(self.ask(project)[0], Path("/x/" + "y" * 200))


class InstallerTest(TempDir):
    def test_turning_on_the_api_keeps_other_settings(self):
        settings = self.dir / "kicad_common.json"
        settings.write_text('{"api": {"enable_server": false, "x": 1}, "b": "é"}', "utf-8")
        self.assertFalse(install.api_is_on(settings))
        with mock.patch.object(install, "kicad_is_running", return_value=False):
            install.set_up_api([settings], yes=True)
        self.assertTrue(install.api_is_on(settings))
        data = json.loads(settings.read_text("utf-8"))
        self.assertEqual(data, {"api": {"enable_server": True, "x": 1}, "b": "é"})


if __name__ == "__main__":
    unittest.main()
