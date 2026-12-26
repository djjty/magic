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
    Constant,
    ExceptHandler,
    Expr,
    ExprStmt,
    For,
    MacroCall,
    MacroDef,
    MatchCase,
    Name,
    ParFor,
    Program,
    Stmt,
    TupleUnpack,
)
from magic.ast_walk import iter_stmt_body_owners
from magic.errors import MagicCompileError

#: Guards against a macro that expands to itself.
MAX_MACRO_DEPTH = 32

#: String fields that name a binding the macro body introduces, and so have to be
#: renamed together with every reference to them.
_BINDING_NAME_FIELDS = frozenset({"name", "target"})


def _is_trivial(expr: Expr) -> bool:
    """True when re-evaluating an argument cannot be observed."""
    return isinstance(expr, (Name, Constant))


class _Expander:
    def __init__(self, macros: dict[str, MacroDef]) -> None:
        self.macros = macros
        self.counter = 0
        self.active: list[str] = []

    # -- traversal ---------------------------------------------------------

    def expand_stmts(self, stmts: list[Stmt]) -> list[Stmt]:
        out: list[Stmt] = []
        for stmt in stmts:
            out.extend(self.expand_stmt(stmt))
        return out

    def expand_stmt(self, stmt: Stmt) -> list[Stmt]:
        if isinstance(stmt, ExprStmt) and isinstance(stmt.expr, MacroCall):
            macro = self._lookup(stmt.expr)
            if macro.value is None:
                return self._expand_statement_macro(stmt.expr, macro)
        prefix: list[Stmt] = []
        updates: dict[str, object] = {}
        for field_info in fields(stmt):
            value = getattr(stmt, field_info.name)
            if isinstance(value, Expr):
                rewritten, extra = self.expand_expr(value)
                prefix.extend(extra)
                updates[field_info.name] = rewritten
            elif isinstance(value, list) and value:
                if all(isinstance(item, Stmt) for item in value):
                    updates[field_info.name] = self.expand_stmts(value)
                elif all(isinstance(item, MatchCase) for item in value):
                    updates[field_info.name] = [
                        replace(case, body=self.expand_stmts(case.body))
                        for case in value
                    ]
                elif all(isinstance(item, ExceptHandler) for item in value):
                    updates[field_info.name] = [
                        replace(handler, body=self.expand_stmts(handler.body))
                        for handler in value
                    ]
        rewritten_stmt = replace(stmt, **updates) if updates else stmt
        return prefix + [rewritten_stmt]

    def expand_expr(self, expr: Expr) -> tuple[Expr, list[Stmt]]:
        if isinstance(expr, MacroCall):
            return self._expand_expression_macro(expr)
        prefix: list[Stmt] = []
        updates: dict[str, object] = {}
        for field_info in fields(expr):
            value = getattr(expr, field_info.name)
            if isinstance(value, Expr):
                rewritten, extra = self.expand_expr(value)
                prefix.extend(extra)
                updates[field_info.name] = rewritten
            elif isinstance(value, list) and value:
                if all(isinstance(item, Expr) for item in value):
                    rewritten_list = []
                    for item in value:
                        rewritten, extra = self.expand_expr(item)
                        prefix.extend(extra)
                        rewritten_list.append(rewritten)
                    updates[field_info.name] = rewritten_list
                elif field_info.name == "parts":
                    rewritten_parts: list[object] = []
                    for part in value:
                        if isinstance(part, str):
                            rewritten_parts.append(part)
                            continue
                        rewritten, extra = self.expand_expr(part)
                        prefix.extend(extra)
                        rewritten_parts.append(rewritten)
                    updates[field_info.name] = rewritten_parts
                elif field_info.name == "kwargs":
                    rewritten_kwargs = []
                    for name, item in value:
                        rewritten, extra = self.expand_expr(item)
                        prefix.extend(extra)
                        rewritten_kwargs.append((name, rewritten))
                    updates[field_info.name] = rewritten_kwargs
        if not updates:
            return expr, prefix
        return replace(expr, **updates), prefix

    # -- expansion ---------------------------------------------------------

    def _lookup(self, call: MacroCall) -> MacroDef:
        macro = self.macros.get(call.name)
        if macro is None:
            known = ", ".join(sorted(self.macros)) or "none"
            raise MagicCompileError(
                f"unknown macro `{call.name}!`; defined macros: {known}",
                call.line,
                call.col,
            )
        if len(call.args) != len(macro.params):
            raise MagicCompileError(
                f"macro `{call.name}!` expects {len(macro.params)} argument(s), "
                f"got {len(call.args)}",
                call.line,
                call.col,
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
    ) -> tuple[dict[str, Expr], list[Stmt]]:
        uses = _param_use_counts(macro)
        assigned = _param_assignment_targets(macro)
        prefix: list[Stmt] = []
        bindings: dict[str, Expr] = {}
        for param, arg in zip(macro.params, call.args, strict=True):
            expanded, extra = self.expand_expr(arg)
            prefix.extend(extra)
            if param in assigned:
                # The body writes through this parameter, so it has to name the
                # caller's variable directly; a temporary would swallow the write.
                if not isinstance(expanded, Name):
                    raise MagicCompileError(
                        f"macro `{call.name}!` assigns to its parameter `{param}`, so "
                        "that argument must be a plain variable name",
                        call.line,
                        call.col,
                    )
                bindings[param] = expanded
                continue
            if _is_trivial(expanded) or uses.get(param, 0) <= 1:
                bindings[param] = expanded
                continue
            self.counter += 1
            temporary = f"__macro_arg{self.counter}"
            prefix.append(
                Assign(
                    name=temporary, value=expanded, line=call.line, col=call.col
                )
            )
            bindings[param] = Name(id=temporary, line=call.line, col=call.col)
        return bindings, prefix

    def _rename_map(self, macro: MacroDef) -> dict[str, str]:
        introduced = _introduced_bindings(macro)
        if not introduced:
            return {}
        self.counter += 1
        suffix = self.counter
        return {name: f"{name}__m{suffix}" for name in sorted(introduced)}

    def _expand_expression_macro(self, call: MacroCall) -> tuple[Expr, list[Stmt]]:
        macro = self._lookup(call)
        if macro.value is None:
            raise MagicCompileError(
                f"macro `{call.name}!` has a statement body, so it can only be used "
                "as a statement of its own",
                call.line,
                call.col,
            )
        bindings, prefix = self._bind_arguments(call, macro)
        substituted = _substitute(macro.value, bindings, self._rename_map(macro))
        self.active.append(call.name)
        try:
            expanded, nested = self.expand_expr(substituted)
        finally:
            self.active.pop()
        return expanded, prefix + nested

    def _expand_statement_macro(self, call: MacroCall, macro: MacroDef) -> list[Stmt]:
        bindings, prefix = self._bind_arguments(call, macro)
        renames = self._rename_map(macro)
        body = [_substitute(stmt, bindings, renames) for stmt in macro.body]
        self.active.append(call.name)
        try:
            expanded = self.expand_stmts(body)
        finally:
            self.active.pop()
        return prefix + expanded


