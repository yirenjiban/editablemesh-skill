# SPDX-License-Identifier: MIT
"""Editable mesh: named edits, merge after resize, fillet round trip. Synthetic geometry only."""
from copy import deepcopy
import json
from pathlib import Path
import unittest

from ai3d import editable_mesh as em
from ai3d import recipes
from ai3d.checks import summarize

ROOT = Path(__file__).resolve().parents[1]
EX = ROOT / "examples"


def load(name):
    return json.loads((EX / name).read_text(encoding="utf-8"))


def rings(params):
    """Native topology as each named face's anchor ring, rotation-normalized, winding kept."""
    out = {}
    for name, ring in params["faces"].items():
        k = ring.index(min(ring))
        out[name] = ring[k:] + ring[:k]
    return out


def front_normal(params, face="front"):
    import numpy as np
    from ai3d.geometry import _newell_normal

    pts = em.positions(params)
    n = _newell_normal(np.array([pts[k] for k in params["faces"][face]]))
    return n / np.linalg.norm(n)


class PanelEdits(unittest.TestCase):
    def setUp(self):
        self.spec = load("panel.json")
        self.p = self.spec["params"]

    def test_example_builds_closed_and_planar(self):
        mesh, meta = recipes.build(self.spec)
        report = summarize(mesh, meta, self.p)
        self.assertTrue(report["ok"])
        self.assertEqual(report["native_counts"]["quads"], 6)
        self.assertEqual(report["max_face_plane_dev_mm"], 0.0)

    def test_resize_then_merge_keeps_new_width_seams_winding_and_material(self):
        split, _ = em.edit(self.p, load("ops_split.json"))
        self.assertEqual(split["controls"]["width"], 48)
        mesh, meta = recipes.build({**self.spec, "params": split})
        cands = summarize(mesh, meta, split)["coplanar_merge_candidates"]
        self.assertEqual([c["faces"] for c in cands], [["front", "front_right"]])

        merged, _ = em.edit(split, load("ops_cleanup.json"))
        self.assertEqual(merged["controls"]["width"], 48)              # new width survives the merge
        self.assertEqual(merged["seams"], [["A", "E"]])                # protected seam untouched
        pts = em.positions(merged)
        self.assertEqual(pts["A"], (0.0, 0.0, 0.0))
        self.assertEqual(pts["B"][0], 48.0)
        self.assertEqual(merged["face_materials"], {"front": "enamel"})
        self.assertNotIn("front_right", merged["faces"])
        # Native rings equal the source rings: the merge undid the split exactly, same winding.
        self.assertEqual(rings(merged), rings(self.p))
        self.assertAlmostEqual(float(front_normal(merged) @ front_normal(self.p)), 1.0)
        mesh, meta = recipes.build({**self.spec, "params": merged})
        report = summarize(mesh, meta, merged)
        self.assertTrue(report["ok"])
        self.assertGreater(report["signed_volume"], 0)

    def test_merge_refuses_material_boundary_and_protected_seam(self):
        split, _ = em.edit(self.p, load("ops_split.json"))
        split["face_materials"]["front_right"] = "metal"
        with self.assertRaisesRegex(ValueError, "material boundary"):
            em.edit(split, [{"op": "merge", "keep": "front", "remove": "front_right"}])
        with self.assertRaisesRegex(ValueError, "protected anchor"):
            em.edit(self.p, [{"op": "dissolve", "name": "A"}])

    def test_fillet_then_unfillet_restores_controls_and_rings(self):
        before = deepcopy(self.p)
        rounded, counts = em.edit(self.p, load("ops_fillet.json"))
        self.assertEqual(counts["tris"], 3)                            # two fan triangles plus the arc's corner face
        _, meta = recipes.build({**self.spec, "params": rounded})
        self.assertEqual(set(meta["arc_sources"].values()), {"G"})
        restored, counts = em.edit(rounded, load("ops_unfillet.json"))
        self.assertEqual(restored, before)
        self.assertEqual(rings(restored), rings(before))
        self.assertEqual(counts["quads"], 6)

    def test_raise_existing_height_through_its_control_not_a_new_extrusion(self):
        raised, counts = em.edit(self.p, [{"op": "set", "name": "height", "value": 30}])
        self.assertEqual(rings(raised), rings(self.p))                 # same faces, no extra layer
        self.assertEqual(counts["faces"], 6)
        self.assertEqual(em.positions(raised)["G"][2], 30.0)
        back, _ = em.edit(raised, [{"op": "set", "name": "height", "value": 24}])
        self.assertEqual(back, self.p)
        # The protected anchor E is bound to depth, so changing depth is refused, not silently applied.
        with self.assertRaisesRegex(ValueError, "protected anchor moved: E"):
            em.edit(self.p, [{"op": "set", "name": "depth", "value": 7}])

    def test_protected_anchor_cannot_move(self):
        with self.assertRaisesRegex(ValueError, "protected anchor moved"):
            em.edit(self.p, [{"op": "axis", "name": "A", "axis": "x", "value": 1}])

    def test_unused_control_and_lost_binding_are_reported(self):
        p = deepcopy(self.p)
        p["controls"]["spare"] = 1
        with self.assertRaisesRegex(ValueError, "unused control"):
            em.edit(p, [{"op": "set", "name": "spare", "value": 2}])
        with self.assertRaisesRegex(ValueError, "lost binding"):
            em.edit(self.p, [{"op": "axis", "name": n, "axis": "z", "value": 24} for n in "CDGK"])


class Inputs(unittest.TestCase):
    def test_no_silent_default_recipe(self):
        spec = load("panel.json")
        del spec["recipe"]
        with self.assertRaisesRegex(ValueError, "does not pick a default"):
            recipes.build(spec)

    def test_removed_recipe_is_named(self):
        with self.assertRaisesRegex(ValueError, "planar_shell.*not_included"):
            recipes.build({"recipe": "planar_shell", "params": {}})

    def test_only_editable_mesh_is_registered(self):
        self.assertEqual(set(recipes.REGISTERED), {"editable_mesh"})
        self.assertEqual(recipes.describe("offset_ring")["status"], "unknown")


if __name__ == "__main__":
    unittest.main()
