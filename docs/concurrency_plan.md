**English** | [简体中文](../docs_zh/concurrency_plan.md)

# Magic Concurrency Design and Implementation Plan

> Document version: 2026-12-24\
> Scope: language-level coroutines, first-class functions/callbacks, OS-thread parallelism, concise parallel syntax sugar  
> Alignment: [`stdlib_plan.md`](stdlib_plan.md) §1.4 / §2.2.17 / §3.2 Phase 0.7–0.8 (extended in depth; does not conflict)  
> Design contract: [`language_spec.md`](language_spec.md) §6, [`roadmap.md`](roadmap.md) §3 parallel track (R7)  
> Verification command: `python -m pytest tests/ -q` (do not rely on broken `pixi run`)

---

## Implementation Status (2026-12-24 Update)

Thread and async MVPs include concurrent gather, the executor, and a TCP reactor.

| Phase | Content | Status |
|------|------|------|
| **C-A1** | Function type `fn(T)->R`, top-level address-of, indirect call `fp(x)`/`(fp)(x)`, higher-order params/returns, Copy semantics, C callback POC (`magic/csrc/magic_callback.c`) | ✅ Done (`tests/test_fn_ptr.py`) |
| **C-C0** | OS-thread parallelism (`magic/csrc/magic_thread.c`, pthread/Win32), Mutex, Channel, `stdlib/thread.magic`, conditional build/jit link (non-Windows `-lpthread`) | ✅ Done (`tests/test_thread.py`) |
| **C-D1** | `spawn expr` → `JoinHandle[T]`, `.join()`, `par for x in xs:` chunked parallel reduction (desugared to `__thread_spawn`/`__thread_join`/`__par_for_sum_i32`) | ✅ Done (`tests/test_spawn.py`) |
| **C-C1** | `Arc[T]` atomic reference counting + Send checks | ✅ Done (`tests/test_arc_send.py`) |
| **C-D2** | `parallel:` structured block auto-join | ✅ Done (`tests/test_parallel_block.py`) |
| **C-B1** | `async def` / `await` state-machine MVP + `Task`/`poll` | ✅ MVP done (`tests/test_async.py`) |
| **C-B2** | `asyncio.gather` / `await all` | ✅ **MVP done** — typed `GatherTask` + concurrent child poll in event loop (`async_gather_desugar.py`, struct-order fix in `codegen.py`) |
| **C-R1** | `run_in_executor` + thread-pool executor; blocking→async bridge | ✅ **MVP done** (`__executor_*` in `magic_thread.c`, `asyncio.run_in_executor`) |
| **C-B3** | Non-blocking TCP + poll/WSAPoll in event loop | ✅ TCP MVP — `connect_async`, `read_async`, `write_async`, `close_async`; manual `AcceptTask.poll()` also uses read interest |

`connect_async` yields a `TcpSocket` with handle `0` on failure, including
connection refused; hostname lookup itself still uses synchronous `getaddrinfo`.
`socket.set_timeout(s, ms)` applies to each read or write from its first poll
(`0` disables the deadline). Read returns `""` on EOF, timeout, or error, matching
the synchronous API's empty-string convention. Write retries partial sends
and returns the byte count on success or `-1` on timeout or error (some bytes
may already have been delivered). Close clears the handle immediately with
linger disabled; `await socket.close_async(s)` returns `0` on success or an
already-closed socket and `-1` on close error. Pending operations register only
the readiness they need, and closing a socket removes its interest.

The loopback tests cover two TCP sockets with concurrent `gather`, a silent peer
timing out, EOF and connection refusal. Keep socket `await` sites in straight-line
code; this change adds no support for new `while`/`for` or other control-flow
shapes around `await`. Awaiting `accept_async` directly, async DNS, async UDP
and IOCP are outside this TCP MVP.

**Dual-track guidance (R7):** CPU parallelism → `spawn` / `par for` / `parallel:`; I/O concurrency → `async`/`await`; blocking calls inside async → `run_in_executor` (when C-R1 lands). **`?` in async** matches sync semantics (see [`errors.md`](errors.md)).

**Remaining MVP limits:** `spawn` supports top-level functions only, single `int`/`int64` argument, `int` return; no closure capture or complex-type spawn handoff; `await` in `try` forbidden. Stdlib sibling-function restriction will be addressed by **`private def`** (Gen1 — see [`roadmap.md`](roadmap.md) G1-9). Both JIT and AOT paths can run threads.

---

## 0. Document Purpose and Layered Model

Magic deliberately **layers** “concurrency” and “parallelism” to avoid conflating them:

| Layer | Meaning | Execution model | Typical API |
|------|------|----------|----------|
| **Concurrency** | Multiple tasks interleaved on one thread | Coroutine suspend/resume + event loop | `async def` / `await` / `Task` |
| **Parallelism** | Simultaneous execution on multiple cores | OS threads (pthread / Win32) | `spawn` / `par for` / `Thread` / `channel` |
| **Integrated runtime** | I/O concurrency + CPU parallelism | Single-thread reactor + thread-pool executor | `asyncio.run` + `run_in_executor` |

**Design principles:**

