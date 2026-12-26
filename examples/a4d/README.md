# a4d — 用 Magic 语言写的 Agent 3D 建模工具

![Elephant preview](models/elephant.preview.png)

**a4d 1.0.0** 是 [a3d](../a3d/) 的 Magic 版本：**全部实现只用 Magic 语言**（单个源文件
[`src/a4d.magic`](src/a4d.magic)），由 Magic 0.5.0 直接编译成原生 Windows 可执行文件
[`a4d.exe`](a4d.exe)。运行时不需要 Python、NumPy、PyInstaller、网络或任何第三方库。

Agent 写一份紧凑的 `.a4d` 配方文本 → `a4d.exe` 生成真实三角网格 → 输出 **GLB / glTF /
PLY / OBJ**。本仓库自带一个完全用 a4d 图元搭建的成品：一只蓝灰色、粉耳朵、长鼻子卷起、
有象牙和小尾巴的**卡通大象**。

## 交付物

| 内容 | 位置 |
|---|---|
| 单文件可执行程序 | [`a4d.exe`](a4d.exe) |
| **Magic 语言唯一实现源码** | [`src/a4d.magic`](src/a4d.magic) |
| 大象 GLB（主要成品） | [`models/elephant.glb`](models/elephant.glb) |
| 大象配方（可编辑源文件） | [`models/elephant.a4d`](models/elephant.a4d) |
| 大象预览图 | [`models/elephant.preview.png`](models/elephant.preview.png) |
| 大象构建报告 | [`models/elephant.report.json`](models/elephant.report.json) |
| **给 Agent 的操作手册** | [`AGENTS.md`](AGENTS.md) |
| 配方语言完整参考 | [`docs/RECIPE_FORMAT.md`](docs/RECIPE_FORMAT.md) |
| CLI 与格式说明 | [`docs/CLI_REFERENCE.md`](docs/CLI_REFERENCE.md) |
| 最小示例 | [`examples/hello_sphere.a4d`](examples/hello_sphere.a4d) |
| 发布哈希清单 | [`RELEASE.json`](RELEASE.json) |

> 预览图是**开发期辅助渲染**得到的审阅图，不属于 `a4d.exe` 的功能；a4d CLI 专注建模、
> 校验和导出。实际形状来自 `a4d.exe` 生成的 GLB，已用 Khronos glTF Validator 和 trimesh
> 独立验证。

## 30 秒使用

在 `D:\Adoing\magic\examples\a4d` 打开 PowerShell：

```powershell
.\a4d.exe version
.\a4d.exe schema
.\a4d.exe validate examples\hello_sphere.a4d
.\a4d.exe build examples\hello_sphere.a4d -o out.glb --report out.report.json
.\a4d.exe build models\elephant.a4d -o models\elephant.glb --report models\elephant.report.json
.\a4d.exe build models\elephant.a4d -o models\elephant.gltf
.\a4d.exe build models\elephant.a4d -o models\elephant.ply
.\a4d.exe build models\elephant.a4d -o models\elephant.obj
```

* 成功时 stdout 输出一行 JSON 报告；`0` 成功，`2` 配方/用法错误，`1` 写出失败。
* `-o` 扩展名决定格式，也可 `--format glb|gltf|ply|obj`。
* GLB 为 glTF 2.0 二进制单文件；glTF 为 JSON + **同名 `.bin` 缓冲区**，必须成对分发；
  PLY 为二进制 little-endian 带法线和顶点色；OBJ 会**同时生成同名 `.mtl`**，必须成对分发。
* 详细语法见 [`docs/RECIPE_FORMAT.md`](docs/RECIPE_FORMAT.md)，Agent 用最短路径见
  [`AGENTS.md`](AGENTS.md)。

## 配方语言（一眼看懂）

`.a4d` 是面向 Agent 的行式 DSL，一行一条记录，全部是 `key=value`：

```text
scene name=HelloSphere
material name=coral color=#E8896B roughness=0.55 metallic=0.0
box    name=tile size=2.2,0.1,2.2 at=0,-0.05,0 material=stone
sphere name=ball radius=0.55 at=0,0.55,0 material=coral segments=48 rings=24
torus  name=ring major_radius=0.78 minor_radius=0.055 at=0,0.06,0 material=gold
```

* 右手系，**+Y 向上、+Z 朝前**，单位按惯例为米。
* 每条记录有 `name`，可选 `material`、`at=x,y,z`、`rotate=rx,ry,rz`（XYZ 欧拉角度，
  `R=Rz*Ry*Rx`，先 X 后 Y 后 Z）。
* 没有组/父子、没有 `scale`；直接用 `radii`/`size`/`radius`/`height` 表达尺寸，用
  `rotate` 定向。对象是扁平的，重叠就是造型方式（无布尔合并）。
