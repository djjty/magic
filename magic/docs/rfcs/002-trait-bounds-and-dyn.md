**English** | [简体中文](../../docs_zh/rfcs/002-trait-bounds-and-dyn.md)

# RFC 002: Trait Bounds and Dynamic Dispatch

- **Status:** Draft
- **Authors:** Magic design team
- **Date:** 2026-07-24

## Summary

This RFC specifies **generic trait bounds** (`T: Send + Hash`), **static dispatch** via impl merging, **`dyn Trait` dynamic dispatch** with vtables, **object safety** rules, and the relationship between **`fn` pointers** and **`Fn` traits**. It builds on the Gen2 MVP in `trait_lower.py` and `dyn_lower.py` and aligns with [`docs/traits.md`](../traits.md).

## Motivation

Magic 0.2.0 used class inheritance only. Gen2 introduces Rust-style traits:

- **Static dispatch MVP** merges `impl Trait for Type` methods into classes (`magic/trait_lower.py`).
- **Dynamic dispatch MVP** injects synthetic `__dyn_Trait` classes with vtable fields (`magic/dyn_lower.py`), currently limited to **single-method traits**.

For Magic 1.0 we need:

1. Generic functions constrained by traits (`fn foo[T: Display + Send](x: T)`).
2. Coherent impl rules sufficient for stdlib authors.
3. Production-quality `dyn Trait` with multi-method vtables.
4. Clear story for function pointers vs trait objects.

## Detailed design

### Syntax (BNF sketch)

```
trait_decl     ::= "trait" NAME [ type_params ] ":" NEWLINE INDENT method+ DEDENT
method         ::= "def" NAME "(" params ")" [ "->" type_expr ]

impl_decl      ::= "impl" [ generic_params ] trait_ref "for" type_expr ":" NEWLINE INDENT method+ DEDENT
trait_ref      ::= NAME [ type_args ]

generic_params ::= "[" param ( "," param )* "]"
param          ::= NAME [ ":" bound_list ]
bound_list     ::= bound ( "+" bound )*
bound          ::= NAME [ type_args ]

dyn_type       ::= "dyn" NAME [ type_args ]
```

Example:

```magic
trait Hash:
    def hash(ref self) -> uint64

trait Send:
    pass   # marker trait — no methods

def cache_key[T: Hash + Send](x: T) -> uint64:
    return x.hash()

def print_dyn(x: dyn Display) -> None:
    s: str = x.fmt()
    print(s)
```

### Static dispatch

**Lowering (existing):** `trait_lower.py` merges impl methods into target class; duplicate method names in impl replace class methods.

**Monomorphization:** Generic `fn foo[T: Trait](x: T)` duplicates per concrete `T` at call sites where `T` is known. Each copy calls the merged class method directly — **no vtable**.

**Impl merge vs vtable:**

| Context | Mechanism |
|---------|-----------|
| Concrete type known | Direct call to merged method |
| Generic with bound `T: Trait` | Monomorphized direct call |
| `dyn Trait` typed value | Vtable indirect call |

### Generic trait bounds

Type rules:

| Rule | Description |
|------|-------------|
| **Bound satisfaction** | `impl Trait for U` must exist for each bound on `T` at monomorphization site. |
| **Multiple bounds** | `T: A + B` requires both impls; method lookup merges both. |
| **Marker traits** | Empty trait body (`Send`, `Sync`) — no vtable entry. |
| **Supertraits** | `trait B: A` requires `A` bound when calling `B` methods — Phase 2. |
| **Associated types** | Declared on trait/impl; usable in annotations as `Trait.Item` (resolved via in-scope impl). |

Typechecker algorithm sketch:

```
check_generic_call(fn, type_args):
  for each param bound B on fn:
    for each concrete type T in type_args:
      require exists impl B for T
  monomorphize fn with type_args
```

### `dyn Trait` and object safety

**Representation** (extends `dyn_lower.py`):

```
struct DynDisplay {
    void* data;          // boxed concrete value or fat pointer payload
    DisplayVtable* vt;
}

struct DisplayVtable {
    void (*drop)(void* data);
    str (*fmt)(void* data);
    // future methods appended; stable order = trait definition order
}
```

**Object safety rules (MVP):**

| Allowed | Forbidden |
|---------|-----------|
| `ref self` methods | `mut self` by value |
| `-> Copy` or `-> str` returns | Generic methods on trait |
| No `Self` in parameter | `Self` by value in signature |
| `'static` or owned/`Arc` held data | Lifetimes shorter than `'static` on trait object |

**Boxing:** `__dyn_box_Trait_Type(obj)` coerces concrete `Type` to `dyn Trait` (already stubbed in `dyn_lower.py`).

**Multi-method vtable:** Extend `_trait_method` guard (currently `len == 1`) to emit one function pointer per trait method in vtable struct order.

### `fn` pointer vs `Fn` trait

