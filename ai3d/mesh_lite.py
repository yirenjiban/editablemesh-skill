# SPDX-License-Identifier: MIT
"""Pure-Python 3D mesh container, OBJ/STL I/O, exact intersection, and optional BMesh bridge."""

from __future__ import annotations

import math
import struct
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

try:
    import bmesh as _bmesh  # type: ignore
    import bpy as _bpy  # type: ignore
    HAS_BLENDER = True
except ImportError:
    _bmesh = None
    _bpy = None
    HAS_BLENDER = False

Vec3 = tuple[float, float, float]

# Numerical tolerance for a directly editable planar face, in millimetres.
EDITABLE_PLANAR_TOL_MM = 1e-6

# Planarity purposes. Each keeps its own threshold and measurement method.
PLANAR_BUILD = "build"                      # general builders, default 0.02 mm
PLANAR_EDITABLE_FACE = "editable_face"      # editable_mesh faces, EDITABLE_PLANAR_TOL_MM
PLANAR_NATIVE_QA = "native_qa"              # native polygon QA, default 0.02 mm
PLANAR_MERGE_CANDIDATE = "virtual_merge_candidate"  # legacy coplanar candidate count
PLANAR_DIRECT_MERGE = "editable_direct_merge"       # merging two editable faces as-is


def planar_tolerance_mm(value: Any, purpose: str = PLANAR_BUILD) -> float:
    """Validate a planarity threshold. NaN, infinity and negatives would silently pass or fail every face."""
    try:
        tol = float(value)
    except (TypeError, ValueError, OverflowError):
        tol = math.nan
    if isinstance(value, bool) or not math.isfinite(tol) or tol < 0.0:
        raise ValueError(f"E_BAD_PARAM: {purpose} planar tolerance must be a finite number >= 0 mm, got {value!r}")
    return tol


def within_planar_tol(dev: float | None, tol_mm: float) -> bool:
    """The one comparison for all purposes: only a finite measurement `dev <= tol_mm` passes."""
    return (dev is not None and math.isfinite(dev) and not isinstance(tol_mm, bool)
            and math.isfinite(tol_mm) and 0.0 <= dev <= tol_mm)


def planarity_evidence(dev: float | None, tol_mm: float, purpose: str, *, method: str = "least_squares",
                       face: Any = None, points: Sequence[Any] | None = None,
                       unavailable: str | None = None) -> dict[str, Any]:
    """Locatable pass/fail record: face, points, measured value, unit, comparator, threshold and purpose."""
    tol_mm = planar_tolerance_mm(tol_mm, purpose)
    if unavailable is not None:
        status = "unavailable"
    elif dev is None or not math.isfinite(dev):
        status = "nonfinite"
    else:
        status = "measured"
    row = {"purpose": purpose, "method": method, "measured_mm": dev if status == "measured" else None,
           "measurement": status, "comparator": "<=", "threshold_mm": tol_mm, "unit": "mm",
           "ok": status == "measured" and within_planar_tol(dev, tol_mm)}
    if unavailable is not None:
        row["unavailable_reason"] = unavailable
    if face is not None:
        row["face"] = face
    if points is not None:
        row["points"] = list(points)
    return row


def plane_deviation_mm(points: Iterable[Vec3]) -> float:
    """Maximum distance to the least-squares plane, shared by construction and QA.

    Non-finite input or a failed fit returns infinity, so no comparison can read it as planar.
    """
    import numpy as np

    xyz = np.asarray(points if hasattr(points, "__len__") else list(points), dtype=float)
    if not np.isfinite(xyz).all():
        return math.inf
    if len(xyz) < 4:
        return 0.0
    centered = xyz - xyz.mean(axis=0)
    try:
        _, _, vt = np.linalg.svd(centered, full_matrices=False)
    except np.linalg.LinAlgError:
        return math.inf
    dev = float(np.max(np.abs(centered @ vt[-1])))
    return dev if math.isfinite(dev) else math.inf


def edge_connected_components(face_count: int, edge_faces: Iterable[Iterable[int]]) -> int:
    """Count face shells. A common vertex alone does not join two shells."""
    parent = list(range(face_count))

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    count = face_count
    for incident in edge_faces:
        indices = iter(incident)
        first = next(indices, None)
        if first is None:
            continue
        a = root(first)
        for i in indices:
            b = root(i)
            if a != b:
                parent[b] = a
                count -= 1
    return count


