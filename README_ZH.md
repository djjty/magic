<p align="center">
  <img src="assets/magic-banner.png" alt="Magic — 魔法般的编程语言" width="900">
</p>

[English](README.md) | **简体中文**

# Magic

**Magic** 是一门实验性、编译型的系统编程语言：简洁的缩进式语法，**LLVM** 后端，支持 **JIT 解释运行**与 **AOT 原生构建**（`magic build`）。具备 Rust 风格**所有权/借用**检查、**强类型全宽度数值**、**`type` 元类型反射**、**spawn/async 并发**、**mago** 包管理，以及 **LSP/DAP** 工具链。

> 当前版本：**0.5.0（实验性）** — API 与语义仍可能变化，生产环境请谨慎评估。

## 核心特性

| 领域 | 亮点 |
|------|------|
| 内存安全 | 静态所有权/借用检查（move、`ref`/`mut`、`Rc`/`Arc`/`weak`） |
| 类型系统 | `int8`…`int64`、`uint*`、`float32/64`、`bool`、`str`、`list[T]`、用户类 |
| 反射 | `type` 元类型、`type(x)`、`typeid`、`isinstance`、类型别名 |
| 宏 | 局部绑定卫生的表达式与语句模板，标量 `comptime!` 和 `type_of!`（[RFC 007](docs_zh/rfcs/007-hygienic-macros.md)） |
| 运行方式 | JIT：`magic file.magic`；AOT：`magic build file.magic` |
| 并发 | `spawn`/`JoinHandle`、`par for`、`parallel:`、`Channel`/`Mutex`、`async`/`await` |
| 生态 | mago 包管理（`mago.toml` / `.mpg`，semver 范围、传递依赖）、31 个 stdlib 模块 |
| 工具 | `magic lint`、`magic fmt`、LSP、DAP（gdb 后端） |

## 环境要求

**Windows 二进制安装包**已自带运行与构建所需的全部工具链，无需另行安装。以下要求仅针对**源码安装**：

- **`gcc/cc`**（AOT 链接；线程/HTTP/hash 等 native 运行时 JIT 也需要）
- **`git` 与 `pixi`**（获取源码、准备可复现的开发环境）
- **`gdb`**（可选，DAP 调试）

## 安装

提供两种方式：**二进制安装**（Windows 用户推荐，无需预装编译器或运行时）与**源码安装**（开发/贡献者）。

### 二进制安装（Windows x64，推荐）

