# editablemesh-skill

让 AI 在动手前先判断哪些面应该连续、哪些边决定造型，再用 Python 和建模工具构造便于修改的网格。

## 这是什么

一个给编程 Agent（Claude Code、Codex 等）用的 Skill。它不负责一键生成模型，而是给 Agent 一套建模方法：

- **先判断形状**：从参考和确认稿识别轮廓、连续平台、真实换坡、接口和纯分色，再决定保留、局改还是整件重构。
- **构面前查工具**：用“已有几何＋一个预期变化”查到一个带条件的候选，例如顶点圆角、内插、点列桥接、共面合并，并说明何时该换法。
- **干净且可修改的网格**：用具名控制、锚点和面描述零件。改尺寸、拆面、合面、加圆角都按名字操作，保护点、保护边和材质边界会被检查。
- **验证可编辑性**：看原生线框和无平滑灰模，实际改一次尺寸再还原，必要时在 Blender 中保存重开核对。

精简版保留了思路、工具推荐和 `editable_mesh`。完整工作流中的专用配方、渲染审图、多 Agent 交接和打印流程没有包含在内。

## 适用范围

- 硬表面零件：面板、护甲片、道具、机械件等以平面和明确折线为主的造型。
- 低模或设定图参考的还原、旧网格的拓扑审查与重构、局部修改。
- 不适合有机雕刻、布料、毛发，也不提供贴图绘制或渲染。

## 安装

需要 Python 3.10 或更高版本（已在 3.13 实测），以及 NumPy。

```powershell
python -m pip install -r requirements.txt
```

把整个目录放到 Agent 的 Skill 目录（例如 Claude Code 的 `~/.claude/skills/editablemesh-skill`），入口是 [SKILL.md](SKILL.md)。

Blender 只在保存 `.blend` 并重开核对时需要，已在 Blender 5.3 上验证。

## 让 Agent 使用

直接描述建模任务即可，例如“按这张参考图做一块可调宽度的面板，正面单独分色”。Agent 会按 SKILL.md 的顺序先判断造型、查工具，再写零件 JSON 并检查。也可以手动运行：

```powershell
python -m ai3d tools --intent "两排对应点连成一段坡面"
python -m ai3d build examples/panel.json --obj panel.obj
python -m ai3d edit examples/panel.json examples/ops_split.json --out panel_split.json
blender -b --factory-startup --python-exit-code 1 -P scripts/blender_roundtrip.py -- examples/panel.json panel.blend
```

文档：[工具推荐](docs/TOOLS.md) · [可编辑网格](docs/EDITABLE_MESH.md) · [重拓扑](docs/RETOPOLOGY.md)

## 局限

- 工具推荐只按文字匹配，不检查真实几何。圆环放样、带孔平面、多平台联动调平容易查不到。
- 只注册了 `editable_mesh` 一个配方。板件拉伸、内插、桥接以函数形式提供，需要 Agent 自己组合。
- 检查结果（闭合、平面度、自交、可合并共面对）只用于定位问题，不能证明造型或转光合格。

## 测试

```powershell
python -m unittest discover -s tests -t .
```

测试只用合成几何。设置环境变量 `AI3D_BLENDER` 指向 Blender 可执行文件时，会额外跑保存重开检查。

## 许可

代码和文档分别授权，范围详见 [LICENSE](LICENSE)。

- **代码**（`ai3d/`、`scripts/`、`tests/`、`examples/`）：[MIT](LICENSES/MIT.txt)。可自由使用、修改和再分发，保留版权与许可声明即可。
- **文档**（`SKILL.md`、`README.md`、`docs/`）：[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)。可自由转载和改编，须署名。
