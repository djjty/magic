# Magic Semver Governance (1.0 draft)

## Version components

| Component | Tracks | Breaking change examples |
|-----------|--------|------------------------|
| **Language** | syntax, type rules, desugar semantics | new keywords, stricter ownership |
| **Stdlib** | `magic/stdlib/*.magic` API | removed function, changed signature |
| **ABI** | C runtime + JIT `.so` exports | renamed `__chan_*`, struct layout |

## Policy (draft)

- **0.x**: language/stdlib may break; document in CHANGELOG.
- **1.0.0**: language + stdlib stable; ABI frozen for documented `extern` symbols.
- **Patch**: bugfix only.
- **Minor**: backward-compatible stdlib + language additions.
- **Major**: breaking language or ABI.

## Compatibility matrix

| Release | LLVM IR module id | mago lock format |
|---------|-------------------|------------------|
| 0.4.x | `magic_program` | `mago.lock` v1 |
| 1.0.0 | `magic_program` | `mago.lock` v1 (frozen) |

## ABI notes

- User `extern fn` symbols use explicit link names when specified.
- Runtime C symbols prefixed with `__` are **not** stable until 1.0 ABI table is published.
