# SPDX-License-Identifier: MIT
"""Local 3D vertex fillets for editable_mesh sources.

`expand(params, points)` turns a buildable, unfilleted source plus a `fillets` mapping into a flat,
independently buildable surface copy. Each filleted vertex V with feature edges V-A and V-B becomes a
circular arc of the requested radius, lying in the real 3D plane (A, V, B) and tangent to both edges.
The arc end points sit exactly on the source edges, so the two faces holding those edges keep their
planes. A face holding A, V and B together (a large end face) receives the whole arc. Interior
neighbours of V on either side are joined to the arc with triangle fans. Nothing is projected to 2D.

Arc points are named `V__arc00` .. `V__arcNN`; fan triangles `V__fan_<neighbour>_<index>`. The source
vertex itself is not kept. Pure Python, no mesh build: the caller builds and checks the result.
"""
from __future__ import annotations

from copy import deepcopy
import math
import re

from .editable_mesh import EPS

_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]*")
_UNSET = object()


def _require(ok, message):
    if not ok:
        raise ValueError(f"E_FILLET: {message}")


def _sub(a, b): return (a[0] - b[0], a[1] - b[1], a[2] - b[2])
def _add(a, b): return (a[0] + b[0], a[1] + b[1], a[2] + b[2])
def _mul(a, s): return (a[0] * s, a[1] * s, a[2] * s)
def _dot(a, b): return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
def _cross(a, b): return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])
def _norm(a): return math.sqrt(_dot(a, a))


def _unit(a, what):
    n = _norm(a)
    _require(n > EPS, f"degenerate direction at {what}")
    return _mul(a, 1.0 / n)


def _area_vector(pts):
    """Newell area vector of a polygon (twice the signed area along its normal)."""
    n = [0.0, 0.0, 0.0]
    for i, a in enumerate(pts):
        b = pts[(i + 1) % len(pts)]
        n[0] += (a[1] - b[1]) * (a[2] + b[2])
        n[1] += (a[2] - b[2]) * (a[0] + b[0])
        n[2] += (a[0] - b[0]) * (a[1] + b[1])
    return tuple(n)


def _plane_dev(pts):
    n = _area_vector(pts)
    if _norm(n) <= EPS * EPS:
        return math.inf
    n = _mul(n, 1.0 / _norm(n))
    c = _mul(tuple(map(sum, zip(*pts))), 1.0 / len(pts))
    return max(abs(_dot(_sub(p, c), n)) for p in pts)


def _edges(ring):
    return zip(ring, ring[1:] + ring[:1])


def arc(V, A, B, radius, segments):
    """Arc of `radius` tangent to rays V->A and V->B in their plane: points, centre, tangent length, angles."""
    u, w = _unit(_sub(A, V), "edge to A"), _unit(_sub(B, V), "edge to B")
    theta = math.acos(max(-1.0, min(1.0, _dot(u, w))))
    _require(theta < math.pi - 1e-6, "edges are collinear at the vertex, there is no corner to round")
    _require(theta > 1e-6, "edges fold back onto each other")
    d = radius / math.tan(theta / 2.0)
    centre = _add(V, _mul(_unit(_add(u, w), "bisector"), radius / math.sin(theta / 2.0)))
    ta, tb = _add(V, _mul(u, d)), _add(V, _mul(w, d))
    e1 = _mul(_sub(ta, centre), 1.0 / radius)
    rb = _sub(tb, centre)
    e2 = _unit(_sub(rb, _mul(e1, _dot(rb, e1))), "arc plane")
    sweep = math.pi - theta
    _require(2 * radius * math.sin(sweep / (2 * segments)) > EPS,
             f"arc is too short for {segments} segments")
    pts = [_add(centre, _add(_mul(e1, radius * math.cos(sweep * i / segments)),
                             _mul(e2, radius * math.sin(sweep * i / segments)))) for i in range(segments + 1)]
    pts[0], pts[-1] = ta, tb  # exact points on the source edges
    return {"points": pts, "centre": centre, "tangent_length": d, "interior_deg": math.degrees(theta),
            "sweep_deg": math.degrees(sweep)}


def _fans(faces, V, A, B):
    """The faces around V as two ordered chains, from the face on edge V-A to the face on edge V-B and back."""
    around = {}
    for tag, ring in faces.items():
        if V in ring:
            i = ring.index(V)
            r = ring[i:] + ring[:i]          # [V, next, ..., prev]
            around[tag] = r
    by_prev = {}
    for tag, r in around.items():
        _require(r[-1] not in by_prev, f"vertex {V} is not manifold")
        by_prev[r[-1]] = tag
    chains = []
    for start, stop in ((A, B), (B, A)):
        _require(start in by_prev, f"{V}-{start} is not an edge of {V}")
        chain = [by_prev[start]]
        while around[chain[-1]][1] != stop:
            nxt = around[chain[-1]][1]
            _require(nxt in by_prev and by_prev[nxt] not in chain and nxt != start,
                     f"faces around {V} do not run from {start} to {stop}")
            chain.append(by_prev[nxt])
        chains.append((start, chain))
    _require(sum(len(c) for _, c in chains) == len(around),
             f"edges {V}-{A} and {V}-{B} must split the faces around {V} into two fans")
    return around, chains