def _param_use_counts(macro: MacroDef) -> dict[str, int]:
    """Count how often each parameter appears in the macro body."""
    counts = dict.fromkeys(macro.params, 0)
    nodes: list[object] = [macro.value] if macro.value is not None else list(macro.body)
    while nodes:
        node = nodes.pop()
        if node is None:
            continue
        if isinstance(node, Name):
            if node.id in counts:
                counts[node.id] += 1
            continue
        if not isinstance(node, (Expr, Stmt, MatchCase, ExceptHandler)):
            continue
        for field_info in fields(node):
            value = getattr(node, field_info.name)
            if isinstance(value, list):
                nodes.extend(value)
            else:
                nodes.append(value)
    return counts


def _param_assignment_targets(macro: MacroDef) -> set[str]:
    """Parameters the body binds to, rather than only reading."""
    return _binding_names(macro) & set(macro.params)


def _binding_names(macro: MacroDef) -> set[str]:
    """Every name the macro body binds, parameters included."""
    bound: set[str] = set()
    nodes: list[object] = list(macro.body)
    if macro.value is not None:
        nodes.append(macro.value)
    while nodes:
        node = nodes.pop()
        if node is None:
            continue
        if isinstance(node, (AnnAssign, Assign)):
            bound.add(node.name)
        elif isinstance(node, (For, ParFor)):
            bound.add(node.target)
        elif isinstance(node, TupleUnpack):
            bound.update(node.names)
        elif isinstance(node, ExceptHandler) and node.name is not None:
            bound.add(node.name)
        if not isinstance(node, (Expr, Stmt, MatchCase, ExceptHandler)):
            continue
        for field_info in fields(node):
            value = getattr(node, field_info.name)
            if isinstance(value, list):
                nodes.extend(value)
            else:
                nodes.append(value)
    return bound


