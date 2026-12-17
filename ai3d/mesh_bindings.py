# SPDX-License-Identifier: MIT
"""Pure-Python read-only control binding reader for editable_mesh recipe parameters.

No Blender, CLI, QA, numpy, or recipe-registry dependencies. Never mutates inputs.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import math
import re


_CONTROL_NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]*")


@dataclass(frozen=True)
class BindingRef:
    control: str
    path: str
    target_kind: str  # "anchor_axis" | "interpolation_t" | "fillet_radius"
    target: str
    axis: str | None
    sign: int  # 1 or -1
    raw: str

    @property
    def link_key(self) -> tuple[str, str]:
        if self.target_kind == "anchor_axis":
            assert self.axis is not None
            return (self.target, f"-{self.axis}" if self.sign < 0 else self.axis)
        if self.target_kind == "interpolation_t":
            return (self.target, "t")
        if self.target_kind == "fillet_radius":
            return (self.target, "radius")
        raise ValueError(f"unknown target_kind: {self.target_kind!r}")


@dataclass(frozen=True)
class InterpolationDep:
    anchor: str
    parents: tuple[str, ...]
    t_binding: BindingRef | None


@dataclass(frozen=True)
class FilletDep:
    corner: str
    along: tuple[str, ...]
    radius_binding: BindingRef | None


@dataclass(frozen=True)
class BindingIndex:
    declared_controls: tuple[str, ...]
    bindings: tuple[BindingRef, ...]
    by_control: dict[str, tuple[BindingRef, ...]]
    by_path: dict[str, BindingRef]
    by_anchor: dict[str, tuple[BindingRef, ...]]
    by_fillet: dict[str, tuple[BindingRef, ...]]
    unused_controls: tuple[str, ...]
    unknown_references: tuple[BindingRef, ...]
    interpolations: dict[str, InterpolationDep]
    fillets: dict[str, FilletDep]


def parse_control_ref(value, *, allow_negated: bool = False) -> tuple[str, int] | None:
    """Parse a `$control` (or `-$control` when allowed) reference without supporting expressions."""
    if not isinstance(value, str):
        return None
    if allow_negated and value.startswith("-$"):
        name = value[2:]
        sign = -1
    elif value.startswith("$"):
        name = value[1:]
        sign = 1
    else:
        return None
    if not _CONTROL_NAME_RE.fullmatch(name):
        return None
    return name, sign


def resolve_fillet_radius(value, controls):
    """Resolve an unsigned radius reference without changing a literal's numeric type."""
    ref = parse_control_ref(value)
    if ref is not None:
        if not isinstance(controls, dict) or ref[0] not in controls:
            raise ValueError(f"unknown radius control {value}")
        value = controls[ref[0]]
    try:
        valid = type(value) in (int, float) and math.isfinite(value) and value > 0
    except OverflowError:
        valid = False
    if not valid:
        raise ValueError("fillet radius must resolve to a positive finite number")
    return value


