# RFC 006 — Rattle-inspired design: memory safety, fast compilation, fast execution

> Status: **Accepted as design guidance** (2026-12-24)
> Reference: [anthropics/rattle](https://github.com/anthropics/rattle) · [Rattle vs Rust differences](https://rattlelang.ai/guide__language-differences.html)
> 中文说明见 [`docs_zh/rfcs/006-rattle-inspired-design.md`](../../docs_zh/rfcs/006-rattle-inspired-design.md)

## 1. Motivation

The user set three explicit quality bars for Magic 1.0, matching Rattle's stated goals:

1. **Memory safety** — no GC, checked at compile time, no silent leaks.
2. **Fast compilation** — incremental, sub-second dev loops.
3. **Fast execution** — competitive native binaries.

Rattle (Anthropic's research language) achieves all three with a design we can borrow from selectively, without abandoning Magic's Python-like syntax or LLVM backend.

## 2. What we adopt

### 2.1 Linear / Drop / Copy trichotomy (memory safety)

Rattle's rule: **a type is linear by default** (must be consumed exactly once — going out of scope unused is an error). `#[derive(Drop)]` opts into Rust-like affine semantics; `Copy` types duplicate freely.

- Magic already has a Rust-style ownership checker (`magic/ownership.py`, move/borrow/`Rc`/`Arc`/weak).
- **Adopt**: formalize `Copy` and `Drop` as user-visible traits mirroring the existing `is_copy_type` internal distinction. Keep affine (Drop-like) as the *default* for ergonomics, but let `unsafe:`/lint surface "value never consumed" diagnostics — a leak-detection lint Rattle gets for free from linearity.
- **Do not adopt**: strict linearity as default — it would break Magic's Python-like ergonomics; instead offer it as a `#[strict]`-style opt-in for resource types (files, sockets, handles), where "must be consumed" is exactly right.

### 2.2 Compile generic code once (fast compilation)

Rattle passes type sizes/method tables at runtime (Swift-style) and treats monomorphization as an optional optimization — this is the single biggest source of its 7–27× compile-speed advantage over Rust.

- Magic's G1-6 design already follows this shape: **one generic C hash table** (`magic/csrc/magic_gmap.c`) serves every `HashMap[K, V]`/`Set[T]`, with a runtime hash/eq table instead of per-combination monomorphization.
- **Adopt**: prefer table-driven implementations for new generic stdlib (containers, formatting). Reserve monomorphization for performance-critical paths only, and make it explicit in codegen (it already is: `instantiate_class`/`instantiate_function`).
- **Guardrail**: track monomorphized-instantiation counts in `magic build` output so compile-time bloat is visible.

### 2.3 Region/arena allocation (fast execution)

Rattle's `Region` trait enables bulk allocation/free. Note its own weakness: 4M small `Vec` allocations were **33.9× slower** than Rust — per-object refcounting and general-purpose allocators are the tax to avoid.

- **Adopt**: an `arena` stdlib module (bump allocator, bulk drop) for batch workloads (parsers, builders, per-frame game state), implemented on top of the existing C runtime. Objects allocated in an arena bypass `Rc` refcount updates; dropping the arena drops everything in one pass.
- This composes with ownership: an arena handle is itself a linear-ish resource (must be `free`d or dropped exactly once).

### 2.4 Fast compilation mechanics

- **Adopt**: module-level IR/typecheck caching keyed by source hash, so `magic build` recompiles only changed modules; `-O0` stays the default for dev builds (already true), `--debug` keeps the lightweight pipeline.
- **Adopt (later)**: incremental ownership-checking — only recheck functions whose module changed.

## 3. What we do not adopt (yet)

| Rattle feature | Reason |
|---|---|
| Dependent types / `requires`/`ensures` proofs | Far too heavy for Magic's scope; revisit post-1.0 as lightweight `assert`-contract linting. |
| Fully verified backend | Magic uses LLVM; writing a verified backend is out of scope. |
| Runtime generic tables for *everything* | Magic's perf-critical code (numerics) benefits from monomorphization; keep both paths. |
| Bazel-based build graph | mago's `mago.toml` + lockfile model is adequate. |

## 4. Plan integration

| Item | Where it lands |
|---|---|
| `Copy`/`Drop` trait syntax + leak lint | Gen 3 (post-1.0), new RFC |
| Table-driven generics guardrail (instantiation count in build summary) | `magic/build.py` summary, small change |
| `arena` stdlib module | stdlib phase 4 |
| IR/typecheck caching | `magic/build.py`, toolchain track |
| Leak-detection lint ("value never consumed") | `magic/linter`, toolchain track |

## 5. References

- Rattle repository and docs: `GUIDE.md`, `REFERENCE.md` (types are linear unless `Drop`; generic code compiled once)
- Independent benchmarks: [weklund/rattle-bench](https://github.com/weklund/rattle-bench) — compile speed 7.2–27.6× vs Cargo; small-allocation regression 33.9×
