# SPDX-License-Identifier: MIT
"""Save, reopen and compare in Blender. Runs only when AI3D_BLENDER points to a Blender executable."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
BLENDER = os.environ.get("AI3D_BLENDER")


@unittest.skipUnless(BLENDER, "set AI3D_BLENDER to run the Blender round trip")
class BlenderRoundTrip(unittest.TestCase):
    def run_case(self, *ops):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "part.blend"
            cmd = [BLENDER, "-b", "--factory-startup", "--python-exit-code", "1",
                   "-P", str(ROOT / "scripts/blender_roundtrip.py"), "--",
                   str(ROOT / "examples/panel.json"), str(out), *[str(ROOT / "examples" / o) for o in ops]]
            proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
            line = next((l for l in proc.stdout.splitlines() if l.startswith("{")), None)
            self.assertIsNotNone(line, proc.stdout[-2000:] + proc.stderr[-2000:])
            result = json.loads(line)
            self.assertEqual(proc.returncode, 0, result)
            self.assertTrue(result["ok"])
            self.assertTrue(out.exists())
            return result

    def test_base_part(self):
        self.assertEqual(self.run_case()["sizes"], {"4": 6})

    def test_split_faces_keep_ngons(self):
        self.assertEqual(self.run_case("ops_split.json")["sizes"], {"4": 5, "5": 2})

    def test_fillet_native_polygons(self):
        self.assertEqual(self.run_case("ops_fillet.json")["sizes"], {"3": 3, "4": 5, "7": 1})


if __name__ == "__main__":
    unittest.main()
