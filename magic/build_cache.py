"""Content-addressed build artifacts for the merged Magic frontend."""

from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass, fields, is_dataclass
from pathlib import Path

import llvmlite
from llvmlite import binding

from magic import ast_nodes, types
from magic.ast_nodes import FunctionDef, Program, Stmt
from magic.ast_walk import TOP_LEVEL_BUCKETS
from magic.compile import compile_loaded_module
from magic.errors import MagicCompileError
from magic.lexer import lex
from magic.modules import LoadedModule, ModuleLoader, default_search_paths, module_symbol_name
from magic.parser import Parser
from magic.typechecker import BodyKey, CheckedBodies, typecheck
from magic.types import MagicType

CACHE_DIRECTORY = ".magic-cache"
_SCHEMA = 2
# JSON can only construct these fixed AST and type dataclasses, not arbitrary
# Python objects. Never unpickle artifacts from a project directory.
_AST_CLASSES = {
    item.__name__: item
    for module in (ast_nodes, types)
    for item in vars(module).values()
    if isinstance(item, type) and item.__module__ == module.__name__ and is_dataclass(item)
}


@dataclass(frozen=True)
class BuildIR:
    ir_text: str
    monomorphizations: int
    cache_status: str | None = None


def _json(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _pack(value, *, signature: bool = False):
    def pack(item):
        return _pack(item, signature=signature)

    if isinstance(value, MagicType):
        return {"type": value.value}
    if isinstance(value, list):
        return [pack(item) for item in value]
    if isinstance(value, tuple):
        return {"tuple": [pack(item) for item in value]}
    if isinstance(value, set):
        return {"set": [pack(item) for item in sorted(value, key=repr)]}
    if isinstance(value, dict):
        return {"dict": [[pack(key), pack(item)] for key, item in value.items()]}
    if is_dataclass(value) and type(value) in _AST_CLASSES.values():
        return {
            "node": type(value).__name__,
            "fields": [
                pack(getattr(value, f.name)) for f in fields(value)
                if not signature or (
                    f.compare and f.name != "field_lines"
                    and not (isinstance(value, FunctionDef) and f.name == "body")
                )
            ],
        }
    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    raise TypeError("not a cacheable Magic AST node")


def _unpack(value):
    if isinstance(value, list):
        return [_unpack(item) for item in value]
    if not isinstance(value, dict):
        return value
    if "type" in value:
        return MagicType(value["type"])
    if "tuple" in value:
        return tuple(_unpack(item) for item in value["tuple"])
    if "set" in value:
        return {_unpack(item) for item in value["set"]}
    if "dict" in value:
        return {_unpack(key): _unpack(item) for key, item in value["dict"]}
    cls = _AST_CLASSES[value["node"]]
    return cls(**{
        field.name: _unpack(item)
        for field, item in zip(fields(cls), value["fields"], strict=True)
    })


def _read(path: Path):
    try:
        data = path.read_bytes()
        checksum, payload = data.split(b"\n", 1)
        if checksum.decode("ascii") == _digest(payload):
            return json.loads(payload)
    except (OSError, ValueError, RecursionError):
        pass
    return None


def _write(path: Path, value) -> None:
    temp: Path | None = None
    try:
        payload = _json(value)
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
            temp = Path(handle.name)
            handle.write(_digest(payload).encode("ascii") + b"\n" + payload)
        os.replace(temp, path)
    except (OSError, ValueError, TypeError, RecursionError):
        # A read-only filesystem, concurrent writer or unsupported AST must
        # never prevent the requested build from running.
        pass
    finally:
        if temp is not None:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass


def _toolchain_fingerprint() -> str:
    package = Path(__file__).resolve().parent
    components = [
        _SCHEMA, sys.version, llvmlite.__version__, binding.get_default_triple(),
        [(path.name, _digest(path.read_bytes())) for path in sorted(package.glob("*.py"))],
    ]
    return _digest(_json(components))


def _graph_modules(entry: LoadedModule) -> list[LoadedModule]:
    nodes: dict[Path, LoadedModule] = {}

    def visit(module: LoadedModule) -> None:
        if module.path in nodes:
            return
        nodes[module.path] = module
        for imported in module.imports.values():
            visit(imported)

    visit(entry)
    return list(nodes.values())


def _graph_entry(module: LoadedModule) -> list:
    return [
        str(module.path), module.name,
        [(alias, str(imported.path)) for alias, imported in module.imports.items()],
    ]


def _interface_shape(program: Program) -> list:
    # Include layout, method signatures, enum payloads, trait/impl declarations,
    # defaults and const values. Ordinary bodies and source spans are not ABI.
    return [
        [kind, _pack(getattr(program, attr), signature=True)]
        for kind, attr in TOP_LEVEL_BUCKETS
        if kind not in {"import", "stmt"}
    ]


def _spellings(packed: object) -> Iterator[str]:
    if isinstance(packed, str):
        yield packed
    elif isinstance(packed, list):
        for value in packed:
            yield from _spellings(value)
    elif isinstance(packed, dict):
        for value in packed.values():
            yield from _spellings(value)


def _module_bodies(program: Program, module_name: str | None = None) -> CheckedBodies:
    def scoped(name: str) -> str:
        return name if module_name is None else module_symbol_name(module_name, name)

    return {
        **{(None, scoped(fn.name)): fn.body for fn in program.functions},
        **{(scoped(cls.name), method.name): method.body for cls in program.classes for method in cls.methods},
    }


def _body_cache_plan(
    root: Path, entry: LoadedModule, modules: list[LoadedModule], fingerprint: str,
) -> dict[Path, tuple[BodyKey, ...]]:
    # Lowering a macro, generic, trait, ADT or task can register graph-wide
    # symbols while checking a body. Reuse plain functions and methods only.
    if len({mod.name for mod in modules}) != len(modules):
        return {}
    if any(
        mod.program.traits or mod.program.impls or mod.program.unsafe_impls
        or mod.program.enums or mod.program.macros or mod.program.extern_functions
        or mod.program.top_level
        or any(fn.type_params or fn.is_async for fn in mod.program.functions)
        or any(cls.type_params or any(fn.type_params or fn.is_async for fn in cls.methods)
               for cls in mod.program.classes)
        or any(imp.star for imp in mod.program.imports)
        for mod in modules
    ):
        return {}
    injected_classes = {
        "Exception", "ValueError", "IndexError", "MemoryError", "ZeroDivisionError", "ActiveError", "JoinHandle",
    }
    if any(cls.name in injected_classes for cls in entry.program.classes):
        return {}

    exports = {
        mod.path: tuple(_module_bodies(mod.program, None if mod is entry else mod.name))
        for mod in modules
    }
    namespace: dict[str, set[Path]] = {}
    for mod in modules:
        decls = [*mod.program.functions, *mod.program.classes]
        for decl in decls:
            name = decl.name if mod is entry else module_symbol_name(mod.name, decl.name)
            namespace.setdefault(name, set()).add(mod.path)
        for imp in mod.program.imports:
            dep = mod.imports[imp.alias or imp.module]
            names = [imp.alias or imp.module] if imp.names is None else [
                alias or name for name, alias in imp.names
            ]
            for name in names:
                namespace.setdefault(name, set()).add(dep.path)

    topology = [
        [_graph_entry(mod), _pack(mod.program.imports, signature=True)] for mod in modules
    ]
    interface_shapes = {mod.path: _interface_shape(mod.program) for mod in modules}
    interfaces = {path: _digest(_json(shape)) for path, shape in interface_shapes.items()}
    # Globals and aliases are flat, not constrained by an import edge.
    shared = [
        _pack([mod.program.constants, mod.program.statics, mod.program.type_aliases], signature=True)
        for mod in modules
    ]
    context = _digest(_json([fingerprint, topology, shared]))

    def references(packed) -> set[Path]:
        used = set()
        for name in _spellings(packed):
            used.update(namespace.get(name, ()))
            if "__" in name:
                used.update(namespace.get(name.rsplit("__", 1)[0], ()))
        return used

    # A caller also depends on types used by the signatures it refers to,
    # including types reached through Magic's merged/flat namespaces.
    edges = {
        mod.path: {dep.path for dep in mod.imports.values()} | references(interface_shapes[mod.path])
        for mod in modules
    }

    plan = {}
    for mod in modules:
        # The merged namespace also permits references through another module's
        # import alias or directly by mangled name. Include these dependencies.
        pending = [mod.path, *references(_pack(mod.program))]
        used = set()
        while pending:
            path = pending.pop()
            if path not in used:
                used.add(path)
                pending.extend(edges[path] - used)
        key = _digest(_json([
            context, str(mod.path), mod.source_digest,
            [(str(path), interfaces[path]) for path in sorted(used)],
        ]))
        plan[root / "checked" / f"{key}.json"] = exports[mod.path]
    return plan


def _load_checked_bodies(path: Path, names: tuple[BodyKey, ...]) -> CheckedBodies | None:
    checked = _unpack(_read(path))
    if isinstance(checked, dict) and tuple(checked) == names and all(
        isinstance(body, list) and all(isinstance(stmt, Stmt) for stmt in body)
        for body in checked.values()
    ):
        return checked
    return None


def _cache_root(source: Path, project_root: Path | None) -> Path:
    if project_root is not None:
        return project_root / CACHE_DIRECTORY
    for parent in source.parents:
        if (parent / "mago.toml").is_file() or (parent / ".git").exists():
            return parent / CACHE_DIRECTORY
    return source.parent / CACHE_DIRECTORY


def prepare_build_ir(
    source: Path,
    *,
    cache: bool = True,
    target: str | None = None,
    skip_typecheck: bool = False,
    check_own: bool = True,
    allow_rc_cycles: bool = False,
    emit_debug_info: bool = False,
    project_root: Path | None = None,
    search_paths: list[Path] | None = None,
    package_map: dict[str, Path] | None = None,
) -> BuildIR:
    """Reuse exact IR and, for eligible graphs, individually checked module bodies."""
    source = source.resolve()
    root = _cache_root(source, project_root)
    fingerprint = _toolchain_fingerprint() if cache else ""
    parsed_hits = 0

    def parse_module(text: str, digest: str) -> Program:
        nonlocal parsed_hits
        path = root / "ast" / f"{fingerprint}-{digest}.json"
        cached = _read(path)
        if cached is not None:
            try:
                program = _unpack(cached)
                if isinstance(program, Program):
                    parsed_hits += 1
                    return program
            except (KeyError, ValueError, TypeError, RecursionError):
                pass
        program = Parser(lex(text)).parse()
        try:
            _write(path, _pack(program))
        except (TypeError, RecursionError):
            pass
        return program

    def make_loader(*, reuse_parsed: bool) -> ModuleLoader:
        return ModuleLoader(
            search_paths=default_search_paths(source.parent, extra_paths=search_paths, project_root=project_root),
            package_map=package_map,
            parse_module=parse_module if reuse_parsed else None,
        )

    loader = make_loader(reuse_parsed=cache)
    loaded = loader.load(source)
    cache_path = None
    modules = _graph_modules(loaded)
    if cache and not allow_rc_cycles:
        # Cache final IR only for an exact match. Runtime C and linking still run.
        key = _digest(_json([
            fingerprint, target, skip_typecheck, check_own, emit_debug_info,
            [[_graph_entry(mod), mod.source_digest] for mod in modules],
        ]))
        cache_path = root / "ir" / f"{key}.json"
        cached = _read(cache_path)
        if (
            isinstance(cached, list) and len(cached) == 2 and isinstance(cached[0], str)
            and type(cached[1]) is int and cached[1] >= 0
        ):
            return BuildIR(cached[0], cached[1], "build cache hit")
    plan = {}
    if cache_path is not None and not (skip_typecheck or emit_debug_info):
        try:
            plan = _body_cache_plan(root, loaded, modules, fingerprint)
        except (KeyError, TypeError, ValueError, RecursionError):
            pass

    hits: set[Path] = set()
    reused: CheckedBodies = {}
    pending = {}
    incremental = False

    def check_types(program: Program) -> int:
        nonlocal incremental
        names = [name for group in plan.values() for name in group]
        bodies = _module_bodies(program)
        if not plan or (
            program.top_level or len(names) != len(bodies) or set(names) != bodies.keys()
        ):
            return typecheck(program)
        try:
            for path, group in plan.items():
                if path.is_file():
                    checked = _load_checked_bodies(path, group)
                    if checked is None:
                        raise ValueError("invalid checked module")
                    hits.add(path)
                    reused.update(checked)
        except (OSError, KeyError, TypeError, ValueError, RecursionError):
            hits.clear()
            reused.clear()
        incremental = True
        count = typecheck(program, checked_bodies=reused)
        if count:
            incremental = False
            if hits:
                raise ValueError("checked modules cannot be reused with specialization")
            return count
        bodies = _module_bodies(program)
        for path, group in plan.items():
            if path not in hits:
                try:
                    pending[path] = _pack({name: bodies[name] for name in group})
                except (KeyError, TypeError, RecursionError):
                    pass
        return count

    def compile_graph(
        loader: ModuleLoader, loaded: LoadedModule, check_types: Callable[[Program], int],
    ) -> tuple[str, int]:
        return compile_loaded_module(
            loader, loaded,
            skip_typecheck=skip_typecheck, check_own=check_own, allow_rc_cycles=allow_rc_cycles,
            emit_executable=True, emit_debug_info=emit_debug_info, check_types=check_types,
        )

    try:
        ir_text, count = compile_graph(loader, loaded, check_types)
    except (MagicCompileError, AttributeError, IndexError, KeyError, TypeError, ValueError):
        if not hits:
            raise
        # Frontend/codegen passes mutate the AST. Reload it for an authoritative
        # full check if a compile that used checked artifacts fails.
        incremental = False
        pending.clear()
        fresh = make_loader(reuse_parsed=False)
        ir_text, count = compile_graph(fresh, fresh.load(source), typecheck)
    for path, checked in pending.items():
        _write(path, checked)
    if cache_path is not None:
        _write(cache_path, [ir_text, count])
    if not cache:
        return BuildIR(ir_text, count)
    status = f"build cache miss (parsed module hits: {parsed_hits}"
    if incremental:
        status += f"; checked module hits: {len(hits)}, rechecked modules: {len(plan) - len(hits)}"
    elif not skip_typecheck:
        status += "; full graph typecheck"
    return BuildIR(ir_text, count, status + ")")
