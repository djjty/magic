**English** | [简体中文](../../docs_zh/rfcs/003-send-sync-and-unsafe.md)

# RFC 003: `Send`, `Sync`, and `unsafe`

- **Status:** Draft
- **Authors:** Magic design team
- **Date:** 2026-07-24

## Summary

This RFC specifies **auto-trait derivation** for `Send` and `Sync`, **`unsafe impl` overrides**, **`unsafe { }` block semantics**, and thread-boundary rules for **`spawn`**, **channels**, **FFI callbacks**, and **closure environments**. It formalizes rules already partially implemented in `typechecker.py` and documented in [`docs/traits.md`](../traits.md), [`docs/errors.md`](../errors.md), and [`docs/concurrency_plan.md`](../concurrency_plan.md).

## Motivation

Magic enforces simplified Send checks today:

- `Channel.send(T)` and `spawn` require `T: Send` (whitelist + field rules in `magic/types.py`).
- `Rc[T]` is **forbidden** across threads (`test_arc_send.py`).
- `unsafe impl Send for Type` is parsed and recorded (`test_gen2.py`).

Full Magic 1.0 needs:

1. Auto-trait inference with opt-out via `!Send` fields (Phase 2) or manual unsafe.
2. `Sync` for shared references via `Arc`/`Mutex`.
3. Defined `unsafe` block semantics for FFI and manual Send proofs.
4. Closure capture Send checking when closures ship.

## Detailed design

### Auto trait derivation

**Send:** A type `T` is `Send` if all owned fields are `Send`, recursively.

**Sync:** A type `T` is `Sync` if `&T` is `Send` — typically all fields are `Sync`, or interior mutability via `Mutex`.

**Auto traits:**

| Trait | Auto? | Override |
|-------|-------|----------|
| `Send` | Yes — structural | `unsafe impl Send for T` |
| `Sync` | Yes — structural | `unsafe impl Sync for T` |

**Built-in rules** (extend `is_send_type` in `types.py`):

| Type | Send | Sync |
|------|------|------|
| All numerics, `bool`, `char`, `byte`, `type` | ✅ | ✅ |
| `fn(...)` (non-capturing) | ✅ | ✅ |
| `str`, `list[T]` | ✅ if `T: Send` | ✅ if `T: Sync` |
| User `class` | ✅ if all fields Send | ✅ if all fields Sync |
| `Rc[T]` | ✅ single-thread only | ✅ single-thread only |
| `Arc[T]` | ✅ if `T: Send + Sync` | ✅ if `T: Send + Sync` |
| `Mutex[T]` | ❌ (not Copy/Move freely) | ✅ when `T: Send` |
| Raw pointers `*T` | ❌ default | ❌ default |

**Cross-thread forbid for `Rc`:** Compile error at `Channel.send`, `spawn` argument, or `Arc` from `Rc` conversion (none allowed).

### `unsafe impl` override

Syntax (existing):

```magic
unsafe impl Send for RawHandle:
    pass
```

Rules:

1. Only auto traits (`Send`, `Sync`) at MVP.
2. Compiler does **not** verify safety — programmer attestation.
3. Overrides apply after structural check fails.
4. Document required invariants in source comment (lint warning if missing).

### `unsafe { }` block semantics

```magic
unsafe {
    ptr_store(p, 42)
}
```

| Aspect | Rule |
|--------|------|
| **Scope** | Statements and expressions inside block |
| **Checks relaxed** | Raw pointer deref, FFI calls, manual Send proof helpers |
| **Checks retained** | Ownership move/borrow (unless explicitly unsafe API) |
| **Nesting** | Allowed; inner unsafe redundant but permitted |
| **Expression form** | `x = unsafe { ... }` returns last expression value |
| **`unsafe fn`** | Deferred — only blocks at MVP |

Unsafe blocks do **not** disable the borrow checker.

### Boundary rules

#### `spawn`

| Check point | Rule |
|-------------|------|
| Argument bundle | All captured / passed values must be `Send` |
| Return path | `JoinHandle[T]` requires `T: Send` |
| `Rc` in capture | **Compile error** |

#### `Channel`

| Operation | Rule |
|-----------|------|
| `send(T)` | `T: Send` required |
| `recv() -> T` | `T: Send` |
| Cross-thread | `raise` forbidden — use `Result` + channel ([`errors.md`](../errors.md)) |

#### FFI

| Rule | Rationale |
|------|-----------|
| Thread entry callback must be `Send` | OS thread invokes unknown timing |
| Pointers from C are unsafe | No lifetime proof |
| `extern fn` cannot return `Result` across ABI | See RFC 004 — int error codes |

#### Closure environment (roadmap)

When closures capture locals:

