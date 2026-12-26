<p align="center">
  <img src="assets/magic-banner.png" alt="Magic — a magical programming language" width="900">
</p>

**English** | [简体中文](README_ZH.md)

# Magic

**Magic** is an experimental, compiled systems programming language: clean indentation-based syntax, an **LLVM** backend, supporting both **JIT interpreted execution** and **AOT native builds** (`magic build`). It features Rust-style **ownership/borrow** checking, **strongly typed full-width numerics**, **`type` metatype reflection**, **spawn/async concurrency**, **mago** package management, and an **LSP/DAP** toolchain.

> Current version: **0.5.0 (experimental)** — APIs and semantics may still change; evaluate carefully before production use.

## Core Features

| Area | Highlights |
|------|------------|
| Memory safety | Static ownership/borrow checking (move, `ref`/`mut`, `Rc`/`Arc`/`weak`) |
| Type system | `int8`…`int64`, `uint*`, `float32/64`, `bool`, `str`, `list[T]`, user classes |
| Reflection | `type` metatype, `type(x)`, `typeid`, `isinstance`, type aliases |
| Macros | Hygienic local bindings in expression and statement templates; scalar `comptime!` and `type_of!` ([RFC 007](docs/rfcs/007-hygienic-macros.md)) |
| Execution | JIT: `magic file.magic`; AOT: `magic build file.magic` |
| Concurrency | `spawn`/`JoinHandle`, `par for`, `parallel:`, `Channel`/`Mutex`, `async`/`await` |
| Ecosystem | mago package management (`mago.toml` / `.mpg`, semver ranges, transitive deps), 31 stdlib modules |
| Tooling | `magic lint`, `magic fmt`, LSP, DAP (gdb backend) |

## Requirements

The **Windows binary installer** bundles the complete runtime and toolchain; nothing separate is needed. These requirements apply only to **source installation**:

- **`gcc/cc`** (AOT linking; also required for native runtime JIT features such as threads/HTTP/hash)
- **`git` and `pixi`** (to fetch the source and prepare the reproducible development environment)
- **`gdb`** (optional, DAP debugging)

## Installation

Choose **binary installation** (recommended for Windows users; no compiler or runtime setup required) or **source installation** (developers/contributors).

### Binary installation (Windows x64, recommended)

