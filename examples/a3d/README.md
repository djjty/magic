# a3d — 给 Agent 用的程序化 3D 建模工具

![Panda with Bamboo](models/panda.preview.png)

**a3d 1.0.0** 是一个零第三方运行时依赖的 3D 建模工具：Agent 写一份 JSON 场景配方，单个 `a3d.exe` 就能把它编译为原生三角网格，导出 **GLB、glTF、PLY、OBJ**，并可渲染 PNG 预览来检查和迭代造型。

仓库里已经带了一个完整的成品：**坐着挥手、抱着竹子的熊猫 `Panda with Bamboo`**。

| 成品 | 位置 |
|---|---|
| 单文件可执行程序（约 9 MB，无需安装 Python） | [`a3d.exe`](a3d.exe) |
| 熊猫 GLB | [`models/panda.glb`](models/panda.glb) |
| 熊猫场景配方（可编辑源文件） | [`models/panda.recipe.json`](models/panda.recipe.json) |
| 熊猫预览图（900×900，由内置渲染器生成） | [`models/panda.preview.png`](models/panda.preview.png) |
| 熊猫构建报告（大小、SHA-256、统计） | [`models/panda.report.json`](models/panda.report.json) |
| 熊猫源文件与成品说明 | [`models/README.md`](models/README.md) |
| 发布清单（全部产物哈希、验证结论） | [`RELEASE.json`](RELEASE.json) |
| Agent 上手指南 | [`AGENTS.md`](AGENTS.md) |
| 场景格式完整参考 | [`docs/SCENE_FORMAT.md`](docs/SCENE_FORMAT.md) |
| CLI 与 Python API 参考 | [`docs/CLI_REFERENCE.md`](docs/CLI_REFERENCE.md) |
| JSON Schema（可直接给编辑器/校验器使用） | [`schema/a3d-scene.schema.json`](schema/a3d-scene.schema.json) |

## 30 秒上手

在本目录打开 PowerShell：

```powershell
cd D:\Adoing\magic\examples\a3d

# 1. 查看内置帮助和场景 JSON Schema
.\a3d.exe --help
.\a3d.exe schema --compact

# 2. 校验配方（不写文件）
.\a3d.exe validate models\panda.recipe.json

# 3. 构建成品模型；成功时 stdout 输出 JSON 报告
.\a3d.exe build models\panda.recipe.json -o models\panda.glb --report models\panda.report.json

# 4. 渲染预览 PNG（自定义尺寸、角度、抗锯齿）
.\a3d.exe render models\panda.recipe.json -o models\panda.preview.png --width 900 --height 900 --ssaa 2
```

`build` 默认会把与输入同目录、同名的 `.glb` 作为输出；也可用 `--format` 显式指定格式：

```powershell
.\a3d.exe build models\panda.recipe.json -o panda.gltf --format gltf
.\a3d.exe build models\panda.recipe.json -o panda.ply  --format ply
.\a3d.exe build models\panda.recipe.json -o panda.obj  --format obj
```

| 格式 | 主文件 | 附加文件 | 说明 |
|---|---|---|---|
| **GLB** | `*.glb` | 无 | 首选；单文件二进制 glTF 2.0，含 PBR 材质、平滑法线、节点名 |
| **glTF** | `*.gltf` | 无 | glTF 2.0 JSON；二进制缓冲区以 base64 data URI 嵌入，仍是单文件、自包含 |
| **PLY** | `*.ply` | 无 | 二进制 little-endian 1.0；位置、法线、sRGB 顶点色、三角形面 |
| **OBJ** | `*.obj` | 同名 `*.mtl` | 标准 Wavefront。**复制/交付时必须把 `.obj` 与 `.mtl` 一起带走** |

## 它能做什么

- **8 种网格图元**：`sphere`、`ellipsoid`、`box`、`capsule`（含 `from`→`to` 两点式，非常适合做四肢）、`cylinder`（含圆台）、`cone`、`torus`、原始索引网格 `mesh`。
- **层级场景**：节点 `transform` 支持 `translate` / `rotate`（XYZ 欧拉角度）/ `scale`，变换自动向下继承，适合“头组带着耳朵、眼睛、嘴一起动”。
- **材质系统**：sRGB 颜色、粗糙度、金属度、自发光，15 种材质组成的熊猫配色。
- **确定性的纯 Python 几何内核**：无 NumPy、无 trimesh、无 Blender 依赖；Windows 单文件 exe 只带标准库。
- **内置软件光栅化预览**：三分量灯光、Z-buffer、透视投影、接触阴影、2×/4× 超采样，纯标准库输出 PNG。
- **面向 Agent 的接口**：JSON Schema、`validate`、结构化 JSON 报告、清晰报错、可重复构建（同输入同 SHA-256）、`--report` 落盘。
- **可直接导入引擎**：GLB/glTF 2.0 标准布局，Y 轴向上、右手系、正面 +Z、三角形逆时针朝外。

## 给 Agent 的工作流

