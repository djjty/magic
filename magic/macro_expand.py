"""Macro expansion pass.

Runs before type checking, so nothing downstream ever sees a ``MacroCall``.

Two guarantees make the expansion safe to use with side-effecting arguments and
with bodies that declare their own variables:

* **One-shot arguments.** An argument that a macro body mentions more than once
  is bound to a temporary first, so ``double!(next())`` calls ``next`` once.
* **Hygiene.** Names a macro body introduces are renamed per expansion, so a
  macro that declares ``tmp`` cannot clobber a caller's ``tmp``.

Unknown macros are an error here rather than a pass-through, which used to turn
a typo into an obscure failure several passes later.
"""

from __future__ import annotations

from dataclasses import fields, replace

from magic.ast_nodes import (
    AnnAssign,
    Assign,
    AugAssign,
    BinOp,
    BoolOp,
    Call,
    CallExpr,
    Compare,
    Constant,
    ExceptHandler,
    Expr,
    ExprStmt,
    For,
    If,
    IfExpr,
    LambdaExpr,
    ListComp,
    MacroCall,
    MacroDef,
    MatchCase,
    MethodCall,
    Name,
    NodeSpan,
    ParFor,
    Program,
    Raise,
    Stmt,
    TupleUnpack,
    UnaryOp,
    While,
)
from magic.comptime import ComptimeError, Scalar, fold_scalar, scalar_type_name
from magic.errors import MagicCompileError

#: Guards against a macro that expands to itself.
MAX_MACRO_DEPTH = 32

_INTRINSIC_ARITY = {"assert_eq": 2, "times": 2, "comptime": 1, "type_of": 1}
STATEMENT_MACROS = frozenset({"assert_eq", "swap", "times"})
_TEMPLATES = {
    "inc": MacroDef(name="inc", params=["x"], value=BinOp(op="+", left=Name(id="x"), right=Constant(value=1))),
    "double": MacroDef(name="double", params=["x"], value=BinOp(op="+", left=Name(id="x"), right=Name(id="x"))),
    "swap": MacroDef(
        name="swap", params=["a", "b"], body=[
            Assign(name="tmp", value=Name(id="a")),
            Assign(name="a", value=Name(id="b")),
            Assign(name="b", value=Name(id="tmp")),
        ],
    ),
}
BUILTIN_MACRO_NAMES = tuple(sorted(_INTRINSIC_ARITY.keys() | _TEMPLATES.keys()))
_DELAYED = {
    BoolOp: {"right"}, IfExpr: {"body", "orelse"}, LambdaExpr: {"body"},
    ListComp: {"element", "condition"}, MatchCase: {"guard", "pattern"}, While: {"test"},
}


def _site(call: MacroCall) -> dict:
    return {
        "line": call.line, "col": call.col, "end_line": call.end_line,
        "end_col": call.end_col, "macro_generated": True,
    }


def _raw_slots(node: NodeSpan, field: str) -> bool:
    return (
        isinstance(node, MacroCall)
        and field == "args"
        and node.name in {"comptime", "type_of", "times"}
    )


