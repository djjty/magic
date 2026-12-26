**English** | [简体中文](../docs_zh/traits.md)

# Magic Traits and Polymorphism

> Design contract: **2026-07-24** (interview R4)  
> See also: [`language_spec.md`](language_spec.md) §3.2, [`roadmap.md`](roadmap.md) Gen2, [`ownership_design.md`](ownership_design.md)

Magic uses a **Rust-style trait system**: static dispatch by default, explicit **`dyn Trait`** for runtime vtables, and generic bounds such as `T: Send`. Traits, `impl`, bounds, associated types and `dyn Trait` are all **implemented** (RFC 001–003); class inheritance remains available alongside them.

---

## 1. Design Summary

| Aspect | Decision |
|--------|----------|
| Model | **Rust-style trait** (not Java-style interface-only) |
| Default dispatch | **Static** (monomorphized) |
| Runtime polymorphism | **`dyn Trait`** with vtable |
| Generic bounds | `fn foo[T: Display + Send](x: T) -> int` |
| **Send / Sync** | **Auto traits** + **`unsafe impl`** override |
| Timeline | **Gen2 MVP delivered** (2026-07): user `enum`/`match`, `trait`/`impl` static dispatch, bounds, associated types, `dyn Trait` vtables, `unsafe impl Send` |

---

## 2. Current

### 2.1 Class inheritance

User types use **single inheritance** and `super`:

```magic
class Animal:
    def speak(self) -> int:
        return 0

class Dog(Animal):
    def speak(self) -> int:
        return 1
```

`isinstance` and class-based `except` work on class hierarchies. Classes and traits coexist: see §4 for when to reach for which.

### 2.2 Send checking

Cross-thread APIs already enforce simplified **Send** rules (see [`concurrency_plan.md`](concurrency_plan.md)):

- `Arc[T]` + channel `send(T)` require `T: Send` (compile-time whitelist + field rules).
- `Rc[T]` is **forbidden** across threads.

Send is derived structurally (a class is Send when all its fields are), with a `!Send` field marker to opt out and `unsafe impl Send for T` to override — see RFC 003.

### 2.4 Gen2 MVP status (2026-07)

| Feature | Status |
|---------|--------|
| `trait` / `impl` | ✅ Static dispatch, bounds, blanket-impl overlap checks, associated types (`trait_lower.py`) |
| `dyn Trait` | ✅ Implemented — vtable lowering in [`magic/dyn_lower.py`](../magic/dyn_lower.py); see `tests/test_gen2.py::test_dyn_trait_dispatch` and `tests/test_rfc002_traits.py` |
| `unsafe impl Send` | ✅ MVP marker in typechecker |
| Auto Send/Sync | ⚠️ Structural rules + `!Send` field marker (see §2.2) |
| Operator-overloading traits | ✅ Implemented for `Add` `Sub` `Mul` `Div` `Neg` `Ord` `Index` — see §3.5 |

---

`fn(T) -> R` values can hold a plain function or a closure with a reference-counted environment. Copying a function value shares that environment; the value does not implement the scalar-record `Copy` marker. Function values are not unified with `impl Fn(T) -> R`.

---

## 3. Reference

### 3.1 Trait definition and impl

A trait method declared without a body uses `pass` as its placeholder:

```magic
trait HasValue:
    def value(ref self) -> int:
        pass

class Cell:
    n: int
    def __init__(self) -> None:
        self.n = 5

impl HasValue for Cell:
    def value(ref self) -> int:
        return self.n
```

Static dispatch happens through a **bounded type parameter**; the call is
monomorphized to `Cell::value`:

```magic
def read[T: HasValue](x: T) -> int:
    return x.value()
```

An `impl` method is *not* added to the class as an inherent method: `c.value()`
on a plain `Cell` reports `undefined method: Cell.value`. Reach it through a
bound or through `dyn`.

### 3.2 Dynamic dispatch (implemented)

`dyn Trait` is lowered to a vtable by [`magic/dyn_lower.py`](../magic/dyn_lower.py).
A concrete value is passed where a `dyn` parameter is expected and the dispatch
happens at runtime:

```magic
def show(g: dyn HasValue) -> int:
    return g.value()

def main() -> int:
    c: Cell = Cell()
    return show(c)
```

Coherence and blanket-impl overlap are checked at compile time (RFC 002).
**Object safety** is not yet enforced as a separate rule set: `Self`-by-value
methods and generic methods on trait objects are simply untested territory.

### 3.3 Generic constraints

```magic
def send_value[T: Send](x: T) -> int:
    return 0
```

Multiple bounds are written `[T: Display + Send]`. Associated types are
projected as `Trait.Item`, `T.Item` or `Self.Item` in annotations; an unbounded
or ambiguous projection is rejected.

### 3.4 Send and Sync

| Trait | Meaning | Derivation |
|-------|---------|------------|
| **Send** | Safe to **move** to another thread | Auto for Copy types; struct Send if all fields Send |
| **Sync** | Safe to **share** via `Arc`/ref across threads | Auto rules + `Mutex[T]` wrapper |

**Override:**

```magic
unsafe impl Send for MyType:
    pass
```

