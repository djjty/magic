"""Recursive-descent parser for Magic source tokens."""

from __future__ import annotations

from magic.ast_nodes import (
    AnnAssign,
    Assign,
    Attribute,
    AttributeAssign,
    AugAssign,
    Await,
    BinOp,
    BoolOp,
    Break,
    Call,
    CallExpr,
    ClassDef,
    Compare,
    Constant,
    ConstDecl,
    Continue,
    EnumDef,
    EnumVariant,
    ExceptHandler,
    ExternFnDef,
    ErrorStmt,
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
    ListComp,
    ListLiteral,
    LambdaExpr,
    MacroCall,
    MacroDef,
    Match,
    MatchCase,
    MethodCall,
    Name,
    ParFor,
    ParallelBlock,
    Pass,
    Param,
    Print,
    Program,
    Raise,
    Return,
    SliceExpr,
    StaticDecl,
    Stmt,
    Subscript,
    SubscriptAssign,
    SpawnExpr,
    SuperCall,
    Try,
    TryExpr,
    TraitDef,
    TupleExpr,
    TupleUnpack,
    TypeAlias,
    UnaryOp,
    UnsafeBlock,
    UnsafeImpl,
    While,
)
from magic.diagnostics import DiagnosticCollector, ParseResult
from magic.errors import MagicSyntaxError
from magic.generics import GENERIC_MAP_TEMPLATES
from magic.tokens import Token, TokenKind
from magic.types import DynType, FnParam, FnType, GenericClassType, ListType, MagicType, ArcType, OptionType, RcType, ResultType, TupleType, TypeAnnotation, TypeParam, WeakType, parse_type_name

_COMPARE_KINDS = {
    TokenKind.LT: "<",
    TokenKind.LE: "<=",
    TokenKind.GT: ">",
    TokenKind.GE: ">=",
    TokenKind.EQ: "==",
    TokenKind.NE: "!=",
}

_SHIFT_KINDS = {
    TokenKind.LSHIFT: "<<",
    TokenKind.RSHIFT: ">>",
}

_TERM_KINDS = {
    TokenKind.STAR: "*",
    TokenKind.SLASH: "/",
    TokenKind.DOUBLESLASH: "//",
    TokenKind.PERCENT: "%",
}

_AUG_ASSIGN_KINDS = {
    TokenKind.PLUS_ASSIGN: "+",
    TokenKind.MINUS_ASSIGN: "-",
    TokenKind.STAR_ASSIGN: "*",
    TokenKind.SLASH_ASSIGN: "/",
    TokenKind.PERCENT_ASSIGN: "%",
    TokenKind.DOUBLESLASH_ASSIGN: "//",
    TokenKind.DOUBLESTAR_ASSIGN: "**",
    TokenKind.AMP_ASSIGN: "&",
    TokenKind.PIPE_ASSIGN: "|",
    TokenKind.CARET_ASSIGN: "^",
    TokenKind.LSHIFT_ASSIGN: "<<",
    TokenKind.RSHIFT_ASSIGN: ">>",
}


