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

1. Prepare LLVM IR — same checks as `magic <file>`, plus a C `main` entry when needed; reuse cached IR when inputs match.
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
| `--cache` / `--no-cache` | Enable (default) or disable the Magic frontend cache |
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

## Build cache

`magic build` and `mago build` store content-addressed artifacts in
`.magic-cache/` under the project root (or beside a standalone entry file). On
`build cache hit`, type checking, ownership checking and LLVM IR generation
are skipped. Source contents, resolved dependency paths and edges, compiler
and LLVM versions, target, debugging, and checking options participate in
invalidation.

On an IR cache miss, a regular build can reuse a module's checked function and
method bodies if its source and dependency interfaces are unchanged. Interface
fingerprints cover declarations such as function signatures, class fields and
methods, traits, enum variants, and constant types and values. A dependency's
function-body edit only rechecks that module; a signature edit also invalidates
its dependents. The build summary reports `checked module hits: N` and
`rechecked modules: M`. Symbol registration, ownership checking and LLVM IR
generation still run on an IR miss.

Graphs using macros, generics, traits/impls, enums, async functions, extern
declarations, wildcard imports or top-level statements use full graph type
checking on an IR miss, as do debug builds and `--allow-rc-cycles` builds.
Unusable checked module artifacts also fall back to a full check. LLVM object
emission, C compilation and final linking are not cached by this frontend
cache. Delete `.magic-cache/` to reclaim its space; it is not included in
mago packages.

The summary prints `monomorphizations: N`, counting unique specialized generic
classes and functions, not each call site.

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