Used when the compiler cannot prove safety (FFI handles, custom atomics). `unsafe fn` and `unsafe:` blocks are implemented (see [`language_spec.md`](language_spec.md) §4).

### 3.5 Operator overloading

A built-in trait maps each overloadable operator to one method name. Implement
the trait for your class and the operator is rewritten to that method call during
type checking:

| Trait | Operator | Method |
|-------|----------|--------|
| `Add` | `+` | `add` |
| `Sub` | `-` | `sub` |
| `Mul` | `*` | `mul` |
| `Div` | `/` | `div` |
| `Neg` | unary `-` | `neg` |
| `Ord` | `==` `!=` `<` `<=` `>` `>=` | `cmp` |
| `Index` | `x[i]` | `index` |

```magic
class Vec:
    x: int
    def __init__(self) -> None:
        self.x = 21

impl Add for Vec:
    def add(ref self, ref other: Vec) -> int:
        return self.x + other.x

def main() -> int:
    a: Vec = Vec()
    b: Vec = Vec()
    return a + b          # 42
```

All six comparison operators go through `Ord::cmp`, so an `impl Eq` does not make
`==` work. There is no trait for `%`, `**` or the bitwise and shift operators, and
the left operand's class must be statically known:

```text
operator == is not defined for `Vec`; add `impl Ord for Vec` with a `cmp` method
operator + needs a known class on the left to look up `impl Add`
```

### 3.6 Integration points

| Subsystem | Trait role |
|-----------|------------|
| **spawn / channel** | `T: Send` on transferred values |
| **HashMap K/V** | All built-in hash/equality types; user-defined `Hash + Eq` support is planned. See [`limitations.md`](limitations.md) §9 |
| **Iterators** | `trait Iterator` for collections stdlib refactor |
| **Errors** | `trait Error` + `From` for `Result` conversions — see [`errors.md`](errors.md) |

---

### 3.7 Copy and Drop

Numeric scalars and `bool` are `Copy`. A plain, non-generic class can opt in
with `#[derive(Copy)]` if all fields are owned scalars and it has no base
classes or destructor. Passing or assigning an instance by value copies its
payload, so mutating the new instance does not mutate the source. Generic
functions can require the built-in `T: Copy` bound:

```magic
#[derive(Copy)]
class Point:
    x: int

    def __init__(self, x: int) -> None:
        self.x = x

def duplicate[T: Copy](value: T) -> T:
    return value
```

Classes, collections, and resource handles remain affine by default: ownership
can move, and a still-owned value is destroyed at scope exit. A concrete,
non-generic class can add a destructor through the built-in `Drop` trait:

```magic
class Ticket:
    id: int

    def __init__(self, id: int) -> None:
        self.id = id

impl Drop for Ticket:
    def drop(mut self) -> None:
        print(self.id)
```

The compiler calls the hook, not the user. It runs once at final release:
moving a value transfers that responsibility to the new owner. The concrete
class's hook runs before base hooks, then owned fields are released in layout
order (declaration order within a class). Lists release their elements from
first to last. A `Drop` value can move into a list literal or `append`; moving
it out of an index or replacing it at an index is not supported. An uncaught
exception in a destructor does not stop cleanup or replace an exception
already being unwound; handle any cleanup errors inside the hook.

`Rc` and `Arc` run the hook when the last strong reference is released.
Strong cycles are not collected, so a `Drop` hook cannot break them on its
own. `Drop` is incompatible with `Copy` and `#[derive(Copy)]`. It is only a
destructor hook, not a generic bound or a `dyn` interface. General `impl Copy`
and composite Copy fields are still deferred. `magic lint` reports
`value-never-consumed` for recognizable owned resources that are bound but
never observed; it does not analyze every control-flow path.

## 4. Migration from Classes

Classes remain for **owned data + methods**. Traits add **shared behavior** without forcing inheritance diamonds:

| Pattern | Class-based | Trait-based |
|---------|-------------|-------------|
| Interface-like API | Abstract base class | `trait` + `impl for` |
| Runtime plugin | `fn` pointer or class | `dyn Trait` |
| Generic algorithm | Monomorphized class methods | `T: Trait` bounds |

Existing class code **need not** migrate; traits augment rather than replace classes.

---

## 5. Open Items

| Topic | Status |
|-------|--------|
| Operator overloading for `%`, `**`, bitwise and shift | No trait exists for these |
| Object-safety rule set for `dyn` | Not enforced separately |
| `dyn Trait` holding `ref`/`mut` borrows | Untested; assume `'static` + Arc only |
| `fn` vs `Fn` trait unification | TBD |
| Iterator trait design | TBD before collections refactor |
| First derived stdlib traits (`Clone`, `Debug`) | Tied to general derive support; RFC 007 templates do not define new derives |

---

## Related Documents

| Document | Content |
|----------|---------|
| [`language_spec.md`](language_spec.md) | Type system design target |
| [`roadmap.md`](roadmap.md) | Gen2 G2-2, G2-5 |
| [`types.md`](types.md) | Current type inventory |
| [`ownership_design.md`](ownership_design.md) | Move/borrow + Arc |
| [`concurrency_plan.md`](concurrency_plan.md) | Send checks today |
| [`limitations.md`](limitations.md) | Verified known limitations |
