"""Multi-file module loading and program merging for Magic."""

from __future__ import annotations

import hashlib
import os
from collections.abc import Callable
from dataclasses import dataclass, field, fields, is_dataclass, replace
from pathlib import Path
from typing import Any

from magic.ast_nodes import (
    Call,
    CallExpr,
    ClassDef,
    ConstDecl,
    EnumDef,
    ExceptHandler,
    ExternFnDef,
    FunctionDef,
    GenericInstantiate,
    ImplDef,
    Import,
    MacroDef,
    Name,
    Program,
    SpawnExpr,
    StaticDecl,
    TraitDef,
    TypeAlias,
    UnsafeImpl,
)
from magic.builtins import BUILTIN_FUNCTIONS
from magic.errors import MagicCompileError
from magic.lexer import lex
from magic.macro_expand import scoped_template_bindings, template_binding_names
from magic.numeric import is_cast_function
from magic.parser import Parser
from magic.types import EnumType, GenericClassType, ListType, TypeParam

STDLIB_DIR = Path(__file__).resolve().parent / "stdlib"


def module_symbol_name(module_name: str, symbol: str) -> str:
    """Mangle an exported symbol from a module."""
    return f"{module_name}__{symbol}"


#: Fields holding a *module-scoped* symbol name — a class or free function owned
#: by the module being merged — which therefore has to pick up the `{module}__`
#: prefix. Anything not listed here is rebuilt structurally and left alone, and
#: that is what keeps local variables, method names, field names, trait names and
#: enum variant names intact.
_SCOPED_NAME_FIELDS: dict[type, tuple[str, ...]] = {
    Call: ("func",),
    GenericInstantiate: ("name",),
    ClassDef: ("name", "base_classes"),
    ImplDef: ("class_name",),
    UnsafeImpl: ("type_name",),
    ExceptHandler: ("exc_type",),
    TypeParam: ("name",),
    GenericClassType: ("name",),
    ListType: ("element_class",),
}

#: Dict-valued fields whose *values* are type annotations. Dicts are otherwise
#: skipped, because their keys are field names, associated-type names or trait
#: names, none of which are module-scoped.
_ANNOTATION_VALUE_DICTS: dict[type, tuple[str, ...]] = {
    ImplDef: ("associated_types",),
    TraitDef: ("associated_types",),
}

#: Fields holding a callee expression. A bare ``Name`` in one of these is a
#: symbol reference rather than a local, so it follows the prefix.
_CALLEE_FIELDS: dict[type, str] = {CallExpr: "callee", SpawnExpr: "callee"}

#: Call names the type checker and code generator intercept by spelling, before
#: any function table is consulted. ``BUILTIN_FUNCTIONS`` and the cast functions
#: are looked up from their own modules; these are the ones written out
#: literally in the checker.
_INTERCEPTED_CALL_NAMES = frozenset(
    {"len", "append", "type", "isinstance", "typeid", "Some", "None", "Ok", "Err"}
)


def _shadows_builtin_call(name: str) -> bool:
    """True when a bare call to ``name`` can never reach a module's function.

    ``magic/stdlib/str.magic`` defines ``def len(ref s: str)`` *and* calls the
    builtin ``len(parts)`` on a list. Both spellings mean what they mean in the
    entry module too, where a user ``def len`` is equally unreachable by a bare
    call, so a module gets the same rule: the definition is still exported as
    ``str__len``, but references are left for the checker to intercept.
    """
    return (
        name in _INTERCEPTED_CALL_NAMES
        or name in BUILTIN_FUNCTIONS
        or is_cast_function(name)
    )


def _apply_rename(value: Any, rename: dict[str, str]) -> Any:
    if isinstance(value, str):
        return rename.get(value, value)
    if isinstance(value, list):
        return [rename.get(item, item) for item in value]
    return value


