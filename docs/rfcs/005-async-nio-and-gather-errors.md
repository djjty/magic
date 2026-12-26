**English** | [简体中文](../../docs_zh/rfcs/005-async-nio-and-gather-errors.md)

# RFC 005: Async I/O, NIO, and Gather Error Semantics

- **Status:** Draft
- **Authors:** Magic design team
- **Date:** 2026-07-24

## Summary

This RFC specifies the **reactor layer** (epoll / WSAPoll), **async socket API**, **`run_in_executor` production parameters**, **`gather` failure semantics** (first-error vs aggregate), **`?` in async**, **`await`-in-`try` roadmap**, and a **single global `asyncio.run` loop**. It extends the MVP in [`docs/concurrency_plan.md`](../concurrency_plan.md) and `async_gather_desugar.py`.

## Motivation

Magic async MVP (C-B1/B2/R1) delivers:

- `async def` / `await` state machines
- `asyncio.gather(t1, t2)` desugared to typed `GatherTask` with concurrent poll (`async_gather_desugar.py`)
- `run_in_executor` thread-pool bridge (partial)
- Poll primitives linked (`__poll_wait_ms`, `__poll_register_sock`) but **full async socket stdlib pending**

For production async I/O we need:

1. Unified reactor integrating timers, sockets, and executor completions.
2. Clear error propagation for `gather` and `?`.
3. Documented executor sizing and backpressure.
4. Path to `await` inside `try` without breaking drop semantics.

## Detailed design

### Layer diagram

```
┌─────────────────────────────────────────────────────────────┐
│  User code: async def, await, asyncio.gather, ? operator    │
├─────────────────────────────────────────────────────────────┤
│  stdlib/asyncio.magic — EventLoop, Task, sleep, gather      │
├─────────────────────────────────────────────────────────────┤
│  Compiler: async_transform.py, async_gather_desugar.py      │
├─────────────────────────────────────────────────────────────┤
│  magic/csrc/magic_poll.c — epoll (Linux) / WSAPoll (Windows)│
│  magic/csrc/magic_thread.c — run_in_executor pool           │
├─────────────────────────────────────────────────────────────┤
│  OS: libc sockets, pthread / Win32 threads                  │
└─────────────────────────────────────────────────────────────┘
```

**Single global loop:** `asyncio.run(main)` creates one process-wide `EventLoop` instance (thread-local in MVP; document re-entrancy forbid). Nested `asyncio.run` → compile-time or runtime error.

### Reactor layer

**C API** (`magic_poll.c`):

| Symbol | Role |
|--------|------|
| `__poll_create()` | Create poll set |
| `__poll_register_sock(fd, events, userdata)` | Register socket |
| `__poll_wait_ms(timeout_ms)` | Block until ready or timeout |
| `__poll_unregister(fd)` | Remove fd |

**Platform mapping:**

| OS | Backend |
|----|---------|
| Linux | `epoll` |
| macOS | `kqueue` (Phase 2) or poll fallback |
| Windows | `WSAPoll` |

**EventLoop integration:**

1. Each tick: drain ready queue (completed Tasks).
2. Poll I/O with timeout = min(next timer, 0 if ready queue non-empty).
3. Wake Tasks whose fd ready; resume `poll()` on coroutine frames.
4. Poll executor completion queue.

### Async socket API (stdlib sketch)

```magic
async def connect_async(host: str, port: int) -> Socket:
    ...

async def read_async(ref mut sock: Socket, buf: *byte, n: int) -> int:
    ...

async def write_async(ref mut sock: Socket, buf: *byte, n: int) -> int:
    ...
```

Implementation: non-blocking fd + register with reactor; `await` on internal `IoTask` implementing `poll() -> Ready|Pending`.

**MVP scope:** TCP client connect/read/write; server `accept` Phase 2.

### `run_in_executor` production parameters

| Parameter | Default | Notes |
|-----------|---------|-------|
| Pool size | `min(32, cpu_count + 4)` | Configurable via `asyncio.configure_executor(n)` |
| Queue depth | 256 | Block `run_in_executor` submit when full (async wait) |
| Thread stack | OS default | |
| Shutdown | On loop exit, `join` workers | |

**Send rule:** closure/env passed to executor must be `Send` (RFC 003).

**Use case:** Blocking file I/O, DNS (until async DNS), CPU-bound sections that yield thread.

### `gather` failure semantics

Current MVP (`async_gather_desugar.py`): two-task gather polls both until Ready; **no failure aggregation**.

**Proposed semantics (1.0):**

| Mode | Behavior |
|------|----------|
| **`gather(a, b)` default** | **First error wins** — first `Task` failure cancels pending poll of others; propagate error to awaiting coroutine |
| **`gather_all(a, b, ...)`** (new) | **Aggregate** — wait all; return `Result[list[T], list[Error]]` or raise composite (TBD) |
| **Partial success** | Default mode abandons other tasks; document cancellation |

