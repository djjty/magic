**English** | [简体中文](../docs_zh/build.md)

# magic build — compile to native executable

`magic build` turns a `.magic` source file into a standalone native executable using LLVM AOT compilation and your system C linker.

## Basic usage

```bash
python -m magic.cli build examples/hello.magic
python -m magic.cli build examples/hello.magic -o hello.exe
magic build examples/hello.magic
```

The pipeline is:

1. `compile_file(..., emit_executable=True)` — same checks as `magic <file>`, plus a C `main` entry when needed.
2. `llvmlite` `emit_object` — LLVM IR → `.o` for the chosen target triple.
3. `gcc` / `cc` — link the object file into an executable (static by default).

## Entry points

- If you define `def main():` with no parameters, it becomes the program entry.
- Otherwise, top-level statements are compiled to `__magic_script()` and the backend adds:

  ```c
  int main() { return __magic_script(); }
  ```

You must provide one of these; otherwise compilation fails with a clear error.

## Options

| Flag | Description |
|------|-------------|
| `-o`, `--output` | Output executable path (default: source basename, `.exe` on Windows) |
| `--target` | LLVM target triple (for cross-compilation) |
| `--cc` | Linker command (default: `gcc`, then `cc` on `PATH`) |
| `--static` | Static link (default) |
| `--dynamic` | Dynamic link (omit `-static`) |
| `--keep-object` | Keep the intermediate `.o` file after a successful link |
| `--no-typecheck` | Skip type checking (also skips ownership) |
| `--no-ownership-check` | Skip ownership checking — see the warning below |
| `--allow-rc-cycles` | Downgrade Rc cycle detection to a warning |
| `-O LEVEL` | Optimization level `0`–`3` |
| `--debug` | Emit DWARF debug info and default to `-O0` |

## Optimization and debug info

```bash
magic build app.magic -O2 -o app          # optimize
magic build app.magic --debug -o app      # DWARF info, defaults to -O0
magic build app.magic --debug -O1 -o app  # debug info at -O1
```

`-O` applies to **both** halves of the build: it sets the LLVM optimization level
for the Magic object file and passes the matching `-O` flag to the C compiler for
the runtime sources. With neither flag, LLVM's default level is used and the C
sources are compiled without an explicit `-O`.

`--debug` requests DWARF line and variable information, which is what `gdb` and
the DAP need in order to bind breakpoints. It implies `-O0` unless you pass `-O`
explicitly; optimized builds move and merge code, so breakpoints and stepping get
less reliable as the level rises.

The same two flags are accepted by `mago build`.

> **`--no-ownership-check` disables memory safety entirely.** Use-after-move,
> double-free and dangling borrows are all accepted and compiled. The build says
> so: a warning goes to stderr, the summary reports `this build skipped the
> borrow checker`, and the marker is stamped into the generated module.
> `--no-typecheck` additionally skips type checking and stamps the same marker.
> Restrict both to debugging sessions.

## Cross compilation

Object code is emitted via LLVM for any triple LLVM supports:

```bash
magic build app.magic --target x86_64-unknown-linux-gnu -o app
```

Linking still requires a **cross-compiler** that matches the target. Pass it explicitly:

```bash
magic build app.magic --target aarch64-linux-gnu --cc aarch64-linux-gnu-gcc -o app
```

If no suitable linker is found, the build keeps the `.o` file and prints a manual link command, for example:

```text
manual link: gcc /path/to/out.o -static -o /path/to/out
```

## Runtime vs build-time dependencies

- **Running** the produced executable does not require Python or llvmlite.
- **Building** requires llvmlite (Python) and a working C toolchain (`gcc`/`cc`) on the build machine.