* `material` 必须先于使用它的图元；`default` 是内置暖灰材质。
* **整行注释才合法**；行内不允许 `#` 注释，也没有引号或转义。
* 未知字段、缺少字段、错误数字都会带着行号报错。

### 8 种图元

| 类型 | 必需 | 主要可选（默认） |
|---|---|---|
| `ellipsoid` | `radii=rx,ry,rz` | `segments=48 rings=24` |
| `sphere` | `radius=r` | `segments=48 rings=24` |
| `box` | `size=sx,sy,sz` | — |
| `capsule` | `from=x,y,z to=x,y,z radius=r` 或 `radius=r height=total` | `segments=32 cap_rings=8` |
| `cylinder` | `radius=rb height=h` | `radius_top=rb segments=32 capped=true` |
| `cone` | `radius=rb height=h` | `segments=32 capped=true` |
| `torus` | `major_radius=R minor_radius=r` | `major_segments=64 minor_segments=24` |
| `tube` | `points=x,y,z;... radii=r1,r2,...` | `segments=24 capped=true` |

全部图元都支持 `at`、`rotate`、`material`、`name`。`capsule` 的 `from`/`to` 已经直接放在
世界坐标中，**不要同时写 `at`/`rotate`**。`tube` 是连续的变半径圆管：大象的鼻子就是
由 Catmull-Rom 采样的 51 个点生成的一条光滑 tube，而不是胶囊拼接。

材质字段：`color=#RRGGBB`（sRGB）、`roughness`（0..1，默认 0.75）、`metallic`
（默认 0）、`emissive=#RRGGBB`（默认黑）。导出 glTF 时按规范转为线性 `baseColorFactor`。

更完整的参数范围、绕序/法线、格式结构说明见
[`docs/RECIPE_FORMAT.md`](docs/RECIPE_FORMAT.md)。

## 大象成品

[`models/elephant.a4d`](models/elephant.a4d) 由 39 条图元记录组成，使用 **a4d.exe 自身**
编译为 [`models/elephant.glb`](models/elephant.glb)：

| 指标 | 数值 |
|---|---:|
| 图元对象 | 39 |
| 顶点 / 三角形 | 27,494 / 48,408 |
| 使用材质 | 11 |
| 包围盒（米） | 2.624 × 2.852 × 3.191 |
| GLB 大小 | 1,249,776 字节 |

造型：蓝灰圆身体/大圆头（大椭球体）；两侧下垂的**大耳朵**（外层深蓝灰 + 粉色内耳）；
眼睛带白色高光；小粉腮红；四颗象牙色**象腿趾甲**；一条从额头根部一直垂到地面再翘起的
**连续 tube 象鼻**；两根分三节弯曲的象牙；一条带深色尾毛的短尾巴；头顶三根呆毛。
总高度约 2.85 单位，底部 y=0 贴地。

## 仅用 Magic 语言的实现

* 源码只有一个文件： [`src/a4d.magic`](src/a4d.magic)。词法/解析、几何生成、所有导出格式、
  JSON 报告和 CLI 全部用 Magic 编写。
* 没有 Python、C、JavaScript 或外部建模库参与 a4d 的实现或打包；配套的 `.md` 和
  `.a4d` 分别是文档与数据。
* a4d.exe 是 Magic AOT 原生输出，不是 PyInstaller。以 `magic build` 重建：

  ```powershell
  cd D:\Adoing\magic
  .\.pixi\envs\default\python.exe -m magic build `
    examples\a4d\src\a4d.magic -o examples\a4d\a4d.exe --static -O2
  ```

  （一般的 `magic build src/a4d.magic -o a4d.exe --static -O2` 也可以；需要 Magic 0.5.0 与
  链接所需的 gcc。运行时没有任何外部依赖。）
* 实现使用扁平 `list[float64]` 存储顶点/法线、`list[int]` 存储索引和材质归属——这是在
  Magic 0.5.0 的类/所有权/codegen 约束下经过实际编译、运行验证的稳定方案。
  连续的 `tube` 图元使用平行输运法向框架保证弯曲处不扭转。

## 与 a3d 的差异/边界

* **不包含** `render` 预览命令，也没有 PNG 软件光栅器；预览图只是开发期辅助产物。
* 没有分组/父子节点、层级变换；所有图元直接使用世界坐标。
* GLB/glTF 输出**一个 mesh、每个材质一个 primitive**，配方对象名不会成为 glTF 节点名
  （a3d 有的是每个对象一个节点）。统计仍给出对象数。
* 不支持 raw mesh、UV/纹理、动画/蒙皮、布尔、细分、透明材质、层级实例化。
* OBJ 的 `.mtl` 为独立文件；PLY 用顶点色表达材质，不保留材质槽/PBR 参数。
* 已在本机 Windows x64、Magic 0.5.0、MinGW GCC 8.1 下构建/验证；其他平台可以用
  Magic 源码重新 `magic build`。

许可：本项目继承主仓库的 [MIT](../../LICENSE) 许可。