class _Expander:
    def __init__(self, macros: dict[str, MacroDef], consts: dict[str, Expr]) -> None:
        self.macros = macros
        self.consts = consts
        self.const_values: dict[str, Scalar] = {}
        self.active_consts: set[str] = set()
        self.argument_temps: set[str] = set()
        self.counter = 0
        self.active: list[str] = []

    def fresh(self, hint: str) -> str:
        # `$` is not a Magic identifier character. No name in parsed source
        # can ever refer to a gensym, even if it guesses the counter.
        self.counter += 1
        return f"{hint}${self.counter}"

    # -- traversal ---------------------------------------------------------

    def expand_stmts(self, stmts: list[Stmt]) -> list[Stmt]:
        out: list[Stmt] = []
        for stmt in stmts:
            out.extend(self.expand_stmt(stmt))
        return out

    def expand_stmt(self, stmt: Stmt) -> list[Stmt]:
        if isinstance(stmt, ExprStmt) and isinstance(stmt.expr, MacroCall):
            call = stmt.expr
            if call.name in STATEMENT_MACROS or (
                call.name in self.macros and self.macros[call.name].value is None
            ):
                macro = self._lookup(call)
                if macro is not None:
                    return self._expand_statement_macro(call, macro)
                return self._expand_intrinsic_stmt(call)
        rewritten, prefix = self._expand_fields(stmt)
        return prefix + [rewritten]

    def expand_expr(self, expr: Expr) -> tuple[Expr, list[Stmt]]:
        if isinstance(expr, MacroCall):
            return self._expand_expression_macro(expr)
        return self._expand_fields(expr)

    def _expand_fields(self, node):
        prefix: list[Stmt] = []
        updates = {}

        def expand_child(value):
            if isinstance(value, Expr):
                result, extra = self.expand_expr(value)
            elif isinstance(value, NodeSpan):
                result, extra = self._expand_fields(value)
            elif isinstance(value, list):
                if value and isinstance(value[0], Stmt):
                    return self.expand_stmts(value)
                return [expand_child(item) for item in value]
            elif isinstance(value, tuple):
                return tuple(expand_child(item) for item in value)
            else:
                return value
            prefix.extend(extra)
            return result

        delayed = _DELAYED.get(type(node), ())
        for field in fields(node):
            value = getattr(node, field.name)
            before = len(prefix)
            rewritten = expand_child(value)
            if field.name in delayed and len(prefix) != before:
                first = prefix[before]
                raise MagicCompileError(
                    "macro requiring a temporary cannot be used in a conditional or delayed expression",
                    first.line, first.col,
                )
            if rewritten is not value:
                updates[field.name] = rewritten
        return (replace(node, **updates) if updates else node), prefix

    def expand_expression_slot(self, expr: Expr) -> Expr:
        value, prefix = self.expand_expr(expr)
        if prefix:
            first = prefix[0]
            raise MagicCompileError(
                "macro requiring a temporary cannot be used in a global initializer or parameter default",
                first.line, first.col,
            )
        return value

    # -- expansion ---------------------------------------------------------

    def _lookup(self, call: MacroCall) -> MacroDef | None:
        macro = self.macros.get(call.name)
        arity = len(macro.params) if macro is not None else _INTRINSIC_ARITY.get(call.name)
        if arity is None:
            known = ", ".join(sorted(self.macros.keys() | _INTRINSIC_ARITY.keys()))
            raise MagicCompileError(
                f"unknown macro `{call.name}!`; defined macros: {known}",
                call.line,
                call.col,
            )
        if len(call.args) != arity:
            raise MagicCompileError(
                f"macro `{call.name}!` expects {arity} argument(s), got {len(call.args)}",
                call.line,
                call.col,
            )
        if call.name in self.active:
            chain = " -> ".join(f"{name}!" for name in [*self.active, call.name])
            raise MagicCompileError(
                f"macro expansion failed; is it recursive? {chain}", call.line, call.col,
            )
        if len(self.active) >= MAX_MACRO_DEPTH:
            raise MagicCompileError(
                f"macro expansion of `{call.name}!` nested more than "
                f"{MAX_MACRO_DEPTH} levels deep; is it recursive?",
                call.line,
                call.col,
            )
        return macro

    def _bind_arguments(
        self, call: MacroCall, macro: MacroDef
    ) -> tuple[dict[str, Expr], dict[str, Expr], list[Stmt]]:
        uses, delayed = _param_uses(macro)
        assigned = template_binding_names(macro) & set(macro.params)
        prefix: list[Stmt] = []
        raw = dict(zip(macro.params, call.args, strict=True))
        bindings = dict(raw)
        for param, arg in raw.items():
            if param not in assigned and not uses[param]:
                continue
            if param in assigned and (not isinstance(arg, Name) or arg.id in self.argument_temps):
                raise MagicCompileError(
                    f"macro `{call.name}!` assigns to its parameter `{param}`, so "
                    "that argument must be a plain variable name",
                    call.line, call.col,
                )
            expanded, extra = self.expand_expr(arg)
            needs_temp = uses[param] > 1 and not self._is_trivial(expanded)
            if param in delayed and (extra or needs_temp):
                raise MagicCompileError(
                    "macro requiring a temporary cannot be used in a conditional or delayed expression",
                    call.line, call.col,
                )
            prefix.extend(extra)
            if not needs_temp:
                bindings[param] = expanded
                continue
            temporary = self.fresh("__macro_arg")
            self.argument_temps.add(temporary)
            prefix.append(Assign(name=temporary, value=expanded, **_site(call)))
            bindings[param] = Name(id=temporary, **_site(call))
        return bindings, raw, prefix

    def _is_trivial(self, expr: Expr) -> bool:
        if isinstance(expr, (Name, Constant)):
            return True
        # Scalar arithmetic can safely be spliced more than once, including
        # into a constant initializer where no statement temporary is legal.
        try:
            fold_scalar(expr, _reject_const_reference)
        except ComptimeError:
            return False
        return True

    def _template(self, call: MacroCall, macro: MacroDef):
        bindings, raw, prefix = self._bind_arguments(call, macro)
        renames = {
            name: self.fresh(f"{name}__m")
            for name in sorted(template_binding_names(macro) - set(macro.params))
        }
        source = macro.value if macro.value is not None else macro.body
        return _substitute(source, bindings, raw, renames, call, self.fresh), prefix

    def _expand_expression_macro(self, call: MacroCall) -> tuple[Expr, list[Stmt]]:
        macro = self._lookup(call)
        if call.name in STATEMENT_MACROS or (macro is not None and macro.value is None):
            raise MagicCompileError(
                f"macro `{call.name}!` has a statement body, so it can only be used as a statement of its own",
                call.line,
                call.col,
            )
        if macro is None:
            value = self._fold(call, call.args[0])
            if call.name == "type_of":
                value = scalar_type_name(value)
            return Constant(value=value, **_site(call)), []
        substituted, prefix = self._template(call, macro)
        self.active.append(call.name)
        try:
            expanded, nested = self.expand_expr(substituted)
        finally:
            self.active.pop()
        return replace(expanded, **_site(call)), prefix + nested

    def _expand_statement_macro(self, call: MacroCall, macro: MacroDef) -> list[Stmt]:
        body, prefix = self._template(call, macro)
        self.active.append(call.name)
        try:
            expanded = self.expand_stmts(body)
        finally:
            self.active.pop()
        return prefix + expanded

    def _expand_intrinsic_stmt(self, call: MacroCall) -> list[Stmt]:
        first, second = call.args
        site = _site(call)
        if call.name == "times":
            count = self._fold(call, first)
            if type(count) is not int or not 0 <= count < (1 << 31):
                raise MagicCompileError("`times!` expects a nonnegative int count", call.line, call.col)
            action = ExprStmt(expr=second, **site)
            return [For(
                target=self.fresh("__macro_index"),
                iter_expr=Call(func="range", args=[Constant(value=count, **site)], **site),
                body=self.expand_stmt(action),
                **site,
            )]
        from magic.formatter.printer import SourcePrinter

        printer = SourcePrinter([])
        message = f"assert_eq! failed: {printer.print_expr(first)} == {printer.print_expr(second)}"
        return self.expand_stmt(If(
            test=UnaryOp(op="not", operand=Compare(op="==", left=first, right=second, **site), **site),
            body=[Raise(value=Call(func="ValueError", args=[Constant(value=message, **site)], **site), **site)],
            orelse=[],
            **site,
        ))

    def _fold(self, call: MacroCall, arg: Expr) -> Scalar:
        try:
            return self._fold_expr(arg)
        except ComptimeError as exc:
            raise MagicCompileError(f"`{call.name}!`: {exc}", call.line, call.col) from exc

    def _fold_expr(self, arg: Expr) -> Scalar:
        expr, prefix = self.expand_expr(arg)
        if prefix:
            raise ComptimeError("expected a pure constant expression")
        return fold_scalar(expr, self._get_const)

    def _get_const(self, name: str) -> Scalar:
        if name in self.const_values:
            return self.const_values[name]
        if name not in self.consts:
            return _reject_const_reference(name)
        if name in self.active_consts or len(self.active_consts) >= MAX_MACRO_DEPTH:
            raise ComptimeError(f"cyclic or too deeply nested constant reference `{name}`")
        self.active_consts.add(name)
        try:
            result = self._fold_expr(self.consts[name])
            self.const_values[name] = result
            return result
        finally:
            self.active_consts.remove(name)


