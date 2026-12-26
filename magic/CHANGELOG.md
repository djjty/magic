# Changelog

All notable changes to the Magic language compiler and toolchain are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project tags releases with semantic-style version labels (`0.x` language milestones, `1.0-rc.x` roadmap candidates).

## [Unreleased]

### Added — language surface

- **Full operator set**: `and` / `or` / `not` with short-circuit evaluation, `%`, `//`, `**`, bitwise `& | ^ ~ << >>`, and all twelve compound assignments (`+= -= *= /= //= %= **= &= |= ^= <<= >>=`).
- **Conditional expression** `x if c else y`, and a rebuilt **13-level precedence chain**. `?` moved onto the postfix chain, so `foo()? + 1` now parses as `(foo()?) + 1` instead of `(foo() + 1)?`.
- **`break` / `continue`**, rejected outside a loop and inside `par for`; **`while … else`**.
- **Literals**: `0x` / `0b` / `0o` bases, `_` digit separators, triple-quoted multi-line strings, raw strings, and **f-strings** (`{{` / `}}` escapes; format specifiers and conversions are rejected with an explicit error rather than ignored).
- **Default parameters, keyword arguments and `*args`**, normalized to positional calls before type checking.
- **Slicing** `xs[i:j:k]` for lists **and strings**, with negative bounds and a step, copying rather than aliasing.
- **List comprehensions** with one `for` clause and one optional `if`.
- **Nested ADTs**: `Option[Result[int, str]]`, deeper nesting, and `enum` variants carrying an ADT payload.
- **Operator overloading** through built-in traits `Add` `Sub` `Mul` `Div` `Neg` `Ord` `Index`. All six comparison operators route through `Ord::cmp`; there is no trait for `%`, `**` or the bitwise and shift operators.
- **`static` and `static mut`** module-level globals. Reading or writing a `static mut` requires an `unsafe:` block, because it is deliberately outside the borrow checker; assigning to an immutable `static` is rejected.
- **`--no-ownership-check` is no longer silent**: it warns on stderr, stamps `this build skipped the borrow checker` into the generated module, and reports in the `magic build` summary. `--no-typecheck` stamps the same marker.
- Documented syntax in full: a 13-level precedence table and complete BNF in [`docs/language_spec.md`](docs/language_spec.md), a new syntax tour in `examples/p1_syntax_tour.magic`.

### Added — tooling and packaging

- `magic build` and `mago build` accept **`--debug`** (DWARF, implies `-O0`) and **`-O0`…`-O3`**, applied to both LLVM codegen and the C runtime sources.
- **mago semver ranges** (`^`, `~`, comparators, `*`, conjunctions) and **transitive dependency resolution** with conflict detection and topological ordering.
- **Lockfile v2** records `depends_on`, `requirements`, `checksum` and `url`; v1 locks are re-resolved and upgraded rather than trusted, since they omitted transitive packages.
- **Registry client**: HTTP JSON index, sha256 verified before install, `mago publish --upload`. There is **no default registry host** — pass `--registry` or set `MAGO_REGISTRY`.
- GitHub Actions CI, including installing from a built wheel and running a smoke test.
- New honest, verified limitations document: [`docs/limitations.md`](docs/limitations.md) and [`docs_zh/limitations.md`](docs_zh/limitations.md).

### Changed — behaviour changes to watch for

- **`str.index_of` returns the start index of the match.** It previously returned `start + len(needle) - 1`, so `str.index_of("abcabc", "ca")` returned `3` and now returns `2`.
- **`datetime.format(dt, fmt)` honours `fmt`.** It previously ignored the argument and always emitted `YYYY-MM-DD HH:MM:SS`.
- **`random`'s module-level generator is Wichmann-Hill**, not C `rand`. A given seed now replays the same stream on every platform, but the values a seed produces have changed.
- `asyncio.gather` is documented and implemented as a **concurrent poll** (two awaitables, `list[int]` result, first-error semantics) — the previous "sequential desugar" description was wrong.
- Two packages that both write a bare `import util` now **fail with a clear error** naming the fix instead of silently binding to whichever merged first.

### Fixed — documentation drift

- `docs/traits.md` claimed `dyn Trait` was not implemented; it is.
- `docs/language_spec.md` claimed `run_in_executor` and non-blocking I/O were not implemented; the executor is, and NIO is partial.
- `docs/guide.md` described `gather` as sequential in §11.3 and concurrent in §16.
- `docs/stdlib.md` documented 9 of 31 modules and claimed there is no `float` and no `%` operator.
- `docs/roadmap.md` was byte-corrupted (invalid UTF-8) and `README.md` had characters mangled by a GBK round-trip; both restored.
- Both roadmaps listed G1-6 (`HashMap[K,V]`) without noting that only four hardcoded key/value combinations exist.

### Known issues found while verifying the docs

