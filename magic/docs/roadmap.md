**English** | [简体中文](../docs_zh/roadmap.md)

# Magic Language Roadmap

> Design contract: **2026-07-24**  
> Current release: **0.4.0 (experimental)**; tag **1.0-rc.1** (2026-07-24)  
> Target: **1.0** — see [acceptance checklist](#6-magic-10-acceptance-checklist)

---

## 1. Vision

**Magic** = Python-like syntax + Rust-like memory safety + dual concurrency (threads + async) + standalone AOT binaries.

Governance: **MIT** license; semver for language/stdlib/ABI TBD.

---

## 2. Release Generations

```mermaid
flowchart LR
  G0[0.2_current]
  G1[Gen1_Foundation]
  G2[Gen2_Expressiveness]
  G3[Gen3_Ecosystem]
  V1[1.0_release]
  G0 --> G1 --> G2 --> G3 --> V1
```

| Generation | Theme | Deliverables |
|------------|-------|--------------|
| **0.4 (now)** | MVP | Ownership, numeric types, threads, async MVP, 31 stdlib modules, mago local + registry client, VS Code extension, LSP/DAP |
| **Gen 1** | Foundation | `let`, literal inference, tuples/destructure, `Option`/`Result`/`?`, full generic K/V HashMap, module `const`, UTF-8 grapheme str API, **`private def`** |
| **Gen 2** | Expressiveness | `enum`/`match`, Rust-style `trait`/`dyn`, closures + capture, spawn complex types, Send/Sync auto + unsafe |
| **Gen 3** | Ecosystem | Hygienic macros, comptime types, user `extern`, mago `[native]`, ABI docs, mago registry |
| **1.0** | Stable release | All items in [§6 checklist](#6-magic-10-acceptance-checklist) |

---

## 3. Gen 1 — Foundation (detailed)

| ID | Feature | Status | Notes |
|----|---------|--------|-------|
| G1-1 | `let` immutable bindings | ✅ Done | Syntax + ownership interaction |
| G1-2 | Literal type inference | ✅ Done | int32 / int64 / float64, plus `0x`/`0b`/`0o` and `_` separators |
| G1-3 | `Option[T]` / `Result[T,E]` | ✅ Done | Independent enums; nesting now works too |
| G1-4 | `?` operator | ✅ Done | Dual-track with try/except; now binds as a postfix operator |
| G1-5 | Tuples + destructuring | ✅ Done | Multi-return; destructuring needs parentheses: `(a, b) = f()` |
| G1-6 | Full `HashMap[K,V]` / `Set[T]` | ⬜ **Not done** | Only **four** hardcoded key/value combinations exist (`HashMap[str,int]`, `[str,str]`, `[int,int]`, `[int,str]`, plus `Set[int]` and `Set[str]`). The generic classes in `magic/stdlib/collections.magic` are empty shells filled in by monomorphization against `COLLECTION_IMPL_BY_TYPE_ARGS` in `magic/generics.py`. Arbitrary K/V needs the `Hash` + `Eq` traits and a generic C hash table. See [`limitations.md`](limitations.md) §9 |
| G1-7 | Module `const` | ✅ Done | Joined by `static` / `static mut` — see G3-7 |
| G1-8 | UTF-8 grapheme `str` API | ✅ Done | `char_len` / `char_code_at` / `char_str_at`; `len` stays a **byte** count by design |
| G1-9 | `private def` in modules | ✅ Done | Fixes stdlib architecture debt |

**Parallel track (Gen 1)**: async executor (C-R1) ✅ `run_in_executor` landed; NIO (C-B3) ⚠️ partial (reactor poll + async sockets); **concurrent `gather`** ✅ landed, limited to two awaitables returning `list[int]`

---

## 4. Gen 2 — Expressiveness

| ID | Feature | Status | Notes |
|----|---------|--------|-------|
| G2-1 | `enum` + `match` | ✅ Done | Payload variants, exhaustiveness (RFC 001) |
| G2-2 | `trait` + `dyn Trait` | ✅ Done | Bounds, associated types, vtable lowering (RFC 002) |
| G2-3 | Closures + capture | ⚠️ Partial | **At most one** captured variable, which must be Copy or `str` |
| G2-4 | `spawn` with captured env | ⚠️ Partial | `spawn` still takes exactly one `int`/`int64` argument; a capturing lambda can be spawned |
| G2-5 | Send/Sync auto + `unsafe impl` | ✅ Done | Structural rules, `!Send` fields, `unsafe fn`, `unsafe:` (RFC 003) |
| G2-6 | Operator overloading | ✅ Done | `Add` `Sub` `Mul` `Div` `Neg` `Ord` `Index`; nothing for `%`, `**` or bitwise |
| G2-7 | Nested ADTs, list comprehensions, string slicing | ✅ Done | Landed during the P5 documentation pass |

> **Caveat for G2-1, G2-2 and G2-6.** `enum`, `trait`, `impl` and `unsafe impl` are dropped by the module merger, so they are unavailable when compiling from a file. See [`limitations.md`](limitations.md) §1.

---

## 5. Gen 3 — Ecosystem

| ID | Feature | Status | Notes |
|----|---------|--------|-------|
| G3-1 | Hygienic macros | ⬜ Not done | `macro` is reserved but has no definition syntax; two built-in expression macros only |
| G3-2 | Comptime `type` ops | ⬜ Not done | With macros |
| G3-3 | User `extern fn` + mago `[native]` | ✅ Done | RFC 004; C-representable parameter types only |
| G3-4 | Stable C ABI doc | ⚠️ Partial | RFC 004 covers `extern fn` and opaque handles |
| G3-5 | mago remote registry | ⚠️ Partial | HTTP JSON index client with sha256 verification and `publish --upload`; **no default registry host** — pass `--registry` or set `MAGO_REGISTRY` |
| G3-6 | `docs/language_spec.md` complete | ✅ Done | BNF for all public syntax, plus the 13-level precedence table |
| G3-7 | `static` / `static mut` | ✅ Done | Immutable `static` reads like a `const`; `static mut` requires an `unsafe:` block to read or write and is deliberately outside the borrow checker |

---

## 6. Magic 1.0 Acceptance Checklist

User-confirmed **minimum** for calling Magic "complete":

- [ ] **Gen 1** language features (§3) — blocked on G1-6
- [ ] **Gen 2** language features (§4) — blocked on G2-3 and G2-4
- [ ] Async **executor** + **non-blocking I/O** + **true concurrent gather** — executor and gather done; NIO partial
- [x] User **`extern`** + mago **`[native]`** linking
- [ ] **Hygienic macros** (Gen 3)
- [x] [`language_spec.md`](language_spec.md) covers all public syntax
- [ ] **mago remote registry** — client done, no hosted index
- [ ] VS Code extension on **Marketplace**
- [ ] Full **pytest** + build/mago/vscode **e2e** green
- [ ] `elif` parses (see [`limitations.md`](limitations.md) §2)
- [ ] Every top-level declaration survives the module merger (see [`limitations.md`](limitations.md) §1)

### Toolchain 1.0 (also required)

- [ ] Formatter: macro-aware
- [ ] LSP: workspace symbols + cross-file navigation
- [ ] Lint: ownership / move-after-use hints
- [ ] DAP: reliable **line breakpoints**
- [ ] **JIT debugging**

### Documentation 1.0

- [x] English + Chinese **equal maintenance**
- [x] Honest, verified [known-limitations document](limitations.md)
- [ ] **Cookbook** (by scenario; no separate migration guides)

---

## 7. Open Decisions (implement when touching feature)

| Topic | Status |
|-------|--------|
| `raise` across threads | Defer to channel design |
| C ABI stable header vs opaque handles | Defer to extern MVP |
| Macro derive first batch | Defer to macro MVP |
| Semver split (lang / stdlib / ABI) | TBD |

---

## 8. Current Baseline — Already Shipped

- LLVM intrinsics math; collections HashMap (fixed K/V); Arc/Send; `parallel` block
- Full operator set: `and`/`or`/`not`, `%`, `//`, `**`, bitwise, twelve compound assignments, the conditional expression, `break`/`continue`, `while…else`, base literals, triple-quoted and raw strings, f-strings, default/keyword/variadic arguments, list and string slicing, list comprehensions
- Operator overloading via `Add`/`Sub`/`Mul`/`Div`/`Neg`/`Ord`/`Index`
- stdlib Phase 3 (file, json, socket, hashlib, …); async MVP; mago; official VS Code extension
- AOT build flags: `--debug` and `-O0`…`-O3` wired through LLVM codegen and the C runtime
- Module-level `const`, `static` and `static mut`
- `--no-ownership-check` is now loud: stderr warning, a marker stamped into the module, and a line in the build summary
- See [`limitations.md`](limitations.md) for the verified limitation list and [`guide.md`](guide.md) §16 for the summary table

---

## 9. How to Read This Roadmap

1. **Implementers**: pick an ID, ensure tests + spec update  
2. **Users**: 0.4.0 is experimental; the 1.0 checklist = stability promise  
3. **Interview log**: full decision table in the internal plan

---

## 10. Related Documents

| Document | Content |
|----------|---------|
| [`language_spec.md`](language_spec.md) | Design target (syntax, types, concurrency, toolchain) |
| [`limitations.md`](limitations.md) | Verified known limitations |
| [`errors.md`](errors.md) | Result/Option/? vs try/except (R3) |
| [`traits.md`](traits.md) | Trait semantics + Send/Sync (R4) |
| [`ffi.md`](ffi.md) | C ABI + extern syntax draft (R6) |
| [`concurrency_plan.md`](concurrency_plan.md) | Implementation status (R7 gather/executor/NIO) |
| [`guide.md`](guide.md) | Current behavior and known limitations |

---

*Last updated: 2026-07-28*