def _check_item(params, points, V, item, fillet_keys):
    anchors, faces = params["anchors"], params["faces"]
    _require(isinstance(V, str) and _NAME.fullmatch(V), f"invalid fillet vertex name {V!r}")
    _require(V in anchors and V in points, f"unknown fillet vertex {V}")
    _require(isinstance(item, dict) and set(item) == {"along", "radius", "segments"},
             f"fillet {V} needs exactly along, radius and segments")
    along = item["along"]
    _require(isinstance(along, (list, tuple)) and len(along) == 2 and along[0] != along[1]
             and all(isinstance(x, str) and x in anchors for x in along),
             f"fillet {V} needs two distinct existing neighbours in along")
    _require(V not in along, f"fillet {V} lists itself in along")
    r, n = item["radius"], item["segments"]
    _require(type(r) in (int, float) and math.isfinite(r) and r > 0, f"fillet {V} radius must be a positive number")
    _require(type(n) is int and n >= 1, f"fillet {V} segments must be a positive integer")
    _require(V not in params.get("protected", []), f"{V} is protected")
    _require(not any(V in seam for seam in params.get("seams", [])), f"{V} lies on a protected seam")
    edges = {frozenset(e) for ring in faces.values() for e in _edges(ring)}
    for X in along:
        _require(frozenset((V, X)) in edges, f"{V}-{X} is not an edge")
    for other in fillet_keys:
        _require(other == V or frozenset((V, other)) not in edges,
                 f"adjacent fillets {V} and {other} share an edge, which is not supported")
    return tuple(along), float(r), n


def expand(params, points):
    """Return (surface, origins): a flat buildable copy without `fillets` and {arc point: source vertex}."""
    _require(isinstance(params, dict), "params must be a mapping")
    fillets = params.get("fillets", {})
    _require(isinstance(fillets, dict), "fillets must be keyed by source vertex")
    anchors, faces = params.get("anchors"), params.get("faces")
    _require(isinstance(anchors, dict) and isinstance(faces, dict) and faces, "missing anchors or faces")
    _require(isinstance(points, dict) and set(anchors) <= set(points), "points must resolve every anchor")
    mats_in = params.get("face_materials", {}) or {}
    _require(isinstance(mats_in, dict), "face_materials must be a mapping")

    plan = {V: _check_item(params, points, V, item, fillets) for V, item in fillets.items()}
    pts = {k: tuple(float(c) for c in points[k]) for k in anchors}
    rings = {tag: list(ring) for tag, ring in faces.items()}
    mats = dict(mats_in)
    new_points, origins, used_tags = {}, {}, set(rings)

    # Reordering YAML keys must not change the starting loop of a shared end face.
    for V, ((A, B), radius, n) in sorted(plan.items()):
        g = arc(pts[V], pts[A], pts[B], radius, n)
        for X in (A, B):
            length = math.dist(pts[V], pts[X])
            _require(g["tangent_length"] < length - EPS,
                     f"radius {radius:g} at {V} needs tangent length {g['tangent_length']:.6g} "
                     f"on edge {V}-{X} of length {length:.6g}")
        names = [f"{V}__arc{i:02d}" for i in range(n + 1)]
        for k, p in zip(names, g["points"]):
            _require(k not in anchors and k not in origins, f"arc point name {k} already exists")
            new_points[k] = p
            origins[k] = V
        for a, b in zip(g["points"], g["points"][1:]):
            _require(math.dist(a, b) > EPS, f"arc at {V} is too short for {n} segments")
        coord = {**pts, **new_points}
        around, chains = _fans(rings, V, A, B)
        before = {t: _area_vector([coord[k] for k in rings[t]]) for t in around}
        rewritten, added = {}, {}
        for start, chain in chains:
            order = list(range(n + 1)) if start == A else list(range(n, -1, -1))
            if len(chain) == 1:
                # one face holds start, V and stop: the arc lies in that face's plane
                r = around[chain[0]]
                rewritten[chain[0]] = [names[i] for i in order] + r[1:]
                continue
            m = len(chain) - 1
            slot = [order[round(k * n / m)] for k in range(m + 1)]
            for k, tag in enumerate(chain):
                rewritten[tag] = [names[slot[k]]] + around[tag][1:]
            for k in range(m):
                X = around[chain[k]][1]
                i0, i1 = slot[k], slot[k + 1]
                if i0 == i1:
                    continue
                m0, m1 = mats.get(chain[k], _UNSET), mats.get(chain[k + 1], _UNSET)
                _require(m0 == m1, f"fan at {V}-{X} joins faces {chain[k]} and {chain[k + 1]} "
                                   f"with different materials")
                step = 1 if i1 > i0 else -1
                for j in range(i0, i1, step):
                    tag = f"{V}__fan_{X}_{min(j, j + step):02d}"
                    _require(tag not in used_tags and tag not in added, f"face name {tag} already exists")
                    added[tag] = ([X, names[j], names[j + step]], m0, (chain[k], chain[k + 1]))
        for tag, ring in rewritten.items():
            P = [coord[k] for k in ring]
            _require(_plane_dev(P) <= EPS, f"face {tag} would no longer be planar after rounding {V}")
            _require(_dot(_area_vector(P), before[tag]) > 0, f"face {tag} would flip after rounding {V}")
            rings[tag] = ring
        for tag, (ring, mat, (f0, f1)) in added.items():
            nrm = _area_vector([coord[k] for k in ring])
            _require(_norm(nrm) > EPS * EPS, f"fan triangle {tag} is degenerate")
            mean = _add(_unit(before[f0], f0), _unit(before[f1], f1))
            _require(_dot(nrm, mean) > 0, f"fan triangle {tag} would flip")
            rings[tag] = ring
            used_tags.add(tag)
            if mat is not _UNSET:
                mats[tag] = mat
        del pts[V]
        pts.update(new_points)
        new_points = {}

    surface = {k: deepcopy(v) for k, v in params.items() if k not in ("fillets", "controls", "anchors", "faces",
                                                                     "face_materials", "axis_order")}
    surface["anchors"] = {k: [p[0], p[1], p[2]] for k, p in sorted(pts.items())}
    surface["faces"] = rings
    if mats or "face_materials" in params:
        surface["face_materials"] = mats
    return surface, origins