- `ModuleLoader.merge` drops the `enums`, `traits`, `impls`, `unsafe_impls` and `type_aliases` buckets, so those declarations are unavailable when compiling **from a file**. See [`docs/limitations.md`](docs/limitations.md) §1.
- `elif` cannot be parsed: the parser's `elif` branch consumes the token and then requires an `if`. See §2.
- `async` function bodies must be straight-line: a `while`, a `for`, or an `if` with assignments fails with a low-level LLVM or ownership error rather than a diagnostic. See §3.

## [1.0-rc.1] - 2026-07-24

Release candidate aligning the **Gen 1–Gen 3 MVP** implementation with the 2026-07-24 design contract (`docs/roadmap.md`, `docs/language_spec.md`). Same commit as `v0.4.0`; the `1.0-rc.1` tag marks roadmap completeness for review, not a stability guarantee.

### Summary

- **485** pytest cases passing (`python -m pytest`).
- **Gen 1 (foundation)**: `let`, literal inference, tuples/destructuring, `Option`/`Result`/`?`, module `const`, `private def`, UTF-8 grapheme `str` API, expanded collections.
- **Gen 2 (expressiveness, MVP)**: `enum`/`match`, `trait`/`dyn Trait` (MVP), closures with capture, spawn with captured environment, Send/Sync scaffolding.
- **Gen 3 (ecosystem, MVP)**: hygienic macros (MVP), comptime type hooks, user `extern fn`, mago `[native]` linking story, ABI/FFI docs.
- **Concurrency**: `spawn`/`JoinHandle`, channels, `par for` / `parallel:`, async/`await` MVP (see limitations).
- **Toolchain**: `magic`/`mago` CLIs, formatter, linter, LSP, DAP (gdb), VS Code extension sources, AOT `magic build`.
- **Documentation**: English + Chinese guides, cookbook, language spec target, ownership/concurrency plans.

### Known MVP limitations (1.0-rc)

> Superseded by [`docs/limitations.md`](docs/limitations.md), which is verified against the implementation. Two entries below were wrong when written: `gather` is concurrent, and there is no macro-definition syntax at all.

- **Collections**: `HashMap[K,V]` / `Set[T]` still use a fixed set of concrete runtime implementations; not every K/V combination is available yet.
- **Async**: `await` inside `try` is rejected; `asyncio.gather` desugars to sequential `await` (not concurrent gather). *(Incorrect: gather polls both children concurrently.)*
- **Traits / dyn**: MVP subset; advanced object safety and full vtable coverage still evolving.
- **Macros**: hygienic macro system is MVP; derive macros and formatter/LSP macro awareness incomplete. *(Overstated: only two built-in expression macros exist and `macro` has no definition syntax.)*
- **mago**: local packages work; **remote registry** and Marketplace-published VS Code extension are not part of this tag.
- **Toolchain 1.0**: JIT debugging, reliable DAP line breakpoints under optimization, and full cross-file LSP navigation remain work in progress.
- **Stability**: APIs, diagnostics, and ABI are still pre-1.0; use for evaluation and feedback.

## [0.4.0] - 2026-07-24

Language **0.4.0** packages the **Gen 1 core** plus early **Gen 2/Gen 3** scaffolding delivered in the implementation session.

### Added

- **`let`** immutable bindings integrated with ownership checking.
- **Literal type inference** for integers and floats (`int32` / `int64` / `float64` defaults).
- **`Option[T]` / `Result[T,E]`** with `Some`/`None`, `Ok`/`Err`, and the **`?`** operator (alongside try/except).
- **Tuples** and destructuring; multi-value returns.
- **Module `const`** compile-time constants (no mutable globals).
- **`private def`** for module-scoped helpers (stdlib architecture).
- **`HashMap` / `Set`** generic surface (runtime specialization for common K/V; see limitations).
- **Unicode grapheme** helpers on `str` (`text` / grapheme tests).
- **Gen 2 MVP**: `enum`/`match`, traits and `dyn`, closures, extended `spawn` tests.
- **Gen 3 MVP**: macro expansion hooks, `extern`, mago native attribute paths, gen3 scaffold tests.
- **Tests**: ownership, borrow, async, mago, LSP/DAP, build/e2e, and stdlib coverage expanded to **485** passing tests.

### Changed

- Version metadata bumped from **0.2.0 (experimental)** baseline to **0.4.0** across package and editor extension manifests.

### Notes

- Prior baseline (**0.2.0**): ownership, numerics, threads, async MVP, ~30 stdlib modules, local mago, LSP/DAP — still the foundation under this release.

[Unreleased]: https://github.com/magic-lang/magic/compare/v1.0-rc.1...HEAD
[1.0-rc.1]: https://github.com/magic-lang/magic/compare/v0.4.0...v1.0-rc.1
[0.4.0]: https://github.com/magic-lang/magic/releases/tag/v0.4.0
