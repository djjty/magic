"""Static detection of Rc strong-reference cycles across class fields."""

from __future__ import annotations

import warnings
from dataclasses import dataclass

from magic.ast_nodes import ClassDef, Program
from magic.errors import MagicCompileError
from magic.inheritance import flatten_fields
from magic.ownership import MagicOwnershipError
from magic.types import RcType, TypeAnnotation, rc_inner_class_name


class MagicRcCycleWarning(UserWarning):
    """Emitted when --allow-rc-cycles downgrades a strong-reference cycle to a warning."""


@dataclass(frozen=True)
class StrongRefEdge:
    """A class-field edge in the Rc strong-reference graph."""

    from_class: str
    field_name: str
    to_class: str
    line: int | None


def _strong_ref_target(annotation: TypeAnnotation) -> str | None:
    if isinstance(annotation, RcType):
        return rc_inner_class_name(annotation)
    return None


def build_strong_ref_graph(
    class_defs: dict[str, ClassDef],
) -> dict[str, list[StrongRefEdge]]:
    """Build a directed graph of Rc field strong references between classes."""
    graph: dict[str, list[StrongRefEdge]] = {}
    for class_name, class_def in class_defs.items():
        if class_def.type_params:
            continue
        try:
            field_order = flatten_fields(class_def, class_defs)
        except MagicCompileError:
            continue
        edges: list[StrongRefEdge] = []
        for field_name, field_ann, _borrow in field_order:
            target = _strong_ref_target(field_ann)
            if target is None or target not in class_defs:
                continue
            if class_defs[target].type_params:
                continue
            line = class_def.field_lines.get(field_name)
            edges.append(
                StrongRefEdge(
                    from_class=class_name,
                    field_name=field_name,
                    to_class=target,
                    line=line,
                )
            )
        if edges:
            graph[class_name] = edges
    return graph


def find_strong_ref_cycle(
    graph: dict[str, list[StrongRefEdge]],
) -> list[StrongRefEdge] | None:
    """Return one cycle as a list of edges, or None if the graph is acyclic."""
    nodes: set[str] = set(graph.keys())
    for edges in graph.values():
        for edge in edges:
            nodes.add(edge.to_class)

    def dfs(node: str, path: list[StrongRefEdge], on_path: dict[str, int]) -> list[StrongRefEdge] | None:
        on_path[node] = len(path)
        for edge in graph.get(node, []):
            target = edge.to_class
            if target in on_path:
                return path[on_path[target] :] + [edge]
            if target not in seen:
                seen.add(target)
                found = dfs(target, path + [edge], on_path)
                if found is not None:
                    return found
        del on_path[node]
        return None

    seen: set[str] = set()
    for start in sorted(nodes):
        if start in seen:
            continue
        seen.add(start)
        cycle = dfs(start, [], {})
        if cycle is not None:
            return cycle
    return None


def _format_cycle_message(cycle: list[StrongRefEdge]) -> str:
    classes = [cycle[0].from_class]
    for edge in cycle:
        classes.append(edge.to_class)
    path_str = " -> ".join(classes)
    field_parts = [f"{edge.from_class}.{edge.field_name}: Rc[{edge.to_class}]" for edge in cycle]
    fields_str = ", ".join(field_parts)
    return (
        f"strong reference cycle detected ({path_str}); "
        f"fields: {fields_str}; use weak[T] on at least one field to break the cycle"
    )


def check_rc_cycles(
    program: Program,
    class_defs: dict[str, ClassDef],
    *,
    allow_rc_cycles: bool = False,
) -> None:
    """Detect Rc-only strong reference cycles across class fields."""
    del program  # reserved for future whole-program checks
    graph = build_strong_ref_graph(class_defs)
    cycle = find_strong_ref_cycle(graph)
    if cycle is None:
        return
    message = _format_cycle_message(cycle)
    line = cycle[-1].line
    if allow_rc_cycles:
        warnings.warn(message, MagicRcCycleWarning, stacklevel=3)
        return
    raise MagicOwnershipError(message, line=line)
