# SPDX-License-Identifier: MIT
"""Tool hints: chosen by the existing geometry and the change, withheld when unclear."""
import contextlib
import importlib
import io
import unittest

from ai3d.cli import main
from ai3d.tool_advice import BLENDER, EDIT_OP, METHODS, PY, batch_hints, compact, recommend


class Advice(unittest.TestCase):
    def test_choose_by_input_not_just_the_result_word(self):
        for goal, topic in [
            ("两条直边的交点要做圆角", "fillet"),
            ("已知圆心和半径，画一个圆弧", "arc"),
            ("想要曲率逐渐变化的弧线", "curve"),
            ("在已有平面挤出高度为 2 的凸台", "extrude"),
            ("独立的立方体", "prism"),
            ("已有凸台只要调高", "height"),
            ("已有平台高度改成 3", "height"),
            ("中央保平，边缘做一圈缓坡", "inset"),
            ("把两排对应点连成一段坡面", "bridge"),
            ("连接内外两圈", "bridge"),
            ("两片共面，有一条线看似多余", "merge"),
        ]:
            with self.subTest(goal=goal):
                self.assertEqual(recommend(goal)["topic"], topic)
                self.assertEqual(recommend(goal), recommend(topic))

    def test_withhold_when_unclear_or_protected(self):
        for goal in ["做个圆弧", "两列点数不同", "把错位的两圈对应点桥接", "不能挤出",
                     "去掉接口共边的多余线", "两列等长但有分叉", "只有截图，做个圆角", "保留原圆角"]:
            with self.subTest(goal=goal):
                self.assertEqual(recommend(goal)["status"], "clarify")
                self.assertIsNone(recommend(goal)["tool"])
        self.assertEqual(recommend("已经满足，只改颜色")["status"], "keep")
        self.assertEqual(recommend("布料烘焙")["status"], "unknown")

    def test_every_python_tool_is_importable_and_every_env_is_declared(self):
        for key, m in METHODS.items():
            with self.subTest(key=key):
                self.assertIn(m.env, (PY, BLENDER, EDIT_OP))
                if m.tool.startswith("ai3d."):
                    mod, _, attr = m.tool.rpartition(".")
                    self.assertTrue(callable(getattr(importlib.import_module(mod), attr)))
                    self.assertIn(f"from {mod} import {attr}", m.example)

    def test_python_examples_run(self):
        env = {"V": (0, 0, 0), "A": (5, 0, 0), "B": (0, 0, 5), "radius": 1.0, "segments": 3,
               "outer": [(0, 0), (8, 0), (8, 6), (0, 6)], "width": 1.0,
               "profile_xz": [(0, 0), (4, 0), (4, 4), (0, 4)], "y_front": 0, "y_back": 4,
               "vertices": {"a": (0, 0, 0), "b": (1, 0, 0), "c": (0, 0, 1), "d": (1, 0, 1)},
               "row_a": ["a", "b"], "row_b": ["c", "d"], "cx": 0, "cz": 0, "r": 1, "angles_rad": [0, 1]}
        for key in ("fillet", "prism", "inset", "bridge", "arc"):
            with self.subTest(key=key):
                exec(METHODS[key].example, dict(env))

    def test_batch_hints_are_capped(self):
        hints = batch_hints([(f"P{i}", "连接两列点") for i in range(20)])
        self.assertEqual(len(hints), 3)  # at most three lines however large the batch
        self.assertIn("tools --intent bridge", hints[0])
        self.assertIn("bridge", compact(recommend("bridge")))

    def test_cli_exit_codes(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main(["tools", "--intent", "连接两列点"]), 0)
            self.assertEqual(main(["tools", "--intent", "两列点数不同"]), 3)
            self.assertEqual(main(["recipes", "--name", "editable_mesh"]), 0)
            self.assertEqual(main(["recipes", "--name", "blade_forge"]), 3)
        self.assertIn("constrained_patch_litemesh", out.getvalue())


if __name__ == "__main__":
    unittest.main()