def v_add(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def v_sub(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def v_mul(a: Vec3, s: float) -> Vec3:
    return (a[0] * s, a[1] * s, a[2] * s)


def v_dot(a: Vec3, b: Vec3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def v_cross(a: Vec3, b: Vec3) -> Vec3:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def v_len(a: Vec3) -> float:
    return math.sqrt(v_dot(a, a))


def v_norm(a: Vec3) -> Vec3:
    length = v_len(a)
    return (a[0] / length, a[1] / length, a[2] / length) if length > 1e-12 else (0.0, 0.0, 0.0)


def _earclip_polygon_3d(verts: list[Vec3], face: list[int], normal: Vec3) -> list[tuple[int, int, int]]:
    """Ear-clip potentially concave 3D planar/nearly-planar polygon without foldovers."""
    n = len(face)
    if n < 3:
        return []
    if n == 3:
        return [(face[0], face[1], face[2])]

    # Build orthonormal 2D basis (u_ax, v_ax) perpendicular to Newell normal
    ax_ref = (1.0, 0.0, 0.0) if abs(normal[0]) < 0.85 else (0.0, 1.0, 0.0)
    u_ax = v_norm(v_cross(normal, ax_ref))
    v_ax = v_norm(v_cross(normal, u_ax))
    p0 = verts[face[0]]

    def _proj2(vi: int) -> tuple[float, float]:
        d = v_sub(verts[vi], p0)
        return (v_dot(d, u_ax), v_dot(d, v_ax))

    pts2 = [_proj2(vi) for vi in face]
    area2 = sum(pts2[i][0] * pts2[(i + 1) % n][1] - pts2[(i + 1) % n][0] * pts2[i][1] for i in range(n))
    sign = 1.0 if area2 >= 0.0 else -1.0

    def _cross2(a: tuple[float, float], b: tuple[float, float], c: tuple[float, float]) -> float:
        return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])

    def _pt_in_tri(p: tuple[float, float], a: tuple[float, float], b: tuple[float, float], c: tuple[float, float]) -> bool:
        c1 = sign * _cross2(a, b, p)
        c2 = sign * _cross2(b, c, p)
        c3 = sign * _cross2(c, a, p)
        return c1 >= -1e-9 and c2 >= -1e-9 and c3 >= -1e-9

    idx_ring = list(range(n))
    tris: list[tuple[int, int, int]] = []
    guard = n * n + 10
    cur = 0
    while len(idx_ring) > 3 and guard > 0:
        guard -= 1
        m = len(idx_ring)
        ear_found = False
        for offset in range(m):
            pos = (cur + offset) % m
            ip = idx_ring[(pos - 1) % m]
            ic = idx_ring[pos]
            inxt = idx_ring[(pos + 1) % m]
            a, b, c = pts2[ip], pts2[ic], pts2[inxt]
            c_val = sign * _cross2(a, b, c)
            if c_val <= 1e-10:
                continue
            blocked = False
            for k in idx_ring:
                if k in (ip, ic, inxt):
                    continue
                if _pt_in_tri(pts2[k], a, b, c):
                    blocked = True
                    break
            if not blocked:
                tris.append((face[ip], face[ic], face[inxt]))
                idx_ring.pop(pos)
                cur = pos % len(idx_ring)
                ear_found = True
                break
        if not ear_found:
            # Degenerate collinear ear: pop zero-area vertex cleanly rather than folding
            pos = cur % m
            ip = idx_ring[(pos - 1) % m]
            ic = idx_ring[pos]
            inxt = idx_ring[(pos + 1) % m]
            if abs(_cross2(pts2[ip], pts2[ic], pts2[inxt])) > 1e-10:
                tris.append((face[ip], face[ic], face[inxt]))
            idx_ring.pop(pos)
            cur = pos % len(idx_ring)

    if len(idx_ring) == 3:
        a, b, c = pts2[idx_ring[0]], pts2[idx_ring[1]], pts2[idx_ring[2]]
        if abs(_cross2(a, b, c)) > 1e-10:
            tris.append((face[idx_ring[0]], face[idx_ring[1]], face[idx_ring[2]]))
    return tris


@dataclass
class LiteMesh:
    """Lightweight quad/ngon/tri mesh representation with point, face tag, and material layers."""

    verts: list[Vec3]
    faces: list[list[int]]
    name: str = "mesh"
    face_tags: dict[int, str] = field(default_factory=dict)
    face_materials: dict[int, str] = field(default_factory=dict)
    point_tags: dict[int, str] = field(default_factory=dict)
    bevel_weights: dict[tuple[int, int], float] = field(default_factory=dict)

    def copy(self) -> "LiteMesh":
        return LiteMesh(
            verts=list(self.verts),
            faces=[list(f) for f in self.faces],
            name=self.name,
            face_tags=dict(self.face_tags),
            face_materials=dict(self.face_materials),
            point_tags=dict(self.point_tags),
            bevel_weights=dict(self.bevel_weights),
        )

    def bbox(self) -> tuple[Vec3, Vec3]:
        if not self.verts:
            return ((0.0, 0.0, 0.0), (0.0, 0.0, 0.0))
        xs = [v[0] for v in self.verts]
        ys = [v[1] for v in self.verts]
        zs = [v[2] for v in self.verts]
        return ((min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs)))

    def dimensions(self) -> Vec3:
        lo, hi = self.bbox()
        return (hi[0] - lo[0], hi[1] - lo[1], hi[2] - lo[2])

    def face_normal(self, f_idx: int) -> Vec3:
        face = self.faces[f_idx]
        if len(face) < 3:
            return (0.0, 0.0, 1.0)
        nx = ny = nz = 0.0
        n = len(face)
        for i in range(n):
            p0 = self.verts[face[i]]
            p1 = self.verts[face[(i + 1) % n]]
            nx += (p0[1] - p1[1]) * (p0[2] + p1[2])
            ny += (p0[2] - p1[2]) * (p0[0] + p1[0])
            nz += (p0[0] - p1[0]) * (p0[1] + p1[1])
        return v_norm((nx, ny, nz))

    def face_center(self, f_idx: int) -> Vec3:
        face = self.faces[f_idx]
        if not face:
            return (0.0, 0.0, 0.0)
        sx = sum(self.verts[i][0] for i in face)
        sy = sum(self.verts[i][1] for i in face)
        sz = sum(self.verts[i][2] for i in face)
        inv = 1.0 / len(face)
        return (sx * inv, sy * inv, sz * inv)

    def face_area(self, f_idx: int) -> float:
        face = self.faces[f_idx]
        if len(face) < 3:
            return 0.0
        p0 = self.verts[face[0]]
        total = (0.0, 0.0, 0.0)
        for i in range(1, len(face) - 1):
            e1 = v_sub(self.verts[face[i]], p0)
            e2 = v_sub(self.verts[face[i + 1]], p0)
            total = v_add(total, v_cross(e1, e2))
        return 0.5 * v_len(total)

    def _iter_face_tris(self):
        """Yield (source_face_id, triangles) for every face in order; k<3 faces yield nothing."""
        for f_idx, f in enumerate(self.faces):
            if len(f) == 3:
                yield f_idx, [(f[0], f[1], f[2])]
            elif len(f) > 3:
                yield f_idx, _earclip_polygon_3d(self.verts, f, self.face_normal(f_idx))

    def triangulate(self) -> list[tuple[int, int, int]]:
        tris: list[tuple[int, int, int]] = []
        for _f_idx, ft in self._iter_face_tris():
            tris.extend(ft)
        return tris

    def triangulate_with_source(self) -> tuple[list[tuple[int, int, int]], list[int]]:
        """Same triangles as `triangulate()` plus the native source face id of each actually emitted triangle."""
        tris: list[tuple[int, int, int]] = []
        src: list[int] = []
        for f_idx, ft in self._iter_face_tris():
            tris.extend(ft)
            src.extend([f_idx] * len(ft))
        return tris, src

    def signed_volume(self) -> float:
        vol6 = 0.0
        for i0, i1, i2 in self.triangulate():
            v0, v1, v2 = self.verts[i0], self.verts[i1], self.verts[i2]
            vol6 += v_dot(v0, v_cross(v1, v2))
        return vol6 / 6.0

    def surface_area(self) -> float:
        return sum(self.face_area(i) for i in range(len(self.faces)))

    def topology_counts(self) -> dict[str, Any]:
        undirected: dict[tuple[int, int], int] = defaultdict(int)
        directed: dict[tuple[int, int], int] = defaultdict(int)
        edge_faces: dict[tuple[int, int], list[int]] = defaultdict(list)
        vert_adj: dict[int, set[int]] = defaultdict(set)
        for f_idx, f in enumerate(self.faces):
            k = len(f)
            for i in range(k):
                a, b = f[i], f[(i + 1) % k]
                key = (a, b) if a < b else (b, a)
                undirected[key] += 1
                directed[(a, b)] += 1
                edge_faces[key].append(f_idx)
                vert_adj[a].add(b)
                vert_adj[b].add(a)

        open_edges = sum(1 for c in undirected.values() if c == 1)
        non_manifold = sum(1 for c in undirected.values() if c > 2)
        non_manifold += sum(1 for c in directed.values() if c > 1)

        comps = edge_connected_components(len(self.faces), edge_faces.values())

        deg_tris = 0
        for i0, i1, i2 in self.triangulate():
            if len({i0, i1, i2}) < 3:
                deg_tris += 1
                continue
            e1 = v_sub(self.verts[i1], self.verts[i0])
            e2 = v_sub(self.verts[i2], self.verts[i0])
            if 0.5 * v_len(v_cross(e1, e2)) < 1e-10:
                deg_tris += 1

        max_val = max((len(nbs) for nbs in vert_adj.values()), default=0)
        return {
            "open_edges": open_edges,
            "non_manifold_edges": non_manifold,
            "degenerate_tris": deg_tris,
            "components": comps,
            "max_valence": max_val,
        }


