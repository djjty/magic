**English** | [简体中文](../../docs_zh/rfcs/README.md)

# Magic RFC Index

Request for Comments (RFC) documents propose concrete designs for Magic 1.0 language features. Each RFC is numbered, versioned as **Draft**, and cross-linked to its Simplified Chinese mirror under [`docs_zh/rfcs/`](../../docs_zh/rfcs/).

| RFC | Title | Status |
|-----|-------|--------|
| [001](001-adt-and-match.md) | Algebraic Data Types and `match` | Draft |
| [002](002-trait-bounds-and-dyn.md) | Trait Bounds and Dynamic Dispatch | Draft |
| [003](003-send-sync-and-unsafe.md) | `Send`/`Sync` and `unsafe` | Draft |
| [004](004-ffi-abi.md) | Foreign Function Interface and ABI | Draft |
| [005](005-async-nio-and-gather-errors.md) | Async I/O, NIO, and Gather Error Semantics | Draft |

## Process

1. RFCs start as **Draft** and reference existing implementation stubs in the compiler.
2. Acceptance requires passing the RFC **Test plan** sections and updating [`language_spec.md`](../language_spec.md).
3. Breaking changes require a **Migration / compatibility** section and semver note per [`semver.md`](../semver.md).

## Related

- [Language Specification](../language_spec.md)
- [Roadmap](../roadmap.md)
- [Complete User Guide](../guide.md)