Download [`Magic-0.5.0-windows-x64-setup.exe`](https://github.com/djjty/magic/releases/latest/download/Magic-0.5.0-windows-x64-setup.exe) from this repository's [GitHub Releases](https://github.com/djjty/magic/releases/latest) and run the installer. It is a ~61 MB per-user installer that defaults to `%LOCALAPPDATA%\Programs\Magic`. It needs **no administrator rights and no preinstalled LLVM, GCC, or other runtime**.

The bundle contains Magic 0.5.0, `mago`, `magic-lsp`, `magic-dap`, the complete LLVM/JIT runtime components, and a trimmed MinGW-w64 GCC 8.1.0. JIT native runtimes and `magic build` use the bundled compiler, so your system toolchain is neither required nor modified.

Open a **new terminal** after installation (or use the `Magic Command Prompt` Start Menu shortcut):

```powershell
where.exe magic
magic --version          # magic 0.5.0
mago                     # show package-manager usage
```

You can now use `magic` and `mago` directly, with no extra launcher or environment-variable setup. Uninstall from Settings → Apps or the Start Menu's `Uninstall Magic 0.5.0`; installation and uninstallation maintain your per-user `PATH`. The installer is unsigned, so if SmartScreen warns on first launch, verify the SHA-256 against `SHA256SUMS.txt` before continuing. If launching from a restricted, sandboxed, or synced folder reports `Unable to execute file in the temporary directory ... Error 5`, first copy the installer to an ordinary local folder such as the Desktop or `%TEMP%`.

For full details (silent install, uninstall, relocation, troubleshooting, hashes) see [`docs_zh/installer.md`](docs_zh/installer.md).

### Source installation (developers/contributors)

Requires `git`, `pixi`, and `gcc/cc`; `gdb` is optional. Use `pixi install` to prepare the development environment declared by the repository:

```powershell
git clone https://github.com/djjty/magic.git
cd magic
pixi install
pixi run magic --version
```

In source mode, run `pixi run magic ...` and `pixi run mago ...`. Use `pixi shell` if you want the commands available directly in your current shell.

## 30-Second Quick Start

> Binary-install users can run the commands below directly; source-install users should prefix them with `pixi run` (for example, `pixi run magic hello.magic`).

**1. Write a program** `hello.magic`:

```magic
def main():
    print("Hello, Magic")
    return 0
```

**2. Run with JIT** (compile + execute `main` in the LLVM JIT):

```powershell
magic hello.magic
```

**3. Build a native executable** (requires gcc/cc; the Windows binary installer bundles it):

```powershell
magic build hello.magic -o hello
./hello          # Linux/macOS
./hello.exe        # Windows
```

Build artifacts are **standalone native executables** with no external runtime dependency, and can be distributed and run directly.

## Common Commands

For source installations, prefix the `magic` / `mago` commands with `pixi run` (for example, `pixi run magic lint src`).

| Command | Description |
|------|------|
| `magic <file.magic>` | JIT run (defaults to `main` or top-level script) |
| `magic <file> --ir` | Print LLVM IR |
| `magic build <file> -o out` | AOT compile to native executable |
| `magic lint <files...>` | Static lint (unused variables, empty except, etc.) |
| `magic fmt <files...>` | Format (add `--write` to write back) |
| `magic mago <subcmd>` | Package management (same as `mago`) |
| `magic lsp` | Start Language Server (stdio) |
| `magic dap` | Start Debug Adapter (stdio, gdb backend) |
| `mago init` / `install` / `run` / `build` | Project management |

See [`docs/build.md`](docs/build.md) and [`docs/mago.md`](docs/mago.md) for more options.

## Case Study: a4d — an Agent-Friendly 3D Modeling Tool Written in Pure Magic

![Elephant built with a4d](examples/a4d/models/elephant.preview.png)

[`examples/a4d/`](examples/a4d/) is a complete, runnable case study: a 3D modeling CLI **implemented only in the Magic language**. It turns a compact `.a4d` recipe into real triangle meshes and exports GLB, glTF, PLY, and OBJ. The entire implementation is a single ~2,000-line Magic source file, [`src/a4d.magic`](examples/a4d/src/a4d.magic), compiled by Magic 0.5.0 directly to native [`a4d.exe`](examples/a4d/a4d.exe). The image above is the elephant built from the included recipe: **39 primitives, 27,494 vertices, 48,408 triangles, and 11 materials**. Its [`elephant.glb`](examples/a4d/models/elephant.glb) is about 1.25 MB, and the recipe [`elephant.a4d`](examples/a4d/models/elephant.a4d) is fully editable.

**Why this case stands out:**

- **Agent-friendly by design**: the input is a line-oriented `.a4d` format of `key=value` records with no nested JSON, quoting, or escaping. `a4d.exe schema` prints the grammar, `validate` checks a recipe without writing files, and `build --report` emits one JSON report with object/vertex/triangle/material counts and world bounds. Errors include line numbers. [`AGENTS.md`](examples/a4d/AGENTS.md), the [recipe reference](examples/a4d/docs/RECIPE_FORMAT.md), and the [CLI reference](examples/a4d/docs/CLI_REFERENCE.md) provide a complete workflow and QA checklist.
- **Tiny single executable**: `a4d.exe` is only **239,176 bytes (~234 KiB)**. It needs no external runtime, third-party libraries, installer, or network access; Magic AOT emits native code directly—it is not a self-extracting script. Compared with the earlier a3d single executable (~9.4 MB), it is about **1/39 the size**.
- **Fast**: on this machine, `a4d.exe build` parses the elephant recipe, generates its geometry, computes statistics, and writes the 1.25 MB GLB in about **0.24–0.36 seconds** including process startup; `validate` takes about 0.09 seconds. Geometry generation and binary export are compiled native code, with no dynamic interpreter startup or managed-object allocation overhead.
- **Complete feature set**: eight primitives (`ellipsoid`, `sphere`, `box`, `capsule`, `cylinder`, `cone`, `torus`, `tube`), materials (color/roughness/metallic/emissive), Euler rotations, and a smooth variable-radius swept tube (used for the elephant's trunk). Output formats are GLB, glTF (+`.bin`), binary PLY (normals and vertex colors), and OBJ (+`.mtl`).
- **Verifiable output**: the elephant GLB/glTF pass the Khronos glTF Validator with **0 errors / 0 warnings**, and all four formats were loaded independently with trimesh. Release hashes and verification notes are in [`RELEASE.json`](examples/a4d/RELEASE.json).

Try it:

```powershell
cd examples\a4d
.\a4d.exe validate models\elephant.a4d
.\a4d.exe build models\elephant.a4d -o my_elephant.glb --report my_report.json
.\a4d.exe build examples\hello_sphere.a4d -o hello.gltf
```

See [`examples/a4d/README.md`](examples/a4d/README.md) for the full project guide. From text parsing and the geometry kernel to four export formats and the CLI, everything is written in Magic—showing that the language can carry a complete practical tool. A tiny static native executable like this is also well suited to being downloaded and invoked directly by an Agent.

## VS Code

The official **Magic Language** extension provides syntax highlighting, snippets, language services (diagnostics, hover, completion, go-to-definition, outline), and debugging support.

### Install from the VS Code Marketplace (recommended)

Search for **Magic Language** in the VS Code **Extensions** view, or install extension ID `magic-lang.magic-language`:

```powershell
code --install-extension magic-lang.magic-language
```

Marketplace page: [Magic Language](https://marketplace.visualstudio.com/items?itemName=magic-lang.magic-language)

### Install from a VSIX (offline)

Download [`magic-language-0.5.0.vsix`](https://github.com/djjty/magic/releases/latest/download/magic-language-0.5.0.vsix) from [GitHub Releases](https://github.com/djjty/magic/releases/latest), then in VS Code open **Extensions → … → Install from VSIX…** and select the file; or run:

```powershell
code --install-extension magic-language-0.5.0.vsix
```

**Prerequisites**: install the Magic toolchain first using the instructions above (the Windows binary installer includes `magic-lsp` and `magic-dap`); building native executables requires `gcc`; debugging requires `gdb` (not bundled with the Windows installer). Open a `.magic` file and the language server starts automatically; if it does not connect, follow the [extension guide](editors/vscode/README.md) to point it at a Magic runtime. You can also run **Magic: Run File** / **Magic: Build File** from the Command Palette, or press **F5** to debug.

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