从本仓库的 [GitHub Releases](https://github.com/djjty/magic/releases/latest) 下载 [`Magic-0.5.0-windows-x64-setup.exe`](https://github.com/djjty/magic/releases/latest/download/Magic-0.5.0-windows-x64-setup.exe) 并双击安装。安装包约 61 MB，默认按当前用户安装到 `%LOCALAPPDATA%\Programs\Magic`，**不需要管理员权限，也不需要预装 LLVM、GCC 或其他运行时**。

安装包包含 Magic 0.5.0、`mago`、`magic-lsp`、`magic-dap`，以及完整的 LLVM/JIT 运行时组件和精简 MinGW-w64 GCC 8.1.0。Magic 的 JIT 原生运行时与 `magic build` 都会使用安装包内置的编译器，不会依赖系统工具链。

安装完成后**新开一个终端**（或使用开始菜单里的 `Magic Command Prompt`）：

```powershell
where.exe magic
magic --version          # magic 0.5.0
mago                     # 查看包管理器用法
```

之后可直接使用 `magic` 和 `mago`，无需任何额外启动器或环境变量设置。卸载可在“设置 → 应用”或开始菜单的 `Uninstall Magic 0.5.0` 中完成；安装和卸载会自动维护当前用户的 `PATH`。安装器未做代码签名，首次运行若 SmartScreen 提示，请核对 `SHA256SUMS.txt` 中的哈希后继续。如果从受限/沙箱/同步盘目录运行安装器时报 `Unable to execute file in the temporary directory ... Error 5`，请先把安装器复制到桌面或 `%TEMP%` 等普通目录再运行。

详细说明（静默安装、卸载、迁移、故障排查、哈希）见 [`docs_zh/installer.md`](docs_zh/installer.md)。

### 源码安装（开发/贡献者）

需要 `git`、`pixi` 和 `gcc/cc`；`gdb` 可选。先用 `pixi install` 准备仓库声明的开发环境：

```powershell
git clone https://github.com/djjty/magic.git
cd magic
pixi install
pixi run magic --version
```

源码模式下使用 `pixi run magic ...`、`pixi run mago ...` 运行。需要让命令直接进入当前终端环境时，可使用 `pixi shell`。

## 30 秒快速开始

> 二进制安装用户直接运行下文命令即可；源码安装用户请在命令前加 `pixi run`（例如 `pixi run magic hello.magic`）。

**1. 编写程序** `hello.magic`：

```magic
def main():
    print("Hello, Magic")
    return 0
```

**2. JIT 运行**（编译 + 在 LLVM JIT 中执行 `main`）：

```powershell
magic hello.magic
```

**3. 构建原生可执行文件**（需 gcc/cc；Windows 二进制安装包已自带）：

```powershell
magic build hello.magic -o hello
./hello          # Linux/macOS
./hello.exe        # Windows
```

构建产物是**独立原生可执行文件**，不依赖外部运行时，可直接分发运行。

## 常用命令

源码安装时，请在 `magic` / `mago` 命令前加 `pixi run`（例如 `pixi run magic lint src`）。

| 命令 | 说明 |
|------|------|
| `magic <file.magic>` | JIT 运行（默认执行 `main` 或顶层脚本） |
| `magic <file> --ir` | 打印 LLVM IR |
| `magic build <file> -o out` | AOT 编译为原生可执行 |
| `magic lint <files...>` | 静态 lint（未使用变量、空 except 等） |
| `magic fmt <files...>` | 格式化（加 `--write` 写回） |
| `magic mago <subcmd>` | 包管理（同 `mago`） |
| `magic lsp` | 启动 Language Server（stdio） |
| `magic dap` | 启动 Debug Adapter（stdio，gdb 后端） |
| `mago init` / `install` / `run` / `build` | 项目管理 |

更多选项见 [`docs_zh/build.md`](docs_zh/build.md) 与 [`docs_zh/mago.md`](docs_zh/mago.md)。

## 典型案例：a4d — 用纯 Magic 写的 Agent 3D 建模工具

![a4d 构建的大象模型](examples/a4d/models/elephant.preview.png)

[`examples/a4d/`](examples/a4d/) 是一个完整、可运行的案例：**只用 Magic 语言实现**的 3D 建模命令行工具。它把紧凑的 `.a4d` 配方转换成真实三角网格，并导出 GLB、glTF、PLY、OBJ——整个实现只有一个 Magic 源文件 [`src/a4d.magic`](examples/a4d/src/a4d.magic)（约 2000 行），由 Magic 0.5.0 直接 AOT 编译为 [`a4d.exe`](examples/a4d/a4d.exe)。上图为 a4d 构建的大象：**39 个图元、27,494 顶点、48,408 三角形、11 种材质**；[`elephant.glb`](examples/a4d/models/elephant.glb) 约 1.25 MB，其配方 [`elephant.a4d`](examples/a4d/models/elephant.a4d) 也可直接编辑。

**这个案例的优势：**

- **Agent 易用**：输入是每行一条 `key=value` 的 `.a4d` 配方，没有 JSON 括号嵌套、引号或转义；`a4d.exe schema` 可打印语法，`validate` 不写文件即可校验，`build --report` 输出单个 JSON 报告（对象/顶点/三角形/材质数和世界包围盒）。错误信息带行号；[`AGENTS.md`](examples/a4d/AGENTS.md)、[配方参考](examples/a4d/docs/RECIPE_FORMAT.md)、[CLI 参考](examples/a4d/docs/CLI_REFERENCE.md) 提供完整工作流与质量检查表。
- **单文件极小**：`a4d.exe` 只有 **239,176 字节（约 234 KiB）**，运行时不需要外部运行时、第三方库、安装器或网络，由 Magic AOT 直接生成原生代码，不是自解压脚本。对比上一版 a3d 的单文件（约 9.4 MB），体积仅约 **1/39**。
- **速度快**：本机实测，`a4d.exe build` 对大象配方完成解析、几何生成、统计并写出 1.25 MB GLB 约 **0.24–0.36 秒**（含进程启动开销）；`validate` 约 0.09 秒。所有几何计算和二进制导出都是编译后的原生代码，没有动态解释器启动和托管对象分配开销。
- **功能完整**：支持 `ellipsoid`、`sphere`、`box`、`capsule`、`cylinder`、`cone`、`torus`、`tube` 八种图元、材质（颜色/粗糙度/金属度/自发光）、欧拉旋转和连续变半径管道（用于大象的象鼻）；输出 GLB、glTF（+`.bin`）、二进制 PLY（带法线和顶点色）、OBJ（+`.mtl`）。
- **产物可验证**：大象 GLB/glTF 通过 Khronos glTF Validator **0 errors / 0 warnings**，四种格式均经 trimesh 独立加载验证。发布哈希与验证摘要见 [`RELEASE.json`](examples/a4d/RELEASE.json)。

快速体验：

```powershell
cd examples\a4d
.\a4d.exe validate models\elephant.a4d
.\a4d.exe build models\elephant.a4d -o my_elephant.glb --report my_report.json
.\a4d.exe build examples\hello_sphere.a4d -o hello.gltf
```

更多说明见 [`examples/a4d/README.md`](examples/a4d/README.md)。从文本解析、几何内核、四种格式导出到 CLI 全部由 Magic 写成，说明 Magic 能承载完整的实用工具；这种小体积的静态原生单文件也非常适合作为 Agent 可下载、可直接调用的命令行工具。

## VS Code

官方 **Magic Language** 扩展提供语法高亮、代码片段、语言服务（诊断、悬停、补全、转到定义、大纲）与调试支持。

### 从 VS Code 插件市场安装（推荐）

在 VS Code 的 **扩展** 视图搜索 **Magic Language** 并安装；也可以使用扩展 ID `magic-lang.magic-language`：

```powershell
code --install-extension magic-lang.magic-language
```

插件市场页面：[Magic Language](https://marketplace.visualstudio.com/items?itemName=magic-lang.magic-language)

### 从 VSIX 离线安装

从 [GitHub Releases](https://github.com/djjty/magic/releases/latest) 下载 [`magic-language-0.5.0.vsix`](https://github.com/djjty/magic/releases/latest/download/magic-language-0.5.0.vsix)，在 VS Code 中打开 **扩展 → … → 从 VSIX 安装…** 并选择该文件；或执行：

```powershell
code --install-extension magic-language-0.5.0.vsix
```

**使用前提**：先按上面的方式安装 Magic 工具链（Windows 二进制安装包已内置 `magic-lsp` / `magic-dap`）；构建原生可执行文件需要 `gcc`；调试需要 `gdb`（Windows 安装包未内置，需另行安装）。打开 `.magic` 文件后语言服务会自动启动；若未自动连接，请按[扩展说明](editors/vscode/README.md)配置 Magic 运行时路径。也可以从命令面板执行 **Magic: Run File** / **Magic: Build File**，或按 **F5** 调试。

扩展开发：打开 `editors/vscode` 后按 **F5**。详见 [`editors/vscode/README.md`](editors/vscode/README.md)。

## 文档

| 文档 | 内容 |
|------|------|
| **[完整使用指南（简体中文）](docs_zh/guide.md)** | 语法、所有权、并发、stdlib、mago、工具链、案例合集 |
| **[语言规范](docs_zh/language_spec.md)** | 设计目标：类型、错误、trait、FFI、1.0 契约 |
| **[已知限制](docs_zh/limitations.md)** | 实测限制、每条对应的报错信息与绕行方案 |
| **[路线图](docs_zh/roadmap.md)** | Gen1/2/3 里程碑与 Magic 1.0 验收清单 |
| [`docs_zh/errors.md`](docs_zh/errors.md) | 双轨错误：Result/Option/? 与 try/except |
| [`docs_zh/traits.md`](docs_zh/traits.md) | Trait 语义与 Send/Sync |
| [`docs_zh/ffi.md`](docs_zh/ffi.md) | C ABI 与用户 `extern` 草案 |
| [`docs_zh/concurrency_plan.md`](docs_zh/concurrency_plan.md) | 并发实现状态（gather/executor/NIO） |
| [`docs_zh/types.md`](docs_zh/types.md) | 类型与字面量规则 |
| [`docs_zh/ownership_design.md`](docs_zh/ownership_design.md) | 所有权设计细节 |
| [`docs_zh/stdlib.md`](docs_zh/stdlib.md) | 标准库 API 参考 |
| [`docs_zh/mago.md`](docs_zh/mago.md) | mago 包管理 |
| [`docs_zh/build.md`](docs_zh/build.md) | AOT 构建 |
| **[RFC 索引](docs_zh/rfcs/README.md)** | 设计 RFC（ADT、trait、Send/unsafe、FFI、async） |
| [RFC 001 — ADT 与 `match`](docs_zh/rfcs/001-adt-and-match.md) | Payload enum、标记联合布局、穷尽性 |
| [RFC 002 — Trait 约束与 `dyn`](docs_zh/rfcs/002-trait-bounds-and-dyn.md) | 泛型约束、静态/动态分发 |
| [RFC 003 — Send/Sync 与 `unsafe`](docs_zh/rfcs/003-send-sync-and-unsafe.md) | 自动 trait、线程边界、unsafe 块 |
| [RFC 004 — FFI 与 ABI](docs_zh/rfcs/004-ffi-abi.md) | `extern fn`、opaque handle、mago `[native]` |
| [RFC 005 — 异步 NIO 与 gather 错误](docs_zh/rfcs/005-async-nio-and-gather-errors.md) | Reactor、socket、gather/`?` 语义 |

## 示例

- [`examples/hello.magic`](examples/hello.magic) — 基础程序
- [`examples/stdlib_tour.magic`](examples/stdlib_tour.magic) — stdlib 组合示例
- [`examples/mago/`](examples/mago/) — mago 库与应用

## 状态说明

Magic 处于积极开发阶段。闭包支持捕获多个值，`spawn` 支持类型化实参和闭包。AOT 构建默认缓存检查后的 IR，并按模块复用普通函数和类的类型检查结果。最可能影响到你的限制：

- **`async` 函数体必须是顺序直线**——不能有 `while`、`for`，或含赋值的 `if`。
- **泛型 `HashMap` / `Set` 支持所有内建哈希与相等类型**，暂不支持自定义类型或公共迭代接口。
- `spawn` 只允许传递 `Send` 状态。`join()` 返回 `int`；`join_status()` 报告工作线程失败，但不跨线程传递异常。
- `#[derive(Copy)]` 仅支持标量记录。具体类可实现 `Drop`；它与 `Copy` 互斥，也不回收引用环。
- HTTPS 需要在构建期选定 TLS 后端；DAP 断点与行号对齐仍有限制。

上述每一条的确切报错与绕行方案都记录在 **[已知限制](docs_zh/limitations.md)** 中。另见 [指南 · 已知限制](docs_zh/guide.md#16-已知限制与路线图) 与完整 [路线图](docs_zh/roadmap.md)。

## License

[MIT](LICENSE) — 发布里程碑见 [路线图](docs_zh/roadmap.md)。