def _reject_const_reference(name: str) -> Scalar:
    raise ComptimeError(f"`{name}` is not a module const")


def scoped_template_bindings(node: NodeSpan) -> tuple[set[str], frozenset[str]]:
    """Local shadows whose scope is smaller than the template."""
    if isinstance(node, LambdaExpr):
        return {p.name for p in node.params}, frozenset({"body"})
    if isinstance(node, ListComp):
        return {node.target}, frozenset({"element", "condition"})
    if isinstance(node, ExceptHandler) and node.name is not None:
        return {node.name}, frozenset({"body"})
    if isinstance(node, MatchCase) and isinstance(node.pattern, (Call, MethodCall)):
        names = {arg.id for arg in node.pattern.args if isinstance(arg, Name)}
        return names, frozenset({"pattern", "guard", "body"})
    return set(), frozenset()


def _template_nodes(node, *, shadowed=frozenset(), skip_raw=False, delayed=False):
    if isinstance(node, (list, tuple)):
        for item in node:
            yield from _template_nodes(item, shadowed=shadowed, skip_raw=skip_raw, delayed=delayed)
    elif isinstance(node, NodeSpan):
        yield node, shadowed, delayed
        local, scoped = scoped_template_bindings(node)
        for field in fields(node):
            if skip_raw and _raw_slots(node, field.name):
                continue
            yield from _template_nodes(
                getattr(node, field.name),
                shadowed=shadowed | local if field.name in scoped else shadowed,
                skip_raw=skip_raw,
                delayed=delayed or field.name in _DELAYED.get(type(node), ()),
            )


