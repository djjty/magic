"""Symbol and reference index for Magic LSP go-to-definition and semantic tokens."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from magic.ast_nodes import (
    AnnAssign,
    Assign,
    Attribute,
    AugAssign,
    Await,
    BinOp,
    BoolOp,
    Call,
    CallExpr,
    ClassDef,
    Compare,
    ConstDecl,
    EnumDef,
    ExceptHandler,
    ExternFnDef,
    Expr,
    ExprStmt,
    For,
    FormattedString,
    FunctionDef,
    GenericInstantiate,
    If,
    IfExpr,
    ImplDef,
    Import,
    LambdaExpr,
    ListComp,
    ListLiteral,
    MacroCall,
    Match,
    MatchCase,
    MethodCall,
    Name,
    Param,
    ParFor,
    Print,
    Program,
    Raise,
    Return,
    SliceExpr,
    SpawnExpr,
    Stmt,
    Subscript,
    SubscriptAssign,
    SuperCall,
    TraitDef,
    Try,
    TryExpr,
    TupleExpr,
    TupleUnpack,
    TypeAlias,
    UnaryOp,
    While,
)
from magic.diagnostics import SymbolInfo, SymbolKind, span_from_node
from magic.types import (
    ArcType,
    DynType,
    EnumType,
    FnType,
    ListType,
    MagicType,
    OptionType,
    RcType,
    ResultType,
    TupleType,
    TypeAnnotation,
    TypeParam,
    WeakType,
)

Declaration = SymbolInfo


@dataclass
class Reference:
    line: int
    col: int
    end_col: int
    target: Declaration
    external_module: str | None = None
    external_name: str | None = None


@dataclass
class DocumentIndex:
    """Per-file declaration and reference graph."""

    file: str
    source: str
    module_name: str
    declarations: list[Declaration] = field(default_factory=list)
    references: list[Reference] = field(default_factory=list)
    import_map: dict[str, str] = field(default_factory=dict)
    import_modules: dict[str, str] = field(default_factory=dict)
    top_level: list[Declaration] = field(default_factory=list)

    def reference_at(self, line: int, col: int) -> Reference | None:
        return next(
            (ref for ref in self.references
             if _position_in_span(line, col, ref.line, ref.col, ref.line, ref.end_col)),
            None,
        )

    def resolve(self, line: int, col: int) -> Declaration | None:
        ref = self.reference_at(line, col)
        if ref is not None:
            return ref.target
        matches: list[Declaration] = []
        for decl in self.declarations:
            if _position_in_span(
                line,
                col,
                decl.line,
                decl.col,
                decl.end_line or decl.line,
                decl.end_col or ((decl.col or 1) + len(decl.name)),
            ):
                matches.append(decl)
        if not matches:
            return None
        matches.sort(
            key=lambda decl: (
                (decl.end_line or decl.line or 0) - (decl.line or 0),
                (decl.end_col or ((decl.col or 1) + len(decl.name)))
                - (decl.col or 1),
            )
        )
        return matches[0]

    def semantic_token_spans(self) -> list[tuple[int, int, int, int, int]]:
        """Return (line, col, length, token_type, modifiers) in 1-based positions."""
        tokens: list[tuple[int, int, int, int, int]] = []
        for decl in self.declarations:
            if decl.line is None or decl.col is None:
                continue
            end_col = decl.end_col or (decl.col + len(decl.name))
            length = end_col - decl.col
            if length <= 0:
                length = len(decl.name)
            tokens.append(
                (
                    decl.line,
                    decl.col,
                    length,
                    _kind_to_semantic_type(decl.kind),
                    _kind_to_semantic_modifiers(decl),
                )
            )
        tokens.sort(key=lambda item: (item[0], item[1]))
        return tokens


def encode_semantic_tokens(
    spans: list[tuple[int, int, int, int, int]],
) -> list[int]:
    """Encode semantic token spans as LSP delta tuples (0-based line/char)."""
    ordered = sorted(spans, key=lambda item: (item[0], item[1]))
    data: list[int] = []
    prev_line = 0
    prev_col = 0
    for line, col, length, token_type, modifiers in ordered:
        lsp_line = max(line - 1, 0)
        lsp_col = max(col - 1, 0)
        delta_line = lsp_line - prev_line
        delta_start = lsp_col - (prev_col if delta_line == 0 else 0)
        data.extend([delta_line, delta_start, length, token_type, modifiers])
        prev_line = lsp_line
        prev_col = lsp_col
    return data


SEMANTIC_TOKEN_TYPES = [
    "namespace",
    "class",
    "enum",
    "enumMember",
    "interface",
    "typeParameter",
    "parameter",
    "variable",
    "property",
    "function",
    "method",
    "macro",
    "type",
]

SEMANTIC_TOKEN_MODIFIERS = ["declaration", "readonly", "async", "static"]


def _kind_to_semantic_type(kind: SymbolKind) -> int:
    mapping = {
        SymbolKind.MODULE: 0,
        SymbolKind.CLASS: 1,
        SymbolKind.ENUM: 2,
        SymbolKind.ENUM_MEMBER: 3,
        SymbolKind.TRAIT: 4,
        SymbolKind.TYPE_ALIAS: 12,
        SymbolKind.ASSOC_TYPE: 12,
        SymbolKind.PARAMETER: 6,
        SymbolKind.VARIABLE: 7,
        SymbolKind.CONST: 7,
        SymbolKind.FIELD: 8,
        SymbolKind.FUNCTION: 9,
        SymbolKind.EXTERN: 9,
        SymbolKind.METHOD: 10,
        SymbolKind.MACRO: 11,
    }
    return mapping.get(kind, 7)


def _kind_to_semantic_modifiers(decl: Declaration) -> int:
    bits = 0
    if decl.kind in {
        SymbolKind.FUNCTION,
        SymbolKind.METHOD,
        SymbolKind.CLASS,
        SymbolKind.VARIABLE,
        SymbolKind.PARAMETER,
        SymbolKind.FIELD,
        SymbolKind.ENUM,
        SymbolKind.TRAIT,
        SymbolKind.TYPE_ALIAS,
        SymbolKind.CONST,
        SymbolKind.EXTERN,
        SymbolKind.ENUM_MEMBER,
        SymbolKind.ASSOC_TYPE,
        SymbolKind.MODULE,
        SymbolKind.MACRO,
    }:
        bits |= 1 << 0
    if decl.kind == SymbolKind.CONST:
        bits |= 1 << 1
    if decl.kind in {SymbolKind.FUNCTION, SymbolKind.METHOD} and decl.container:
        pass
    return bits


def _position_in_span(
    line: int,
    col: int,
    start_line: int | None,
    start_col: int | None,
    end_line: int | None,
    end_col: int | None,
) -> bool:
    if start_line is None:
        return False
    end_line = end_line or start_line
    if line < start_line or line > end_line:
        return False
    if line == start_line and col < (start_col or 1):
        return False
    if end_col is not None and line == end_line and col >= end_col:
        return False
    return True


def _find_name_span(
    source: str,
    name: str,
    *,
    line: int | None = None,
    prefix: str | None = None,
) -> tuple[int, int, int, int]:
    lines = source.splitlines()
    search_lines = [line] if line is not None and 1 <= line <= len(lines) else range(1, len(lines) + 1)
    ident = re.escape(name)
    if prefix:
        pattern = re.compile(rf"(?:{prefix})\s*({ident})\b")
    else:
        pattern = re.compile(rf"\b({ident})\b")
    for ln in search_lines:
        row = lines[ln - 1]
        match = pattern.search(row)
        if match:
            start = match.start(1) + 1
            return ln, start, ln, start + len(name)
    fallback_line = line or 1
    return fallback_line, 1, fallback_line, 1 + len(name)


def _make_decl(
    *,
    name: str,
    kind: SymbolKind,
    file: str,
    source: str,
    line: int | None = None,
    prefix: str | None = None,
    node: object | None = None,
    container: str | None = None,
    type_name: str | None = None,
) -> Declaration:
    if node is not None and isinstance(node, Param):
        line_hint, col, end_line, end_col = span_from_node(node)
    elif line is not None:
        line_hint, col, end_line, end_col = _find_name_span(source, name, line=line, prefix=prefix)
    elif node is not None:
        node_line, _, _, _ = span_from_node(node)
        line_hint, col, end_line, end_col = _find_name_span(
            source,
            name,
            line=node_line,
            prefix=prefix,
        )
    elif prefix is not None:
        line_hint, col, end_line, end_col = _find_name_span(source, name, prefix=prefix)
    else:
        line_hint, col, end_line, end_col = 1, 1, 1, 1 + len(name)
    return Declaration(
        name=name,
        kind=kind,
        file=file,
        line=line_hint,
        col=col,
        end_line=end_line,
        end_col=end_col,
        container=container,
        type_name=type_name,
    )


class _ScopeStack:
    def __init__(self) -> None:
        self._scopes: list[dict[str, Declaration]] = [{}]

    def push(self) -> None:
        self._scopes.append({})

    def pop(self) -> None:
        if len(self._scopes) > 1:
            self._scopes.pop()

    def declare(self, name: str, decl: Declaration) -> None:
        self._scopes[-1][name] = decl

    def lookup(self, name: str) -> Declaration | None:
        for scope in reversed(self._scopes):
            if name in scope:
                return scope[name]
        return None


class _IndexBuilder:
    def __init__(
        self,
        *,
        file: str,
        source: str,
        module_name: str,
        type_names: dict[tuple[str | None, str, SymbolKind], str] | None = None,
    ) -> None:
        self.file = file
        self.source = source
        self.module_name = module_name
        self.type_names = type_names or {}
        self.scopes = _ScopeStack()
        self.lines = source.splitlines()
        self.declarations: list[Declaration] = []
        self.references: list[Reference] = []
        self.import_map: dict[str, str] = {}
        self.import_modules: dict[str, str] = {}
        self._import_targets: dict[int, tuple[str, str | None]] = {}
        self._import_sites: set[tuple[str, int]] = set()
        self._decl_by_key: dict[tuple[str | None, str, SymbolKind], Declaration] = {}
        self._module_decls: dict[str, Declaration] = {}
        self._trait_assoc: dict[tuple[str, str], Declaration] = {}
        self._type_param_bounds: dict[str, tuple[str, ...]] = {}
        self._current_impl_trait: str | None = None

    def build(self, program: Program) -> DocumentIndex:
        for import_stmt in program.imports:
            self._register_import(import_stmt)
        for alias in program.type_aliases:
            self._register_type_alias(alias)
        for const_decl in program.constants:
            self._register_const(const_decl)
        for static_decl in program.statics:
            self._register_static(static_decl)
        for enum_def in program.enums:
            self._register_enum(enum_def)
        for trait in program.traits:
            self._register_trait(trait)
        for impl in program.impls:
            self._register_impl(impl)
        for extern in program.extern_functions:
            self._register_extern(extern)
        for class_def in program.classes:
            self._register_class(class_def)
        for function in program.functions:
            self._register_function(function, container=None)
        for macro in program.macros:
            self._add_decl(_make_decl(
                name=macro.name, kind=SymbolKind.MACRO, file=self.file,
                source=self.source, node=macro, prefix=r"macro",
            ))
        for stmt in program.top_level:
            self._walk_stmt(stmt)
        self._attach_type_names()
        return DocumentIndex(
            file=self.file,
            source=self.source,
            module_name=self.module_name,
            declarations=self.declarations,
            references=self.references,
            import_map=dict(self.import_map),
            import_modules=dict(self.import_modules),
            top_level=[
                decl for decl in self.declarations
                if decl.container is None
                and decl.kind in {
                    SymbolKind.CLASS, SymbolKind.FUNCTION, SymbolKind.ENUM,
                    SymbolKind.TRAIT, SymbolKind.CONST, SymbolKind.TYPE_ALIAS,
                    SymbolKind.EXTERN, SymbolKind.MACRO,
                }
                and (decl.name, decl.line) not in self._import_sites
            ],
        )

    def _lookup_type_name(self, decl: Declaration) -> str | None:
        return self.type_names.get((decl.container, decl.name, decl.kind))

    def _attach_type_names(self) -> None:
        updated: list[Declaration] = []
        for decl in self.declarations:
            type_name = decl.type_name or self._lookup_type_name(decl)
            if type_name != decl.type_name:
                updated.append(
                    Declaration(
                        name=decl.name,
                        kind=decl.kind,
                        file=decl.file,
                        line=decl.line,
                        col=decl.col,
                        end_line=decl.end_line,
                        end_col=decl.end_col,
                        type_name=type_name,
                        container=decl.container,
                    )
                )
            else:
                updated.append(decl)
        self.declarations = updated
        self._rebuild_lookup_tables()

    def _rebuild_lookup_tables(self) -> None:
        self._decl_by_key.clear()
        self._module_decls.clear()
        self._trait_assoc.clear()
        for decl in self.declarations:
            self._decl_by_key[(decl.container, decl.name, decl.kind)] = decl
            if decl.kind == SymbolKind.MODULE:
                self._module_decls[decl.name] = decl
            if decl.kind == SymbolKind.ASSOC_TYPE and decl.container:
                self._trait_assoc[(decl.container, decl.name)] = decl

    def _add_decl(self, decl: Declaration) -> Declaration:
        type_name = decl.type_name or self._lookup_type_name(decl)
        if type_name:
            decl = Declaration(
                name=decl.name,
                kind=decl.kind,
                file=decl.file,
                line=decl.line,
                col=decl.col,
                end_line=decl.end_line,
                end_col=decl.end_col,
                type_name=type_name,
                container=decl.container,
            )
        self.declarations.append(decl)
        self._decl_by_key[(decl.container, decl.name, decl.kind)] = decl
        if decl.kind == SymbolKind.MODULE:
            self._module_decls[decl.name] = decl
        if decl.kind == SymbolKind.ASSOC_TYPE and decl.container:
            self._trait_assoc[(decl.container, decl.name)] = decl
        return decl

    def _record_ref(
        self,
        line: int,
        col: int,
        end_col: int,
        target: Declaration | None,
        *,
        external_module: str | None = None,
        external_name: str | None = None,
    ) -> None:
        if target is None or line is None or col is None:
            return
        if external_module is None and id(target) in self._import_targets:
            external_module, external_name = self._import_targets[id(target)]
        self.references.append(
            Reference(
                line=line,
                col=col,
                end_col=end_col,
                target=target,
                external_module=external_module,
                external_name=external_name,
            )
        )

    def _record_name_ref(self, node: Name) -> None:
        target = self.scopes.lookup(node.id)
        if target is None:
            target = self._lookup_type_decl(node.id)
        if target is None:
            return
        end_col = (node.col or 1) + len(node.id)
        self._record_ref(node.line or 1, node.col or 1, end_col, target)

    def _lookup_type_decl(self, name: str) -> Declaration | None:
        for kind in (
            SymbolKind.CLASS,
            SymbolKind.ENUM,
            SymbolKind.TRAIT,
            SymbolKind.TYPE_ALIAS,
            SymbolKind.FUNCTION,
            SymbolKind.CONST,
            SymbolKind.EXTERN,
        ):
            decl = self._decl_by_key.get((None, name, kind))
            if decl is not None:
                return decl
        return None

    def _register_import(self, import_stmt: Import) -> None:
        line = import_stmt.line
        if line is None or not 1 <= line <= len(self.lines):
            return
        # Imports are single-line declarations with identifier tokens and
        # punctuation only. Walk forward so repeated names keep distinct spans.
        tokens = iter(re.finditer(r"\b\w+\b", self.lines[line - 1].split("#", 1)[0]))
        next(tokens)  # import / from

        def binding(kind: SymbolKind, remote: str | None, *, declare: bool = True):
            token = next(tokens)
            name, col = token.group(), token.start() + 1
            decl = Declaration(
                name=name, kind=kind, file=self.file, line=line, col=col,
                end_line=line, end_col=col + len(name),
            )
            if declare:
                decl = self._add_decl(decl)
                self._import_sites.add((name, line))
                self._import_targets[id(decl)] = (import_stmt.module, remote)
            self._record_ref(
                line, col, col + len(name), decl,
                external_module=import_stmt.module, external_name=remote,
            )
            return decl

        mod_decl = binding(SymbolKind.MODULE, None, declare=not import_stmt.alias)
        if import_stmt.names is not None or import_stmt.star:
            next(tokens)  # import
            for name, alias in import_stmt.names or []:
                decl = binding(SymbolKind.FUNCTION, name, declare=not alias)
                if alias:
                    next(tokens)  # as
                    decl = binding(SymbolKind.FUNCTION, name)
                self.scopes.declare(decl.name, decl)
                self.import_map[decl.name] = name
        else:
            if import_stmt.alias:
                next(tokens)  # as
                mod_decl = binding(SymbolKind.MODULE, None)
            self.scopes.declare(mod_decl.name, mod_decl)
            self.import_modules[mod_decl.name] = import_stmt.module

    def _register_type_alias(self, alias: TypeAlias) -> None:
        decl = self._add_decl(
            _make_decl(
                name=alias.name,
                kind=SymbolKind.TYPE_ALIAS,
                file=self.file,
                source=self.source,
                node=alias,
                prefix=r"type",
            )
        )
        self.scopes.declare(alias.name, decl)
        self._walk_type_annotation(alias.target, context_line=alias.line)

    def _register_const(self, const_decl: ConstDecl) -> None:
        decl = self._add_decl(
            _make_decl(
                name=const_decl.name,
                kind=SymbolKind.CONST,
                file=self.file,
                source=self.source,
                node=const_decl,
                prefix=r"const",
            )
        )
        self.scopes.declare(const_decl.name, decl)
        self._walk_type_annotation(const_decl.type, context_line=const_decl.line)
        self._walk_expr(const_decl.value)

    def _register_static(self, static_decl) -> None:
        decl = self._add_decl(
            _make_decl(
                name=static_decl.name,
                kind=SymbolKind.CONST,
                file=self.file,
                source=self.source,
                node=static_decl,
                    prefix=r"static(?:\s+mut)?",
            )
        )
        self.scopes.declare(static_decl.name, decl)
        self._walk_type_annotation(static_decl.type, context_line=static_decl.line)
        self._walk_expr(static_decl.value)

    def _register_enum(self, enum_def: EnumDef) -> None:
        decl = self._add_decl(
            _make_decl(
                name=enum_def.name,
                kind=SymbolKind.ENUM,
                file=self.file,
                source=self.source,
                node=enum_def,
                prefix=r"enum",
            )
        )
        self.scopes.declare(enum_def.name, decl)
        for variant in enum_def.variants:
            vdecl = self._add_decl(
                _make_decl(
                    name=variant.name,
                    kind=SymbolKind.ENUM_MEMBER,
                    file=self.file,
                    source=self.source,
                    node=variant,
                )
            )
            self.scopes.declare(variant.name, vdecl)
            for field_name, field_type in variant.fields:
                self._walk_type_annotation(field_type, context_line=variant.line)

    def _register_trait(self, trait: TraitDef) -> None:
        decl = self._add_decl(
            _make_decl(
                name=trait.name,
                kind=SymbolKind.TRAIT,
                file=self.file,
                source=self.source,
                node=trait,
                prefix=r"trait",
            )
        )
        self.scopes.declare(trait.name, decl)
        for assoc_name, assoc_type in trait.associated_types.items():
            assoc_decl = self._add_decl(
                _make_decl(
                    name=assoc_name,
                    kind=SymbolKind.ASSOC_TYPE,
                    file=self.file,
                    source=self.source,
                    prefix=r"type",
                    container=trait.name,
                )
            )
            if assoc_type is not None:
                self._walk_type_annotation(assoc_type, context_line=trait.line)
        for method in trait.methods:
            self._register_function(method, container=trait.name, kind=SymbolKind.METHOD)

    def _register_impl(self, impl: ImplDef) -> None:
        self._record_type_name_ref(impl.trait_name, impl.line, prefix=r"impl")
        self._record_type_name_ref(impl.class_name, impl.line, prefix=r"for")
        for assoc_name, assoc_type in impl.associated_types.items():
            self._walk_type_annotation(assoc_type, context_line=impl.line)
        old_impl_trait = self._current_impl_trait
        self._current_impl_trait = impl.trait_name
        for method in impl.methods:
            self._register_function(method, container=impl.class_name, kind=SymbolKind.METHOD)
        self._current_impl_trait = old_impl_trait

    def _register_extern(self, extern: ExternFnDef) -> None:
        decl = self._add_decl(
            _make_decl(
                name=extern.name,
                kind=SymbolKind.EXTERN,
                file=self.file,
                source=self.source,
                node=extern,
                prefix=r"extern\s+fn",
            )
        )
        self.scopes.declare(extern.name, decl)
        for param in extern.params:
            self._register_param(param, container=extern.name)

    def _register_class(self, class_def: ClassDef) -> None:
        decl = self._add_decl(
            _make_decl(
                name=class_def.name,
                kind=SymbolKind.CLASS,
                file=self.file,
                source=self.source,
                node=class_def,
                prefix=r"class",
            )
        )
        self.scopes.declare(class_def.name, decl)
        for base in class_def.base_classes:
            self._record_type_name_ref(base, class_def.line)
        self.scopes.push()
        for field_name, field_type, _borrow in class_def.fields:
            field_line = class_def.field_lines.get(field_name, class_def.line)
            fdecl = self._add_decl(
                _make_decl(
                    name=field_name,
                    kind=SymbolKind.FIELD,
                    file=self.file,
                    source=self.source,
                    line=field_line,
                    container=class_def.name,
                )
            )
            self.scopes.declare(field_name, fdecl)
            self._walk_type_annotation(field_type)
        for method in class_def.methods:
            self._register_function(method, container=class_def.name, kind=SymbolKind.METHOD)
        self.scopes.pop()

    def _register_function(
        self,
        function: FunctionDef,
        *,
        container: str | None,
        kind: SymbolKind = SymbolKind.FUNCTION,
    ) -> None:
        prefix = r"(?:private\s+|unsafe\s+|async\s+)*def"
        decl = self._add_decl(
            _make_decl(
                name=function.name,
                kind=kind,
                file=self.file,
                source=self.source,
                node=function,
                prefix=prefix,
                container=container,
            )
        )
        self.scopes.declare(function.name, decl)
        self.scopes.push()
        old_bounds = self._type_param_bounds
        self._type_param_bounds = dict(function.type_param_bounds)
        for type_param, bounds in function.type_param_bounds.items():
            for bound in bounds:
                self._record_type_name_ref(
                    bound,
                    function.line,
                    prefix=rf"\[{re.escape(type_param)}\s*:\s*",
                )
        for type_param in function.type_params:
            tp_decl = self._add_decl(
                _make_decl(
                    name=type_param,
                    kind=SymbolKind.VARIABLE,
                    file=self.file,
                    source=self.source,
                    line=function.line,
                    container=function.name,
                )
            )
            self.scopes.declare(type_param, tp_decl)
        for param in function.params:
            self._register_param(param, container=function.name)
        if function.return_type is not None:
            self._walk_type_annotation(function.return_type, context_line=function.line)
        for stmt in function.body:
            self._walk_stmt(stmt)
        self._type_param_bounds = old_bounds
        self.scopes.pop()

    def _register_param(self, param: Param, *, container: str | None) -> None:
        decl = self._add_decl(
            _make_decl(
                name=param.name,
                kind=SymbolKind.PARAMETER,
                file=self.file,
                source=self.source,
                node=param,
                container=container,
            )
        )
        self.scopes.declare(param.name, decl)
        if param.type is not None:
            param_line, _, _, _ = span_from_node(param)
            self._walk_type_annotation(param.type, context_line=param_line)

    def _walk_stmt(self, stmt: Stmt) -> None:
        if isinstance(stmt, AnnAssign):
            prefix = r"let" if stmt.is_let else None
            if stmt.borrow:
                prefix = stmt.borrow
            decl = self._add_decl(
                _make_decl(
                    name=stmt.name,
                    kind=SymbolKind.VARIABLE,
                    file=self.file,
                    source=self.source,
                    node=stmt,
                    prefix=prefix,
                )
            )
            self.scopes.declare(stmt.name, decl)
            self._walk_type_annotation(stmt.type, context_line=stmt.line)
            if stmt.value is not None:
                self._walk_expr(stmt.value)
        elif isinstance(stmt, Assign):
            existing = self.scopes.lookup(stmt.name)
            if existing is None:
                decl = self._add_decl(
                    _make_decl(
                        name=stmt.name,
                        kind=SymbolKind.VARIABLE,
                        file=self.file,
                        source=self.source,
                        node=stmt,
                    )
                )
                self.scopes.declare(stmt.name, decl)
            elif stmt.line is not None:
                _, col, _, end_col = _find_name_span(
                    self.source,
                    stmt.name,
                    line=stmt.line,
                )
                self._record_ref(stmt.line, col, end_col, existing)
            self._walk_expr(stmt.value)
        elif isinstance(stmt, TupleUnpack):
            for name in stmt.names:
                decl = self._add_decl(
                    _make_decl(
                        name=name,
                        kind=SymbolKind.VARIABLE,
                        file=self.file,
                        source=self.source,
                        line=stmt.line,
                    )
                )
                self.scopes.declare(name, decl)
            self._walk_expr(stmt.value)
        elif isinstance(stmt, For):
            decl = self._add_decl(
                _make_decl(
                    name=stmt.target,
                    kind=SymbolKind.VARIABLE,
                    file=self.file,
                    source=self.source,
                    line=stmt.line,
                    prefix=r"for",
                )
            )
            self.scopes.declare(stmt.target, decl)
            self._walk_expr(stmt.iter_expr)
            self.scopes.push()
            for body_stmt in stmt.body:
                self._walk_stmt(body_stmt)
            self.scopes.pop()
        elif isinstance(stmt, ParFor):
            decl = self._add_decl(
                _make_decl(
                    name=stmt.target,
                    kind=SymbolKind.VARIABLE,
                    file=self.file,
                    source=self.source,
                    line=stmt.line,
                    prefix=r"par\s+for",
                )
            )
            self.scopes.declare(stmt.target, decl)
            self._walk_expr(stmt.iter_expr)
            self.scopes.push()
            for body_stmt in stmt.body:
                self._walk_stmt(body_stmt)
            self.scopes.pop()
        elif isinstance(stmt, If):
            self._walk_expr(stmt.test)
            for body_stmt in stmt.body:
                self._walk_stmt(body_stmt)
            for else_stmt in stmt.orelse:
                self._walk_stmt(else_stmt)
        elif isinstance(stmt, While):
            self._walk_expr(stmt.test)
            for body_stmt in stmt.body:
                self._walk_stmt(body_stmt)
            for else_stmt in stmt.orelse:
                self._walk_stmt(else_stmt)
        elif isinstance(stmt, AugAssign):
            self._walk_expr(stmt.target)
            self._walk_expr(stmt.value)
        elif isinstance(stmt, Return):
            if stmt.value is not None:
                self._walk_expr(stmt.value)
        elif isinstance(stmt, Print):
            self._walk_expr(stmt.value)
        elif isinstance(stmt, Raise):
            if stmt.value is not None:
                self._walk_expr(stmt.value)
        elif isinstance(stmt, Match):
            self._walk_expr(stmt.subject)
            for case in stmt.cases:
                self._walk_match_case(case)
        elif isinstance(stmt, Try):
            for body_stmt in stmt.body:
                self._walk_stmt(body_stmt)
            for handler in stmt.handlers:
                self._walk_except_handler(handler)
            for final_stmt in stmt.finalbody:
                self._walk_stmt(final_stmt)
        elif isinstance(stmt, ExprStmt):
            self._walk_expr(stmt.expr)

    def _walk_except_handler(self, handler: ExceptHandler) -> None:
        if handler.exc_type:
            self._record_type_name_ref(handler.exc_type, handler.line)
        if handler.name:
            decl = self._add_decl(
                _make_decl(
                    name=handler.name,
                    kind=SymbolKind.VARIABLE,
                    file=self.file,
                    source=self.source,
                    line=handler.line,
                )
            )
            self.scopes.declare(handler.name, decl)
        for body_stmt in handler.body:
            self._walk_stmt(body_stmt)

    def _walk_match_case(self, case: MatchCase) -> None:
        self.scopes.push()
        self._walk_pattern(case.pattern)
        if case.guard is not None:
            self._walk_expr(case.guard)
        for body_stmt in case.body:
            self._walk_stmt(body_stmt)
        self.scopes.pop()

    def _walk_pattern(self, pattern: Expr) -> None:
        if isinstance(pattern, Name):
            decl = self._add_decl(
                _make_decl(
                    name=pattern.id,
                    kind=SymbolKind.VARIABLE,
                    file=self.file,
                    source=self.source,
                    node=pattern,
                )
            )
            self.scopes.declare(pattern.id, decl)
        elif isinstance(pattern, TupleExpr):
            for element in pattern.elements:
                self._walk_pattern(element)
        elif isinstance(pattern, Call):
            self._record_type_name_ref(pattern.func, pattern.line)
            for arg in pattern.args:
                self._walk_pattern(arg)
        elif isinstance(pattern, Attribute):
            self._walk_expr(pattern)

    def _walk_expr(self, expr: Expr) -> None:
        if isinstance(expr, Name):
            self._record_name_ref(expr)
        elif isinstance(expr, Call):
            self._record_call_ref(expr.func, expr.line, expr.col)
            for arg in expr.args:
                self._walk_expr(arg)
            for _name, value in expr.kwargs:
                self._walk_expr(value)
        elif isinstance(expr, CallExpr):
            self._walk_call_expr(expr)
        elif isinstance(expr, Attribute):
            self._walk_attribute(expr)
        elif isinstance(expr, MethodCall):
            if isinstance(expr.obj, Name):
                module_decl = self.scopes.lookup(expr.obj.id)
                if module_decl is not None and module_decl.kind == SymbolKind.MODULE:
                    self._record_module_member_ref(expr.obj, expr.method, expr.line, expr.col)
                else:
                    self._walk_expr(expr.obj)
                    self._record_method_ref(expr)
            else:
                self._walk_expr(expr.obj)
                self._record_method_ref(expr)
        elif isinstance(expr, MacroCall):
            self._record_macro_ref(expr)
            for arg in expr.args:
                self._walk_expr(arg)
        elif isinstance(expr, GenericInstantiate):
            self._record_type_name_ref(expr.name, expr.line, col=expr.col)
            for type_arg in expr.type_args:
                self._walk_type_annotation(type_arg)
            for arg in expr.args:
                self._walk_expr(arg)
        elif isinstance(expr, (BinOp, Compare, BoolOp)):
            self._walk_expr(expr.left)
            self._walk_expr(expr.right)
        elif isinstance(expr, UnaryOp):
            self._walk_expr(expr.operand)
        elif isinstance(expr, IfExpr):
            self._walk_expr(expr.test)
            self._walk_expr(expr.body)
            self._walk_expr(expr.orelse)
        elif isinstance(expr, FormattedString):
            for part in expr.parts:
                if not isinstance(part, str):
                    self._walk_expr(part)
        elif isinstance(expr, SliceExpr):
            self._walk_expr(expr.value)
            for edge in (expr.lower, expr.upper, expr.step):
                if edge is not None:
                    self._walk_expr(edge)
        elif isinstance(expr, ListComp):
            self._walk_expr(expr.iter_expr)
            self.scopes.push()
            comp_decl = self._add_decl(
                _make_decl(
                    name=expr.target,
                    kind=SymbolKind.VARIABLE,
                    file=self.file,
                    source=self.source,
                    line=expr.line,
                    prefix=r"for",
                )
            )
            self.scopes.declare(expr.target, comp_decl)
            self._walk_expr(expr.element)
            if expr.condition is not None:
                self._walk_expr(expr.condition)
            self.scopes.pop()
        elif isinstance(expr, TryExpr):
            self._walk_expr(expr.value)
        elif isinstance(expr, TupleExpr):
            for element in expr.elements:
                self._walk_expr(element)
        elif isinstance(expr, ListLiteral):
            for element in expr.elements:
                self._walk_expr(element)
        elif isinstance(expr, Subscript):
            self._walk_expr(expr.value)
            self._walk_expr(expr.index)
        elif isinstance(expr, Await):
            self._walk_expr(expr.value)
        elif isinstance(expr, SpawnExpr):
            self._walk_call_expr_callee(expr.callee)
            for arg in expr.args:
                self._walk_expr(arg)
        elif isinstance(expr, LambdaExpr):
            self.scopes.push()
            for param in expr.params:
                self._register_param(param, container=None)
            self._walk_expr(expr.body)
            self.scopes.pop()
        elif isinstance(expr, SuperCall):
            pass

    def _walk_call_expr(self, expr: CallExpr) -> None:
        self._walk_call_expr_callee(expr.callee)
        for arg in expr.args:
            self._walk_expr(arg)

    def _walk_call_expr_callee(self, callee: Expr) -> None:
        if isinstance(callee, Name):
            self._record_name_ref(callee)
        elif isinstance(callee, Attribute):
            self._walk_attribute(callee)
        else:
            self._walk_expr(callee)

    def _walk_attribute(self, expr: Attribute) -> None:
        if isinstance(expr.obj, Name):
            module_decl = self.scopes.lookup(expr.obj.id)
            if module_decl is not None and module_decl.kind == SymbolKind.MODULE:
                self._record_module_member_ref(expr.obj, expr.attr, expr.line, expr.col)
                return
        self._walk_expr(expr.obj)
        self._record_field_ref(expr)

    def _record_call_ref(self, func: str, line: int | None, col: int | None) -> None:
        if line is None or col is None:
            return
        target = self.scopes.lookup(func) or self._lookup_type_decl(func)
        if target is None:
            return
        end_col = col + len(func)
        self._record_ref(line, col, end_col, target)

    def _record_method_ref(self, expr: MethodCall) -> None:
        target = self._lookup_method(expr.method)
        if target is None or expr.line is None or expr.col is None:
            return
        line = expr.line
        col = _find_name_span(self.source, expr.method, line=line)[1]
        self._record_ref(line, col, col + len(expr.method), target)

    def _record_field_ref(self, expr: Attribute) -> None:
        target = self._lookup_field(expr.attr)
        if target is None or expr.line is None:
            return
        col = _find_name_span(self.source, expr.attr, line=expr.line, prefix=r"\.")[1]
        self._record_ref(expr.line, col, col + len(expr.attr), target)

    def _record_module_member_ref(
        self,
        module_name: Name,
        attr: str,
        line: int | None,
        col: int | None,
    ) -> None:
        if line is None:
            return
        start = (module_name.col or 1) - 1 + len(module_name.id)
        match = re.match(rf"\s*\.\s*({re.escape(attr)})\b", self.lines[line - 1][start:])
        if match is None:
            return
        attr_col = start + match.start(1) + 1
        local = self.scopes.lookup(module_name.id)
        if local is not None:
            self._record_ref(
                line,
                module_name.col or 1,
                (module_name.col or 1) + len(module_name.id),
                local,
            )
        module_path = self.import_modules.get(module_name.id, module_name.id)
        stub = Declaration(
            name=attr,
            kind=SymbolKind.FUNCTION,
            file=self.file,
            line=line,
            col=attr_col,
            end_line=line,
            end_col=attr_col + len(attr),
            container=module_name.id,
        )
        self._record_ref(
            line,
            attr_col,
            attr_col + len(attr),
            stub,
            external_module=module_path,
            external_name=attr,
        )

    def _record_macro_ref(self, expr: MacroCall) -> None:
        if expr.line is None or expr.col is None:
            return
        end_col = expr.col + len(expr.name)
        target = Declaration(
            name=expr.name,
            kind=SymbolKind.MACRO,
            file=self.file,
            line=expr.line,
            col=expr.col,
            end_line=expr.line,
            end_col=end_col,
        )
        self._record_ref(expr.line, expr.col, end_col, target)

    def _lookup_method(self, method: str) -> Declaration | None:
        class_names = {decl.name for decl in self.declarations if decl.kind == SymbolKind.CLASS}
        trait_names = {decl.name for decl in self.declarations if decl.kind == SymbolKind.TRAIT}
        candidates = [
            decl for decl in self.declarations if decl.name == method and decl.kind == SymbolKind.METHOD
        ]
        for decl in candidates:
            if decl.container in class_names:
                return decl
        for decl in candidates:
            if decl.container in trait_names:
                return decl
        return candidates[0] if candidates else None

    def _lookup_field(self, field: str) -> Declaration | None:
        for decl in self.declarations:
            if decl.name == field and decl.kind == SymbolKind.FIELD:
                return decl
        return None

    def _record_type_name_ref(
        self,
        name: str,
        line: int | None,
        *,
        col: int | None = None,
        prefix: str | None = None,
    ) -> None:
        if line is None:
            return
        if col is None:
            _, col, _, end_col = _find_name_span(self.source, name, line=line, prefix=prefix)
        else:
            end_col = col + len(name)
        target = self._lookup_type_decl(name)
        if target is not None:
            self._record_ref(line, col, end_col, target)

    def _resolve_assoc_decl(self, prefix: str, assoc_name: str) -> Declaration | None:
        target = self._trait_assoc.get((prefix, assoc_name))
        if target is not None:
            return target
        if prefix == "Self" and self._current_impl_trait:
            return self._trait_assoc.get((self._current_impl_trait, assoc_name))
        bounds = self._type_param_bounds.get(prefix)
        if bounds:
            for bound in bounds:
                target = self._trait_assoc.get((bound, assoc_name))
                if target is not None:
                    return target
        return None

    def _walk_type_annotation(
        self,
        annotation: TypeAnnotation,
        *,
        context_line: int | None = None,
    ) -> None:
        if isinstance(annotation, TypeParam):
            if "__" in annotation.name:
                prefix, assoc_name = annotation.name.split("__", 1)
                target = self._resolve_assoc_decl(prefix, assoc_name)
                if target is not None and context_line is not None:
                    _, col, _, end_col = _find_name_span(
                        self.source,
                        assoc_name,
                        line=context_line,
                        prefix=rf"{re.escape(prefix)}\.",
                    )
                    self._record_ref(context_line, col, end_col, target)
                return
            self._record_type_name_on_line(annotation.name, context_line)
        elif isinstance(annotation, EnumType):
            self._record_type_name_on_line(annotation.name, context_line)
        elif isinstance(annotation, DynType):
            self._record_type_name_on_line(annotation.trait_name, context_line)
        elif isinstance(annotation, (ListType, RcType, ArcType, WeakType, OptionType)):
            inner = getattr(annotation, "inner", None)
            if inner is not None:
                self._walk_type_annotation(inner, context_line=context_line)
            if isinstance(annotation, ListType) and annotation.element_class:
                self._record_type_name_on_line(annotation.element_class, context_line)
        elif isinstance(annotation, ResultType):
            self._walk_type_annotation(annotation.ok_type, context_line=context_line)
            self._walk_type_annotation(annotation.err_type, context_line=context_line)
        elif isinstance(annotation, TupleType):
            for element in annotation.elements:
                self._walk_type_annotation(element, context_line=context_line)
        elif isinstance(annotation, FnType):
            for param in annotation.params:
                self._walk_type_annotation(param.type, context_line=context_line)
            self._walk_type_annotation(annotation.return_type, context_line=context_line)

    def _record_type_name_on_line(
        self,
        name: str,
        line: int | None,
        *,
        prefix: str | None = None,
    ) -> None:
        if line is None:
            return
        target = self._lookup_type_decl(name)
        if target is None:
            return
        _, col, _, end_col = _find_name_span(self.source, name, line=line, prefix=prefix)
        self._record_ref(line, col, end_col, target)


def build_document_index(
    program: Program,
    source: str,
    *,
    source_file: str,
    module_name: str | None = None,
    type_names: dict[tuple[str | None, str, SymbolKind], str] | None = None,
) -> DocumentIndex:
    """Build a declaration/reference index for one module."""
    builder = _IndexBuilder(
        file=source_file,
        source=source,
        module_name=module_name or PathStem(source_file),
        type_names=type_names,
    )
    return builder.build(program)


def PathStem(path: str) -> str:
    from pathlib import Path

    return Path(path).stem


def type_name_map_from_symbols(symbols: list[SymbolInfo]) -> dict[tuple[str | None, str, SymbolKind], str]:
    mapping: dict[tuple[str | None, str, SymbolKind], str] = {}
    for symbol in symbols:
        if symbol.type_name:
            mapping[(symbol.container, symbol.name, symbol.kind)] = symbol.type_name
    return mapping
