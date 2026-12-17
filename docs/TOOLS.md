# 工具推荐

按“已有几何＋一个预期变化”查一次，拿到的是带条件的候选，不是结论。

```powershell
python -m ai3d tools --intent "两条直边的交点要做圆角"
python -m ai3d tools --intent bridge --json
python -m ai3d tools --list
```

返回 `candidate` 时附适用条件、放弃信号、复查项、运行环境和示例。返回 `clarify` 表示目标含排除条件、错位或证据不足，先补信息。返回 `keep` 表示无需改几何。返回 `unknown` 时改用具体描述或直接按下表选择。

## 推荐表

运行环境分三种：`python` 指装有 NumPy 且能导入本包的 Python；`blender` 指 Blender 自带 Python 中的 BMesh；`edit_op` 指 `editable_mesh` 的一条操作，用 `python -m ai3d edit` 执行。

| 目标 | 工具 | 环境 | 用在 | 换法信号 |
|---|---|---|---|---|
| fillet 顶点圆角 | `ai3d.vertex_fillet.arc` | python | 两条直边在原角相切过渡 | 切距越过邻点，或须保留尖顶。可编辑件用 `fillet` 操作 |
| arc 定圆心画弧 | `math.cos` / `math.sin` | python | 已知圆心、半径和角度 | 已有相切角查 fillet，变曲率查 curve |
| curve 变曲率曲线 | 分段三次贝塞尔 | python | 缓弧曲率变化，按设计转折定控制点 | 不把每个低模折点当控制点 |
| extrude 区域挤出 | `bmesh.ops.extrude_face_region` + `translate` | blender | 面内局部凸台 | 原平台调高查 height |
| prism 整体拉伸 | `ai3d.geometry.build_extruded_xz_prism` | python | 独立闭合 XZ 轮廓沿 Y 拉成整块 | 已有面内的局部凸台查 extrude |
| height 已有高度调整 | `set` 控制 | edit_op | 已有平台只改高度 | 无绑定或会带动保护区时先核可动范围，勿重复挤出 |
| inset 内插 | `ai3d.geometry.offset_ring` | python | 中央保平，边缘做一圈带 | 内偏自交、跨折痕或宽度失真时先分区 |
| bridge 点列桥接 | `ai3d.geometry.constrained_patch_litemesh` 的 `strips` | python | 两列点数相同、同向、特征对应 | 错位、分叉或点数不同时先配对 |
| merge 共面合并 | `merge` 操作 | edit_op | 同材质、单条非保护共边、两面共面 | 该边承担折光、接口、分色或调形 |

## 已知不足

- 圆环放样、带孔平面和多个平台联动调平容易漏荐。查不到时会明确返回 `unknown` 或 `clarify`，请按上表自行选择并说明原因。
- 文字匹配只看描述，不检查真实几何。调用前仍要核对点数、方向、平面度和保护范围。
- `offset_ring` 只偏移点，不生成面。内圈确认无自交后再用 `bridge` 连接。
