**English** | [简体中文](../../docs_zh/rfcs/004-ffi-abi.md)

# RFC 004: Foreign Function Interface and ABI

- **Status:** Draft
- **Authors:** Magic design team
- **Date:** 2026-07-24

## Summary

This RFC specifies user **`extern fn`** declarations, a **C-representable type whitelist**, **error handling across ABI** (int codes, never `Result`), **mago `[native]`** JIT/AOT linking, **Windows `cdecl`**, and **ABI stability tiers**. It recommends **opaque handles first** over publishing `magic_abi.h`, aligning with [`docs/ffi.md`](../ffi.md) and the Gen3 stub in `extern_lower.py`.

## Motivation

Magic 0.4.0 exposes C only through compiler intrinsics (`magic/builtins.py`, `magic/csrc/*.c`). Users cannot declare `extern fn`. Gen3 / Magic 1.0 requires:

1. User-controlled FFI for libraries and OS APIs.
2. mago packages with `[native]` C sources auto-linked (`build.py` `link_extra_c_objects`).
3. Predictable ABI rules without locking unstable Magic heap layouts.
4. Clear JIT vs AOT linking story for native packages.

## Detailed design

### Recommendation: opaque handles first

| Approach | MVP decision |
|----------|--------------|
| **`magic_abi.h` with struct layouts** | Defer to Tier 2 stability |
| **Opaque handles (`magic_handle_t*`)** | **Recommended MVP** |

Rationale: `str`, `list[T]`, and user classes have heap layouts that evolve. FFI should pass:

- Scalars (`int32`, `float64`, pointers)
- Opaque `void*` handles with C helpers in `magic/csrc/magic_handle.c` (new)
- Explicit `(ptr, len)` pairs for bytes

Tier 1 stable: function pointers and integers. Tier 2: documented structs in optional header after 1.0.

### C-representable type whitelist

| Magic type | FFI allowed | C mapping |
|------------|-------------|-----------|
| `int8` … `int64`, `uint*` | ✅ | Fixed-width integers |
| `float32`, `float64` | ✅ | IEEE floats |
| `bool` | ✅ | `i8` 0/1 |
| `char`, `byte` | ✅ | `i8` / `u8` |
| `*T` / `*byte` | ✅ (unsafe) | C pointer |
| `fn(T...) -> R` | ✅ | Function pointer, C calling convention |
| `str`, `list`, `class` | ❌ by value | Use handles or `(ptr, len)` |
| `Option`/`Result` | ❌ | Construct on Magic side after call |
| `ref T` | ❌ at boundary | Pass pointer explicitly |

### `extern fn` syntax

```magic
extern fn libc_strlen(s: *byte) -> int

extern fn mylib_open(path: *byte, out_err: *int32) -> *byte   # opaque handle

def main() -> int:
    n: int = unsafe {
        return libc_strlen("hello")
    }
    return 0
```

Optional attributes (Phase 2):

```magic
extern "C" fn foo(...) -> int
extern link("userlib") fn bar(...) -> int
```

**Lowering:** `extern_lower.py` retains declarations on `Program` for codegen external linkage; symbol name defaults to Magic name unless `link_name` attribute set.

### Error never crosses ABI

| Pattern | Usage |
|---------|-------|
| Return `int` status (0 = ok) | C-style |
| Out-parameter `*int32 err` | Richer codes |
| Output via out-pointer | `*byte` handle |

Magic wrapper:

```magic
def open_file(path: str) -> Result[Handle, int]:
    err: int = 0
    h: *byte = unsafe { mylib_open(path_ptr, &err) }
    if err != 0:
        return Err(err)
    return Ok(Handle(h))
```

**Never** pass `Result[T,E]` or `Option[T]` by value across FFI.

### mago `[native]` JIT/AOT link story

`mago.toml`:

```toml
[package]
name = "mylib"
version = "0.1.0"

[native]
sources = ["csrc/*.c"]
link = ["-lm"]
```

**AOT pipeline** (`build.py`):

1. Compile Magic → LLVM IR → object.
2. `link_magic_runtime_objects` — required runtime modules.
3. `link_extra_c_objects` — package `[native]` sources.
4. Link executable with gcc/clang; Windows adds `-lws2_32` etc.

