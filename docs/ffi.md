**English** | [简体中文](../docs_zh/ffi.md)

# Magic Foreign Function Interface (FFI)

> Design contract: **2026-07-24** (interview R6)  
> See also: [`language_spec.md`](language_spec.md) §7, [`roadmap.md`](roadmap.md) Gen3, [`mago.md`](mago.md)

Magic **0.2.0** exposes C only through compiler-maintained **intrinsics** (`magic/builtins.py`, `magic/csrc/*.c`). **Gen3 / 1.0** adds user **`extern fn`** declarations and **mago `[native]`** package linking.

---

## 1. Design Summary

| Aspect | Decision |
|--------|----------|
| User FFI scope | **C ABI** + **mago `[native]`** (package `csrc/*.c` auto-linked) |
| Python embedding | **Out of scope** for 1.0 |
| ABI stability | **Deferred** until extern MVP lands (header vs opaque handles) |
| Calling convention | **C default** (`cdecl`); platform-specific variants TBD |
| Timeline | **Gen3** — required for Magic 1.0 acceptance checklist |

---

## 2. Current (0.2.0)

### 2.1 Compiler intrinsics

The compiler links selected C symbols at build/JIT time:

```
magic/csrc/magic_thread.c   — pthread / Win32 threads
magic/csrc/magic_http.c     — blocking HTTP (partial)
magic/csrc/magic_fs.c       — filesystem
...
```

Users **cannot** write:

```magic
# NOT supported in 0.2.0
extern fn strlen(s: *byte) -> int
```

Adding a new libc API today requires editing Python (`builtins.py`, `runtime.py`) and C sources.

### 2.2 Type layout (informal)

| Magic type | C-side reality (today) |
|------------|------------------------|
| `int32` / `int64` | Fixed-width integers |
| `str` | Heap object; **no stable public header** |
| `list[T]` | Heap object; **no stable public header** |
| `class` | Heap object with vtable-like drop dispatch |
| `fn(T)->R` | Function pointer (`i8*` or typed) |

Cross-boundary layout is **not** documented for external consumers yet.

---

## 3. Planned (1.0 — Gen3)

### 3.1 User `extern fn` (syntax draft)

```magic
extern fn libc_strlen(s: *byte) -> int

def main() -> int:
    n: int = libc_strlen("hello")
    return n
```

**Draft rules (subject to implementation):**

- Only **C-compatible** parameter/return types at MVP: integers, floats, pointers, `fn` pointers.
- **`ref str` across FFI**: likely **forbidden** at MVP — use `*byte` + explicit length or documented `magic_str_t*` handle.
- **`unsafe` blocks** may be required for pointer operations.
- Link name defaults to Magic symbol; optional `link "c"` / `link "userlib"` attribute TBD.

### 3.2 mago `[native]` packages

`mago.toml` manifest (draft):

```toml
[package]
name = "mylib"
version = "0.1.0"

[native]
sources = ["csrc/*.c"]
# link = ["-lm"]   # optional extra flags
```

On `mago build` / `magic build`:

1. Compile package `csrc/*.c` to object files.
2. Link with Magic AOT output (and JIT-load runtime `.so` where applicable).
3. Expose Magic `extern` declarations matching C symbols.

**Open**: JIT dynamic loading of package native code — must be validated alongside AOT.

### 3.3 Error handling across FFI

| Approach | Notes |
|----------|-------|
| Return `int` error code | Simplest for C callees |
| Out-parameter struct | Magic-side `Result` constructed after call |
| Never cross `Result` ABI directly | Avoid layout coupling until `magic_abi.h` exists |

See [`errors.md`](errors.md) for language-level error model.

### 3.4 ABI documentation (deferred)

Candidates for post-MVP stabilization:

| Option | Pros | Cons |
|--------|------|------|
| **`magic_abi.h`** | Stable struct layouts for str/list | Commitment burden |
| **Opaque handles only** | Flexible evolution | More boilerplate |

Decision deferred until first user `extern` ships.

---

## 4. Platform Notes

| Platform | Considerations |
|----------|----------------|
| **Linux / macOS** | `cdecl`; link `-lpthread` etc. via build flags |
| **Windows (MinGW)** | Static vs dynamic link order; `-lws2_32` for sockets |
| **`__stdcall`** | Not exposed at MVP; C default only |

AOT builds use gcc/clang-compatible linking (see [`build.md`](build.md)).

---

## 5. Ownership and Safety

| Rule | Rationale |
|------|-----------|
| Pointers from C are **`unsafe`** | Compiler cannot track lifetimes |
| Move types do not cross FFI by value at MVP | Layout + drop responsibility unclear |
| `Send` for FFI callbacks | Thread entry points must be `Send` when used with `spawn` |

---

## 6. Open Items (deferred per plan)

| Topic | Status |
|-------|--------|
| Stable C header vs opaque handles | Defer to extern MVP |
| `ref str` / `str*` ABI | Document at MVP |
| Windows calling conventions beyond C | TBD |
| JIT + mago `[native]` dynamic load | Must be tested before 1.0 |

---

## Related Documents

| Document | Content |
|----------|---------|
| [`language_spec.md`](language_spec.md) | Modules, extern, mago |
| [`roadmap.md`](roadmap.md) | Gen3 G3-3, G3-4 |
| [`mago.md`](mago.md) | Package manifest today |
| [`build.md`](build.md) | AOT link pipeline |
| [`traits.md`](traits.md) | `Send`/`Sync` for callbacks |
| [`concurrency_plan.md`](concurrency_plan.md) | C callback POC (`magic_callback.c`) |
