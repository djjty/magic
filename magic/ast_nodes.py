"""AST node definitions for the Magic language."""

from __future__ import annotations

from dataclasses import dataclass, field

from magic.types import EnumType, FnType, MagicType, TypeAnnotation


@dataclass
class NodeSpan:
    line: int | None = field(default=None, compare=False)
    col: int | None = field(default=None, compare=False)
    end_line: int | None = field(default=None, compare=False)
    end_col: int | None = field(default=None, compare=False)
    macro_generated: bool = field(default=False, compare=False, repr=False, kw_only=True)


@dataclass(kw_only=True)
class Param(NodeSpan):
    """Function or method parameter with optional borrow kind."""

    name: str
    type: TypeAnnotation | None = None
    borrow: str | None = None  # None (move/owned), "ref", or "mut"
    default: Expr | None = None
    kind: str = "pos"  # "pos" or "vararg"


@dataclass(kw_only=True)
class Import(NodeSpan):
    module: str
    alias: str | None = None
    names: list[tuple[str, str | None]] | None = None
    star: bool = False


@dataclass(kw_only=True)
class TypeAlias(NodeSpan):
    name: str
    target: TypeAnnotation


@dataclass
class Program(NodeSpan):
    source_file: str | None = field(default=None, compare=False)
    imports: list[Import] = field(default_factory=list)
    type_aliases: list[TypeAlias] = field(default_factory=list)
    constants: list[ConstDecl] = field(default_factory=list)
    statics: list[StaticDecl] = field(default_factory=list)
    macros: list[MacroDef] = field(default_factory=list)
    enums: list[EnumDef] = field(default_factory=list)
    traits: list[TraitDef] = field(default_factory=list)
    impls: list[ImplDef] = field(default_factory=list)
    unsafe_impls: list[UnsafeImpl] = field(default_factory=list)
    extern_functions: list[ExternFnDef] = field(default_factory=list)
    classes: list[ClassDef] = field(default_factory=list)
    functions: list[FunctionDef] = field(default_factory=list)
    top_level: list[Stmt] = field(default_factory=list)
    dyn_impl_map: dict[str, list[str]] = field(default_factory=dict)
    enum_types: dict[str, EnumType] = field(default_factory=dict)
    trait_impls: set[tuple[str, str]] = field(default_factory=set)
    trait_assoc_defs: dict[str, tuple[str, ...]] = field(default_factory=dict)
    trait_assoc_impls: dict[tuple[str, str], dict[str, TypeAnnotation]] = field(
        default_factory=dict
    )
    blanket_trait_impls: dict[tuple[str, str], ImplDef] = field(default_factory=dict)
    blanket_impl_templates: list[ImplDef] = field(default_factory=list)


@dataclass(kw_only=True)
class EnumVariant(NodeSpan):
    name: str
    fields: list[tuple[str, TypeAnnotation]] = field(default_factory=list)


@dataclass(kw_only=True)
class EnumDef(NodeSpan):
    name: str
    variants: list[EnumVariant]


@dataclass(kw_only=True)
class TraitDef(NodeSpan):
    name: str
    methods: list[FunctionDef]
    associated_types: dict[str, TypeAnnotation | None] = field(default_factory=dict)


@dataclass(kw_only=True)
class ImplDef(NodeSpan):
    trait_name: str
    class_name: str
    methods: list[FunctionDef]
    type_params: list[str] = field(default_factory=list)
    type_param_bounds: dict[str, tuple[str, ...]] = field(default_factory=dict)
    associated_types: dict[str, TypeAnnotation] = field(default_factory=dict)


@dataclass(kw_only=True)
class UnsafeImpl(NodeSpan):
    trait_name: str
    type_name: str
    body: list[Stmt] = field(default_factory=list)


@dataclass(kw_only=True)
class ExternFnDef(NodeSpan):
    name: str
    params: list[Param]
    return_type: TypeAnnotation | None
    link_name: str | None = None


@dataclass(kw_only=True)
class MatchCase(NodeSpan):
    pattern: Expr
    body: list[Stmt]
    guard: Expr | None = None


@dataclass(kw_only=True)
class Match(NodeSpan):
    subject: Expr
    cases: list[MatchCase]


@dataclass(kw_only=True)
class ConstDecl(NodeSpan):
    name: str
    type: TypeAnnotation
    value: Expr


@dataclass(kw_only=True)
class StaticDecl(NodeSpan):
    """Module-level global: ``static N: T = v`` or ``static mut N: T = v``.

    A `static mut` may only be read or written inside an ``unsafe:`` block and
    its type must be Sync; ownership deliberately does not track it, which is
    exactly why the unsafe marker is required.
    """

    name: str
    type: TypeAnnotation
    value: Expr
    is_mut: bool = False


