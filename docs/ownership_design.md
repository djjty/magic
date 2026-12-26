**English** | [简体中文](../docs_zh/ownership_design.md)

# Magic Rust-Style Ownership Memory Management Design

This document describes how the Rust ownership/borrow model maps onto Magic (Python-style syntax) and how compiler phases divide responsibility. Static analysis lives in `magic/ownership.py` (**integrated** into `compile.py`); drop logic is in `magic/runtime.py` + `magic/codegen.py`.

---

## 1. Ownership Model

### 1.1 Core Principles

- Each **heap resource** has exactly one **owner** at any moment.
- When an owning variable leaves scope, the compiler inserts `drop` (i.e. `free` or RC decrement).
- **Copy types** (all numeric types, `bool`, `char`/`byte`, `type`) are copied by value with no ownership transfer; no `drop`.
- **Move types** (`str`, `list`, class instances `class`) are passed with move semantics by default.

### 1.2 Mapping to Magic Constructs

| Magic construct | Ownership behavior |
|---|---|
| Local `x: str = "hi"` | `x` owns the heap string |
| Parameter `def f(s: str)` | Caller **moves** `s` into the parameter; parameter is dropped on return |
| Return `return s` | **Moves** `s` to the caller; `s` is unusable in the callee after return |
| Field `self.msg: str` | Instance **owns** heap resources in fields; instance drop recursively drops Move fields |
| List `xs: list[str]` | List header + data buffer is one heap object; Move elements freed element-wise on drop |
| Module-level / global | v1 does not support mutable globals |

### 1.3 Relationship to the Current malloc Model

1. **Static checking** (`ownership.py`): forbids use-after-move and conflicting borrows.
2. **Code generation**: inserts `magic_drop_*` at owning binding end points.
3. **Runtime** (`runtime.py`): typed drop functions, including recursive `magic_drop_obj` and `magic_drop_list` with `elem_kind`.

---

## 2. Move Semantics

(Same as prior design: assignment, argument passing, return, string `+`, field write, and constructors may all move.)

---

## 3. Borrowing

### 3.1 Parameter Borrowing (Implemented)

| Meaning | Syntax |
|---|---|
| Shared borrow | `def show(ref s: str) -> int` |
| Mutable borrow | `def push_one(mut xs: list) -> None` |
| Move by value | No prefix |

### 3.2 Local Borrow Bindings (Implemented, Block-Level Lifetime)

```magic
def demo() -> int:
    s: str = "h" + "i"
    if 1:
        ref y: str = s      # y aliases s; s cannot move while y is alive
        _ = __strlen(y)
    # block end: borrow binding ends; s can move again
    t: str = s
    return __strlen(t)
```

- `mut y: T = x` works similarly; `x` cannot be borrowed again while the binding is alive.
- Borrowed locals are not dropped separately at block end (lender owns cleanup); block-level owned locals drop at block exit.

### 3.3 Field-Level Borrowing (Implemented, Conservative Subset)

```magic
class Holder:
    label: ref str
    def __init__(self, ref s: str) -> None:
        self.label = s
```

**v1 restrictions (enforced at compile time):**

- Borrow fields may only be assigned in `__init__`.
- The source must be an **owning parameter of the same function** (cannot borrow locals).
- Class instances with borrow fields **cannot be returned** (including `return Holder(...)`).
- `magic_drop_obj` **skips** borrow fields to avoid double-free.

---

## 4. Drop / Automatic Deallocation (Implemented)

### 4.1 Insertion Points

1. **Block/function fallthrough end**: drop still-owned Move locals in reverse order.
2. **Early return / finally exit**: `_emit_drop_scope` (Phase A).
3. **Exception unwind**: try-body locals and handler `ActiveError` dropped before branches.
4. **Before reassignment**: drop the old value.
5. **Top-level script**: same ownership context as functions.

### 4.2 Lists and Recursive Drop (Phase B)

- List element slots are **i64** wide: signed integers `sext/trunc`, unsigned `zext/trunc`, `float64`/`float32` bitcast, str/list/obj `ptrtoint/inttoptr`.
- `magic_drop_list(list*, elem_kind, elem_type_id)`: `0=copy numeric elements`, `1=str`, `2=list`, `3=obj`.
- `magic_drop_obj` dispatches by type_id, recursively dropping **str / list[str] / nested class** fields; borrow fields skipped.
- Writing to `list[str]` **heap-copies** strings to avoid dropping literal pointers.

### 4.3 Double-Free Prevention

- After drop, immediately `var_moved.add(name)`.
- When move status is uncertain, **do not free** (prefer leak over double-free).

---

## 5. Error Locations (Phase C, Implemented)

