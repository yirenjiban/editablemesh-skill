# SPDX-License-Identifier: MIT
"""Build a spec in Blender, save a .blend, reopen it and compare native topology and materials.

blender -b --factory-startup --python-exit-code 1 -P scripts/blender_roundtrip.py -- spec.json out.blend [ops.json]

Prints one JSON line. Exits 1 when the reopened file differs from the built mesh.
Faces without a material get an explicit `ai3d_unassigned` slot and compare as "".
"""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # this repository's root, for `ai3d`

import bpy  # type: ignore  # noqa: E402

from ai3d import editable_mesh, recipes  # noqa: E402
from ai3d.blender_io import expected_signature, native_signature, to_object  # noqa: E402


def main(argv):
    spec_path, out = argv[0], Path(argv[1]).resolve()
    spec = json.loads(Path(spec_path).read_text(encoding="utf-8"))
    if len(argv) > 2:
        ops = json.loads(Path(argv[2]).read_text(encoding="utf-8"))
        recipes.build(spec)
        params, mesh, meta = editable_mesh.prepare_edit(spec["params"], ops)
    else:
        mesh, meta = recipes.build(spec)
    name = str(spec.get("id", "editable_mesh"))
    bpy.ops.wm.read_factory_settings(use_empty=True)
    to_object(mesh, meta, name)
    want = expected_signature(mesh, meta)
    bpy.ops.wm.save_as_mainfile(filepath=str(out))
    bpy.ops.wm.open_mainfile(filepath=str(out))
    got = native_signature(bpy.data.objects[name])
    ok = got == want
    print(json.dumps({"ok": ok, "blend": str(out), "verts": got["verts"], "faces": got["faces"],
                      "sizes": got["sizes"], **({} if ok else {"expected": want, "reopened": got})},
                     ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    args = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    if len(args) < 2:
        print(__doc__)
        sys.exit(2)
    sys.exit(main(args))
