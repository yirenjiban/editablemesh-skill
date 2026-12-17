# SPDX-License-Identifier: MIT
"""Recipe catalog of the open-source edition.

Only `editable_mesh` is registered. General geometry functions live in `ai3d.geometry` and are
called directly, they are not recipes. Recipes of the full internal toolkit that this edition does
not ship are listed in `REMOVED`, so an old input fails with a clear message instead of silently
building a different shape.
"""
from __future__ import annotations

from typing import Any

from . import editable_mesh

REGISTERED: dict[str, dict[str, str]] = {
    "editable_mesh": {
        "summary": "命名锚点、具名控制和具名面构成的闭合实体，支持局部编辑、保护边与复位检查。",
        "input": "{\"recipe\": \"editable_mesh\", \"params\": {controls, anchors, faces, ...}}",
        "doc": "docs/EDITABLE_MESH.md",
    },
}

REMOVED: dict[str, str] = {
    "planar_shell": "板件请用 editable_mesh 描述，或用 ai3d.geometry.build_extruded_xz_prism 拉出闭合轮廓。",
    "revolved_loft": "开源版未包含放样配方。可用 constrained_patch_litemesh 的 strips 桥接等长截面。",
    "relief_inlay": "开源版未包含浮雕镶嵌配方。",
    "panel_inlay": "开源版未包含面板镶嵌配方。",
    "boolean_machined": "开源版未包含布尔加工配方。",
    "gem_facet": "开源版未包含宝石切面配方。",
    "fastener_seat": "开源版未包含紧固件座配方。",
    "layered_shell": "开源版未包含叠层外壳配方。",
    "blade_forge": "开源版未包含刀刃配方。",
    "curved_cutout": "开源版未包含曲线开槽配方。",
}


class UnsupportedRecipe(ValueError):
    pass


def describe(name: str) -> dict[str, Any]:
    if name in REGISTERED:
        return {"status": "registered", "name": name, **REGISTERED[name]}
    if name in REMOVED:
        return {"status": "not_included", "name": name, "note": REMOVED[name]}
    return {"status": "unknown", "name": name,
            "note": "不是注册配方。几何函数（如 offset_ring）请直接导入调用，按造型目标查 `python -m ai3d tools --intent`。"}


def build(spec: dict[str, Any]):
    """Build `(mesh, meta)` from `{"recipe": "editable_mesh", "params": {...}, "id": optional}`."""
    if not isinstance(spec, dict):
        raise UnsupportedRecipe("E_INPUT: spec must be a JSON object")
    name = spec.get("recipe")
    if name is None:
        # The internal toolkit defaulted to planar_shell. Never guess a shape here.
        raise UnsupportedRecipe("E_INPUT: spec has no `recipe`. The open-source edition does not pick a default "
                                "recipe; set \"recipe\": \"editable_mesh\".")
    if name not in REGISTERED:
        info = describe(str(name))
        raise UnsupportedRecipe(f"E_RECIPE: {name!r} is not supported here ({info['status']}). {info['note']}")
    if "params" not in spec:
        raise UnsupportedRecipe("E_INPUT: spec needs `params`")
    return editable_mesh.make_mesh(spec["params"], str(spec.get("id", "editable_mesh")))
