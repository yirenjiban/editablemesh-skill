# SPDX-License-Identifier: MIT
"""Editable solid. Names are the durable interface, integer indices exist only during construction."""
from __future__ import annotations

from collections import Counter, defaultdict
from copy import deepcopy
import math
import re

from . import mesh_bindings as _mb
from .mesh_lite import EDITABLE_PLANAR_TOL_MM, PLANAR_EDITABLE_FACE, count_self_intersections

EPS = 1e-6  # mm, numeric coincidence only; never a design-angle threshold
PARAMS = {"controls", "anchors", "faces", "face_materials", "protected", "seams", "fillets", "axis_order"}


def _require(ok, message):
    if not ok:
        raise ValueError(f"E_EDIT_MESH: {message}")


def _name(key):
    _require(isinstance(key, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]*", key), f"invalid name {key!r}")
    return key


def _number(v):
    _require(type(v) in (int, float) and math.isfinite(v), f"expected finite number, got {v!r}")
    return float(v)


def _pair(edge):
    _require(isinstance(edge, list) and len(edge) == 2 and edge[0] != edge[1], "expected two distinct endpoints")
    return tuple(map(_name, edge))


def _edges(ring):
    return zip(ring, ring[1:] + ring[:1])


def positions(params):
    """Resolve shared axes and linear edge constraints, detecting missing or cyclic dependencies."""
    controls = params.get("controls", {})
    anchors = params.get("anchors")
    _require(isinstance(anchors, dict) and anchors and isinstance(controls, dict), "missing anchors or bad controls")
    for k, v in controls.items():
        _name(k)
        _number(v)
    resolved, visiting = {}, set()

    def scalar(v):
        if isinstance(v, str) and v.startswith("$"):
            _require(v[1:] in controls, f"unknown control {v}")
            v = controls[v[1:]]
        return _number(v)

    def point(k):
        _require(_name(k) in anchors, f"unknown anchor {k}")
        if k in resolved:
            return resolved[k]
        _require(k not in visiting, f"cyclic constraint at {k}")
        visiting.add(k)
        spec = anchors[k]
        if isinstance(spec, dict):
            _require(set(spec) == {"between", "t"}, f"invalid interpolation at {k}")
            a, b = _pair(spec["between"])
            t = scalar(spec["t"])
            _require(0 < t < 1, f"{k} must be inside the segment")
            xyz = tuple((1 - t) * u + t * v for u, v in zip(point(a), point(b)))
        else:
            _require(isinstance(spec, list) and len(spec) == 3, f"{k} needs XYZ")
            # A reflected coordinate may reuse the same control. No general expressions.
            xyz = tuple(-scalar(v[1:]) if isinstance(v, str) and v.startswith("-$") else scalar(v)
                        for v in spec)
        visiting.remove(k)
        resolved[k] = xyz
        return xyz

    return {k: point(k) for k in sorted(anchors)}


def _control_bindings(params):
    """Index source definitions that use each control, before surface expansion."""
    return _mb.control_paths(params)


def _check_axis_order(order, pts):
    """Enforce only explicitly declared order, on the final source anchors before fillets."""
    _require(isinstance(order, dict) and set(order) <= {"x", "y", "z"}, "axis_order needs x/y/z keys")
    for axis, pairs in order.items():
        _require(isinstance(pairs, list) and pairs, f"axis_order.{axis} needs pairs of anchors")
        i = "xyz".index(axis)
        for pair in pairs:
            a, b = _pair(pair)
            _require(a in pts and b in pts, f"axis_order.{axis} missing anchor in {a}, {b}")
            lo, hi = pts[a][i], pts[b][i]
            _require(lo < hi, f"axis_order.{axis} requires {a} < {b}, got {lo} and {hi}")


def _validate_surface(params, pts):
    from .geometry import _ring_self_intersects
    import numpy as np

    faces = params.get("faces")
    _require(isinstance(faces, dict) and faces, "missing named faces")
    _require(len(set(pts.values())) == len(pts), "coincident anchors")
    counts = Counter()
    # A vertex link must be a single cycle. Two shells touching only at a point are invalid.
    links = defaultdict(dict)
    for name, ring in faces.items():
        _name(name)
        _require(isinstance(ring, list) and len(ring) >= 3 and all(_name(k) in pts for k in ring),
                 f"invalid face {name}")
        _require(len(set(ring)) == len(ring), f"repeated anchor on {name}")
        xyz = np.array([pts[k] for k in ring])
        _require(not _ring_self_intersects(xyz), f"non-simple or degenerate face {name}")
        for i, (a, b) in enumerate(_edges(ring)):
            _require(math.dist(pts[a], pts[b]) > EPS, f"collapsed edge {a}-{b}")
            counts[a, b] += 1
            links[a][ring[i-1]] = b
    _require(set(links) == set(pts), "unused anchor")
    _require(all(n == counts[b, a] == 1 for (a, b), n in counts.items()), "open, duplicated or misoriented edge")
    for k, link in links.items():
        remaining = set(link)
        v = next(iter(remaining))
        while v in remaining:
            remaining.remove(v)
            v = link[v]
        _require(not remaining, f"non-manifold vertex {k}")
    seen, pending = set(), [next(iter(pts))]
    while pending:
        k = pending.pop()
        if k not in seen:
            seen.add(k)
            pending.extend(links[k])
    _require(len(seen) == len(pts), "expected a single connected solid")
    protected, seams = params.get("protected", []), params.get("seams", [])
    _require(isinstance(protected, list) and all(_name(k) in pts for k in protected), "unknown protected anchor")
    _require(isinstance(seams, list) and all(_pair(e) in counts for e in seams), "missing protected seam")
    mats = params.get("face_materials", {})
    _require(isinstance(mats, dict) and all(k in faces and isinstance(v, str) and v.strip()
                                          and len(v.splitlines()) == 1 and v == v.strip() for k, v in mats.items()),
             "invalid face material assignment")


def fillet_radius(params, corner):
    """Resolve a declared source radius, preserving its numeric type for replay."""
    item = params.get("fillets", {}).get(corner)
    if item is None:
        return None
    try:
        return _mb.resolve_fillet_radius(item["radius"], params.get("controls", {}))
    except ValueError as exc:
        raise ValueError(f"E_EDIT_MESH: {exc}") from exc


def surface(params):
    """Resolve the visible surface and arc point owners without baking either into the recipe."""
    fillets = params.get("fillets", {})
    _require(isinstance(fillets, dict), "fillets must be keyed by source vertex")
    if not fillets:
        return params, {}
    from .vertex_fillet import expand

    resolved = {}
    for key, item in fillets.items():
        _name(key)
        _require(isinstance(item, dict) and set(item) == {"along", "radius", "segments"},
                 f"invalid fillet at {key}")
        _pair(item["along"])
        resolved[key] = {**item, "radius": _number(fillet_radius(params, key))}
    return expand({**params, "fillets": resolved}, positions(params))


def make_mesh(params, name="editable_mesh"):
    from .geometry import constrained_patch_litemesh

    _require(isinstance(params, dict) and set(params) <= PARAMS, "unsupported editable_mesh parameters")
    if params.get("fillets"):
        # A disabled feature must always expose a valid, editable base.
        make_mesh({k: v for k, v in params.items() if k != "fillets"}, name)
    params, origins = surface(params)
    pts = positions(params)
    if "axis_order" in params:
        _check_axis_order(params["axis_order"], pts)
    _validate_surface(params, pts)
    faces = params["faces"]
    names = sorted(faces)
    mats = params.get("face_materials", {})
    mesh, meta = constrained_patch_litemesh(
        pts, [faces[k] for k in names], name=name, require_closed=True, planar_tol_mm=EDITABLE_PLANAR_TOL_MM,
        planar_purpose=PLANAR_EDITABLE_FACE,
        face_materials={i: mats[k] for i, k in enumerate(names) if k in mats},
        face_tags=dict(enumerate(names)),
    )
    _require(not count_self_intersections(mesh), "intersecting surfaces")
    if origins:
        meta["arc_sources"] = origins
    return mesh, meta


def _path(ring, a, b):
    i = ring.index(a)
    rotated = ring[i:] + ring[:i]
    return rotated[:rotated.index(b) + 1]


def _area_vector(pts, ring):
    from .geometry import _newell_normal
    import numpy as np

    return _newell_normal(np.array([pts[k] for k in ring]))


def _fit_depth(params, op):
    import numpy as np

    axis = op["axis"]
    _require(axis in ("x", "y", "z"), "expected x/y/z")
    depth_axis = "xyz".index(axis)
    projection = [i for i in range(3) if i != depth_axis]
    names = op["anchors"]
    _require(isinstance(names, list) and names, "fit_depth needs a nonempty anchor list")
    names = list(map(_name, names))
    _require(len(set(names)) == len(names), "duplicate fit_depth anchor")
    limit = _number(op["max_shift"])
    _require(limit >= 0, "fit_depth max_shift must be nonnegative")
    report = {"axis": axis, "shifts": dict.fromkeys(names, 0.0), "max_shift": limit}

    anchors = params["anchors"]
    protected = params.get("protected", [])
    before = positions(params)
    for name in names:
        _require(isinstance(anchors.get(name), list), f"unknown or derived anchor {name}")
        _require(name not in protected, f"protected anchor {name}")
        _require(type(anchors[name][depth_axis]) in (int, float), f"bound axis {axis} on {name}")

    columns = {name: i for i, name in enumerate(names)}
    matrices, targets, face_rows = [], [], []
    machine_eps = np.finfo(float).eps
    for face, ring in params["faces"].items():
        chosen = [(i, columns[k]) for i, k in enumerate(ring) if k in columns]
        if len(ring) < 4 or not chosen:
            continue
        points = np.array([before[k] for k in ring])
        projected = points[:, projection] - points[0, projection]
        span = np.max(np.abs(projected))
        if span:
            projected /= span
        affine = np.column_stack((np.ones(len(ring)), projected))
        basis, singular, _ = np.linalg.svd(affine)
        tol = machine_eps * max(affine.shape) * singular[0]
        if singular[-1] <= tol:
            # Collinear fixed projections already define a plane parallel to the fit axis.
            continue

        # A planar depth vector must be affine in the fixed projection coordinates.
        # Project onto the orthogonal complement to eliminate the plane coefficients.
        constraints = basis[:, 3:].T
        matrix = np.zeros((len(constraints), len(names)))
        for vertex, col in chosen:
            matrix[:, col] = constraints[:, vertex]
        matrices.append(matrix)
        face_rows.extend([face] * len(matrix))
        depths = points[:, depth_axis] - points[0, depth_axis]
        target = -constraints @ depths
        target[np.abs(target) <= tol * np.max(np.abs(depths))] = 0.0
        targets.append(target)

    if not matrices:
        return report
    matrix = np.vstack(matrices)
    target = np.concatenate(targets)
    if not np.any(target):
        return report
    shifts, _, _, _ = np.linalg.lstsq(matrix, target, rcond=None)
    roundoff = machine_eps * max(matrix.shape) * np.max(np.abs(shifts))
    shifts[np.abs(shifts) <= roundoff] = 0.0
    residual = np.abs(matrix @ shifts - target)
    failed = list(dict.fromkeys(face_rows[i] for i in np.flatnonzero(~(residual <= EDITABLE_PLANAR_TOL_MM))))
    _require(not failed, f"fit_depth cannot make incident faces planar along {axis}"
                         f" (showing {min(4, len(failed))} of {len(failed)} faces with residuals: "
                         f"{', '.join(map(str, failed[:4]))})")
    for name, shift in zip(names, shifts):
        value = before[name][depth_axis]
        fitted = float(value + shift)
        movement = max(abs(float(shift)), abs(fitted - value))
        _require(movement <= limit or math.isclose(movement, limit, rel_tol=1e-12),
                 f"fit_depth anchor {name} needs {movement:.12g} mm, exceeds max_shift {limit:.12g} mm")
        if fitted != value:
            anchors[name][depth_axis] = fitted
            report["shifts"][name] = fitted - value

    after = positions(params)
    for name, spec in anchors.items():
        if isinstance(spec, dict):
            _require(after[name] == before[name], f"fit_depth would move derived anchor {name}")
    return report


def _edit(params, op):
    actions = {"set": {"name", "value"}, "axis": {"name", "axis", "value"},
               "split_edge": {"name", "edge", "t"}, "dissolve": {"name"},
               "split_face": {"face", "edge", "name"}, "merge": {"keep", "remove"},
               "fit_depth": {"axis", "anchors", "max_shift"},
               "fillet": {"name", "along", "radius", "segments"}, "unfillet": {"name"}}
    _require(isinstance(op, dict) and op.get("op") in actions, "unknown operation")
    kind = op["op"]
    _require(set(op) == actions[kind] | {"op"}, f"invalid fields for {kind}")
    anchors, faces = params["anchors"], params["faces"]
    mats = params.get("face_materials", {})
    protected = params.get("protected", [])
    seams = {frozenset(e) for e in params.get("seams", [])}
    name = _name(op["name"]) if "name" in op else None
    if kind == "fillet":
        _require(name in anchors, f"missing source corner {name}")
        params.setdefault("fillets", {})[name] = {
            "along": deepcopy(op["along"]), "radius": op["radius"], "segments": op["segments"]}
    elif kind == "unfillet":
        _require(name in params.get("fillets", {}), f"no fillet at {name}")
        del params["fillets"][name]
        if not params["fillets"]:
            del params["fillets"]
    elif kind == "set":
        _require(name in params.get("controls", {}), f"unknown control {name}")
        params["controls"][name] = _number(op["value"])
    elif kind == "axis":
        _require(isinstance(anchors.get(name), list), f"unknown or derived anchor {name}")
        _require(op["axis"] in ("x", "y", "z"), "expected x/y/z")
        anchors[name]["xyz".index(op["axis"])] = op["value"]
    elif kind == "split_edge":
        a, b = _pair(op["edge"])
        _require(name not in anchors and frozenset((a, b)) not in seams, "existing anchor or protected seam")
        hits = 0
        for ring in faces.values():
            for i, (u, v) in enumerate(_edges(ring)):
                if {a, b} == {u, v}:
                    ring.insert(i + 1, name)
                    hits += 1
                    break
        _require(hits == 2, f"expected a shared edge {a}-{b}")
        anchors[name] = {"between": [a, b], "t": op["t"]}
    elif kind == "dissolve":
        import numpy as np

        _require(name in anchors and name not in protected and not any(name in e for e in seams),
                 f"missing or protected anchor {name}")
        incident = [ring for ring in faces.values() if name in ring]
        nbr = {b for ring in incident for a, b in _edges(ring) if a == name}
        _require(len(incident) == len(nbr) == 2 and all(len(r) > 3 for r in incident),
                 f"{name} is not a degree-two station")
        pts = positions(params)
        a, b = (np.array(pts[k]) for k in nbr)
        v = np.array(pts[name]) - a
        t = float(v @ (b-a) / ((b-a) @ (b-a)))
        _require(0 < t < 1 and np.linalg.norm(v - t*(b-a)) <= EPS, f"{name} is a turn")
        for ring in incident:
            ring.remove(name)
        del anchors[name]
    elif kind == "split_face":
        a, b = _pair(op["edge"])
        face = _name(op["face"])
        ring = faces.get(face, [])
        _require(name not in faces and a in ring and b in ring, "unknown face/endpoints or name collision")
        first, second = _path(ring, a, b), _path(ring, b, a)
        pts = positions(params)
        normal = _area_vector(pts, ring)
        _require(all(len(r) >= 3 and _area_vector(pts, r) @ normal > 0 for r in (first, second)),
                 "invalid face diagonal")
        faces[face], faces[name] = first, second
        if face in mats:
            mats[name] = mats[face]
    elif kind == "merge":
        keep, remove = _name(op["keep"]), _name(op["remove"])
        _require(keep in faces and remove in faces and keep != remove, "expected two existing faces")
        _require(mats.get(keep) == mats.get(remove), "material boundary")
        left, right = faces[keep], faces[remove]
        shared = [(a, b) for a, b in _edges(left) if (b, a) in _edges(right)]
        _require(len(shared) == 1 and len(set(left) & set(right)) == 2, "need exactly one common edge")
        a, b = shared[0]
        _require(frozenset((a, b)) not in seams, "protected seam")
        pts = positions(params)
        _require(_area_vector(pts, left) @ _area_vector(pts, right) > 0, "incompatible face normals")
        faces[keep] = _path(left, b, a) + _path(right, a, b)[1:-1]
        del faces[remove]
        mats.pop(remove, None)
    elif kind == "fit_depth":
        return _fit_depth(params, op)


def prepare_edit(params, operations):
    """Apply a batch on a copy. Intermediate coordinate edits can be non-planar."""
    _require(isinstance(operations, list) and operations, "need a nonempty list of operations")
    before = positions(params)
    before_bindings = _mb.index_bindings(params)
    updated = deepcopy(params)
    allowed_unbinds = set()
    depth_fits = []
    for i, op in enumerate(operations, 1):
        try:
            if isinstance(op, dict) and op.get("op") == "allow_unbind":
                _require(set(op) == {"op", "name"}, "invalid fields for allow_unbind")
                name = _name(op["name"])
                _require(name in params.get("controls", {}), f"unknown control ${name}")
                _require(name not in allowed_unbinds, f"duplicate allow_unbind for ${name}")
                allowed_unbinds.add(name)
                continue
            fit = _edit(updated, op)
            if fit is not None:
                depth_fits.append(fit)
        except (ValueError, KeyError, TypeError, ZeroDivisionError) as exc:
            raise ValueError(f"operation {i}: {exc}") from exc
    after = positions(updated)
    after_bindings = _mb.index_bindings(updated)
    lost = _mb.diff_bindings(before_bindings, after_bindings)["lost_controls"]
    unexpected = lost.keys() - allowed_unbinds
    if unexpected:
        details = ", ".join(f"${name} ({', '.join(sorted(ref.path for ref in lost[name]))})"
                            for name in sorted(unexpected))
        _require(False, f"lost binding for {details} with no source bindings remaining. "
                        "Use allow_unbind to authorize each intentional loss")
    unused_permissions = allowed_unbinds - lost.keys()
    _require(not unused_permissions, "allow_unbind requires loss of the last source binding for "
             + ", ".join(f"${name}" for name in sorted(unused_permissions)))
    for op in operations:
        if op["op"] == "set":
            _require(op["name"] in after_bindings.by_control, f"unused control ${op['name']}")
    for k in params.get("protected", []):
        _require(k in after and math.dist(before[k], after[k]) <= EPS, f"protected anchor moved: {k}")
    mesh, meta = make_mesh(updated)
    if depth_fits:
        meta["depth_fits"] = depth_fits
    return updated, mesh, meta


def edit(params, operations):
    updated, _, meta = prepare_edit(params, operations)
    return updated, meta["native_counts"]


def depth_restore_ops(params, operations):
    """Replay a coordinate-only proposal and verify a lossless return to its source bindings."""
    _require(all(op["op"] in ("set", "axis", "fit_depth") for op in operations),
             "depth suggestions may only edit controls and coordinates")
    updated, _ = edit(params, operations)
    _require(updated != params, "depth suggestion has no effect")
    restore = [{"op": "set", "name": name, "value": value}
               for name, value in params.get("controls", {}).items()
               if value != updated["controls"][name]]
    for name, point in params["anchors"].items():
        if isinstance(point, list):
            restore.extend({"op": "axis", "name": name, "axis": axis, "value": value}
                           for axis, value, current in zip("xyz", point, updated["anchors"][name])
                           if value != current)
    _require(edit(updated, restore)[0] == params, "depth suggestion could not restore its source")
    return restore
