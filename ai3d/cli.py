# SPDX-License-Identifier: MIT
"""Command line: `python -m ai3d <command>`. Queries need no Blender.

  tools --intent "连接两列点"     one conditional tool candidate for a modeling goal
  tools --list                    the whole tool table
  recipes [--name editable_mesh]  registered recipes, and what was left out
  build  spec.json [--obj out.obj]
  edit   spec.json ops.json [--out new.json] [--obj out.obj]
  check  spec.json
"""
from __future__ import annotations

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import sys

from . import checks, editable_mesh, recipes
from .mesh_lite import save_obj
from .tool_advice import METHODS, compact, recommend


def _read_json(path: str):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SystemExit(f"E_INPUT: cannot read {path}: {exc}")


def _emit(data, as_json: bool, text: str | None = None) -> None:
    if as_json or text is None:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        print(text)


def _cmd_tools(args) -> int:
    if args.list:
        rows = {k: asdict(m) for k, m in METHODS.items()}
        _emit(rows, args.json, "\n".join(f"{k:8} [{m.env}] {m.tool}\n         {m.when}" for k, m in METHODS.items()))
        return 0
    if not args.intent:
        raise SystemExit("tools needs --intent TEXT or --list")
    advice = recommend(args.intent)
    _emit(advice, args.json, compact(advice) if not args.json else None)
    return 0 if advice.get("tool") else 3


def _cmd_recipes(args) -> int:
    if args.name:
        info = recipes.describe(args.name)
        _emit(info, args.json, json.dumps(info, ensure_ascii=False, indent=2))
        return 0 if info["status"] == "registered" else 3
    data = {"registered": recipes.REGISTERED, "not_included": recipes.REMOVED}
    text = ["registered:"] + [f"  {k}: {v['summary']}" for k, v in recipes.REGISTERED.items()]
    text += ["not included (use the internal toolkit, or the notes below):"]
    text += [f"  {k}: {v}" for k, v in recipes.REMOVED.items()]
    _emit(data, args.json, "\n".join(text))
    return 0


def _report(spec, mesh, meta, obj: str | None) -> dict:
    result = {"id": spec.get("id"), **checks.summarize(mesh, meta, spec["params"])}
    if obj:
        save_obj(mesh, Path(obj))
        result["obj"] = obj
    return result


def _cmd_build(args) -> int:
    spec = _read_json(args.spec)
    mesh, meta = recipes.build(spec)
    result = _report(spec, mesh, meta, args.obj)
    _emit(result, True)
    return 0 if result["ok"] else 1


def _cmd_check(args) -> int:
    args.obj = None
    return _cmd_build(args)


def _cmd_edit(args) -> int:
    spec = _read_json(args.spec)
    recipes.build(spec)  # the source itself must be valid before an edit is judged
    ops = _read_json(args.ops)
    updated, mesh, meta = editable_mesh.prepare_edit(spec["params"], ops)
    new_spec = {**spec, "params": updated}
    result = _report(new_spec, mesh, meta, args.obj)
    before = spec["params"].get("controls", {})
    result["changed_controls"] = {k: [before.get(k), v] for k, v in updated.get("controls", {}).items()
                                  if before.get(k) != v}
    result["faces"] = sorted(updated["faces"])
    if meta.get("depth_fits"):
        result["depth_fits"] = meta["depth_fits"]
    if args.out:
        Path(args.out).write_text(json.dumps(new_spec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        result["out"] = args.out
    _emit(result, True)
    return 0 if result["ok"] else 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m ai3d", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("tools", help="conditional tool candidate for one modeling goal")
    t.add_argument("--intent")
    t.add_argument("--list", action="store_true")
    t.add_argument("--json", action="store_true")
    t.set_defaults(func=_cmd_tools)
    r = sub.add_parser("recipes", help="registered recipes; --name looks one up")
    r.add_argument("--name")
    r.add_argument("--json", action="store_true")
    r.set_defaults(func=_cmd_recipes)
    b = sub.add_parser("build", help="build a spec and report native topology")
    b.add_argument("spec")
    b.add_argument("--obj")
    b.set_defaults(func=_cmd_build)
    c = sub.add_parser("check", help="same report as build, without writing a file")
    c.add_argument("spec")
    c.set_defaults(func=_cmd_check)
    e = sub.add_parser("edit", help="apply an operation list to a copy and report the result")
    e.add_argument("spec")
    e.add_argument("ops")
    e.add_argument("--out", help="write the edited spec here (the source is never overwritten)")
    e.add_argument("--obj")
    e.set_defaults(func=_cmd_edit)
    return p


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    args = build_parser().parse_args(argv)
    if getattr(args, "out", None) and Path(args.out).resolve() == Path(args.spec).resolve():
        raise SystemExit("E_INPUT: --out must differ from the source spec")
    try:
        return args.func(args)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
