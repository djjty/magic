**English** | [简体中文](../docs_zh/mago.md)

# mago — Magic package manager

mago is the package manager for Magic projects. It uses a `mago.toml` manifest, a `mago.lock` lockfile, and `.mpg` zip archives for distribution.

## mago.toml

```toml
name = "my-app"
version = "0.1.0"
entry = "src/main.magic"   # optional; default src/{name}.magic

[dependencies]
other = "0.1.0"                      # installed package version
local = { path = "../other" }        # path to package dir or .mpg

[native]
myext = "csrc/myext.c"               # optional C extension sources (declared for future linking)
```

Fields:

| Field | Required | Description |
|-------|----------|-------------|
| `name` | yes | Package name |
| `version` | yes | Semver string |
| `entry` | no | Entry `.magic` file (default: `src/{name}.magic`) |
| `dependencies` | no | Map of dependency name → version **range** or `{ path = "..." }` |
| `[native]` | no | Map of extension name → C source path under the package root |

## Version ranges

Versions follow semver 2.0.0 (`MAJOR.MINOR.PATCH`, optional `-prerelease` and
`+build`; build metadata is ignored for ordering). A dependency value is a range:

| Range | Matches |
|-------|---------|
| `1.2.3` | **exactly** that version |
| `^1.2.3` | `>=1.2.3, <2.0.0` (`^0.2.3` → `<0.3.0`, `^0.0.3` → `<0.0.4`) |
| `~1.2.3` | `>=1.2.3, <1.3.0`; `~1.2` → `<1.3.0`; `~1` → `<2.0.0` |
| `>=1.2.3` | comparator; also `>`, `<=`, `<`, `==`, `=`, `!=` |
| `*`, `x`, empty | any version |
| `>=1.0.0, <2.0.0` | comma-separated conjunction |

A bare `1.2.3` means exactly that version, **not** `^1.2.3`, so
`mago add foo 1.0.0` means what it says. Widen a requirement by writing the caret
yourself.

Within a matching set the **highest** installed version wins, and a prerelease is
only chosen when no stable version matches — a stray `2.0.0-rc.1` in the cache
never shadows `1.9.0` for `*`.

## Transitive dependencies

Resolution reads every package's own `mago.toml` and enqueues its dependencies,
so the lockfile and the compiler's `package_map` describe the whole graph rather
than just your direct dependencies. Packages are recorded in topological order,
dependencies first.

If two packages require the same dependency, one version must satisfy both
requirements. Otherwise you get a conflict naming each requester:

```text
conflicting requirements for greet:
  app requires greet ^1.0.0
  other 2.0.0 requires greet ^2.0.0
installed versions: 1.0.0, 2.0.0
```

A `path` dependency pins the version and wins over a range, but only if it
actually satisfies what the other packages asked for. A circular package
dependency is reported rather than looped over.

Resolution itself **never touches the network** — downloading is `mago install`'s
job, which fetches and then re-resolves offline.

> Every package in the graph must reach `package_map` for the `package__` symbol
> prefix to apply. That is why transitive resolution matters beyond convenience:
> a package that never reaches the map has its submodules mangled by bare module
> name and can silently collide with another package's same-named submodule. See
> [`limitations.md`](limitations.md) §21.

## .mpg archive format

A `.mpg` file is a **zip** archive containing:

```
mago.toml
src/*.magic
csrc/*.c          # optional
```

- `mago publish` creates `{name}-{version}.mpg` from the project root.
- `mago install path/to/pkg.mpg` extracts to `~/.magic/packages/{name}-{version}/`.

Override the cache root with `MAGO_HOME` (defaults to `~/.magic`).

## mago.lock

After `mago install`, a **version 2** lockfile records the resolved dependency
*graph*, not just a flat list:

```toml
version = 2

[packages.leaf]
version = "1.0.0"
path = "/home/user/.magic/packages/leaf-1.0.0"
source = "installed"
depends_on = []

[packages.greet]
version = "0.1.0"
path = "/home/user/.magic/packages/greet-lib-0.1.0"
source = "installed"
depends_on = ["leaf"]
requirements = ["^0.1.0"]
checksum = "9f86d081884c7d65..."
url = "https://example.invalid/registry/greet-0.1.0.mpg"
```

| Field | Meaning |
|-------|---------|
| `depends_on` | Edges of the graph, so a reader can reproduce the build order without re-reading every manifest |
| `requirements` | The range(s) that selected this version, for diagnostics |
| `checksum` | sha256 of the `.mpg` this package was installed from, when known |
| `url` | Registry URL the archive came from, when known |

Packages appear in topological order, so the file doubles as a build order.