@dataclass(kw_only=True)
class MacroDef(NodeSpan):
    """A user-defined macro: ``macro name(a, b): <expr>`` or an indented block.

    Exactly one of ``value`` (expression macro) and ``body`` (statement macro) is
    populated. Expansion happens in ``magic.macro_expand`` before type checking.
    """

    name: str
    params: list[str]
    value: Expr | None = None
    body: list[Stmt] = field(default_factory=list)


@dataclass(kw_only=True)
class ClassDef(NodeSpan):
    name: str
    type_params: list[str]
    base_classes: list[str]
    fields: list[tuple[str, TypeAnnotation, str | None]]
    methods: list[FunctionDef]
    field_lines: dict[str, int] = field(default_factory=dict)
    field_not_send: set[str] = field(default_factory=set)
    derive_copy: bool = False


@dataclass(kw_only=True)
class FunctionDef(NodeSpan):
    name: str
    type_params: list[str]
    type_param_bounds: dict[str, tuple[str, ...]] = field(default_factory=dict)
    params: list[Param]
    return_type: TypeAnnotation | None
    body: list[Stmt]
    is_async: bool = False
    is_private: bool = False
    is_unsafe: bool = False
    #: Name of a compiler-generated body emitted directly as LLVM IR. Set by
    #: monomorphization for things that cannot be written in Magic source, such
    #: as the `HashMap[K, V]` accessors that bitcast key blobs. When set, `body`
    #: is empty and neither the type checker nor codegen walks it.
    native_body: str | None = field(default=None, compare=False)


@dataclass(kw_only=True)
class UnsafeBlock(NodeSpan):
    body: list[Stmt]


@dataclass(kw_only=True)
class AnnAssign(NodeSpan):
    name: str
    type: TypeAnnotation
    value: Expr | None = None
    borrow: str | None = None
    is_let: bool = False


@dataclass(kw_only=True)
class Assign(NodeSpan):
    name: str
    value: Expr


@dataclass(kw_only=True)
class AttributeAssign(NodeSpan):
    obj: Expr
    attr: str
    value: Expr


@dataclass(kw_only=True)
class Return(NodeSpan):
    value: Expr | None = None


@dataclass(kw_only=True)
class If(NodeSpan):
    test: Expr
    body: list[Stmt]
    orelse: list[Stmt]


@dataclass(kw_only=True)
class While(NodeSpan):
    test: Expr
    body: list[Stmt]
    orelse: list[Stmt] = field(default_factory=list)


@dataclass(kw_only=True)
class Break(NodeSpan):
    pass


@dataclass(kw_only=True)
class Continue(NodeSpan):
    pass


@dataclass(kw_only=True)
class AugAssign(NodeSpan):
    """Augmented assignment; lowered by ``magic.desugar_augassign``.

    ``target`` is a ``Name``, ``Attribute`` or ``Subscript``.
    """

    target: Expr
    op: str
    value: Expr


@dataclass(kw_only=True)
class For(NodeSpan):
    target: str
    iter_expr: Expr
    body: list[Stmt]


@dataclass(kw_only=True)
class ParFor(NodeSpan):
    """Data-parallel for: par for x in xs: ..."""

    target: str
    iter_expr: Expr
    body: list[Stmt]


@dataclass(kw_only=True)
class ParallelBlock(NodeSpan):
    """Structured parallel scope: parallel: ... (auto-join unjoined spawns at exit)."""

    body: list[Stmt]


@dataclass(kw_only=True)
class Await(NodeSpan):
    value: Expr


@dataclass(kw_only=True)
class SpawnExpr(NodeSpan):
    """spawn worker(args...) — starts a thread, returns JoinHandle."""

    callee: Expr
    args: list[Expr]
    fn_type: FnType | None = None


@dataclass(kw_only=True)
class LambdaExpr(NodeSpan):
    """Closure expression: fn(x) => body with optional capture."""

    params: list[Param]
    body: Expr
    captures: list[str] = field(default_factory=list)
    fn_type: FnType | None = None
    send_error: str | None = None


@dataclass(kw_only=True)
class Print(NodeSpan):
    value: Expr


@dataclass(kw_only=True)
class Try(NodeSpan):
    body: list[Stmt]
    handlers: list[ExceptHandler]
    finalbody: list[Stmt]


@dataclass(kw_only=True)
class ExceptHandler(NodeSpan):
    exc_type: str | None
    name: str | None = None
    body: list[Stmt] = field(default_factory=list)


@dataclass(kw_only=True)
class Raise(NodeSpan):
    value: Expr | None = None


@dataclass(kw_only=True)
class SuperCall(NodeSpan):
    method: str | None = None
    args: list[Expr] = field(default_factory=list)


@dataclass(kw_only=True)
class BinOp(NodeSpan):
    op: str
    left: Expr
    right: Expr
    #: Method call the type checker substituted for an overloaded operator.
    overload: Expr | None = field(default=None, compare=False)


@dataclass(kw_only=True)
class Compare(NodeSpan):
    op: str
    left: Expr
    right: Expr
    #: Rewritten `Ord::cmp` comparison for class operands.
    overload: Expr | None = field(default=None, compare=False)


