[English](../docs/build.md) | **简体中文**

# magic build - 编译为原生可执行文件

`magic build` 通过 LLVM AOT 编译与系统 C 链接器，将 `.magic` 源文件变为独立原生可执行文件。

## 基本用法

```bash
python -m magic.cli build examples/hello.magic
python -m magic.cli build examples/hello.magic -o hello.exe
magic build examples/hello.magic
```

流程如下：

1. 准备 LLVM IR：检查与 `magic <file>` 相同，必要时附加 C `main` 入口；输入相同时复用缓存的 IR。
2. `llvmlite` 的 `emit_object` - LLVM IR 到目标 triple 对应的 `.o`。
3. `gcc` / `cc` - 将目标文件链接为可执行文件（默认静态链接）。

## 入口点

- 若定义了无参数的 `def main():`，它成为程序入口。
- 否则，顶层语句编译为 `__magic_script()`，后端会添加：

  ```c
  int main() { return __magic_script(); }
  ```

必须提供二者之一；否则编译失败并给出明确错误。

## 选项

| 标志 | 说明 |
|------|------|
| `-o`, `--output` | 输出可执行文件路径（默认：源文件 basename，Windows 下为 `.exe`） |
| `--target` | LLVM 目标 triple（用于交叉编译） |
| `--cc` | 链接器命令（默认：`gcc`，否则 PATH 中的 `cc`） |
| `--static` | 静态链接（默认） |
| `--dynamic` | 动态链接（省略 `-static`） |
| `--keep-object` | 链接成功后保留中间 `.o` 文件 |
| `--no-typecheck` | 跳过类型检查（同时跳过所有权检查） |
| `--no-ownership-check` | 跳过所有权检查——见下方警告 |
| `--allow-rc-cycles` | 将 Rc 环检测降级为警告 |
| `--cache` / `--no-cache` | 开启（默认）或关闭 Magic 前端缓存 |
| `-O LEVEL` | 优化级别 `0`–`3` |
| `--debug` | 生成 DWARF 调试信息，并默认使用 `-O0` |

## 优化与调试信息

```bash
magic build app.magic -O2 -o app          # 优化
magic build app.magic --debug -o app      # DWARF 信息，默认 -O0
magic build app.magic --debug -O1 -o app  # 在 -O1 下带调试信息
```

`-O` 会同时作用于构建的**两半**：它设置 Magic 目标文件的 LLVM 优化级别，并把对应的 `-O` 参数传给编译运行时 C 源码的编译器。两个标志都不给时，LLVM 使用默认级别，C 源码不带显式 `-O`。

`--debug` 请求 DWARF 行号与变量信息，这是 `gdb` 与 DAP 绑定断点所必需的。除非你显式指定 `-O`，它隐含 `-O0`；优化构建会移动与合并代码，级别越高断点与单步就越不可靠。

`mago build` 接受同样的两个标志。

## 构建缓存

`magic build` 和 `mago build` 将按内容寻址的产物存入项目根目录的 `.magic-cache/`（独立入口文件使用同级目录）。出现 `build cache hit` 时，会跳过类型检查、所有权检查和 LLVM IR 生成。源文件内容、解析到的依赖路径与依赖边、编译器和 LLVM 版本、目标平台、调试及检查选项都参与失效判断。

IR 未命中时，普通构建可以复用源文件与依赖接口均未变化的模块中已检查的函数体、方法体。接口指纹覆盖函数签名、类字段和方法签名、trait、枚举变体、常量类型和值等声明。仅修改依赖的函数体时，只重新检查该模块；签名变化还会使下游模块失效。构建摘要显示 `checked module hits: N` 和 `rechecked modules: M`。IR 未命中时仍会全图注册符号、检查所有权并生成 LLVM IR。

宏、泛型、trait/impl、枚举、异步函数、extern 声明、通配符导入和顶层语句所在的依赖图，在 IR 未命中时回退到全图类型检查。调试构建、`--allow-rc-cycles` 和检查缓存不可用时也回退。该前端缓存不包含 LLVM 目标文件生成、C 编译或最终链接。可删除 `.magic-cache/` 回收空间；mago 打包时不会包含该目录。

构建摘要中的 `monomorphizations: N` 统计唯一的泛型类与函数实例，而不是调用点数量。

> **`--no-ownership-check` 会完全关闭内存安全。** use-after-move、double-free、悬垂借用都会被接受并编译。构建过程会明确告知：stderr 打印警告，摘要中报告 `this build skipped the borrow checker`，并把该标记埋入生成的模块。`--no-typecheck` 还会额外跳过类型检查，并埋入同一个标记。两者都请限制在调试会话中使用。

## 交叉编译

目标代码通过 LLVM 为任意 LLVM 支持的 triple 生成：

```bash
magic build app.magic --target x86_64-unknown-linux-gnu -o app
```

链接仍需要与目标匹配的**交叉编译器**。请显式指定：

```bash
magic build app.magic --target aarch64-linux-gnu --cc aarch64-linux-gnu-gcc -o app
```

若找不到合适的链接器，构建会保留 `.o` 文件并打印手动链接命令，例如：

```text
manual link: gcc /path/to/out.o -static -o /path/to/out
```

## 运行时与构建时依赖

- **运行**生成的可执行文件不需要 Python 或 llvmlite。
- **构建**需要 llvmlite（Python）以及构建机器上可用的 C 工具链（`gcc`/`cc`）。