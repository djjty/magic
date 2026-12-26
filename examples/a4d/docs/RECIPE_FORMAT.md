# a4d Recipe v1

a4d 的输入是 UTF-8 文本 `.a4d` 文件，每行一条 `key=value` 记录。设计目标是让 LLM/Agent
容易生成、容易人工检查、错误信息带行号。解析器除了 `#` 开头的整行注释外，不
支持行内注释、引号字符串、转义或跨行记录——**所有记录必须写在同一行**。

```text
scene name=Elephant
material name=skin color=#8FA8BA roughness=0.82 metallic=0.0
ellipsoid name=head radii=0.72,0.66,0.62 at=0,2.06,0.72 material=skin segments=64 rings=32
capsule name=leg from=0,0.5,0 to=0,1.2,0 radius=0.25 material=skin
```

## 约定

* 坐标：右手系，**+Y 向上，+Z 朝向观察者**，长度单位按惯例为米。
* 行首类型之后的每个 token 必须是 `key=value`，没有空格；一个值内部用逗号
  分隔数字，例如 `at=0,1.5,0`。**`=` 两边和逗号两边不要写空格。**
* 空白和空行忽略；整行注释以 `#` 开头（必须是非空格字符后的第一个字符）。
* 名称和材质名建议只用 `[A-Za-z0-9_.-]`。
* 未知 key、缺少必需 key、非法数字、越界参数都会报错，退出码 `2`，stderr 给出
  `a4d: error: line N: ...`。
* 记录顺序有要求：`material` 必须先于任何引用它的 shape 出现。`scene` 只有
  一条；`default` 是内置暖灰材质，不定义也能用。

## 场景与材质

```text
scene name=<Name>
material name=<name> color=#RRGGBB [roughness=0.75] [metallic=0.0] [emissive=#RRGGBB]
```

* `color` 是 sRGB 颜色；GLB/glTF 中按规范转换为线性 baseColorFactor。
* `roughness`、`metallic` 范围 `[0,1]`。`emissive` 默认 `#000000`。
* 材质的名字必须唯一；重复定义报错。

## 通用几何字段

每个 shape 记录都支持：

| 字段 | 默认 | 说明 |
|---|---|---|
| `name` | 必填 | 任意非空 token；用于可读的配方，不写入 GLB 节点名 |
| `material` | `default` | 已定义材质名 |
| `at` | `0,0,0` | 平移，父/世界坐标（a4d 没有嵌套分组） |
| `rotate` | `0,0,0` | 欧拉角 XYZ，单位为度；矩阵为 `Rz*Ry*Rx`，先转 X 再 Y 再 Z |

目前**没有** `scale` 或 group/parent 机制；可以通过 radii/size/radius 表达缩放，用 `at` 放置。
所有参数为正的有限数；段数越界会在解析阶段报错。

### 图元一览

| 类型 | 必需字段 | 可选字段（默认） | 几何 |
|---|---|---|---|
| `ellipsoid` | `radii=rx,ry,rz` | `segments=48`, `rings=24` | 局部轴对齐椭球，中心在原点 |
| `sphere` | `radius=r` | `segments=48`, `rings=24` | 球体 |
| `box` | `size=sx,sy,sz` | — | 轴对齐长方体，24 顶点/12 三角形，平面法线 |
| `capsule` ① | `from=x,y,z`, `to=x,y,z`, `radius=r` | `segments=32`, `cap_rings=8` | 两点间圆头胶囊（四肢）；**省略 `at`/`rotate`** |
| `capsule` ② | `radius=r`, `height=total` | `at`, `rotate`, `segments=32`, `cap_rings=8` | 居中、沿局部 Y 的胶囊；`height` 含两端半球 |
| `cylinder` | `radius=rb`, `height=h` | `radius_top=rb`, `segments=32`, `capped=true`, `at`, `rotate` | 底部在 -Y 的圆柱/圆台，沿 Y 居中 |
| `cone` | `radius=rb`, `height=h` | `segments=32`, `capped=true`, `at`, `rotate` | 顶部收为 +Y 顶点的圆锥 |
| `torus` | `major_radius=R`, `minor_radius=r` | `major_segments=64`, `minor_segments=24`, `at`, `rotate` | XZ 平面的环面，`0 < r < R` |
| `tube` | `points=x,y,z;x,y,z;...`, `radii=r1,r2,...` | `segments=24`, `capped=true`, `at`, `rotate` | 沿折线扫掠的变半径圆管，用平行输运框架避免扭曲 |

