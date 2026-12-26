**English** | [简体中文](../docs_zh/guide.md)

# Magic Language User Guide

> Version 0.2.0 · Complete getting-started and example handbook for new users  
> Code keywords remain in English; terminology includes brief English references where helpful.

---

## Table of Contents

1. [Introduction and Installation](#1-introduction-and-installation)
2. [Quick Start](#2-quick-start)
3. [Data Types](#3-data-types)
4. [Operators and Control Flow](#4-operators-and-control-flow)
5. [Functions](#5-functions)
6. [Ownership and Borrowing](#6-ownership-and-borrowing)
7. [Classes and Structs](#7-classes-and-structs)
8. [Generics](#8-generics)
9. [Error Handling](#9-error-handling)
10. [Concurrency](#10-concurrency)
11. [async / await](#11-async--await)
12. [Standard Library Tour](#12-standard-library-tour)
13. [Package Management with mago](#13-package-management-with-mago)
14. [Toolchain](#14-toolchain)
15. [Common Programming Examples](#15-common-programming-examples)
16. [Known Limitations and Roadmap](#16-known-limitations-and-roadmap)
17. [Frequently Asked Questions (FAQ)](#17-frequently-asked-questions-faq)

---

## 1. Introduction and Installation

Magic is a **compiled** language: the frontend (lexer, parser, type checker, ownership analysis) is implemented in Python; the backend generates LLVM IR via **llvmlite**, which can be **JIT-run** or **AOT**-linked into a standalone executable.

### 1.1 Installation

```bash
pip install -e .
```

Dependencies are listed in `pyproject.toml`: `Python >= 3.12`, `llvmlite >= 0.48`.

### 1.2 Two Execution Modes

| Mode | Command | Description |
|------|------|------|
| **JIT** | `python -m magic prog.magic` | Compile and execute in-process via LLVM JIT; fast iteration during development |
| **AOT** | `python -m magic build prog.magic -o prog` | Emit `.o` and link with gcc/cc; output does not require Python |

Additional JIT options:

```bash
python -m magic prog.magic --ir          # Print LLVM IR
python -m magic prog.magic --fn other    # Specify entry function
python -m magic prog.magic --args 1 2    # Pass int arguments to entry (for testing)
```

AOT builds accept optimization and debug flags:

```bash
python -m magic build prog.magic -O2 -o prog        # -O0 .. -O3
python -m magic build prog.magic --debug -o prog    # DWARF info, defaults to -O0
```

The level applies to both LLVM code generation and the C runtime sources. See
[`build.md`](build.md).

`magic build` and `mago build` enable the `.magic-cache/` build cache by
default; pass `--no-cache` for a cold frontend build. The compiler hashes each
resolved source. An unchanged import graph reuses checked LLVM IR; a changed
graph can reuse checked bodies of ordinary modules whose source and dependency
interfaces did not change. The build summary reports module hits and rechecks;
see [`build.md`](build.md#build-cache) for the full-check fallbacks. Native code
generation and linking still run. `monomorphizations: N` reports unique generic
specializations, including on a cache hit.

With no source file argument, the **REPL** starts.

### 1.3 Command-Line Overview

| Subcommand | Purpose |
|--------|------|
| (default) | JIT run / REPL |
| `build` | AOT native build |
| `lint` | Code style and static issues |
| `fmt` | Formatting |
| `mago` | Package management |
| `lsp` | Language Server |
| `dap` | Debug Adapter |

Entry program names: `magic`, `python -m magic`; also `magic-lsp`, `magic-dap`, `mago`.

### 1.4 Program Entry Point

- Recommended: define **`def main():`** (may return nothing or an `int` exit code).
- Or use **top-level statements** (compiled as `__magic_script()`).
- For AOT, one of the two is required; otherwise an error is reported.

---

## 2. Quick Start

### 2.1 Your First Program

```magic
def main():
    print("Hello, Magic")
    return 0
```

```bash
python -m magic hello.magic
```

`print` is a statement; the return value of `main` is printed to stdout as the process exit code (in JIT mode).

### 2.2 Variables and Type Annotations

Use **`let x: T = expr`** for **immutable** bindings; omit `let` for mutable locals:

```magic
def main() -> int:
    let x: int = 10
    y: int = 1
    y = y + x
    return y
```

Reassigning to a `let`-bound name is a **type error**. Type annotations remain optional for mutable bindings:

```magic
def main() -> int:
    x: int32 = 42
    y: str = "hi"
    z = 100          # Without annotation: small int literal → int32
    return x + __strlen(y)
```

- `int` is an **alias for `int32`**.
- Unannotated **small** integer literals default to **`int` (int32)**; values outside 32-bit range infer **`int64`**; float literals infer **`float64`**.

### 2.3 Building a Native Program

```bash
python -m magic build hello.magic -o hello
```

On Windows, you may use `-o hello.exe`. Requires **gcc or cc** on PATH. See [`build.md`](build.md) for details.

---

## 3. Data Types

### 3.1 Numeric Types (Full Width)

| Category | Types |
|------|------|
| Signed integers | `int8` `int16` `int32`/`int` `int64` |
| Unsigned integers | `uint8` `uint16` `uint32` `uint64` |
| Floating point | `float32` `float64` |
| Other scalars | `bool` `char` `byte` (`char`/`byte` are 8-bit unsigned aliases) |

Default literal types:

| Literal | Default type |
|--------|----------|
| `42` | `int` (int32) |
| `3.14` | `float64` |
| `true` / `false` | `bool` |
| `"hello"` | `str` |

**Strict typing**: there is **no implicit conversion** between different numeric types; use explicit constructors or conversion functions.

```magic
def main() -> int:
    a: int8 = int8(1)
    b: int16 = int16(2)
    c: int32 = 3
    d: float64 = 2.5
    return int32(a) + int32(b) + c + int32(d)
```

Integer division `/` throws on divide-by-zero; floating-point `/` does not check for zero. Signed integer `/` truncates toward zero, while `//` floors — see [§4.7](#47-three-semantic-deviations-from-python).

### 3.2 Strings, Lists, and Bytes

```magic
def main() -> int:
    s: str = "abc"
    xs: list[int] = [1, 2, 3]
    ys: list = [10, 20]       # Without type parameter, elements default to int
    bs: bytes = [byte(1), byte(2)]   # bytes is an alias for list[byte]
    append(xs, 4)
    return len(xs) + __strlen(s)
```

Out-of-bounds list indexing throws at runtime; can be caught with `try/except` (see [Section 9](#9-error-handling)).

### 3.3 Explicit Conversions

Common intrinsics / `convert` module:

```magic
import convert

def main() -> int:
    n: int = convert.str_to_int("42")
    s: str = convert.int_to_str(7)
    ch: str = convert.chr(65)    # "A"
    code: int = convert.ord("B")
    return n + __strlen(s)
```

Cross-width numerics use type constructors: `int64(x)`, `float32(1.5)`, etc.

### 3.4 The `type` Metatype and Reflection

`type` is a **first-class type value** for compile-time/runtime type comparison:

```magic
type MyInt = int32

def main() -> int:
    x: MyInt = 25
    t: type = MyInt
    if type(x) == t:
        return x
    return 0
```

| Construct | Description |
|------|------|
| `type(x)` | Static type of expression `x` |
| `int32`, `str`, etc. | Type literals |
| `typeid(t)` | Numeric ID of a type |
| `isinstance(x, T)` | Type predicate (includes class inheritance) |
| `type Alias = int32` | Type alias |

```magic
def main() -> int:
    x: int32 = 5
    if isinstance(x, int32):
        return 1
    return 0
```

`print(int32)` prints a readable type name (via the runtime type name table).

---

## 4. Operators and Control Flow

### 4.1 Arithmetic

| Operator | Meaning | Notes |
|----------|---------|-------|
| `+` `-` `*` | Add, subtract, multiply | Both operands must be the same type; `str + str` concatenates |
| `/` | Division | Integer `/` **truncates toward zero**; raises `ZeroDivisionError` for a zero divisor |
| `//` | Floor division | **Integers only**; floors like Python, see [§4.7](#47-three-semantic-deviations-from-python) |
| `%` | Remainder | Takes the sign of the **divisor**, for both integers and floats |
| `**` | Exponentiation | Right-associative; a negative integer exponent raises `ValueError` |

Comparisons are `== != < <= > >=`. They do **not** chain: write `a < b and b < c`,
not `a < b < c`.

Boolean values are **`true` / `false`** (lowercase), not Python's `True`/`False`.

```magic
def main() -> int:
    q: int = 17 // 5        # 3
    r: int = 17 % 5         # 2
    p: int = 2 ** 10        # 1024
    return q + r + p
```

`math.mod(a, b)` still exists as a zero-safe alternative to `%`, but the operator
is the normal choice now.

### 4.2 Bitwise Operators

| Operator | Meaning |
|----------|---------|
| `&` `\|` `^` | And, or, xor |
| `~x` | Bitwise complement (`~5 == -6`) |
| `<<` `>>` | Shift left, shift right |

`>>` is **arithmetic** for signed types, so the sign bit is preserved
(`-48 >> 4 == -3`), and logical for unsigned types. A shift count that is
negative or at least the operand's bit width raises `ValueError` rather than
being undefined.

Bitwise operators reject `bool` operands and point you at `and` / `or` instead.

```magic
const MASK: int = 0xFF

def main() -> int:
    packed: int = 0b1010_0000 | 0o17 & MASK
    return packed << 2 >> 1
```

### 4.3 Logical Operators

`and`, `or` and `not` short-circuit: the right operand of `and` is only evaluated
when the left is true, and the right operand of `or` only when the left is false.

**They require `bool` operands and produce `bool`** — they do not return one of
their operands the way Python's do. See [§4.7](#47-three-semantic-deviations-from-python).

```magic
def classify(n: int) -> str:
    if n != 0 and n % 3 == 0:
        return "fizz"
    return "other"
```

### 4.4 Conditional Expression

```magic
def label(n: int) -> str:
    return "zero" if n == 0 else "nonzero"
```

Only the taken branch is evaluated, and both branches must have the same type.
The form is right-associative, so `a if p else b if q else c` chains as you would
expect. The test may be `bool` or an integer.

### 4.5 Compound Assignment

All twelve operators are available:

```text
+=  -=  *=  /=  //=  %=  **=  &=  |=  ^=  <<=  >>=
```

They work on variables, attributes and list elements:

```magic
def main() -> int:
    xs: list[int] = [1, 2, 3]
    i: int = 1
    total: int = 0
    total += 10
    total *= 2
    xs[i] += 5
    return total + xs[1]
```

`x op= e` is rewritten to `x = x op e` with the target's subexpressions bound to
temporaries first, so an index is evaluated exactly once. An index expression
with side effects (`a[next()] += 1`) is rejected rather than evaluated twice.

### 4.6 Conditionals and Loops

```magic
def main() -> int:
    total: int = 0
    i: int = 0
    while i < 5:
        total = total + i
        i = i + 1
    for j in range(3):
        total = total + j
    if total > 10:
        return total
    return 0
```

`for x in xs` iterates a list; `for i in range(n)` counts.

**`break` and `continue`** work in both loop kinds. `continue` in a `for` still
runs the loop's increment, so it cannot spin forever:

```magic
def sum_odd_below(limit: int) -> int:
    acc: int = 0
    for i in range(limit):
        if i % 2 == 0:
            continue
        if i > 7:
            break
        acc += i
    return acc
```

Both are rejected outside a loop (`break outside of a loop`) and inside a
`par for` body, where a parallel reduction gives them no meaning.

**`while … else`** runs its `else` block only when the loop ends *without* a
`break`:

```magic
def main() -> int:
    i: int = 0
    r: int = 0
    while i < 3:
        i = i + 1
    else:
        r = 7          # runs: the loop finished normally
    return r
```

There is no `for … else`.

Use `elif` for additional conditions. Magic tests them in order and runs only
the first matching branch. The final `else` is optional. In `async def`, simple
branches that return a value are supported; `await` inside a branch is still
limited (see [`limitations.md`](limitations.md) §3).

### 4.7 Three Semantic Deviations from Python

These three read like Python and behave differently. Getting them wrong produces
wrong answers rather than errors, so they are worth memorising.

#### `and` / `or` return `bool`, not an operand

```magic
# Python: name = given or "anon"
# Magic:  a type error -- `or` requires bool operands, got str on the left.
name: str = given if str.len(given) > 0 else "anon"
```

Both operands must be `bool` and the result is always `bool`. `not` is likewise
`bool → bool`, so `not 0` is a type error rather than `true`.

The reason is ownership: restricting the operands to `bool` makes them Copy
types, so the borrow checker never has to reason about a value that is moved on
only one side of a short circuit.

#### `%` and `//` both floor, so the division identity holds

Both follow Python rather than C, and they agree with each other:

| Expression | Result | C would give |
|------------|--------|--------------|
| `-17 // 5` | `-4` | `-3` |
| `-17 % 5` | `3` | `-2` |
| `17 % -5` | `-3` | `2` |

`(a // b) * b + a % b == a` therefore holds for every combination of signs. That
identity is the whole point: a flooring `//` next to a C-style truncating `%`
would break it for mixed-sign operands, which is the kind of bug that only shows
up on negative input.

Note that integer `/` is separate and still truncates toward zero.

#### `str.len` counts bytes, not characters

A `str` is a NUL-terminated UTF-8 **byte** buffer:

```magic
import str

def main() -> int:
    s: str = "café"
    b: int = str.len(s)         # 5 -- bytes
    c: int = str.char_len(s)    # 4 -- characters
    return b - c
```

| Need | Function |
|------|----------|
| Byte length | `str.len` / `str.byte_len` |
| **Character count** | `str.char_len` |
| Byte at a byte index | `str.char_at` / `str.byte_at` |
| Character at a character index | `str.char_str_at` / `str.char_code_at` |

`str.slice` and `str.index_of` are byte-oriented too, so slicing at an arbitrary
offset can cut a multi-byte character in half. `to_lower` / `to_upper` fold ASCII
only.

This will not change: making `len` count characters would silently alter the
meaning of existing code instead of breaking it loudly.

### 4.8 Number and String Literals

Integers accept three non-decimal bases, and `_` may separate digits anywhere:

```magic
def main() -> int:
    mask: int = 0xFF
    binary: int = 0b1010_0000
    octal: int = 0o755
    big: int = 1_000_000
    wide: int64 = 0xDEAD_BEEF        # exceeds int32, so annotate int64
    ratio: float64 = 1_0.2_5
    return octal
```

The literal's value still drives inference: `0xDEAD_BEEF` does not fit in `int32`,
so assigning it to an `int` is a type error.

Strings may use `"` or `'`. **Triple-quoted** strings span lines and keep `#` as
data rather than starting a comment; **raw** strings (`r"…"`) keep backslashes
verbatim:

```magic
def main() -> int:
    banner: str = """P1 syntax tour
==============="""
    path: str = r"C:\temp\new"      # no escape processing
    print(banner)
    print(path)
    return 0
```

Supported escapes are `\n`, `\t`, `\\`, `\"` and `\'`. Anything else is an error
rather than silently passed through.

### 4.9 f-strings

`f"…"` interpolates `{expr}` holes. Each hole is a full expression, so calls,
indexing and slices all work; `{{` and `}}` produce literal braces:

```magic
def describe(label: str, value: int) -> str:
    return f"{label}={value} braces={{kept}}"
```

Interpolation accepts `str`, `bool` and the numeric types. Format specifiers
(`{x:.2f}`) and conversions (`{x!r}`) are **rejected with a clear error** rather
than ignored, so a formatted string never silently loses its formatting.

### 4.10 Slicing and List Comprehensions

Lists and strings support `xs[start:stop:step]`, with all three parts optional,
negative bounds counting from the end, and the same semantics as Python:

```magic
def main() -> int:
    xs: list[int] = [10, 20, 30, 40, 50]
    head: list[int] = xs[:2]        # [10, 20]
    tail: list[int] = xs[-2:]       # [40, 50]
    strided: list[int] = xs[::2]    # [10, 30, 50]
    return len(head) + len(tail) + len(strided)
```

A slice **copies**, so writing to the result does not touch the source. A step of
zero or a negative step raises `ValueError`. String slicing works the same way and
is byte-indexed, like the rest of the `str` API.

List comprehensions take one `for` clause and one optional `if`:

```magic
def main() -> int:
    xs: list[int] = [1, 2, 3, 4, 5]
    doubled: list[int] = [x * 2 for x in xs]
    odd: list[int] = [x for x in xs if x % 2 == 1]
    squares: list[int] = [i * i for i in range(4)]
    return len(doubled) + len(odd) + len(squares)
```

Not supported: a second `for` clause, a second `if`, a comprehension whose element
is itself a list, or a destructuring target. There is no dict or set comprehension
because the language has no `{...}` literal syntax. See
[`limitations.md`](limitations.md) §10.

---

## 5. Functions

### 5.1 Definition and Return

```magic
def add(a: int, b: int) -> int:
    return a + b

def main() -> int:
    return add(2, 3)
```

### 5.2 Borrow Parameters `ref` / `mut`

To avoid moving Move types out, use borrowing:

| Prefix | Meaning |
|------|------|
| `ref` | Shared borrow (read-only) |
| `mut` | Mutable borrow |
| (none) | Move by value (Move types transfer ownership) |

```magic
def show(ref s: str) -> int:
    return __strlen(s)

def push_one(mut xs: list) -> None:
    append(xs, 1)

def main() -> int:
    msg: str = "hello"
    xs: list = [10]
    push_one(xs)
    return show(msg) + __strlen(msg) + xs[0]
```

### 5.3 Function Pointers (First-Class Functions)

```magic
def double(x: int) -> int:
    return x + x

def apply(f: fn(int) -> int, x: int) -> int:
    return f(x)

def main() -> int:
    fp: fn(int) -> int = double
    return apply(fp, 7) + (fp)(3)
```

- Type syntax: `fn(int, int) -> int`
- Take function address: `fp = add` (function name is a value)
- Indirect call: `fp(1, 2)` or `(fp)(1, 2)`
- Alias: `type IntFn = fn(int) -> int`

Closures use `=>`. Each instance keeps its own environment, so even closures
returned by the same function can hold different values:

```magic
def offset(base: int, step: int) -> fn(int) -> int:
    return fn(x: int) => base + step * x

def main() -> int:
    inc: fn(int) -> int = offset(10, 2)
    return inc(5)
```

Scalars and `Copy` records are copied; `str` is snapshotted. Capturing `Rc` or
`Arc` retains a reference. Other owned values such as a list or class instance
move into the environment. The original binding is no longer usable, and the
closure may borrow the captured value each time it runs. See
[`traits.md`](traits.md#37-copy-and-drop) for `Copy` and scope-end destruction.

### 5.4 Default Arguments, Keyword Arguments and `*args`

A parameter may carry a default; a parameter without one may not follow a
parameter that has one:

```magic
def describe(label: str, value: int, width: int = 8) -> str:
    return f"{label}={value} (w{width})"
```

Callers may omit trailing defaults or pass arguments by name. Keyword arguments
are reordered into position, so the declaration order is what matters at runtime,
not the call order:

```magic
def main() -> int:
    print(describe("mask", 255))                   # width = 8
    print(describe("mask", 255, width=4))
    print(describe(label="sum", value=10))
    return 0
```

A positional argument may not follow a keyword argument. Passing the same
parameter twice, or naming a parameter that does not exist, is a compile error.

`*args` collects the remaining positional arguments. It must be the last
parameter and must annotate its **element** type:

```magic
def total(*values: int) -> int:
    sum: int = 0
    for value in values:
        sum += value
    return sum

def main() -> int:
    return total(1, 2, 3, 4)      # 10
```

This is not a real variadic ABI: `*values: int` is compiled as a single
`values: list[int]` parameter and `total(1, 2)` as `total([1, 2])`. Consequently
`extern fn` cannot take `*args`.

**Restriction**: defaults and `*args` are supported on free functions and on
`__init__`, but not on other methods — the call site has to be resolvable before
type checking, and a method's receiver type is not known that early. See
[`limitations.md`](limitations.md) §14.

---

### Macros and compile-time constants

Define a top-level template with `macro`, and call it with `!`. Put an
expression on the definition line, or indent a statement body. Block macros
are invoked as statements.

```python
macro twice(x): x + x

macro increment(dst, by):
    tmp: int = by
    dst = dst + tmp

def tick() -> void:
    print("tick")

def main() -> int:
    tmp: int = 40
    value: int = 0
    increment!(value, tmp)
    swap!(tmp, value)
    assert_eq!(tmp, 40)
    times!(2 + 3, tick())
    print(type_of!(2 + 3))  # int
    return twice!(comptime!(10 + 11))
```

`increment!`'s `tmp` cannot hide the caller's `tmp`; `dst` is an explicit
write-through parameter. `assert_eq!` raises `ValueError` with the operand
expressions on mismatch. `swap!` requires two assignable variables.
`times!` folds the nonnegative `int` count and repeats a void action, without
evaluating that action at compile time. `comptime!` folds scalar constants and
`type_of!` returns a type name, not a `type` value. Definitions and calls work
in the REPL; end a multiline definition with a blank line. See
[RFC 007](rfcs/007-hygienic-macros.md) for scope and evaluation rules.

## 6. Ownership and Borrowing

Magic applies a Rust-style **single-owner** model to **Move types** (`str`, `list`, class instances); **Copy types** (numerics, `bool`, `type`, etc.) are copied bitwise.

### 6.1 Move Semantics

Assignment, argument passing, return, `str + str`, field writes, and similar operations may **move** heap resources:

```magic
def take(s: str) -> int:
    return __strlen(s)

def main() -> int:
    a: str = "hi"
    b: str = a        # Ownership of a moves to b
    return take(b)
```

### 6.2 Block-Scoped Borrow Bindings

```magic
def demo() -> int:
    s: str = "h" + "i"
    if 1:
        ref y: str = s    # s cannot be moved while y is alive
        _ = __strlen(y)
    t: str = s            # Block ends, borrow expires, s can move again
    return __strlen(t)
```

### 6.3 Shared Ownership `Rc` / Weak References `weak`

```magic
class Node:
    value: int
    def __init__(self, v: int) -> None:
        self.value = v
    def get(self) -> int:
        return self.value

def main() -> int:
    a: Rc[Node] = Node(10)
    b: Rc[Node] = a
    return a.get() + b.get()
```

- `weak[T]` must be upgraded with `__rc_upgrade(w)` before use.
- The compiler detects **Rc strong-reference cycles** (use `--allow-rc-cycles` to downgrade to a warning).

### 6.4 Common Compile Errors and Fixes

**use-after-move** (use after move):

```magic
# Bad example — compile fails
def main() -> int:
    s: str = "hi"
    t: str = s
    return __strlen(s)    # line N: use-after-move
```

Fix: use `s` before moving, or use `ref` borrowing, or `Rc` sharing.

**Moving a borrowed parameter**:

```magic
# Error: def bad(ref s: str) -> int: t: str = s  # move shared-borrow parameter
```

**spawn without join**:

```magic
# Error: def main() -> int: t = spawn work(0); return 0  # must be joined
```

Fix: call `t.join()`, or place `spawn` inside a `parallel:` block for automatic join.

**Borrow conflict**:

```
borrow bindings are active for 's'
```

Fix: narrow the scope of `ref`/`mut` bindings, or end the borrow before moving.

### 6.5 Custom destructors

Implement `Drop` with `def drop(mut self) -> None` on a concrete class to run
cleanup before its owned fields are released. For example, an owned wrapper
can close a resource or log an event when it leaves scope. A move does not run
the destructor: the next owner, such as a list, runs it on final release.
Destructors and `Copy` are mutually exclusive. See
[`traits.md`](traits.md#37-copy-and-drop) for an example and reference-counting
behavior.

---

## 7. Classes and Structs

```magic
class Point:
    x: int
    y: int

    def __init__(self, x: int, y: int) -> None:
        self.x = x
        self.y = y

    def sum(self) -> int:
        return self.x + self.y

def main() -> int:
    p = Point(3, 4)
    return p.sum()
```

- **Single inheritance** supported: `class Dog(Animal): pass`
- First method parameter is `self`; may use `ref self` / `mut self`
- Classes with **borrow fields** have v1 restrictions: may only assign from owning parameters in `__init__`, and instances cannot be returned

---

## 8. Generics

### 8.1 Generic Functions and Classes

```magic
def identity[T](x: T) -> T:
    return x

class Box[T]:
    value: T
    def __init__(self, v: T) -> None:
        self.value = v
    def get(self) -> T:
        return self.value

def main() -> int:
    return identity(42) + Box(10).get()
```

The compiler **monomorphizes** by usage (e.g. `identity__int`, `Box__int`).

### 8.2 Multiple Type Parameters and Explicit Instantiation

```magic
class Pair[K, V]:
    key: K
    val: V
    def __init__(self, k: K, v: V) -> None:
        self.key = k
        self.val = v

def main() -> int:
    p = Pair[int, int](1, 2)
    return p.key + p.val
```

### 8.3 Nested Generics

```magic
class Nest[T]:
    items: list[T]
    def __init__(self) -> None:
        self.items = []
    def push(self, v: T) -> None:
        append(self.items, v)

def main() -> int:
    n = Nest[int]()
    n.push(10)
    return n.items[0]
```

### 8.4 Standard Library Generic Collections

```magic
from collections import HashMap

def main() -> int:
    weights: HashMap[str, float64] = HashMap[str, float64]()
    weights.set("apple", 1.5)
    weights.set("pear", 2.5)
    if weights.get("apple") > 1.0:
        return weights.len()
    return 0
```

Keys, values, and set elements may be strings, booleans, floats, or integers of
any built-in width. `set` and lookup methods borrow string arguments; the map
keeps its own copies and returns an independent string from `get`. A missing
key returns the value type's zero, `false`, or the empty string. Use `has` to
distinguish a missing key from a stored default value. Floating-point keys treat
`-0.0` and `0.0` as the same key and group all NaNs into one key.

---

## 9. Error Handling

### 9.1 try / except / finally

```magic
def safe_div(a: int, b: int) -> int:
    try:
        return a / b
    except:
        return -1

def main() -> int:
    return safe_div(10, 0)
```

### 9.2 Typed except and raise

Built-in and user exception types:

```magic
def main() -> int:
    try:
        x = 1 / 0
    except ZeroDivisionError:
        return 2
    except:
        return 0
    return 0
```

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

`raise` may take an expression: `raise 42` or `raise ValueError(7)`.

### 9.3 The `errors` Module (Result Style)

```magic
import errors

def main() -> int:
    ok: errors.ResultInt = errors.ok_int(42)
    if ok.ok:
        return ok.value
    return 0
```

`errors` provides `ResultInt` / `ResultStr` and `ok_*` / `err_*` constructors for explicit error values (non-exception path).

---

## 10. Concurrency

> Thread-related JIT execution requires **gcc** to link native runtime such as `magic_thread.c`.

### 10.1 spawn and join

```magic
def sq(n: int) -> int:
    return n * n

def main() -> int:
    t1 = spawn sq(10)
    t2 = spawn sq(20)
    return t1.join() + t2.join()
```

`spawn expr` returns a **`JoinHandle`**, which must be **`join()`**ed, or placed in a `parallel:` block for automatic join.

Pass multiple positional arguments as in `spawn work(3, "label", xs)`, or start
a zero-argument closure as in `spawn fn() => base + step`. Spawn moves owned
arguments, copies scalars and retains `Arc` arguments. Borrowed arguments and
non-`Send` captures, including `Rc` and `weak`, are rejected.

`join()` returns `int`. On an uncaught Magic exception in a worker it returns
`-1`, but `-1` can also be a successful result. Query `h.join_status()` to
distinguish them: `0` means success, `1` means worker failure, `2` means not
joined yet, and `3` means the worker could not start (`join()` returns `-1` as
well). The status remains readable after joining. The exception itself does
not cross threads. Raw `thread` APIs keep their existing behavior.

### 10.2 par for (Parallel Reduction)

```magic
def main() -> int:
    xs: list[int] = [1, 2, 3, 4, 5]
    total: int = 0
    par for x in xs:
        total = total + x * x
    return total
```

Loop bodies must be in a parallel-reducible form (compiler generates `__par_for_sum_*`, etc.).

### 10.3 parallel: Structured Block

```magic
def work(n: int) -> int:
    return n * n

def main() -> int:
    parallel:
        _: JoinHandle = spawn work(3)
        _: JoinHandle = spawn work(4)
    return 1
```

At block end, unjoined `JoinHandle`s are **automatically joined**. Explicitly
join and query the status inside the block if you need to handle worker failure.

### 10.4 Arc, Channel, Mutex

**Arc** (atomic reference counting, Send across threads):

```magic
class Counter:
    count: int
    def __init__(self, n: int) -> None:
        self.count = n

def main() -> int:
    shared: Arc[Counter] = Counter(0)
    clone: Arc[Counter] = shared
    return clone.count
```

`Rc[T]` **cannot** be passed to `spawn` (not Send); use `Arc[T]` for cross-thread sharing.

**Channel** (low-level intrinsics):

```magic
def main() -> int:
    ch: int64 = __chan_new(int64(8))
    _: int = __chan_send(ch, int64(21))
    v: int64 = __chan_recv(ch)
    __chan_close(ch)
    return int32(v)
```

**Mutex**: `__mutex_new` / `__mutex_lock` / `__mutex_unlock` / `__mutex_free`.

`import thread` provides higher-level wrappers (e.g. `thread.spawn_raw`).

---

## 11. async / await

Async MVP includes state-machine lowering and basic `asyncio` module APIs.

### 11.1 Basic Usage

```magic
import asyncio

async def work() -> int:
    _: int = await asyncio.sleep_ms_async(30)
    return 42

def main() -> int:
    return asyncio.run(work())
```

You may also drive tasks manually:

```magic
async def half(n: int) -> int:
    return n / 2

async def main_async() -> int:
    x: int = await half(10)
    return x

def entry() -> int:
    t = main_async()
    while t.poll() == 0:
        pass
    return t.get()
```

### 11.2 gather

```magic
import asyncio

async def fetch(n: int) -> int:
    _: int = await asyncio.sleep_ms_async(5)
    return n * 10

async def main_async() -> int:
    combined = asyncio.gather(fetch(2), fetch(3))
    xs: list[int] = await combined
    return xs[0] + xs[1]

def entry() -> int:
    return asyncio.run(main_async())
```

`gather` is **genuinely concurrent**: the compiler synthesises a task that polls
both children in each round and returns as soon as both finish, reporting the
first failure. It is limited to **exactly two** awaitables and always produces
`list[int]`.

### 11.3 Current Limitations (Important)

| Limitation | Description |
|------|------|
| **Straight-line bodies only** | An `async def` whose body contains a `while`, a `for`, or an `if` with assignments fails to compile, usually with a low-level message such as `Operands must be the same type` or `undefined variable`. `await` must appear at the top level of the body, not nested in a block. See [`limitations.md`](limitations.md) §3 |
| **`await` inside `try`** | Compile error: `await inside try is not supported in async MVP` |
| **`await` plus `break`/`continue` in one loop** | Rejected explicitly instead of mis-compiled |
| **`asyncio.gather` shape** | Concurrent, but exactly two awaitables and a `list[int]` result; a child returning `-1` is treated as a failure because `-1` is the error sentinel |
| **Async executor (C-R1)** | `run_in_executor(f, x)` works and submits to the C thread pool; pool sizing is not configurable |
| **Non-blocking I/O (C-B3)** | Partial: reactor poll plus async socket `connect`/`read`/`write`. `accept_async` can only be driven by explicit `poll()`, not `await` |

---

## 12. Standard Library Tour

The 32 modules live under `magic/stdlib/` and are used via **`import module_name`**. Full API: [`stdlib.md`](stdlib.md), including the [`arena`](stdlib.md#arena) bump allocator.

> **Recent behaviour changes.** Three stdlib fixes change results for code that
> already worked:
>
> - `str.index_of` now returns the **start** index of the match. It used to
>   return `start + len(needle) - 1`, so `str.index_of("abcabc", "ca")` returned
>   `3` and now returns `2`.
> - `datetime.format(dt, fmt)` now **honours `fmt`**. It previously ignored the
>   argument and always emitted `YYYY-MM-DD HH:MM:SS`.
> - `random`'s module-level generator is now **Wichmann-Hill** rather than C
>   `rand`, so a given seed produces a different (but now cross-platform stable)
>   sequence.

### 12.1 Module Quick Reference

| Module | Purpose |
|------|------|
| `math` | Integer math (`gcd` `pow` `abs` …) |
| `str` | Strings (`len` `concat` `eq` …) |
| `list` | `list[int]` algorithms (`sum` `reverse` …) |
| `convert` | Type conversions |
| `collections` | Deque, Map, Set, Heap, HashMap, LinkedList, BST, etc. |
| `json` / `csv` | Serialization |
| `file` / `fs` | Files and directories |
| `datetime` / `time` / `timezone` | Time |
| `os` / `sys` | Environment variables, argv, exit |
| `random` / `hashlib` / `base64` | Random and hashing |
| `logging` | Simple logging |
| `algo` | Sorting, searching, etc. |
| `path` / `url` | Paths and URLs |
| `io` | `println`, etc. |
| `thread` / `asyncio` | Concurrency |
| `socket` / `subprocess` / `requests` | Network and processes (native; some require gcc) |
| `struct` / `test` / `errors` | Binary layout, test helpers, Result |

**Constraint**: stdlib modules **cannot** call sibling functions in the same module directly; user code calls them normally via `import`.

### 12.2 Common Examples

**math + str + list** (see `examples/stdlib_tour.magic`):

```magic
import math
import str
import list

def main():
    g: int = math.gcd(12, 8)
    rep: str = str.repeat("ab", 2)
    xs: list[int] = [1, 2, 3, 4]
    return g + str.len(rep) + list.sum(xs)
```

**json**:

```magic
import json
import str

def main():
    v: json.JsonValue = json.loads("42")
    s: str = json.dumps(v)
    return str.eq(s, "42")
```

**file I/O**:

```magic
import file
import str

def main():
    f: file.File = file.open("out.txt", "wb")
    _: int = file.write(f, "hello")
    _: int = file.close(f)
    r: file.File = file.open("out.txt", "rb")
    body: str = file.read_all(r)
    _: int = file.close(r)
    return str.eq(body, "hello")
```

**hashlib**:

```magic
import hashlib
import str

def main():
    digest: str = hashlib.md5("abc")
    expected: str = "900150983cd24fb0d6963f7d28e17f72"
    return str.eq(digest, expected)
```

**datetime**:

```magic
import datetime
import str

def main():
    dt: datetime.DateTime = datetime.from_epoch(int64(946684800))
    s: str = datetime.format(dt, "%Y-%m-%d %H:%M:%S")
    return str.eq(s, "2000-01-01 00:00:00")
```

**sys.argv**:

```magic
import sys

def main():
    args: list[str] = sys.argv()
    return sys.argc()
```

Low-level intrinsics are also available: `__argv()`, `__argc()` (filled by the C runtime in AOT).

---

## 13. Package Management with mago

mago manages **`mago.toml`** projects, **`mago.lock`** lockfiles, and **`.mpg`** distribution packages.

### 13.1 mago.toml

```toml
name = "my-app"
version = "0.1.0"
entry = "src/main.magic"

[dependencies]
greet = "0.1.0"
# greet = { path = "../greet-lib" }

[native]
myext = "csrc/myext.c"
```

### 13.2 Common Workflow

```bash
mago init my-app
mago add greet 0.1.0
mago install
mago run
mago build -o my-app
mago publish          # Produces my-app-0.1.0.mpg
mago install pkg.mpg  # Install to ~/.magic/packages/
```

Also available via `python -m magic mago ...`.

### 13.3 Dependencies and Namespaces

Application entry example (`examples/mago/demo-app`):

```magic
import greet

def main():
    return greet.hello()
```

Import submodules within a package: `import greet__format` (package and module names joined with `__`). See [`mago.md`](mago.md) for details.

---

## 14. Toolchain

### 14.1 magic lint

```bash
python -m magic lint src/main.magic
```

Checks include: `unused-variable`, `unused-import`, `shadowed-name`, `unreachable-code`, `empty-except`, `naming-convention`, etc.
In straight-line code, `use-after-move` flags reads (including assignment RHSs) after a definite move, and `borrowed-value-store` flags storing a borrowed parameter as an owned value. The linter does not infer a move from an unknown callee or a conditional branch.

### 14.2 magic fmt

```bash
python -m magic fmt src/main.magic          # Print formatted output
python -m magic fmt src/main.magic --write  # Write back to file
```

The formatter handles expression and block `macro` definitions and `name!(...)` calls without expanding them. It keeps standalone comments at their original nesting level and returns the original source for unsupported syntax, inline comments, or unstable output.

### 14.3 LSP (VS Code)

Install the official extension from a local `.vsix` (see [VS Code section in README](../README.md)):

```bash
pip install -e .
cd editors/vscode && npm install && npm run compile && npx @vscode/vsce package
# VS Code → Extensions → Install from VSIX… → magic-0.5.0.vsix
```

Opening a `.magic` file starts the language server automatically (`python -m magic.lsp`).

You can also run the server manually:

```bash
python -m magic lsp
# or magic-lsp
```

**Settings** (VS Code):

| Setting | Description |
|---------|-------------|
| `magic.pythonPath` | Python with `magic` installed (auto-detect `.venv` / PATH if empty) |
| `magic.lspModule` | Module for `python -m` (default `magic.lsp`) |
| `magic.trace.server` | LSP trace: `off` / `messages` / `verbose` |
| `magic.build.debug` | Pass `--debug` to **Magic: Build File** (default `false`) |

Use **Magic: Run File** (Ctrl+Alt+R), **Magic: Build File** (Ctrl+Alt+B), or **Magic: Restart Language Server** from the Command Palette. On macOS, use Cmd in place of Ctrl.

**Capabilities** (stdio JSON-RPC):

| Capability | Supported |
|------|------|
| `textDocument/publishDiagnostics` | Type and ownership diagnostics on open/edit |
| `hoverProvider` | Hover type/signature |
| `completionProvider` | Keywords, symbols, and standard library modules and members |
| `definitionProvider` | Jump to local definitions and to imported names or qualified members, including aliases |
| `documentSymbolProvider` | Outline includes functions, classes, enums, traits, constants, and type aliases |
| `workspaceSymbolProvider` | Search top-level declarations by a case-insensitive partial name, even in unopened `.magic` files |

### 14.4 DAP Debugging (VS Code)

With the official extension installed, press **F5** on a `.magic` file (launch config type `magic`, default `program: "${file}"`).

Manual adapter:

```bash
python -m magic dap
# or magic-dap
```

- Requires **GDB** and a native linker such as GCC. The adapter builds an unoptimized executable with DWARF and uses GDB/MI.
- Verified breakpoints report the actual line chosen by GDB, which can differ from the requested line. Missing or pending locations are unverified; they never fall back to `main`.
- Before launch or without GDB, the adapter can suggest statement lines from the source but cannot verify them. Imported-module and macro-expanded line mappings are limited; JIT debugging is not supported.
- See the **Debug Console** for launch and backend messages.

---

## 15. Common Programming Examples

All examples below are complete runnable programs (save as `.magic`, then `python -m magic file.magic`).

### 15.1 Read and Write Files

```magic
import file
import str

def main():
    path: str = "greeting.txt"
    w: file.File = file.open(path, "wb")
    _: int = file.write(w, "Hello, file\n")
    _: int = file.close(w)
    r: file.File = file.open(path, "rb")
    content: str = file.read_all(r)
    _: int = file.close(r)
    print(content)
    return str.eq(content, "Hello, file\n")
```

### 15.2 Parse JSON

```magic
import json
import str

def main():
    raw: str = "\"Magic\""
    v: json.JsonValue = json.loads(raw)
    out: str = json.dumps(v)
    return str.eq(out, "\"Magic\"")
```

### 15.3 Compute MD5

```magic
import hashlib
import str

def main():
    d: str = hashlib.sha256("hello")
    return __strlen(d)
```

### 15.4 Parallel Sum of Squares

```magic
def square(x: int) -> int:
    return x * x

def main() -> int:
    xs: list[int] = [1, 2, 3, 4, 5]
    total: int = 0
    par for x in xs:
        total = total + square(x)
    return total
```

### 15.5 Producer–Consumer (Channel + Threads)

```magic
def producer(ch: int64) -> int:
    _: int = __chan_send(ch, int64(100))
    return 0

def consumer(ch: int64) -> int:
    v: int64 = __chan_recv(ch)
    return int32(v)

def main() -> int:
    ch: int64 = __chan_new(int64(4))
    fp: fn(int64) -> int = producer
    h: int64 = __thread_spawn(fp, ch)
    result: int = consumer(ch)
    _: int64 = __thread_join(h)
    __chan_close(ch)
    return result
```

### 15.6 Sequential async Tasks

```magic
import asyncio

async def step(name: int) -> int:
    _: int = await asyncio.sleep_ms_async(10)
    return name * 2

async def pipeline() -> int:
    a: int = await step(1)
    b: int = await step(a)
    return b

def main() -> int:
    return asyncio.run(pipeline())
```

### 15.7 HashMap Word Frequency

```magic
import collections
from collections import HashMap

def main() -> int:
    words: list[str] = ["a", "b", "a", "c", "a"]
    m = HashMap[str, int]()
    i: int = 0
    while i < len(words):
        w: str = words[i]
        if m.has(w) == 1:
            m.set(w, m.get(w) + 1)
        else:
            m.set(w, 1)
        i = i + 1
    return m.get("a")
```

### 15.8 Simple CLI (argv)

```magic
def main() -> int:
    args: list[str] = __argv()
    if len(args) < 2:
        return 1
    print(args[1])
    return 0
```

Run the AOT executable: `./cli hello` (`args[0]` is the program name, `args[1]` is the first argument).

In JIT mode, `__argv()` defaults to **Python's `sys.argv`** (in `python -m magic cli.magic hello`, `hello` is `args[1]`).

### 15.9 Build and Run a Native Program

```bash
python -m magic build hello.magic -o hello
./hello
```

```magic
def main():
    print("native binary")
    return 0
```

---

## 16. Known Limitations and Roadmap

> The full, verified list — with the exact error message each limitation produces
> and the workaround for it — is in **[`limitations.md`](limitations.md)**. This
> table is a summary.

`elif` and file compilation of `enum`, `trait`, `impl`, `unsafe impl`, and
`type` aliases are supported; see [`limitations.md`](limitations.md) §1–2.

| Area | Status |
|------|------|
| `async` bodies | **Straight-line only** — no `while`, `for`, or `if` with assignments; `await` only at the top level of the body. [§3](limitations.md) |
| `asyncio.gather` | Concurrent poll, but exactly two awaitables and a `list[int]` result; `-1` is the error sentinel. [§4](limitations.md) |
| `await` in `try` | **Forbidden** |
| Async executor (C-R1) | **Implemented** — `asyncio.run_in_executor` submits to the C thread pool |
| Non-blocking I/O (C-B3) | **Partial** — async socket MVP + reactor poll (`__poll_wait_ms`) |
| Poll backends | **WSAPoll** (Windows) / **poll** (Unix); IOCP/kqueue deferred behind a backend seam |
| Closures | Moved captures are borrowed by the reusable body; borrowed affine locals cannot escape. [§5](limitations.md) |
| `spawn` | `Send` arguments and captures only; `join()` returns `int`. [§6](limitations.md) |
| `par for` | Only `acc = acc + <expr>` bodies; no parallel map. [§7](limitations.md) |
| `Channel` | `int64` payloads only |
| Generic `HashMap`/`Set` | All built-in hash/equality types; user-defined types and iteration are not supported. [§9](limitations.md) |
| List comprehensions | **Implemented**, one `for` plus one optional `if`; no nested or multi-clause forms. [§10](limitations.md) |
| Slicing | **Implemented** for lists and strings, including negative bounds and a step |
| Nested ADTs | **Implemented** — `Option[Result[…]]` and ADT payloads work. [§11](limitations.md) |
| Operator overloading | **Implemented** for `Add` `Sub` `Mul` `Div` `Neg` `Ord` `Index`; `==` goes through `impl Ord`'s `cmp`. Nothing for `%`, `**` or bitwise. [§12](limitations.md) |
| Macros and comptime | **MVP** — expression and statement templates with hygienic local bindings; scalar folding and type names only. [§13](limitations.md) |
| Global state | **Implemented** — `const`, `static`, and `static mut` (whose every read and write must sit in an `unsafe:` block, because it is not borrow-checked) |
| Defaults / `*args` on methods | Free functions and `__init__` only. [§14](limitations.md) |
| f-string format specifiers | Rejected with a clear error, not ignored. [§15](limitations.md) |
| `str` semantics | `len` is a **byte** count; use `char_len` for characters. [§16](limitations.md) |
| JSON composite values | Arrays and objects are stored as **raw JSON text**; only scalars are usable. [§17](limitations.md) |
| `requests` | GET, POST, custom headers and timeouts; **HTTPS only when built with a TLS backend** — check `requests.tls_available()`. [§19](limitations.md) |
| `--no-ownership-check` | Disables memory safety **entirely**. It warns on stderr, stamps a marker into the module, and reports in the build summary. [§22](limitations.md) |
| DAP | Depends on gdb; breakpoint `verified`/line numbers may be inaccurate |
| `LinkedList` / `BST` | **list-backed implementation**, not true Rc nodes (see `collections.magic` comments) |
| Inside stdlib modules | Use **`private def`** for same-file helpers (see `math`, `convert`, `collections`) |
| User `enum` / `match` / `trait` | **RFC 001–002 implemented** (ADT enums, bounds, multi-method dyn, coherence) — subject to the merger caveat above |
| Option / Result | **RFC 001 M3** — same tagged-union layout as user enums; `match` on `Some`/`Ok`/… |
| Send / Sync / `unsafe` | **RFC 003** — structural checks, `!Send` fields, `unsafe fn`, `unsafe:` blocks |
| `extern fn` | **RFC 004** — declare + ABI whitelist; no `*args` |
| Unicode | **Grapheme MVP** via `text.grapheme_*` and `str.char_*`; full Unicode API still evolving |

### New syntax checklist (contributors)

When adding language surface area, update in the same change:

1. `magic/lexer.py` + `magic/tokens.py` keywords
2. `magic/parser.py` + `magic/ast_nodes.py`
3. `magic/typechecker.py` (+ `ownership.py` / `codegen.py` if needed)
4. `editors/vscode/syntaxes/magic.tmLanguage.json` (+ snippets if applicable)
5. `tests/test_<feature>.py` and **`python -m pytest tests/ -q`**
6. `docs/language_spec.md` Current/Planned markers and the BNF appendix, `docs/guide.md` §16, and `docs/limitations.md` if the feature is partial — plus the `docs_zh/` counterpart of each
7. Every AST walker listed in the plan, including `ModuleLoader.merge` in `magic/modules.py` if you add a new top-level declaration bucket

Planned 1.0 features (Gen1–Gen3) and the acceptance checklist are in the [Language Specification](language_spec.md) and [Roadmap](roadmap.md).

---

## 17. Frequently Asked Questions (FAQ)

### Q: JIT reports it cannot find `main`?

Define `def main():`, add top-level statements, or use `--fn function_name`.

### Q: What is `use-after-move`?

After assignment/passing a Move type (e.g. `str`), the original variable is invalid. Use `ref` borrowing, copy data, or switch to `Rc`/`Arc`.

### Q: Why does `spawn` error with must be joined?

Every `JoinHandle` must be `join()`ed, or written inside a `parallel:` block.

### Q: Two functions in the same file cannot call each other?

**User code can.** The restriction applies to **stdlib module internals**: functions in a module cannot call another exported function in the same module; use inline code or intrinsics.

### Q: Writing `math.gcd(1,2)` as a statement errors?

Function calls returning `int` cannot be bare expression statements; write `_: int = math.gcd(1, 2)` or use them inside an expression.

### Q: How do I use floats?

Use `float32` / `float64` and explicit conversions; the `math` module is mainly designed for **int32**.

### Q: Can I use pixi run?

Docs and CI recommend **`pip install -e .`** and **`python -m pytest`**; pixi environments may be unstable—use system Python directly.

### Q: How to skip ownership checking (debugging)?

```bash
python -m magic prog.magic --no-ownership-check
```

(Not recommended for long-term use.)

---

## Further Reading

- [Language specification](language_spec.md) — design target, precedence table and full BNF
- [Known limitations](limitations.md) — verified limitations, their error messages and workarounds
- [Roadmap](roadmap.md) — Gen1/2/3 milestones and 1.0 checklist
- [Error handling](errors.md) — Result/Option/? vs try/except
- [Traits and polymorphism](traits.md) — trait, `dyn`, Send/Sync
- [Foreign function interface](ffi.md) — C ABI and `extern` draft
- [Type system](types.md)
- [Ownership design](ownership_design.md)
- [Standard library reference](stdlib.md)
- [AOT builds](build.md)
- [mago package management](mago.md)
- [Concurrency plan](concurrency_plan.md)

---

*Examples in this document come from runnable cases in `tests/` and `examples/`, verified with `python -m magic` / `python -m pytest`.*
