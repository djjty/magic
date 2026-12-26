**English** | [简体中文](../docs_zh/types.md)

# Magic Data Types

This document describes Magic's static types, literal rules, explicit conversions, strict type checking, `print` formatting, and the `type` metatype.

---

## 1. Type Inventory

### 1.1 Signed Integers

| Type | IR | Width | Range |
|------|-----|------|------|
| `int8` | i8 | 8 | −128 … 127 |
| `int16` | i16 | 16 | −32 768 … 32 767 |
| `int32` / `int` | i32 | 32 | −2³¹ … 2³¹−1 |
| `int64` | i64 | 64 | −2⁶³ … 2⁶³−1 |

`int` is an alias for `int32` (the canonical name remains `int`; the mangling suffix stays `int`).

### 1.2 Unsigned Integers

| Type | IR | Width | Range |
|------|-----|------|------|
| `uint8` | i8 | 8 | 0 … 255 |
| `uint16` | i16 | 16 | 0 … 65 535 |
| `uint32` | i32 | 32 | 0 … 2³²−1 |
| `uint64` | i64 | 64 | 0 … 2⁶⁴−1 |

### 1.3 Floating Point

| Type | IR | Precision |
|------|-----|------|
| `float32` | float | 32-bit IEEE 754 |
| `float64` | double | 64-bit IEEE 754 |

### 1.4 Boolean, Character, Byte

| Type | IR | Notes |
|------|-----|------|
| `bool` | i1 | True boolean; produced by comparisons and `true`/`false` |
| `char` | i8 (unsigned) | Alias for `uint8`; character code point |
| `byte` | i8 (unsigned) | Alias for `uint8`; raw byte |

### 1.5 Compound and Other Types

