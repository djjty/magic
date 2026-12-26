# a4d CLI reference

`a4d.exe` 是 **Magic 语言 0.5.0 编译出的原生可执行文件**（`magic build ... --static -O2`），
不是 Python 打包物；运行时不需要 Python、pip、LLVM DLL 或源码目录。

```text
a4d help | --help | -h
a4d version | --version | -V
a4d schema
a4d validate recipe.a4d          (alias: info)
a4d build recipe.a4d [-o output] [--format glb|gltf|ply|obj] [--report report.json]
a4d run recipe.a4d ...           (alias of build)
```

在 PowerShell 中：

```powershell
cd D:\Adoing\magic\examples\a4d
.\a4d.exe version
.\a4d.exe schema
.\a4d.exe validate models\elephant.a4d
.\a4d.exe build models\elephant.a4d -o models\elephant.glb --report models\elephant.report.json
.\a4d.exe build models\elephant.a4d -o models\elephant.gltf --format gltf
.\a4d.exe build models\elephant.a4d -o models\elephant.ply
.\a4d.exe build models\elephant.a4d -o models\elephant.obj
```

## 行为

* 成功时 stdout 只输出一个 JSON 报告（单行、UTF-8），不输出进度或装饰文本。
  用 `ConvertFrom-Json` 或 Python `json.loads` 直接解析即可。
* 退出码：`0` 成功；`2` 配方错误/命令行用法错误；`1` 输出文件或报告写入失败。
* 不存在的输入文件、未知命令和未知选项都会往 stderr 写 `a4d: error: ...`，返回 `2`。
* `validate` 只解析并在内存里建网格，不写任何文件。适合每次修改配方之后先跑。
* `build -o` 省略时在配方同目录生成同名 `<stem>.glb`（或 `--format` 对应的扩展名）；
  若只给 `--format` 未给 `-o`，按该格式写同名文件。输出目录必须已存在。
* 输出路径后缀决定格式（`.glb`/`.gltf`/`.ply`/`.obj`）；`--format` 可显式覆盖。
* `--report` 将同一份 JSON 写到文件。OBJ 同时生成 `<stem>.mtl`，glTF 同时生成
  `<stem>.bin`；报告的 `sidecar` 字段是旁路文件路径字符串（GLB/PLY 为 `""`）。
* 使用 `run` 与 `build` 完全等价。

成功报告示例：

```json
{"ok":true,"generator":"a4d 1.0.0","scene":"Elephant","format":"glb","output":"D:\\Adoing\\magic\\examples\\a4d\\models\\elephant.glb","bytes":1249776,"sidecar":"","stats":{"objects":39,"vertices":27494,"triangles":48408,"materials":11,"bounds_min":[-1.3121,0,-1.1691],"bounds_max":[1.3121,2.852,2.0219]}}
```

`validate` 的报告：`{"ok":true,"generator":"a4d 1.0.0","scene":"Elephant","stats":{...}}`。
`stats` 中的 `objects` 是配方 shape 条数，`materials` 是实际使用的材质数，`vertices` /
`triangles` 是导出网格的精确总数，`bounds_min/max` 是世界坐标 AABB。

## 格式细节与兼容性

| 格式 | 文件 | 说明 |
|---|---|---|
| GLB | `x.glb` | 首选。glTF 2.0 二进制，单 buffer；一个 node/mesh，每个使用材质一个 primitive；PBR 材质（baseColorFactor 线性）、POSITION/NORMAL、uint32 indices、mode 4。无 UV/贴图/动画。 |
| glTF | `x.gltf` + `x.bin` | 同一内容的 glTF 2.0 JSON；buffer 写到同名 `.bin` 并通过 `buffers[0].uri` 引用，必须把两文件放在同一目录一起分发。 |
| PLY | `x.ply` | 二进制 little-endian：顶点 float x/y/z/nx/ny/nz + uchar RGBA；面 `list uchar int vertex_indices`。以顶点色表达材质，材质槽/PBR 参数会丢失。 |
| OBJ | `x.obj` + `x.mtl` | `v`/`vn`/`f i//i`；一个对象/材质。MTL 包含 Ka/Kd/Ks/Ns/d/illum，可选 Ke。必须成对分发。 |

外部验证：大象 GLB 与 glTF 经 Khronos glTF Validator 检查（无 error/warning）；
GLB、glTF、PLY、OBJ 均由 trimesh 独立加载，边界和三角形数与 a4d 报告一致。
PLY/OBJ 允许合并顶点，因此 trimesh 报告的顶点数可能比导出时的索引顶点数小。

## 从源码重建 a4d.exe

项目全部实现位于单个 Magic 源文件 [`src/a4d.magic`](../src/a4d.magic) (~2000 行)。
使用 Magic 0.5.0 的编译器重建：

```powershell
# 在 D:\Adoing\magic 下（本机已有 .pixi 环境）
D:\Adoing\magic\.pixi\envs\default\python.exe -m magic build `
  D:\Adoing\magic\examples\a4d\src\a4d.magic `
  -o D:\Adoing\magic\examples\a4d\a4d.exe --static -O2
```

只需 `magic build`（该命令需要 gcc 链接 C 运行时，属于 Magic 工具链要求；a4d 的模型
代码仍是纯 Magic）。构建成功后 `a4d.exe version` 应输出 `a4d 1.0.0`。请勿把旧的构建缓存
（`.magic-cache/`）当作源码交付。
