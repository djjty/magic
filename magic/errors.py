"""Magic compiler error types."""


class MagicError(Exception):
    """Base error for the Magic compiler."""


class MagicSyntaxError(MagicError):
    """Raised when source code has lexical or syntactic errors."""

    def __init__(self, message: str, line: int | None = None, col: int | None = None):
        if line is not None:
            message = f"line {line}: {message}"
        super().__init__(message)
        self.line = line
        self.col = col


class MagicCompileError(MagicError):
    """Raised when LLVM IR generation or JIT execution fails."""

    def __init__(self, message: str, line: int | None = None, col: int | None = None):
        if line is not None:
            message = f"line {line}: {message}"
        super().__init__(message)
        self.line = line
        self.col = col


class MagicTypeError(MagicCompileError):
    """Raised when static type checking fails."""
