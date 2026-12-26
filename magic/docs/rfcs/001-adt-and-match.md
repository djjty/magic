**English** | [简体中文](../../docs_zh/rfcs/001-adt-and-match.md)

# RFC 001: Algebraic Data Types and `match`

- **Status:** Implemented
- **Authors:** Magic design team
- **Date:** 2026-07-24

## Summary

This RFC specifies first-class **payload enums** (algebraic data types), **tagged-union memory layout**, **drop/move semantics**, and **`match` destructuring** with **compile-time exhaustiveness**. It defines a migration path from the current Gen2 MVP that lowers enums to `int` tags (`enum_lower.py`) toward native ADT codegen, and a **unification roadmap** for bootstrap `Option`/`Result` (see `magic/adt.py`) versus user-defined enums.

## Motivation

Magic today supports surface syntax for `enum` and `match`, but the compiler lowers enums to integer constants and `match` to `if/elif` chains before type checking (`magic/enum_lower.py`). Exhaustiveness is checked pre-lowering (`magic/enum_check.py`), which is correct for unit enums but insufficient once variants carry payloads.

Gen1 bootstrap ADTs (`Option[T]`, `Result[T, E]`) use tag constants in `magic/adt.py` and dedicated typechecker/codegen paths. User enums should converge on the same representation so `match` can destructure payloads uniformly and drop logic is shared.

Goals for Magic 1.0 (Gen2, roadmap G2-1):

1. Payload-carrying variants with correct move/drop at variant boundaries.
2. `match` with wildcard, binding, and optional guards.
3. Non-exhaustive `match` is a **compile error** (already MVP for unit enums).
4. Clear downgrade story from int-based MVP for existing tests and cookbooks.

## Detailed design

### Syntax (BNF sketch)

Extends [`language_spec.md`](../language_spec.md) §3:

```
enum_decl      ::= "enum" NAME [ type_params ] ":" NEWLINE INDENT variant+ DEDENT
variant        ::= NAME [ "(" field_list ")" ]
field_list     ::= field ( "," field )*
field          ::= NAME ":" type_expr

match_stmt     ::= "match" expr ":" NEWLINE INDENT case+ [ wildcard_case ] DEDENT
case           ::= "case" pattern [ "if" expr ] ":" NEWLINE INDENT stmt+ DEDENT
pattern        ::= enum_pattern | bind_pattern | "_"
enum_pattern   ::= NAME "." NAME [ "(" pattern_list ")" ]
bind_pattern   ::= NAME
pattern_list   ::= pattern ( "," pattern )*
```

Examples:

```magic
enum Shape:
    Circle(r: float64)
    Rect(w: float64, h: float64)

def area(s: Shape) -> float64:
    match s:
        case Shape.Circle(r) if r > 0.0:
            return 3.14159 * r * r
        case Shape.Rect(w, h):
            return w * h
        case _:
            return 0.0
```

Unit variants omit parentheses: `enum Color: Red | Green | Blue` (pipe syntax sugar TBD; MVP uses indented names as today).

### Type rules

| Rule | Description |
|------|-------------|
| **Enum type** | `Shape` is a nominal type distinct from `int`. |
| **Variant constructor** | `Shape.Circle(r)` returns `Shape`; fields must match declared types. |
| **Move on construction** | Move-typed fields are moved into the enum value; Copy fields are copied. |
| **Borrow in match** | `ref self` + `match self` may bind `ref r: float64` in patterns (Phase 2); MVP: by-value match only. |
| **Exhaustiveness** | Every variant must appear in `case` arms or a wildcard `_` must cover the remainder. |
| **Guards** | `case Pat if cond:` — `cond` must be `bool`; pattern bindings in scope in guard. |
| **Generic enums** | Deferred; `Option[T]` remains built-in until G2-3. |

Typechecker additions:

1. Resolve `match` subject type to enum or bootstrap ADT.
2. Track covered variant set per arm; error if union ≠ all variants.
3. Unify payload bindings with field types from variant declaration.
4. Reject duplicate patterns covering the same variant (unless guarded disjoint — Phase 2).

### Memory layout (tagged union)

All enum values share one **tagged union** layout:

```
struct EnumShape {
    i32 tag;           // variant discriminant, stable per enum
    union payload {
        struct { float64 r; } circle;
        struct { float64 w; float64 h; } rect;
    } u;
}
```

Rules:

| Aspect | Rule |
|--------|------|
| **Tag width** | `i32` for ≤ 2³¹ variants; document overflow as compile error. |
| **Alignment** | Union aligned to max field alignment; tag padded to union start. |
| **Empty payload** | Unit variant: tag only (optional zero-size union member). |
| **Size** | `sizeof(tag) + max(sizeof(variant payloads))` with tail padding. |
| **Drop** | Switch on tag; drop active payload fields only. |
| **Move** | Bitwise move of entire struct if all fields are Copy or already moved-out; else per-field move on assignment. |
| **Clone** | Not default; explicit `Clone` trait later. |

Bootstrap ADT alignment:

| Type | Tag constants (`adt.py`) | Unification target |
|------|--------------------------|-------------------|
| `Option[T]` | `NONE=0`, `SOME=1` | Same layout as `enum Option[T]: None | Some(T)` |
| `Result[T,E]` | `OK=0`, `ERR=1` | Same as `enum Result[T,E]: Ok(T) | Err(E)` |

