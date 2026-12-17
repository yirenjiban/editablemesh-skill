# SPDX-License-Identifier: MIT
"""Small, read-only operation hints: one conditional candidate per modeling goal.

A hint is a suggestion, not proof that its conditions hold. Check them on the real geometry first.
Each `example` runs in the environment named by `env`: Python with this package importable,
Blender's bundled Python, or an editable_mesh operation list (`python -m ai3d edit`)."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import re


@dataclass(frozen=True)
class Method:
    tool: str
    env: str
    when: str
    avoid: str
    verify: str
    example: str


PY = "python"          # any Python with numpy and this package on the path
BLENDER = "blender"    # Blender's bundled Python (bpy / bmesh)
EDIT_OP = "edit_op"    # one entry of an editable_mesh operation list


# Keep examples in their actual execution environment. A geometry helper is not an edit-mesh op.
METHODS = {
    "fillet": Method(
        "ai3d.vertex_fillet.arc", PY,
        "两条直边在原角相切过渡，先算顶点圆角。",
        "切距越过邻点或须保留尖顶时换轮廓。可编辑件的角另用 editable_mesh 的 fillet 操作。",
        "核两端切向、半径和收口布线。",
        "from ai3d.vertex_fillet import arc\narc(V, A, B, radius, segments)['points']"),
    "arc": Method(
        "Python math.cos / math.sin", PY,
        "已知圆心、半径和角度，按角度生成独立圆弧。",
        "已有相切角查 fillet，变曲率轮廓查 curve。",
        "核起止点和扫角方向。",
        "from math import cos, sin\n[(cx + r*cos(t), cz + r*sin(t)) for t in angles_rad]"),
    "curve": Method(
        "Python 分段贝塞尔曲线", PY,
        "缓弧曲率变化，按设计转折与切向定控制点。",
        "不把每个低模折点都当控制点。定半径的圆弧另查 arc。",
        "核轮廓、接缝切向和相邻坡带。",
        "# NumPy 向量 P0…P3，0≤t≤1\n(1-t)**3*P0 + 3*(1-t)**2*t*P1 + 3*(1-t)*t*t*P2 + t**3*P3"),
    "extrude": Method(
        "Blender bmesh.ops.extrude_face_region + translate", BLENDER,
        "面内局部凸台，先界定底面，再挤出区域并移动新顶点。",
        "原平台调高查 height。立方体还需正方形底面、垂直等边长位移。",
        "核侧壁、法向和残留内面。",
        "import bmesh\nregion = [face, *face.edges, *face.verts]  # 单面示例\n"
        "r = bmesh.ops.extrude_face_region(bm, geom=region)\n"
        "bmesh.ops.translate(bm, verts=[v for v in r['geom'] if isinstance(v, bmesh.types.BMVert)], vec=delta)"),
    "prism": Method(
        "ai3d.geometry.build_extruded_xz_prism", PY,
        "独立闭合 XZ 轮廓沿 Y 拉成整块。",
        "已有面内的局部凸台查 extrude。立方体需方底且高度等于边长。",
        "核绕序、端盖和闭合。",
        "from ai3d.geometry import build_extruded_xz_prism\n"
        "build_extruded_xz_prism(profile_xz, y_front, y_back)"),
    "height": Method(
        "已有高度控制 / editable_mesh 的 set", EDIT_OP,
        "已有平台只改高度，先查控制绑定。",
        "无绑定或共享控制会带动保护区时，先核可动范围，勿重复挤出。",
        "预览后复位，核邻件与侧壁。",
        '仅普通 editable_mesh，替换为真实绑定名和目标值。{"op":"set","name":"height","value":3}'),
    "inset": Method(
        "ai3d.geometry.offset_ring", PY,
        "中央保平，按逆时针 XZ 轮廓内插，另给高差后桥接。",
        "内偏自交、跨折痕或宽度失真时先分区，不强接。",
        "核真实带宽、转光和中央平面。",
        "from ai3d.geometry import offset_ring\ninner = offset_ring(outer, [width]*len(outer))\n"
        "# 核对内圈后查 bridge，偏移本身不生成面。"),
    "bridge": Method(
        "ai3d.geometry.constrained_patch_litemesh", PY,
        "两列点数相同、同向、起点和特征对应时用 strips 桥接。",
        "错位、分叉或已有面时先分段核对。闭环每行末尾重列首点。",
        "核扭转、平面度和重复面。",
        "from ai3d.geometry import constrained_patch_litemesh\n"
        "mesh, meta = constrained_patch_litemesh(vertices, strips=[[row_a, row_b]])"),
    "merge": Method(
        "editable_mesh 的 merge", EDIT_OP,
        "同材质、单条非保护共边，两面应连续。先核共面性。",
        "保留真折、接口和控制线。显示对角线无需合面。",
        "复查邻面、镜像、显示三角与侧光。",
        '普通 editable_mesh 预览 {"op":"merge","keep":"front","remove":"front_right"}。'
        '近共面时同批末尾可试 fit_depth，须有自由轴和位移预算。'),
}


def _match(s: str) -> tuple[str, str]:
    """One goal at a time. Short text is a hint, never proof of geometric conditions."""
    if s in METHODS:
        return s, ""
    if re.search(r"无需修改|已经满足|保持原样|只改颜色|只改材质|仅.*显示三角|只是显示|不改几何|只做审查", s):
        return "keep", "保留现有网格，先核显示与分色。"
    if re.search(r"不要|禁止|不得|不能|不允许|不做|无需|不想|别用|保留.*(圆角|弧线|凸台)|do not|don't", s):
        return "clarify", "含排除条件，请单列正向目标并核实保护范围。"
    if re.search(r"错位|[不非]等长|点数不|起点不|方向相反|分叉|自交|只有截图|只有图片", s):
        return "clarify", "先核对轮廓、分支和特征对应，再按可用区域分开选工具。"
    if (re.search(r"调高|升高|增高|加高|抬高|改高|高度|调低|降低", s)
            and re.search(r"已有|现有|原有|只改|只调|绑定", s)
            and not re.search(r"新增|新建|新做|新凸台|挤出", s)):
        return "height", ""
    if re.search(r"合面|合并.*面|并面|共面.*线|多余.*线|[边线].*多余|杂线|去掉.*线|删.*边|merge faces", s):
        if re.search(r"保护|接口|材质界|分色线|真实折|控制线|不同材质", s):
            return "clarify", "先确认该边是否承担分色、换坡、接口或调形职责。"
        return "merge", ""
    if re.search(r"桥接|bridge|strips|[两二多2][排列组].{0,6}(点|轮廓|截面)|"
                 r"[两二多2][圈条道组个].{0,6}(轮廓|边环|截面|曲线|弧线)|连接.*(点列|两圈|内外环|内外轮廓)", s):
        return "bridge", ""
    if re.search(r"内插|内缩|内偏|缓坡|坡带|边缘.*坡|平面.*斜坡|平整.*斜坡|inset", s):
        return "inset", ""
    if re.search(r"变曲率|曲率.*变|自由曲线|缓弧|贝塞尔|贝兹|bezier|bézier", s):
        return "curve", ""
    if re.search(r"圆心|扫角|起止角|独立圆弧", s):
        return "arc", ""
    if re.search(r"顶点倒角|相切.*[弧圆角]|圆角|尖角.*[圆弧]|拐角.*[圆弧]|直[线边].*弧|fillet", s):
        return "fillet", ""
    if re.search(r"圆弧|弧线|倒角|弧边", s):
        return "clarify", "若要和两条直边相切，优先查顶点倒角 fillet。已知圆心查 arc，变曲率查 curve。"
    if re.search(r"独立|孤立|整块轮廓|闭合轮廓|整个轮廓", s) and re.search(r"方块|方体|块体|拉|挤出|柱体", s):
        return "prism", ""
    if re.search(r"凸台|挤出|面上.*方体|区域.*方体|局部.*方块|长出.*直壁|extrude", s):
        return "extrude", ""
    return "unknown", "未匹配。请说明已有几何和一个预期变化，或查 docs/TOOLS.md。"


def recommend(intent: str) -> dict:
    """Return one conditional candidate, or a reason to withhold advice."""
    key, note = _match(" ".join(intent.casefold().split()))
    if key not in METHODS:
        return {"status": key, "tool": None, "note": note}
    return {"status": "candidate", "topic": key, **asdict(METHODS[key])}


def compact(advice: dict) -> str:
    if not advice["tool"]:
        return advice["note"]
    return (f"候选 [{advice['topic']}] {advice['tool']}\n{advice['when']}\n"
            f"{advice['avoid']}\n{advice['verify']}  环境 {advice['env']}，示例加 --json")


def batch_hints(inputs: list[tuple[str, str]]) -> list[str]:
    """Show at most one line per part and method. Do not copy free text into commands."""
    result = {}
    for pid, goal in inputs:
        advice = recommend(goal)
        if advice["tool"]:
            topic = advice["topic"]
            result[pid, topic] = f"[{pid}] {advice['when']} {advice['tool']} · tools --intent {topic}"
            if len(result) == 3:
                break
    return list(result.values())
