**English** | [简体中文](../docs_zh/stdlib.md)

# Magic Standard Library

Magic ships **32 modules** under `magic/stdlib/`. Import modules by name (for example `import math`). Exported functions are mangled at link time as `<module>__<function>` (for example `math__add`).

## Language constraints

- The `math` and `list` modules are written for **`int` (int32)**. `float32` and `float64` exist in the language and are used by `random`, `struct` and `json`, but most of `math` is integer-only.
- `%` and `//` are real operators now; `math.mod(a, b)` remains as a zero-safe alternative. Both `%` and `//` use floor semantics — see [`language_spec.md`](language_spec.md) §11.2.
- Many stdlib functions take **read-only `ref` parameters** for `str` and `list` values. Pass a variable or literal compatible with borrowing; avoid use-after-move when reusing a moved value.
- Module functions and intrinsics that return `int` cannot be used as bare expression statements. Assign the result, for example `_: int = io.println("hi")`.
- A stdlib module cannot call another exported function of the same module by bare name; use `private def` helpers, a helper class, or intrinsics.
- `requests`, `socket`, `thread`, `subprocess`, `hashlib` and `arena` use native C code. **JIT requires `gcc` on PATH** to build/load the corresponding runtime shared library.

## Module index

| Category | Modules |
|----------|---------|
| Core | [`math`](#math), [`str`](#str), [`list`](#list), [`convert`](#convert), [`io`](#io), [`text`](#text) |
| Collections | [`collections`](#collections), [`algo`](#algo) |
| Memory | [`arena`](#arena) |
| Serialization | [`json`](#json), [`csv`](#csv), [`struct`](#struct), [`base64`](#base64) |
| Files and OS | [`file`](#file), [`fs`](#fs), [`path`](#path), [`os`](#os), [`sys`](#sys), [`subprocess`](#subprocess) |
| Time | [`datetime`](#datetime), [`time`](#time), [`timezone`](#timezone) |
| Network | [`requests`](#requests), [`socket`](#socket), [`url`](#url) |
| Concurrency | [`thread`](#thread), [`asyncio`](#asyncio) |
| Other | [`random`](#random), [`hashlib`](#hashlib), [`logging`](#logging), [`errors`](#errors), [`test`](#test) |

---

## arena

`arena.Arena()` owns a set of bump-allocated blocks. `alloc_str(s)` copies a
string into the region and returns an `ArenaStr`; `alloc_list(xs)` snapshots a
`list[int]` and returns an `ArenaList`. `alloc_int(n)` is a one-element
`ArenaList`. View payloads do not get per-object reference counts.

```magic
import arena

def main() -> int:
    region: arena.Arena = arena.Arena()
    text: arena.ArenaStr = region.alloc_str("abc")
    numbers: arena.ArenaList = region.alloc_list([20, 19])
    total: int = text.len() + numbers.at(0) + numbers.at(1)
    region.free()
    return total
```

`ArenaStr.len()` reports bytes; `ArenaStr.to_str()` returns an ordinary
independently owned string. `ArenaList.len()`, `at(i)`, and `to_list()` provide
length, checked access, and an independent `list[int]` copy. Handles and views
are thread-local and not `Send`. Scope exit or `free()` releases the entire
region. A second `free()` on the consumed binding is a compile-time error;
reading an expired view raises `ValueError`. The runtime uses opaque arena IDs
and checks view addresses against live blocks before reading. General
arena-allocated class instances and generic lists are not part of this API.

## math

Integer arithmetic and utilities.

| Function | Signature | Description |
|----------|-----------|-------------|
| `add` | `(a: int, b: int) -> int` | Addition |
| `sub` | `(a: int, b: int) -> int` | Subtraction |
| `mul` | `(a: int, b: int) -> int` | Multiplication |
| `div` | `(a: int, b: int) -> int` | Integer division |
| `abs` | `(x: int) -> int` | Absolute value |
| `min` | `(a: int, b: int) -> int` | Minimum |
| `max` | `(a: int, b: int) -> int` | Maximum |
| `pow` | `(base: int, exp: int) -> int` | Exponentiation by repeated multiply |
| `mod` | `(a: int, b: int) -> int` | Remainder (`__mod`, zero-safe) |
| `gcd` | `(a: int, b: int) -> int` | Greatest common divisor |
| `lcm` | `(a: int, b: int) -> int` | Least common multiple |
| `factorial` | `(n: int) -> int` | Factorial; negative `n` returns `0` |
| `sign` | `(x: int) -> int` | `-1`, `0`, or `1` |
| `clamp` | `(x: int, lo: int, hi: int) -> int` | Clamp to `[lo, hi]` |
| `is_even` | `(n: int) -> int` | `1` if even, else `0` |
| `is_odd` | `(n: int) -> int` | `1` if odd, else `0` |
| `isqrt` | `(n: int) -> int` | Integer square root (Newton) |

Example:

```magic
import math

def main():
    return math.gcd(12, 8) + math.mod(10, 3)
```

---

## str

String helpers built on compiler intrinsics.

### Bytes versus characters

A `str` is a NUL-terminated **UTF-8 byte buffer**. `len`, `char_at`, `slice`,
`index_of` and friends are therefore all **byte**-oriented — `str.len("é")` is
`2`, not `1`. This is a deliberate deviation from Python and it is not going to
change, because changing it would silently alter the meaning of existing code.
Use the codepoint-oriented functions when you need characters:

| Function | Signature | Description |
|----------|-----------|-------------|
| `len` / `byte_len` | `(ref s: str) -> int` | **Byte** length |
| `char_at` / `byte_at` | `(ref s: str, i: int) -> int` | **Byte** at byte index `i` |
| `char_len` | `(ref s: str) -> int` | Number of UTF-8 **codepoints** |
| `char_code_at` | `(ref s: str, index: int) -> int` | Codepoint at **codepoint** index |
| `char_str_at` | `(ref s: str, index: int) -> str` | Codepoint at codepoint index, as UTF-8 |
| `encode_codepoint` | `(cp: int) -> str` | Encode one codepoint as UTF-8 |

`to_lower` / `to_upper` fold **ASCII only**; non-ASCII bytes pass through
unchanged.

### Core

| Function | Signature | Description |
|----------|-----------|-------------|
| `concat` | `(a: str, b: str) -> str` | Concatenate |
| `eq` | `(ref a: str, ref b: str) -> int` | `1` if equal |
| `compare` | `(ref a: str, ref b: str) -> int` | C `strcmp` result |
| `is_empty` | `(ref s: str) -> int` | `1` if length is `0` |
| `repeat` | `(ref s: str, n: int) -> str` | Repeat `s` `n` times |
| `to_int` | `(ref s: str) -> int` | Parse decimal int |
| `from_int` | `(n: int) -> str` | Format int as string |
| `from_int64` / `from_float64` | `(n: int64) -> str` / `(x: float64) -> str` | Format numerics |
| `split` / `join` | `(ref s: str, ref sep: str) -> list[str]` / `(ref parts: list[str], ref sep: str) -> str` | Split and join |
| `trim` / `lstrip` / `rstrip` | `(ref s: str) -> str` | Strip ASCII whitespace |
| `to_lower` / `to_upper` | `(ref s: str) -> str` | ASCII case folding |
| `starts_with` / `ends_with` / `contains` | `(ref s: str, ref needle: str) -> bool` | Substring predicates |
| `slice` | `(ref s: str, start: int, end: int) -> str` | Byte range `[start, end)` |
| `replace` | `(ref s: str, ref old: str, ref new: str) -> str` | Replace every occurrence |

### Searching

| Function | Signature | Description |
|----------|-----------|-------------|
| `index_of` | `(ref s: str, ref needle: str) -> int` | **Start** byte index of the first match, or `-1` |
| `index_of_from` | `(ref s: str, ref needle: str, from_idx: int) -> int` | As above, starting the scan at `from_idx` |
| `last_index_of` | `(ref s: str, ref needle: str) -> int` | Start byte index of the last match, or `-1` |

> **Behaviour change.** `index_of` used to return `start + len(needle) - 1`,
> which was a bug: `str.index_of("abcabc", "ca")` returned `3` and now returns
> `2`. An empty needle matches at `0`.

Example:

```magic
import str

def main():
    rep: str = str.repeat("ab", 2)
    return str.len(rep)
```

**Note:** Each exported function is self-contained. Do not call sibling functions inside a stdlib module by bare name — use intrinsics or inline logic instead.

---

## file

Buffered file IO over an opaque `int64` handle. A handle of `int64(0)` means
"not open" and is how `open` reports failure.

| Function | Signature | Description |
|----------|-----------|-------------|
| `open` | `(ref path: str, ref mode: str) -> File` | `mode` is a C `fopen` mode; prefer `"rb"` / `"wb"` / `"ab"` |
| `close` | `(ref f: File) -> int` | Close and zero the handle |
| `read_all` | `(ref f: File) -> str` | Whole file as `str` |
| `write` | `(ref f: File, ref data: str) -> int` | Bytes written |
| `read_line` | `(ref f: File) -> str` | One line, newline stripped; `""` at EOF |
| `read_lines` | `(ref f: File) -> list[str]` | Remaining lines |
| `read_bytes` | `(ref f: File) -> list[byte]` | Read to EOF |
| `read_bytes_upto` | `(ref f: File, max_bytes: int) -> list[byte]` | Read at most `max_bytes` |
| `write_bytes` | `(ref f: File, ref data: list[byte]) -> int` | Bytes written |
| `read_byte` / `write_byte` | `(ref f: File) -> int` / `(ref f: File, value: int) -> int` | One byte; `read_byte` returns `-1` at EOF |
| `flush` | `(ref f: File) -> int` | `0` on success |
| `tell` | `(ref f: File) -> int64` | Current offset, `-1` on error |
| `seek` | `(ref f: File, offset: int64, whence: int) -> int` | `whence`: `0` start, `1` current, `2` end |
| `seek_start` / `seek_current` / `seek_end` / `rewind` | | Named `seek` wrappers |
| `at_eof` | `(ref f: File) -> bool` | Peeks one byte and pushes it back |

`read_line` consumes exactly one line per call rather than loading the file up
front, so it interleaves correctly with `tell` / `seek` / `read_byte`.
`read_bytes` and `write_bytes` go byte by byte through the runtime and therefore
round-trip a `0` byte intact; `read_all` and `write` use `str` and stop at the
first `0`.

`read_line` returns `""` both for a blank line and at end of file — use
`at_eof` to tell them apart. A CRLF terminator is stripped along with the LF; a
lone CR inside a line is kept as data.

```magic
import file

def main():
    f: file.File = file.open("data.txt", "rb")
    lines: list[str] = file.read_lines(f)
    _: int = file.close(f)
    return len(lines)
```

---

## fs

Filesystem metadata and directory operations.

| Function | Signature | Description |
|----------|-----------|-------------|
| `exists` | `(ref path: str) -> bool` | Path exists |
| `is_dir` / `is_file` | `(ref path: str) -> bool` | `false` for a missing path |
| `mtime` | `(ref path: str) -> int64` | Modification time in epoch seconds, `-1` if unavailable |
| `stat_size` | `(ref path: str) -> int64` | Size in bytes |
| `mkdir` / `rmdir` | `(ref path: str) -> int` | `0` on success |
| `remove` | `(ref path: str) -> int` | Delete a file |
| `rename` | `(ref src: str, ref dst: str) -> int` | Move, replacing an existing `dst` |
| `list_dir` | `(ref path: str) -> list[str]` | Entry names, excluding `.` and `..` |

`is_dir`, `is_file`, `mtime`, `rmdir` and `rename` copy their path arguments
internally, so a `ref path` stays usable in the caller afterwards. See
[Intrinsic borrow tables](#intrinsic-borrow-tables) for why the copy is needed.

---

## csv

RFC 4180 reading and writing.

| Function | Signature | Description |
|----------|-----------|-------------|
| `read_rows` | `(ref path: str) -> list[str]` | Raw records; a newline inside a quoted field stays in its record |
| `row_count` | `(ref path: str) -> int` | Number of records |
| `read_fields` | `(ref path: str, row: int) -> list[str]` | Fields of row `row` (0-based); empty list when out of range |
| `field` | `(ref path: str, row: int, col: int) -> str` | Single field; `""` when out of range |
| `parse_row` | `(ref record: str) -> list[str]` | Split one record into fields |
| `field_count` | `(ref record: str) -> int` | Fields in one record |
| `format_row` | `(ref fields: list[str]) -> str` | One quoted record, no trailing newline |
| `quote` | `(ref field: str) -> str` | Quote one field if it needs it |
| `write_row` | `(ref path: str, ref fields: list[str]) -> int` | Append one record; bytes written |

A field is quoted when it contains a comma, a `"`, CR or LF; an embedded quote
is written as `""` and unescaped on the way back in.

```magic
import csv

def main():
    _: int = csv.write_row("out.csv", ["plain", "has,comma"])
    fields: list[str] = csv.read_fields("out.csv", 0)
    return len(fields)
```

---

## struct

Binary packing in the style of Python's `struct`. A format string is an optional
byte-order prefix followed by type codes:

| Prefix | Meaning |
|--------|---------|
| `<` | little-endian (also `=` and `@`, since every current target is little-endian) |
| `>` / `!` | big-endian / network order |

| Code | Width | Meaning |
|------|-------|---------|
| `b` / `B` | 1 | signed / unsigned 8-bit |
| `h` / `H` | 2 | signed / unsigned 16-bit |
| `i` / `I`, `l` / `L` | 4 | signed / unsigned 32-bit |
| `q` / `Q` | 8 | signed / unsigned 64-bit |
| `f` | 4 | IEEE-754 binary32 |
| `d` | 8 | IEEE-754 binary64 |
| `x` | 1 | zero pad byte, consumes no value |

| Function | Signature | Description |
|----------|-----------|-------------|
| `calcsize` | `(ref fmt: str) -> int` | Packed size in bytes |
| `pack` / `pack64` | `(ref fmt: str, n: int) -> list[byte]` | One integer |
| `unpack_i32` / `unpack_i64` | `(ref fmt: str, ref bs: list[byte]) -> int` / `-> int64` | One integer |
| `pack_ints` | `(ref fmt: str, ref values: list[int64]) -> list[byte]` | Multi-field integers |
| `unpack_ints` | `(ref fmt: str, ref bs: list[byte]) -> list[int64]` | Multi-field integers |
| `pack_float` / `unpack_float` | `(ref fmt: str, x: float64) -> list[byte]` / `(ref fmt: str, ref bs: list[byte]) -> float64` | One float |
| `unpack_float_at` | `(ref fmt: str, ref bs: list[byte], index: int) -> float64` | `index` counts only float items |
| `append_int` / `append_float` | `(mut out: list[byte], ref fmt: str, ...) -> int` | Append one item to a buffer |
| `append_bytes` | `(mut out: list[byte], ref src: list[byte]) -> int` | Concatenate byte lists |
| `pack_f64` / `unpack_f64` / `pack_f32` / `unpack_f32` | | Little-endian float shorthands |
| `pack_i32_le` / `unpack_i32_le` / `pack_i64_le` / `unpack_i64_le` | | Fixed little-endian shorthands |

Limitations:

- Integers travel as `int64` and floats one at a time, so a record mixing the
  two is built with `append_int` / `append_float` and read back with
  `unpack_ints` plus `unpack_float_at`. `list[float64]` cannot cross a Magic
  list boundary yet.
- `Q` with the high bit set wraps into a negative `int64`: Magic has no
  unsigned 64-bit type.
- Float encoding is exact for normal values. Subnormals round toward zero, `f`
  rounds its mantissa to nearest, and infinities/NaN are not representable
  (packing saturates the exponent, unpacking returns a very large magnitude).

```magic
import struct

def main():
    buf: list[byte] = []
    _: int = struct.append_int(buf, ">i", int64(7))
    _: int = struct.append_float(buf, ">d", float64(1.5))
    return len(buf)
```

---

## datetime

| Function | Signature | Description |
|----------|-----------|-------------|
| `from_epoch` / `to_epoch` | `(secs: int64) -> DateTime` / `(ref dt: DateTime) -> int64` | Whole seconds |
| `from_epoch_millis` / `to_epoch_millis` | | Sub-second, keeps `micro` |
| `from_epoch_micros` / `to_epoch_micros` | | Sub-second, keeps `micro` |
| `format` | `(ref dt: DateTime, ref fmt: str) -> str` | strftime subset |
| `parse` | `(ref text: str, ref fmt: str) -> DateTime` | Inverse of `format` for numeric directives |
| `is_valid` | `(ref dt: DateTime) -> bool` | Range check, e.g. for a `parse` result |
| `weekday` | `(ref dt: DateTime) -> int` | `0` Sunday .. `6` Saturday |
| `day_of_year` | `(ref dt: DateTime) -> int` | `1`..`366` |
| `add_days` / `diff_seconds` | | Arithmetic |
| `is_leap` / `days_in_month` | | Calendar helpers |

Supported `format` directives: `%Y %y %m %d %H %I %M %S %f %j %a %A %b %B %p %s
%%`. An unknown directive is emitted verbatim rather than dropped. `parse`
understands the numeric ones (`%Y %y %m %d %H %I %M %S %f %j`) plus `%p`;
literal characters in `fmt` must line up with `text`, and a field that will not
parse keeps its epoch default.

> **Behaviour change.** `format` used to ignore its `fmt` argument entirely and
> always emit `YYYY-MM-DD HH:MM:SS`. It now honours `fmt`, so a call passing a
> different pattern gets a different string.

`to_epoch` reports whole seconds and deliberately drops `micro`, which is a
sub-second field; use `to_epoch_micros` / `to_epoch_millis` when sub-second
precision matters.

---

## logging

Levelled logging to stderr with an optional file sink. Both the level and the
sink are process-wide runtime state, because Magic has no mutable module-level
bindings yet.

| Level | Value |
|-------|-------|
| `level_debug()` | `0` |
| `level_info()` | `1` (default) |
| `level_warn()` | `2` |
| `level_error()` | `3` |
| `level_off()` | `4` |

| Function | Signature | Description |
|----------|-----------|-------------|
| `set_level` / `get_level` | `(level: int) -> int` / `() -> int` | Global threshold |
| `debug` / `info` / `warn` / `error` | `(ref msg: str) -> int` | Bytes written to stderr, or `0` when filtered out |
| `log` | `(severity: int, ref msg: str) -> int` | Explicit severity |
| `set_file` | `(ref path: str) -> int` | Append to `path`; `0` on success, `-1` if it cannot be opened |
| `close_file` / `has_file` | `() -> int` / `() -> bool` | Manage the sink |
| `info_at` / `warn_at` / `error_at` | `(ref msg: str, level: int) -> int` | Caller-supplied threshold; ignores the global level |

A record is emitted when its severity is at least the configured level. Records
go to stderr and, when a sink is configured, to that file as well.

---

## subprocess

Child processes, run through the platform shell.

| Function | Signature | Description |
|----------|-----------|-------------|
| `run` | `(ref cmd: str) -> int` | Exit code |
| `run_capture` | `(ref cmd: str) -> str` | stdout |
| `run_timeout` | `(ref cmd: str, timeout_ms: int) -> int` | Exit code, `-1` if it could not start, `-2` on timeout; `timeout_ms <= 0` waits forever |
| `quote` | `(ref arg: str) -> str` | Quote one argument for this platform's shell |
| `build_command` | `(ref argv: list[str]) -> str` | Quote and join an argv vector |
| `run_argv` / `run_argv_capture` / `run_argv_timeout` | `(ref argv: list[str], ...)` | argv-vector variants |
| `capture_combined` | `(ref cmd: str) -> str` | stdout and stderr together (`2>&1`) |
| `run_with_stdin_file` / `capture_with_stdin_file` | `(ref cmd: str, ref path: str)` | Redirect stdin from a file |
| `run_with_stdout_file` | `(ref cmd: str, ref path: str) -> int` | Redirect stdout to a file |
| `capture_with_input` | `(ref cmd: str, ref input: str, ref scratch_path: str) -> str` | Feed `input` via a temporary file |

An argv vector is quoted and joined into a shell command line rather than
exec'd directly, because Magic has no exec ABI. Only arguments that need it are
quoted (`cmd.exe` applies its own rules when a command line *starts* with a
quote, so a plain program name is left bare). Redirection helpers build ordinary
shell syntax, which is how stderr capture and stdin-from-file are expressed.

---

## thread

| Type / Function | Signature | Description |
|-----------------|-----------|-------------|
| `JoinHandle` | class | Owns a spawned thread |
| `start` | `(entry: fn(int) -> int, arg: int) -> JoinHandle` | Spawn; `is_valid()` is `false` if it failed |
| `JoinHandle.join` | `() -> int64` | Block and return the entry result; clears the handle |
| `JoinHandle.is_valid` / `raw` | `() -> bool` / `() -> int64` | Inspect the handle |
| `join` | `(ref h: JoinHandle) -> int64` | Free-function form of `join` |
| `handle_from_raw` | `(raw: int64) -> JoinHandle` | Wrap a `spawn_raw` result |
| `spawn_raw` / `join_raw` | | Bare `int64` handles |
| `Mutex` | class | `lock` / `unlock` / `drop` |
| `Channel` | class | `send` / `recv` / `close`, **`int64` payloads only** |

`start` is named that way because `spawn` is a reserved keyword. `join` clears
the handle, so calling it twice is a no-op instead of joining an already-reaped
thread.

A generic `Channel[T]` needs the monomorphised generic-container work that has
not landed yet, so the channel carries `int64` values only.

---

## hashlib

| Function | Signature | Description |
|----------|-----------|-------------|
| `md5` / `sha256` | `(ref data: str) -> str` | Lowercase hex digest of a `str` |
| `md5_bytes` / `sha256_bytes` | `(ref data: list[byte]) -> str` | Hex digest of raw bytes |
| `md5_raw` / `sha256_raw` | `(ref data: list[byte]) -> list[byte]` | Raw digest bytes |
| `new_md5` / `new_sha256` | `() -> Hasher` | Streaming context |
| `Hasher.update_byte` / `update_bytes` / `update_str` | | Feed data incrementally |
| `Hasher.is_valid` / `free` | `() -> bool` / `() -> int` | Manage the context |
| `hexdigest` / `digest` | `(ref h: Hasher) -> str` / `-> list[byte]` | Finalize and read |

`md5` / `sha256` take a `str`, which is NUL-terminated, so they stop at the
first `0` byte; the `list[byte]` entry points and `Hasher` hash every byte.

A `Hasher` owns a runtime context that drop glue does not reclaim — call
`free()`. `hexdigest` finalizes but does not free, so a digest can be read more
than once.

---

## Intrinsic borrow tables

Three tables in the compiler decide how an intrinsic treats a `str` argument and
whether its `str` result is heap-owned: `_HEAP_STR_INTRINSICS` and
`_BORROW_STR_BUILTIN_ARGS` in `magic/codegen.py`, and `_builtin_borrow_modes` in
`magic/ownership.py`. An intrinsic that is absent from the borrow tables is
treated as **taking ownership** of its `str` arguments.

The intrinsics added for `fs` (`__fs_is_dir`, `__fs_mtime`, `__fs_rename`,
`__fs_rmdir`) and `subprocess` (`__process_run_timeout`) are not registered
there, so their stdlib wrappers copy the path or command before the call. That
keeps `ref path` usable in the caller at the cost of one leaked copy per call;
registering the arguments as borrowing would remove both the copy and the leak
without changing any signature.

---

## sys

| Function | Signature | Description |
|----------|-----------|-------------|
| `exit` | `(code: int) -> int` | Terminate process with code |
| `abort` | `() -> int` | Shorthand for `exit(1)` |

---

## os

| Function | Signature | Description |
|----------|-----------|-------------|
| `get_env` | `(ref name: str) -> str` | Read environment variable (empty if missing) |
| `has_env` | `(ref name: str) -> int` | `1` if variable is set and non-empty |

---

## random

The module-level generator is **Wichmann-Hill**, held by the runtime, so a given
seed replays the same stream on every platform (C `rand` gives no such
guarantee).

| Function | Signature | Description |
|----------|-----------|-------------|
| `seed` | `(n: int) -> int` | Seed the global generator |
| `seed_auto` | `() -> int` | Seed from the wall clock and process id |
| `next_int` | `() -> int` | Uniform int in `[0, 2147483646]` |
| `randint` | `(a: int, b: int) -> int` | Uniform int in `[a, b]` |
| `random_below` | `(n: int) -> int` | Value in `[0, n)` |
| `random_range` | `(lo: int, hi: int) -> int` | Uniform int in `[lo, hi]` |
| `choice` | `(ref items: list[int]) -> int` | Random element, `0` when empty |
| `random_float` | `() -> float64` | Uniform in `[0.0, 1.0)` |
| `uniform` | `(lo: float64, hi: float64) -> float64` | Uniform in `[lo, hi)` |
| `normal` | `(mean: float64, stddev: float64) -> float64` | Box-Muller normal deviate |
| `exponential` | `(rate: float64) -> float64` | Exponential deviate; `0.0` when `rate <= 0` |
| `shuffle` | `(mut items: list[int]) -> int` | Fisher-Yates in place; returns the length |
| `shuffled` | `(ref items: list[int]) -> list[int]` | Shuffled copy |
| `sample_below` | `(n: int, count: int) -> list[int]` | `count` distinct values from `[0, n)` |

For a reproducible stream independent of the global one, use the caller-owned
`PrngState` API: `prng_seed`, `prng_next`, `prng_float`, `random_range_prng`,
`choice_prng`, `shuffle_prng`.

> **Behaviour change.** `seed` / `randint` / `random_below` / `random_range` /
> `choice` now draw from Wichmann-Hill instead of C `rand`, so the exact values
> a given seed produces have changed.

Example:

```magic
import random

def main():
    _: int = random.seed(42)
    return random.randint(1, 6)
```

---

## list

Utilities for `list[int]`.

| Function | Signature | Description |
|----------|-----------|-------------|
| `sum` | `(ref items: list[int]) -> int` | Sum elements |
| `maximum` | `(ref items: list[int]) -> int` | Max element (`0` if empty) |
| `minimum` | `(ref items: list[int]) -> int` | Min element (`0` if empty) |
| `contains` | `(ref items: list[int], value: int) -> int` | `1` if present |
| `index_of` | `(ref items: list[int], value: int) -> int` | Index or `-1` |
| `reverse` | `(ref items: list[int]) -> list[int]` | New reversed list |

Example:

```magic
import list

def main():
    xs: list[int] = [1, 2, 3]
    return list.sum(xs)
```

---

## io

| Function | Signature | Description |
|----------|-----------|-------------|
| `println` | `(s: str) -> int` | Print string + newline; returns `0` |
| `print_int` | `(n: int) -> int` | Print integer; returns `0` |

Example:

```magic
import io

def main():
    _: int = io.println("hello")
    return 0
```

---

## convert

Thin wrappers around conversion intrinsics.

| Function | Signature | Description |
|----------|-----------|-------------|
| `int_to_str` | `(n: int) -> str` | Int to decimal string |
| `str_to_int` | `(ref s: str) -> int` | Parse decimal int |
| `chr` | `(code: int) -> str` | ASCII code to one-char string |
| `ord` | `(ref s: str) -> int` | First character code |

---

## requests

HTTP/1.1 client. `https://` URLs work only when the runtime was built with a TLS
backend; see [HTTPS / TLS](#https--tls) below.

| Function | Signature | Description |
|----------|-----------|-------------|
| `get` | `(url: str) -> str` | HTTP GET; returns response body (heap-owned) |
| `post` | `(ref url: str, ref body: str) -> str` | HTTP POST with a `text/plain` body |
| `get_with_headers` | `(ref url: str, ref headers: list[str]) -> str` | GET with extra `Name: value` header lines |
| `get_timeout` | `(ref url: str, timeout_ms: int) -> str` | GET with send/receive timeouts |
| `last_error` | `() -> int` | `0` on success, otherwise a failure code (table below) |
| `ok` | `() -> bool` | `last_error() == 0` |
| `last_status` | `() -> int` | HTTP status line code, `0` when no response was parsed |
| `tls_available` | `() -> int` | `1` when this build links a TLS backend |

### Telling a diagnostic apart from a response body

On failure `get` / `post` return a diagnostic string prefixed with
`magic-http-error: `. Because a server could send any body it likes, the string
alone is not a reliable signal — **check `requests.last_error()`**:

```magic
import requests

def main():
    body: str = requests.get("http://127.0.0.1:8765/")
    if requests.ok() == false:
        return 1
    # body is a real response body here
    return requests.last_status()
```

| Code | Meaning |
|------|---------|
| `0` | success |
| `1` | invalid URL |
| `2` | unsupported scheme (not `http://` or `https://`) |
| `3` | `https://` requested but this build has no TLS backend |
| `4` | TLS handshake or certificate verification failed |
| `5` | Winsock initialization failed |
| `6` | connection failed (DNS or connect) |
| `7` | send failed |
| `8` | receive failed |
| `9` | response exceeded the 1 MiB cap |
| `10` | out of memory |
| `11` | request line/headers exceeded the 8 KiB cap |

`last_status()` reports the HTTP status independently: a `404` is a *successful*
exchange, so `last_error()` stays `0` while `last_status()` returns `404`.

### HTTPS / TLS

TLS lives behind a compile-time seam in `magic/csrc/magic_tls.h`. The default
build links no TLS backend, so `https://` URLs fail with code `3` and the message
`TLS not available in this build; ...` rather than silently downgrading to
plaintext. `requests.tls_available()` reports which build you are on.

To enable it, compile `magic_http.c` with `-DMAGIC_TLS_OPENSSL` plus OpenSSL
include/link flags. With the backend enabled, connections verify the peer
certificate and hostname by default (TLS 1.2 minimum, SNI sent for DNS names).
Three environment variables tune trust:

| Variable | Effect |
|----------|--------|
| `MAGIC_TLS_CA_FILE` | PEM bundle used instead of the system trust store |
| `MAGIC_TLS_CA_DIR` | OpenSSL-hashed CA directory |
| `MAGIC_TLS_INSECURE=1` | Disable peer and hostname verification (testing only) |

Requirements:

- **JIT:** `gcc` must be on `PATH` so `magic_http.c` can be compiled into a shared library and linked with Winsock (`ws2_32` on Windows).
- **AOT (`magic build`):** HTTP support is linked automatically when the program uses `__http_get`.

See also: `examples/http_get.magic`, `examples/stdlib_tour.magic`.

---

## socket

TCP client and server plus UDP datagrams, over opaque `int64` handles. A handle
of `int64(0)` means "not connected / not open" and is how every constructor
reports failure.

### Types

| Type | Purpose |
|------|---------|
| `socket.TcpSocket` | Connected TCP stream (client side or accepted connection) |
| `socket.TcpListener` | Listening TCP socket |
| `socket.UdpSocket` | Bound UDP socket |
| `socket.ConnectTask` / `WriteTask` / `ReadTask` / `AcceptTask` | Awaitable async operations |

### TCP client

| Function | Signature | Description |
|----------|-----------|-------------|
| `connect` | `(ref host: str, port: int) -> TcpSocket` | Blocking connect |
| `send` | `(ref s: TcpSocket, ref data: str) -> int` | Bytes sent, or `-1` |
| `recv` | `(ref s: TcpSocket, max_bytes: int) -> str` | Received bytes; `""` on error or EOF |
| `close` | `(ref s: TcpSocket) -> int` | Close and zero the handle |
| `set_timeout` | `(ref s: TcpSocket, timeout_ms: int) -> int` | Send/receive timeout |
| `peer_port` | `(ref s: TcpSocket) -> int` | Connected peer port, `-1` if unknown |
| `connect_async` / `write_async` / `read_async` | see async section | Awaitable variants |

### TCP server

| Function | Signature | Description |
|----------|-----------|-------------|
| `listen` | `(host: str, port: int, backlog: int) -> TcpListener` | Bind and listen in one step |
| `local_port` | `(ref srv: TcpListener) -> int` | Actual bound port |
| `accept` | `(ref srv: TcpListener) -> TcpSocket` | Blocking accept |
| `accept_timeout` | `(ref srv: TcpListener, timeout_ms: int) -> TcpSocket` | Accept with deadline; handle is `0` on timeout |
| `accept_ready` | `(ref srv: TcpListener) -> int` | `1` when a connection is pending |
| `accept_async` | `(ref srv: TcpListener) -> AcceptTask` | Poll-driven accept task |
| `listener_close` | `(ref srv: TcpListener) -> int` | Close and zero the handle |
| `from_handle` | `(h: int64) -> TcpSocket` | Wrap a raw handle, e.g. `AcceptTask.get_handle()` |

`listen` takes `host` **by value** because the underlying intrinsic consumes the
string; pass a literal or a string you no longer need. An empty host binds the
IPv4 wildcard, and `port` `0` asks the OS for a free port — always read it back
with `local_port` rather than hardcoding a port:

```magic
import socket
import str

def main():
    srv: socket.TcpListener = socket.listen("127.0.0.1", 0, 4)
    port: int = socket.local_port(srv)
    conn: socket.TcpSocket = socket.accept_timeout(srv, 5000)
    if conn.handle == int64(0):
        _t: int = socket.listener_close(srv)
        return 1
    request: str = socket.recv(conn, 1024)
    _s: int = socket.send(conn, request)
    _c: int = socket.close(conn)
    _l: int = socket.listener_close(srv)
    return 0
```

### UDP

| Function | Signature | Description |
|----------|-----------|-------------|
| `udp_open` | `(host: str, port: int) -> UdpSocket` | Create and bind a datagram socket |
| `udp_local_port` | `(ref u: UdpSocket) -> int` | Actual bound port |
| `sendto` | `(ref u: UdpSocket, host: str, port: int, data: str) -> int` | Send one datagram |
| `recvfrom` | `(ref u: UdpSocket, max_bytes: int) -> str` | Receive one datagram |
| `udp_peer_port` | `(ref u: UdpSocket) -> int` | Sender port of the datagram `recvfrom` just returned |
| `udp_peer_ip4` | `(ref u: UdpSocket) -> int64` | Sender IPv4 address in host byte order, `0` if not IPv4 |
| `udp_connect` | `(ref u: UdpSocket, host: str, port: int) -> int` | Pin a default destination |
| `udp_send` | `(ref u: UdpSocket, ref data: str) -> int` | Send to the pinned destination |
| `udp_set_timeout` | `(ref u: UdpSocket, timeout_ms: int) -> int` | Send/receive timeout |
| `udp_close` | `(ref u: UdpSocket) -> int` | Close and zero the handle |

`sendto` and `udp_open` take `host` by value for the same reason as `listen`.
Use `udp_connect` + `udp_send` when every datagram goes to the same peer: that
path borrows `data` instead of consuming it.

Limitations:

- `recv` / `recvfrom` return a NUL-terminated `str`, so payloads containing a `0`
  byte are truncated. Binary datagrams need a `list[byte]` API, which does not
  exist yet.
- IPv6 peer addresses are not exposed numerically; `udp_peer_ip4` returns `0` for
  them while `udp_peer_port` still works.

### Async sockets

`connect_async` / `write_async` / `read_async` register their socket with the
shared poll set (`__poll_register_sock`). `accept_async` deliberately does not:
`WSAPoll` rejects `POLLOUT` on a listening socket and the shared registration
always requests it, so the accept task retries a non-blocking `accept` instead.

`AcceptTask` is currently driven by explicit `poll()` calls rather than `await`:

```magic
task: socket.AcceptTask = socket.accept_async(srv)
ready: int = 0
while ready == 0:
    ready = task.poll()
conn: socket.TcpSocket = socket.from_handle(task.get_handle())
```

`await socket.accept_async(...)` does not compile yet — the type checker resolves
awaited task types from a hardcoded table of async socket methods that does not
include `accept_async`.

Requirements:

- **JIT:** `gcc` must be on `PATH` so `magic_socket.c` can be compiled into a shared library and linked with Winsock (`ws2_32` on Windows).

---

## collections

The generic `HashMap[K,V]` / `Set[T]` support all built-in hash/equality types.
The `int` / `str` combinations reuse the hand-written classes; all other
combinations specialize to the generic C hash table. See [`limitations.md`](limitations.md) §9.

| Type | Methods | Notes |
|------|---------|-------|
| `DequeInt` | `push_back` `push_front` `pop_front` `pop_back` `len` `is_empty` | Double-ended queue of `int` |
| `StackInt` | `push` `pop` `peek` `len` | LIFO stack |
| `MinHeap` | `push` `peek_min` `pop_min` `len` | Binary min-heap over `int` |
| `SetInt` / `SetStr` | `add` `contains` `remove` `len` | Linear-scan sets |
| `MapStrInt` / `MapStrStr` | `set` `get` `has` `remove` `len` | Linear-scan maps, insertion ordered |
| `HashMapStrInt` / `HashMapStrStr` / `HashMapIntInt` / `HashMapIntStr` | `set` `get` `has` `remove` `len` | C hash-table backed |
| `HashSetInt` / `HashSetStr` | `add` `contains` `remove` `len` | C hash-table backed |
| `LinkedListInt` | `push_back` `push_front` `pop_front` `pop_back` `contains` `len` `is_empty` | **list-backed**, not real linked nodes |
| `BSTInt` | `insert` `contains` `len` | **sorted-list backed**, not real tree nodes |
| `HashMap[K, V]` / `Set[T]` | as the concrete hash map/set | Built-in hashes; the generic C implementation also supports `free` |

`get` on a missing key returns zero, `false`, or `""` rather than raising; use `has` first.
There are no `keys()` / `values()` / iteration APIs.

```magic
import collections
from collections import HashMap

def main() -> int:
    m = HashMap[str, int]()
    m.set("a", 1)
    if m.has("a") == 1:
        return m.get("a")
    return 0
```

---

## algo

| Function | Signature | Description |
|----------|-----------|-------------|
| `sort_int` | `(mut xs: list[int]) -> None` | Quicksort in place |
| `binary_search` | `(ref xs: list[int], value: int) -> int` | Index in a sorted list, or `-1` |
| `range` | `(start: int, end: int) -> list[int]` | Half-open `[start, end)` as a list |

`algo.range` builds a list, unlike the `range()` loop form which does not
allocate.

---

## json

| Function | Signature | Description |
|----------|-----------|-------------|
| `loads` | `(ref s: str) -> JsonValue` | Parse one JSON document |
| `dumps` | `(ref v: JsonValue) -> str` | Serialize back to text |

`JsonValue` is a struct with a `kind` tag and scalar payload fields:

| `kind` | Meaning | Payload field |
|--------|---------|---------------|
| `0` | null | — |
| `1` | bool | `bval: bool` |
| `2` | number | `nval: float64` |
| `3` | string | `sval: str` |
| `4` | array | `sval` holds the **raw JSON text** |
| `5` | object | `sval` holds the **raw JSON text** |

> **Limitation.** Arrays and objects are not decoded: the unparsed substring is
> stored verbatim so that `dumps(loads(x))` round-trips, but there is no way to
> index an array or look up an object key. Only scalars are usable as values. See
> [`limitations.md`](limitations.md) §17.

```magic
import json
import str

def main() -> int:
    v: json.JsonValue = json.loads("42")
    return str.eq(json.dumps(v), "42")
```

---

## base64

| Function | Signature | Description |
|----------|-----------|-------------|
| `encode` | `(ref s: str) -> str` | Standard base64 of a `str` (stops at the first `0` byte) |
| `encode_bytes` | `(ref data: list[byte]) -> str` | Base64 of raw bytes |
| `decode` | `(ref s: str) -> list[byte]` | Decode to raw bytes |

---

## path

Pure string manipulation; nothing here touches the filesystem.

| Function | Signature | Description |
|----------|-----------|-------------|
| `join` | `(ref a: str, ref b: str) -> str` | Join two components with a separator |
| `norm` | `(ref p: str) -> str` | Collapse separators, `.` and `..` |
| `basename` | `(ref p: str) -> str` | Final component |
| `dirname` | `(ref p: str) -> str` | Everything before the final component |
| `ext` | `(ref p: str) -> str` | Extension including the dot, or `""` |
| `is_abs` | `(ref p: str) -> bool` | Absolute-path predicate (POSIX root and drive letters) |

---

## url

| Function | Signature | Description |
|----------|-----------|-------------|
| `parse` | `(ref url: str) -> UrlParts` | Split a URL into its components |
| `encode` | `(ref s: str) -> str` | Percent-encode |
| `decode` | `(ref s: str) -> str` | Percent-decode |

`UrlParts` fields: `scheme: str`, `host: str`, `port: int`, `path: str`,
`query: str`. A missing port is `0`; missing path and query are `""`.

---

## time

| Function | Signature | Description |
|----------|-----------|-------------|
| `now` | `() -> int64` | Wall clock, epoch seconds |
| `now_ms` | `() -> int64` | Wall clock, epoch milliseconds |
| `monotonic` | `() -> int64` | Monotonic milliseconds, for measuring intervals |
| `perf_counter` | `() -> int64` | Currently an **alias of `monotonic`** — also milliseconds, not a higher-resolution counter |
| `sleep_ms` | `(ms: int) -> int` | Block the calling thread |

Use `monotonic` for durations — `now` can jump when the system clock is adjusted.
Millisecond resolution is the floor for every clock here.

---

## timezone

| Function | Signature | Description |
|----------|-----------|-------------|
| `utc` | `() -> TimeZone` | Offset `0`, name `"UTC"` |
| `local` | `() -> TimeZone` | Host offset as reported by the C runtime |
| `fixed` | `(offset_minutes: int) -> TimeZone` | Arbitrary fixed offset |
| `to_utc` | `(ref dt: DateTime, ref tz: TimeZone) -> DateTime` | Local wall time to UTC |
| `from_utc` | `(ref dt: DateTime, ref tz: TimeZone) -> DateTime` | UTC to local wall time |

`TimeZone` fields: `offset_minutes: int`, `name: str`. Offsets are fixed — there
is no DST database, so a historical timestamp in a DST zone needs the offset that
was in force at the time.

---

## text

Codepoint-level helpers over the byte-oriented `str` type.

| Function | Signature | Description |
|----------|-----------|-------------|
| `grapheme_len` | `(ref s: str) -> int` | Number of UTF-8 codepoints |
| `grapheme_at` | `(ref s: str, index: int) -> int` | Codepoint at a codepoint index |
| `char_at` | `(ref s: str, index: int) -> int` | **Byte** at a byte index |

`str.char_len` / `str.char_code_at` wrap the same intrinsics; prefer those in new
code. Neither module implements grapheme *cluster* segmentation — combining marks
count separately.

---

## asyncio

| Type / Function | Signature | Description |
|-----------------|-----------|-------------|
| `PollHandle` | class | Base shape of an awaitable: `poll() -> int`, `get() -> int` |
| `SleepTask` | class | Timer task produced by `sleep_ms_async` |
| `ExecutorTask` | class | Thread-pool task produced by `run_in_executor` |
| `EventLoop` | class | `drive(task)` polls until completion |
| `sleep_ms_async` | `(ms: int) -> SleepTask` | Awaitable sleep |
| `run_in_executor` | `(f: fn(int) -> int, x: int) -> ExecutorTask` | Run a blocking function on the C thread pool |
| `run` | `(task: PollHandle) -> int` | Drive a task to completion and return its value |

`poll()` returns `0` while pending, `1` on success and `2` on failure.

```magic
import asyncio

async def work() -> int:
    _: int = await asyncio.sleep_ms_async(30)
    return 42

def main() -> int:
    return asyncio.run(work())
```

See [`limitations.md`](limitations.md) §3 and §4 for the async body and `gather`
restrictions.

---

## errors

Explicit result values for code that prefers not to raise. This is separate from
the built-in `Result[T,E]` / `?` machinery, which is the recommended path.

| Type / Function | Signature | Description |
|-----------------|-----------|-------------|
| `ResultInt` | class | Fields `ok: bool`, `value: int`, `error: str` |
| `ResultStr` | class | Fields `ok: bool`, `value: str`, `error: str` |
| `ok_int` / `err_int` | `(value: int) -> ResultInt` / `(msg: str) -> ResultInt` | Constructors |
| `ok_str` / `err_str` | `(value: str) -> ResultStr` / `(msg: str) -> ResultStr` | Constructors |

---

## test

Minimal assertion helpers for `.magic` test programs. Each returns `1` on
success and `0` on failure, so a test can accumulate a result and return it.

| Function | Signature |
|----------|-----------|
| `assert_eq_int` | `(a: int, b: int) -> int` |
| `assert_eq_str` | `(ref a: str, ref b: str) -> int` |
| `assert_true` | `(v: bool) -> int` |
| `assert_false` | `(v: bool) -> int` |

---

## Examples

| File | Purpose |
|------|---------|
| `examples/stdlib_main.magic` | Minimal `math.mul` demo |
| `examples/stdlib_tour.magic` | math / str / list / convert / random tour |
| `examples/p1_syntax_tour.magic` | Every operator, literal and control-flow form added in P1 |
| `examples/http_get.magic` | HTTP GET via `requests` (needs local server + gcc) |
