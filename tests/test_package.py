# SPDX-License-Identifier: MIT
"""The package is self-contained: links resolve, imports stay local, nothing private ships."""
import ast
from pathlib import Path
import re
import sys
import unittest

from ai3d import recipes

ROOT = Path(__file__).resolve().parents[1]
SHIPPED = [p for p in ROOT.rglob("*") if p.is_file() and ".git" not in p.parts
           and "__pycache__" not in p.parts and ".venv" not in p.parts]
TEXT = [p for p in SHIPPED if p.suffix in {".md", ".py", ".json", ".txt", ".toml", ".cfg"} and p.parent.name != "LICENSES" or p.name in (".gitignore", "LICENSE")]


def anchors(md: Path) -> set[str]:
    out = set()
    for line in md.read_text(encoding="utf-8").splitlines():
        if line.startswith("#"):
            title = line.lstrip("#").strip().lower()
            out.add(re.sub(r"[^\w\- ]", "", title).replace(" ", "-"))
    return out


class Package(unittest.TestCase):
    def test_markdown_links_resolve(self):
        for md in [p for p in SHIPPED if p.suffix == ".md"]:
            for target in re.findall(r"\]\(([^)\s]+)\)", md.read_text(encoding="utf-8")):
                if re.match(r"[a-z]+:", target):
                    continue
                path, _, frag = target.partition("#")
                dest = (md.parent / path).resolve() if path else md
                with self.subTest(file=md.name, link=target):
                    self.assertTrue(dest.exists())
                    if frag:
                        self.assertIn(frag.lower(), anchors(dest))

    def test_registered_recipe_docs_exist(self):
        for info in recipes.REGISTERED.values():
            self.assertTrue((ROOT / info["doc"]).exists())

    def test_imports_are_stdlib_numpy_or_local(self):
        allowed = set(sys.stdlib_module_names) | {"numpy", "ai3d"}
        for py in (ROOT / "ai3d").glob("*.py"):
            for node in ast.walk(ast.parse(py.read_text(encoding="utf-8"))):
                names = []
                if isinstance(node, ast.Import):
                    names = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0:
                    names = [node.module]
                for name in names:
                    top = name.split(".")[0]
                    with self.subTest(file=py.name, module=name):
                        if top in ("bpy", "bmesh"):
                            self.assertIn(py.name, {"blender_io.py", "mesh_lite.py"})  # guarded / Blender only
                        else:
                            self.assertIn(top, allowed)

    def test_no_local_paths_emails_or_secrets(self):
        # Generic patterns only: an absolute local path, a home folder, an email address or a key-like token.
        banned = re.compile(
            r"(?<![A-Za-z])[A-Za-z]:[\\/]"                 # Windows drive path such as X:\ or X:/
            r"|/(?:home|Users)/\w+"                         # a named POSIX home folder
            r"|[\w.+-]+@[\w-]+\.[\w.]+"                   # email address
            r"|(?:api[_-]?key|secret|password|token)\s*[:=]", re.I)  # credential assignment
        for p in [q for q in TEXT if q.name != "test_package.py"]:  # this file holds the patterns themselves
            for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
                with self.subTest(file=str(p.relative_to(ROOT)), line=n):
                    self.assertIsNone(banned.search(line), line)

    def test_no_images_or_model_files(self):
        binary = sorted(str(p.relative_to(ROOT)).replace("\\", "/") for p in SHIPPED if p not in TEXT
                        and p.name != "__init__.py" and p.parent.name != "LICENSES")
        self.assertEqual(binary, [])

    def test_licenses_are_declared(self):
        text = (ROOT / "LICENSE").read_text(encoding="utf-8")
        for spdx in ("SPDX: MIT", "CC-BY-4.0", "yirenjiban"):
            self.assertIn(spdx, text)
        self.assertEqual(sorted(p.name for p in (ROOT / "LICENSES").iterdir()), ["CC-BY-4.0.txt", "MIT.txt"])
        self.assertTrue((ROOT / "LICENSES/CC-BY-4.0.txt").read_text(encoding="utf-8").startswith(
            "Attribution 4.0 International"))
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("[MIT](LICENSES/MIT.txt)", readme)
        self.assertNotIn("AGPL", text + readme)
        self.assertIn("CC BY 4.0", readme)
        self.assertNotIn("BY-SA", text + readme)
        for py in ROOT.glob("*/*.py"):
            if py.parent.name in ("ai3d", "scripts", "tests"):
                with self.subTest(file=py.name):
                    self.assertTrue(py.read_text(encoding="utf-8").startswith(
                        "# SPDX-License-Identifier: MIT\n"))

    def test_skill_front_matter(self):
        head = (ROOT / "SKILL.md").read_text(encoding="utf-8").split("---")[1]
        self.assertIn("name: editablemesh-skill", head)
        self.assertRegex(head, r"description: \S")


if __name__ == "__main__":
    unittest.main()
