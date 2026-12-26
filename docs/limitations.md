**English** | [简体中文](../docs_zh/limitations.md)

# Magic Known Limitations

Every entry below was verified against the compiler in this working tree, not
copied from a plan. Each one records the **symptom** you will actually see, the
**cause**, and a **workaround** where one exists.

This document exists because most of these limitations announce themselves as a
low-level error message rather than as "not supported yet". Knowing the mapping
from message to cause is the difference between a two-minute workaround and an
afternoon.

Related: [`guide.md`](guide.md) for current behaviour, [`roadmap.md`](roadmap.md)
for what is planned, [`language_spec.md`](language_spec.md) for the design target.

---

## 1. File compilation preserves top-level declarations (fixed)

`compile_file()` preserves all declaration categories, including `enum`,
`trait`, `impl`, `unsafe impl`, `type`, `const`, `static`, and `extern fn`.
This also applies to `python -m magic`, `magic build`, and `mago run`/`build`.
Enums, traits, type aliases, and globals are still unqualified across merged
modules; conflicting names are reported as errors.

---

## 2. `elif` parsing (fixed)

`if` supports zero or more `elif` clauses and an optional final `else`.
The parser lowers each `elif` to a nested `if` in the previous branch's `else`.
There is still no `for … else`; only `while … else` exists.

---

## 3. `async` functions only support straight-line bodies

An `async def` is rewritten into a state machine by
`magic/async_transform.py`. That rewriter does not model control flow, so
anything other than a straight run of statements fails — usually with an error
from LLVM or the ownership checker rather than a diagnostic naming the cause.

| Body shape | Result |
|------------|--------|
| Statements and top-level `await` only | works |
| `while` loop | `ValueError: Operands must be the same type, got (i32*, i32)` |
| `if` / `else` with assignments in a branch | `TypeError: cannot store i32 to i32**` |
| `for x in xs` or `for i in range(n)` | `undefined variable: xs` / `undefined variable: n` |
| `await` nested inside any block | `unsupported expression: Await` |
| `await` inside `try` | `await inside try is not supported in async MVP` (deliberate) |
| `await` plus `break`/`continue` in one loop | "a loop body inside an async function cannot use both `await` and `break`/`continue`" (deliberate) |

A bare `if` whose branches only `return` happens to survive today, but that is
incidental — do not build on it.

Workaround: keep async functions to a flat sequence of `await`s and put the
branching in an ordinary synchronous function that the async function calls.

---

## 4. `asyncio.gather` takes exactly two awaitables and returns `list[int]`

`gather` **is** concurrent — `magic/async_gather_desugar.py` synthesises a task
class that polls both children in one round and reports the first failure. The
limits are on its shape, not its concurrency:

- Exactly **two** arguments. `asyncio.gather(a, b, c)` is not recognised as a
  gather call at all, and fails later with `undefined function: asyncio.gather`.
- The result is always `list[int]`; there is no way to gather other types.
- Failure is detected by the sentinel value `-1`. A child task that legitimately
  returns `-1` is therefore treated as an error.
- Only the shapes `x = asyncio.gather(a, b)` followed by `await x`, or
  `xs: list[int] = await asyncio.gather(a, b)`, are recognised. A gather call
  anywhere else is not expanded.

---

## 5. Closure capture boundaries

Closures can capture multiple values, including owned classes and lists.
Copy values and strings are captured by value, and `Rc`/`Arc` captures retain
their references. Other affine values move into the environment; using the
original binding then reports `use-after-move`. A reusable closure can borrow
its moved captures but cannot consume them from its body. A nested closure can
keep the parent environment alive. Ordinary borrowed affine bindings cannot
escape into a closure.

Lambda syntax requires `=>`, as in `fn(x: int) => x + base`. The plain C callback
ABI does not carry an environment; use a named function for raw C callbacks.

## 6. `spawn` transfer and result boundaries