范围：椭球/球 `segments 6..256`、`rings 3..160`；胶囊 `segments 6..256`、`cap_rings 2..64`；
圆柱/圆锥 `segments 3..256`；圆环 `major_segments 6..256`、`minor_segments 3..128`；
`tube` `segments 6..128`，至少 2 个点，`radii` 数量必须等于点数。`capsule` 的
`from/to` 模式与 `height` 互斥，和 `at`/`rotate` 也互斥（直接给世界坐标的点），
`height >= 2*radius`。

### `tube` 示例（大象的鼻子）

```text
tube name=trunk points=0,1.99,1.22;0,1.78,1.46;0.05,1.4,1.78;0.3,0.85,1.82;0.7,0.72,1.5;0.8,1.05,1.37 radii=0.28,0.26,0.23,0.15,0.09,0.055 material=skin segments=32 capped=true
```

点列按顺序连成中心线，圆截面半径按 `radii` 逐点变化；管两端生成平盖。
内部实现使用平行输运法向标架，因此弯曲路径不会出现剧烈扭转。大象配方中，作者先用
Catmull-Rom 在 11 个控制点间插值成 51 个采样点，再写入 `tube`（配方是自包含的，不需要
生成脚本）。

### 绕序、法线与材质导出

* 所有闭合图元外表面为逆时针绕序（从外侧看）；曲线图元输出解析平滑的逐顶点单位法线。
  平面盒面/圆柱端盖为平面法线。
* a4d 以材质为单位整理导出数据：GLB/glTF 是**一个 node、一个 mesh、每个使用材质一个
  primitive**，不是每个配方对象一个 node。配方对象是造型步骤；统计只给出对象数量。
* GLB：单文件 glTF 2.0 二进制，PBR metallic-roughness 材质。所有索引为 uint32。
* glTF：与 GLB 相同的 glTF 2.0 JSON；二进制缓冲写到同名 `.bin`（`buffers[0].uri` 为该文件名），
  `.gltf` 与 `.bin` 必须放在同一目录成对分发。
* PLY：二进制 little-endian，顶点属性 `x y z nx ny nz red green blue alpha`（float×6，
  uchar×4），面是 `list uchar int vertex_indices`；按材质写顶点色，不保存独立材质槽。
* OBJ：`v`/`vn`/`f`（`i//i`）共享索引，每个使用材质输出 `o`/`usemtl`，并生成同名 `.mtl`。
  **交付 OBJ 时必须同时带走 `.mtl`**；构建报告的 `sidecar` 字段给出其路径。
* 所有图元是相互独立的覆盖体；a4d 不做布尔合并，不自动去重或修复原始网格。重叠正是
  a4d 的建模方式：大象的鼻子由一条连续 tube 构成，腿/尾巴/象牙由重叠体表达。

## 完整示例：大象

[`models/elephant.a4d`](../models/elephant.a4d) 是 39 条图元的成品：大耳朵（粉内耳）、
蓝灰皮肤、浅色肚皮、连续弯曲的管子鼻子、两根象牙、四条腿与象牙色趾甲、小尾巴和头顶
三根毛。它只使用上表列出的记录类型。

一个最小例子见 [`examples/hello_sphere.a4d`](../examples/hello_sphere.a4d)。
运行 `a4d.exe schema` 可打印这份语法的精简版。
