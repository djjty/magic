# RFC 001–005 Implementation Plan

**English** | [简体中文](../../docs_zh/rfcs/IMPLEMENTATION.md)

This document tracks implementation of Magic Gen2/Gen3 RFCs against the workspace baseline (532 passing tests, July 2026).

## Dependency Graph

```mermaid
flowchart TD
  R001[RFC 001 ADT and match]
  R002[RFC 002 Trait bounds and dyn]
  R003[RFC 003 Send Sync unsafe]
  R004[RFC 004 FFI ABI]
  R005[RFC 005 Async NIO gather]

  R001 --> R002
  R001 --> R004
  R003 --> R002
  R003 --> R004
  R003 --> R005
  R004 --> R005
  R002 --> R005
```

| RFC | Depends on | Blocks |
|-----|------------|--------|
| 001 | — | 002 (enum payloads in traits), 004 (opaque enum ABI) |
| 002 | 001 (nominal types), 003 (Send bounds) | 005 (executor Send) |
| 003 | — | 002, 004, 005 |
| 004 | 003 (callback Send) | 005 (socket FFI) |
| 005 | 003, 004 | — |

## Compile Pipeline (target order)

```
macro_expand
→ enum_check (hard error, pre-lowering)
→ enum_lower (ADT default, --enum=legacy optional)
→ trait_lower
→ dyn_lower
→ extern_lower (validate + keep decls)
→ desugar_result_try
→ desugar_asyncio_gather
→ typecheck
→ async_transform
→ ownership
→ codegen
```

## Phase Breakdown

### Phase 1 — RFC 001: ADT and match

| Item | Baseline | Target |
|------|----------|--------|
| Enum layout | `int` tags via `enum_lower.py` | Tagged union `{ i32 tag; payload… }` |
| Payload variants | Not parsed | `Variant(field: type)` syntax |
| `match` | Lowered to `if/elif` before typecheck | Native `Match` AST → IR switch |
| Exhaustiveness | `enum_check.py`, not wired | Hard error in `compile.py` before lower |
| Wildcard / guard | Not supported | `_` and `case Pat if cond:` |
| Option/Result | Separate `adt.py` tags | Same tag constants (0/1), shared layout rules |

**Acceptance tests:** `tests/test_rfc001_adt.py`, `tests/test_gen2.py` (unit enums)

### Phase 2 — RFC 002: Trait bounds and dyn

| Item | Baseline | Target |
|------|----------|--------|
| Generic bounds | `[T]` name only | `[T: Send + Hash]` |
| `dyn Trait` | Single-method, stub `return 0` | Multi-method vtable, real dispatch |
| Object safety | None | Reject `Self`, by-value `self`, generic methods |
| Coherence | Impl merge only | Duplicate + blanket overlap errors |

**Acceptance tests:** `tests/test_rfc002_traits.py`, `tests/test_gen2.py`

### Phase 3 — RFC 003: Send, Sync, unsafe

| Item | Baseline | Target |
|------|----------|--------|
| Send | Structural + whitelist in `types.py` | + `unsafe impl` override |
| Sync | Not implemented | Structural + `unsafe impl Sync` |
| `unsafe { }` | Not parsed | Block scope, expression form |
| Boundaries | Partial spawn/channel | + executor, Rc forbid table |

**Acceptance tests:** `tests/test_rfc003_send_sync.py`, `tests/test_arc_send.py`

### Phase 4 — RFC 004: FFI and ABI

| Item | Baseline | Target |
|------|----------|--------|
| `extern fn` | Parse + LLVM declare | Type whitelist validation |
| Result across ABI | Allowed in parser | Compile error |
| Link | Codegen declare only | `extern_lower` verification |
| Handles | — | Document opaque `*byte` / int64 handles |
| mago `[native]` | Manifest only | AOT link + integration test |

**Acceptance tests:** `tests/test_rfc004_ffi.py`, `tests/test_gen3.py`, `tests/test_mago.py` (native AOT)

### Phase 5 — RFC 005: Async NIO and gather

| Item | Baseline | Target |
|------|----------|--------|
| Reactor | `magic_poll.c` MVP | Wired to async socket helpers |
| Async socket | Sync `socket.magic` only | `connect_async` / `read_async` / `write_async` |
| `gather` | Poll both; no failure | First-error wins |
| Executor | `__executor_submit` | Documented pool defaults in C |
| `?` in async | Partial | Same as sync early return |

**Acceptance tests:** `tests/test_rfc005_async.py`, `tests/test_async.py`

## Status Checklist

| RFC | Status | Notes |
|-----|--------|-------|
| 001 | Implemented | ADT layout, match, enum_check; Option/Result unified with enum model (M3) |
| 002 | Implemented | Bounds, multi-method dyn, object safety, coherence/orphan rules, associated types, blanket overlap + runtime lowering, `Trait.Item` / `T.Item` / `Self.Item` paths |
| 003 | Implemented | Sync derivation, unsafe blocks, `!Send` field marker, `unsafe fn` |
| 004 | Implemented | Extern whitelist, Result/Option reject, mago `[native]` AOT test |
| 005 | Implemented | Async socket MVP + gather first-error; async `?` runtime frames; poll backend seam (WSAPoll/poll). Windows JIT: permanent-runtime IR runs in an isolated subprocess (`magic.jit_worker`); in-process MCJIT uses one shared engine with uniquified entry symbols (avoids per-call engine retention heap corruption 0xc0000374 and async socket hangs). |

## Chinese RFC docs

Status notes for `docs_zh/rfcs/` are maintained here only (per project convention).
