# SPDX-License-Identifier: MIT
"""General geometry helpers used by the editable mesh and the tool table.

Extracted from the internal hard-surface toolkit. Pure Python plus NumPy, no Blender needed.

- `constrained_patch_litemesh`: named-anchor native polygons and row-to-row strips (bridge).
- `offset_ring` / `vertex_offset_dirs`: 1:1 inward ring offset for an inset band.
- `build_extruded_xz_prism`: closed prism from a CCW (x, z) profile, extruded along Y.
- `recalc_outward_normals`: consistent outward winding for a closed LiteMesh.
"""
from __future__ import annotations

import math
from collections import defaultdict, deque
from typing import Any, Sequence

import numpy as np

from .mesh_lite import (PLANAR_BUILD, LiteMesh, Vec3, plane_deviation_mm as _plane_deviation,
                        planar_tolerance_mm, within_planar_tol)

Pt = tuple[float, float]


# ---- 2D helpers (from the internal plate builder) ----
def _sub(a: Pt, b: Pt) -> Pt:
    return (a[0] - b[0], a[1] - b[1])


def _len(a: Pt) -> float:
    return math.hypot(a[0], a[1])


def _unit(a: Pt) -> Pt:
    ln = _len(a)
    return (a[0] / ln, a[1] / ln) if ln > 1e-12 else (0.0, 0.0)


def _cross(a: Pt, b: Pt) -> float:
    return a[0] * b[1] - a[1] * b[0]


def _dot(a: Pt, b: Pt) -> float:
    return a[0] * b[0] + a[1] * b[1]


def vertex_offset_dirs(pts: list[Pt]) -> list[tuple[Pt, float, float]]:
    """Per vertex: (unit inward bisector, miter factor, shrink factor tan(phi/2) for inward offsets)."""
    n = len(pts)
    res: list[tuple[Pt, float, float]] = []
    for i in range(n):
        e0 = _unit(_sub(pts[i], pts[i - 1]))
        e1 = _unit(_sub(pts[(i + 1) % n], pts[i]))
        n0 = (-e0[1], e0[0])  # inward (left) normal for CCW
        n1 = (-e1[1], e1[0])
        b = (n0[0] + n1[0], n0[1] + n1[1])
        bl = _len(b)
        if bl < 1e-9:
            res.append((n0, 1.0, 0.0))
            continue
        b = (b[0] / bl, b[1] / bl)
        cos_half = max(_dot(b, n0), 0.2)
        ang = math.atan2(_cross(e0, e1), max(-1.0, min(1.0, _dot(e0, e1))))
        res.append((b, 1.0 / cos_half, math.tan(0.5 * ang)))
    return res


def offset_ring(pts: list[Pt], d_per_vertex: list[float], dirs: list[tuple[Pt, float, float]] | None = None) -> list[Pt]:
    """Offset each vertex along its bisector by d_i (positive = inward). Keeps vertex count."""
    if dirs is None:
        dirs = vertex_offset_dirs(pts)
    out: list[Pt] = []
    for (x, z), d, (b, miter, _) in zip(pts, d_per_vertex, dirs):
        m = d * min(miter, 5.0)
        out.append((x + b[0] * m, z + b[1] * m))
    return out


# --------------------------------------------------------------------------------------------


# ---- native polygon helpers ----
def _newell_normal(P: np.ndarray) -> np.ndarray:
    """Unnormalized Newell normal of a closed polygon (N, 3)."""
    Q = np.roll(P, -1, axis=0)
    return np.array([
        float(np.sum((P[:, 1] - Q[:, 1]) * (P[:, 2] + Q[:, 2]))),
        float(np.sum((P[:, 2] - Q[:, 2]) * (P[:, 0] + Q[:, 0]))),
        float(np.sum((P[:, 0] - Q[:, 0]) * (P[:, 1] + Q[:, 1]))),
    ])


