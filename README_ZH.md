[English](README.md) | **简体中文**

# Magic

**Magic** 是一门实验性、编译型的系统编程语言：Python 风格语法，**llvmlite/LLVM** 后端，支持 **JIT 解释运行**与 **AOT 原生构建**（`magic build`）。具备 Rust 风格**所有权/借用**检查、**强类型全宽度数值**、**`type` 元类型反射**、**spawn/async 并发**、**mago** 包管理，以及 **LSP/DAP** 工具链。

> 当前版本：**0.4.0（实验性）** — 同一提交上标记 **1.0-rc.1** 供路线图评审 — API 与语义仍可能变化，生产环境请谨慎评估。

## 核心特性

| 领域 | 亮点 |
|------|------|
| 内存安全 | 静态所有权/借用检查（move、`ref`/`mut`、`Rc`/`Arc`/`weak`） |
| 类型系统 | `int8`…`int64`、`uint*`、`float32/64`、`bool`、`str`、`list[T]`、用户类 |
| 反射 | `type` 元类型、`type(x)`、`typeid`、`isinstance`、类型别名 |
| 宏 | 局部绑定卫生的表达式与语句模板，标量 `comptime!` 和 `type_of!`（[RFC 007](docs_zh/rfcs/007-hygienic-macros.md)） |
| 运行方式 | JIT：`python -m magic file.magic`；AOT：`python -m magic build file.magic` |
| 并发 | `spawn`/`JoinHandle`、`par for`、`parallel:`、`Channel`/`Mutex`、`async`/`await` |
| 生态 | mago 包管理（`mago.toml` / `.mpg`，semver 范围、传递依赖）、31 个 stdlib 模块 |
| 工具 | `magic lint`、`magic fmt`、LSP、DAP（gdb 后端） |

## 环境要求

- **Python 3.12+**
- **llvmlite** 0.48.x（见 `pyproject.toml`）
- **gcc/cc**（AOT 链接；线程/HTTP/hash 等 native 运行时 JIT 也需要）
- **gdb**（可选，DAP 调试）

## 安装

```bash
git clone <repo-url> magic
cd magic
pip install -e .
```

安装后可使用 `magic`、`mago`、`magic-lsp`、`magic-dap` 入口，或 `python -m magic`。

## 30 秒快速开始

**1. 编写程序** `hello.magic`：

```magic
def main():
    print("Hello, Magic")
    return 0
```

**2. JIT 运行**（编译 + 在 LLVM JIT 中执行 `main`）：

```bash
python -m magic hello.magic
```

**3. 构建原生可执行文件**（需 gcc/cc）：

```bash
python -m magic build hello.magic -o hello
./hello          # Linux/macOS
hello.exe        # Windows
```

构建产物**不依赖 Python**，可直接分发运行。

## 常用命令

| 命令 | 说明 |
|------|------|
| `python -m magic <file.magic>` | JIT 运行（默认执行 `main` 或顶层脚本） |
| `python -m magic <file> --ir` | 打印 LLVM IR |
| `python -m magic build <file> -o out` | AOT 编译为原生可执行 |
| `python -m magic lint <files...>` | 静态 lint（未使用变量、空 except 等） |
| `python -m magic fmt <files...>` | 格式化（加 `--write` 写回） |
| `python -m magic mago <subcmd>` | 包管理（同 `mago`） |
| `python -m magic lsp` | 启动 Language Server（stdio） |
| `python -m magic dap` | 启动 Debug Adapter（stdio，gdb 后端） |
| `mago init` / `install` / `run` / `build` | 项目管理 |

更多选项见 [`docs_zh/build.md`](docs_zh/build.md) 与 [`docs_zh/mago.md`](docs_zh/mago.md)。

## VS Code

官方编辑器扩展（语法高亮、LSP、DAP）以本地 `.vsix` 形式提供：

1. 安装 Python 包：`pip install -e .`（提供 `magic-lsp` / `magic-dap`）
2. 构建或使用仓库内 VSIX：

   ```bash
   cd editors/vscode
   npm install && npm run compile && npx @vscode/vsce package
   ```

3. VS Code → **扩展** → **从 VSIX 安装…** → 选择 `editors/vscode/magic-0.4.2.vsix`
4. 打开 `.magic` 文件 — 自动启用诊断、悬停、补全与大纲；按 **F5** 调试（需 gdb）

可选设置：`magic.pythonPath` — 已安装 `magic` 的 Python 路径（默认探测工作区 `.venv` 或 PATH）。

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