| Feature | `fn(T) -> R` | `impl Fn(T) -> R` / `dyn Fn` |
|---------|--------------|--------------------------------|
| Capture | **Non-capturing only** (today) | Closures with env (future) |
| Dispatch | Direct/indirect call | Static or vtable |
| Copy | Yes | Closure env may not be Copy |
| Trait bound | `f: fn(int)->int` concrete | `F: Fn(int)->int` generic |

**MVP decision:** Do **not** unify types. Function pointers remain for C callbacks and thread entry; `Fn` trait is sugar for generic higher-order code once closures ship. Coercion `fn -> dyn Fn` is **not** automatic.

### Coherence rules (simplified)

To avoid orphan-rule complexity in 1.0:

1. **Local crate rule:** `impl Trait for Type` requires `Trait` or `Type` defined in current compilation unit (or stdlib prelude). Blanket impls require the trait to be local.
2. **No overlapping impls:** Two impls of the same trait whose applicability sets may intersect → compile error (includes blanket vs concrete and blanket vs blanket). **Trait bounds on blanket impl parameters do not make impls disjoint** (conservative; matches Rust without specialization).
3. **Blanket impls:** `impl[T] Trait for T` and `impl[T: Send + Hash] Trait for T` are parsed, checked for overlap, and **lowered per concrete receiver type** used in the program (monomorphized method merge + synthetic impl entries for `dyn`).
4. **Associated types in type expressions:** Write `Trait.Item`, `T.Item` (bounded type parameter projection), or `Self.Item` (inside trait/impl bodies). The typechecker resolves them via in-scope impls, generic bounds, or the current implementing type.
5. **Stdlib exceptions:** Compiler may provide built-in impls (`Send` for numerics) marked `#[builtin]`.

Full Rust orphan rules are a post-1.0 goal.

### Codegen outline

1. **Static:** Already handled — merged methods, direct `@Type_method` calls.
2. **Dynamic:**
   - Emit vtable globals per trait.
   - Emit `drop` shim calling concrete drop through `data` pointer.
   - Method dispatch: `load vtable[i]; indirect call`.
3. **Generic bounds:** At monomorph site, no vtable — verify impl at compile time only.

## Alternatives considered

| Alternative | Rejected because |
|-------------|------------------|
| Java-style interfaces only | No static dispatch default; heavier vtables everywhere |
| Class inheritance replaces traits | Already rejected in [`traits.md`](../traits.md) |
| Single-method dyn forever | Insufficient for stdlib `Read`/`Write`-style traits |
| Associated types in MVP | Implementation cost; generics sufficient for 1.0 |

## Migration / compatibility

- Class inheritance remains for existing code; traits are additive.
- Code using only static `impl` continues to work; first `dyn Trait` use pulls in vtable runtime.
- `trait_lower.py` behavior unchanged until multi-method dyn lands.

## Test plan

| Test | Acceptance criteria |
|------|---------------------|
| `tests/test_gen2.py` | Static trait impl + call passes |
| `tests/test_trait_bounds.py` (new) | `T: Send + Hash` rejects missing impl |
| `tests/test_dyn_single.py` (new) | `dyn Display` dispatch calls correct impl |
| `tests/test_dyn_multi.py` (new) | Two-method trait vtable order stable |
| `tests/test_object_safety.py` (new) | Invalid trait object signatures rejected |
| `tests/test_fn_vs_fn_trait.py` (new) | `fn` pointer works; no implicit `Fn` coercion |
| AOT + JIT | Vtables emitted in both modes |

- **Status:** Implemented

## Status checklist (2026-07-24)

- [x] Generic bounds `[T: Send + Hash]` in parser/typechecker
- [x] Multi-method `dyn` vtable fields (`vt_*`)
- [x] Object-safety rejection for by-value `self`
- [x] Coherence/orphan rules and associated types (`magic/trait_check.py`)
- [x] Blanket impl overlap detection (`impl[T] Trait for T` vs concrete / other blankets)
- [x] Blanket impl runtime lowering (monomorphize per used concrete type; respect bounds)
- [x] Associated type paths in annotations (`Trait.Item`, `T.Item`, `Self.Item`)

## Open questions

1. **Vtable pointer identity** — per-trait global vs per-impl?
2. **`dyn Trait` + generics** — `dyn Display` only at MVP; `dyn Trait<T>` deferred with associated types.
3. **Trait object size** — thin pointer + vtable vs fat pointer?
4. **Coherence for mago packages** — crate boundaries when modules split?

## References

- [`docs/traits.md`](../traits.md) — design contract
- [`magic/trait_lower.py`](../../magic/trait_lower.py) — static dispatch MVP
- [`magic/dyn_lower.py`](../../magic/dyn_lower.py) — dyn lowering MVP
- [`docs/language_spec.md`](../language_spec.md) §3.2
- [`docs/concurrency_plan.md`](../concurrency_plan.md) — `fn` pointers (Block A)
- [`docs/roadmap.md`](../roadmap.md) Gen2
