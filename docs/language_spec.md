**English** | [简体中文](../docs_zh/language_spec.md)

# Magic Language Specification (Design Target)

> Version: **0.2.0 baseline** → **1.0 target** (design contract 2026-07-24)  
> Status: Normative for **planned** features; descriptive for **implemented** features.  
> When in doubt, `tests/` and [`guide.md`](guide.md) describe current behavior.

---

## 1. Language Identity

| Property | Decision |
|----------|----------|
| Paradigm | **Hybrid**: Python-style syntax + Rust-style ownership/types |
| Execution | JIT (`python -m magic`) + AOT (`magic build`) |
| Memory | Static ownership/borrow; **strict by default** (debug skip via CLI only) |
| Concurrency | **Dual-track**: OS threads (`spawn`/channel) **and** `async`/`await` as equal first-class stories |
| License (target) | **MIT** |

---

## 2. Lexical Structure

### 2.1 Current

- Indentation-based blocks (INDENT/DEDENT); tabs are rejected for indentation
- `#` line comments
- Identifiers `[a-zA-Z_]\w*`
- String literals with `"` or `'`, **triple-quoted** `"""…"""` / `'''…'''` for
  multi-line text, **raw** `r"…"`, and **formatted** `f"…"` (prefixes combine as
  `rf` / `fr`). UTF-8 bytes throughout; grapheme API via the `text` module
- Escape sequences: `\n`, `\t`, `\\`, `\"`, `\'`. Any other escape is an error
  rather than being passed through
- Integer literals in decimal, `0x` hex, `0b` binary and `0o` octal, all with
  `_` digit separators; float literals also accept `_`. **Default inference**
  gives `int32` / `int64` / `float64`
