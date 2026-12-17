# 可编辑网格 `editable_mesh`

零件写成 JSON。名字是长期接口，整数索引只在构建时存在。改形靠控制和命名操作，不靠记忆顶点号。

```json
{
  "id": "Panel",
  "recipe": "editable_mesh",
  "params": {
    "controls": {"width": 40, "height": 24, "depth": 4},
    "anchors": {"A": [0, 0, 0], "B": ["$width", 0, 0], "M": {"between": ["A", "B"], "t": 0.5}},
    "faces": {"front": ["A", "B", "C", "D"]},
    "protected": ["A"],
    "seams": [["A", "E"]],
    "face_materials": {"front": "enamel"}
  }
}
```

完整示例见 [examples/panel.json](../examples/panel.json)。

## 字段

| 字段 | 含义 |
|---|---|
| `controls` | 具名数值。坐标写 `"$width"` 引用，镜像坐标可写 `"-$width"`。不支持表达式。 |
| `anchors` | 命名点：`[x, y, z]`，或 `{"between": [a, b], "t": 0<t<1}` 表示线段上的插值点。 |
| `faces` | 命名面：锚点环。从实体外侧看逆时针，面必须平面、简单且不退化。整体须为单个闭合流形。 |
| `protected` | 任何编辑后都不得移动的点。 |
| `seams` | 不得拆分或合并的边，例如接口、材质边、需要保持的折线。 |
| `face_materials` | 面名到材质名。合面不能跨材质。 |
| `axis_order` | 可选。声明 `{"x": [["A", "B"]]}` 表示每次编辑后须保持 A.x < B.x。 |
| `fillets` | 由 `fillet` 操作写入，也可手写：`{"G": {"along": ["F", "K"], "radius": 2, "segments": 3}}`。 |

半径可写 `"$r"` 引用控制。圆角展开后会生成 `G__arc00` 等点和扇形三角面。源数据只保留声明，撤销后可完整恢复。

## 操作

`python -m ai3d edit part.json ops.json --out new.json` 在副本上顺序执行整批操作，最后整体检查。中间步骤允许暂时不平面。

| 操作 | 字段 | 作用 |
|---|---|---|
| `set` | `name`, `value` | 改控制值。控制不再被任何点使用时报错。 |
| `axis` | `name`, `axis`, `value` | 改一个点的一个坐标，可写数值或 `"$控制"`。 |
| `split_edge` | `edge`, `name`, `t` | 在两面共用的边上插入插值点。保护边不可拆。 |
| `dissolve` | `name` | 删除一个位于直线上的二度点。保护点、折点不可删。 |
| `split_face` | `face`, `edge`, `name` | 用面内两点把面切成两块，新面继承材质。 |
| `merge` | `keep`, `remove` | 合并同材质、仅共一条非保护边、法向一致的两面。 |
| `fit_depth` | `axis`, `anchors`, `max_shift` | 只沿一个轴移动列出的点，用最小二乘让相关面恢复平面。超出 `max_shift` 时拒绝。 |
| `fillet` / `unfillet` | `name`, `along`, `radius`, `segments` / `name` | 添加或撤销顶点圆角。 |
| `allow_unbind` | `name` | 明确允许本批操作让某个控制失去最后一个绑定。 |

例子：[拆分](../examples/ops_split.json)、[合并复原](../examples/ops_cleanup.json)、[圆角](../examples/ops_fillet.json)、[撤销圆角](../examples/ops_unfillet.json)。

## 编辑前想好下一次修改

1. 设想下一次可能收到的修改，例如左右一起加宽、顶部单独加深、底边不动。给每个动作取一个控制名，把不该跟随的点放进 `protected`。只是共享坐标的点不一定要共用控制。
2. 在分叉、换坡、材质变化处放点。并面前确认这条边没有造型或材质用途。近共面时可在同一批先 `merge`，最后 `fit_depth`，并给出位移预算。
3. 做一次有代表性的改动，再反向恢复。核对移动的点、受影响的面、保护点、未动区域，以及保存重开后的原生面。

出现 `E_NONPLANAR_FACE` 时，先看报错给出的面名和点名，检查两侧是否都要调整，再决定允许移动哪些点。工具不会自行增加可移动点。

## 检查输出

`build`、`check`、`edit` 返回原生点线面与三角、四边、多边形数量，闭合与流形状态，带符号体积，最大面平面偏差，自交数和 `coplanar_merge_candidates`。候选只是待回答的问题：那条边可能仍承担折光、控制或以后的修改。