Desugar extension:

1. `GatherTask.poll` checks child `failed` flag.
2. On first failure, mark gather complete with error; event loop drops other children (cancel API Phase 2).

Align with [`errors.md`](../errors.md): async `?` unwraps first error same as sync.

### `?` in async

**Decision (confirmed):** `?` in `async def` has **identical semantics** to sync — early return of `Err`/`None` without extra `await`.

Codegen: state machine stores `Result`/`Option` in frame; `?` branches to return path emitting failed `Task` completion.

### `await`-in-`try` roadmap

| Phase | Support |
|-------|---------|
| **MVP (0.4)** | **Forbidden** — compile error if `await` inside `try` |
| **M1** | `try`/`except` around sync code only inside async fn |
| **M2** | `await` in `try` with frame promotion — drop order at suspend documented |
| **M3** | `finally` + `await` with strict drop rules (Rust-style) |

Ownership requirement: all owned locals live in coroutine frame before suspend; `try` stack maps to frame fields.

### Single global `asyncio.run` loop

```magic
def entry() -> int:
    return asyncio.run(main())
```

Rules:

1. Initializes reactor + executor.
2. Runs `main` Task to completion.
3. Shuts down executor; closes poll fd.
4. Returns `int` exit code from `main` or error mapping.

**Not supported at MVP:** multiple concurrent loops in different threads without `Send` loop handle (post-1.0).

## Alternatives considered

| Alternative | Rejected because |
|-------------|------------------|
| Thread-per-async (no reactor) | Does not scale for I/O |
| LLVM coroutine intrinsics | llvmlite lacks coro API ([`concurrency_plan.md`](../concurrency_plan.md)) |
| gather always aggregate errors | Surprising vs Python asyncio default first-exception |
| Per-task OS threads for async | Defeats single-thread concurrency model |

## Migration / compatibility

- Existing two-arg `asyncio.gather` tests keep behavior; add failure tests incrementally.
- `await` in `try` remains forbidden until M2 — no silent behavior change.
- Executor defaults may change pool size — document in release notes.

## Test plan

| Test | Acceptance criteria |
|------|---------------------|
| `tests/test_async.py` | Basic await/state machine |
| `tests/test_async_gather.py` (new/extend) | Both tasks complete; results ordered |
| `tests/test_gather_first_error.py` (new) | Second task fails; first cancelled |
| `tests/test_run_in_executor.py` (new) | Blocking fn offloaded; Send enforced |
| `tests/test_poll_socket.py` (new) | Echo client with async read/write |
| `tests/test_async_question.py` (new) | `?` propagates Err in async fn |
| `tests/test_await_in_try_reject.py` (new) | Compile error until M2 |

- **Status:** Partially implemented (runtime gaps closed; IOCP/kqueue backends deferred)

## Status checklist (2026-07-24)

- [x] `gather` first-error fields (`failed`, `err`) in desugar
- [x] Executor defaults documented in `magic_thread.c`
- [x] Async socket stdlib MVP (`socket.magic` + `magic_socket.c` poll helpers)
- [x] Async `?` desugar on `Result`-returning async fns (see `tests/test_rfc005_async.py`)
- [x] Async `?` full runtime/codegen through state-machine frames
- [x] Windows async socket echo e2e (FIONREAD + WSAPoll read readiness fix)
- [x] Windows JIT test isolation for permanent-runtime IR (`magic/jit_worker.py` subprocess; shared in-process MCJIT engine with uniquified entry symbols)
- [x] Poll backend selection seam (`magic_poll_backend.h`; WSAPoll on Windows, `poll` elsewhere)
- [ ] IOCP / kqueue dedicated backends (seam only; WSAPoll/poll MVP)

## Open questions

1. **Cancellation API** — explicit `Task.cancel()` in 1.0 or post?
2. **`gather` arity** — generalize beyond two tasks (current desugar limit)?
3. **IOCP on Windows** — replace WSAPoll for server scale? (MVP fixed Windows `read_async` hang: `FIONREAD` + `POLLIN|POLLRDNORM` in `magic_socket.c`; global poll registers `POLLOUT` for connect/write)
4. **Loop-local vs global executor** — one pool per process sufficient?

## References

- [`docs/concurrency_plan.md`](../concurrency_plan.md) — Blocks B, C-R1, C-B3
- [`magic/async_gather_desugar.py`](../../magic/async_gather_desugar.py) — gather MVP
- [`magic/async_transform.py`](../../magic/async_transform.py) — state machines
- [`docs/errors.md`](../errors.md) — `?` in async
- [`magic/csrc/magic_poll.c`](../../magic/csrc/magic_poll.c) — poll layer (if present)
- [`magic/csrc/magic_thread.c`](../../magic/csrc/magic_thread.c) — executor
- [`docs/roadmap.md`](../roadmap.md) R7
