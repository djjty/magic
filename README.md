**English** | [简体中文](README_ZH.md)

# Magic

**Magic** is an experimental, compiled systems programming language: Python-style syntax, **llvmlite/LLVM** backend, supporting both **JIT interpreted execution** and **AOT native builds** (`magic build`). It features Rust-style **ownership/borrow** checking, **strongly typed full-width numerics**, **`type` metatype reflection**, **spawn/async concurrency**, **mago** package management, and an **LSP/DAP** toolchain.

> Current version: **0.4.0 (experimental)** — **1.0-rc.1** tagged on the same commit for roadmap review — APIs and semantics may still change; evaluate carefully before production use.

## Core Features

| Area | Highlights |
|------|------------|
| Memory safety | Static ownership/borrow checking (move, `ref`/`mut`, `Rc`/`Arc`/`weak`) |
| Type system | `int8`…`int64`, `uint*`, `float32/64`, `bool`, `str`, `list[T]`, user classes |
| Reflection | `type` metatype, `type(x)`, `typeid`, `isinstance`, type aliases |
| Macros | Hygienic local bindings in expression and statement templates; scalar `comptime!` and `type_of!` ([RFC 007](docs/rfcs/007-hygienic-macros.md)) |
| Execution | JIT: `python -m magic file.magic`; AOT: `python -m magic build file.magic` |
| Concurrency | `spawn`/`JoinHandle`, `par for`, `parallel:`, `Channel`/`Mutex`, `async`/`await` |
| Ecosystem | mago package management (`mago.toml` / `.mpg`, semver ranges, transitive deps), 31 stdlib modules |
| Tooling | `magic lint`, `magic fmt`, LSP, DAP (gdb backend) |

## Requirements

- **Python 3.12+**
- **llvmlite** 0.48.x (see `pyproject.toml`)
- **gcc/cc** (AOT linking; also required for native runtime JIT features such as threads/HTTP/hash)
- **gdb** (optional, DAP debugging)

## Installation

```bash
git clone <repo-url> magic
cd magic
pip install -e .
```

After installation, use the `magic`, `mago`, `magic-lsp`, and `magic-dap` entry points, or `python -m magic`.

## 30-Second Quick Start

**1. Write a program** `hello.magic`:

```magic
def main():
    print("Hello, Magic")
    return 0
```

**2. Run with JIT** (compile + execute `main` in the LLVM JIT):

```bash
python -m magic hello.magic
```

**3. Build a native executable** (requires gcc/cc):

```bash
python -m magic build hello.magic -o hello
./hello          # Linux/macOS
hello.exe        # Windows
```

Build artifacts **do not depend on Python** and can be distributed and run directly.

## Common Commands

| Command | Description |
|------|------|
| `python -m magic <file.magic>` | JIT run (defaults to `main` or top-level script) |
| `python -m magic <file> --ir` | Print LLVM IR |
| `python -m magic build <file> -o out` | AOT compile to native executable |
| `python -m magic lint <files...>` | Static lint (unused variables, empty except, etc.) |
| `python -m magic fmt <files...>` | Format (add `--write` to write back) |
| `python -m magic mago <subcmd>` | Package management (same as `mago`) |
| `python -m magic lsp` | Start Language Server (stdio) |
| `python -m magic dap` | Start Debug Adapter (stdio, gdb backend) |
| `mago init` / `install` / `run` / `build` | Project management |

See [`docs/build.md`](docs/build.md) and [`docs/mago.md`](docs/mago.md) for more options.

## VS Code

Official editor support ships as a local extension (syntax, LSP, DAP):

1. Install the Python package: `pip install -e .` (provides `magic-lsp` / `magic-dap`)
2. Build or use the bundled VSIX:

   ```bash
   cd editors/vscode
   npm install && npm run compile && npx @vscode/vsce package
   ```

3. VS Code → **Extensions** → **Install from VSIX…** → select `editors/vscode/magic-0.4.2.vsix`
4. Open a `.magic` file — diagnostics, hover, completion, and outline work automatically; press **F5** to debug (requires gdb)

