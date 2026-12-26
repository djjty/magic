**English** | [简体中文](../../docs_zh/rfcs/007-hygienic-macros.md)

# RFC 007 — Hygienic macros and comptime

Status: 1.0 MVP.

## Syntax and expansion

Use the existing Python-style syntax. Parameters are ordinary names, not
patterns or type annotations.

```text
macro_decl ::= "macro" NAME "(" [ NAME ( "," NAME )* ] ")" ":"
               ( expr NEWLINE | NEWLINE block )
macro_expr ::= NAME "!" "(" [ expr ( "," expr )* ] ")"
```

Expression templates can be used wherever an expression is allowed. A block
template must be invoked as a standalone statement. A module graph has a single
macro namespace, and declarations are visible before their textual definition.
The compiler expands parsed AST fragments after module resolution and before
desugaring or type checking. Template expansions can call other macros. Cyclic
template expansion is a compile error; nesting also has a depth limit. The
formatter prints the unexpanded form. Lint style rules see the source form, while
type and ownership diagnostics see executable expansions.

## Hygiene and evaluation

An expansion gives every introduced local a fresh name. The internal names use
`$`, which cannot occur in a source identifier, plus a per-expansion counter.
Substituted arguments retain
their caller bindings. Assigning to a parameter writes through to a bare caller
variable; macro-local bindings never export a new name. Template free names
otherwise follow the existing name resolver; this MVP does not provide general
definition-site hygiene across modules. Generated code is attributed to the
invocation's source span.

Arguments are AST fragments, not compile-time function arguments. An unused
fragment is not evaluated. As in the previous expander, a nontrivial expression
used repeatedly by a template gets a one-shot temporary. An expansion that
would hoist such a temporary out of a conditional or delayed evaluation
context is rejected.

## Standard macros

- `assert_eq!(a, b)` compares its operands once each and raises `ValueError` on
  mismatch; the message includes the formatted operand expressions. Operands
  must support Magic's ordinary `==`.
- `swap!(a, b)` swaps two assignable variables, subject to normal type and
  ownership rules.
- `times!(count, action())` calls a void expression repeatedly in a generated
  loop. Its count must fold to a nonnegative `int`; no special block syntax is
  needed.

`double!(x)` and `inc!(x)` are fallback templates; a user can define their own
macros with those names.

## Comptime MVP

`comptime!(expr)` folds `int`, `float`, `bool`, and `str` literals and module
`const` references into a literal. The subset includes `+`, `-`, `*`, `/`,
integer `//`, `%`, scalar comparisons, `~`, boolean operators, and conditionals.
Operands are not implicitly converted. Folded integers are limited to signed
64 bits, with the result's literal type inferred from its value; floating
results must be finite. It never runs user code, calls functions, reads runtime
locals, or performs I/O. `type_of!(expr)` returns the Magic type name of a
folded scalar as a string, e.g. `type_of!(2 + 3)` is `"int"`. General
reflection on typed expressions, type-valued results, pattern matching on
syntax, and executable compile-time functions are out of scope.

## Test plan

`tests/test_macros_gen3.py` covers collision-proof expansion, nested calls and
cycles, call-site diagnostics, formatter idempotence, lint and completion,
and a file with imported macros exercised through JIT, `magic build`, and
`mago build`.