class Parser:
    _SYNC_STMT = frozenset(
        {
            TokenKind.NEWLINE,
            TokenKind.DEDENT,
            TokenKind.DEF,
            TokenKind.ASYNC,
            TokenKind.CLASS,
            TokenKind.IMPORT,
            TokenKind.FROM,
            TokenKind.TYPE,
            TokenKind.ENUM,
            TokenKind.TRAIT,
            TokenKind.IMPL,
            TokenKind.EXTERN,
            TokenKind.UNSAFE,
            TokenKind.EOF,
        }
    )

    def __init__(
        self,
        tokens: list[Token],
        *,
        source_file: str | None = None,
        recover: bool = False,
        diagnostics: DiagnosticCollector | None = None,
    ):
        self.tokens = tokens
        self.pos = 0
        self.source_file = source_file
        # Stack of enclosing loop kinds ("loop" / "par"), used to reject
        # break/continue outside a loop and inside `par for`.
        self.loop_stack: list[str] = []
        self.recover = recover
        self.diagnostics = diagnostics or (
            DiagnosticCollector(file=source_file) if recover else None
        )

    def _span(self, token: Token, *, end: Token | None = None) -> dict[str, int | None]:
        span: dict[str, int | None] = {"line": token.line, "col": token.col}
        if end is not None:
            span["end_line"] = end.line
            span["end_col"] = end.col + max(len(end.value), 1)
        return span

    def _span_node(self, start: Token, node: Expr | Stmt) -> dict[str, int | None]:
        end_line = getattr(node, "end_line", None)
        end_col = getattr(node, "end_col", None)
        if end_line is None:
            end_line = getattr(node, "line", start.line)
        if end_col is None:
            end_col = getattr(node, "col", start.col)
            if end_col is not None:
                end_col += 1
        return {
            "line": start.line,
            "col": start.col,
            "end_line": end_line,
            "end_col": end_col,
        }

    def _recover_to_sync(self) -> None:
        while self.pos < len(self.tokens):
            kind = self.tokens[self.pos].kind
            if kind in self._SYNC_STMT:
                if kind == TokenKind.NEWLINE:
                    self.pos += 1
                return
            self.pos += 1

    def _report_syntax(self, exc: MagicSyntaxError) -> None:
        if self.diagnostics is not None:
            self.diagnostics.report_from_error(exc, code="syntax-error", file=self.source_file)

    def parse(self) -> Program:
        imports: list[Import] = []
        type_aliases: list[TypeAlias] = []
        constants: list[ConstDecl] = []
        statics: list[StaticDecl] = []
        macros: list[MacroDef] = []
        enums: list[EnumDef] = []
        traits: list[TraitDef] = []
        impls: list[ImplDef] = []
        unsafe_impls: list[UnsafeImpl] = []
        extern_functions: list[ExternFnDef] = []
        classes: list[ClassDef] = []
        functions: list[FunctionDef] = []
        top_level: list[Stmt] = []
        self._skip_newlines()
        while not self._check(TokenKind.EOF):
            try:
                if self._check(TokenKind.IMPORT):
                    imports.append(self._parse_import())
                elif self._check(TokenKind.FROM):
                    imports.append(self._parse_import_from())
                elif self._check(TokenKind.TYPE):
                    type_aliases.append(self._parse_type_alias())
                elif self._check(TokenKind.CONST):
                    constants.append(self._parse_const_decl())
                elif self._check(TokenKind.STATIC):
                    statics.append(self._parse_static_decl())
                elif self._check(TokenKind.MACRO):
                    macros.append(self._parse_macro_def())
                elif self._check(TokenKind.ENUM):
                    enums.append(self._parse_enum_def())
                elif self._check(TokenKind.TRAIT):
                    traits.append(self._parse_trait_def())
                elif self._check(TokenKind.IMPL):
                    impls.append(self._parse_impl_def())
                elif (
                    self._current().kind == TokenKind.UNSAFE
                    and self.pos + 1 < len(self.tokens)
                    and self.tokens[self.pos + 1].kind
                    in (TokenKind.DEF, TokenKind.ASYNC, TokenKind.PRIVATE)
                ):
                    functions.append(self._parse_func_def())
                elif self._check(TokenKind.UNSAFE):
                    unsafe_impls.append(self._parse_unsafe_impl())
                elif self._check(TokenKind.EXTERN):
                    extern_functions.append(self._parse_extern_fn())
                elif self._check(TokenKind.CLASS) or self._check(TokenKind.ATTRIBUTE_START):
                    classes.append(self._parse_class_def())
                elif self._check(TokenKind.ASYNC):
                    functions.append(self._parse_func_def())
                elif self._check(TokenKind.PRIVATE):
                    functions.append(self._parse_func_def())
                elif self._check(TokenKind.DEF):
                    functions.append(self._parse_func_def())
                elif self._is_top_level_stmt():
                    top_level.append(self._parse_stmt())
                else:
                    token = self._current()
                    raise MagicSyntaxError(
                        f"expected import, type alias, class, function, or statement, got {token.kind.name}",
                        line=token.line,
                        col=token.col,
                    )
            except MagicSyntaxError as exc:
                if not self.recover or self.diagnostics is None:
                    raise
                self._report_syntax(exc)
                token = self._current()
                self._recover_to_sync()
                top_level.append(
                    ErrorStmt(
                        message=str(exc),
                        line=token.line,
                        col=token.col,
                    )
                )
            self._skip_newlines()
        return Program(
            source_file=self.source_file,
            imports=imports,
            type_aliases=type_aliases,
            constants=constants,
            statics=statics,
            macros=macros,
            enums=enums,
            traits=traits,
            impls=impls,
            unsafe_impls=unsafe_impls,
            extern_functions=extern_functions,
            classes=classes,
            functions=functions,
            top_level=top_level,
            line=1,
            col=1,
        )

    def _is_top_level_stmt(self) -> bool:
        if self._check(TokenKind.PRINT):
            return True
        if self._check(TokenKind.IF):
            return True
        if self._check(TokenKind.WHILE):
            return True
        if self._check(TokenKind.FOR):
            return True
        if self._check(TokenKind.PAR):
            return True
        if self._check(TokenKind.TRY):
            return True
        if self._check(TokenKind.RAISE):
            return True
        # Accepted here only so that `_parse_loop_control` can report the precise
        # "outside of a loop" diagnostic instead of a generic top-level error.
        if self._check_any(TokenKind.BREAK, TokenKind.CONTINUE):
            return True
        if self._check(TokenKind.NAME):
            if self._peek_kind(1) == TokenKind.DOT and self._peek_kind(2) == TokenKind.NAME:
                if self._peek_kind(3) in {TokenKind.ASSIGN, *_AUG_ASSIGN_KINDS}:
                    return True
            if self._peek_kind(1) == TokenKind.LBRACKET:
                return True
            if self._peek_kind(1) == TokenKind.LPAREN:
                return True
            if self._peek_kind(1) == TokenKind.COLON:
                return True
            if self._peek_kind(1) == TokenKind.ASSIGN:
                return True
            if self._peek_kind(1) in _AUG_ASSIGN_KINDS:
                return True
        return False

    def _parse_import(self) -> Import:
        import_token = self._expect(TokenKind.IMPORT)
        module_token = self._expect(TokenKind.NAME)
        alias: str | None = None
        if self._match(TokenKind.AS):
            alias_token = self._expect(TokenKind.NAME)
            alias = alias_token.value
            end = alias_token
        else:
            end = module_token
        self._expect(TokenKind.NEWLINE)
        return Import(
            module=module_token.value,
            alias=alias,
            **self._span(import_token, end=end),
        )

    def _parse_import_from(self) -> Import:
        from_token = self._expect(TokenKind.FROM)
        module_token = self._expect(TokenKind.NAME)
        self._expect(TokenKind.IMPORT)
        if self._match(TokenKind.STAR):
            self._expect(TokenKind.NEWLINE)
            return Import(
                module=module_token.value,
                star=True,
                names=[],
                **self._span(from_token, end=module_token),
            )
        names: list[tuple[str, str | None]] = []
        end_token = module_token
        while True:
            name_token = self._expect(TokenKind.NAME)
            end_token = name_token
            alias: str | None = None
            if self._match(TokenKind.AS):
                alias_token = self._expect(TokenKind.NAME)
                alias = alias_token.value
                end_token = alias_token
            names.append((name_token.value, alias))
            if not self._match(TokenKind.COMMA):
                break
        self._expect(TokenKind.NEWLINE)
        return Import(
            module=module_token.value,
            names=names,
            **self._span(from_token, end=end_token),
        )

    def _parse_class_def(self) -> ClassDef:
        attr = None
        if self._match(TokenKind.ATTRIBUTE_START):
            attr = self._expect(TokenKind.NAME)
            self._expect(TokenKind.LPAREN)
            marker = self._expect(TokenKind.NAME)
            self._expect(TokenKind.RPAREN)
            self._expect(TokenKind.RBRACKET)
            self._expect(TokenKind.NEWLINE)
            if attr.value != "derive" or marker.value != "Copy":
                raise MagicSyntaxError(
                    "unsupported class attribute (expected #[derive(Copy)])",
                    line=attr.line, col=attr.col,
                )
        self._expect(TokenKind.CLASS)
        name_token = self._expect(TokenKind.NAME)
        type_params, _bounds = self._parse_type_params()
        base_classes: list[str] = []
        if self._match(TokenKind.LPAREN):
            base_token = self._expect(TokenKind.NAME)
            base_classes.append(base_token.value)
            while self._match(TokenKind.COMMA):
                next_base = self._expect(TokenKind.NAME)
                base_classes.append(next_base.value)
            self._expect(TokenKind.RPAREN)
        self._expect(TokenKind.COLON)
        self._expect(TokenKind.NEWLINE)
        self._expect(TokenKind.INDENT)

        fields: list[tuple[str, MagicType, str | None]] = []
        field_lines: dict[str, int] = {}
        field_not_send: set[str] = set()
        methods: list[FunctionDef] = []
        while not self._check(TokenKind.DEDENT):
            if self._check(TokenKind.PASS):
                self._expect(TokenKind.PASS)
                self._expect(TokenKind.NEWLINE)
                continue
            if self._check(TokenKind.DEF) or self._check(TokenKind.ASYNC):
                methods.append(self._parse_func_def())
            else:
                field_name = self._expect(TokenKind.NAME)
                self._expect(TokenKind.COLON)
                field_borrow: str | None = None
                if self._check(TokenKind.REF):
                    self._expect(TokenKind.REF)
                    field_borrow = "ref"
                elif self._check(TokenKind.MUT):
                    self._expect(TokenKind.MUT)
                    field_borrow = "mut"
                if self._match(TokenKind.BANG):
                    marker = self._expect(TokenKind.NAME)
                    if marker.value != "Send":
                        raise MagicSyntaxError(
                            "expected !Send field marker",
                            line=marker.line,
                            col=marker.col,
                        )
                    field_not_send.add(field_name.value)
                field_type = self._parse_type_annotation()
                self._expect(TokenKind.NEWLINE)
                field_lines[field_name.value] = field_name.line
                fields.append((field_name.value, field_type, field_borrow))

        self._expect(TokenKind.DEDENT)
        return ClassDef(
            name=name_token.value,
            type_params=type_params,
            base_classes=base_classes,
            fields=fields,
            methods=methods,
            field_lines=field_lines,
            field_not_send=field_not_send,
            derive_copy=attr is not None,
            **self._span(attr or name_token),
        )

    def _parse_type_params(self) -> tuple[list[str], dict[str, tuple[str, ...]]]:
        if not self._match(TokenKind.LBRACKET):
            return [], {}
        params: list[str] = []
        bounds: dict[str, tuple[str, ...]] = {}
        while True:
            name_token = self._expect(TokenKind.NAME)
            param_bounds: list[str] = []
            if self._match(TokenKind.COLON):
                bound_token = self._expect(TokenKind.NAME)
                param_bounds.append(bound_token.value)
                while self._match(TokenKind.PLUS):
                    param_bounds.append(self._expect(TokenKind.NAME).value)
            params.append(name_token.value)
            if param_bounds:
                bounds[name_token.value] = tuple(param_bounds)
            if not self._match(TokenKind.COMMA):
                break
        self._expect(TokenKind.RBRACKET)
        return params, bounds

    def _parse_symbol_name(self) -> Token:
        if self._check(TokenKind.RANGE):
            return self._expect(TokenKind.RANGE)
        return self._expect(TokenKind.NAME)

    def _parse_func_def(self) -> FunctionDef:
        is_private = self._match(TokenKind.PRIVATE)
        unsafe_token: Token | None = None
        if self._match(TokenKind.UNSAFE):
            unsafe_token = self.tokens[self.pos - 1]
        async_token: Token | None = None
        is_async = self._match(TokenKind.ASYNC)
        if is_async:
            async_token = self.tokens[self.pos - 1]
        def_token = self._expect(TokenKind.DEF)
        name_token = self._parse_symbol_name()
        type_params, type_param_bounds = self._parse_type_params()
        self._expect(TokenKind.LPAREN)

        params: list[Param] = []
        if not self._check(TokenKind.RPAREN):
            params.append(self._parse_param())
            while self._match(TokenKind.COMMA):
                params.append(self._parse_param())

        self._expect(TokenKind.RPAREN)
        self._validate_param_list(params, name_token)
        return_type: MagicType | None = None
        end_token = name_token
        if self._match(TokenKind.ARROW):
            return_type = self._parse_type_annotation()
            end_token = self.tokens[self.pos - 1]
        self._expect(TokenKind.COLON)
        self._expect(TokenKind.NEWLINE)
        body = self._parse_block()
        start_token = unsafe_token or async_token or def_token
        return FunctionDef(
            name=name_token.value,
            type_params=type_params,
            type_param_bounds=type_param_bounds,
            params=params,
            return_type=return_type,
            body=body,
            is_async=is_async,
            is_private=is_private,
            is_unsafe=unsafe_token is not None,
            **self._span(start_token, end=end_token),
        )

    def _validate_param_list(self, params: list[Param], where: Token) -> None:
        seen_default = False
        for index, param in enumerate(params):
            if param.kind == "vararg":
                if index != len(params) - 1:
                    raise MagicSyntaxError(
                        "`*args` must be the last parameter",
                        line=param.line or where.line,
                        col=param.col or where.col,
                    )
                if param.type is None:
                    raise MagicSyntaxError(
                        f"`*{param.name}` requires an element type annotation",
                        line=param.line or where.line,
                        col=param.col or where.col,
                    )
                continue
            if param.default is not None:
                seen_default = True
            elif seen_default:
                raise MagicSyntaxError(
                    f"parameter `{param.name}` without a default follows a defaulted parameter",
                    line=param.line or where.line,
                    col=param.col or where.col,
                )

    def _parse_const_decl(self) -> ConstDecl:
        const_token = self._expect(TokenKind.CONST)
        name_token = self._expect(TokenKind.NAME)
        self._expect(TokenKind.COLON)
        ann_type = self._parse_type_annotation()
        self._expect(TokenKind.ASSIGN)
        value = self._parse_expr()
        self._expect(TokenKind.NEWLINE)
        return ConstDecl(
            name=name_token.value,
            type=ann_type,
            value=value,
            **self._span(const_token),
        )

    def _parse_static_decl(self) -> StaticDecl:
        static_token = self._expect(TokenKind.STATIC)
        is_mut = self._match(TokenKind.MUT)
        name_token = self._expect(TokenKind.NAME)
        self._expect(TokenKind.COLON)
        ann_type = self._parse_type_annotation()
        self._expect(TokenKind.ASSIGN)
        value = self._parse_expr()
        self._expect(TokenKind.NEWLINE)
        return StaticDecl(
            name=name_token.value,
            type=ann_type,
            value=value,
            is_mut=is_mut,
            **self._span(static_token),
        )

    def _parse_macro_def(self) -> MacroDef:
        macro_token = self._expect(TokenKind.MACRO)
        name_token = self._expect(TokenKind.NAME)
        self._expect(TokenKind.LPAREN)
        params: list[str] = []
        if not self._check(TokenKind.RPAREN):
            while True:
                param = self._expect(TokenKind.NAME)
                if param.value in params:
                    raise MagicSyntaxError(
                        f"duplicate macro parameter `{param.value}`",
                        line=param.line, col=param.col,
                    )
                params.append(param.value)
                if not self._match(TokenKind.COMMA):
                    break
        self._expect(TokenKind.RPAREN)
        self._expect(TokenKind.COLON)
        if not self._check(TokenKind.NEWLINE):
            value = self._parse_expr()
            self._expect(TokenKind.NEWLINE)
            return MacroDef(
                name=name_token.value,
                params=params,
                value=value,
                **self._span(macro_token),
            )
        self._expect(TokenKind.NEWLINE)
        self._expect(TokenKind.INDENT)
        body: list[Stmt] = []
        while not self._check(TokenKind.DEDENT):
            body.append(self._parse_stmt())
        self._expect(TokenKind.DEDENT)
        if not body:
            raise MagicSyntaxError(
                f"macro `{name_token.value}` has an empty body",
                line=macro_token.line,
                col=macro_token.col,
            )
        return MacroDef(
            name=name_token.value,
            params=params,
            body=body,
            **self._span(macro_token),
        )

    def _parse_enum_def(self) -> EnumDef:
        enum_token = self._expect(TokenKind.ENUM)
        name_token = self._expect(TokenKind.NAME)
        self._expect(TokenKind.COLON)
        self._expect(TokenKind.NEWLINE)
        self._expect(TokenKind.INDENT)
        variants: list[EnumVariant] = []
        while not self._check(TokenKind.DEDENT):
            variant_token = self._expect(TokenKind.NAME)
            fields: list[tuple[str, TypeAnnotation]] = []
            if self._match(TokenKind.LPAREN):
                if not self._check(TokenKind.RPAREN):
                    field_name = self._expect(TokenKind.NAME)
                    self._expect(TokenKind.COLON)
                    field_type = self._parse_type_annotation()
                    fields.append((field_name.value, field_type))
                    while self._match(TokenKind.COMMA):
                        field_name = self._expect(TokenKind.NAME)
                        self._expect(TokenKind.COLON)
                        field_type = self._parse_type_annotation()
                        fields.append((field_name.value, field_type))
                self._expect(TokenKind.RPAREN)
            variants.append(EnumVariant(name=variant_token.value, fields=fields, **self._span(variant_token)))
            self._expect(TokenKind.NEWLINE)
        self._expect(TokenKind.DEDENT)
        return EnumDef(name=name_token.value, variants=variants, **self._span(enum_token))

    def _parse_trait_def(self) -> TraitDef:
        trait_token = self._expect(TokenKind.TRAIT)
        name_token = self._expect(TokenKind.NAME)
        self._expect(TokenKind.COLON)
        self._expect(TokenKind.NEWLINE)
        self._expect(TokenKind.INDENT)
        methods: list[FunctionDef] = []
        associated_types: dict[str, TypeAnnotation | None] = {}
        while not self._check(TokenKind.DEDENT):
            if self._check(TokenKind.PASS):
                self._expect(TokenKind.PASS)
                self._expect(TokenKind.NEWLINE)
                continue
            if self._check(TokenKind.TYPE):
                type_kw = self._expect(TokenKind.TYPE)
                assoc_name = self._expect(TokenKind.NAME)
                self._expect(TokenKind.COLON)
                assoc_type: TypeAnnotation | None = None
                if not self._check(TokenKind.NEWLINE):
                    assoc_type = self._parse_type_annotation()
                self._expect(TokenKind.NEWLINE)
                associated_types[assoc_name.value] = assoc_type
                continue
            methods.append(self._parse_func_def())
        self._expect(TokenKind.DEDENT)
        return TraitDef(
            name=name_token.value,
            methods=methods,
            associated_types=associated_types,
            **self._span(trait_token),
        )

    def _parse_impl_def(self) -> ImplDef:
        impl_token = self._expect(TokenKind.IMPL)
        type_params, type_param_bounds = self._parse_type_params()
        trait_token = self._expect(TokenKind.NAME)
        self._expect(TokenKind.FOR)
        class_token = self._expect(TokenKind.NAME)
        self._expect(TokenKind.COLON)
        self._expect(TokenKind.NEWLINE)
        self._expect(TokenKind.INDENT)
        methods: list[FunctionDef] = []
        associated_types: dict[str, TypeAnnotation] = {}
        while not self._check(TokenKind.DEDENT):
            if self._check(TokenKind.PASS):
                self._expect(TokenKind.PASS)
                self._expect(TokenKind.NEWLINE)
                continue
            if self._check(TokenKind.TYPE):
                self._expect(TokenKind.TYPE)
                assoc_name = self._expect(TokenKind.NAME)
                self._expect(TokenKind.ASSIGN)
                assoc_type = self._parse_type_annotation()
                self._expect(TokenKind.NEWLINE)
                associated_types[assoc_name.value] = assoc_type
                continue
            methods.append(self._parse_func_def())
        self._expect(TokenKind.DEDENT)
        return ImplDef(
            trait_name=trait_token.value,
            class_name=class_token.value,
            type_params=type_params,
            type_param_bounds=type_param_bounds,
            methods=methods,
            associated_types=associated_types,
            **self._span(impl_token),
        )

    def _parse_unsafe_impl(self) -> UnsafeImpl:
        unsafe_token = self._expect(TokenKind.UNSAFE)
        self._expect(TokenKind.IMPL)
        trait_token = self._expect(TokenKind.NAME)
        self._expect(TokenKind.FOR)
        type_token = self._expect(TokenKind.NAME)
        self._expect(TokenKind.COLON)
        self._expect(TokenKind.NEWLINE)
        self._expect(TokenKind.INDENT)
        body: list[Stmt] = []
        while not self._check(TokenKind.DEDENT):
            body.append(self._parse_stmt())
        self._expect(TokenKind.DEDENT)
        return UnsafeImpl(
            trait_name=trait_token.value,
            type_name=type_token.value,
            body=body,
            **self._span(unsafe_token),
        )

    def _parse_extern_fn(self) -> ExternFnDef:
        extern_token = self._expect(TokenKind.EXTERN)
        self._expect(TokenKind.FN)
        name_token = self._expect(TokenKind.NAME)
        self._expect(TokenKind.LPAREN)
        params: list[Param] = []
        if not self._check(TokenKind.RPAREN):
            params.append(self._parse_param())
            while self._match(TokenKind.COMMA):
                params.append(self._parse_param())
        self._expect(TokenKind.RPAREN)
        for param in params:
            if param.kind == "vararg":
                raise MagicSyntaxError(
                    "extern fn cannot declare `*args`; Magic has no C varargs ABI",
                    line=param.line or name_token.line,
                    col=param.col or name_token.col,
                )
            if param.default is not None:
                raise MagicSyntaxError(
                    "extern fn parameters cannot have default values",
                    line=param.line or name_token.line,
                    col=param.col or name_token.col,
                )
        return_type: TypeAnnotation | None = None
        if self._match(TokenKind.ARROW):
            return_type = self._parse_type_annotation()
        link_name: str | None = None
        if self._match(TokenKind.ASSIGN):
            link_token = self._expect(TokenKind.NAME)
            link_name = link_token.value
        self._expect(TokenKind.NEWLINE)
        return ExternFnDef(
            name=name_token.value,
            params=params,
            return_type=return_type,
            link_name=link_name,
            **self._span(extern_token),
        )

    def _parse_match(self) -> Match:
        match_token = self._expect(TokenKind.MATCH)
        subject = self._parse_expr()
        self._expect(TokenKind.COLON)
        self._expect(TokenKind.NEWLINE)
        self._expect(TokenKind.INDENT)
        cases: list[MatchCase] = []
        while not self._check(TokenKind.DEDENT):
            case_token = self._expect(TokenKind.CASE)
            # A pattern must not consume the `if` that introduces the case guard.
            pattern = self._parse_expr(allow_ternary=False)
            guard: Expr | None = None
            if self._match(TokenKind.IF):
                guard = self._parse_expr()
            self._expect(TokenKind.COLON)
            self._expect(TokenKind.NEWLINE)
            body = self._parse_block()
            cases.append(
                MatchCase(pattern=pattern, guard=guard, body=body, **self._span(case_token))
            )
        self._expect(TokenKind.DEDENT)
        return Match(subject=subject, cases=cases, **self._span(match_token))

    def _parse_param(self) -> Param:
        borrow: str | None = None
        kind = "pos"
        if self._match(TokenKind.STAR):
            kind = "vararg"
        elif self._match(TokenKind.REF):
            borrow = "ref"
        elif self._match(TokenKind.MUT):
            borrow = "mut"
        name_token = self._expect(TokenKind.NAME)
        annotation: TypeAnnotation | None = None
        end_token = name_token
        if self._match(TokenKind.COLON):
            annotation = self._parse_type_annotation()
            end_token = self.tokens[self.pos - 1]
        default: Expr | None = None
        if self._match(TokenKind.ASSIGN):
            if kind == "vararg":
                raise MagicSyntaxError(
                    "`*args` parameter cannot have a default value",
                    line=name_token.line,
                    col=name_token.col,
                )
            default = self._parse_expr()
        return Param(
            name=name_token.value,
            type=annotation,
            borrow=borrow,
            default=default,
            kind=kind,
            **self._span(name_token, end=end_token),
        )

    def _parse_type_alias(self) -> TypeAlias:
        type_token = self._expect(TokenKind.TYPE)
        name_token = self._expect(TokenKind.NAME)
        self._expect(TokenKind.ASSIGN)
        target = self._parse_type_annotation()
        self._expect(TokenKind.NEWLINE)
        return TypeAlias(name=name_token.value, target=target, **self._span(type_token))

    def _parse_type_annotation(self) -> TypeAnnotation:
        if self._match(TokenKind.DYN):
            trait_token = self._expect(TokenKind.NAME)
            return DynType(trait_name=trait_token.value)
        if self._match(TokenKind.FN):
            return self._parse_fn_type()
        if self._match(TokenKind.LPAREN):
            type_token = self.tokens[self.pos - 1]
            elements = [self._parse_type_annotation()]
            while self._match(TokenKind.COMMA):
                elements.append(self._parse_type_annotation())
            end_token = self._expect(TokenKind.RPAREN)
            return TupleType(elements=tuple(elements))
        if self._match(TokenKind.CLASS):
            return MagicType.CLASS
        if self._match(TokenKind.TYPE):
            return MagicType.TYPE
        type_token = self._expect(TokenKind.NAME)
        if self._match(TokenKind.DOT):
            class_token = self._expect(TokenKind.NAME)
            name = f"{type_token.value}__{class_token.value}"
            if self._match(TokenKind.LBRACKET):
                args = self._parse_generic_type_args()
                self._expect(TokenKind.RBRACKET)
                return GenericClassType(name=name, type_args=tuple(args))
            return TypeParam(name)
        if type_token.value in {"list", "Rc", "Arc", "weak", "Option", "Result"} and self._match(
            TokenKind.LBRACKET
        ):
            if type_token.value == "Result":
                ok_type = self._parse_type_annotation()
                self._expect(TokenKind.COMMA)
                err_type = self._parse_type_annotation()
                self._expect(TokenKind.RBRACKET)
                return ResultType(ok_type=ok_type, err_type=err_type)
            inner = self._parse_type_annotation()
            self._expect(TokenKind.RBRACKET)
            if type_token.value == "list":
                if isinstance(inner, TypeParam):
                    return ListType(element=MagicType.CLASS, element_class=inner.name)
                if isinstance(inner, ListType):
                    return ListType(element=inner)
                if isinstance(inner, MagicType):
                    return ListType(element=inner)
                if isinstance(inner, FnType):
                    return ListType(element=inner)
                raise MagicSyntaxError(
                    "list element type must be a concrete type",
                    line=type_token.line,
                    col=type_token.col,
                )
            if type_token.value == "Option":
                if isinstance(
                    inner,
                    (
                        TypeParam,
                        MagicType,
                        ListType,
                        FnType,
                        OptionType,
                        ResultType,
                        TupleType,
                    ),
                ):
                    return OptionType(inner=inner)
                raise MagicSyntaxError(
                    "Option inner type must be a concrete type",
                    line=type_token.line,
                    col=type_token.col,
                )
            if isinstance(inner, (TypeParam, MagicType)):
                if type_token.value == "Rc":
                    return RcType(inner=inner)
                if type_token.value == "Arc":
                    return ArcType(inner=inner)
                return WeakType(inner=inner)
            raise MagicSyntaxError(
                f"{type_token.value} inner type must be a concrete class type",
                line=type_token.line,
                col=type_token.col,
            )
        if self._match(TokenKind.LBRACKET):
            args = self._parse_generic_type_args()
            self._expect(TokenKind.RBRACKET)
            return GenericClassType(name=type_token.value, type_args=tuple(args))
        try:
            return parse_type_name(type_token.value)
        except ValueError:
            return TypeParam(type_token.value)

    def _parse_fn_type(self) -> FnType:
        self._expect(TokenKind.LPAREN)
        params: list[FnParam] = []
        if not self._check(TokenKind.RPAREN):
            params.append(self._parse_fn_param())
            while self._match(TokenKind.COMMA):
                params.append(self._parse_fn_param())
        self._expect(TokenKind.RPAREN)
        self._expect(TokenKind.ARROW)
        return_type = self._parse_type_annotation()
        return FnType(params=tuple(params), return_type=return_type)

    def _parse_fn_param(self) -> FnParam:
        borrow: str | None = None
        if self._match(TokenKind.REF):
            borrow = "ref"
        elif self._match(TokenKind.MUT):
            borrow = "mut"
        if self._check(TokenKind.NAME) and self._peek_kind(1) == TokenKind.COLON:
            self._expect(TokenKind.NAME)
            self._expect(TokenKind.COLON)
            param_type = self._parse_type_annotation()
        else:
            param_type = self._parse_type_annotation()
        return FnParam(type=param_type, borrow=borrow)

    def _parse_generic_type_args(self) -> list[TypeAnnotation]:
        type_args: list[TypeAnnotation] = [self._parse_type_annotation()]
        while self._match(TokenKind.COMMA):
            type_args.append(self._parse_type_annotation())
        return type_args

    def _try_parse_generic_instantiate(self, name: str, name_token: Token) -> GenericInstantiate | None:
        if not self._check(TokenKind.LBRACKET):
            return None
        start = self.pos
        self._expect(TokenKind.LBRACKET)
        try:
            type_args = self._parse_generic_type_args()
            self._expect(TokenKind.RBRACKET)
        except MagicSyntaxError:
            self.pos = start
            return None
        if not self._match(TokenKind.LPAREN):
            self.pos = start
            return None
        args: list[Expr] = []
        if not self._check(TokenKind.RPAREN):
            args.append(self._parse_expr())
            while self._match(TokenKind.COMMA):
                args.append(self._parse_expr())
        self._expect(TokenKind.RPAREN)
        return GenericInstantiate(
            name=name,
            type_args=type_args,
            args=args,
            **self._span(name_token),
        )

    def _parse_block(self) -> list[Stmt]:
        self._expect(TokenKind.INDENT)
        stmts: list[Stmt] = []
        while not self._check(TokenKind.DEDENT):
            stmts.append(self._parse_stmt())
        self._expect(TokenKind.DEDENT)
        return stmts

    def _parse_stmt(self) -> Stmt:
        try:
            return self._parse_stmt_impl()
        except MagicSyntaxError as exc:
            if not self.recover or self.diagnostics is None:
                raise
            self._report_syntax(exc)
            token = self._current()
            self._recover_to_sync()
            return ErrorStmt(message=str(exc), line=token.line, col=token.col)

    def _parse_unsafe_block(self) -> UnsafeBlock:
        unsafe_token = self._expect(TokenKind.UNSAFE)
        self._expect(TokenKind.COLON)
        self._expect(TokenKind.NEWLINE)
        self._expect(TokenKind.INDENT)
        body: list[Stmt] = []
        while not self._check(TokenKind.DEDENT):
            body.append(self._parse_stmt())
        self._expect(TokenKind.DEDENT)
        return UnsafeBlock(body=body, **self._span(unsafe_token))

    def _parse_stmt_impl(self) -> Stmt:
        if self._check(TokenKind.MATCH):
            return self._parse_match()
        if self._check(TokenKind.UNSAFE):
            return self._parse_unsafe_block()
        if self._check(TokenKind.IF):
            return self._parse_if()
        if self._check(TokenKind.WHILE):
            return self._parse_while()
        if self._check(TokenKind.FOR) or self._check(TokenKind.PAR):
            return self._parse_for()
        if self._check(TokenKind.PARALLEL):
            return self._parse_parallel_block()
        if self._check(TokenKind.TRY):
            return self._parse_try()
        if self._check(TokenKind.RAISE):
            return self._parse_raise()
        if self._check(TokenKind.RETURN):
            return self._parse_return()
        if self._check(TokenKind.PRINT):
            return self._parse_print()
        if self._check(TokenKind.PASS):
            pass_token = self._expect(TokenKind.PASS)
            self._expect(TokenKind.NEWLINE)
            return Pass(**self._span(pass_token))
        if self._check_any(TokenKind.BREAK, TokenKind.CONTINUE):
            return self._parse_loop_control()
        if self._check(TokenKind.SUPER):
            expr = self._parse_expr()
            self._expect(TokenKind.NEWLINE)
            return ExprStmt(expr=expr)
        if self._check(TokenKind.REF) or self._check(TokenKind.MUT):
            return self._parse_borrow_ann_assign()
        if self._check(TokenKind.LET):
            return self._parse_let_ann_assign()
        if self._check(TokenKind.LPAREN) and self._peek_kind(1) == TokenKind.NAME:
            if self._peek_kind(2) == TokenKind.COMMA:
                return self._parse_tuple_unpack()
            if self._peek_kind(2) == TokenKind.RPAREN and self._peek_kind(3) == TokenKind.ASSIGN:
                return self._parse_tuple_unpack()
        if self._check(TokenKind.NAME):
            aug_assign = self._try_parse_aug_assign()
            if aug_assign is not None:
                return aug_assign
            if self._peek_kind(1) == TokenKind.DOT and self._peek_kind(2) == TokenKind.NAME:
                if self._peek_kind(3) == TokenKind.ASSIGN:
                    return self._parse_attribute_assign()
                expr = self._parse_expr()
                self._expect(TokenKind.NEWLINE)
                return ExprStmt(expr=expr)
            if self._peek_kind(1) == TokenKind.BANG:
                expr = self._parse_expr()
                self._expect(TokenKind.NEWLINE)
                return ExprStmt(expr=expr)
            if self._peek_kind(1) == TokenKind.LBRACKET:
                return self._parse_subscript_assign()
            if self._peek_kind(1) == TokenKind.LPAREN:
                expr = self._parse_expr()
                self._expect(TokenKind.NEWLINE)
                return ExprStmt(expr=expr)
            if self._peek_kind(1) == TokenKind.COLON:
                return self._parse_ann_assign()
            return self._parse_assign()
        token = self._current()
        raise MagicSyntaxError(
            f"unexpected statement token {token.kind.name}",
            line=token.line,
            col=token.col,
        )

    def _parse_loop_control(self) -> Break | Continue:
        token = self._current()
        self.pos += 1
        keyword = "break" if token.kind == TokenKind.BREAK else "continue"
        if not self.loop_stack:
            raise MagicSyntaxError(
                f"`{keyword}` outside of a loop", line=token.line, col=token.col
            )
        if self.loop_stack[-1] == "par":
            raise MagicSyntaxError(
                f"`{keyword}` is not allowed inside `par for`; parallel reductions "
                "have no defined early-exit semantics",
                line=token.line,
                col=token.col,
            )
        self._expect(TokenKind.NEWLINE)
        node_type = Break if keyword == "break" else Continue
        return node_type(**self._span(token))

    def _try_parse_aug_assign(self) -> AugAssign | None:
        """Speculatively parse `<target> <op>= <expr>`, rewinding on any mismatch."""
        start = self.pos
        try:
            target = self._parse_atom()
        except MagicSyntaxError:
            self.pos = start
            return None
        op = _AUG_ASSIGN_KINDS.get(self._current().kind)
        if op is None or not isinstance(target, (Name, Attribute, Subscript)):
            self.pos = start
            return None
        self.pos += 1
        value = self._parse_expr()
        self._expect(TokenKind.NEWLINE)
        return AugAssign(
            target=target,
            op=op,
            value=value,
            line=getattr(target, "line", None),
            col=getattr(target, "col", None),
            end_line=getattr(value, "end_line", None) or getattr(value, "line", None),
            end_col=getattr(value, "end_col", None) or getattr(value, "col", None),
        )

    def _parse_if(self) -> If:
        return self._parse_if_tail(self._expect(TokenKind.IF))

    def _parse_if_tail(self, head_token: Token) -> If:
        """Parse the ``<test>: <block>`` tail of an `if` or `elif` clause.

        ``elif`` desugars to a single nested `If` in ``orelse``, so an arbitrarily
        long chain is a right-leaning spine of `If` nodes. Every consumer treats
        ``orelse`` as an opaque statement list, so no downstream pass needs to
        know which spelling produced it.
        """
        test = self._parse_expr()
        self._expect(TokenKind.COLON)
        self._expect(TokenKind.NEWLINE)
        body = self._parse_block()
        orelse: list[Stmt] = []
        if self._check(TokenKind.ELIF):
            elif_token = self._expect(TokenKind.ELIF)
            orelse = [self._parse_if_tail(elif_token)]
        elif self._match(TokenKind.ELSE):
            self._expect(TokenKind.COLON)
            self._expect(TokenKind.NEWLINE)
            orelse = self._parse_block()
        return If(test=test, body=body, orelse=orelse, **self._span(head_token))

    def _parse_loop_block(self, kind: str) -> list[Stmt]:
        self.loop_stack.append(kind)
        try:
            return self._parse_block()
        finally:
            self.loop_stack.pop()

    def _parse_while(self) -> While:
        while_token = self._expect(TokenKind.WHILE)
        test = self._parse_expr()
        self._expect(TokenKind.COLON)
        self._expect(TokenKind.NEWLINE)
        body = self._parse_loop_block("loop")
        orelse: list[Stmt] = []
        if self._match(TokenKind.ELSE):
            self._expect(TokenKind.COLON)
            self._expect(TokenKind.NEWLINE)
            orelse = self._parse_block()
        return While(
            test=test,
            body=body,
            orelse=orelse,
            **self._span_node(while_token, test),
        )

    def _parse_parallel_block(self) -> ParallelBlock:
        parallel_token = self._expect(TokenKind.PARALLEL)
        self._expect(TokenKind.COLON)
        self._expect(TokenKind.NEWLINE)
        body = self._parse_block()
        return ParallelBlock(body=body, **self._span(parallel_token))

    def _parse_try(self) -> Try:
        try_token = self._expect(TokenKind.TRY)
        self._expect(TokenKind.COLON)
        self._expect(TokenKind.NEWLINE)
        body = self._parse_block()
        handlers: list[ExceptHandler] = []
        while self._match(TokenKind.EXCEPT):
            exc_type: str | None = None
            bind_name: str | None = None
            handler_start = self.tokens[self.pos - 1]
            if self._check(TokenKind.NAME):
                exc_type = self._expect(TokenKind.NAME).value
            if self._match(TokenKind.AS):
                bind_name = self._expect(TokenKind.NAME).value
            self._expect(TokenKind.COLON)
            self._expect(TokenKind.NEWLINE)
            handler_body = self._parse_block()
            handlers.append(
                ExceptHandler(
                    exc_type=exc_type,
                    name=bind_name,
                    body=handler_body,
                    **self._span(handler_start),
                )
            )
        finalbody: list[Stmt] = []
        if self._match(TokenKind.FINALLY):
            self._expect(TokenKind.COLON)
            self._expect(TokenKind.NEWLINE)
            finalbody = self._parse_block()
        return Try(
            body=body,
            handlers=handlers,
            finalbody=finalbody,
            **self._span(try_token),
        )

    def _parse_raise(self) -> Raise:
        raise_token = self._expect(TokenKind.RAISE)
        value: Expr | None = None
        if not self._check(TokenKind.NEWLINE):
            value = self._parse_expr()
        self._expect(TokenKind.NEWLINE)
        if value is not None:
            span = self._span_node(raise_token, value)
        else:
            span = self._span(raise_token)
        return Raise(value=value, **span)

    def _parse_for(self) -> For | ParFor:
        if self._match(TokenKind.PAR):
            return self._parse_par_for_body()
        for_token = self._expect(TokenKind.FOR)
        target_token = self._expect(TokenKind.NAME)
        self._expect(TokenKind.IN)
        iter_expr = self._parse_expr()
        self._expect(TokenKind.COLON)
        self._expect(TokenKind.NEWLINE)
        body = self._parse_loop_block("loop")
        return For(
            target=target_token.value,
            iter_expr=iter_expr,
            body=body,
            **self._span_node(for_token, iter_expr),
        )

    def _parse_par_for_body(self) -> ParFor:
        par_token = self.tokens[self.pos - 1]
        self._expect(TokenKind.FOR)
        target_token = self._expect(TokenKind.NAME)
        self._expect(TokenKind.IN)
        iter_expr = self._parse_expr()
        self._expect(TokenKind.COLON)
        self._expect(TokenKind.NEWLINE)
        body = self._parse_loop_block("par")
        return ParFor(
            target=target_token.value,
            iter_expr=iter_expr,
            body=body,
            **self._span_node(par_token, iter_expr),
        )

    def _parse_spawn_call(self) -> tuple[Expr, list[Expr]]:
        if self._match(TokenKind.FN):
            return self._parse_lambda_expr(), []
        if self._match(TokenKind.LPAREN):
            callee = self._parse_expr()
            self._expect(TokenKind.RPAREN)
        else:
            name_token = self._expect(TokenKind.NAME)
            callee = Name(id=name_token.value, **self._span(name_token))
            if self._match(TokenKind.DOT):
                method_token = self._expect(TokenKind.NAME)
                callee = Attribute(obj=callee, attr=method_token.value, **self._span(name_token))
        if not self._match(TokenKind.LPAREN):
            return callee, []
        args: list[Expr] = []
        if not self._check(TokenKind.RPAREN):
            args.append(self._parse_expr())
            while self._match(TokenKind.COMMA):
                args.append(self._parse_expr())
        self._expect(TokenKind.RPAREN)
        return callee, args

    def _parse_lambda_expr(self) -> LambdaExpr:
        fn_token = self.tokens[self.pos - 1]
        self._expect(TokenKind.LPAREN)
        params: list[Param] = []
        if not self._check(TokenKind.RPAREN):
            params.append(self._parse_param())
            while self._match(TokenKind.COMMA):
                params.append(self._parse_param())
        self._expect(TokenKind.RPAREN)
        self._expect(TokenKind.FAT_ARROW)
        body = self._parse_expr()
        return LambdaExpr(params=params, body=body, **self._span(fn_token))

    def _parse_return(self) -> Return:
        ret_token = self._expect(TokenKind.RETURN)
        if self._check(TokenKind.NEWLINE):
            value = None
        else:
            first = self._parse_expr()
            if self._match(TokenKind.COMMA):
                elements = [first]
                while True:
                    elements.append(self._parse_expr())
                    if not self._match(TokenKind.COMMA):
                        break
                value = TupleExpr(
                    elements=elements,
                    line=getattr(first, "line", ret_token.line),
                    col=getattr(first, "col", ret_token.col),
                    end_line=getattr(elements[-1], "end_line", None)
                    or getattr(elements[-1], "line", None),
                    end_col=getattr(elements[-1], "end_col", None)
                    or getattr(elements[-1], "col", None),
                )
            else:
                value = first
        self._expect(TokenKind.NEWLINE)
        return Return(value=value, **self._span(ret_token))

    def _parse_print(self) -> Print:
        print_token = self._expect(TokenKind.PRINT)
        self._expect(TokenKind.LPAREN)
        value = self._parse_expr()
        self._expect(TokenKind.RPAREN)
        self._expect(TokenKind.NEWLINE)
        return Print(value=value, **self._span_node(print_token, value))

    def _parse_tuple_unpack(self) -> TupleUnpack:
        start_token = self._expect(TokenKind.LPAREN)
        names = [self._expect(TokenKind.NAME).value]
        while self._match(TokenKind.COMMA):
            names.append(self._expect(TokenKind.NAME).value)
        end_token = self._expect(TokenKind.RPAREN)
        self._expect(TokenKind.ASSIGN)
        value = self._parse_expr()
        self._expect(TokenKind.NEWLINE)
        return TupleUnpack(
            names=names,
            value=value,
            line=start_token.line,
            col=start_token.col,
            end_line=getattr(value, "end_line", end_token.line),
            end_col=getattr(value, "end_col", None) or (end_token.col + 1),
        )

    def _parse_borrow_ann_assign(self) -> AnnAssign:
        if self._match(TokenKind.REF):
            borrow = "ref"
        else:
            self._expect(TokenKind.MUT)
            borrow = "mut"
        name_token = self._expect(TokenKind.NAME)
        self._expect(TokenKind.COLON)
        ann_type = self._parse_type_annotation()
        value: Expr | None = None
        if self._match(TokenKind.ASSIGN):
            value = self._parse_expr()
        self._expect(TokenKind.NEWLINE)
        return AnnAssign(
            name=name_token.value,
            type=ann_type,
            value=value,
            borrow=borrow,
            **self._span(name_token),
        )

    def _parse_let_ann_assign(self) -> AnnAssign:
        let_token = self._expect(TokenKind.LET)
        borrow: str | None = None
        if self._match(TokenKind.REF):
            borrow = "ref"
        elif self._match(TokenKind.MUT):
            borrow = "mut"
        name_token = self._expect(TokenKind.NAME)
        self._expect(TokenKind.COLON)
        ann_type = self._parse_type_annotation()
        value: Expr | None = None
        if self._match(TokenKind.ASSIGN):
            value = self._parse_expr()
        self._expect(TokenKind.NEWLINE)
        return AnnAssign(
            name=name_token.value,
            type=ann_type,
            value=value,
            borrow=borrow,
            is_let=True,
            **self._span(let_token),
        )

    def _parse_ann_assign(self) -> AnnAssign:
        name_token = self._expect(TokenKind.NAME)
        self._expect(TokenKind.COLON)
        ann_type = self._parse_type_annotation()
        value: Expr | None = None
        if self._match(TokenKind.ASSIGN):
            value = self._parse_expr()
        self._expect(TokenKind.NEWLINE)
        return AnnAssign(
            name=name_token.value,
            type=ann_type,
            value=value,
            **self._span(name_token),
        )

    def _parse_assign(self) -> Assign:
        name_token = self._expect(TokenKind.NAME)
        self._expect(TokenKind.ASSIGN)
        value = self._parse_expr()
        self._expect(TokenKind.NEWLINE)
        return Assign(name=name_token.value, value=value, **self._span(name_token))

    def _parse_attribute_assign(self) -> AttributeAssign:
        name_token = self._expect(TokenKind.NAME)
        obj = Name(id=name_token.value, **self._span(name_token))
        self._expect(TokenKind.DOT)
        attr_token = self._expect(TokenKind.NAME)
        self._expect(TokenKind.ASSIGN)
        value = self._parse_expr()
        self._expect(TokenKind.NEWLINE)
        return AttributeAssign(
            obj=obj,
            attr=attr_token.value,
            value=value,
            **self._span(name_token),
        )

    def _parse_subscript_assign(self) -> SubscriptAssign:
        target = self._parse_factor()
        target = self._parse_postfix(target, allow_assign=True)
        if not isinstance(target, Subscript):
            token = self._current()
            raise MagicSyntaxError(
                "expected subscript assignment target",
                line=token.line,
                col=token.col,
            )
        self._expect(TokenKind.ASSIGN)
        value = self._parse_expr()
        self._expect(TokenKind.NEWLINE)
        return SubscriptAssign(
            target=target.value,
            index=target.index,
            value=value,
            line=target.line,
            col=target.col,
            end_line=getattr(value, "end_line", None) or getattr(value, "line", None),
            end_col=getattr(value, "end_col", None) or getattr(value, "col", None),
        )

    def _binary_span(self, left: Expr, op_token: Token, right: Expr) -> dict[str, int | None]:
        return {
            "line": getattr(left, "line", op_token.line),
            "col": getattr(left, "col", op_token.col),
            "end_line": getattr(right, "end_line", None) or getattr(right, "line", None),
            "end_col": getattr(right, "end_col", None) or getattr(right, "col", None),
        }

    def _parse_binary_level(
        self,
        operand,
        kinds: dict[TokenKind, str],
    ) -> Expr:
        """Left-associative binary level shared by the arithmetic/bitwise tiers."""
        node = operand()
        while self._check_any(*kinds):
            op_token = self._current()
            self.pos += 1
            right = operand()
            node = BinOp(
                op=kinds[op_token.kind],
                left=node,
                right=right,
                **self._binary_span(node, op_token, right),
            )
        return node

    # Precedence chain, lowest binding first. Each level delegates to the next so
    # that adding a tier is a local change:
    #   expr(ternary) > or > and > not > comparison > | > ^ > & > shift
    #   > +- > */ // % > unary > ** > postfix > atom
    def _parse_expr(self, *, allow_ternary: bool = True) -> Expr:
        node = self._parse_or()
        if not allow_ternary or not self._check(TokenKind.IF):
            return node
        if_token = self._expect(TokenKind.IF)
        test = self._parse_or()
        self._expect(TokenKind.ELSE)
        orelse = self._parse_expr()
        return IfExpr(
            test=test,
            body=node,
            orelse=orelse,
            **self._binary_span(node, if_token, orelse),
        )

    def _parse_or(self) -> Expr:
        node = self._parse_and()
        while self._check(TokenKind.OR):
            op_token = self._expect(TokenKind.OR)
            right = self._parse_and()
            node = BoolOp(
                op="or", left=node, right=right, **self._binary_span(node, op_token, right)
            )
        return node

    def _parse_and(self) -> Expr:
        node = self._parse_not()
        while self._check(TokenKind.AND):
            op_token = self._expect(TokenKind.AND)
            right = self._parse_not()
            node = BoolOp(
                op="and", left=node, right=right, **self._binary_span(node, op_token, right)
            )
        return node

    def _parse_not(self) -> Expr:
        if self._check(TokenKind.NOT):
            not_token = self._expect(TokenKind.NOT)
            operand = self._parse_not()
            return UnaryOp(
                op="not",
                operand=operand,
                line=not_token.line,
                col=not_token.col,
                end_line=getattr(operand, "end_line", None) or getattr(operand, "line", None),
                end_col=getattr(operand, "end_col", None) or getattr(operand, "col", None),
            )
        return self._parse_comparison()

    def _parse_comparison(self) -> Expr:
        node = self._parse_bitor()
        while self._check_any(*_COMPARE_KINDS):
            op_token = self._current()
            self.pos += 1
            right = self._parse_bitor()
            node = Compare(
                op=_COMPARE_KINDS[op_token.kind],
                left=node,
                right=right,
                **self._binary_span(node, op_token, right),
            )
        return node

    def _parse_bitor(self) -> Expr:
        return self._parse_binary_level(self._parse_bitxor, {TokenKind.PIPE: "|"})

    def _parse_bitxor(self) -> Expr:
        return self._parse_binary_level(self._parse_bitand, {TokenKind.CARET: "^"})

    def _parse_bitand(self) -> Expr:
        return self._parse_binary_level(self._parse_shift, {TokenKind.AMP: "&"})

    def _parse_shift(self) -> Expr:
        return self._parse_binary_level(self._parse_add, _SHIFT_KINDS)

    def _parse_add(self) -> Expr:
        return self._parse_binary_level(
            self._parse_term, {TokenKind.PLUS: "+", TokenKind.MINUS: "-"}
        )

    def _parse_term(self) -> Expr:
        return self._parse_binary_level(self._parse_unary, _TERM_KINDS)

    def _parse_unary(self) -> Expr:
        if self._check(TokenKind.MINUS):
            minus_token = self._expect(TokenKind.MINUS)
            operand = self._parse_unary()
            # Negated numeric literals fold so that `-1` stays a single Constant,
            # which several later passes special-case. Everything else keeps the
            # historical `0 - x` shape rather than introducing a new node kind.
            if (
                isinstance(operand, Constant)
                and isinstance(operand.value, (int, float))
                and not isinstance(operand.value, bool)
            ):
                return Constant(
                    value=-operand.value,
                    line=minus_token.line,
                    col=minus_token.col,
                    end_line=getattr(operand, "end_line", None) or minus_token.line,
                    end_col=getattr(operand, "end_col", None) or (minus_token.col + 1),
                )
            return BinOp(
                op="-",
                left=Constant(value=0, line=minus_token.line, col=minus_token.col),
                right=operand,
                line=minus_token.line,
                col=minus_token.col,
                end_line=getattr(operand, "end_line", None) or getattr(operand, "line", None),
                end_col=getattr(operand, "end_col", None) or getattr(operand, "col", None),
            )
        if self._check(TokenKind.TILDE):
            tilde_token = self._expect(TokenKind.TILDE)
            operand = self._parse_unary()
            return UnaryOp(
                op="~",
                operand=operand,
                line=tilde_token.line,
                col=tilde_token.col,
                end_line=getattr(operand, "end_line", None) or getattr(operand, "line", None),
                end_col=getattr(operand, "end_col", None) or getattr(operand, "col", None),
            )
        return self._parse_power()

    def _parse_power(self) -> Expr:
        base = self._parse_atom()
        if self._check(TokenKind.DOUBLESTAR):
            op_token = self._expect(TokenKind.DOUBLESTAR)
            # Right-associative, and the exponent re-enters unary so that
            # `2 ** -1` and `2 ** 3 ** 2` both parse the Python way.
            exponent = self._parse_unary()
            return BinOp(
                op="**",
                left=base,
                right=exponent,
                **self._binary_span(base, op_token, exponent),
            )
        return base

    def _parse_call_arguments(self) -> tuple[list[Expr], list[tuple[str, Expr]]]:
        """Parse a parenthesised argument list, splitting positional from keyword."""
        args: list[Expr] = []
        kwargs: list[tuple[str, Expr]] = []
        if self._check(TokenKind.RPAREN):
            return args, kwargs
        while True:
            if self._check(TokenKind.NAME) and self._peek_kind(1) == TokenKind.ASSIGN:
                name_token = self._expect(TokenKind.NAME)
                self._expect(TokenKind.ASSIGN)
                kwargs.append((name_token.value, self._parse_expr()))
            else:
                if kwargs:
                    token = self._current()
                    raise MagicSyntaxError(
                        "positional argument follows keyword argument",
                        line=token.line,
                        col=token.col,
                    )
                args.append(self._parse_expr())
            if not self._match(TokenKind.COMMA):
                break
        return args, kwargs

    def _parse_positional_arguments(self, what: str) -> list[Expr]:
        args, kwargs = self._parse_call_arguments()
        if kwargs:
            token = self._current()
            raise MagicSyntaxError(
                f"keyword arguments are not supported for {what}",
                line=token.line,
                col=token.col,
            )
        return args

    def _parse_atom(self) -> Expr:
        """Parse a primary expression, always continuing into the postfix chain.

        Every branch funnels through :meth:`_parse_postfix`. Skipping it for the
        direct-call branches is what used to make `f().x`, `f()[0]`, `"ab".len()`
        and `f()? + 1` hard syntax errors.
        """
        if self._match(TokenKind.LBRACKET):
            return self._parse_postfix(self._parse_list_or_comprehension())
        if self._match(TokenKind.STRING):
            token = self.tokens[self.pos - 1]
            return self._parse_postfix(Constant(value=token.value, **self._span(token)))
        if self._match(TokenKind.FSTRING):
            token = self.tokens[self.pos - 1]
            return self._parse_postfix(self._parse_fstring(token))
        if self._match(TokenKind.FLOAT):
            token = self.tokens[self.pos - 1]
            return self._parse_postfix(Constant(value=float(token.value), **self._span(token)))
        if self._match(TokenKind.NUMBER):
            token = self.tokens[self.pos - 1]
            return self._parse_postfix(Constant(value=int(token.value), **self._span(token)))
        if self._match(TokenKind.TRUE):
            token = self.tokens[self.pos - 1]
            return self._parse_postfix(Constant(value=True, **self._span(token)))
        if self._match(TokenKind.FALSE):
            token = self.tokens[self.pos - 1]
            return self._parse_postfix(Constant(value=False, **self._span(token)))
        if self._match(TokenKind.SUPER):
            super_token = self.tokens[self.pos - 1]
            self._expect(TokenKind.LPAREN)
            self._expect(TokenKind.RPAREN)
            node: Expr = SuperCall(**self._span(super_token))
            return self._parse_postfix(node)
        if self._match(TokenKind.AWAIT):
            await_token = self.tokens[self.pos - 1]
            value = self._parse_atom()
            return Await(value=value, **self._span(await_token))
        if self._match(TokenKind.SPAWN):
            spawn_token = self.tokens[self.pos - 1]
            callee, args = self._parse_spawn_call()
            return SpawnExpr(callee=callee, args=args, **self._span(spawn_token))
        if self._match(TokenKind.FN):
            return self._parse_lambda_expr()
        if self._match(TokenKind.RANGE):
            range_token = self.tokens[self.pos - 1]
            self._expect(TokenKind.LPAREN)
            args = self._parse_positional_arguments("range()")
            self._expect(TokenKind.RPAREN)
            return self._parse_postfix(
                Call(func="range", args=args, **self._span(range_token))
            )
        if self._match(TokenKind.TYPE):
            type_token = self.tokens[self.pos - 1]
            if self._match(TokenKind.LPAREN):
                args = self._parse_positional_arguments("type()")
                self._expect(TokenKind.RPAREN)
                return self._parse_postfix(
                    Call(func="type", args=args, **self._span(type_token))
                )
            node = Name(id="type", **self._span(type_token))
            return self._parse_postfix(node)
        if self._match(TokenKind.NAME):
            name_token = self.tokens[self.pos - 1]
            generic_call = self._try_parse_generic_instantiate(name_token.value, name_token)
            if generic_call is not None:
                return self._parse_postfix(generic_call)
            if self._match(TokenKind.LPAREN):
                args, kwargs = self._parse_call_arguments()
                self._expect(TokenKind.RPAREN)
                return self._parse_postfix(
                    Call(
                        func=name_token.value,
                        args=args,
                        kwargs=kwargs,
                        **self._span(name_token),
                    )
                )
            if self._match(TokenKind.BANG):
                self._expect(TokenKind.LPAREN)
                args = self._parse_positional_arguments("macro calls")
                end = self._expect(TokenKind.RPAREN)
                return self._parse_postfix(
                    MacroCall(name=name_token.value, args=args, **self._span(name_token, end=end))
                )
            node = Name(id=name_token.value, **self._span(name_token))
            return self._parse_postfix(node)
        if self._match(TokenKind.LPAREN):
            start_token = self.tokens[self.pos - 1]
            first = self._parse_expr()
            if self._match(TokenKind.COMMA):
                elements = [first]
                while True:
                    elements.append(self._parse_expr())
                    if not self._match(TokenKind.COMMA):
                        break
                end_token = self._expect(TokenKind.RPAREN)
                end_line = end_token.line
                end_col = end_token.col + 1
                if elements:
                    end_line = getattr(elements[-1], "end_line", None) or end_line
                    end_col = getattr(elements[-1], "end_col", None) or end_col
                return self._parse_postfix(
                    TupleExpr(
                        elements=elements,
                        line=start_token.line,
                        col=start_token.col,
                        end_line=end_token.line,
                        end_col=end_token.col + 1,
                    )
                )
            self._expect(TokenKind.RPAREN)
            return self._parse_postfix(first)

        token = self._current()
        raise MagicSyntaxError(
            f"expected expression, got {token.kind.name}",
            line=token.line,
            col=token.col,
        )

    # `_parse_factor` is the historical name for the primary-expression level.
    _parse_factor = _parse_atom

    def _parse_list_or_comprehension(self) -> Expr:
        """Parse the body of a `[...]` literal or comprehension (bracket consumed)."""
        start_token = self.tokens[self.pos - 1]
        if self._check(TokenKind.RBRACKET):
            end_token = self._expect(TokenKind.RBRACKET)
            return ListLiteral(
                elements=[],
                line=start_token.line,
                col=start_token.col,
                end_line=end_token.line,
                end_col=end_token.col + 1,
            )
        first = self._parse_expr()
        if self._check(TokenKind.FOR):
            self._expect(TokenKind.FOR)
            target_token = self._expect(TokenKind.NAME)
            self._expect(TokenKind.IN)
            # A bare ternary here would swallow the `if` filter, so the iterable
            # and the filter both stop below the conditional level.
            iter_expr = self._parse_expr(allow_ternary=False)
            condition: Expr | None = None
            if self._match(TokenKind.IF):
                condition = self._parse_or()
            end_token = self._expect(TokenKind.RBRACKET)
            return ListComp(
                element=first,
                target=target_token.value,
                iter_expr=iter_expr,
                condition=condition,
                line=start_token.line,
                col=start_token.col,
                end_line=end_token.line,
                end_col=end_token.col + 1,
            )
        elements = [first]
        while self._match(TokenKind.COMMA):
            elements.append(self._parse_expr())
        end_token = self._expect(TokenKind.RBRACKET)
        end_line = getattr(elements[-1], "end_line", None) or end_token.line
        end_col = getattr(elements[-1], "end_col", None) or (end_token.col + 1)
        return ListLiteral(
            elements=elements,
            line=start_token.line,
            col=start_token.col,
            end_line=end_line,
            end_col=end_col,
        )

    def _parse_fstring(self, token: Token) -> FormattedString:
        """Split an f-string body into literal text and embedded expressions."""
        from magic.lexer import decode_escapes, lex

        text = token.value
        parts: list[str | Expr] = []
        literal: list[str] = []
        index = 0

        def flush() -> None:
            if literal:
                parts.append(decode_escapes("".join(literal), token.line, token.col))
                literal.clear()

        while index < len(text):
            ch = text[index]
            if ch == "{":
                if text.startswith("{{", index):
                    literal.append("{")
                    index += 2
                    continue
                depth = 1
                cursor = index + 1
                while cursor < len(text):
                    if text[cursor] == "{":
                        depth += 1
                    elif text[cursor] == "}":
                        depth -= 1
                        if depth == 0:
                            break
                    cursor += 1
                if depth != 0:
                    raise MagicSyntaxError(
                        "unterminated `{` in f-string", line=token.line, col=token.col
                    )
                inner = text[index + 1 : cursor]
                self._reject_fstring_format_spec(inner, token)
                if not inner.strip():
                    raise MagicSyntaxError(
                        "empty expression in f-string", line=token.line, col=token.col
                    )
                sub_parser = Parser(lex(f"{inner}\n"), source_file=self.source_file)
                hole = sub_parser._parse_expr()
                if not sub_parser._check(TokenKind.NEWLINE):
                    raise MagicSyntaxError(
                        f"invalid expression in f-string: {inner!r}",
                        line=token.line,
                        col=token.col,
                    )
                # The sub-parser numbered its spans against the hole text, so
                # retarget the top-level node at the f-string itself. Nodes nested
                # inside the hole keep their relative offsets.
                hole.line = token.line
                hole.col = token.col
                hole.end_line = token.line
                hole.end_col = token.col + len(text) + 3
                flush()
                parts.append(hole)
                index = cursor + 1
                continue
            if ch == "}":
                if text.startswith("}}", index):
                    literal.append("}")
                    index += 2
                    continue
                raise MagicSyntaxError(
                    "single `}` in f-string; write `}}` for a literal brace",
                    line=token.line,
                    col=token.col,
                )
            literal.append(ch)
            index += 1
        flush()
        return FormattedString(parts=parts, **self._span(token))

    def _reject_fstring_format_spec(self, inner: str, token: Token) -> None:
        """Report format specifiers and conversions instead of ignoring them."""
        depth = 0
        quote: str | None = None
        index = 0
        while index < len(inner):
            ch = inner[index]
            if quote is not None:
                if ch == "\\":
                    index += 2
                    continue
                if ch == quote:
                    quote = None
                index += 1
                continue
            if ch in "\"'":
                quote = ch
            elif ch in "([":
                depth += 1
            elif ch in ")]":
                depth -= 1
            elif depth == 0 and ch == ":":
                raise MagicSyntaxError(
                    "f-string format specifiers are not supported yet",
                    line=token.line,
                    col=token.col,
                )
            elif (
                depth == 0
                and ch == "!"
                and index + 1 < len(inner)
                and inner[index + 1] in "rsa"
                and index + 2 == len(inner)
            ):
                raise MagicSyntaxError(
                    "f-string conversions (!r/!s/!a) are not supported yet",
                    line=token.line,
                    col=token.col,
                )
            index += 1

    def _parse_subscript_or_slice(self, node: Expr) -> Expr:
        """Parse `[...]` after ``node`` as either an index or a slice (bracket consumed)."""
        lower: Expr | None = None
        if not self._check(TokenKind.COLON):
            lower = self._parse_expr()
        if not self._check(TokenKind.COLON):
            end_token = self._expect(TokenKind.RBRACKET)
            assert lower is not None
            return Subscript(
                value=node,
                index=lower,
                line=getattr(node, "line", None),
                col=getattr(node, "col", None),
                end_line=end_token.line,
                end_col=end_token.col + 1,
            )
        self._expect(TokenKind.COLON)
        upper: Expr | None = None
        if not self._check_any(TokenKind.RBRACKET, TokenKind.COLON):
            upper = self._parse_expr()
        step: Expr | None = None
        if self._match(TokenKind.COLON) and not self._check(TokenKind.RBRACKET):
            step = self._parse_expr()
        end_token = self._expect(TokenKind.RBRACKET)
        return SliceExpr(
            value=node,
            lower=lower,
            upper=upper,
            step=step,
            line=getattr(node, "line", None),
            col=getattr(node, "col", None),
            end_line=end_token.line,
            end_col=end_token.col + 1,
        )

    def _parse_postfix(self, node: Expr, *, allow_assign: bool = False) -> Expr:
        while True:
            if self._match(TokenKind.LBRACKET):
                node = self._parse_subscript_or_slice(node)
                if allow_assign:
                    return node
                continue
            if self._match(TokenKind.LPAREN):
                args = self._parse_positional_arguments("indirect calls")
                end_token = self._expect(TokenKind.RPAREN)
                if isinstance(node, SuperCall):
                    raise MagicSyntaxError(
                        "super() must be followed by a method name",
                        line=self._current().line,
                        col=self._current().col,
                    )
                if isinstance(node, MethodCall):
                    raise MagicSyntaxError(
                        "unexpected call after method call",
                        line=self._current().line,
                        col=self._current().col,
                    )
                node = CallExpr(
                    callee=node,
                    args=args,
                    line=getattr(node, "line", None),
                    col=getattr(node, "col", None),
                    end_line=end_token.line,
                    end_col=end_token.col + 1,
                )
                continue
            if self._match(TokenKind.QUESTION):
                node = TryExpr(
                    value=node,
                    line=getattr(node, "line", None),
                    col=getattr(node, "col", None),
                    end_line=getattr(node, "end_line", None),
                    end_col=getattr(node, "end_col", None),
                )
                continue
            if not self._match(TokenKind.DOT):
                break
            attr_token = self._parse_symbol_name()
            attr = attr_token.value
            if isinstance(node, Name) and attr in GENERIC_MAP_TEMPLATES:
                generic_call = self._try_parse_generic_instantiate(
                    f"{node.id}__{attr}", attr_token
                )
                if generic_call is not None:
                    node = generic_call
                    continue
            if self._match(TokenKind.LPAREN):
                args = self._parse_positional_arguments("method calls")
                end_token = self._expect(TokenKind.RPAREN)
                if isinstance(node, SuperCall):
                    node = SuperCall(
                        method=attr,
                        args=args,
                        line=getattr(node, "line", attr_token.line),
                        col=getattr(node, "col", attr_token.col),
                        end_line=end_token.line,
                        end_col=end_token.col + 1,
                    )
                else:
                    node = MethodCall(
                        obj=node,
                        method=attr,
                        args=args,
                        line=getattr(node, "line", attr_token.line),
                        col=getattr(node, "col", attr_token.col),
                        end_line=end_token.line,
                        end_col=end_token.col + 1,
                    )
            else:
                node = Attribute(
                    obj=node,
                    attr=attr,
                    line=getattr(node, "line", attr_token.line),
                    col=getattr(node, "col", attr_token.col),
                    end_line=attr_token.line,
                    end_col=attr_token.col + max(len(attr_token.value), 1),
                )
        return node

    def _peek_kind(self, offset: int) -> TokenKind | None:
        index = self.pos + offset
        if index >= len(self.tokens):
            return None
        return self.tokens[index].kind

    def _current(self) -> Token:
        return self.tokens[self.pos]

    def _check(self, kind: TokenKind) -> bool:
        return self.pos < len(self.tokens) and self.tokens[self.pos].kind == kind

    def _match(self, *kinds: TokenKind) -> bool:
        if self._check_any(*kinds):
            self.pos += 1
            return True
        return False

    def _check_any(self, *kinds: TokenKind) -> bool:
        return self.pos < len(self.tokens) and self.tokens[self.pos].kind in kinds

    def _expect(self, kind: TokenKind) -> Token:
        if not self._check(kind):
            token = self._current()
            raise MagicSyntaxError(
                f"expected {kind.name}, got {token.kind.name}",
                line=token.line,
                col=token.col,
            )
        token = self.tokens[self.pos]
        self.pos += 1
        return token

    def _skip_newlines(self) -> None:
        while self._match(TokenKind.NEWLINE):
            pass


def parse_source(
    source: str,
    *,
    source_file: str | None = None,
    recover: bool = False,
) -> ParseResult:
    """Parse Magic source, optionally collecting syntax diagnostics."""
    from magic.lexer import lex

    tokens = lex(source)
    collector = DiagnosticCollector(file=source_file) if recover else None
    parser = Parser(
        tokens,
        source_file=source_file,
        recover=recover,
        diagnostics=collector,
    )
    program = parser.parse()
    return ParseResult(program=program, diagnostics=collector.diagnostics if collector else [])