`spawn` accepts zero or more positional arguments and capturing closures. The
worker receives an environment pointer; raw `thread.spawn_raw` retains its
single-integer callback ABI. The compiler rejects borrowed parameters, `Rc`,
weak references and non-`Send` fields. A function value whose captures cannot
be proven `Send` (for example one returned by an opaque factory) is rejected;
pass state explicitly to a named function or construct the closure locally.
`Arc` makes the reference count atomic; synchronize shared payload mutations
separately.

The worker may return `int`, `int64`, or nothing. `JoinHandle.join()` still
returns `int` (narrowing an `int64` result; `None` becomes zero). An uncaught
Magic exception yields `-1` and `join_status() == 1`; the exception object and
message do not cross threads. `JoinHandle[T]` is not implemented. See
[`guide.md`](guide.md#101-spawn-and-join) for all completion states.

## 7. `par for` only accepts an accumulator-shaped body

```text
par for body must be acc = acc + <expr>
```

That is the only recognised reduction. `break` and `continue` are rejected
inside `par for` at parse time. There is no parallel `map`, no `*`/`min`/`max`
reduction, and no way to write to a list from a `par for` body.

## 8. `Channel` carries `int64` only

`thread.Channel` and the `__chan_*` intrinsics move `int64` values. A generic
`Channel[T]` depends on the generic-container work in item 9.

---

## 9. Generic `HashMap[K,V]` / `Set[T]` support built-in types

Every combination of `str`, `bool`, `float32`, `float64`, and the 8-, 16-, 32-,
and 64-bit signed and unsigned integers is supported. The four `int` / `str`
map combinations and `Set[int]` / `Set[str]` retain their existing implementations;
all others use the generic C hash table. Unsupported type arguments, such as
classes or tuples, are rejected at specialization time. User-defined `Hash` /
`Eq` implementations and public collection iteration are not supported yet.

---

## 10. List comprehensions and slicing: only the simple forms

Both **work** now. Slicing covers lists *and* strings, with negative bounds and a
step (`xs[1:4:2]`, `s[-2:]`, `s[::2]`), and it copies rather than aliasing. A
non-positive step raises `ValueError` at runtime.

Comprehensions are limited to one `for` clause with one optional `if`:

| Form | Result |
|------|--------|
| `[x * 2 for x in xs]` | works |
| `[x for x in xs if x > 0]` | works |
| `[i * i for i in range(4)]` | works |
| `[x + y for x in xs for y in ys]` | `expected RBRACKET, got FOR` |
| `[x for x in xs if a if b]` | `expected RBRACKET, got IF` |
| `[[x for x in xs] for y in ys]` | `list comprehensions cannot produce list elements yet` |
| `[a for (a, b) in pairs]` | `expected NAME, got LPAREN` |
| `{k: v for k in xs}` | `unexpected character '{'` — there is no dict or set literal syntax at all |

Chain a second loop by hand, or nest an explicit `for` with `append()`.

## 11. Nested ADTs — supported

`Option[Result[int, str]]`, `Option[Option[Option[int]]]` and an `enum` variant
carrying an `Option[T]` payload all work, including `match` on them. This
limitation was resolved while this document was being written; if you are reading
an older copy that says otherwise, it is out of date.

## 12. Operator overloading — supported, for seven traits

`impl Add for Vec` is now routed from `+`. The recognised traits and their method
names:

| Trait | Operator | Method |
|-------|----------|--------|
| `Add` | `+` | `add` |
| `Sub` | `-` | `sub` |
| `Mul` | `*` | `mul` |
| `Div` | `/` | `div` |
| `Neg` | unary `-` | `neg` |
| `Ord` | `==` `!=` `<` `<=` `>` `>=` | `cmp` |
| `Index` | `x[i]` | `index` |

There is nothing for `%`, `**`, or the bitwise and shift operators. Comparison
goes through `Ord::cmp`, so an `impl Eq` does **not** make `==` work:

```text
operator == is not defined for `Vec`; add `impl Ord for Vec` with a `cmp` method
```

The left operand's class must be statically known, otherwise you get
"operator + needs a known class on the left to look up `impl Add`".

## 13. Macro and comptime boundaries

User-defined expression and block macros expand before type checking. Their
introduced bindings are hygienic, but free names do not yet have general
definition-site resolution across modules. The merged module graph has a flat
macro namespace. There are no syntax patterns, variadic macro parameters, or
caller-supplied statement blocks.

`comptime!` can fold scalar literals, module `const` references and basic
operators, not arbitrary functions or runtime values. `type_of!` reports the
folded scalar's type as a string, not an annotation or a first-class `type`.
Expansions requiring a runtime temporary are rejected in global initializers,
parameter defaults, or where hoisting would change conditional evaluation.

See [RFC 007](rfcs/007-hygienic-macros.md).

`static` and `static mut` **work** now — this landed while the document was being
written. An immutable `static` reads like a `const`; a `static mut` requires an
`unsafe:` block to read *or* write, and the compiler says so:

```text
reading `static mut COUNTER` requires an unsafe: block
cannot assign to immutable `static LIMIT`; declare it `static mut` to make it writable
```

Note that a `static mut` is not tracked by the borrow checker — that is precisely
why reading and writing one requires `unsafe:`. Runtime state that behaves like a
global (the `logging` level and file sink, the `random` generator seed) still
lives in C and is reached through intrinsics.

## 14. Default parameters and `*args` are limited to free functions and `__init__`

```text
default parameter values are not supported on method `Box.bump`
`*xs` is not supported on method `Box.of`; only free functions may take *args
varargs ABI is not supported for extern fn
```

Cause: `magic/desugar_callconv.py` normalizes calls before type checking, so it
must know the callee from the call site alone. A method's receiver type is not
known that early. Constructors are resolved through the class name, which is why
`__init__` is the one exception.

`*args` is not a real variadic ABI: `def f(*xs: int)` is compiled as
`def f(xs: list[int])` and `f(1, 2)` as `f([1, 2])`.

## 15. f-strings have no format specifiers

```text
f-string format specifiers are not supported yet
f-string conversions (!r/!s/!a) are not supported yet
```

Interpolation is limited to `str`, `bool` and the numeric types; anything else
reports `cannot interpolate <type> into an f-string`. Escape sequences are
limited to `\n`, `\t`, `\\`, `\"` and `\'` — any other escape is an error rather
than being passed through.

---

## 16. `str` is bytes, and `str.len` is a byte count

A `str` is a NUL-terminated UTF-8 byte buffer. `str.len`, `str.char_at`,
`str.slice`, `str.index_of` and friends all count **bytes**: `str.len("é")` is
`2`. Use `str.char_len` for codepoints and `str.char_str_at` /
`str.char_code_at` for codepoint access. `to_lower` / `to_upper` fold ASCII
only.

This is deliberate and will not change, because changing it would silently alter
the meaning of existing code. See [`guide.md`](guide.md) §4.7 for the full
rationale.

Because `str` is NUL-terminated, any API that moves bytes through a `str`
truncates at the first `0` byte. That affects `file.read_all` / `file.write`
(use `read_bytes` / `write_bytes`), `socket.recv` / `socket.recvfrom`, and
`hashlib.md5` / `sha256` (use the `_bytes` variants).

## 17. `json` keeps arrays and objects as raw text

`json.JsonValue` is a struct with a `kind` tag and scalar fields. For an array
(`kind == 4`) or an object (`kind == 5`) the *unparsed JSON substring* is stored
in `sval`. `dumps` echoes it back, so round-tripping works, but there is no way
to index an array or look up an object key. Only scalars — null, bool, number,
string — are usable as values.

## 18. `hashlib.Hasher` must be freed explicitly

A `Hasher` owns a C hash context that drop glue does not reclaim. Call
`free()` when you are done; `hexdigest()` finalizes without freeing, so a digest
can be read more than once.

## 19. HTTPS needs a TLS backend chosen at build time

The default build links no TLS backend. `https://` URLs fail with
`requests.last_error() == 3` and a message beginning
`TLS not available in this build`, rather than silently downgrading to
plaintext. `requests.tls_available()` returns `0` on such a build.

To enable TLS, compile `magic/csrc/magic_http.c` with `-DMAGIC_TLS_OPENSSL` plus
OpenSSL include and link flags. With the backend present, peer certificate and
hostname verification are on by default; `MAGIC_TLS_INSECURE=1` disables both
and is for testing only.

## 20. `requests` / `socket` / `thread` / `hashlib` need `gcc` under JIT

Native runtime modules are compiled into a shared library on demand, so JIT
runs that touch them require `gcc` on `PATH`. AOT builds link the C sources
directly.

---

## 21. Two packages cannot both write a bare `import util`

```text
module alias `util` is ambiguous after merging: `beta.magic` imports `beta__util`
but `alpha__util` is already bound to that name.
```

The merged program has a single flat import namespace, so one local alias cannot
mean two logical modules. Previously this bound silently to whichever package
merged first; now it is an error that names the fix.

Workaround: address the module by its namespaced name,
`import alpha__util as alpha_util`.

Relatedly, every package in the dependency graph must reach `package_map` for
the `package__` mangling prefix to apply. Transitive dependencies do reach it
now (`magic/mago/resolver.py` resolves the whole graph), but a hand-built
`search_paths` without a matching `package_map` will silently let two packages'
same-named submodules collide on one symbol.

---

## 22. `--no-ownership-check` turns memory safety off completely

`python -m magic prog.magic --no-ownership-check` skips the entire ownership and
borrow pass. Use-after-move, double-free and dangling borrows are then accepted
and compiled.

It is at least no longer silent. Skipping the check now:

- prints a warning to **stderr** naming the flag,
- stamps a marker into the generated module (`this build skipped the borrow checker`),
- and adds a line to the `magic build` summary.

`--no-typecheck` is stronger still: it skips type checking *and* ownership, and
stamps the same marker.

Neither flag should appear in anything but a debugging session.

---

## 23. Tooling

| Area | Limitation |
|------|------------|
| DAP | Requires `gdb` to verify breakpoints. Uses unoptimized AOT line tables; imported-module and macro-expanded locations are limited, and JIT debugging is not supported. |
| Formatter | If formatting would change the top-level declaration fingerprint, or is not idempotent, `magic fmt` returns the source unchanged instead of writing a lossy result. An unsupported AST node triggers the same fallback. |
| LSP | Workspace symbol search indexes top-level declarations. Navigation resolves explicit module imports and members; it does not resolve implicit names from wildcard imports. |
| `await socket.accept_async(...)` | Does not compile: awaited task types come from a fixed table that omits `accept_async`. Drive `AcceptTask` with explicit `poll()` calls. |

---

## 24. Status of the in-flight work

Several items on this list changed while it was being written. As of the last
verification pass:

**Landed** — file declaration merging (item 1), `elif` (item 2), built-in
generic collections (item 9), nested ADTs (item 11), operator-overloading traits (item 12), list
comprehensions and string slicing (item 10), `static` / `static mut` (item 13),
a visible warning plus module marker for unchecked builds (item 22),
[worker failure status](guide.md#101-spawn-and-join), custom destructors for
[concrete classes](traits.md#37-copy-and-drop), and incremental type checking
for [ordinary builds](build.md#build-cache).

**Still outstanding** — check `git log` before relying on any of these:

- User-defined collection types via `Hash` / `Eq` traits and public iteration (item 9)
- Generic destructors and Copy for composite records. `Drop` does not collect
  reference cycles, and indexed moves and replacements of `Drop` list elements
  are not supported.
- Typed thread results and a generalized `par for` (items 6, 7)
- Module-local checking for graphs with shared lowering or specialization, and
  incremental ownership checking (currently these checks run across the graph)
- General definition-site macro hygiene and typed compile-time reflection (item 13)
- A JSON DOM built on ADTs (item 17)
- Straight-line-only `async` bodies (item 3)