def _rewrite_scoped_names(
    node: Any, rename: dict[str, str], template_locals: set[str] | None = None,
) -> Any:
    """Rebuild ``node``, applying ``rename`` at every module-scoped name field.

    Driven by :data:`_SCOPED_NAME_FIELDS` rather than by a per-node-type branch
    so that a newly added AST node cannot quietly stop being rewritten. Nodes are
    copied through :func:`dataclasses.replace`, which also preserves the fields a
    hand-written copy tends to forget (spans, ``field_not_send``,
    ``type_param_bounds``, operator overloads).
    """
    if isinstance(node, list):
        return [_rewrite_scoped_names(item, rename, template_locals) for item in node]
    if isinstance(node, tuple):
        return tuple(_rewrite_scoped_names(item, rename, template_locals) for item in node)
    if not is_dataclass(node) or isinstance(node, type):
        return node

    # A generic parameter shadows a same-named class for the whole declaration:
    # in `impl[T: Send] Trait for T` the target is the parameter, not a type.
    type_params = getattr(node, "type_params", None)
    if type_params:
        rename = {
            name: mangled for name, mangled in rename.items() if name not in type_params
        }

    if isinstance(node, MacroDef):
        template_locals = set(node.params) | template_binding_names(node)
    if template_locals is not None:
        local_names, body_fields = scoped_template_bindings(node)
    else:
        local_names, body_fields = set(), frozenset()

    scoped = _SCOPED_NAME_FIELDS.get(type(node), ())
    annotation_dicts = _ANNOTATION_VALUE_DICTS.get(type(node), ())
    callee_field = _CALLEE_FIELDS.get(type(node))
    changes: dict[str, Any] = {}
    for node_field in fields(node):
        value = getattr(node, node_field.name)
        # A caller-supplied callable or a template-local closure is not a
        # reference to a same-named module function.
        if template_locals is not None:
            local_calls = template_locals | local_names if node_field.name in body_fields else template_locals
        else:
            local_calls = None
        if node_field.name in scoped:
            if isinstance(node, Call) and isinstance(value, str) and value in (local_calls or ()):
                continue
            changes[node_field.name] = _apply_rename(value, rename)
        elif node_field.name in annotation_dicts:
            changes[node_field.name] = {
                key: _rewrite_scoped_names(item, rename, local_calls) for key, item in value.items()
            }
        elif node_field.name == callee_field and isinstance(value, Name):
            if value.id not in (local_calls or ()):
                changes[node_field.name] = replace(value, id=rename.get(value.id, value.id))
        elif isinstance(value, (list, tuple)) or is_dataclass(value):
            changes[node_field.name] = _rewrite_scoped_names(value, rename, local_calls)
    return replace(node, **changes) if changes else node


#: Declaration kinds the rest of the compiler keys by their bare name, grouped by
#: the table they end up in. Two modules cannot both own one of these names, and
#: there is no per-module spelling to fall back on, so a clash is an error rather
#: than a silent collapse of two declarations into one.
_SHARED_NAMESPACE_HINTS: dict[str, str] = {
    "type": (
        "`enum` and `type` names both become entries in the merged program's "
        "type table, which is keyed by the bare name"
    ),
    "trait": "trait names are keyed by the bare name in the merged program",
    "global": "`const` and `static` names are keyed by the bare name",
    "macro": "macro names are keyed by the bare name",
}


@dataclass
class _MergeState:
    """Accumulator for :meth:`ModuleLoader.merge`.

    One field per declaration bucket of :class:`~magic.ast_nodes.Program` (see
    ``magic.ast_walk.TOP_LEVEL_BUCKETS``) plus the derived metadata tables, so
    that adding a bucket to ``Program`` without adding it here is visible.
    """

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

    dyn_impl_map: dict[str, list[str]] = field(default_factory=dict)
    enum_types: dict[str, EnumType] = field(default_factory=dict)
    trait_impls: set[tuple[str, str]] = field(default_factory=set)
    trait_assoc_defs: dict[str, tuple[str, ...]] = field(default_factory=dict)
    trait_assoc_impls: dict[tuple[str, str], dict[str, Any]] = field(default_factory=dict)
    blanket_trait_impls: dict[tuple[str, str], ImplDef] = field(default_factory=dict)
    blanket_impl_templates: list[ImplDef] = field(default_factory=list)

    #: (namespace, name) -> (owning module, declaration kind)
    owners: dict[tuple[str, str], tuple[str, str]] = field(default_factory=dict)
    externs_by_name: dict[str, ExternFnDef] = field(default_factory=dict)

    def claim(self, namespace: str, name: str, kind: str, module_name: str) -> None:
        key = (namespace, name)
        previous = self.owners.get(key)
        if previous is None:
            self.owners[key] = (module_name, kind)
            return
        previous_module, previous_kind = previous
        if previous_module == module_name and previous_kind == kind:
            return
        first = f"{previous_kind} in `{previous_module}`"
        second = f"{kind} in `{module_name}`"
        raise MagicCompileError(
            f"`{name}` is declared twice after merging: {first} and {second}. "
            f"{_SHARED_NAMESPACE_HINTS[namespace]}, so one of them has to be "
            f"renamed; unlike a class or a function there is no per-module "
            f"spelling to disambiguate them."
        )


