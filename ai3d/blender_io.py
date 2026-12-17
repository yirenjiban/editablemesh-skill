# SPDX-License-Identifier: MIT
"""Blender bridge. Import only inside Blender's bundled Python (needs bpy).

`to_object` writes native polygons (no triangulation), one material slot per face material and two
string attributes: `ai3d_tag` on faces (face names) and `ai3d_anchor` on points (anchor names).
`native_signature` reads the same data back, so a saved file can be reopened and compared.
"""
from __future__ import annotations

from collections import Counter
from typing import Any

import bpy  # type: ignore

from .mesh_lite import LiteMesh

UNASSIGNED = "ai3d_unassigned"


def _text(value) -> str:
    return value.decode("utf-8") if isinstance(value, bytes) else str(value)


def to_object(mesh: LiteMesh, meta: dict[str, Any], name: str | None = None):
    name = name or mesh.name
    data = bpy.data.meshes.new(name)
    data.from_pydata([tuple(v) for v in mesh.verts], [], [list(f) for f in mesh.faces])
    data.validate(clean_customdata=False)
    if len(data.polygons) != len(mesh.faces):
        raise RuntimeError(f"Blender dropped faces: {len(data.polygons)} of {len(mesh.faces)}")
    mats = sorted(set(mesh.face_materials.values()))
    if mats and len(mesh.face_materials) < len(mesh.faces):
        mats.insert(0, UNASSIGNED)  # an explicit slot, so unassigned faces do not take another material
    for m in mats:
        data.materials.append(bpy.data.materials.get(m) or bpy.data.materials.new(m))
    slot = {m: i for i, m in enumerate(mats)}
    for poly in data.polygons:
        poly.material_index = slot.get(mesh.face_materials.get(poly.index), 0)
        poly.use_smooth = False
    tags = data.attributes.new("ai3d_tag", "STRING", "FACE")
    for i, item in enumerate(tags.data):
        item.value = mesh.face_tags.get(i, "").encode("utf-8")
    names = {i: k for k, i in meta.get("anchors", {}).items()}
    anchors = data.attributes.new("ai3d_anchor", "STRING", "POINT")
    for i, item in enumerate(anchors.data):
        item.value = names.get(i, "").encode("utf-8")
    data.update()
    obj = bpy.data.objects.new(name, data)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def native_signature(obj) -> dict[str, Any]:
    """Order-independent native topology: polygon sizes, per-face (tag, material, anchor ring)."""
    data = obj.data
    tag = data.attributes["ai3d_tag"].data
    anc = data.attributes["ai3d_anchor"].data
    mats = ["" if not m or m.name == UNASSIGNED else m.name for m in data.materials]
    faces = {}
    for poly in data.polygons:
        ring = [_text(anc[v].value) for v in poly.vertices]
        k = ring.index(min(ring))
        faces[_text(tag[poly.index].value)] = {
            "ring": ring[k:] + ring[:k],  # rotation only, winding kept
            "material": mats[poly.material_index] if mats else "",
        }
    return {"verts": len(data.vertices), "edges": len(data.edges), "faces": len(data.polygons),
            "sizes": dict(sorted(Counter(len(p.vertices) for p in data.polygons).items())),
            "named_faces": faces}


def expected_signature(mesh: LiteMesh, meta: dict[str, Any]) -> dict[str, Any]:
    names = {i: k for k, i in meta.get("anchors", {}).items()}
    edges = {frozenset((a, b)) for f in mesh.faces for a, b in zip(f, f[1:] + f[:1])}
    faces = {}
    for i, f in enumerate(mesh.faces):
        ring = [names.get(v, "") for v in f]
        k = ring.index(min(ring))
        faces[mesh.face_tags.get(i, "")] = {"ring": ring[k:] + ring[:k],
                                            "material": mesh.face_materials.get(i, "")}
    return {"verts": len(mesh.verts), "edges": len(edges), "faces": len(mesh.faces),
            "sizes": dict(sorted(Counter(len(f) for f in mesh.faces).items())), "named_faces": faces}