- `true` / `false`
- **`let`** immutable bindings; **`const`** module constants; **`private def`**
- Full operator set — see the [precedence table](#appendix-a-operator-precedence)

### 2.2 Planned (1.0)

| Feature | Status | Specification |
|---------|--------|---------------|
| **Macro definitions** | ✅ MVP | Top-level `macro name(...):` defines an expression or statement template. `name!(...)` expands before type checking; introduced locals get fresh internal names. See [RFC 007](rfcs/007-hygienic-macros.md). |
| **`static` / `static mut`** | ✅ Implemented | `static NAME: T = expr` is an immutable global that reads like a `const`. `static mut` requires an `unsafe:` block to read **or** write, and is deliberately not tracked by the borrow checker. Assigning to an immutable `static` is rejected. See §4 |

---

## 3. Types

### 3.1 Implemented

- Numeric: `int8`…`int64`, `uint8`…`uint64`, `float32`/`float64`, `bool`, `char`/`byte`
- `str`, `list[T]`, user `class`
- Smart pointers: `Rc[T]`, `Arc[T]`, `weak[T]`
- Function pointers: `fn(T, ...) -> R`
- `type` metatype, `type(x)`, `typeid`, `isinstance`, type aliases
- Generics: single/multi param; `HashMap[K,V]` / `Set[T]` support every combination of `str`, `bool`, floating-point and fixed-width integer types. See [`limitations.md`](limitations.md) §9.
- **`Option[T]`** / **`Result[T,E]`** bootstrap ADT (`Some`/`None`, `Ok`/`Err`, **`?`** operator); **same tagged-union layout as user `enum`** (RFC 001 M3); **`match`** on `Option`/`Result` patterns
- **`enum` + `match`** with payload variants and exhaustiveness (RFC 001)
- **`trait` / `impl` / `dyn Trait`** with bounds, blanket impl overlap checks, runtime blanket lowering, and associated types (`Trait.Item`, `T.Item`, `Self.Item` in annotations)
- **`!Send` field marker**, **`unsafe fn`**, **`unsafe:`** blocks (RFC 003)
- **Tuples** `(T1, T2, …)` with destructuring and multi-return
- Module **`const`** (compile-time constants)

See [`types.md`](types.md).

These declarations are available when compiling from source text or from files
(`python -m magic`, `magic build`, and mago).

### 3.2 Planned (1.0)

| Type | Design |
|------|--------|
| **`enum` + `match`** | *(implemented — see §3.1)* |
| **`trait` / `dyn Trait`** | *(implemented — see §3.1)* |
| **Send / Sync** | *(implemented — structural + `!Send` + `unsafe impl`)* |
| **Operator overloading** | *(implemented — `Add` `Sub` `Mul` `Div` `Neg` `Ord` `Index`; see [`traits.md`](traits.md) §3.5. No trait for `%`, `**` or bitwise)* |
| **Comptime types** | `comptime!` folds scalar constants; `type_of!` returns a folded scalar's type name as `str`. |
| **Monomorphization** | No hard instance limit (accept compile-time cost) |

---

## 4. Memory and Ownership

### 4.1 Rules (current + target)

- **Copy** types: all numerics, `bool`, `char`/`byte`, `type`, `fn` pointers
- **Move** types: `str`, `list`, class instances, `Rc`/`Arc`/`weak`
- Parameters: move by default; `ref` / `mut` for borrowing
- A concrete non-generic class can implement `Drop` with `def drop(mut self) -> None`.
  The hook runs on final release, before the owned fields. A `Drop` class is not
  `Copy`; see [`traits.md`](traits.md#37-copy-and-drop).
- **Module-level globals**: `const` for compile-time constants, `static` for an immutable global, `static mut` for a mutable one. A `static mut` is **not** borrow-checked, which is why every read and write of it must sit in an `unsafe:` block — that is the contract
- **`unsafe` blocks** for Send/Sync overrides, `static mut` access, **`unsafe fn`**, and FFI boundaries
- `--no-ownership-check` disables this entire section. It warns on stderr, stamps a
  marker into the module, and reports in the build summary; see
  [`limitations.md`](limitations.md) §22

See [`ownership_design.md`](ownership_design.md).

---

## 5. Error Handling (Dual-Track)

See [`errors.md`](errors.md) for the full dual-track design.

| Mechanism | Role |
|-----------|------|
| **`Result[T,E]` / `Option[T]` / `?`** | Primary for library APIs (Gen1) |
| **`try` / `except` / `raise`** | Retained for I/O, scripts, migration; **`except SomeError:`** by class preserved |
| **Panic / fatal** | `raise` for unrecoverable errors (exact split TBD) |

**Async `?`**: Same semantics as synchronous `?` (no extra `await` wrapper).

An uncaught Magic exception in a `spawn` worker yields `join() == -1` and
`join_status() == 1`. The exception itself is not passed to the joining thread.

---

## 6. Concurrency

### 6.1 Threads (implemented MVP)

- `spawn`, `JoinHandle`, `.join()`, `.join_status()`, `par for`, `parallel:` auto-join
- `Channel`, `Mutex`, `Arc[T]` + Send checks (Rc forbidden cross-thread)

### 6.2 Async (partial → 1.0)

| Item | Current | Target |
|------|---------|--------|
| `async def` / `await` | State-machine MVP, **straight-line bodies only** (any `if`/`while`/`for` in an async body fails; see [`limitations.md`](limitations.md) §3) | `await` in arbitrary control flow |
| `asyncio.gather` | **Concurrent poll implemented** — one synthesized task polls both children per round, first failure wins. Limited to **exactly two** awaitables and a `list[int]` result | Arbitrary arity and element types |
| `run_in_executor` | **Implemented** — `asyncio.run_in_executor(f, x)` submits to the C thread pool (`__executor_submit`); tested in `tests/test_async.py::test_asyncio_run_in_executor` | Configurable pool sizing |
| Non-blocking I/O | **Partial** — reactor poll (`__poll_wait_ms`, WSAPoll on Windows / `poll` on Unix) plus async socket `connect_async` / `read_async` / `write_async`. `accept_async` is poll-driven only and cannot be `await`ed | Full NIO surface, IOCP / kqueue backends |
| `await` in `try` | Forbidden (`await inside try is not supported in async MVP`) | Revisit post-1.0 |
| `await` + `break`/`continue` in one loop | Rejected with an explicit error rather than mis-compiled | Support once the state machine models control flow |

**Guidance**: CPU parallelism → threads; I/O concurrency → async; blocking in async → executor.

---

## 7. Modules and Packages

### 7.1 Current

- Flat modules: `import foo` → `foo__symbol` mangling
- mago: local `.mpg`, `mago.toml`, lockfile, path deps

### 7.2 Planned

| Feature | Design |
|---------|--------|
| **`private def`** | Same-file private functions callable internally; exports still mangled |
| **`extern fn`** | User C ABI declarations |
| **mago `[native]`** | Package `csrc/*.c` linked on build/install |
| **mago registry** | Remote package index (1.0) |
| **ABI stability** | TBD when extern lands (header vs opaque handles) |

---

## 8. Standard Library

32 modules today (see [`stdlib.md`](stdlib.md)), including `arena`. UTF-8 grapheme APIs and optional TLS/HTTPS have landed. **1.0 additions**: stable composite JSON (arrays and objects are still stored as raw text), regex, byte-oriented socket IO.

**Internal rule change**: stdlib may use **`private def`** instead of class-only workarounds.

---

## 9. Toolchain

| Tool | Current | 1.0 target |
|------|---------|------------|
| `magic build` | AOT + conditional runtime | unchanged |
| `magic lint` / `fmt` | Basic rules | + ownership hints; **macro-aware fmt** |
| LSP | hover/complete/diagnostics/outline | + **workspace symbols**, cross-file (mago-aware) |
| DAP | gdb, line BP often unverified | **Reliable line breakpoints** + **JIT debug** |
| VS Code | `.vsix` | **Marketplace publish** |

---

## 10. Documentation Policy

- **English and Chinese** maintained at equal priority (`docs/` + `docs_zh/`)
- **Cookbook** by scenario (CLI, concurrency, web, data) — no separate Python/Rust/C migration guides
- This spec + [`roadmap.md`](roadmap.md) are the authoritative planning documents

---

## 11. Semantic Deviations from Python

Magic borrows Python's spelling for several constructs but not always its
semantics. These three differences are the ones that silently produce wrong
answers rather than errors, so they are normative and called out here.

### 11.1 `and` / `or` are `bool → bool`, not operand-returning

Python's `a and b` evaluates to *one of its operands*. Magic's does not:

- Both operands must be `bool`. `1 and true` is a type error
  (``` `and` requires bool operands, got int on the left ```).
- The result is always `bool`.
- `not` is `bool → bool`; `not 1` is a type error.

Short-circuiting is preserved — the right operand is only evaluated when the
left does not decide the answer — but the idioms that depend on operand
returning do not translate:

```magic
# Python: name = given or "anon"     -- does NOT work in Magic.
name: str = given if str.len(given) > 0 else "anon"
```

The reason is ownership, not taste. Restricting the operands to `bool` makes
them Copy types, so the ownership checker never has to model a conditionally
executed move.

Bitwise `&` and `|` are **not** a substitute: applying them to `bool` is
rejected with a pointer back to `and` / `or`.

### 11.2 `%` and `//` both floor, and the division identity holds

Both operators follow Python, not C:

- `//` floors (`-17 // 5 == -4`), where C's `sdiv` would truncate to `-3`.
- `%` takes the sign of the **divisor** (`-17 % 5 == 3`), where C's `srem` would
  give `-2`.
- Therefore `(a // b) * b + a % b == a` holds for every sign combination.

This identity is the point. A flooring `//` beside a truncating `%` would break
it for mixed-sign operands, which is exactly the kind of bug that only shows up
on negative input in production.

| Expression | Magic | C `sdiv`/`srem` would give |
|------------|-------|----------------------------|
| `17 // 5`, `17 % 5` | `3`, `2` | `3`, `2` |
| `-17 // 5`, `-17 % 5` | `-4`, `3` | `-3`, `-2` |
| `17 // -5`, `17 % -5` | `-4`, `-3` | `-3`, `2` |
| `-17 // -5`, `-17 % -5` | `3`, `-2` | `3`, `-2` |

`/` on integers is separate and still **truncates toward zero**, matching C.
Division or modulo by zero raises `ZeroDivisionError`. `//` requires integer
operands; `%` also works on floats, again with the sign of the divisor.

### 11.3 `str.len` is a byte count

A `str` is a NUL-terminated UTF-8 **byte** buffer, and the whole `str` module
indexes bytes:

```magic
import str

def main() -> int:
    s: str = "café"
    return str.len(s)        # 5 bytes, not 4 characters
```

| Need | Function |
|------|----------|
| Byte length | `str.len` / `str.byte_len` |
| **Character (codepoint) count** | `str.char_len` |
| Byte at a byte index | `str.char_at` / `str.byte_at` |
| Codepoint at a codepoint index | `str.char_code_at` / `str.char_str_at` |

`str.slice` and `str.index_of` are byte-oriented too, so slicing a multi-byte
character in half is possible and will produce invalid UTF-8. `to_lower` /
`to_upper` fold ASCII only.

This is deliberate and will not change: making `len` count characters would
silently alter the meaning of existing code rather than break it loudly.

---

## 12. Related Documents

| Document | Content |
|----------|---------|
| [`guide.md`](guide.md) | User tutorial (current behavior) |
| [`limitations.md`](limitations.md) | Verified known limitations and the error message each one produces |
| [`roadmap.md`](roadmap.md) | Gen1/2/3 milestones and 1.0 checklist |
| [`errors.md`](errors.md) | Dual-track errors: Result/Option/? vs try/except |
| [`traits.md`](traits.md) | Rust-style traits, `dyn`, Send/Sync |
| [`ffi.md`](ffi.md) | C ABI + `extern` + mago `[native]` draft |
| [`types.md`](types.md) | Type rules |
| [`ownership_design.md`](ownership_design.md) | Ownership |
| [`concurrency_plan.md`](concurrency_plan.md) | Concurrency implementation notes |

---

## Appendix A: Operator Precedence

Thirteen levels, loosest first. Every level is left-associative except `**` and
the conditional expression. This mirrors Python with one addition: `?` is part of
the postfix chain, so `foo()? + 1` is `(foo()?) + 1`.

| # | Level | Operators | Associativity |
|---|-------|-----------|---------------|
| 1 | conditional | `x if c else y` | right |
| 2 | logical or | `or` | left, short-circuit |
| 3 | logical and | `and` | left, short-circuit |
| 4 | logical not | `not x` (prefix) | right |
| 5 | comparison | `<` `<=` `>` `>=` `==` `!=` | left |
| 6 | bitwise or | `\|` | left |
| 7 | bitwise xor | `^` | left |
| 8 | bitwise and | `&` | left |
| 9 | shift | `<<` `>>` | left |
| 10 | additive | `+` `-` | left |
| 11 | multiplicative | `*` `/` `//` `%` | left |
| 12 | unary | `-x` `~x` (prefix) | right |
| 13 | power | `**` | right |
| — | postfix | `f(…)` `x[i]` `x[i:j:k]` `.attr` `?` | left |

Consequences worth knowing:

- `1 << 2 + 3` is `1 << (2 + 3)`, because shifts bind looser than `+`.
- `-2 ** 2` is `-(2 ** 2)` = `-4`, because unary minus binds looser than `**`.
- `2 ** -1` parses, because the exponent re-enters the unary level.
- `2 ** 3 ** 2` is `2 ** (3 ** 2)`.
- `not a == b` is `not (a == b)`, because `not` binds looser than comparison.
- Comparisons do **not** chain: `a < b < c` parses as `(a < b) < c` and then
  fails type checking with `comparison requires operands of the same type`.
  Write `a < b and b < c`.

Runtime checks on these operators: `/`, `//` and `%` raise `ZeroDivisionError`
for a zero divisor; `**` raises `ValueError` for a negative integer exponent;
`<<` and `>>` raise `ValueError` for a negative shift count or one that is at
least the operand width. `>>` is arithmetic (sign-preserving) for signed
operands and logical for unsigned ones.

---

## Appendix B: Syntax BNF

Terminals in `UPPERCASE`, literals in `"quotes"`. `INDENT` / `DEDENT` / `NEWLINE`
come from the indentation scanner.

### B.1 Declarations

```bnf
program        ::= decl*
decl           ::= enum_decl | trait_decl | impl_decl | unsafe_impl | extern_decl
                 | class_decl | func_decl | import | type_alias | const_decl
                 | static_decl | macro_decl | stmt
class_decl     ::= [ copy_derive ] "class" NAME [ generic_params ]
                   [ "(" NAME ( "," NAME )* ")" ] ":" NEWLINE
                   INDENT ( class_field | func_decl | "pass" NEWLINE )+ DEDENT
class_field    ::= NAME ":" [ "ref" | "mut" ] [ "!" "Send" ] type_expr NEWLINE
copy_derive    ::= "#[" "derive" "(" "Copy" ")" "]" NEWLINE
enum_decl      ::= "enum" NAME ":" NEWLINE INDENT variant+ DEDENT
variant        ::= NAME [ "(" field ( "," field )* ")" ] NEWLINE
field          ::= NAME ":" type_expr
match_stmt     ::= "match" expr ":" NEWLINE INDENT case+ DEDENT
case           ::= "case" pattern [ "if" expr ] ":" NEWLINE block
trait_decl     ::= "trait" NAME ":" NEWLINE INDENT ( method_sig | assoc_type )+ DEDENT
assoc_type     ::= "type" NAME ":" [ type_expr ] NEWLINE
impl_decl      ::= "impl" [ generic_params ] NAME "for" NAME ":" NEWLINE
                   INDENT ( func_decl | assoc_type_bind )+ DEDENT
assoc_type_bind::= "type" NAME "=" type_expr NEWLINE
type_expr      ::= ... | NAME "." NAME | collection_type
collection_type ::= [ NAME "." ] "HashMap" "[" type_expr "," type_expr "]"
                  | [ NAME "." ] "Set" "[" type_expr "]"
unsafe_impl    ::= "unsafe" "impl" NAME "for" NAME ":" NEWLINE block
extern_decl    ::= "extern" "fn" NAME "(" params ")" [ "->" type_expr ] [ "=" NAME ] NEWLINE
const_decl     ::= "const" NAME ":" type_expr "=" expr NEWLINE
static_decl    ::= "static" [ "mut" ] NAME ":" type_expr "=" expr NEWLINE
macro_decl     ::= "macro" NAME "(" [ NAME ( "," NAME )* ] ")" ":"
                   ( expr NEWLINE | NEWLINE block )
```

Macro parameter names must be distinct. A block macro invocation is a standalone
statement; an expression macro can be used as an expression. Positional
arguments are AST fragments, not evaluated when passed to the expander.
`assert_eq!`, `swap!`, and `times!` are standard statement macros; the last takes
a constant count and a void action, as in `times!(2 + 3, tick())`.

`impl Drop for NAME` uses the ordinary `impl_decl` syntax. It must name a
concrete non-generic class and contain exactly `def drop(mut self) -> None`.

### B.2 Function signatures — defaults, keywords, varargs

```bnf
func_decl      ::= [ "private" ] [ "unsafe" ] [ "async" ] "def" NAME
                   [ generic_params ] "(" [ params ] ")" [ "->" type_expr ] ":"
                   NEWLINE block
params         ::= param ( "," param )* [ "," vararg ] | vararg
param          ::= [ "ref" | "mut" ] NAME [ ":" type_expr ] [ "=" expr ]
vararg         ::= "*" NAME ":" type_expr
generic_params ::= "[" type_param ( "," type_param )* "]"
type_param     ::= NAME [ ":" NAME ( "+" NAME )* ]
```

Rules the parser enforces:

- A parameter without a default may not follow one that has a default.
- `*args` must be the last parameter and must carry an element type annotation;
  it is lowered to a single `list[T]` parameter, and `f(1, 2)` to `f([1, 2])`.
- `extern fn` rejects `*args` — there is no variadic C ABI.
- Defaults and `*args` are only allowed on free functions and `__init__`; see
  [`limitations.md`](limitations.md) §14.

### B.3 Calls

```bnf
call_args      ::= [ arg ( "," arg )* ]
arg            ::= expr | NAME "=" expr
```

A positional argument may not follow a keyword argument. Keyword arguments are
reordered into positional slots and missing trailing arguments filled from
defaults before type checking, so later stages only see positional calls.

### B.4 Statements

```bnf
stmt           ::= simple_stmt | compound_stmt
simple_stmt    ::= assign | aug_assign | ann_assign | tuple_unpack | expr_stmt
                 | return_stmt | "pass" | "break" | "continue" | raise_stmt
                 | print_stmt
ann_assign     ::= [ "let" | "ref" | "mut" ] NAME ":" type_expr [ "=" expr ] NEWLINE
assign         ::= target "=" expr NEWLINE
aug_assign     ::= target aug_op expr NEWLINE
aug_op         ::= "+=" | "-=" | "*=" | "/=" | "//=" | "%=" | "**="
                 | "&=" | "|=" | "^=" | "<<=" | ">>="
target         ::= NAME | primary "." NAME | primary "[" expr "]"
tuple_unpack   ::= "(" NAME ( "," NAME )* ")" "=" expr NEWLINE
print_stmt     ::= "print" "(" expr ")" NEWLINE
compound_stmt  ::= if_stmt | while_stmt | for_stmt | try_stmt | parallel_block
                 | match_stmt | unsafe_block
if_stmt        ::= "if" expr ":" NEWLINE block
                   ( "elif" expr ":" NEWLINE block )* [ "else" ":" NEWLINE block ]
while_stmt     ::= "while" expr ":" NEWLINE block [ "else" ":" NEWLINE block ]
for_stmt       ::= [ "par" ] "for" NAME "in" expr ":" NEWLINE block
parallel_block ::= "parallel" ":" NEWLINE block
unsafe_block   ::= "unsafe" ":" NEWLINE block
```

All twelve augmented assignment operators are supported. The destructuring form
requires the parentheses: `(a, b) = pair()`, not `a, b = pair()`.

`print` requires parentheses. `if` and `elif` conditions are tested in source
order; the first matching block runs, or the final `else` if no condition matches.

Augmented assignment is desugared to `target = target <op> value`, with the
target's subexpressions bound to temporaries first so they are evaluated exactly
once. An index expression with side effects is rejected outright
(`a[idx()] += 1` reports "side effects") rather than being evaluated twice.

`break` and `continue` are syntax errors outside a loop
(`break outside of a loop`) and inside a `par for` body. `while … else` runs its
`else` block only when the loop finishes without a `break`; there is no
`for … else`.

### B.5 Expressions

```bnf
expr           ::= or_expr [ "if" or_expr "else" expr ]
or_expr        ::= and_expr ( "or" and_expr )*
and_expr       ::= not_expr ( "and" not_expr )*
not_expr       ::= "not" not_expr | comparison
comparison     ::= bitor ( ( "<" | "<=" | ">" | ">=" | "==" | "!=" ) bitor )*
bitor          ::= bitxor ( "|" bitxor )*
bitxor         ::= bitand ( "^" bitand )*
bitand         ::= shift ( "&" shift )*
shift          ::= additive ( ( "<<" | ">>" ) additive )*
additive       ::= term ( ( "+" | "-" ) term )*
term           ::= unary ( ( "*" | "/" | "//" | "%" ) unary )*
unary          ::= ( "-" | "~" ) unary | power
power          ::= postfix [ "**" unary ]
postfix        ::= atom ( "(" call_args ")" | subscript | "." NAME | "?" )*
subscript      ::= "[" expr "]" | "[" [ expr ] ":" [ expr ] [ ":" expr ] "]"
atom           ::= NUMBER | FLOAT | STRING | FSTRING | "true" | "false" | NAME
                 | "(" expr ")" | tuple | list_literal | list_comp | lambda
                 | "await" atom | spawn_expr | "super" "(" ")" | macro_expr
lambda         ::= "fn" "(" [ params ] ")" "=>" expr
spawn_expr     ::= "spawn" ( lambda | spawn_callee [ "(" [ expr ( "," expr )* ] ")" ] )
spawn_callee   ::= NAME [ "." NAME ] | "(" expr ")"
list_literal   ::= "[" [ expr ( "," expr )* ] "]"
list_comp      ::= "[" expr "for" NAME "in" expr [ "if" expr ] "]"
macro_expr     ::= NAME "!" "(" [ expr ( "," expr )* ] ")"
```

`list_comp` supports exactly one `for` clause and one optional `if`, and its
element may not itself be a list. There is no dict or set comprehension, because
there is no `{...}` literal syntax. See [`limitations.md`](limitations.md) §10.

### B.6 Literals

```bnf
NUMBER         ::= "0" ( "x" | "X" ) hexdigit ( hexdigit | "_" )*
                 | "0" ( "b" | "B" ) bindigit ( bindigit | "_" )*
                 | "0" ( "o" | "O" ) octdigit ( octdigit | "_" )*
                 | digit ( digit | "_" )*
FLOAT          ::= digit ( digit | "_" )* "." digit ( digit | "_" )*
                   [ ( "e" | "E" ) [ "+" | "-" ] digit+ ]
STRING         ::= [ string_prefix ] ( short_string | long_string )
FSTRING        ::= f_prefix ( short_string | long_string )
string_prefix  ::= "r" | "f" | "rf" | "fr"      # case-insensitive
short_string   ::= '"' char* '"' | "'" char* "'"
long_string    ::= '"""' any* '"""' | "'''" any* "'''"
```

Digit separators are stripped and the base decoded in the lexer, so `0xDEAD_BEEF`
reaches the parser as a plain integer. A triple-quoted string suspends
indentation processing until its closing delimiter, and `#` inside one is data,
not a comment. An `r` prefix keeps backslashes verbatim.

### B.7 f-strings

```bnf
f_body         ::= ( literal_text | "{{" | "}}" | "{" expr "}" )*
```

Each `{expr}` is parsed by a sub-parser as a full expression, so slices
(`f"{a[1:2]}"`) and nested calls work. `{{` and `}}` are literal braces; a lone
`}` is an error. Format specifiers (`{x:.2f}`) and conversions (`{x!r}`) are
**rejected with an explicit error**, not silently ignored. Interpolation accepts
`str`, `bool` and the numeric types.

---

*Generated from design interviews R3–R12 (2026-07-24), updated against the
implementation. Update when decisions change.*
