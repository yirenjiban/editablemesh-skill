# SPDX-License-Identifier: MIT
"""Light native-topology checks for a built editable mesh.

These are numbers for locating problems. They do not prove the shape, the shading or the editability
is right: look at the native wireframe and an unsmoothed grey model too, and try one real edit.
"""
from __future__ import annotations

from collections import defaultdict
import math
from typing import Any

import numpy as np

from .geometry import _newell_normal, native_polygon_counts
from .mesh_lite import LiteMesh, count_self_intersections, plane_deviation_mm


def _unit_normal(mesh: LiteMesh, face: list[int]) -> np.ndarray:
    n = _newell_normal(np.array([mesh.verts[i] for i in face], dtype=float))
    return n / max(float(np.linalg.norm(n)), 1e-15)


def coplanar_merge_candidates(mesh: LiteMesh, meta: dict[str, Any], params: dict[str, Any] | None = None,
                              tol_mm: float = 1e-6) -> list[dict[str, Any]]:
    """Pairs of named faces that share one edge, one material and one plane, and no protected seam.

    A candidate is only a question to answer: the edge may still carry a shading break, a control or
    a later edit. Merge it with the `merge` operation after checking that.
    """
    names = {i: k for k, i in meta.get("anchors", {}).items()}
    seams = {frozenset(e) for e in (params or {}).get("seams", [])}
    edge_faces: dict[frozenset, list[int]] = defaultdict(list)
    for fi, face in enumerate(mesh.faces):
        for a, b in zip(face, face[1:] + face[:1]):
            edge_faces[frozenset((a, b))].append(fi)
    pair_edges: dict[tuple[int, int], list[frozenset]] = defaultdict(list)
    for edge, fs in edge_faces.items():
        if len(fs) == 2:
            pair_edges[tuple(sorted(fs))].append(edge)
    out = []
    for (f0, f1), edges in sorted(pair_edges.items()):
        if len(edges) != 1:
            continue
        edge = edges[0]
        if mesh.face_materials.get(f0) != mesh.face_materials.get(f1):
            continue
        if frozenset(names.get(i) for i in edge) in seams:
            continue
        ring = list(dict.fromkeys(mesh.faces[f0] + mesh.faces[f1]))
        if float(_unit_normal(mesh, mesh.faces[f0]) @ _unit_normal(mesh, mesh.faces[f1])) <= 0:
            continue
        dev = plane_deviation_mm([mesh.verts[i] for i in ring])
        if dev <= tol_mm:
            out.append({"faces": [mesh.face_tags.get(f0, f0), mesh.face_tags.get(f1, f1)],
                        "edge": sorted(names.get(i, i) for i in edge), "plane_dev_mm": dev})
    return out


def summarize(mesh: LiteMesh, meta: dict[str, Any], params: dict[str, Any] | None = None) -> dict[str, Any]:
    topo = mesh.topology_counts()
    nonplanar = max((plane_deviation_mm([mesh.verts[i] for i in f]) for f in mesh.faces if len(f) >= 4), default=0.0)
    report = {
        "native_counts": native_polygon_counts(mesh.faces, len(mesh.verts)),
        "closed": topo["open_edges"] == 0 and topo["non_manifold_edges"] == 0,
        "open_edges": topo["open_edges"],
        "non_manifold_edges": topo["non_manifold_edges"],
        "components": topo["components"],
        "signed_volume": round(mesh.signed_volume(), 6),
        "max_face_plane_dev_mm": nonplanar if math.isfinite(nonplanar) else None,
        "self_intersections": count_self_intersections(mesh),
        "coplanar_merge_candidates": coplanar_merge_candidates(mesh, meta, params),
        "materials": sorted(set(mesh.face_materials.values())),
    }
    if meta.get("arc_sources"):
        report["arc_points"] = len(meta["arc_sources"])
    report["ok"] = (report["closed"] and report["signed_volume"] > 0 and report["self_intersections"] == 0)
    return report