def _param_uses(macro: MacroDef) -> tuple[dict[str, int], set[str]]:
    """Count runtime substitutions; intrinsic slots consume the original AST."""
    counts = dict.fromkeys(macro.params, 0)
    delayed_uses: set[str] = set()
    for node, shadowed, delayed in _template_nodes(macro, skip_raw=True):
        name = node.id if isinstance(node, Name) else node.func if isinstance(node, Call) else None
        if isinstance(name, str) and name in counts and name not in shadowed:
            counts[name] += 1
            if delayed:
                delayed_uses.add(name)
    return counts, delayed_uses


def template_binding_names(macro: MacroDef) -> set[str]:
    """Template-level destinations; scoped binders are handled separately."""
    bound: set[str] = set()
    for node, shadowed, _ in _template_nodes(macro):
        if isinstance(node, (AnnAssign, Assign)):
            bound.update({node.name} - shadowed)
        elif isinstance(node, (For, ParFor)):
            bound.update({node.target} - shadowed)
        elif isinstance(node, TupleUnpack):
            bound.update(set(node.names) - shadowed)
        elif isinstance(node, AugAssign) and isinstance(node.target, Name):
            bound.update({node.target.id} - shadowed)
    return bound


def _substitute(node, bindings, raw, renames, call: MacroCall, fresh):
    """Copy a macro body node, filling in arguments and renaming its bindings."""
    if isinstance(node, list):
        return [_substitute(item, bindings, raw, renames, call, fresh) for item in node]
    if isinstance(node, tuple):
        return tuple(_substitute(item, bindings, raw, renames, call, fresh) for item in node)
    if not isinstance(node, NodeSpan):
        return node
    if isinstance(node, Name):
        if node.id in bindings:
            return bindings[node.id]
        return replace(node, id=renames.get(node.id, node.id), **_site(call))

    def binding_name(name: str) -> str:
        replacement = bindings.get(name)
        return replacement.id if isinstance(replacement, Name) else renames.get(name, name)

    local, scoped = scoped_template_bindings(node)
    local_renames = {name: fresh(f"{name}__m") for name in sorted(local)}
    nested_bindings = {name: value for name, value in bindings.items() if name not in local}
    nested_raw = {name: value for name, value in raw.items() if name not in local}
    nested_renames = renames | local_renames
    updates = _site(call)
    for field in fields(node):
        key = field.name
        value = getattr(node, key)
        if isinstance(node, (AnnAssign, Assign)) and key == "name":
            updates[key] = binding_name(value)
        elif isinstance(node, (For, ParFor)) and key == "target":
            updates[key] = binding_name(value)
        elif isinstance(node, ListComp) and key == "target":
            updates[key] = local_renames[value]
        elif isinstance(node, ExceptHandler) and key == "name" and value is not None:
            updates[key] = local_renames[value]
        elif isinstance(node, TupleUnpack) and key == "names":
            updates[key] = [binding_name(name) for name in value]
        elif isinstance(node, LambdaExpr) and key == "params":
            updates[key] = [
                replace(_substitute(p, bindings, raw, renames, call, fresh), name=local_renames[p.name])
                for p in value
            ]
        elif isinstance(value, (NodeSpan, list, tuple)):
            if key in scoped:
                updates[key] = _substitute(value, nested_bindings, nested_raw, nested_renames, call, fresh)
            else:
                effective = raw if _raw_slots(node, key) else bindings
                updates[key] = _substitute(value, effective, raw, renames, call, fresh)

    if isinstance(node, Call) and isinstance(node.func, str):
        callee = bindings.get(node.func)
        if callee is not None and not isinstance(callee, Name):
            if node.kwargs:
                raise MagicCompileError("macro callable expression does not support keyword arguments", call.line, call.col)
            return CallExpr(callee=callee, args=updates["args"], **_site(call))
        updates["func"] = binding_name(node.func)
    return replace(node, **updates)