| Type | Notes |
|------|------|
| `str` | Heap string |
| `list[T]` | Homogeneous list; bare `list` defaults element type to `int` |
| `class` | User-defined class |
| `void` / `None` | No return value |
| `Rc[T]` / `weak[T]` | Reference counting / weak reference |
| `type` | Metatype (see [Section 6](#6-type-metatype)) |

---

## 2. Default Literal Types

| Literal | Default type |
|--------|----------|
| Integer `42` | `int` (`int32`) |
| Float `3.14` | `float64` |
| `true` / `false` | `bool` |
| String `"hi"` | `str` |

Untyped locals and parameters still default to `int` (`int32`).

---

## 3. Strict Type Rules

Magic uses **strict typing**: there is **no implicit conversion** between different numeric types.

### 3.1 Arithmetic `+ - * /`

- Both operands must be the **same numeric type** (except `str + str` string concatenation).
- The result type matches the operands.
- Integer `/` raises `ZeroDivisionError` when the divisor is 0; floating `/` does not check for division by zero.
- Signed integer division truncates toward zero; unsigned integers use unsigned division.

### 3.2 Comparisons `== != < > <= >=`

- Both operands must be the **same type** (numeric, `bool`, or `type`).
- The result type is `bool` (i1).
- Unsigned integer comparisons use unsigned semantics; signed integers use signed semantics.

### 3.3 Cross-Type Path: Explicit Conversion Functions Only

See [Section 4](#4-explicit-conversion-functions). Mixed-type arithmetic or comparisons report `MagicTypeError` at compile time.

### 3.4 Intentional Compatibility Relaxations

For compatibility with existing code, the following are **not** purely strict:

- `if` / `while` conditions may accept `int` truthiness (non-zero is true) or `bool`.
- `bool` expressions may be used in `-> int` returns (i1 zero-extended to i32).

---

## 4. Explicit Conversion Functions

Syntax: `TargetType(expr)`, where `TargetType` is a type name.

| Function | Target type |
|------|----------|
| `int8` … `int64` | Signed integers |
| `uint8` … `uint64` | Unsigned integers |
| `float32` / `float64` | Floating point |
| `bool` | Boolean (non-zero / non-0.0 is true) |
| `char` / `byte` | `uint8` aliases |

Internal lowering (LLVM):

- Between integers: `trunc` / `sext` (signed) / `zext` (unsigned)
- Integer ↔ float: `sitofp` / `uitofp` / `fptosi` / `fptoui`
- Between floats: `fpext` / `fptrunc`
- `bool(x)`: `x != 0`; `int(bool)`: `zext i1 → i32`

### Example

```magic
def demo() -> int:
    a: int32 = 100
    b: int64 = int64(a)
    c: float64 = float64(b)
    d: int32 = int32(c)
    u: uint32 = uint32(d)
    return int32(u)
```

---

## 5. `print` Formatting

`print(expr)` selects a `printf` format string from the expression's static type:

| Type | Format | Notes |
|------|------|------|
| `int8`/`int16`/`int32` (signed) | `%d` | sext to i32 first |
| `uint8`/`uint16`/`uint32` | `%u` | zext to i32 first |
| `int64` | `%lld` | |
| `uint64` | `%llu` | |
| `float32` / `float64` | `%f` | float32 promoted to double |
| `bool` | `%d` | 0 or 1 |
| `str` | `%s` | |
| `type` | `%s` | Name printed via type-name table |

---

## 6. `type` Metatype

### 6.1 Runtime Representation

- A `type` value is an `i32` **type_id**; a global type-name table maps ids to strings.
- Primitive type ids are allocated from 256 upward; user class ids are registered from 1 per program.

### 6.2 First-Class Type Values

When a type name appears in a **value position**, it evaluates to a type_id constant:

```magic
t: type = int32
print(t)          # prints "int32"
if t == int32:
    print(1)
```

Disambiguation: if `(` immediately follows a type name, it is a conversion/constructor call; otherwise it is a `type` value.

### 6.3 Reflection

```magic
x: int32 = 10
print(type(x))    # "int32"
print(typeid(type(x)))  # 260 (type_id for int32)
```

### 6.4 Type Aliases

```magic
type MyInt = int32
type Alias = MyInt

def f(x: Alias) -> int:
    return x
```

Aliases are expanded during typecheck/parse with zero runtime cost.

### 6.5 `isinstance`

- **Non-class** or statically decidable cases: folded to `true`/`false` constants at compile time.
- **Class instances**: object header carries a hidden `type_id`; inheritance is resolved dynamically along the MRO.

```magic
class Animal:
    pass
class Dog(Animal):
    pass

def check(d: Dog) -> int:
    if isinstance(d, Animal):
        return 1
    return 0
```

---

## 7. `list[T]` and Numeric Types

List element slots are i64 wide and are encoded/decoded by element type:

- Signed integers: `sext` / `trunc`
- Unsigned integers: `zext` / `trunc`
- `float64`: `bitcast` i64 ↔ double
- `float32`: zext/trunc + bitcast

```magic
def sum_int64() -> int:
    xs: list[int64] = [int64(1), int64(2)]
    xs[0] = int64(10)
    return int32(xs[0] + xs[1])
```

---

## 8. Example Program

```magic
def main() -> int:
    a: uint32 = uint32(200)
    b: int8 = int8(a)          # trunc → -56
    c: float64 = float64(a)
    d: bool = a > uint32(100)

    xs: list[float64] = [1.5, 2.5]
    total: float64 = xs[0] + xs[1]

    print(a)                   # %u
    print(int64(9000000000))   # %lld
    print(total)               # %f
    print(type(xs))            # list

    if d and bool(b):
        return int32(total)
    return 0
```

---

## 9. Known Limitations / Future Work

| Limitation | Notes |
|------|------|
| JIT/main return ABI | Top-level entry still returns `int32`; other numeric types need `int32(...)` wrapping |
| Very large `int64` literals | Literals are parsed as i32 then sext; use forms like `int64(1000000000)` for safe large values |
| `%` / `//`, bitwise ops | Outside this numeric matrix; modulus still uses `math.mod` (int32) |
| `if`/`while` int truthiness | See [§3.4](#34-intentional-compatibility-relaxations); not purely strict |
| `char`/`byte` | 8-bit unsigned aliases; string interaction still goes through `__char_at` / `__chr` |

---

## 10. Related Documentation

- Ownership and Copy type set: [`ownership_design.md`](ownership_design.md)
- Standard library: [`stdlib.md`](stdlib.md)
- Build and run: [`build.md`](build.md)