@dataclass(kw_only=True)
class BoolOp(NodeSpan):
    """Short-circuiting ``and`` / ``or``.

    Both operands are ``bool`` and the result is ``bool``; unlike Python this
    does not return one of the operands. Keeping it bool-in/bool-out means the
    operands are always Copy types, so ownership never has to model a
    conditional move.
    """

    op: str  # "and" | "or"
    left: Expr
    right: Expr


@dataclass(kw_only=True)
class UnaryOp(NodeSpan):
    op: str  # "not" | "~" | "-"
    operand: Expr


@dataclass(kw_only=True)
class IfExpr(NodeSpan):
    """Conditional expression: ``body if test else orelse``."""

    test: Expr
    body: Expr
    orelse: Expr


@dataclass(kw_only=True)
class FormattedString(NodeSpan):
    """f-string; lowered by ``magic.desugar_fstring`` into a concat chain."""

    parts: list[str | Expr]


@dataclass(kw_only=True)
class ListComp(NodeSpan):
    """List comprehension, expanded inline by codegen.

    ``element_type`` is filled in by the type checker: the temporary list needs
    an element annotation, and the element expression's type is not known until
    the loop variable has been bound and inferred.
    """

    element: Expr
    target: str
    iter_expr: Expr
    condition: Expr | None = None
    element_type: TypeAnnotation | None = field(default=None, compare=False)


@dataclass(kw_only=True)
class Call(NodeSpan):
    func: str
    args: list[Expr]
    kwargs: list[tuple[str, Expr]] = field(default_factory=list)


@dataclass(kw_only=True)
class MacroCall(NodeSpan):
    """Expression macro invocation: name!(args...)."""

    name: str
    args: list[Expr]


@dataclass(kw_only=True)
class GenericInstantiate(NodeSpan):
    """Explicit generic instantiation such as HashMap[str, int]()."""

    name: str
    type_args: list[TypeAnnotation]
    args: list[Expr]


@dataclass(kw_only=True)
class CallExpr(NodeSpan):
    """Indirect call through a function-pointer expression."""

    callee: Expr
    args: list[Expr]


@dataclass(kw_only=True)
class Attribute(NodeSpan):
    obj: Expr
    attr: str


@dataclass(kw_only=True)
class MethodCall(NodeSpan):
    obj: Expr
    method: str
    args: list[Expr]


@dataclass(kw_only=True)
class Name(NodeSpan):
    id: str


@dataclass(kw_only=True)
class TryExpr(NodeSpan):
    """Postfix `?` operator on a Result expression."""

    value: Expr


@dataclass(kw_only=True)
class TupleExpr(NodeSpan):
    elements: list[Expr]


@dataclass(kw_only=True)
class TupleUnpack(NodeSpan):
    names: list[str]
    value: Expr


@dataclass(kw_only=True)
class Constant(NodeSpan):
    value: int | float | str | bool


@dataclass(kw_only=True)
class Pass(NodeSpan):
    pass


@dataclass(kw_only=True)
class ErrorStmt(NodeSpan):
    """Placeholder statement produced by fault-tolerant parsing."""

    message: str


@dataclass(kw_only=True)
class ExprStmt(NodeSpan):
    expr: Expr


@dataclass(kw_only=True)
class ListLiteral(NodeSpan):
    elements: list[Expr]


@dataclass(kw_only=True)
class Subscript(NodeSpan):
    value: Expr
    index: Expr
    #: Rewritten `Index::index` call for a class container.
    overload: Expr | None = field(default=None, compare=False)


@dataclass(kw_only=True)
class SliceExpr(NodeSpan):
    """Slice subscript: ``value[lower:upper:step]`` with all bounds optional."""

    value: Expr
    lower: Expr | None = None
    upper: Expr | None = None
    step: Expr | None = None


@dataclass(kw_only=True)
class SubscriptAssign(NodeSpan):
    target: Expr
    index: Expr
    value: Expr


Stmt = (
    AnnAssign
    | Assign
    | AttributeAssign
    | SubscriptAssign
    | AugAssign
    | TupleUnpack
    | ExprStmt
    | Return
    | If
    | While
    | For
    | ParFor
    | ParallelBlock
    | Break
    | Continue
    | Print
    | Pass
    | Try
    | Raise
    | Match
    | UnsafeBlock
    | ErrorStmt
)
Expr = (
    BinOp
    | Compare
    | BoolOp
    | UnaryOp
    | IfExpr
    | Call
    | MacroCall
    | GenericInstantiate
    | CallExpr
    | Attribute
    | MethodCall
    | SuperCall
    | Name
    | Constant
    | FormattedString
    | ListLiteral
    | ListComp
    | Subscript
    | SliceExpr
    | SpawnExpr
    | Await
    | TryExpr
    | TupleExpr
    | LambdaExpr
)