完整规则在 [`AGENTS.md`](AGENTS.md)，核心循环只有五步：

```text
读 schema / 参考示例 → 写或改 .json 配方 → a3d validate
      → a3d build（--report + --preview）→ 看预览/报告 → 定向修改再循环
```

把建模目标拆成**大形（身体、头）→ 四肢 → 五官 → 配饰**，优先用椭球和胶囊叠出体积，再用 `head_group` 那样的局部坐标系摆放五官。a3d 不做布尔运算，重叠图元就是有意为之的组合方式，不需要先把它们合并成单一水密网格。

## 熊猫成品

[`models/panda.recipe.json`](models/panda.recipe.json) 完全由 a3d 自身的图元描述，并**用打包后的 `a3d.exe`** 构建出 [`models/panda.glb`](models/panda.glb)：

| 指标 | 数值 |
|---|---:|
| 节点 / 网格 | 54 / 52 |
| 顶点 | 41,533 |
| 三角形 | 73,512 |
| 使用材质 | 15 |
| 包围盒（米） | 1.720 × 2.203 × 1.236 |
| GLB 大小 | 1,474,548 字节 |
| GLB SHA-256 | `c7a2503fab38a6471890db1579e380d61c8264d76dd60a9ae4c299f75ad81516` |

熊猫包含：圆头、黑耳朵与灰色内耳、倾斜眼斑、带高光的眼睛、腮红、口鼻与嘴线、白色大肚皮、黑色肩带、两只脚上的肉垫与趾豆、一只举起的挥手掌垫、另一只握着带节的嫩竹（4 节 + 4 片叶子）、小尾巴。所有细节都是可单独编辑的节点；配方生成脚本在 [`scripts/make_panda.py`](scripts/make_panda.py)。

## 用 Python 源码运行（开发/验证）

exe 已经自包含；如果在本仓库里开发：

```powershell
# Python >= 3.12；仅标准库即可运行，测试另装 pytest/jsonschema
python -m a3d --version
python -m a3d build examples\orange_ball.json -o out.glb
python -m pytest tests -q
```

作为 Python 包使用：

```python
import json
from a3d import compile_scene, export_scene
from a3d.schema import SCENE_SCHEMA

scene = compile_scene(json.loads(open("models/panda.recipe.json", encoding="utf-8").read()))
export_scene(scene, "panda.glb")          # 也支持 gltf / ply / obj
print(scene.stats())
```

## 重新打包 `a3d.exe`

需要 [uv](https://docs.astral.sh/uv/) 与 Python 3.12+（本机使用 Python 3.14.3）。脚本会在 `%TEMP%` 中复用/建一个 PyInstaller 虚拟环境，不会污染全局 Python：

```powershell
cd D:\Adoing\magic\examples\a3d
.\scripts\build_exe.ps1
```

脚本使用 `--onefile --console`，产物为项目根目录的 `a3d.exe`。重新生成嵌入式 Schema 文件：`python scripts\export_schema.py`。

## 目录

```text
a3d/
├─ a3d.exe                     # 交付的可执行文件
├─ AGENTS.md                   # Agent 操作手册
├─ README.md
├─ a3d/                        # 纯标准库源码
│  ├─ geometry.py              # 8 类图元网格生成器
│  ├─ scene.py                 # JSON 配方校验/材质/层级变换
│  ├─ exporters.py             # GLB/glTF/PLY/OBJ 写出
│  ├─ render.py                # 纯 Python 预览光栅器 + PNG 编码
│  ├─ schema.py                # 嵌入的 JSON Schema
│  ├─ api.py / cli.py          # Python API 与命令行
├─ models/                     # 熊猫配方、GLB、预览、构建报告
├─ examples/orange_ball.json   # 最小完整示例
├─ schema/a3d-scene.schema.json
├─ docs/                       # 格式与 CLI 参考
├─ scripts/                    # 熊猫配方生成、Schema 导出、打包脚本
├─ tests/test_a3d.py           # 29 个自动化测试
```

## 已知边界

- 这是**程序化图元建模**，不是雕刻或重拓扑工具：没有布尔、细分曲面、蒙皮/动画、UV 展开和贴图。
- `mesh` 图元可以传原始顶点、三角形和可选法线，用于接入外部几何；原始网格不会自动修复绕序或封洞。
- 所有缩放必须为正数；镜像请通过几何/角度的方式表达。未知 JSON 字段会报错（帮助发现拼写错误）。
- OBJ 的材质在同名 `.mtl`，必须一起分发；PLY 用顶点色表达材质，不保留独立材质槽和 PBR 参数。
- 预览图是确定性的软件渲染示意，不等同于引擎内的最终 PBR/光线追踪效果。
- exe 在 Windows 11 x64、Python 3.14.3、PyInstaller 6.22.3 上构建并实际运行验证；Linux/macOS 可直接从源码 `python -m a3d` 使用。

版本：`1.0.0` · 许可证：[MIT](LICENSE)