Phase 1 keeps separate codegen paths but **identical layout** so migration is binary-compatible within a major version.

### `match` lowering (codegen outline)

**Phase A (current MVP):** `enum_lower.py` → int tags + if/elif; no payloads.

**Phase B (this RFC):**

1. **Parse/typecheck** on high-level `Match` AST (before int lowering).
2. **Exhaustiveness** via `enum_check.py` extended for wildcards and payload patterns.
3. **Codegen** emits switch on `tag` (LLVM `switch` or chained compare for small N):
   - Extract payload fields into locals (GEP into union).
   - Run arm body with bindings in scope.
   - On arm exit, no drop of matched value if moved into bindings; otherwise drop subject if owned.
4. **Guards:** emit inner `if guard` after tag match.

Pseudo-IR:

```llvm
; subject: %shape : Shape*
%tag = load i32, %shape.tag
switch i32 %tag, label %unreachable [
  i32 0, label %case_circle
  i32 1, label %case_rect
]
```

### Drop and move at match boundaries

| Scenario | Behavior |
|----------|----------|
| `match x:` by value | Move `x` into match; drop unused payload after arm (if bindings don't consume all fields). |
| Binding `case V(a, b):` | Move fields `a`, `b` out of payload. |
| Wildcard `case _:` | Drop entire value (all fields). |
| Partial move | Forbidden — arm must consume or drop all move fields. |

Ownership pass (`ownership.py`) gains suspend points at match arms: each arm is a sub-scope for bindings.

### Unification roadmap: bootstrap vs user enum

| Milestone | Action |
|-----------|--------|
| **M0 (now)** | `Option`/`Result` in typechecker; user enum → int downgrade |
| **M1** | Native enum layout; user unit enums stop int lowering |
| **M2** | Payload enums; `Some(x)` desugars to same ctor as `Option.Some(x)` internally |
| **M3** | Surface syntax unification: `Option`/`Result` become `enum` in stdlib prelude |
| **M4** | Remove duplicate `adt.py` tag special cases from typechecker |

### Migration from `enum_lower` int downgrade

1. **Feature flag** `--enum=adt|legacy` (default `adt` once stable).
2. **Legacy mode** preserves current behavior for `tests/test_gen2.py` during transition.
3. Source compatibility: unit enums without payloads compile unchanged; runtime representation changes from `int` to tagged union — **semver minor** with release note.
4. Cookbook examples ([`cookbook.md`](../cookbook.md)) updated to payload form where illustrative.

## Alternatives considered

| Alternative | Rejected because |
|-------------|------------------|
| Keep int enums forever | No payloads, poor interop with `Option`/`Result`, weak type safety |
| Box all payloads on heap | Extra allocation; against systems-language goals |
| Python-style string enum | No exhaustiveness, no move semantics |
| Separate `switch` statement | Duplicates `match`; Rust-style single construct preferred |

## Migration / compatibility

- **0.4.x → 1.0:** Unit enums change runtime layout; lint suggests explicit migration when `--enum=legacy` off.
- **`errors` module structs:** Remain until M3; not blocked by user enum ADT.
- **Reflection:** `typeid` for enums returns stable enum name; variant metadata TBD (open question).

## Test plan

| Test | Acceptance criteria |
|------|---------------------|
| `tests/test_gen2.py` | Unit enum + exhaustive match still pass (legacy or ADT mode) |
| `tests/test_enum_payload.py` (new) | Construct/destruct payload; move field out |
| `tests/test_enum_drop.py` (new) | Drop runs only active variant fields |
| `tests/test_enum_exhaustive.py` (new) | Missing variant → compile error with variant names |
| `tests/test_enum_guard.py` (new) | Guard false skips arm; true runs body |
| `tests/test_option_result_layout.py` (new) | `Option`/`Result` tag values match `adt.py` constants |
| AOT + JIT | Both backends emit identical tag values |

## Status (2026-07-24)

- [x] Tagged-union ADT layout (`enum_lower` ADT mode, default)
- [x] `enum_check` wired in `compile.py` (hard error)
- [x] `match` IR codegen with wildcard and guards
- [x] Payload variant syntax and MethodCall patterns
- [x] Legacy int mode via `MAGIC_ENUM_MODE=legacy`
- [x] Option/Result tag constants aligned with `adt.py` (M2 layout rules)
- [x] Option/Result surface unification with tagged-union enum model (M3; `magic/adt_unify.py`)

1. **Pipe vs indent variant syntax** — `Red | Green` or indented only?
2. **Generic user enums** — defer to G2-3 or ship with monomorphization only?
3. **`ref` patterns** — required for 1.0 or post-1.0?
4. **Exhaustiveness with guards** — prove disjointness or require wildcard fallback?
5. **C ABI for enums** — opaque handle only at FFI boundary (see RFC 004)?

## References

- [`magic/enum_lower.py`](../../magic/enum_lower.py) — current int downgrade
- [`magic/enum_check.py`](../../magic/enum_check.py) — exhaustiveness MVP
- [`magic/adt.py`](../../magic/adt.py) — bootstrap Option/Result tags
- [`docs/language_spec.md`](../language_spec.md) §3 — enum/match grammar
- [`docs/errors.md`](../errors.md) — Option/Result independence
- [`docs/roadmap.md`](../roadmap.md) G2-1
- [`docs/cookbook.md`](../cookbook.md) — user enum examples