def index_bindings(params: dict) -> BindingIndex:
    """Scan editable_mesh params once. Treat the returned lookup tables as read-only."""
    if not isinstance(params, dict):
        raise TypeError("params must be a mapping")
    raw_controls = params.get("controls", {})
    controls = raw_controls if isinstance(raw_controls, dict) else {}
    raw_anchors = params.get("anchors", {})
    anchors = raw_anchors if isinstance(raw_anchors, dict) else {}
    raw_fillets = params.get("fillets", {})
    fillets_in = raw_fillets if isinstance(raw_fillets, dict) else {}

    bindings: list[BindingRef] = []
    unknown: list[BindingRef] = []
    by_control_mut: dict[str, list[BindingRef]] = defaultdict(list)
    by_path: dict[str, BindingRef] = {}
    by_anchor_mut: dict[str, list[BindingRef]] = defaultdict(list)
    by_fillet_mut: dict[str, list[BindingRef]] = defaultdict(list)
    interpolations: dict[str, InterpolationDep] = {}
    fillets_out: dict[str, FilletDep] = {}

    def record(value, *, path: str, target_kind: str, target: str,
               axis: str | None = None, allow_negated: bool = False) -> BindingRef | None:
        parsed = parse_control_ref(value, allow_negated=allow_negated)
        if parsed is None:
            return None
        name, sign = parsed
        ref = BindingRef(
            control=name,
            path=path,
            target_kind=target_kind,
            target=target,
            axis=axis,
            sign=sign,
            raw=value,
        )
        if name not in controls:
            unknown.append(ref)
            return None
        bindings.append(ref)
        by_control_mut[name].append(ref)
        by_path[path] = ref
        if target_kind in ("anchor_axis", "interpolation_t"):
            by_anchor_mut[target].append(ref)
        elif target_kind == "fillet_radius":
            by_fillet_mut[target].append(ref)
        return ref

    for name, anchor in anchors.items():
        if isinstance(anchor, dict):
            t_ref = record(
                anchor.get("t"),
                path=f"anchors.{name}.t",
                target_kind="interpolation_t",
                target=name,
                allow_negated=False,
            )
            between = anchor.get("between")
            parents = tuple(between) if isinstance(between, (list, tuple)) else ()
            interpolations[name] = InterpolationDep(anchor=name, parents=parents, t_binding=t_ref)
        elif isinstance(anchor, (list, tuple)):
            for axis, val in zip("xyz", anchor):
                record(
                    val,
                    path=f"anchors.{name}.{axis}",
                    target_kind="anchor_axis",
                    target=name,
                    axis=axis,
                    allow_negated=True,
                )

    for name, fillet in fillets_in.items():
        if isinstance(fillet, dict):
            r_ref = record(
                fillet.get("radius"),
                path=f"fillets.{name}.radius",
                target_kind="fillet_radius",
                target=name,
                allow_negated=False,
            )
            along = fillet.get("along")
            along_tuple = tuple(along) if isinstance(along, (list, tuple)) else ()
            fillets_out[name] = FilletDep(corner=name, along=along_tuple, radius_binding=r_ref)

    declared = tuple(sorted(controls))
    unused = tuple(name for name in declared if name not in by_control_mut)
    return BindingIndex(
        declared_controls=declared,
        bindings=tuple(bindings),
        by_control={k: tuple(v) for k, v in by_control_mut.items()},
        by_path=by_path,
        by_anchor={k: tuple(v) for k, v in by_anchor_mut.items()},
        by_fillet={k: tuple(v) for k, v in by_fillet_mut.items()},
        unused_controls=unused,
        unknown_references=tuple(unknown),
        interpolations=interpolations,
        fillets=fillets_out,
    )


def _as_index(index_or_params: BindingIndex | dict) -> BindingIndex:
    if isinstance(index_or_params, BindingIndex):
        return index_or_params
    return index_bindings(index_or_params)


def control_paths(index_or_params: BindingIndex | dict) -> defaultdict[str, list[str]]:
    """Map each bound control to its source paths, matching editable_mesh._control_bindings."""
    idx = _as_index(index_or_params)
    result: defaultdict[str, list[str]] = defaultdict(list)
    for name, refs in idx.by_control.items():
        result[name] = [ref.path for ref in refs]
    return result


def link_bindings(index_or_params: BindingIndex | dict, control: str) -> set[tuple[str, str]]:
    """Return polarity-preserving (target, slot) bindings, as used by linked edits."""
    idx = _as_index(index_or_params)
    return {ref.link_key for ref in idx.by_control.get(control, ())}


def controls_for(index_or_params: BindingIndex | dict, anchors=(), fillets=()) -> set[str]:
    """Return controls directly referenced by the given anchors and fillets."""
    idx = _as_index(index_or_params)
    refs: set[str] = set()
    for name in anchors:
        for ref in idx.by_anchor.get(name, ()):
            refs.add(ref.control)
    for name in fillets:
        for ref in idx.by_fillet.get(name, ()):
            refs.add(ref.control)
    return refs


def iter_ancestors(index_or_params: BindingIndex | dict, anchors):
    """Yield once in selection traversal order, including transitive interpolation parents."""
    idx = _as_index(index_or_params)
    seen = set()
    pending = sorted(anchors)
    while pending:
        name = pending.pop()
        if name in seen:
            continue
        seen.add(name)
        yield name
        dep = idx.interpolations.get(name)
        if dep is not None:
            pending.extend(dep.parents)


def ancestors_of(index_or_params: BindingIndex | dict, anchors) -> set[str]:
    """Return anchors union all transitive interpolation parents (cycle-safe)."""
    return set(iter_ancestors(index_or_params, anchors))


def affected_by(index_or_params: BindingIndex | dict, control: str) -> dict:
    """Return direct bindings, derived interpolation anchors, and affected fillets for a control."""
    idx = _as_index(index_or_params)
    direct = idx.by_control.get(control, ())
    direct_anchors = {ref.target for ref in direct if ref.target_kind in ("anchor_axis", "interpolation_t")}
    direct_fillets = {ref.target for ref in direct if ref.target_kind == "fillet_radius"}

    children_by_parent: dict[str, list[str]] = defaultdict(list)
    for anchor, dep in idx.interpolations.items():
        for parent in dep.parents:
            children_by_parent[parent].append(anchor)

    all_anchors = set(direct_anchors)
    pending = list(direct_anchors)
    while pending:
        curr = pending.pop()
        for child in children_by_parent.get(curr, ()):
            if child not in all_anchors:
                all_anchors.add(child)
                pending.append(child)
    derived_anchors = all_anchors - direct_anchors

    affected_fillets = set(direct_fillets)
    for corner, dep in idx.fillets.items():
        if corner in all_anchors or all_anchors.intersection(dep.along):
            affected_fillets.add(corner)

    return {
        "control": control,
        "direct_bindings": direct,
        "direct_anchors": tuple(sorted(direct_anchors)),
        "derived_anchors": tuple(sorted(derived_anchors)),
        "direct_fillets": tuple(sorted(direct_fillets)),
        "affected_fillets": tuple(sorted(affected_fillets)),
    }