def default_search_paths(
    current_dir: Path,
    *,
    extra_paths: list[Path] | None = None,
    project_root: Path | None = None,
) -> list[Path]:
    """Return module search paths: current dir, project src, stdlib, MAGICPATH, extras."""
    paths = [current_dir.resolve()]
    if project_root is not None:
        src_dir = (project_root / "src").resolve()
        if src_dir.is_dir() and src_dir not in paths:
            paths.append(src_dir)
    paths.append(STDLIB_DIR.resolve())
    magicpath = os.environ.get("MAGICPATH")
    if magicpath:
        for entry in magicpath.split(os.pathsep):
            if entry:
                resolved = Path(entry).resolve()
                if resolved not in paths:
                    paths.append(resolved)
    if extra_paths:
        for entry in extra_paths:
            resolved = entry.resolve()
            if resolved not in paths:
                paths.append(resolved)
    return paths


@dataclass
class LoadedModule:
    name: str
    path: Path
    program: Program
    imports: dict[str, LoadedModule] = field(default_factory=dict)
    source_digest: str = ""


class ModuleLoader:
    """Load and merge Magic modules from the filesystem."""

    def __init__(
        self,
        search_paths: list[Path] | None = None,
        package_map: dict[str, Path] | None = None,
        parse_module: Callable[[str, str], Program] | None = None,
    ):
        self.search_paths = [path.resolve() for path in (search_paths or [])]
        self.package_map = {name: path.resolve() for name, path in (package_map or {}).items()}
        self._cache: dict[str, LoadedModule] = {}
        self._loading: set[str] = set()
        self._loading_stack: list[str] = []
        self._parse_module = parse_module

    def load(self, path: Path) -> LoadedModule:
        resolved = path.resolve()
        cache_key = str(resolved)
        if cache_key in self._cache:
            return self._cache[cache_key]
        if cache_key in self._loading:
            cycle = " -> ".join(self._loading_stack + [str(resolved)])
            raise MagicCompileError(f"circular import detected: {cycle}")

        self._loading.add(cache_key)
        self._loading_stack.append(str(resolved))
        try:
            payload = resolved.read_bytes()
            digest = hashlib.sha256(payload).hexdigest()
            source = payload.decode("utf-8")
            program = (
                self._parse_module(source, digest) if self._parse_module is not None
                else Parser(lex(source)).parse()
            )
            imports: dict[str, LoadedModule] = {}
            for import_stmt in program.imports:
                dep_path = self._resolve_module_path(import_stmt.module, resolved.parent)
                dep = self.load(dep_path)
                if import_stmt.names is None and not import_stmt.star:
                    alias = import_stmt.alias or import_stmt.module
                    imports[alias] = dep
                else:
                    imports[import_stmt.module] = dep

            logical_name = self._logical_module_name(resolved, resolved.stem)
            loaded = LoadedModule(
                name=logical_name,
                path=resolved,
                program=program,
                imports=imports,
                source_digest=digest,
            )
            self._cache[cache_key] = loaded
            return loaded
        finally:
            self._loading.discard(cache_key)
            if self._loading_stack and self._loading_stack[-1] == str(resolved):
                self._loading_stack.pop()

    def _import_target(self, mod: LoadedModule, import_stmt: Import) -> LoadedModule | None:
        """The module an import statement refers to, as recorded by load()."""
        if import_stmt.names is not None or import_stmt.star:
            return mod.imports.get(import_stmt.module)
        return mod.imports.get(import_stmt.alias or import_stmt.module)

    def _merged_imports(self, entry: LoadedModule) -> list[Import]:
        """Re-express every module's imports against the merged flat namespace.

        Merging mangles a dependency's exports to `<logical name>__<symbol>`, so
        an import written inside that dependency has to name the logical module
        rather than the spelling used on disk. Propagating dependency imports is
        what lets a package be internally modular; without it a module can only
        use `other.f()` when the entry module happens to import `other` too.

        The merged program has a single import namespace, so a local alias that
        two modules point at different targets cannot be represented. That is
        reported instead of silently binding to whichever module was merged
        first.
        """
        merged: list[Import] = []
        module_aliases: dict[str, str] = {}
        from_bindings: dict[str, str] = {}
        seen: set[str] = set()

        def visit(mod: LoadedModule) -> None:
            if mod.name in seen:
                return
            seen.add(mod.name)
            for import_stmt in mod.program.imports:
                target = self._import_target(mod, import_stmt)
                if target is None:
                    merged.append(import_stmt)
                    continue
                if import_stmt.names is not None or import_stmt.star:
                    self._merge_from_import(
                        merged, from_bindings, mod, import_stmt, target
                    )
                else:
                    self._merge_plain_import(
                        merged, module_aliases, mod, import_stmt, target
                    )
            for dep in mod.imports.values():
                visit(dep)

        # The entry module is visited first so its aliases win any ordering race.
        visit(entry)
        return merged

    def _merge_plain_import(
        self,
        merged: list[Import],
        module_aliases: dict[str, str],
        mod: LoadedModule,
        import_stmt: Import,
        target: LoadedModule,
    ) -> None:
        local = import_stmt.alias or import_stmt.module
        previous = module_aliases.get(local)
        if previous == target.name:
            return
        if previous is not None:
            raise MagicCompileError(
                f"module alias `{local}` is ambiguous after merging: "
                f"`{mod.path.name}` imports `{target.name}` but `{previous}` is "
                f"already bound to that name. Import one of them under a "
                f"different alias, e.g. `import {target.name} as {target.name}`."
            )
        module_aliases[local] = target.name
        merged.append(
            Import(
                module=target.name,
                alias=local,
                line=import_stmt.line,
                col=import_stmt.col,
                end_line=import_stmt.end_line,
                end_col=import_stmt.end_col,
            )
        )

    def _merge_from_import(
        self,
        merged: list[Import],
        from_bindings: dict[str, str],
        mod: LoadedModule,
        import_stmt: Import,
        target: LoadedModule,
    ) -> None:
        if import_stmt.star:
            # Star imports bind whatever the merged program defines under the
            # module prefix, so emitting one per module is enough.
            key = f"*{target.name}"
            if key in from_bindings:
                return
            from_bindings[key] = target.name
            merged.append(
                Import(
                    module=target.name,
                    star=True,
                    line=import_stmt.line,
                    col=import_stmt.col,
                    end_line=import_stmt.end_line,
                    end_col=import_stmt.end_col,
                )
            )
            return

        names: list[tuple[str, str | None]] = []
        for name, alias in import_stmt.names or []:
            local = alias or name
            mangled = module_symbol_name(target.name, name)
            previous = from_bindings.get(local)
            if previous == mangled:
                continue
            if previous is not None:
                raise MagicCompileError(
                    f"imported name `{local}` is ambiguous after merging: "
                    f"`{mod.path.name}` imports `{mangled}` but `{previous}` is "
                    f"already bound to that name. Import one of them under a "
                    f"different alias."
                )
            from_bindings[local] = mangled
            names.append((name, alias))
        if not names:
            return
        merged.append(
            Import(
                module=target.name,
                names=names,
                line=import_stmt.line,
                col=import_stmt.col,
                end_line=import_stmt.end_line,
                end_col=import_stmt.end_col,
            )
        )

    def merge(self, entry: LoadedModule) -> Program:
        """Merge the entry module and its dependencies into one program.

        Every declaration bucket of :class:`~magic.ast_nodes.Program` has to be
        carried across. A forgotten bucket does not fail loudly: the declaration
        simply disappears and the user sees `unknown type: Status` from the type
        checker, with nothing pointing at the merger. ``_MergeState`` mirrors
        ``Program`` field for field so that the omission is visible here instead.

        Mangling follows what the rest of the compiler can actually address per
        module:

        * **Classes and free functions** take a ``{module}__`` prefix. That is
          the same spelling the parser already produces for a dotted type path —
          ``util.Point`` parses straight to ``TypeParam("util__Point")`` — so the
          two agree, and a module's own references to its classes are rewritten
          to match.
        * **Type-level names** (``enum``, ``trait``, ``type`` alias) and
          module-level **globals** (``const``, ``static``, ``macro``) are merged
          unmangled, because ``enum_types``, ``trait_impls``, ``type_aliases`` and
          the constant tables are all keyed by the bare name throughout the
          compiler. Mangling them would need every lookup, pattern and annotation
          in the type checker and code generator to learn a module-qualified
          form; merging them flat and reporting a cross-module clash keeps two
          distinct types from silently collapsing into one.
        * **``extern fn`` names are C symbols**, so they are never mangled. Two
          modules declaring the same one identically mean the same function and
          are deduplicated; conflicting declarations are an error.

        Only the entry module's ``top_level`` statements run: Magic has no module
        initializer, so a dependency's top-level code is deliberately not
        executed.
        """
        merged_imports: list[Import] = self._merged_imports(entry)
        state = _MergeState()
        seen_modules: set[str] = set()

        def add_module(mod: LoadedModule, *, is_entry: bool) -> None:
            if mod.name in seen_modules:
                return
            seen_modules.add(mod.name)
            for dep in mod.imports.values():
                add_module(dep, is_entry=False)
            self._merge_module(state, mod, is_entry=is_entry)

        add_module(entry, is_entry=True)
        return Program(
            source_file=entry.program.source_file,
            imports=merged_imports,
            type_aliases=state.type_aliases,
            constants=state.constants,
            statics=state.statics,
            macros=state.macros,
            enums=state.enums,
            traits=state.traits,
            impls=state.impls,
            unsafe_impls=state.unsafe_impls,
            extern_functions=state.extern_functions,
            classes=state.classes,
            functions=state.functions,
            top_level=list(entry.program.top_level),
            dyn_impl_map=state.dyn_impl_map,
            enum_types=state.enum_types,
            trait_impls=state.trait_impls,
            trait_assoc_defs=state.trait_assoc_defs,
            trait_assoc_impls=state.trait_assoc_impls,
            blanket_trait_impls=state.blanket_trait_impls,
            blanket_impl_templates=state.blanket_impl_templates,
        )

    def _merge_module(self, state: _MergeState, mod: LoadedModule, *, is_entry: bool) -> None:
        program = mod.program
        prefix = "" if is_entry else f"{mod.name}__"
        rename: dict[str, str] = {}
        exported: dict[str, str] = {}
        if prefix:
            for class_def in program.classes:
                rename[class_def.name] = f"{prefix}{class_def.name}"
            for function in program.functions:
                mangled = f"{prefix}{function.name}"
                exported[function.name] = mangled
                if not _shadows_builtin_call(function.name):
                    rename[function.name] = mangled

        def rewrite(node):
            return _rewrite_scoped_names(node, rename) if rename else node

        state.classes.extend(rewrite(class_def) for class_def in program.classes)
        for function in program.functions:
            rewritten = rewrite(function)
            if prefix:
                rewritten = replace(rewritten, name=exported[function.name])
            state.functions.append(rewritten)

        # `impl` and `unsafe impl` name a trait (flat) and a target type (scoped),
        # so the target has to be rewritten or `trait_lower` will not find the
        # class it is supposed to merge the methods into.
        state.impls.extend(rewrite(impl) for impl in program.impls)
        state.unsafe_impls.extend(rewrite(unsafe_impl) for unsafe_impl in program.unsafe_impls)

        for enum_def in program.enums:
            state.claim("type", enum_def.name, "enum", mod.name)
            state.enums.append(rewrite(enum_def))
        for alias in program.type_aliases:
            state.claim("type", alias.name, "type alias", mod.name)
            state.type_aliases.append(rewrite(alias))
        for trait in program.traits:
            state.claim("trait", trait.name, "trait", mod.name)
            state.traits.append(rewrite(trait))
        for const_decl in program.constants:
            state.claim("global", const_decl.name, "const", mod.name)
            state.constants.append(rewrite(const_decl))
        for static_decl in program.statics:
            state.claim("global", static_decl.name, "static", mod.name)
            state.statics.append(rewrite(static_decl))
        for macro in program.macros:
            state.claim("macro", macro.name, "macro", mod.name)
            state.macros.append(rewrite(macro))
        for extern in program.extern_functions:
            self._merge_extern(state, rewrite(extern), mod)

        self._merge_derived_tables(state, program, rewrite, rename)

    @staticmethod
    def _merge_extern(state: _MergeState, extern: ExternFnDef, mod: LoadedModule) -> None:
        previous = state.externs_by_name.get(extern.name)
        if previous is None:
            state.externs_by_name[extern.name] = extern
            state.extern_functions.append(extern)
            return
        if previous == extern:
            return
        raise MagicCompileError(
            f"conflicting `extern fn {extern.name}` declarations after merging "
            f"(one of them in `{mod.name}`). An extern name is the C symbol, so "
            f"it cannot be renamed per module; make the two declarations agree."
        )

    @staticmethod
    def _merge_derived_tables(
        state: _MergeState,
        program: Program,
        rewrite,
        rename: dict[str, str],
    ) -> None:
        """Carry the tables that lowering passes derive from the declarations.

        These are empty on a freshly parsed program — ``enum_lower``,
        ``trait_lower`` and ``dyn_lower`` fill them in, and they run after
        ``merge``. Merging them anyway keeps ``merge`` total over ``Program``, so
        a front-end that starts populating one cannot lose it here the way the
        declaration buckets were being lost.
        """

        def scoped(name: str) -> str:
            return rename.get(name, name)

        for trait_name, class_names in program.dyn_impl_map.items():
            merged = state.dyn_impl_map.setdefault(trait_name, [])
            for class_name in class_names:
                mangled = scoped(class_name)
                if mangled not in merged:
                    merged.append(mangled)
        for enum_name, enum_type in program.enum_types.items():
            state.enum_types[enum_name] = rewrite(enum_type)
        for trait_name, class_name in program.trait_impls:
            state.trait_impls.add((trait_name, scoped(class_name)))
        state.trait_assoc_defs.update(program.trait_assoc_defs)
        for (trait_name, class_name), assoc in program.trait_assoc_impls.items():
            state.trait_assoc_impls[(trait_name, scoped(class_name))] = {
                assoc_name: rewrite(annotation) for assoc_name, annotation in assoc.items()
            }
        for (trait_name, class_name), impl in program.blanket_trait_impls.items():
            state.blanket_trait_impls[(trait_name, scoped(class_name))] = rewrite(impl)
        state.blanket_impl_templates.extend(
            rewrite(template) for template in program.blanket_impl_templates
        )

    def _logical_module_name(self, path: Path, stem: str) -> str:
        """Apply package namespace prefix for modules loaded from dependencies."""
        for package_name, package_src in self.package_map.items():
            try:
                path.resolve().relative_to(package_src)
            except ValueError:
                continue
            if stem == package_name:
                return package_name
            return f"{package_name}__{stem}"
        return stem

    def _resolve_module_path(self, module_name: str, current_dir: Path) -> Path:
        if "__" in module_name:
            package_name, sub_module = module_name.split("__", 1)
            package_src = self.package_map.get(package_name)
            if package_src is not None:
                candidate = package_src / f"{sub_module}.magic"
                if candidate.is_file():
                    return candidate.resolve()

        candidates = [
            current_dir / f"{module_name}.magic",
            *[search_path / f"{module_name}.magic" for search_path in self.search_paths],
        ]
        for candidate in candidates:
            if candidate.is_file():
                return candidate.resolve()

        for package_name, package_src in self.package_map.items():
            if module_name != package_name:
                continue
            for entry_name in (f"{package_name}.magic", f"{module_name}.magic"):
                candidate = package_src / entry_name
                if candidate.is_file():
                    return candidate.resolve()

        searched = ", ".join(str(path) for path in candidates)
        raise MagicCompileError(f"module not found: {module_name} (searched: {searched})")