Optional setting: `magic.pythonPath` — path to Python with `magic` installed (defaults to workspace `.venv` or PATH).

For extension development, open `editors/vscode` and press **F5**. See [`editors/vscode/README.md`](editors/vscode/README.md).

## Documentation

| Document | Contents |
|------|------|
| **[Complete User Guide](docs/guide.md)** | Syntax, ownership, concurrency, stdlib, mago, toolchain, example collection |
| **[Language Specification](docs/language_spec.md)** | Design target: types, errors, traits, FFI, 1.0 contract |
| **[Known Limitations](docs/limitations.md)** | Verified limitations, the error message each one produces, and the workaround |
| **[Roadmap](docs/roadmap.md)** | Gen1/2/3 milestones and Magic 1.0 acceptance checklist |
| [`docs/errors.md`](docs/errors.md) | Dual-track errors: Result/Option/? vs try/except |
| [`docs/traits.md`](docs/traits.md) | Trait semantics and Send/Sync |
| [`docs/ffi.md`](docs/ffi.md) | C ABI and user `extern` draft |
| [`docs/concurrency_plan.md`](docs/concurrency_plan.md) | Concurrency implementation status (gather/executor/NIO) |
| [`docs/types.md`](docs/types.md) | Types and literal rules |
| [`docs/ownership_design.md`](docs/ownership_design.md) | Ownership design details |
| [`docs/stdlib.md`](docs/stdlib.md) | Standard library API reference |
| [`docs/mago.md`](docs/mago.md) | mago package management |
| [`docs/build.md`](docs/build.md) | AOT builds |
| **[RFC Index](docs/rfcs/README.md)** | Design RFCs (ADT, traits, Send/unsafe, FFI, async) |
| [RFC 001 — ADT and `match`](docs/rfcs/001-adt-and-match.md) | Payload enums, tagged union layout, exhaustiveness |
| [RFC 002 — Trait bounds and `dyn`](docs/rfcs/002-trait-bounds-and-dyn.md) | Generic bounds, static/dynamic dispatch |
| [RFC 003 — Send/Sync and `unsafe`](docs/rfcs/003-send-sync-and-unsafe.md) | Auto traits, thread boundaries, unsafe blocks |
| [RFC 004 — FFI and ABI](docs/rfcs/004-ffi-abi.md) | `extern fn`, opaque handles, mago `[native]` |
| [RFC 005 — Async NIO and gather errors](docs/rfcs/005-async-nio-and-gather-errors.md) | Reactor, sockets, gather/`?` semantics |

## Examples

- [`examples/hello.magic`](examples/hello.magic) — Basic program
- [`examples/stdlib_tour.magic`](examples/stdlib_tour.magic) — stdlib tour
- [`examples/mago/`](examples/mago/) — mago libraries and applications

## Status

Magic is under active development. Closures support multiple captures, `spawn`
accepts typed arguments and closures, and AOT builds cache checked IR and
reuse module-level type checks for ordinary functions and classes by default.
The limitations most likely to affect you:

- **`async` bodies must be straight-line** — no `while`, `for`, or `if` with assignments.
- **Generic `HashMap` / `Set` support all built-in hash/equality types**, but not user-defined types or public iteration.
- `spawn` requires `Send` state. `join()` returns `int`; `join_status()` reports worker failure without sending the exception across threads.
- `#[derive(Copy)]` covers scalar records. Concrete classes can implement `Drop`, which is incompatible with `Copy` and does not collect reference cycles.
- HTTPS needs a TLS backend chosen at build time; DAP breakpoints and line alignment remain limited.

Each of these is documented with its exact error message and workaround in **[Known Limitations](docs/limitations.md)**. See also [Guide · Known Limitations](docs/guide.md#16-known-limitations-and-roadmap) and the full [Roadmap](docs/roadmap.md).

## License

[MIT](LICENSE) — see also [Roadmap](docs/roadmap.md) for release milestones.