def _plane_basis(n: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    n = n / max(float(np.linalg.norm(n)), 1e-15)
    a = np.array([1.0, 0.0, 0.0]) if abs(n[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
    u = np.cross(n, a)
    u /= float(np.linalg.norm(u))
    return u, np.cross(n, u)


def _seg_cross_2d(p1: np.ndarray, p2: np.ndarray, q1: np.ndarray, q2: np.ndarray, eps: float = 1e-12) -> bool:
    def orient(a: np.ndarray, b: np.ndarray, c: np.ndarray) -> float:
        return float((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]))

    d1, d2 = orient(q1, q2, p1), orient(q1, q2, p2)
    d3, d4 = orient(p1, p2, q1), orient(p1, p2, q2)
    if ((d1 > eps and d2 < -eps) or (d1 < -eps and d2 > eps)) and ((d3 > eps and d4 < -eps) or (d3 < -eps and d4 > eps)):
        return True

    def on_seg(a: np.ndarray, b: np.ndarray, c: np.ndarray) -> bool:
        return min(a[0], b[0]) - eps <= c[0] <= max(a[0], b[0]) + eps and min(a[1], b[1]) - eps <= c[1] <= max(a[1], b[1]) + eps

    return (abs(d1) <= eps and on_seg(q1, q2, p1)) or (abs(d2) <= eps and on_seg(q1, q2, p2)) or (
        abs(d3) <= eps and on_seg(p1, p2, q1)) or (abs(d4) <= eps and on_seg(p1, p2, q2))


def _ring_self_intersects(P: np.ndarray) -> bool:
    """2D simple-polygon test of a closed 3D ring projected onto its own best-fit plane."""
    n = _newell_normal(P)
    if float(np.linalg.norm(n)) < 1e-15:
        return True
    u, v = _plane_basis(n)
    c = P.mean(axis=0)
    Q = np.c_[(P - c) @ u, (P - c) @ v]
    m = len(Q)
    for i in range(m):
        a0, a1 = Q[i], Q[(i + 1) % m]
        for j in range(i + 1, m):
            if j == i or (j + 1) % m == i or j == (i + 1) % m:
                continue
            if _seg_cross_2d(a0, a1, Q[j], Q[(j + 1) % m]):
                return True
    return False


def native_polygon_counts(faces: Sequence[Sequence[int]], n_verts: int) -> dict[str, Any]:
    """Native (untriangulated) verts / edges / faces / tris / quads / ngons / ngon_sizes."""
    edges: set[tuple[int, int]] = set()
    sizes: dict[int, int] = {}
    tris = quads = ngons = 0
    for f in faces:
        k = len(f)
        for i in range(k):
            a, b = int(f[i]), int(f[(i + 1) % k])
            edges.add((a, b) if a < b else (b, a))
        if k == 3:
            tris += 1
        elif k == 4:
            quads += 1
        elif k > 4:
            ngons += 1
            sizes[k] = sizes.get(k, 0) + 1
    return {"verts": int(n_verts), "edges": len(edges), "faces": len(faces), "tris": tris, "quads": quads,
            "ngons": ngons, "ngon_sizes": dict(sorted(sizes.items()))}


def constrained_patch_litemesh(
    vertices: dict[str, Sequence[float]] | Sequence[Sequence[float]],
    faces: Sequence[Sequence[str | int]] = (),
    *,
    strips: Sequence[Sequence[Sequence[str | int]]] = (),
    face_materials: dict[int, str] | None = None,
    face_tags: dict[int, str] | None = None,
    mirror_x: bool = False,
    mirror_y: bool = False,
    name: str = "constrained_patch",
    planar_tol_mm: float = 0.02,
    require_closed: bool = False,
    weld_tol_mm: float = 1e-6,
    planar_purpose: str = PLANAR_BUILD,
) -> tuple[LiteMesh, dict[str, Any]]:
    """Native polygon patch with constrained edges (FacetPanel / RidgedStrip / SweepShell).

    `vertices` is a semantic-anchor dict `{name: (x, y, z)}` (preferred) or a plain list; faces and
    strip rows reference vertices by anchor name or index. Explicit faces keep their polygon size
    (tri / quad / planar N-gon); each strip is a list of equal-length rows bridged row-to-row into quads
    (a collapsed corner, e.g. a tip row `[tip, tip]`, becomes a triangle). Face index keys of
    `face_materials` / `face_tags` count explicit faces first, then strip quads in order.
    Mirrors weld vertices on the mirror plane (|x| or |y| <= weld_tol_mm) and flip winding; faces lying
    entirely on the mirror plane would be doubled and are dropped (both copies).
    """
    if isinstance(vertices, dict):
        anchor_names = [str(k) for k in vertices.keys()]
        pts = [tuple(float(c) for c in vertices[k]) for k in vertices.keys()]
    else:
        anchor_names = [str(i) for i in range(len(vertices))]
        pts = [tuple(float(c) for c in p) for p in vertices]
    for nm, p in zip(anchor_names, pts):
        if len(p) != 3:
            raise ValueError(f"E_BAD_PARAM: constrained_patch vertex {nm!r} must be (x, y, z)")
        if not all(math.isfinite(c) for c in p):
            raise ValueError(f"E_BAD_PARAM: constrained_patch vertex {nm!r} must be finite, got {p!r}")
    planar_tol = planar_tolerance_mm(planar_tol_mm, planar_purpose)
    lookup = {nm: i for i, nm in enumerate(anchor_names)}

    def ref(r: str | int) -> int:
        if isinstance(r, (int, np.integer)) and not isinstance(r, bool):
            if not 0 <= int(r) < len(pts):
                raise ValueError(f"E_BAD_PARAM: constrained_patch vertex index {r} out of range")
            return int(r)
        if str(r) not in lookup:
            raise ValueError(f"E_BAD_PARAM: constrained_patch unknown anchor {r!r}")
        return lookup[str(r)]

    raw: list[tuple[list[int], str]] = []
    for f in faces:
        idx = [ref(r) for r in f]
        if len(set(idx)) != len(idx):
            raise ValueError(f"E_BAD_GEOMETRY: constrained_patch face {list(f)!r} repeats a vertex (holed/self-touching polygon is illegal)")
        raw.append((idx, "face"))
    for si, strip in enumerate(strips):
        rows = [[ref(r) for r in row] for row in strip]
        if len(rows) < 2 or any(len(r) != len(rows[0]) for r in rows) or len(rows[0]) < 2:
            raise ValueError(f"E_BAD_PARAM: constrained_patch strip {si} needs >= 2 equal-length rows of >= 2 stations")
        for a_row, b_row in zip(rows, rows[1:]):
            for k in range(len(a_row) - 1):
                q = [a_row[k], a_row[k + 1], b_row[k + 1], b_row[k]]
                dd = [v for i, v in enumerate(q) if v != q[i - 1]]
                if len(dd) < 3:
                    continue
                if len(set(dd)) != len(dd):
                    raise ValueError(f"E_BAD_GEOMETRY: constrained_patch strip {si} produced a self-touching face {dd}")
                raw.append((dd, f"strip_{si}"))

    P = np.asarray(pts, dtype=np.float64)
    max_dev = 0.0
    for fi, (f, _) in enumerate(raw):
        Fp = P[f]
        area = 0.5 * float(np.linalg.norm(_newell_normal(Fp)))
        if area < 1e-10:
            raise ValueError(f"E_BAD_GEOMETRY: constrained_patch face {fi} {f} has zero/degenerate area")
        if len(f) >= 4:
            dev = _plane_deviation(Fp)
            max_dev = max(max_dev, dev)
            if not within_planar_tol(dev, planar_tol):
                detail = ""
                if isinstance(vertices, dict):
                    tag = (face_tags or {}).get(fi)
                    detail = f" ({tag})" if tag else ""
                    detail += " anchors " + ", ".join(anchor_names[i] for i in f)
                # Only on failure, show other affected named faces from the same edit batch.
                related = []
                if face_tags and isinstance(vertices, dict):
                    for other in range(fi + 1, len(raw)):
                        ring = raw[other][0]
                        if len(ring) < 4 or other not in face_tags:
                            continue
                        offset = _plane_deviation(P[ring])
                        if not within_planar_tol(offset, planar_tol):
                            keys = ", ".join(anchor_names[i] for i in ring[:8])
                            related.append(f"{face_tags[other]} ({offset:.6g} mm) [{keys}]")
                            if len(related) == 3:
                                break
                suffix = " | also nonplanar (up to 3): " + " | ".join(related) if related else ""
                raise ValueError(f"E_NONPLANAR_FACE: constrained_patch face {fi} {f}{detail} "
                                 f"deviates {dev:.6g} mm > planar_tol_mm={planar_tol_mm}"
                                 f" (purpose={planar_purpose}, requires dev <= {planar_tol:g} mm){suffix}")

    verts: list[tuple[float, float, float]] = [tuple(p) for p in pts]  # type: ignore[misc]
    names = list(anchor_names)
    out_faces = [list(f) for f, _ in raw]
    f_src = list(range(len(raw)))  # source face index for tag/material inheritance
    dropped_plane = 0

    def _mirror(axis: int, suffix: str) -> None:
        nonlocal out_faces, f_src, dropped_plane
        on_plane = [abs(v[axis]) <= float(weld_tol_mm) for v in verts]
        remap: dict[int, int] = {}
        for vi in range(len(verts)):
            if on_plane[vi]:
                remap[vi] = vi
            else:
                v = list(verts[vi])
                v[axis] = -v[axis]
                remap[vi] = len(verts)
                verts.append((v[0], v[1], v[2]))
                names.append(names[vi] + suffix)
        new_f: list[list[int]] = []
        new_src: list[int] = []
        for f, src in zip(out_faces, f_src):
            if all(on_plane[v] for v in f):
                dropped_plane += 1
                continue
            new_f.append(f)
            new_src.append(src)
            new_f.append([remap[v] for v in reversed(f)])
            new_src.append(src)
        out_faces, f_src = new_f, new_src

    if mirror_x:
        _mirror(0, "@mx")
    if mirror_y:
        _mirror(1, "@my")

    ftags_in = face_tags or {}
    fmats_in = face_materials or {}
    tags = {i: str(ftags_in.get(s, raw[s][1])) for i, s in enumerate(f_src)}
    mats = {i: str(fmats_in[s]) for i, s in enumerate(f_src) if s in fmats_in}
    mesh = LiteMesh(verts=list(verts), faces=out_faces, name=name, face_tags=tags, face_materials=mats)

    topo = mesh.topology_counts()
    closed = topo["open_edges"] == 0 and topo["non_manifold_edges"] == 0
    if closed:
        recalc_outward_normals(mesh)
        topo = mesh.topology_counts()
    vol = mesh.signed_volume() if closed else None
    if require_closed:
        if topo["open_edges"] or topo["non_manifold_edges"]:
            raise ValueError(
                f"E_BAD_GEOMETRY: constrained_patch {name!r} not closed: open_edges={topo['open_edges']} "
                f"non_manifold_edges={topo['non_manifold_edges']}"
            )
        if vol is None or vol <= 1e-9:
            raise ValueError(f"E_BAD_GEOMETRY: constrained_patch {name!r} signed volume {vol} <= 0")
    meta = {
        "primitive": "constrained_patch",
        "anchors": {nm: i for i, nm in enumerate(names)},
        "closed": closed,
        "open_edges": topo["open_edges"],
        "non_manifold_edges": topo["non_manifold_edges"],
        "signed_volume_mm3": round(vol, 6) if vol is not None else None,
        "max_nonplanar_mm": round(max_dev, 6),
        "dropped_mirror_plane_faces": dropped_plane,
        "native_counts": native_polygon_counts(mesh.faces, len(mesh.verts)),
    }
    return mesh, meta


# ---- winding ----
def _harmonize_litemesh_winding(lm: LiteMesh) -> int:
    """Propagate consistent edge-adjacent face winding across each connected shell."""
    edge_adj: dict[tuple[int, int], list[tuple[int, int, int]]] = defaultdict(list)
    for fi, f in enumerate(lm.faces):
        k = len(f)
        for i in range(k):
            u, v = f[i], f[(i + 1) % k]
            key = (u, v) if u < v else (v, u)
            edge_adj[key].append((fi, u, v))

    visited = [False] * len(lm.faces)
    flipped_faces = 0
    for start in range(len(lm.faces)):
        if visited[start]:
            continue
        visited[start] = True
        comp_faces = [start]
        q = deque([start])
        while q:
            cf = q.popleft()
            face = lm.faces[cf]
            k = len(face)
            for i in range(k):
                u, v = face[i], face[(i + 1) % k]
                key = (u, v) if u < v else (v, u)
                for nb_fi, nu, nv in edge_adj[key]:
                    if visited[nb_fi]:
                        continue
                    # Consistent manifold winding means neighbor traverses (v -> u), opposite to (u -> v)
                    if (nu, nv) == (u, v):
                        lm.faces[nb_fi].reverse()
                        flipped_faces += 1
                    visited[nb_fi] = True
                    comp_faces.append(nb_fi)
                    q.append(nb_fi)

        # Ensure this connected component points strictly outward (positive signed volume)
        comp_mesh = LiteMesh(verts=lm.verts, faces=[lm.faces[i] for i in comp_faces])
        if comp_mesh.signed_volume() < -1e-9:
            for i in comp_faces:
                lm.faces[i].reverse()
            flipped_faces += len(comp_faces)
    return flipped_faces



def _ensure_ccw_2d(pts: list[tuple[float, float]]) -> list[tuple[float, float]]:
    if len(pts) < 3:
        return list(pts)
    area2 = sum(pts[i][0] * pts[(i + 1) % len(pts)][1] - pts[(i + 1) % len(pts)][0] * pts[i][1] for i in range(len(pts)))
    res = [(float(x), float(y)) for x, y in pts]
    if area2 < 0.0:
        res.reverse()
    return res


def build_extruded_xz_prism(
    profile_xz: list[tuple[float, float]],
    y_front: float,
    y_back: float,
    name: str = "prism",
    front_tag: str = "rest_area",
    back_tag: str = "mating_face",
) -> LiteMesh:
    """Closed prism from a CCW (x, z) profile extruded along Y: one front cap, one back cap, side quads."""
    pts = _ensure_ccw_2d(profile_xz)
    n = len(pts)
    y0, y1 = min(float(y_front), float(y_back)), max(float(y_front), float(y_back))
    verts: list[Vec3] = []
    # Front ring (y0)
    for x, z in pts:
        verts.append((x, y0, z))
    # Back ring (y1)
    for x, z in pts:
        verts.append((x, y1, z))

    faces: list[list[int]] = []
    face_tags: dict[int, str] = {}

    fi = len(faces)
    faces.append(list(range(n)))
    face_tags[fi] = front_tag

    # Back cap at y1 (reversed winding -> +Y outward normal)
    bi = len(faces)
    faces.append([n + i for i in reversed(range(n))])
    face_tags[bi] = back_tag

    # Side quads
    for i in range(n):
        j = (i + 1) % n
        si = len(faces)
        faces.append([j, i, n + i, n + j])
        face_tags[si] = "side_wall"

    mesh = LiteMesh(verts=verts, faces=faces, name=name, face_tags=face_tags)
    recalc_outward_normals(mesh)
    return mesh


def recalc_outward_normals(lm: LiteMesh) -> dict[str, Any]:
    """Make edge-adjacent winding consistent and point every closed shell outward (positive volume)."""
    pre_vol = lm.signed_volume()
    flipped = _harmonize_litemesh_winding(lm)
    return {"faces_reoriented": flipped, "flipped_from_negative": pre_vol < -1e-9,
            "signed_volume": round(lm.signed_volume(), 6)}


__all__ = ["build_extruded_xz_prism", "constrained_patch_litemesh", "native_polygon_counts", "offset_ring",
           "recalc_outward_normals", "vertex_offset_dirs"]
