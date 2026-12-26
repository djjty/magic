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

## 1. Compiling from a file drops `enum`, `trait`, `impl` and `type` aliases

**This is the highest-impact limitation on the list.** Read it before anything
else, because it silently changes which language features are available
depending on *how* you compile.

| Entry point | `enum` / `match` | `trait` / `impl` / `dyn` | `unsafe impl` | `type` alias |
|-------------|------------------|--------------------------|---------------|--------------|
| `compile_source()` (REPL, most tests) | works | works | works | works |
| `compile_file()` (`python -m magic f.magic`, `magic build`, `mago run`/`build`) | **dropped** | **dropped** | **dropped** | **dropped** |

Symptoms, all from a file that compiles fine as a source string:

```text
unknown type: Status                     # enum declaration was dropped
undefined variable: Shape                # enum constructor was dropped
undefined method: Talker.value           # impl block was dropped
method call requires class instance      # dyn parameter lost its trait
unknown type: MyInt                      # type alias was dropped
```

Cause: `ModuleLoader.merge` in `magic/modules.py` rebuilds the merged `Program`
from six of its eleven declaration buckets. `enums`, `traits`, `impls`,
`unsafe_impls` and `type_aliases` are never copied across, so they disappear
before type checking runs. `const` and `extern fn` do survive.

Workaround: none at the language level. Until `merge` copies every bucket, a
program that needs `enum` / `trait` / `dyn` / `type` has to be driven through
`compile_source` (the REPL, or a Python harness) rather than
`python -m magic file.magic`. Prefer `Option[T]` / `Result[T,E]` and classes,
which are built in and survive the merge.

Because of this, treat every "implemented" claim about ADTs and traits in
[`language_spec.md`](language_spec.md) and [`traits.md`](traits.md) as *the type
checker and code generator support it*, not as *you can run it from a file*.

---

## 2. `elif` does not parse

```text
expected IF, got NAME
```

`elif` is a keyword in the lexer and `magic/parser.py` has a branch for it, but
that branch consumes the `elif` token and then calls the `if` parser, which
immediately demands an `if` token. Every use of `elif` is therefore a syntax
error, and the reported position is the condition rather than the keyword.

Workaround: nest the alternative.

```magic
if a == 1:
    return 1
else:
    if a == 2:
        return 2
    return 3
```

There is also no `for … else`; only `while … else` exists.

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

## 5. Closures capture at most one variable

`closure MVP supports at most one captured variable` (`magic/typechecker.py`).
The single capture must be a `Copy` type or `str`; anything else reports
"closure capture `x` must be Copy". Lambda syntax is
`fn(x: int) => x + base` — the `=>` is required, `fn(x: int) -> int: ...` is a
syntax error.

Workaround: pass extra state as lambda parameters, or use a named function.

## 6. `spawn` takes exactly one `int` / `int64` argument

```text
spawn MVP supports exactly one argument
spawn argument must be int or int64
```

The thread entry ABI is `__thread_spawn(fn_ptr, int64)`, with no argument
boxing. `spawn` also requires the callee to return `int`, `int64` or nothing.

Workaround: pack the arguments into an `int64` handle (a channel, an index into
a shared `Arc`) and unpack inside the thread body.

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

## 9. Generic `HashMap[K,V]` / `Set[T]` support four key/value combinations

`HashMap[K, V]` and `Set[T]` in `magic/stdlib/collections.magic` are **empty
shells** — a single `handle: int64` field and an empty `__init__`. All behaviour
comes from monomorphization: `resolve_collection_impl` in `magic/generics.py`
rewrites the instantiation to a hand-written concrete class.

Available today:

| Instantiation | Concrete implementation |
|---------------|-------------------------|
| `HashMap[str, int]` | `HashMapStrInt` |
| `HashMap[str, str]` | `HashMapStrStr` |
| `HashMap[int, int]` | `HashMapIntInt` |
| `HashMap[int, str]` | `HashMapIntStr` |
| `Set[int]` | `HashSetInt` |
| `Set[str]` | `HashSetStr` |

Any integer-like type (`int8`…`int64`, `uint8`…`uint64`) maps onto the `Int`
implementations, so `HashMap[int64, str]` works but stores through the `int`
table. Everything else — `float64`, `bool`, tuples, class types — resolves to a
class that does not exist, and the failure surfaces at the first method call:

```text
undefined method: collections__HashMap__int__float64.set
```

Note that an unused instantiation may compile: the missing implementation is
only detected when you call a method on it.

There are no `keys()` / `values()` / iteration APIs on any of them.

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

Remember that `impl` blocks are dropped when compiling from a file (item 1), so
operator overloading currently only works through `compile_source`.

## 13. No user-defined macros

`static` and `static mut` **work** now — this landed while the document was being
written. An immutable `static` reads like a `const`; a `static mut` requires an
`unsafe:` block to read *or* write, and the compiler says so:

```text
reading `static mut COUNTER` requires an unsafe: block
cannot assign to immutable `static LIMIT`; declare it `static mut` to make it writable
```

`macro`, however, is still only a reserved word in the lexer — there is no
macro-definition syntax:

```text
expected import, type alias, class, function, or statement, got MACRO
```

`magic/macro_expand.py` expands a fixed table of two built-ins, `double!(x)` and
`inc!(x)`. Any other macro call reaches the type checker unexpanded and reports
`unsupported expression: MacroCall`.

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
| DAP | Requires `gdb`. Breakpoints bind to source lines but `verified` may be `false` under optimization; a fast program can finish before a breakpoint is hit. |
| Formatter | If formatting would change the top-level declaration fingerprint, or is not idempotent, `magic fmt` returns the source unchanged instead of writing a lossy result. An unsupported AST node triggers the same fallback. |
| LSP | No workspace-symbol search and no cross-file navigation. |
| `await socket.accept_async(...)` | Does not compile: awaited task types come from a fixed table that omits `accept_async`. Drive `AcceptTask` with explicit `poll()` calls. |

---

## 24. Status of the in-flight work

Several items on this list changed while it was being written. As of the last
verification pass:

**Landed** — nested ADTs (item 11), operator-overloading traits (item 12), list
comprehensions and string slicing (item 10), `static` / `static mut` (item 13),
and a visible warning plus module marker for unchecked builds (item 22).

**Still outstanding** — check `git log` before relying on any of these:

- Truly generic `HashMap[K,V]` / `Set[T]` via `Hash` / `Eq` traits (item 9)
- Multi-variable closure capture (item 5)
- `spawn` with arbitrary arguments and a generalized `par for` (items 6, 7)
- Hygienic macro definitions (item 13)
- A JSON DOM built on ADTs (item 17)
- Straight-line-only `async` bodies (item 3)
- `elif` (item 2) and the module-merger declaration buckets (item 1)