def diff_bindings(before: BindingIndex | dict, after: BindingIndex | dict) -> dict:
    """Compare two BindingIndex/params snapshots, preserving source paths and polarity."""
    old = _as_index(before)
    new = _as_index(after)

    added: list[BindingRef] = []
    removed: list[BindingRef] = []
    rebound: list[tuple[BindingRef, BindingRef]] = []
    polarity_changed: list[tuple[BindingRef, BindingRef]] = []

    for path in sorted(old.by_path.keys() | new.by_path.keys()):
        a = old.by_path.get(path)
        b = new.by_path.get(path)
        if a is None and b is not None:
            added.append(b)
        elif a is not None and b is None:
            removed.append(a)
        elif a is not None and b is not None:
            if a.control != b.control:
                rebound.append((a, b))
            elif a.sign != b.sign:
                polarity_changed.append((a, b))

    lost_controls = {
        name: old.by_control[name]
        for name in sorted(old.by_control.keys() - new.by_control.keys())
    }

    changed_controls: set[str] = set()
    for ref in added:
        changed_controls.add(ref.control)
    for ref in removed:
        changed_controls.add(ref.control)
    for old_ref, new_ref in rebound:
        changed_controls.add(old_ref.control)
        changed_controls.add(new_ref.control)
    for old_ref, _ in polarity_changed:
        changed_controls.add(old_ref.control)

    return {
        "added": tuple(added),
        "removed": tuple(removed),
        "rebound": tuple(rebound),
        "polarity_changed": tuple(polarity_changed),
        "needs_review": bool(removed or rebound or polarity_changed),
        "lost_controls": lost_controls,
        "changed_controls": tuple(sorted(changed_controls)),
    }


def _ref_row(ref: BindingRef) -> dict:
    return {"path": ref.path, "control": ref.control, "target_kind": ref.target_kind, "target": ref.target,
            "axis": ref.axis, "sign": ref.sign, "raw": ref.raw}


def binding_review(before: BindingIndex | dict, after: BindingIndex | dict, *, sample: int = 5) -> dict:
    """JSON-safe review of a binding change built on diff_bindings. Read only.

    `needs_review` is true for any removed binding (also a partial loss while the control stays bound
    elsewhere), any path that moved to another control and any sign change on the same path, even
    when the coordinate value happens to stay the same. Added bindings alone do not need review.
    """
    if type(sample) is not int or sample < 0:
        raise ValueError("Expected a nonnegative sample size")
    old = _as_index(before)
    new = _as_index(after)
    diff = diff_bindings(old, new)

    def bucket(items, render):
        return {"count": len(items), "sample": [render(item) for item in items[:sample]]}

    def pair(refs):
        a, b = refs
        return {"path": a.path, "before": _ref_row(a), "after": _ref_row(b)}

    def lost(name):
        return {"control": name, "paths": sorted(r.path for r in diff["lost_controls"][name])}

    retained = [ref for ref in sorted(old.bindings, key=lambda r: r.path) if new.by_path.get(ref.path) == ref]
    return {
        "needs_review": diff["needs_review"],
        "added": bucket(diff["added"], _ref_row),
        "removed": bucket(diff["removed"], _ref_row),
        "rebound": bucket(diff["rebound"], pair),
        "polarity_changed": bucket(diff["polarity_changed"], pair),
        "retained": bucket(retained, _ref_row),
        "lost_controls": bucket(list(diff["lost_controls"]), lost),
        "changed_controls": list(diff["changed_controls"]),
    }


def review_for_control(review: dict, control: str) -> list[str]:
    """Short human-readable differences of one control, taken from a full (unsampled) review."""
    out = []
    for row in review["removed"]["sample"]:
        if row["control"] == control:
            out.append(f"removed {row['path']} ({row['raw']})")
    for kind in ("rebound", "polarity_changed"):
        for row in review[kind]["sample"]:
            if control in (row["before"]["control"], row["after"]["control"]):
                out.append(f"{kind} {row['path']}: {row['before']['raw']} -> {row['after']['raw']}")
    return out