def merge_meshes(meshes: list[LiteMesh], name: str) -> LiteMesh:
    """Concatenate pieces, keeping face tags, face materials, point tags and bevel weights."""
    verts: list[Any] = []
    faces: list[list[int]] = []
    ftags: dict[int, str] = {}
    fmats: dict[int, str] = {}
    ptags: dict[int, str] = {}
    weights: dict[tuple[int, int], float] = {}
    for m in meshes:
        vb, fb = len(verts), len(faces)
        faces.extend([v + vb for v in f] for f in m.faces)
        ftags.update({fi + fb: t for fi, t in m.face_tags.items()})
        fmats.update({fi + fb: t for fi, t in m.face_materials.items()})
        ptags.update({vi + vb: t for vi, t in m.point_tags.items()})
        weights.update({(a + vb, b + vb): w for (a, b), w in m.bevel_weights.items()})
        verts += m.verts
    return LiteMesh(verts=verts, faces=faces, name=name, face_tags=ftags, face_materials=fmats,
                    point_tags=ptags, bevel_weights=weights)


def load_obj(path: Path) -> LiteMesh:
    verts: list[Vec3] = []
    faces: list[list[int]] = []
    face_tags: dict[int, str] = {}
    face_materials: dict[int, str] = {}
    point_tags: dict[int, str] = {}
    cur_tag = ""
    cur_mat = ""
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            if line.startswith("# tag:"):
                cur_tag = line.split(":", 1)[1].strip()
            elif line.startswith("# ptag "):
                bits = line.split()
                for tok in bits[3:]:
                    point_tags[int(tok) - 1] = bits[2]
            continue
        parts = line.split()
        head = parts[0]
        if head == "v" and len(parts) >= 4:
            verts.append((float(parts[1]), float(parts[2]), float(parts[3])))
        elif head == "g" and len(parts) >= 2:
            cur_tag = parts[1] if parts[1] != "default" else ""
        elif head == "usemtl" and len(parts) >= 2:
            cur_mat = parts[1] if parts[1] != "default" else ""
        elif head == "f" and len(parts) >= 4:
            idx_list: list[int] = []
            for tok in parts[1:]:
                vi = int(tok.split("/")[0])
                idx_list.append(vi - 1 if vi > 0 else len(verts) + vi)
            faces.append(idx_list)
            fidx = len(faces) - 1
            if cur_tag:
                face_tags[fidx] = cur_tag
            if cur_mat:
                face_materials[fidx] = cur_mat
    return LiteMesh(
        verts=verts,
        faces=faces,
        name=path.stem,
        face_tags=face_tags,
        face_materials=face_materials,
        point_tags=point_tags,
    )