1. **Function pointers (Block A) are prerequisite** for all callbacks and thread entry points—signal, qsort comparator, thread `start_routine`, async completion all depend on them.
2. **Message passing over shared mutable state**—channel is the default cross-thread model; mutex is an escape hatch.
3. **Ownership constrains thread safety**—cross-thread transfer follows `Send`; shared read-only/controlled mutation follows `Sync` + `Arc`/`Mutex` (simplified Rust semantics).
4. **Syntax sugar desugars to primitives**—users write `spawn` / `par for`; compiler generates `Thread.spawn` + `channel`/`join`.
5. **Consistent with existing Python-style indentation**—new keywords use block indentation; no `{}` block syntax.

---

## 1. Current State and Constraints (Design Basis)

### 1.1 Lexer / Syntax / AST

| Component | Current state | Implication for concurrency |
|------|------|--------------|
| `magic/lexer.py` | Keywords include `def/ref/mut/for/...`; **no** `async/await/spawn/parallel/par/fn` | New tokens needed |
| `magic/tokens.py` | Same | Same |
| `magic/parser.py` | Indent blocks (INDENT/DEDENT); `def` → `FunctionDef`; **no** `async def` | Extend function defs and statements |
| `magic/ast_nodes.py` | `FunctionDef(name, type_params, params, return_type, body)`; `Call(func: str, args)` **name calls only** | Function pointers need `CallExpr(callee: Expr, args)` or postfix `(f)(args)` |
| `For` | Standard `for target in iter_expr:` | `par for` can reuse with modifier |

**Key constraint:** `Call.func` is currently a **string** (function name); `(fp)(x)` indirect calls are unsupported. Function pointers require extending expression/call AST and parser postfix rules.

### 1.2 Type System

| Component | Current state | Gap |
|------|------|------|
| `magic/types.py` | `MagicType` enum + `ListType` / `RcType` / `WeakType` / `TypeParam` | **No** `FnType` |
| `magic/typechecker.py` | `FunctionSig(params: list[MagicType], return_type)`; `_resolve_callable(name)` resolves by name only | Cannot type-check function values or higher-order parameters |
| Generics | Function/class monomorphization (`mangle_generic`) | Function pointers can point at monomorphized symbols |

**Copy types ([`ownership.py`](ownership_design.md) / [`types.md`](types.md)):** all numerics, `bool`, `char`/`byte`, `type` are Copy; `str`/`list`/`class` are Move. Function pointers should be **Copy** (pointer width, no drop).

### 1.3 Code Generation

| Capability | Current state |
|------|------|
| Function emission | `_declare_function` → `ir.FunctionType` + named `ir.Function`; stored in `self.functions[key]` |
| Calls | **Direct** `builder.call(self.functions[target], args)`; no indirect `invoke` |
| Entry | AOT `main(argc, argv)` wrapper; JIT calls `main` via ctypes |
| Exceptions | setjmp/longjmp-style `magic_raise` |
| Coroutines | **None**; llvmlite has **no** `CoroutineType` / `llvm.coro.*` bindings (probed) |

