**English** | [简体中文](../docs_zh/errors.md)

# Magic Error Handling

> Design contract: **2026-07-24** (interview R3)  
> See also: [`language_spec.md`](language_spec.md) §5, [`roadmap.md`](roadmap.md) Gen1, [`guide.md`](guide.md) §9

Magic uses a **dual-track** error model: Rust-style **`Result` / `Option` / `?`** for library APIs, and Python-style **`try` / `except` / `raise`** for I/O, scripts, and migration. Both tracks are planned to **coexist long-term** at 1.0.

---

## 1. Design Summary

| Mechanism | Role | Generation |
|-----------|------|------------|
| **`Option[T]`** | Gen1 — **current** (bootstrap ADT) |
| **`Result[T, E]`** | Gen1 — **current** |
| **`?` operator** | Gen1 — **current** |
| **`try` / `except` / `finally`** | Exception control flow | **Current (0.2.0)** |
| **`raise`** | Unrecoverable / fatal errors (exact split TBD) | **Current (0.2.0)** |
| **`errors` module** | Explicit `ResultInt` / `ResultStr` structs | **Current (0.2.0)** |

**Key decisions:**

- `Option[T]` is an **independent enum**, not an alias of `Result[T, void]`.
- **`except SomeError:`** by class is **retained** alongside `Result` patterns.
- **`?` in `async def`** has the **same semantics** as synchronous `?` (no extra `await` wrapper).
- **`raise` across threads**: **forbidden** — exceptions do not propagate across threads; use `Result` + `Channel` for cross-thread errors.

---

## 2. Current (0.2.0)

### 2.1 try / except / finally

```magic
def safe_div(a: int, b: int) -> int:
    try:
        return a / b
    except:
        return -1
```

Typed `except` matches exception **classes** (including user-defined):

```magic
class ValueError:
    code: int

def main() -> int:
    try:
        raise ValueError(7)
    except ValueError:
        return 1
    return 0
```

See [`guide.md`](guide.md) §9 for runnable examples.

### 2.2 The `errors` Module (value-style, pre-enum)

Before language-level `Result[T, E]`, the stdlib exposes concrete result structs:

```magic
import errors

def main() -> int:
    ok: errors.ResultInt = errors.ok_int(42)
    if ok.ok:
        return ok.value
    return 0
```

This is the **non-exception path** today. At 1.0, library code should migrate toward `Result[T, E]` + `?`, but `errors` may remain for compatibility.

### 2.3 Async and errors today

- **`await` inside `try`** is **forbidden** in 0.2.0 (ownership / state-machine limitation).
- No `?` operator yet.

---

## 3. Planned (1.0 — Gen1)

### 3.1 Option and Result

```magic
enum Option[T]:
    Some(T)
    None

enum Result[T, E]:
    Ok(T)
    Err(E)
```

Independent `Option` and `Result` enums; pattern matching via planned `match` (Gen2) or interim `if`/`isinstance`-style checks until `match` lands.

### 3.2 The `?` Operator

```magic
def read_config(ref path: str) -> Result[Config, IOError]:
    text: str = read_file(path)?          # propagate Err
    return Ok(parse(text))
```

In `async def`, `?` propagates without wrapping in `await` — the compiler lowers it inside the async state machine the same way as sync code.

### 3.3 When to use which track

| Situation | Recommended track |
|-----------|-------------------|
| Library public API | `Result[T, E]` + `?` |
| Scripts, quick prototypes | `try` / `except` |
| I/O boundaries (migration) | Either; prefer `Result` for new code |
| Unrecoverable bugs | `raise` (panic-like; exact policy TBD) |
| Class-based domain errors | `except MyError:` **still supported** |

---

## 4. Relationship to Other Features

| Feature | Interaction |
|---------|-------------|
| **Ownership** | `Result`/`Option` variants follow move rules; `?` early-return must drop owned locals correctly |
| **Async** | `?` same as sync; executor (C-R1) required before full async stdlib — see [`concurrency_plan.md`](concurrency_plan.md) |
| **Traits (Gen2)** | `Error` trait + `From` conversions may unify error types |
| **FFI** | C boundary likely uses int error codes or opaque handles until ABI doc lands — see [`ffi.md`](ffi.md) |

---

## 5. Cross-Thread Errors (decided 2026-07-24)

**Decision:** `raise` **must not** propagate across thread boundaries (including `spawn` worker threads and executor tasks). An uncaught exception in a child thread is treated as a fatal runtime error for that thread, not as an exception in the parent.

**Recommended pattern:** return `Result[T, E]` from worker functions and send values or errors through a `Channel`:

```magic
def worker(ch: Channel[Result[int, str]]) -> void:
    r: Result[int, str] = compute()
    ch.send(r)

def main() -> int:
    ch: Channel[Result[int, str]] = Channel[Result[int, str]]()
    spawn worker(ch)
    r: Result[int, str] = ch.recv()
    if r.tag == 0:
        return r.value
    return 1
```

This keeps the dual-track model: `try`/`except` for single-threaded control flow; `Result` + channels for concurrent error passing.

## 6. Open Items (deferred per plan)

| Topic | Status |
|-------|--------|
| Panic vs recoverable `raise` split | TBD at implementation |
| `errors` module deprecation timeline | TBD after `Result[T,E]` lands |

---

## Related Documents

| Document | Content |
|----------|---------|
| [`language_spec.md`](language_spec.md) | Full language design target |
| [`roadmap.md`](roadmap.md) | Gen1 milestones G1-3, G1-4 |
| [`guide.md`](guide.md) | Current try/except usage |
| [`traits.md`](traits.md) | Future `Error` trait bounds |
| [`concurrency_plan.md`](concurrency_plan.md) | Async executor (C-R1) and gather semantics |