```
closure_env Send  iff  forall captured v: type(v): Send
```

Non-`Send` capture → closure is `!Send`; cannot pass to `spawn` or `run_in_executor`.

### Rules table (quick reference)

| API | Send required | Sync required | Rc forbidden | Notes |
|-----|---------------|---------------|--------------|-------|
| `spawn f(...)` | args + captures | — | ✅ | |
| `Channel.send` | `T` | — | ✅ | move semantics |
| `Arc[T]::new` | `T` | `T` | ✅ | atomic RC |
| `Mutex[T]` share | — | wrapper | ✅ | |
| `run_in_executor` | closure env | — | ✅ | RFC 005 |
| `raise` cross-thread | — | — | — | **forbidden** |
| FFI callback | fn + userdata | — | ✅ | |

### Checker algorithm sketch

```
fn is_send(T, env):
  if T in env.unsafe_send_impls: return true
  match T:
    Copy numeric/bool/... => true
    Rc[_] => true  # but cross_thread_api rejects Rc explicitly
    Arc[U] => is_send(U) && is_sync(U)
    Class(fields) => all(is_send(f) for f in fields)
    fn(...) => true  # non-capturing
    Closure(env) => all(is_send(c) for c in env.captures)
    _ => false

fn check_cross_thread(api, types):
  for T in types:
    if is_rc(T): error("Rc cannot cross threads")
    if not is_send(T): error("T is not Send")
```

Separate pass **`check_cross_thread`** runs at call sites for `spawn`, `Channel.send`, `run_in_executor` (invoked from typechecker after trait impl resolution).

### Examples

**Valid:**

```magic
def worker(ch: Channel[int]) -> int:
    ch.send(42)   # int: Send
    return 0

def main() -> int:
    ch: Channel[int] = Channel[int].new(4)
    h: JoinHandle[int] = spawn worker(ch)
    return h.join()
```

**Invalid — Rc cross-thread:**

```magic
def bad(ch: Channel[Rc[Box]]) -> int:
    ch.send(rc)   # compile error: Rc cannot cross threads
    return 0
```

**Unsafe override:**

```magic
class CHandle:
    ptr: int64

unsafe impl Send for CHandle:
    pass   # author guarantees handle is thread-safe
```

## Alternatives considered

| Alternative | Rejected because |
|-------------|------------------|
| No auto traits — explicit impl only | Too verbose for stdlib types |
| Runtime Send checks | Systems language — must be compile time |
| Allow `Rc` with lock | Data races on non-atomic RC header |
| `unsafe` disables ownership | Would undermine Magic's core model |

## Migration / compatibility

- Existing `unsafe impl Send` in tests remain valid.
- Stricter structural Send may break code relying on incomplete checks — semver minor with lint pass.
- `raise` cross-thread remains forbidden; no migration path.

## Test plan

| Test | Acceptance criteria |
|------|---------------------|
| `tests/test_arc_send.py` | Arc cross-thread OK; Rc rejected |
| `tests/test_gen2.py` | `unsafe impl Send` accepted |
| `tests/test_send_structural.py` (new) | Class with `!Send` field rejected at spawn |
| `tests/test_sync_mutex.py` (new) | `Arc[Mutex[T]]` Sync rules |
| `tests/test_unsafe_block.py` (new) | FFI stub callable only inside unsafe |
| `tests/test_raise_thread.py` (new) | raise in spawned thread does not propagate |

- **Status:** Implemented

## Status checklist (2026-07-24)

- [x] `is_sync_annotation` structural derivation
- [x] `unsafe impl Sync` parsing
- [x] `unsafe:` block statements
- [x] Extern fn registration for typecheck inside unsafe
- [x] `!Send` field marker syntax (`field: !Send T`)
- [x] `unsafe fn` declarations (call requires `unsafe:` block)

## Open questions

1. **`!Send` marker field syntax** — explicit opt-out vs inference only?
2. **`Sync` MVP scope** — full structural or `Arc`/`Mutex` only?
3. **`unsafe fn` in stdlib** — who may declare?
4. **Send for `dyn Trait`** — auto when vtable + data Send?

## References

- [`magic/ownership.py`](../../magic/ownership.py) — move/borrow (Rc rules)
- [`magic/types.py`](../../magic/types.py) — `is_send_type`
- [`magic/typechecker.py`](../../magic/typechecker.py) — cross-thread diagnostics
- [`docs/traits.md`](../traits.md) §2.2, §3.4
- [`docs/errors.md`](../errors.md) — raise cross-thread forbid
- [`docs/concurrency_plan.md`](../concurrency_plan.md) §4.4
- [`tests/test_arc_send.py`](../../tests/test_arc_send.py)
