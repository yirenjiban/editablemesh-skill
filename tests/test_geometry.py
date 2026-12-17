# SPDX-License-Identifier: MIT
"""General geometry helpers named by the tool table. Synthetic geometry only."""
import math
import unittest

import numpy as np

from ai3d.geometry import build_extruded_xz_prism, constrained_patch_litemesh, offset_ring
from ai3d.mesh_lite import plane_deviation_mm
from ai3d.vertex_fillet import arc


class Bridge(unittest.TestCase):
    def rows(self, n=4, gap=3.0):
        a = {f"a{i}": (float(i * 10), 0.0, 0.0) for i in range(n)}
        b = {f"b{i}": (float(i * 10), 0.0, gap) for i in range(n)}
        return {**a, **b}, [list(a), list(b)]

    def test_equal_rows_same_direction_make_planar_quads(self):
        verts, (ra, rb) = self.rows()
        mesh, meta = constrained_patch_litemesh(verts, strips=[[ra, rb]])
        self.assertEqual(meta["native_counts"]["quads"], 3)
        self.assertEqual(meta["open_edges"], 6 + 2)   # a single open strip: both rows plus two ends
        for face in mesh.faces:
            ring = [meta_name for meta_name, i in meta["anchors"].items() if i in face]
            self.assertTrue(any(k.startswith("a") for k in ring) and any(k.startswith("b") for k in ring))
            self.assertLessEqual(plane_deviation_mm([mesh.verts[i] for i in face]), 1e-9)
        # Consecutive quads share exactly the rung edge between them.
        for f0, f1 in zip(mesh.faces, mesh.faces[1:]):
            self.assertEqual(len(set(f0) & set(f1)), 2)

    def test_unequal_rows_ask_for_pairing_first(self):
        verts, (ra, rb) = self.rows()
        with self.assertRaisesRegex(ValueError, "equal-length rows"):
            constrained_patch_litemesh(verts, strips=[[ra, rb[:-1]]])

    def test_reversed_row_is_visible_as_a_twist(self):
        verts, (ra, rb) = self.rows(n=2)
        with self.assertRaises(ValueError):  # crossing rung edges give a bow-tie, not a face
            constrained_patch_litemesh(verts, strips=[[ra, rb[::-1]]], planar_tol_mm=1e-6)


class Profiles(unittest.TestCase):
    def test_inset_square_keeps_vertex_count_and_width(self):
        outer = [(0, 0), (20, 0), (20, 10), (0, 10)]            # CCW in XZ
        inner = offset_ring(outer, [2.0] * 4)
        self.assertEqual(len(inner), 4)
        np.testing.assert_allclose(inner, [(2, 2), (18, 2), (18, 8), (2, 8)], atol=1e-12)

    def test_prism_is_closed_and_outward(self):
        mesh = build_extruded_xz_prism([(0, 0), (0, 10), (20, 10), (20, 0)], 0, 5)   # CW input is fixed
        topo = mesh.topology_counts()
        self.assertEqual((topo["open_edges"], topo["non_manifold_edges"]), (0, 0))
        self.assertAlmostEqual(mesh.signed_volume(), 1000.0)
        self.assertEqual(sorted(len(f) for f in mesh.faces), [4] * 6)

    def test_vertex_fillet_is_tangent_with_requested_radius(self):
        V, A, B = (0.0, 0.0, 0.0), (10.0, 0.0, 0.0), (0.0, 0.0, 10.0)
        g = arc(V, A, B, 2.0, 4)
        self.assertEqual(len(g["points"]), 5)
        self.assertAlmostEqual(g["tangent_length"], 2.0)
        for p in g["points"]:
            self.assertAlmostEqual(math.dist(p, g["centre"]), 2.0)
        np.testing.assert_allclose(g["points"][0], (2, 0, 0), atol=1e-12)    # ends on the source edges
        np.testing.assert_allclose(g["points"][-1], (0, 0, 2), atol=1e-12)


if __name__ == "__main__":
    unittest.main()