def save_obj(mesh: LiteMesh, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [f"# editablemesh-skill OBJ ({mesh.name})", f"o {mesh.name}"]
    for vx, vy, vz in mesh.verts:
        lines.append(f"v {vx:.6f} {vy:.6f} {vz:.6f}")
    # point tags (e.g. design_crease ridge lines) as comments: invisible to other OBJ readers
    by_tag: dict[str, list[int]] = defaultdict(list)
    for vi, tag in sorted(mesh.point_tags.items()):
        if tag and " " not in tag:
            by_tag[tag].append(vi + 1)
    for tag, ids in sorted(by_tag.items()):
        for k in range(0, len(ids), 64):
            lines.append(f"# ptag {tag} " + " ".join(str(i) for i in ids[k : k + 64]))
    last_tag = None
    last_mat = ""
    for idx, f in enumerate(mesh.faces):
        tag = mesh.face_tags.get(idx, "")
        if tag != last_tag:
            lines.append(f"g {tag or 'default'}")
            last_tag = tag
        mat = mesh.face_materials.get(idx, "")
        if mat != last_mat:
            lines.append(f"usemtl {mat or 'default'}")
            last_mat = mat
        lines.append("f " + " ".join(str(v + 1) for v in f))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def calc_material_digest(mesh: LiteMesh) -> str:
    """Hash face_materials assignment independently of geometry."""
    import hashlib

    items = sorted((int(fi), str(mat)) for fi, mat in (mesh.face_materials or {}).items() if mat)
    payload = "|".join(f"{fi}:{mat}" for fi, mat in items).encode("utf-8")
    return "sha256:" + hashlib.sha256(payload).hexdigest()[:16]


def save_stl_binary(mesh: LiteMesh, path: Path) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    tris = mesh.triangulate()
    header = f"editablemesh-skill {mesh.name}".encode("ascii", errors="replace")[:80].ljust(80, b"\x00")
    buf = [header, struct.pack("<I", len(tris))]
    for i0, i1, i2 in tris:
        p0, p1, p2 = mesh.verts[i0], mesh.verts[i1], mesh.verts[i2]
        n = v_norm(v_cross(v_sub(p1, p0), v_sub(p2, p0)))
        buf.append(struct.pack("<12fH", *n, *p0, *p1, *p2, 0))
    path.write_bytes(b"".join(buf))
    return len(tris)


def load_stl(path: Path, weld_tol: float = 1e-6) -> LiteMesh:
    raw = path.read_bytes()
    tri_coords: list[tuple[Vec3, Vec3, Vec3]] = []
    is_binary = False
    if len(raw) >= 84:
        tri_count = struct.unpack("<I", raw[80:84])[0]
        if 84 + tri_count * 50 == len(raw):
            is_binary = True
            off = 84
            for _ in range(tri_count):
                vals = struct.unpack("<12fH", raw[off : off + 50])
                tri_coords.append(((vals[3], vals[4], vals[5]), (vals[6], vals[7], vals[8]), (vals[9], vals[10], vals[11])))
                off += 50
    if not is_binary:
        text = raw.decode("utf-8", errors="replace")
        cur: list[Vec3] = []
        for line in text.splitlines():
            s = line.strip()
            if s.startswith("vertex "):
                ps = s.split()
                cur.append((float(ps[1]), float(ps[2]), float(ps[3])))
                if len(cur) == 3:
                    tri_coords.append((cur[0], cur[1], cur[2]))
                    cur = []
    inv_tol = 1.0 / max(weld_tol, 1e-9)
    vmap: dict[tuple[int, int, int], int] = {}
    verts: list[Vec3] = []
    faces: list[list[int]] = []

    def _vid(pt: Vec3) -> int:
        key = (round(pt[0] * inv_tol), round(pt[1] * inv_tol), round(pt[2] * inv_tol))
        if key not in vmap:
            vmap[key] = len(verts)
            verts.append(pt)
        return vmap[key]

    for a, b, c in tri_coords:
        faces.append([_vid(a), _vid(b), _vid(c)])
    return LiteMesh(verts=verts, faces=faces, name=path.stem)


def bmesh_to_litemesh(bm: Any, name: str = "bmesh") -> LiteMesh:
    if not HAS_BLENDER:
        raise RuntimeError("bmesh_to_litemesh requires Blender")
    bm.verts.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    verts = [(float(v.co.x), float(v.co.y), float(v.co.z)) for v in bm.verts]
    v_idx = {v: i for i, v in enumerate(bm.verts)}
    faces = [[v_idx[v] for v in f.verts] for f in bm.faces]
    ftags: dict[int, str] = {}
    ptags: dict[int, str] = {}
    f_layer = bm.faces.layers.string.get("ai3d_tag")
    p_layer = bm.verts.layers.string.get("ai3d_tag")
    if f_layer is not None:
        for i, f in enumerate(bm.faces):
            val = bytes(f[f_layer]).decode("utf-8", errors="ignore").strip("\x00")
            if val:
                ftags[i] = val
    if p_layer is not None:
        for i, v in enumerate(bm.verts):
            val = bytes(v[p_layer]).decode("utf-8", errors="ignore").strip("\x00")
            if val:
                ptags[i] = val
    return LiteMesh(verts=verts, faces=faces, name=name, face_tags=ftags, point_tags=ptags)


def litemesh_to_bmesh(mesh: LiteMesh) -> Any:
    if not HAS_BLENDER:
        raise RuntimeError("litemesh_to_bmesh requires Blender")
    bm = _bmesh.new()
    # Create customdata layers BEFORE adding vertices/faces so BMesh reallocations do not invalidate BMVert/BMFace wrappers.
    p_layer = bm.verts.layers.string.new("ai3d_tag") if mesh.point_tags else None
    f_layer = bm.faces.layers.string.new("ai3d_tag") if mesh.face_tags else None
    bverts = [bm.verts.new(v) for v in mesh.verts]
    bm.verts.ensure_lookup_table()
    if p_layer is not None:
        for idx, tag in mesh.point_tags.items():
            if 0 <= idx < len(bverts):
                bverts[idx][p_layer] = tag.encode("utf-8")
    for f_idx, face in enumerate(mesh.faces):
        try:
            bf = bm.faces.new([bverts[i] for i in face])
            if f_layer is not None and f_idx in mesh.face_tags:
                bf[f_layer] = mesh.face_tags[f_idx].encode("utf-8")
        except ValueError:
            pass
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    bm.normal_update()
    return bm


def ray_tri_intersect(orig: Vec3, direction: Vec3, v0: Vec3, v1: Vec3, v2: Vec3, eps: float = 1e-8) -> float | None:
    """Moller-Trumbore ray-triangle intersection returning distance t > eps or None."""
    e1 = v_sub(v1, v0)
    e2 = v_sub(v2, v0)
    pvec = v_cross(direction, e2)
    det = v_dot(e1, pvec)
    if abs(det) < eps:
        return None
    inv_det = 1.0 / det
    tvec = v_sub(orig, v0)
    u = v_dot(tvec, pvec) * inv_det
    if u < -1e-6 or u > 1.0 + 1e-6:
        return None
    qvec = v_cross(tvec, e1)
    v = v_dot(direction, qvec) * inv_det
    if v < -1e-6 or u + v > 1.0 + 1e-6:
        return None
    t = v_dot(e2, qvec) * inv_det
    return t if t > 1e-5 else None


def point_tri_closest(p: Vec3, a: Vec3, b: Vec3, c: Vec3) -> tuple[float, Vec3]:
    """Return (distance, closest_point) from point p to triangle abc."""
    ab = v_sub(b, a)
    ac = v_sub(c, a)
    ap = v_sub(p, a)
    d1, d2 = v_dot(ab, ap), v_dot(ac, ap)
    if d1 <= 0.0 and d2 <= 0.0:
        return v_len(ap), a
    bp = v_sub(p, b)
    d3, d4 = v_dot(ab, bp), v_dot(ac, bp)
    if d3 >= 0.0 and d4 <= d3:
        return v_len(bp), b
    vc = d1 * d4 - d3 * d2
    if vc <= 0.0 and d1 >= 0.0 and d3 <= 0.0:
        v = d1 / max(d1 - d3, 1e-15)
        q = v_add(a, v_mul(ab, v))
        return v_len(v_sub(p, q)), q
    cp = v_sub(p, c)
    d5, d6 = v_dot(ab, cp), v_dot(ac, cp)
    if d6 >= 0.0 and d5 <= d6:
        return v_len(cp), c
    vb = d5 * d2 - d1 * d6
    if vb <= 0.0 and d2 >= 0.0 and d6 <= 0.0:
        w = d2 / max(d2 - d6, 1e-15)
        q = v_add(a, v_mul(ac, w))
        return v_len(v_sub(p, q)), q
    va = d3 * d6 - d5 * d4
    if va <= 0.0 and (d4 - d3) >= 0.0 and (d5 - d6) >= 0.0:
        w = (d4 - d3) / max((d4 - d3) + (d5 - d6), 1e-15)
        q = v_add(b, v_mul(v_sub(c, b), w))
        return v_len(v_sub(p, q)), q
    denom = 1.0 / max(va + vb + vc, 1e-15)
    v = vb * denom
    w = vc * denom
    q = v_add(a, v_add(v_mul(ab, v), v_mul(ac, w)))
    return v_len(v_sub(p, q)), q


def seg_pierces_tri_strict(
    p0: Vec3, p1: Vec3, v0: Vec3, v1: Vec3, v2: Vec3, margin: float = 1e-4
) -> bool:
    """Return True if segment (p0, p1) crosses through the strict interior of tri (v0,v1,v2)."""
    n_raw = v_cross(v_sub(v1, v0), v_sub(v2, v0))
    area2 = v_len(n_raw)
    if area2 < 1e-10:
        return False
    n = v_mul(n_raw, 1.0 / area2)
    d0 = v_dot(v_sub(p0, v0), n)
    d1 = v_dot(v_sub(p1, v0), n)
    # Must span strictly across the plane (flush contact d0=0 or d1=0 is NOT piercing)
    if (d0 >= -margin and d1 >= -margin) or (d0 <= margin and d1 <= margin):
        return False
    t = d0 / (d0 - d1)
    if t <= 1e-4 or t >= 1.0 - 1e-4:
        return False
    hit = v_add(p0, v_mul(v_sub(p1, p0), t))
    e0 = v_sub(v1, v0)
    e1 = v_sub(v2, v1)
    e2 = v_sub(v0, v2)
    c0 = v_dot(v_cross(e0, v_sub(hit, v0)), n)
    c1 = v_dot(v_cross(e1, v_sub(hit, v1)), n)
    c2 = v_dot(v_cross(e2, v_sub(hit, v2)), n)
    eps_edge = 1e-4 * math.sqrt(area2)
    return c0 > eps_edge and c1 > eps_edge and c2 > eps_edge


def tri_tri_pierce(a: tuple[Vec3, Vec3, Vec3], b: tuple[Vec3, Vec3, Vec3], margin: float = 1e-4) -> bool:
    """Exact triangle-triangle piercing test (catches face crossover even when vertices are outside)."""
    for i in range(3):
        if seg_pierces_tri_strict(a[i], a[(i + 1) % 3], b[0], b[1], b[2], margin=margin):
            return True
        if seg_pierces_tri_strict(b[i], b[(i + 1) % 3], a[0], a[1], a[2], margin=margin):
            return True
    return False


class TriGrid:
    """Uniform spatial hash over mesh triangles for fast overlap and distance queries."""

    def __init__(
        self,
        mesh: LiteMesh,
        cell_size: float | None = None,
        *,
        keep_sources: bool = False,
    ) -> None:
        self.verts = mesh.verts
        if keep_sources:
            self.tris, tri_sources = mesh.triangulate_with_source()
            self.tri_sources: list[int] | None = tri_sources
        else:
            self.tris = mesh.triangulate()
            self.tri_sources = None
        self.tri_boxes: list[tuple[Vec3, Vec3]] = []
        lo, hi = mesh.bbox()
        span = max(hi[0] - lo[0], hi[1] - lo[1], hi[2] - lo[2], 1.0)
        self.cell = cell_size if cell_size and cell_size > 1e-4 else max(span / 12.0, 0.5)
        self.grid: dict[tuple[int, int, int], list[int]] = defaultdict(list)
        inv = 1.0 / self.cell
        for ti, (i0, i1, i2) in enumerate(self.tris):
            p0, p1, p2 = self.verts[i0], self.verts[i1], self.verts[i2]
            bx0 = (min(p0[0], p1[0], p2[0]), min(p0[1], p1[1], p2[1]), min(p0[2], p1[2], p2[2]))
            bx1 = (max(p0[0], p1[0], p2[0]), max(p0[1], p1[1], p2[1]), max(p0[2], p1[2], p2[2]))
            self.tri_boxes.append((bx0, bx1))
            for cx in range(math.floor(bx0[0] * inv), math.floor(bx1[0] * inv) + 1):
                for cy in range(math.floor(bx0[1] * inv), math.floor(bx1[1] * inv) + 1):
                    for cz in range(math.floor(bx0[2] * inv), math.floor(bx1[2] * inv) + 1):
                        self.grid[(cx, cy, cz)].append(ti)

    def source_face(self, tri_index: int) -> int | None:
        """Return native source face index for a derived triangle, or None if unavailable or out of range."""
        if self.tri_sources is None or type(tri_index) is not int or not 0 <= tri_index < len(self.tri_sources):
            return None
        return self.tri_sources[tri_index]

    def query_bbox(self, b0: Vec3, b1: Vec3, pad: float = 0.0) -> list[int]:
        inv = 1.0 / self.cell
        hits: set[int] = set()
        for cx in range(math.floor((b0[0] - pad) * inv), math.floor((b1[0] + pad) * inv) + 1):
            for cy in range(math.floor((b0[1] - pad) * inv), math.floor((b1[1] + pad) * inv) + 1):
                for cz in range(math.floor((b0[2] - pad) * inv), math.floor((b1[2] + pad) * inv) + 1):
                    hits.update(self.grid.get((cx, cy, cz), ()))
        return sorted(hits)

    def nearest_point(self, p: Vec3, max_radius: float = 20.0) -> tuple[float, Vec3, int]:
        step = self.cell
        best_d = float("inf")
        best_pt: Vec3 = p
        best_ti = -1
        rad = step
        while rad <= max_radius:
            cands = self.query_bbox(p, p, pad=rad)
            if cands:
                for ti in cands:
                    i0, i1, i2 = self.tris[ti]
                    d, q = point_tri_closest(p, self.verts[i0], self.verts[i1], self.verts[i2])
                    if d < best_d:
                        best_d, best_pt, best_ti = d, q, ti
                if best_d <= rad:
                    return best_d, best_pt, best_ti
            rad *= 2.0
        for ti, (i0, i1, i2) in enumerate(self.tris):
            d, q = point_tri_closest(p, self.verts[i0], self.verts[i1], self.verts[i2])
            if d < best_d:
                best_d, best_pt, best_ti = d, q, ti
        return best_d, best_pt, best_ti

    def ray_hits(self, orig: Vec3, direction: Vec3) -> list[float]:
        # Coarse scan using ray-expanded bounding check across all triangles if small, else grid walk
        ts: list[float] = []
        for ti, (i0, i1, i2) in enumerate(self.tris):
            t = ray_tri_intersect(orig, direction, self.verts[i0], self.verts[i1], self.verts[i2])
            if t is not None:
                ts.append(t)
        ts.sort()
        return ts


def bbox_overlap(a0: Vec3, a1: Vec3, b0: Vec3, b1: Vec3, pad: float = 0.0) -> bool:
    return (
        a0[0] - pad <= b1[0]
        and a1[0] + pad >= b0[0]
        and a0[1] - pad <= b1[1]
        and a1[1] + pad >= b0[1]
        and a0[2] - pad <= b1[2]
        and a1[2] + pad >= b0[2]
    )


def count_self_intersections(mesh: LiteMesh, *, source_pairs: list[tuple[int, int]] | None = None) -> int:
    """Count piercing triangle pairs, optionally locating a bounded sample on native faces."""
    grid = TriGrid(mesh, keep_sources=source_pairs is not None)
    tris = grid.tris
    count = 0
    for ti in range(len(tris)):
        t_a = tris[ti]
        b0, b1 = grid.tri_boxes[ti]
        verts_a = (mesh.verts[t_a[0]], mesh.verts[t_a[1]], mesh.verts[t_a[2]])
        set_a = set(t_a)
        for tj in grid.query_bbox(b0, b1, pad=1e-4):
            if tj <= ti:
                continue
            t_b = tris[tj]
            if set_a & set(t_b):
                continue
            tb0, tb1 = grid.tri_boxes[tj]
            if not bbox_overlap(b0, b1, tb0, tb1, pad=1e-4):
                continue
            verts_b = (mesh.verts[t_b[0]], mesh.verts[t_b[1]], mesh.verts[t_b[2]])
            if tri_tri_pierce(verts_a, verts_b, margin=1e-4):
                count += 1
                if source_pairs is not None and len(source_pairs) < 12:
                    source_pairs.append((grid.source_face(ti), grid.source_face(tj)))
    return count