- AST nodes inherit `NodeSpan` (`line` / `col`).
- `MagicCompileError` / `MagicTypeError` / `MagicOwnershipError` support a `line N:` prefix.
- Parser fills line numbers on key nodes; typechecker / ownership pass node line numbers on errors.

---

## 6. Compilation Pipeline

```python
typecheck(program)
check_ownership(program)  # skip with --no-ownership-check; --allow-rc-cycles downgrades Rc cycles to warnings
LLVMCodeGen().emit_module(program)
```

---

## 7. Testing and Acceptance

- **179+** pytest items pass (numeric types, `type` metatype, `test_rc`, `test_cycle_detection`, `test_block_lifetime`, `test_drop_paths`, `test_recursive_drop`, `test_error_locations`, `test_borrow_local`, `test_borrow_field`). Copy types: see [`types.md`](types.md).
- JIT sampling: `list_demo`, `hello`, `generics_demo`, `borrow_demo`, `exception_demo` run without crashes.

---

## 8. Remaining Limitations (v1)

| Limitation | Notes |
|---|---|
| Reference cycles | **Static detection + weak to break cycles** (`magic/cycle.py`); pure `Rc` strong cycles error; at least one `weak[T]` edge can break a cycle; `--allow-rc-cycles` downgrades to warning |
| Field borrow sources | Parameters only; borrowing locals forbidden; returning objects with borrow fields forbidden |
| Literal str | Not dropped; `magic_empty_str` never freed |
| list[class] elem_type_id | Class elements need type metadata; type_id 0 fallback in some cases |
| Generic instances | Some monomorphized class/function drop paths remain conservative |
| Rc field drop | Class fields may be annotated `Rc[T]`/`weak[T]` for cycle detection; payload drop for Rc fields still uses conservative `magic_drop_obj` path |

---

## 10. Rc[T] and weak[T] (Phase 3, Implemented)

### 10.1 Semantics

- `Rc[T]`: reference-counted shared ownership; assignment/argument passing **clones (retain)**; the same variable may be used multiple times.
- `weak[T]`: does not own the object; use `__rc_upgrade(w)` before use to get `Rc[T]` or null (when strong is already 0).

### 10.2 Heap Layout

Rc allocations place an 8-byte header `{ i32 strong, i32 weak }` **before** the class payload:

```
[ strong (4) | weak (4) | payload fields... ]
 ^header (malloc return)     ^Rc[T] pointer points here
```

- `Rc[T]` value is the **payload pointer** (`malloc return + RC_HEADER_SIZE`); field `gep` offsets match ordinary instances.
- Ordinary `class` instances (non-Rc) remain `malloc(payload_size)` with no header; drop still uses `magic_drop_obj`.

### 10.3 Runtime Primitives (`runtime.py`)

| Function | Behavior |
|---|---|
| `magic_rc_retain` | strong++ |
| `magic_rc_release` | strong--; at 0 calls `magic_drop_obj_payload` (fields only), `free(header)` when weak==0 |
| `magic_weak_increment` | weak++ (when creating weak binding from Rc) |
| `magic_weak_drop` | weak--; `free(header)` when weak==0 and strong==0 |
| `magic_weak_upgrade` | if strong>0 retain and return payload, else null |

### 10.4 Compiler Insertion Points

- Block/function exit: Rc locals → `magic_rc_release`; weak locals → `magic_weak_drop`.
- Rc argument/assignment: retain source; release old value before reassignment.
- `Node()` assigned to `Rc[Node]`: header-bearing `_emit_rc_class_constructor`.

### 10.5 Reference Cycles (Phase 4, Implemented)

- **Strong reference graph**: nodes are classes; edges are field types `Rc[OtherClass]` (including `Rc[Self]`); `weak[T]` fields do not participate.
- **Cycle detection**: DFS on the strong graph during `check_ownership` (after class registration); pure `Rc` cycles report `MagicOwnershipError` (with field line number), suggesting `weak[T]`.
- **Escape hatch**: CLI `--allow-rc-cycles` / `compile_source(..., allow_rc_cycles=True)` downgrades cycles to `MagicRcCycleWarning`.

---

## 9. Evolution Roadmap

1. ~~Phase A: unwind/return drop~~ **Done**
2. ~~Phase B: i64 elements + recursive drop~~ **Done**
3. ~~Phase C: AST line numbers~~ **Done**
4. ~~Phase E: local/field borrowing~~ **Done (conservative subset)**
5. ~~Phase F: `Rc[T]` / `weak[T]` shared ownership~~ **Done (phase 3)**
6. ~~Static cycle detection (phase 4)~~ **Done**
7. **Future**: complete Rc field drop (release/weak_drop), more precise list[class] drop metadata