def expand_macros(program: Program) -> Program:
    """Return the program with every `name!(...)` invocation expanded."""
    macros: dict[str, MacroDef] = {}
    for macro in program.macros:
        if macro.name in macros or macro.name in _INTRINSIC_ARITY or macro.name == "swap":
            raise MagicCompileError(
                f"macro `{macro.name}` is already defined", macro.line, macro.col
            )
        macros[macro.name] = macro
    expander = _Expander(_TEMPLATES | macros, {decl.name: decl.value for decl in program.constants})

    def expand_function(function):
        params = [
            replace(param, default=expander.expand_expression_slot(param.default))
            if param.default is not None else param
            for param in function.params
        ]
        return replace(function, params=params, body=expander.expand_stmts(function.body))

    def expand_methods(owners):
        return [
            replace(owner, methods=[expand_function(method) for method in owner.methods])
            for owner in owners
        ]

    return replace(
        program,
        constants=[replace(decl, value=expander.expand_expression_slot(decl.value)) for decl in program.constants],
        statics=[replace(decl, value=expander.expand_expression_slot(decl.value)) for decl in program.statics],
        functions=[expand_function(function) for function in program.functions],
        classes=expand_methods(program.classes),
        traits=expand_methods(program.traits),
        impls=expand_methods(program.impls),
        unsafe_impls=[replace(impl, body=expander.expand_stmts(impl.body)) for impl in program.unsafe_impls],
        top_level=expander.expand_stmts(program.top_level),
    )


__all__ = ["BUILTIN_MACRO_NAMES", "STATEMENT_MACROS", "MAX_MACRO_DEPTH", "expand_macros"]