def _introduced_bindings(macro: MacroDef) -> set[str]:
    """Names the macro body declares itself, which hygiene has to rename."""
    return _binding_names(macro) - set(macro.params)


def _substitute_binding_name(
    name: str, bindings: dict[str, Expr], renames: dict[str, str]
) -> str:
    """Rewrite a name in a binding position, which must stay a bare identifier."""
    target = bindings.get(name)
    if isinstance(target, Name):
        return target.id
    return renames.get(name, name)


def _substitute(node, bindings: dict[str, Expr], renames: dict[str, str]):
    """Copy a macro body node, filling in arguments and renaming its bindings."""
    if isinstance(node, Name):
        if node.id in bindings:
            return bindings[node.id]
        if node.id in renames:
            return replace(node, id=renames[node.id])
        return node
    if not isinstance(node, (Expr, Stmt, MatchCase, ExceptHandler)):
        return node
    updates: dict[str, object] = {}
    for field_info in fields(node):
        value = getattr(node, field_info.name)
        if isinstance(value, (Expr, Stmt, MatchCase, ExceptHandler)):
            updates[field_info.name] = _substitute(value, bindings, renames)
        elif isinstance(value, str) and field_info.name in _BINDING_NAME_FIELDS:
            rewritten_name = _substitute_binding_name(value, bindings, renames)
            if rewritten_name != value:
                updates[field_info.name] = rewritten_name
        elif isinstance(value, list) and value:
            if all(isinstance(item, (Expr, Stmt, MatchCase, ExceptHandler)) for item in value):
                updates[field_info.name] = [
                    _substitute(item, bindings, renames) for item in value
                ]
            elif field_info.name == "names" and all(
                isinstance(item, str) for item in value
            ):
                updates[field_info.name] = [
                    _substitute_binding_name(item, bindings, renames) for item in value
                ]
            elif field_info.name == "parts":
                updates[field_info.name] = [
                    part if isinstance(part, str) else _substitute(part, bindings, renames)
                    for part in value
                ]
            elif field_info.name == "kwargs":
                updates[field_info.name] = [
                    (name, _substitute(value_expr, bindings, renames))
                    for name, value_expr in value
                ]
    return replace(node, **updates) if updates else node


def expand_macros(program: Program) -> Program:
    """Return the program with every `name!(...)` invocation expanded."""
    macros: dict[str, MacroDef] = {}
    for macro in program.macros:
        if macro.name in macros:
            raise MagicCompileError(
                f"macro `{macro.name}` is already defined", macro.line, macro.col
            )
        macros[macro.name] = macro
    expander = _Expander(macros)
    for owner, attribute in iter_stmt_body_owners(program):
        setattr(owner, attribute, expander.expand_stmts(getattr(owner, attribute)))
    return program


__all__ = ["MAX_MACRO_DEPTH", "expand_macros"]