**JIT pipeline:**

1. JIT compile Magic IR.
2. Load runtime `.so/.dll` (existing `jit_runner.py`).
3. **Open:** dynamically load package native `.so` built alongside — must match exported `extern` symbols.
4. MVP: require pre-built native artifact in package; document reload limitations.

### Windows `cdecl`

| Platform | Convention |
|----------|--------------|
| Linux / macOS / Windows MinGW | **C default (`cdecl`)** |
| `__stdcall` / `fastcall` | Not exposed at MVP |

Magic-generated `extern fn` uses platform C default. Callbacks registered with C runtime use same convention (`magic/csrc/magic_callback.c`).

### ABI stability tiers

| Tier | Contents | Stability promise |
|------|----------|-------------------|
| **T0 — internal** | Compiler intrinsics, RC headers | Unstable |
| **T1 — FFI MVP** | Integers, floats, pointers, `fn` ptrs, opaque handles | Stable within major semver |
| **T2 — documented** | Optional `magic_abi.h` struct layouts | Minor semver with deprecation |
| **T3 — full objects** | Stable `magic_str_t` etc. | Post-1.0 |

### Codegen outline

1. Parse `extern_decl` → record in program extern table.
2. Declare LLVM `declare i32 @libc_strlen(i8*)` without body.
3. Magic-side calls emit `call @libc_strlen` inside unsafe blocks.
4. Linker resolves against libc / user objects.
5. Missing symbol → link-time error with mago hint.

### Ownership and safety

| Rule | |
|------|--|
| Pointers from C | `unsafe` only |
| Move types by value | Forbidden at MVP |
| `Send` on callbacks | Required for thread entry (RFC 003) |
| Drop of opaque handle | Magic-side API calls C destroy function |

## Alternatives considered

| Alternative | Rejected because |
|-------------|------------------|
| Publish full `magic_abi.h` at MVP | Layout churn before 1.0 |
| Python embedding FFI | Out of scope per [`ffi.md`](../ffi.md) |
| `Result` in ABI with stable tag | Couples error model to C layout |
| stdcall default on Windows | MinGW/gcc ecosystem uses cdecl |

## Migration / compatibility

- Intrinsics remain; user `extern` is additive.
- mago packages without `[native]` unchanged.
- First stable tier T1 documented in release notes; breaking T1 requires major bump.

## Test plan

| Test | Acceptance criteria |
|------|---------------------|
| `tests/test_extern_decl.py` (new) | Parse + typecheck extern |
| `tests/test_extern_link_aot.py` (new) | AOT links C shim, calls strlen-like |
| `tests/test_mago_native.py` (new) | `[native]` object linked in mago build |
| `tests/test_ffi_no_result.py` (new) | Reject Result in extern signature |
| Windows CI | cdecl call to Winsock/CRT helper |
| JIT smoke | Optional: load prebuilt native .so |

- **Status:** Implemented

## Status checklist (2026-07-24)

- [x] `extern_lower` C-representable whitelist
- [x] Reject Option/Result in extern signatures
- [x] mago `[native]` AOT link integration test (`tests/test_mago.py`)

## Open questions

1. **`link_name` attribute syntax** — `@link("strlen")` vs keyword?
2. **JIT dynamic load of mago native** — dlopen in-process vs require AOT?
3. **Varargs extern** — defer or support `...`?
4. **wchar / Windows UTF-16** — parallel `*u16` path?

## References

- [`docs/ffi.md`](../ffi.md) — design contract
- [`magic/extern_lower.py`](../../magic/extern_lower.py) — Gen3 stub
- [`magic/build.py`](../../magic/build.py) — AOT link, `link_extra_c_objects`
- [`magic/builtins.py`](../../magic/builtins.py) — intrinsics today
- [`docs/build.md`](../build.md) — AOT pipeline
- [`docs/mago.md`](../mago.md) — package manifest
- [`docs/errors.md`](../errors.md) — Result/Option ABI boundary
- [`docs/roadmap.md`](../roadmap.md) Gen3