**Conclusion:** LLVM coroutine intrinsics are not usable through llvmlite; async should use **compile-time async→state-machine transform** (see [Block B](#3-block-b--coroutines--async--await-single-thread-concurrency)).

### 1.4 Runtime / Build / JIT

| Component | Current state |
|------|------|
| `magic/runtime.py` | libc: `malloc/free/printf/...`; `magic_rc_*` (**non-atomic** i32 load/store); **no** pthread/atomic |
| `magic/builtins.py` | Fixed intrinsic table; **no** user `extern` |
| `magic/csrc/` | `magic_http/time/fs/...`; pattern: C implementation + conditional IR symbol linking |
| `magic/build.py` | `MagicRuntimeModule(source, symbols, extra_link_flags)`; Windows `-lws2_32`; **no** `-lpthread` |
| `magic/jit_runner.py` | On-demand compile/load runtime `.so/.dll`; shares module table with AOT |

**JIT thread feasibility:** Feasible—JIT-loaded `.so` can include pthread; Magic-generated code calls C thread APIs same as AOT. Windows needs appropriate import libs.

### 1.5 Ownership / Memory Model

| Mechanism | Current state | Multithreading impact |
|------|------|------------|
| Move / Borrow | Single-thread static analysis | Cross-thread move needs `Send` constraint |
| `Rc[T]` | header `{i32 strong, i32 weak}`, **ordinary** load/store | **Not thread-safe**; multithread sharing requires `Arc[T]` (atomic counts) |
| `weak[T]` | Same | Pairs with `Arc` |
| Cycle detection | Compile-time Rc cycle detection | `Arc` cycles still dangerous; docs forbid cross-thread Rc cycles |
| Mutable globals | v1 **not supported** | Thread-local storage (TLS) deferred to P2 |

### 1.6 Alignment with Existing Plans

| Source | Content | Relation to this design |
|------|------|------------|
| `stdlib_plan.md` §1.4 | Missing async, function pointers, threads/atomic | This file **extends** Phase 0.7/0.8 |
| `stdlib_plan.md` §2.2.17 | asyncio needs coroutines + I/O multiplexing | Align with [Block B](#3-block-b--coroutines--async--await-single-thread-concurrency) + Phase 5 |
| `stdlib_plan.md` §3.2 | Phase 0.7 coroutines, 0.8 function pointers | Split into more actionable sub-phases ([§6](#6-phased-implementation-plan)) |
| [`ownership_design.md`](ownership_design.md) | Rc/weak/drop/borrow | Extend `Arc`/`Send`/`Sync` ([§4.4](#44-ownership-and-thread-safety-send--sync--arc)) |
| [`types.md`](types.md) | Type inventory | Add `fn(...)`, `Arc[T]`, `Task[T]` |

### 1.7 Compilation Pipeline (Unchanged)

```
lex → parse → typecheck → check_ownership → LLVMCodeGen.emit_module
```

Concurrency features insert new passes or extensions at **typecheck / ownership / codegen** (async transform recommended after typecheck, before codegen).

---

## 2. Block A — Function Pointers / First-Class Functions and Callbacks

> **Priority P0** | Estimate **8–12 person-days** | Prerequisite for all concurrency APIs

### 2.1 Syntax Draft

```magic
# Function type (parameters may use ref/mut, same as def)
type IntCmp = fn(ref a: int, ref b: int) -> int

def add(a: int, b: int) -> int:
    return a + b

def call_twice(f: fn(int) -> int, x: int) -> int:
    return f(x) + f(x)

def main() -> int:
    fp: fn(int, int) -> int = add          # top-level name decays to fn value
    _: int = call_twice(add, 3)             # pass function value
    return fp(1, 2)                          # call fn value directly → 3
```

**MVP limits (v1):**

- **Non-capturing** functions only: top-level functions, monomorphized generic instances, static methods (no `self` closures).
- **No** closures capturing locals (optional Phase A+).
- C callbacks need **`extern "C"` decoration** or naming convention `_magic_cabi_*` for ABI.

**Indirect call syntax (pick one; 1 recommended):**

```magic
# 1) postfix call (recommended; matches existing method call)
fp: fn(int) -> int = add
y: int = fp(10)

# 2) explicit parentheses
y2: int = (fp)(10)
```

Parser change: when `Name`/`Attribute` postfix sees `(`, if type is `fn(...)`, emit `CallExpr(callee=node, args=...)` instead of only `Call(func=name)`.

### 2.2 AST / Type System Changes

| Change | Description |
|------|------|
| `FnType` dataclass | `params: list[tuple[TypeAnnotation, str\|None]]`, `return_type: TypeAnnotation`; optional `c_abi: bool` |
| `TypeAnnotation` union | Add `FnType` |
| `Call` extension | `CallExpr(callee: Expr, args: list[Expr])` or change `Call.func` to `str \| Expr` |
| `FunctionDef` | Optional `is_cabi: bool` |
| `FunctionSig` | Store full `TypeAnnotation` (including fn parameter borrows) |
| typechecker | Higher-order parameter matching; `CallExpr` argument checking; function names decay to `FnType` in value context |

**Type aliases:** `type Handler = fn(int) -> void` reuses existing `TypeAlias` + expansion.

### 2.3 Codegen Plan

1. **Function value representation:** `{i8*, i8*}` or single pointer `{fn_ptr}`; recommend **single i8\*** storing function address; signature entirely static in `FnType`.
2. **Address-of:** top-level `add` → `bitcast @add to i8*` or typed `@add` → `ptrtoint` (typed for debuggability).
3. **Indirect call:** `builder.invoke(fn_ptr_ty, fn_val, args)` or `inttoptr` + `call`.
4. **Monomorphized symbols:** generic `identity__int` addressable as `fn(int)->int`.
5. **Coexist with direct call:** name call `foo(x)` still uses direct `call @foo` fast path.

**C callback bridge (signal / qsort / thread entry):**

```c
// magic/csrc/magic_callback.c
typedef int (*magic_fn_i32_i32)(int, int);
int magic_trampoline_i32_i32(void* ctx, int a, int b) {
    magic_fn_i32_i32 f = (magic_fn_i32_i32)ctx;
    return f(a, b);
}
```

Magic registers `{fn_ptr, optional_userdata}` with C layer; thread entry similar to `void* (*start)(void* arg)`.

### 2.4 Runtime / C Bindings

- Initially **no** new C files required; LLVM-layer function pointers only.
- Callback POC: `magic/csrc/magic_callback.c` + `__register_at_exit` or `qsort` test.

### 2.5 Ownership and Safety

| Rule | Description |
|------|------|
| `fn(...)` is **Copy** | Assignment/argument passing copies pointer; no drop |
| Function values hold no heap resources | No use-after-move issues |
| Borrow parameters | `fn(ref s: str) -> int` is valid, but **the function pointer itself** does not extend borrowed data lifetime; docs: callback caller must keep pointers valid |
| C callbacks | Move-type parameters forbidden across C boundary unless `Arc` + userdata (P1) |

### 2.6 Impact on Existing Features

- Keep `Call(func=str)`; add `CallExpr` path.
- Future `algo.sort_int` may use `sort(ref mut xs, cmp: fn(ref int, ref int) -> int)`.
- ownership treats fn values as COPY only.

### 2.7 Risks and Trade-offs

| Risk | Mitigation |
|------|------|
| Generic fn address-of ambiguity | Require explicit monomorph instance or type annotation |
| Method value `obj.method` | Not in MVP; needs vtable (P2) |
| JIT/AOT ABI mismatch | Unified C calling convention; watch Windows x64 |

### 2.8 Phase A Implementation Steps

1. `types.py`: `FnType` + parse `fn(...)` type syntax  
2. `lexer/parser`: `fn` keyword; postfix call on fn values  
3. `typechecker`: higher-order types, `CallExpr`  
4. `codegen`: address-of + indirect call  
5. `ownership.py`: fn is Copy  
6. `tests/test_fn_ptr.py`: argument passing, return, sort comparator POC  

---

## 3. Block B — Coroutines / async / await (Single-Thread Concurrency)

> **Priority P1** (depends on A for completion callbacks) | Estimate **18–28 person-days**

### 3.1 Syntax Draft

```magic
async def fetch(ref url: str) -> str:
    resp: str = await http_get_async(url)
    return resp

async def main() -> int:
    a: Task[str] = spawn_async(fetch, "http://example.com")
    b: Task[str] = spawn_async(fetch, "http://other.com")
    x: str = await a
    y: str = await b
    print(x)
    print(y)
    return 0

def entry() -> int:
    return asyncio.run(main())
```

**Keywords:** `async` (modifies `def`), `await` (prefix expression).

### 3.2 Implementation Route Options

| Approach | Pros | Cons | llvmlite feasibility | Effort |
|------|------|------|-----------------|--------|
| **LLVM coroutine intrinsics** | Official LLVM, composable | llvmlite **no** coro API; hand-written IR or upgrade needed | ❌ Not feasible now | High |
| **CPS transform** | Clear semantics | Whole-program CPS impact; complex with exceptions/drop | ✅ | Very high |
| **Async→state machine (recommended)** | Same family as Python/Rust async; local transform | Must handle try/await, drop at suspend points | ✅ | Medium-high |

**Recommended conclusion: compile-time async functions → state-machine struct + `poll/resume` methods**; do not use LLVM coro intrinsics or whole-program CPS.

### 3.3 Semantic Model

- `async def f(...) -> T` desugars to a **generator state machine** returning `Task[T]` (or `Coroutine[T, E]`).
- `await expr`: `expr` must be `Task[U]` or `Awaitable[U]`; suspends current coroutine, returns control to **event loop**.
- Coroutine stack: state in **heap-allocated frame** (`CoroutineFrame` class); locals become frame fields.
- **Single-threaded:** `await` does not block OS thread; event loop switches among ready Tasks in `poll`.

**Minimal desugaring sketch:**

```magic
# source
async def foo() -> int:
    x: int = await bar()
    return x + 1

# conceptual desugar (not user-visible)
class foo__Frame:
    state: int
    x: int
    # ...
    def poll(ref mut self) -> Poll[int]:
        match self.state:
            case 0:
                t: Task[int] = bar()
                self.state = 1
                return Pending(t)
            case 1:
                return Ready(self.x + 1)
```

Compiler auto-generates `state` numbering and `Poll`/`Pending`/`Ready` enum (stdlib or builtin).

### 3.4 AST / Type System Changes

| Node | Description |
|------|------|
| `AsyncFunctionDef` | Or `FunctionDef(is_async=True)` |
| `Await(expr)` | New expression |
| Return type | `async def` `-> T` means `Task[T]` externally; internal checks match |
| typechecker | `await` only inside `async def`; propagate `Task` generic |

**Relation to A:** I/O completion registers `fn(void* -> void)` callback; callback calls `waker.wake()` to mark Task Ready.

### 3.5 Codegen Plan

1. **New pass `async_transform(program) -> program'`** (before or after ownership; coordinate with drop).
2. Each `async def` generates:
   - `struct Frame` (fields = original locals + state id)
   - `fn poll(frame*) -> i8 tag + union result` or Magic class method
3. At `await`: save state; return `Pending` to scheduler.
4. Non-async code **unchanged**; direct `call` for sync functions.

**Drop and suspend:** before `await`, must not hold moved locals not stored in frame; ownership pass must know suspend points and **move owned values into frame**.

### 3.6 Standard Library: `stdlib/asyncio.magic`

| Component | Role |
|------|------|
| `Task[T]` | States: Pending / Ready(T) / Failed |
| `EventLoop` | `run_until_complete`; `call_soon`; drives `poll` |
| `Waker` | Wake Task from C callback |
| `sleep_ms_async` | Timer heap (pure Magic or C timerfd/WaitableTimer) |
| `gather` / `await_all` | Wait on multiple Tasks concurrently (single-thread interleaving) |

**Non-blocking I/O layering:**

```
stdlib/asyncio.magic
    ↑ Magic wrapper
magic/csrc/magic_poll.c   — select / poll / WSAPoll / epoll (Linux) / IOCP (P2)
    ↑
libc / Winsock
```

Phase B **minimum** may simulate async with **thread pool + blocking I/O + channel return** first ([§5](#5-block-d--concise-parallel-syntax-focus) transition), then swap in real reactor.

### 3.7 Ownership and Safety

- Coroutine frame is a **Move container**; `Task` holds `Rc[Frame]` or owned frame.
- Frame alive during `await`; cancel (P2) must drop owned fields in frame.
- `Send`: when async crosses thread executor, frame type must be `Send` (Phase 5).

### 3.8 Risks and Trade-offs

| Risk | Mitigation |
|------|------|
| try/except/finally interleaved with await | Simplified Rust `Pin`; MVP forbids `await` inside `try` (or limited support) |
| Conflicts with ownership | Explicit heap-promotion rules at suspend points |
| Development cost | MVP: `await Task` + single-thread loop only; no generator `yield` |

---

## 4. Block C — Multithreaded Parallelism (Multi-Core)

> **Thread primitives P0** | **Arc/Send P1** | Estimate **12–20 person-days** (excluding syntax sugar)

### 4.1 Architecture

```
┌─────────────────────────────────────────┐
│  Magic user code: spawn / par for / channel │
├─────────────────────────────────────────┤
│  stdlib/thread.magic, sync.magic, channel.magic │
├─────────────────────────────────────────┤
│  magic/csrc/magic_thread.c (pthread / Win32)     │
│  magic/csrc/magic_sync.c   (mutex, cond, atomic) │
│  magic/csrc/magic_channel.c (MPMC queue)         │
├─────────────────────────────────────────┤
│  OS: pthread / libwinpthread / Win32 API         │
└─────────────────────────────────────────┘
```

Relation to **async (B):** **Independent** by default; when integrated, reactor thread + `ThreadPoolExecutor` ([§5](#5-block-d--concise-parallel-syntax-focus) Phase 5).

### 4.2 Thread Primitives API (stdlib)

```magic
class Thread:
    def spawn(f: fn() -> int, ref name: str) -> Thread   # MVP: no-arg thunk; P1: fn(void*) + Arc args
    def join(ref mut self) -> int
    def detach(ref mut self) -> None

# C bindings (builtins / runtime)
# __thread_spawn(entry: fn(void*) -> void*, arg: void*) -> handle
# __thread_join(handle) -> void*
# __thread_detach(handle) -> void
```

**`magic/csrc/magic_thread.c`:**

- POSIX: `pthread_create` / `pthread_join` / `pthread_detach`
- Windows: `_beginthreadex` (CRT-safe) or `CreateThread`; link `-lpthread` (MinGW) or native API

**`build.py`:**

```python
MagicRuntimeModule(
    MAGIC_THREAD_C_SOURCE,
    ("__thread_spawn", "__thread_join", "__thread_detach"),
    lambda triple: ["-lpthread"] if not _is_windows_target(triple) else [],
)
```

With MinGW static linking, watch `-static` vs `-lpthread` order (`-static` is default).

### 4.3 Synchronization Primitives

| Primitive | Magic API | C implementation |
|------|-----------|--------|
| Mutex | `class Mutex` / `lock(ref mut self) -> Guard` | `pthread_mutex_t` / `CRITICAL_SECTION` |
| CondVar | `Cond.wait(ref mut self, ref mut mutex)` | `pthread_cond_t` / `CONDITION_VARIABLE` |
| Atomic | `AtomicInt.load/store/fetch_add` | C11 `_Atomic` / `Interlocked*` |
| Channel | `Channel[T].send` / `.recv` | Bounded queue + mutex or lock-free (P2) |

**Recommended concurrency-safe model:**

```magic
def worker(ref mut ch: Channel[int]) -> int:
    msg: int = ch.recv()
    return msg * 2

def main() -> int:
    ch: Channel[int] = Channel[int].new(16)
    t: Thread = Thread.spawn(worker_entry, "w")  # worker_entry desugared to fn+Arc context
    ch.send(21)
    _: int = t.join()
    return 0
```

Channel **transfers ownership**: `send` moves Move types; copies Copy types. Avoid shared `mut` globals.

### 4.4 Ownership and Thread Safety (Send / Sync / Arc)

#### 4.4.1 Current state: `Rc[T]` is non-atomic

`magic_rc_retain/release` use ordinary `load`/`store` (see `runtime.py`) — **data races** under multithreading. Forbid sharing `Rc[T]` across threads (compile error or lint).

#### 4.4.2 Introducing `Arc[T]`

- New type `Arc[T]`: header uses **atomic fetch_add/sub** (at least `seq_cst` or `acq_rel`).
- API similar to `Rc`: clone = retain; drop = release.
- `weak[T]` may pair with `Arc` (P1).

#### 4.4.3 Send / Sync (simplified traits)

No full Rust trait system; use **compile-time markers + built-in rules**:

| Marker | Meaning | Default rules |
|------|------|----------|
| **Send** | May **move** to another thread | All Copy types; `str`/`list`/`class` Send if all fields Send; `Arc[T]` when `T: Send` |
| **Sync** | May be shared across threads via **`Arc`/ref** | Pure Copy classes; `Mutex[T]` wrapped types Sync |

**Check points:**

- `Thread.spawn` argument bundle must be `Send`
- `Channel.send(T)` requires `T: Send`
- `Arc[T]` requires `T: Send + Sync` (same as Rust; MVP may simplify to `T: Send` only + docs)

**Cross-thread move example:**

```magic
def producer(ch: Channel[str]) -> int:   # str move into channel — OK if str: Send
    s: str = "hello"
    ch.send(s)   # s moved
    return 0
```

`str`/`list` are Send when internal pointers are not aliased; classes with `ref` borrow fields are **!Send**.

#### 4.4.4 Data Races

- **Default:** shared `mut` without `Sync` → type error.
- **Escape hatch:** `Mutex[T]` / channel serializes access.
- ownership does **not** track borrows across threads; thread boundaries allow **move or Arc only**.

### 4.5 Thread Pool and Data Parallelism

```magic
class ThreadPool:
    def new(n: int) -> ThreadPool
    def submit(ref mut self, f: fn() -> int) -> TaskHandle[int]  # blocking future, not async
    def shutdown(ref mut self) -> None

def par_map(ref xs: list[int], f: fn(int) -> int) -> list[int]:
    pool: ThreadPool = ThreadPool.new(4)
    # ... spawn len(xs) jobs, collect via channel
    return result
```

Work-stealing scheduler is **P2**; MVP uses fixed queue + N worker threads.

### 4.6 JIT Considerations

- Thread APIs live in shared library; JIT and AOT share `magic_thread.c`.
- Note: multithreading inside JIT process + LLVM JIT thread safety **needs validation**; recommend JIT test where main thread spawns child calling JIT-compiled functions (should work, RX code pages).

### 4.7 Risks and Trade-offs

| Risk | Mitigation |
|------|------|
| `-static` + pthread | Document MinGW needs `-Wl,--whole-archive -lpthread`, etc. |
| Arc vs Rc dual track | Distinct naming; forbid implicit conversion |
| Incomplete Send inference | MVP whitelist + explicit `unsafe Send` annotation (P2 optional) |

---

## 5. Block D — Concise Parallel Syntax (Focus)

### 5.1 Candidate Comparison

| Option | Example | Pros | Cons | Rating |
|------|------|------|------|--------|
| **① `spawn`** | `t = spawn worker(x)` | Minimal; like Go/Rust thread spawn | Must agree on `Thread`/`JoinHandle` return | ⭐⭐⭐ **Top pick** |
| **② `parallel:` block** | see below | Structured concurrency; auto-join at scope end | New block syntax; must collect join list | ⭐⭐⭐ **Top pick (structured)** |
| **③ `par for`** | `par for x in xs: f(x)` | Intuitive data parallelism | Loop vars/result collection need definition | ⭐⭐ **In MVP** |
| **④ `go f(x)`** | `go f(x)` | Very short | No join; leak-prone; misleading Go semantics | ⭐ fire-and-forget alias only |
| **⑤ `await all([...])`** | async-only | Concurrent wait on multiple Tasks | Async layer only; not CPU parallelism | ⭐⭐ **Async layer top pick** |
| **⑥ `pool.map(f, xs)`** | library call | Familiar | Not syntax sugar; depends on ThreadPool | ⭐⭐ stdlib provides |

### 5.2 Recommended: **`spawn` + `parallel` block + `par for`**

**Rationale:** Fits Magic indentation; `parallel` gives **structured concurrency** (scope join, prevents thread leaks); `spawn` covers general cases; `par for` covers data-parallel MVP.

#### Example 1: `spawn` (general parallelism)

```magic
def heavy(n: int) -> int:
    # ... CPU work ...
    return n * n

def main() -> int:
    t1: JoinHandle[int] = spawn heavy(10)
    t2: JoinHandle[int] = spawn heavy(20)
    a: int = t1.join()
    b: int = t2.join()
    return a + b
```

**Desugar:**

```magic
# spawn heavy(10)  →
#   __spawn_fn(__thunk_heavy_10, captures...)
# where __thunk is compiler-generated fn() -> int wrapper
```

#### Example 2: `parallel` block (structured concurrency)

```magic
def main() -> int:
    parallel:
        t1: JoinHandle[int] = spawn heavy(10)
        t2: JoinHandle[int] = spawn heavy(20)
        a: int = t1.join()
        b: int = t2.join()
    # block end: compiler inserts __parallel_scope_exit, join any unjoined handles
    return a + b
```

**Desugar:** block entry `__parallel_enter()`; record spawns inside block; block exit **reverse-order join all unjoined JoinHandles** (or compile-time require explicit join, MVP strict mode).

#### Example 3: `par for` (data-parallel MVP)

```magic
def square(x: int) -> int:
    return x * x

def main() -> int:
    xs: list[int] = range(0, 100)
    ys: list[int] = []
    par for x in xs:
        y: int = square(x)
        append(ys, y)   # MVP: internal mutex protects ys; P1: preallocate + indexed write
    return len(ys)
```

**Desugar (MVP):**

```magic
pool: ThreadPool = __default_pool()
for x in xs:
    pool.submit(__lambda_square_x, x)   # compiler-generated thunk
pool.wait_all()
# or: chunked par for → 4 threads each process a slice of xs
```

#### Example 4: async-layer `await all`

```magic
async def main() -> int:
    results: list[str] = await all([fetch("a"), fetch("b"), fetch("c")])
    return len(results)
```

**Desugar:** `gather(tasks...)` registered with event loop; returns list when all Ready.

### 5.3 Minimum Viable Syntax Subset (MVP)

| Included | Excluded (later) |
|------|----------------|
| `spawn expr` → `JoinHandle` | `go` without join sugar |
| `handle.join()` | `parallel` block auto-join (may require manual join in docs first) |
| `par for x in xs:` (Copy elements + thread pool) | work-stealing |
| `Channel[T]` + `send/recv` | unbounded lock-free channel |
| `Mutex[T]` | `RwLock` |
| `await` / `async def` (Phase B minimum) | full IOCP/epoll integration |
| `await all([...])` | `async with` |

### 5.4 Syntax Implementation Notes

| Keyword | lexer | parser | Notes |
|--------|-------|--------|------|
| `spawn` | prefix stmt / expr | `SpawnStmt` or `SpawnExpr` | may be expression: `spawn f(x)` as RHS |
| `parallel` | block prefix | `ParallelBlock(body)` | like new `try:` statement |
| `par` | modifies `for` | `ParFor` | `par` + `for` two tokens |
| `async` / `await` | see [Block B](#3-block-b--coroutines--async--await-single-thread-concurrency) | see Block B | |

---

## 6. Phased Implementation Plan

### 6.1 Dependency Layers (Overview)

```mermaid
flowchart LR
    A[A function pointers] --> C0[C threads+channel]
    A --> B[B async/await]
    C0 --> D[D syntax sugar MVP]
    C0 --> C1[C Arc/Send]
    B --> R[integrated runtime]
    C1 --> R
    D --> R
```

### 6.2 Phase Details

| Phase | Content | Dependencies | Files | Verification | Effort | Priority |
|------|------|------|----------|------|--------|--------|
| **C-A1** | Function types + address-of + indirect call + higher-order params | — | `types.py`, `lexer.py`, `tokens.py`, `parser.py`, `ast_nodes.py`, `typechecker.py`, `codegen.py`, `ownership.py`, `tests/test_fn_ptr.py` | JIT + AOT callback POC | 8–12d | **P0** |
| **C-C0** | `magic_thread.c` + `magic_sync.c` + `magic_channel.c`; `Thread`/`Mutex`/`Channel` stdlib | C-A1 (thread entry is fn pointer) | `csrc/*.c`, `runtime.py`, `builtins.py`, `build.py`, `jit_runner.py`, `stdlib/thread.magic`, `stdlib/sync.magic`, `stdlib/channel.magic`, `tests/test_thread.py` | Two-thread channel int/str transfer | 10–14d | **P0** |
| **C-D1** | `spawn` + `JoinHandle.join`; `par for` desugar (thread pool) | C-C0, C-A1 | `parser`, `codegen`, `stdlib/thread.magic`, `tests/test_spawn.py`, `tests/test_par_for.py` | CPU parallel sum | 5–8d | **P0** |
| **C-C1** | `Arc[T]` atomic RC + `Send` checks + cross-thread move rules | C-C0 | `types.py`, `runtime.py`, `ownership.py`, `typechecker.py`, `tests/test_arc_send.py` | Arc cross-thread + TSAN optional | 8–12d | **P1** |
| **C-D2** | `parallel:` block structured join | C-D1 | `parser`, `codegen`, `ownership.py` | leak detection tests | 3–5d | **P1** |
| **C-B1** | `async/await` state-machine pass + minimal `Task` + single-thread loop | C-A1 | `parser`, `ast`, `async_transform.py` (new), `codegen.py`, `stdlib/asyncio.magic`, `tests/test_async.py` | two async tasks alternate await | 18–25d | **P1** |
| **C-B2** | `await all` / `gather`; `sleep_ms_async` | C-B1 | `stdlib/asyncio.magic`, `csrc/magic_poll.c` (optional) | concurrent timer tests | 5–10d | **P1** |
| **C-R1** | thread-pool executor + `run_in_executor`; blocking→async bridge | C-B1, C-C1 | `stdlib/asyncio.magic`, `stdlib/thread.magic` | HTTP blocking offload | 8–12d | **P2** |
| **C-B3** | non-blocking TCP + poll/WSAPoll in loop | C-B2, socket stdlib | `csrc/magic_poll.c`, `csrc/magic_socket.c`, `stdlib/socket.magic` | concurrent loopback echo, timeout, refusal | 12–18d | **P2** |
| **C-P2** | work-stealing pool; closure capture; `RwLock` | above | many files | benchmark | 15+d | **P2** |

### 6.3 Per-Phase Task Breakdown (P0 example: C-A1)

1. **Types:** `FnType` parses `fn(int, ref str) -> bool`  
2. **Parser:** postfix `fp(args)`; function name in value context  
3. **Typecheck:** argument borrow/move matches fn signature  
4. **Codegen:** `@fn` constant + `invoke`  
5. **Ownership:** fn is Copy  
6. **Tests:** `test_fn_ptr.py` + qsort comparator AOT  

### 6.4 Alignment with stdlib_plan Phases

| stdlib_plan | This plan |
|-------------|--------|
| Phase 0.8 function pointers | **C-A1** |
| Phase 0.7 coroutines | **C-B1** (finer split) |
| Phase 4 asyncio | **C-B2 + C-B3 + C-R1** |
| §1.4 threads/atomic | **C-C0 + C-C1** |

---

## 7. Priority / Effort / Risks / Open Questions

### 7.1 Priority Summary

| Priority | Deliverables |
|--------|--------|
| **P0** | Function pointers; OS threads + mutex + channel; `spawn` + `par for` MVP |
| **P1** | `Arc`/`Send`; `parallel` block; `async/await` + single-thread loop + `await all` |
| **P2** | reactor + non-blocking I/O; work-stealing; closures; full Python asyncio alignment |

### 7.2 Coarse Effort (1 person-day ≈ 1d)

| Milestone | Cumulative estimate |
|--------|----------|
| P0 MVP (A + threads + spawn/par for) | **23–34d** |
| + P1 (Arc/Send + minimal async + parallel block) | **+34–52d** |
| + P2 (full runtime + I/O) | **+35–50d** |

### 7.3 Risk Matrix

| Risk | Impact | Mitigation |
|------|------|------|
| async + ownership + try/finally | High | MVP limits await placement; phased rollout |
| llvmlite no coro | Medium | state-machine route chosen |
| Windows pthread / static linking | Medium | dual-platform CI; conditional linking |
| `Rc` vs `Arc` user confusion | Medium | compile-time forbid Rc cross-thread |
| `par for` result races | Medium | MVP requires Copy results or mutex aggregation |
| JIT multithreading | Low | test coverage for spawn in JIT |

### 7.4 Open Questions

1. **Is `JoinHandle[T]` a generic class?** Recommend `class JoinHandle[T]`, `join() -> T` moves result.  
2. **May `spawn` target async functions?** Forbidden before P1; later separate `spawn_async` syntax.  
3. **Exception propagation in `parallel` blocks?** First failure cancels other joins (P1 design).  
4. **Default bounded channel capacity?** Recommend default 64, configurable at construction.  
5. **Introduce `unsafe` blocks to bypass Send?** Not in MVP; P2 optional for C interop.  
6. **Change AOT default `-static` to concurrency-friendly dynamic linking?** Recommend build flag; document trade-offs.  

---

## 8. Fastest MVP and High-Investment Items

### 8.1 Fastest MVP Subset (Suggested 4–6 Weeks)

1. **Function pointers**: `fn(T)->R`, address-of, indirect call, comparator to C  
2. **`magic_thread.c`**: `spawn/join` + **`Channel[int]`** + **`Mutex`**  
3. **Syntax sugar**: `spawn f(x)` + `join()`; `par for i in range(...):` (Copy accumulation / preallocated array writes)  
4. **Tests**: `tests/test_fn_ptr.py`, `tests/test_thread.py`, `tests/test_spawn.py`  
5. **Docs**: extend [`types.md`](types.md) with fn/Arc (sync when implementing; out of scope for this file)  

**Not included yet:** `async/await`, `Arc`, non-blocking I/O, work-stealing, `parallel` block auto-join.

### 8.2 High-Investment Items

| Item | Reason |
|----|------|
| Full **async state machine** + suspend-point ownership | full interaction with try/drop |
| **Non-blocking I/O** (epoll/IOCP) integrated with event loop | platform C layer + lifetimes |
| **Work-stealing** thread pool | scheduler complexity |
| **Closures** (environment capture) | heap allocation + fn env struct + Send inference |
| **Method fn pointers** / vtable | OOP intertwined with fn |
| **Generator `yield`** (non-async) | separate state machine |
| **Full Python asyncio API alignment** | surface area too large |

---

## 9. One-Line Recommended Routes

| Block | Recommended route |
|----|----------|
| **A Function pointers** | `FnType` + function-name address-of + LLVM `invoke` indirect call; MVP non-capturing top-level functions; Copy semantics |
| **B async/await** | Compile-time **async→state machine** + `Task`/`Poll`; single-thread `EventLoop`; **do not use** LLVM coro intrinsics |
| **C Multithreading** | **pthread/Win32** C bindings + **channel message passing** primary; **Arc** atomic RC + simplified **Send/Sync** checks |

---

## 10. Appendix: Full Recommended Parallel Syntax Examples

```magic
import thread
import sync

def compute(ref mut ch: sync__Channel[int], n: int) -> int:
    v: int = n * n
    ch.send(v)
    return 0

def main() -> int:
    ch: sync__Channel[int] = sync__Channel[int].new(8)
    parallel:
        h0: thread__JoinHandle[int] = spawn compute(ch, 10)
        h1: thread__JoinHandle[int] = spawn compute(ch, 20)
        a: int = ch.recv()
        b: int = ch.recv()
        _: int = h0.join()
        _: int = h1.join()
    return a + b
```

```magic
# data parallelism
def main() -> int:
    xs: list[int] = range(0, 1000)
    total: int = 0
    par for x in xs:
        total = total + x * x    # MVP: compiler desugars to chunked local sums then reduction
    return total
```

```magic
# async layer (after P1)
async def main() -> int:
    xs: list[str] = await all([fetch("a"), fetch("b")])
    return len(xs)
```

---

*This is a planning document; use P0 MVP as the gate; run `python -m pytest tests/ -q` full regression at the end of each phase.*