**v1 compatibility**: a v1 lockfile is still readable, but it only recorded direct
dependencies, so trusting it would drop transitive packages out of `package_map`.
A v1 lock is therefore re-resolved and upgraded to v2 on the next command rather
than used as-is.

## CLI commands

| Command | Description |
|---------|-------------|
| `mago init [name]` | Create `mago.toml`, `src/{name}.magic` scaffold |
| `mago add <name> <version\|path>` | Add a dependency to `mago.toml` |
| `mago install` | Resolve deps, fetch anything missing, write `mago.lock` |
| `mago install pkg.mpg` | Install a `.mpg` into the global cache |
| `mago build` | Compile entry + deps, link native executable (accepts `--debug` and `-O0`…`-O3`) |
| `mago run` | JIT-run the project entry (`main` by default) |
| `mago publish` | Pack the project into a `.mpg` archive; `--upload` also sends it to a registry |
| `mago publish --dry-run` | Pack and validate the `.mpg`; never upload |
| `mago search [query]` | Search the registry catalog by name or description |
| `mago info <pkg>` | Show a package's published versions, URLs and checksums |

Also available via `magic mago <subcommand> ...`.

## Registry

Registry precedence is `--registry` → `MAGO_REGISTRY` → project `mago.toml`
→ `~/.mago/config.toml` → `https://registry.magic-lang.dev`. The built-in
address is a placeholder, not a hosted service. Set a working URL in either
TOML file:

```toml
[registry]
url = "https://example.invalid/registry"
```

Install only contacts the registry if a dependency is missing.
`mago install --offline` never contacts the registry and fails if a dependency is
not already installed. An unreachable registry is an error with the requested
URL and retry guidance; `search` and `info` do not substitute local results.

**Index schema.** For base URL `B` and package `foo`, the client fetches
`B/foo.json` (or `B` verbatim when it already ends in `.json`) and expects:

```json
{
  "name": "foo",
  "versions": [
    { "version": "1.0.0", "url": "https://.../foo-1.0.0.mpg", "sha256": "…" }
  ]
}
```

The highest version satisfying every requirement is downloaded, its sha256 is
**verified before installation**, and the checksum and URL are recorded in the
lockfile. A mismatch aborts the install.

**Catalog schema.** `mago search` reads `B/packages.json`, formatted as
`{"packages":[{"name":"foo","description":"Optional text"}]}`. The optional
query is a case-insensitive substring. `mago info foo` reads `B/foo.json`.
Per-package indexes alone support install and info, not search.

`mago publish --upload` sends `PUT B/foo/<version>.mpg` with `X-Mago-Checksum`
and an optional bearer token from `--token` or `MAGO_REGISTRY_TOKEN`. An explicit
`--registry` on `publish` also requests upload for backward compatibility.
`--dry-run` takes precedence: it writes the archive, verifies its contents by
unpacking into a temporary directory, prints its sha256 and never uploads.

Examples:

```bash
mago init my-lib
mago publish
mago install my-lib-0.1.0.mpg

cd ../my-app
mago add my-lib 0.1.0
mago install
mago run
mago build -o my-app
```

## Module search paths

When compiling a mago project, search paths are (in order):

1. Entry file directory
2. Project `src/`
3. Each dependency's `src/` (from lockfile)
4. Magic stdlib
5. `MAGICPATH`

Pass explicit paths to `compile_file(..., search_paths=..., project_root=..., package_map=...)`.

## Package namespace / mangling

Installed dependency modules use a **namespace prefix** to avoid clashing with local modules:

| Location | Module file | Logical name | Symbol mangling |
|----------|---------------|--------------|-----------------|
| Local project | `src/utils.magic` | `utils` | entry: none; dep: `utils__fn` |
| Package `greet` entry | `src/greet.magic` | `greet` | `greet__hello` |
| Package `greet` submodule | `src/format.magic` | `greet__format` | `greet__format__fn` |

Import rules:

- Package entry: `import greet` (resolves `greet.magic` in the dependency)
- Package submodule: `import greet__format` (double underscore between package and module stem)

Local modules keep the existing flat `<mod>__<sym>` mangling and take precedence over dependency names.

## Circular imports

`ModuleLoader` detects import cycles and reports:

```
circular import detected: /path/a.magic -> /path/b.magic -> /path/a.magic
```

## End-to-end workflow

```bash
# 1. Create and publish a library
cd examples/mago/greet-lib
mago publish
mago install greet-lib-0.1.0.mpg

# 2. Build an app that depends on it
cd ../demo-app
mago install
mago run          # prints 42
mago build -o demo
```

When using a path dependency instead of a published package:

```toml
[dependencies]
greet = { path = "../greet-lib" }
```

Run `mago install` to refresh `mago.lock`, then `mago run`.
