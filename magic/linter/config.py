"""Configurable lint rule settings."""

from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass
class LintConfig:
    """Configuration for Magic linter rules."""

    snake_case_pattern: str = r"^[a-z_][a-z0-9_]*$"
    pascal_case_pattern: str = r"^[A-Z][a-zA-Z0-9]*$"
    check_snake_case: bool = True
    check_pascal_case: bool = True
    check_unused: bool = True
    check_shadowing: bool = True
    check_unreachable: bool = True
    check_empty_except: bool = True
    include_parser_diagnostics: bool = True
    include_typecheck_diagnostics: bool = True
    include_ownership_diagnostics: bool = True
    ignore_names: frozenset[str] = field(default_factory=lambda: frozenset({"_"}))

    def snake_case_re(self) -> re.Pattern[str]:
        return re.compile(self.snake_case_pattern)

    def pascal_case_re(self) -> re.Pattern[str]:
        return re.compile(self.pascal_case_pattern)
