[English](../docs/stdlib.md) | **简体中文**

# Magic 标准库

Magic 在 `magic/stdlib/` 下提供 **32 个模块**。按模块名导入（例如 `import math`）。导出函数在链接时 mangling 为 `<module>__<function>`（例如 `math__add`）。

## 语言约束

- `math` 与 `list` 模块是为 **`int`（int32）** 编写的。语言本身有 `float32` / `float64`，`random`、`struct`、`json` 都在用，但 `math` 大部分只处理整数。
- `%` 与 `//` 现在是真正的运算符；`math.mod(a, b)` 作为除零安全的备选保留。`%` 与 `//` 都是 floor 语义——见 [`language_spec.md`](language_spec.md) §11.2。
- 许多标准库函数对 `str` 与 `list` 采用**只读 `ref` 参数**。传入与借用兼容的变量或字面量；复用已 move 的值时注意 use-after-move。
- 返回 `int` 的模块函数与 intrinsic 不能作为裸表达式语句。请赋值，例如 `_: int = io.println("hi")`。
- 标准库模块内不能用裸名调用同模块的另一个导出函数；请用 `private def` 辅助函数、辅助类或 intrinsic。
- `requests`、`socket`、`thread`、`subprocess`、`hashlib` 和 `arena` 使用原生 C 代码。**JIT 模式需要 `PATH` 上有 `gcc`** 来编译/加载对应的运行时动态库。

## 模块索引

| 分类 | 模块 |
|------|------|
| 核心 | [`math`](#math)、[`str`](#str)、[`list`](#list)、[`convert`](#convert)、[`io`](#io)、[`text`](#text) |
| 容器 | [`collections`](#collections)、[`algo`](#algo) |
| 内存 | [`arena`](#arena) |
| 序列化 | [`json`](#json)、[`csv`](#csv)、[`struct`](#struct)、[`base64`](#base64) |
| 文件与系统 | [`file`](#file)、[`fs`](#fs)、[`path`](#path)、[`os`](#os)、[`sys`](#sys)、[`subprocess`](#subprocess) |
| 时间 | [`datetime`](#datetime)、[`time`](#time)、[`timezone`](#timezone) |
| 网络 | [`requests`](#requests)、[`socket`](#socket)、[`url`](#url) |
| 并发 | [`thread`](#thread)、[`asyncio`](#asyncio) |
| 其他 | [`random`](#random)、[`hashlib`](#hashlib)、[`logging`](#logging)、[`errors`](#errors)、[`test`](#test) |

---

## arena

`arena.Arena()` 拥有一组以偏移量递增方式分配的内存块。`alloc_str(s)` 将字符串复制到区域中并返回 `ArenaStr`；`alloc_list(xs)` 为 `list[int]` 创建快照并返回 `ArenaList`。`alloc_int(n)` 返回仅含一个元素的 `ArenaList`。视图的数据不做逐对象引用计数。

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

`ArenaStr.len()` 返回字节数，`to_str()` 返回独立拥有的普通字符串。`ArenaList.len()`、`at(i)`、`to_list()` 分别返回长度、进行边界检查并读取元素、复制成独立的 `list[int]`。句柄和视图都属于创建它们的线程，不是 `Send`。退出作用域或调用 `free()` 会整批释放；再次 `free()` 已消费的绑定会报编译错误，读取失效视图会抛出 `ValueError`。运行时使用不透明的区域 ID，读取前会检查视图地址是否位于存活的内存块中。该 API 暂不支持在区域内分配任意类实例或泛型列表。

## math

整数运算与实用函数。

| 函数 | 签名 | 说明 |
|------|------|------|
| `add` / `sub` / `mul` / `div` | `(a: int, b: int) -> int` | 加、减、乘、整数除 |
| `abs` | `(x: int) -> int` | 绝对值 |
| `min` / `max` | `(a: int, b: int) -> int` | 最小值 / 最大值 |
| `pow` | `(base: int, exp: int) -> int` | 反复相乘实现幂运算 |
| `mod` | `(a: int, b: int) -> int` | 取余（`__mod`，除零安全） |
| `gcd` / `lcm` | `(a: int, b: int) -> int` | 最大公约数 / 最小公倍数 |
| `factorial` | `(n: int) -> int` | 阶乘；`n` 为负返回 `0` |
| `sign` | `(x: int) -> int` | 返回 `-1`、`0` 或 `1` |
| `clamp` | `(x: int, lo: int, hi: int) -> int` | 限制到 `[lo, hi]` |
| `is_even` / `is_odd` | `(n: int) -> int` | 偶数 / 奇数返回 `1` |
| `isqrt` | `(n: int) -> int` | 整数平方根（牛顿法） |

```magic
import math

def main():
    return math.gcd(12, 8) + math.mod(10, 3)
```

---

## str

基于编译器 intrinsic 的字符串辅助函数。

### 字节 vs 字符

`str` 是以 NUL 结尾的 **UTF-8 字节缓冲**。`len`、`char_at`、`slice`、`index_of` 等一律面向**字节**——`str.len("é")` 是 `2` 而不是 `1`。这是对 Python 的有意偏离，且不会更改，因为更改会静默改变现有代码的含义。需要按字符处理时请用码点系列函数：

| 函数 | 签名 | 说明 |
|------|------|------|
| `len` / `byte_len` | `(ref s: str) -> int` | **字节**长度 |
| `char_at` / `byte_at` | `(ref s: str, i: int) -> int` | 字节下标 `i` 处的**字节** |
| `char_len` | `(ref s: str) -> int` | UTF-8 **码点**数 |
| `char_code_at` | `(ref s: str, index: int) -> int` | **码点**下标处的码点 |
| `char_str_at` | `(ref s: str, index: int) -> str` | 码点下标处的码点，返回 UTF-8 字符串 |
| `encode_codepoint` | `(cp: int) -> str` | 把一个码点编码为 UTF-8 |

`to_lower` / `to_upper` **只处理 ASCII**，非 ASCII 字节原样通过。

### 核心

| 函数 | 签名 | 说明 |
|------|------|------|
| `concat` | `(a: str, b: str) -> str` | 拼接 |
| `eq` | `(ref a: str, ref b: str) -> int` | 相等返回 `1` |
| `compare` | `(ref a: str, ref b: str) -> int` | C `strcmp` 的返回值 |
| `is_empty` | `(ref s: str) -> int` | 长度为 `0` 返回 `1` |
| `repeat` | `(ref s: str, n: int) -> str` | 把 `s` 重复 `n` 次 |
| `to_int` | `(ref s: str) -> int` | 解析十进制整数 |
| `from_int` | `(n: int) -> str` | 整数格式化为字符串 |
| `from_int64` / `from_float64` | `(n: int64) -> str` / `(x: float64) -> str` | 数值格式化 |
| `split` / `join` | `(ref s: str, ref sep: str) -> list[str]` / `(ref parts: list[str], ref sep: str) -> str` | 切分与连接 |
| `trim` / `lstrip` / `rstrip` | `(ref s: str) -> str` | 去除 ASCII 空白 |
| `to_lower` / `to_upper` | `(ref s: str) -> str` | ASCII 大小写折叠 |
| `starts_with` / `ends_with` / `contains` | `(ref s: str, ref needle: str) -> bool` | 子串判定 |
| `slice` | `(ref s: str, start: int, end: int) -> str` | 字节区间 `[start, end)` |
| `replace` | `(ref s: str, ref old: str, ref new: str) -> str` | 替换全部出现 |

### 查找

| 函数 | 签名 | 说明 |
|------|------|------|
| `index_of` | `(ref s: str, ref needle: str) -> int` | 首个匹配的**起始**字节下标，未找到为 `-1` |
| `index_of_from` | `(ref s: str, ref needle: str, from_idx: int) -> int` | 同上，从 `from_idx` 开始扫描 |
| `last_index_of` | `(ref s: str, ref needle: str) -> int` | 最后一个匹配的起始字节下标，未找到为 `-1` |

> **行为变更。** `index_of` 此前返回 `start + len(needle) - 1`，是一个 bug：`str.index_of("abcabc", "ca")` 曾返回 `3`，现在返回 `2`。空 needle 在 `0` 处匹配。

```magic
import str

def main():
    rep: str = str.repeat("ab", 2)
    return str.len(rep)
```

---

## file

基于不透明 `int64` 句柄的带缓冲文件 IO。句柄为 `int64(0)` 表示「未打开」，也是 `open` 报告失败的方式。

| 函数 | 签名 | 说明 |
|------|------|------|
| `open` | `(ref path: str, ref mode: str) -> File` | `mode` 是 C `fopen` 模式；建议 `"rb"` / `"wb"` / `"ab"` |
| `close` | `(ref f: File) -> int` | 关闭并清零句柄 |
| `read_all` | `(ref f: File) -> str` | 整个文件作为 `str` |
| `write` | `(ref f: File, ref data: str) -> int` | 写入字节数 |
| `read_line` | `(ref f: File) -> str` | 一行，去掉换行；EOF 返回 `""` |
| `read_lines` | `(ref f: File) -> list[str]` | 剩余所有行 |
| `read_bytes` | `(ref f: File) -> list[byte]` | 读到 EOF |
| `read_bytes_upto` | `(ref f: File, max_bytes: int) -> list[byte]` | 最多读 `max_bytes` |
| `write_bytes` | `(ref f: File, ref data: list[byte]) -> int` | 写入字节数 |
| `read_byte` / `write_byte` | `(ref f: File) -> int` / `(ref f: File, value: int) -> int` | 单字节；`read_byte` 在 EOF 返回 `-1` |
| `flush` | `(ref f: File) -> int` | 成功返回 `0` |
| `tell` | `(ref f: File) -> int64` | 当前偏移，出错为 `-1` |
| `seek` | `(ref f: File, offset: int64, whence: int) -> int` | `whence`：`0` 起始、`1` 当前、`2` 末尾 |
| `seek_start` / `seek_current` / `seek_end` / `rewind` | | `seek` 的具名封装 |
| `at_eof` | `(ref f: File) -> bool` | 预读一个字节再退回 |

`read_line` 每次只消费一行，而不是一次性把文件读进内存，因此可以与 `tell` / `seek` / `read_byte` 正确交错使用。`read_bytes` / `write_bytes` 逐字节经运行时传递，能完整往返 `0` 字节；`read_all` / `write` 走 `str`，会在第一个 `0` 处截断。

`read_line` 对空行和文件末尾都返回 `""`——用 `at_eof` 区分。CRLF 结尾会连同 LF 一起去掉；行内单独的 CR 作为数据保留。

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

文件系统元数据与目录操作。

| 函数 | 签名 | 说明 |
|------|------|------|
| `exists` | `(ref path: str) -> bool` | 路径是否存在 |
| `is_dir` / `is_file` | `(ref path: str) -> bool` | 路径不存在时为 `false` |
| `mtime` | `(ref path: str) -> int64` | 修改时间（epoch 秒），不可用为 `-1` |
| `stat_size` | `(ref path: str) -> int64` | 字节大小 |
| `mkdir` / `rmdir` | `(ref path: str) -> int` | 成功返回 `0` |
| `remove` | `(ref path: str) -> int` | 删除文件 |
| `rename` | `(ref src: str, ref dst: str) -> int` | 移动，覆盖已存在的 `dst` |
| `list_dir` | `(ref path: str) -> list[str]` | 条目名，不含 `.` 与 `..` |

`is_dir`、`is_file`、`mtime`、`rmdir`、`rename` 内部会拷贝路径参数，因此调用后 `ref path` 在调用方仍可用。原因见英文版的 [Intrinsic borrow tables](../docs/stdlib.md#intrinsic-borrow-tables)。

---

## csv

RFC 4180 读写。

| 函数 | 签名 | 说明 |
|------|------|------|
| `read_rows` | `(ref path: str) -> list[str]` | 原始记录；引号字段内的换行保留在该记录中 |
| `row_count` | `(ref path: str) -> int` | 记录数 |
| `read_fields` | `(ref path: str, row: int) -> list[str]` | 第 `row` 行（从 0 起）的字段；越界返回空列表 |
| `field` | `(ref path: str, row: int, col: int) -> str` | 单个字段；越界返回 `""` |
| `parse_row` | `(ref record: str) -> list[str]` | 把一条记录切分为字段 |
| `field_count` | `(ref record: str) -> int` | 一条记录的字段数 |
| `format_row` | `(ref fields: list[str]) -> str` | 一条带引号的记录，不含结尾换行 |
| `quote` | `(ref field: str) -> str` | 必要时给字段加引号 |
| `write_row` | `(ref path: str, ref fields: list[str]) -> int` | 追加一条记录；返回写入字节数 |

字段包含逗号、`"`、CR 或 LF 时会被加引号；内嵌引号写作 `""`，读回时还原。

---

## struct

风格类似 Python `struct` 的二进制打包。格式串是可选的字节序前缀加类型码：

| 前缀 | 含义 |
|------|------|
| `<` | 小端（`=` 与 `@` 同义，因为当前所有目标都是小端） |
| `>` / `!` | 大端 / 网络序 |

| 类型码 | 宽度 | 含义 |
|--------|------|------|
| `b` / `B` | 1 | 有/无符号 8 位 |
| `h` / `H` | 2 | 有/无符号 16 位 |
| `i` / `I`、`l` / `L` | 4 | 有/无符号 32 位 |
| `q` / `Q` | 8 | 有/无符号 64 位 |
| `f` | 4 | IEEE-754 binary32 |
| `d` | 8 | IEEE-754 binary64 |
| `x` | 1 | 零填充字节，不消费值 |

| 函数 | 签名 | 说明 |
|------|------|------|
| `calcsize` | `(ref fmt: str) -> int` | 打包后字节数 |
| `pack` / `pack64` | `(ref fmt: str, n: int) -> list[byte]` | 单个整数 |
| `unpack_i32` / `unpack_i64` | `(ref fmt: str, ref bs: list[byte]) -> int` / `-> int64` | 单个整数 |
| `pack_ints` / `unpack_ints` | `(ref fmt: str, ref values: list[int64]) -> list[byte]` / 反向 | 多字段整数 |
| `pack_float` / `unpack_float` | `(ref fmt: str, x: float64) -> list[byte]` / 反向 | 单个浮点 |
| `unpack_float_at` | `(ref fmt: str, ref bs: list[byte], index: int) -> float64` | `index` 只计浮点项 |
| `append_int` / `append_float` | `(mut out: list[byte], ref fmt: str, ...) -> int` | 向缓冲追加一项 |
| `append_bytes` | `(mut out: list[byte], ref src: list[byte]) -> int` | 拼接字节列表 |
| `pack_f64` / `unpack_f64` / `pack_f32` / `unpack_f32` | | 小端浮点简写 |
| `pack_i32_le` / `unpack_i32_le` / `pack_i64_le` / `unpack_i64_le` | | 固定小端整数简写 |

限制：

- 整数以 `int64` 传递，浮点一次一个，因此混合两者的记录需要用 `append_int` / `append_float` 构造，再用 `unpack_ints` 加 `unpack_float_at` 读回。`list[float64]` 目前还不能跨 Magic 列表边界传递。
- 高位为 1 的 `Q` 会绕回成负的 `int64`：Magic 没有无符号 64 位类型。
- 浮点编码对正常值是精确的。次正规数向零舍入，`f` 的尾数四舍五入到最近，无穷与 NaN 无法表示（打包时饱和到指数上限，解包得到一个极大值）。

---

## datetime

| 函数 | 签名 | 说明 |
|------|------|------|
| `from_epoch` / `to_epoch` | `(secs: int64) -> DateTime` / `(ref dt: DateTime) -> int64` | 整秒 |
| `from_epoch_millis` / `to_epoch_millis` | | 亚秒，保留 `micro` |
| `from_epoch_micros` / `to_epoch_micros` | | 亚秒，保留 `micro` |
| `format` | `(ref dt: DateTime, ref fmt: str) -> str` | strftime 子集 |
| `parse` | `(ref text: str, ref fmt: str) -> DateTime` | 数值型指令的 `format` 逆操作 |
| `is_valid` | `(ref dt: DateTime) -> bool` | 范围检查，例如用于校验 `parse` 结果 |
| `weekday` | `(ref dt: DateTime) -> int` | `0` 周日 .. `6` 周六 |
| `day_of_year` | `(ref dt: DateTime) -> int` | `1`..`366` |
| `add_days` / `diff_seconds` | | 算术 |
| `is_leap` / `days_in_month` | | 日历辅助 |

`format` 支持的指令：`%Y %y %m %d %H %I %M %S %f %j %a %A %b %B %p %s %%`。未知指令原样输出而不是被丢弃。`parse` 理解其中的数值型指令（`%Y %y %m %d %H %I %M %S %f %j`）以及 `%p`；`fmt` 中的字面字符必须与 `text` 对齐，无法解析的字段保留其 epoch 默认值。

> **行为变更。** `format` 此前完全忽略 `fmt` 参数，总是输出 `YYYY-MM-DD HH:MM:SS`。现在它会遵循 `fmt`，因此传入不同模式会得到不同结果。

`to_epoch` 返回整秒并有意丢弃 `micro`（亚秒字段）；需要亚秒精度请用 `to_epoch_micros` / `to_epoch_millis`。

---

## time

| 函数 | 签名 | 说明 |
|------|------|------|
| `now` | `() -> int64` | 墙上时钟，epoch 秒 |
| `now_ms` | `() -> int64` | 墙上时钟，epoch 毫秒 |
| `monotonic` | `() -> int64` | 单调毫秒，用于测量时间间隔 |
| `perf_counter` | `() -> int64` | 目前是 **`monotonic` 的别名**——同样是毫秒，不是更高精度的计数器 |
| `sleep_ms` | `(ms: int) -> int` | 阻塞当前线程 |

测量耗时请用 `monotonic`——`now` 会在系统时钟被调整时跳变。这里所有时钟的精度下限都是毫秒。

---

## timezone

| 函数 | 签名 | 说明 |
|------|------|------|
| `utc` | `() -> TimeZone` | 偏移 `0`，名称 `"UTC"` |
| `local` | `() -> TimeZone` | C 运行时报告的本机偏移，名称 `"Local"` |
| `fixed` | `(offset_minutes: int) -> TimeZone` | 任意固定偏移 |
| `to_utc` | `(ref dt: DateTime, ref tz: TimeZone) -> DateTime` | 本地墙上时间转 UTC |
| `from_utc` | `(ref dt: DateTime, ref tz: TimeZone) -> DateTime` | UTC 转本地墙上时间 |

`TimeZone` 字段：`offset_minutes: int`、`name: str`。偏移是固定的——没有 DST 数据库，因此处理夏令时地区的历史时间戳需要自行给出当时生效的偏移。

---

## logging

输出到 stderr 的分级日志，可选文件 sink。级别与 sink 都是进程级的运行时状态，因为 Magic 目前没有模块级可变绑定。

| 级别 | 值 |
|------|-----|
| `level_debug()` | `0` |
| `level_info()` | `1`（默认） |
| `level_warn()` | `2` |
| `level_error()` | `3` |
| `level_off()` | `4` |

| 函数 | 签名 | 说明 |
|------|------|------|
| `set_level` / `get_level` | `(level: int) -> int` / `() -> int` | 全局阈值 |
| `debug` / `info` / `warn` / `error` | `(ref msg: str) -> int` | 写入 stderr 的字节数；被过滤时为 `0` |
| `log` | `(severity: int, ref msg: str) -> int` | 显式指定严重级别 |
| `set_file` | `(ref path: str) -> int` | 追加到 `path`；成功 `0`，打不开 `-1` |
| `close_file` / `has_file` | `() -> int` / `() -> bool` | 管理 sink |
| `info_at` / `warn_at` / `error_at` | `(ref msg: str, level: int) -> int` | 调用方给定阈值，忽略全局级别 |

严重级别不低于配置级别的记录会被输出。记录写到 stderr，若配置了 sink 也一并写入该文件。

---

## subprocess

通过平台 shell 运行子进程。

| 函数 | 签名 | 说明 |
|------|------|------|
| `run` | `(ref cmd: str) -> int` | 退出码 |
| `run_capture` | `(ref cmd: str) -> str` | stdout |
| `run_timeout` | `(ref cmd: str, timeout_ms: int) -> int` | 退出码；启动失败 `-1`，超时 `-2`；`timeout_ms <= 0` 表示无限等待 |
| `quote` | `(ref arg: str) -> str` | 按本平台 shell 规则给单个参数加引号 |
| `build_command` | `(ref argv: list[str]) -> str` | 给 argv 向量加引号并拼接 |
| `run_argv` / `run_argv_capture` / `run_argv_timeout` | `(ref argv: list[str], ...)` | argv 向量版本 |
| `capture_combined` | `(ref cmd: str) -> str` | stdout 与 stderr 合并（`2>&1`） |
| `run_with_stdin_file` / `capture_with_stdin_file` | `(ref cmd: str, ref path: str)` | 从文件重定向 stdin |
| `run_with_stdout_file` | `(ref cmd: str, ref path: str) -> int` | 把 stdout 重定向到文件 |
| `capture_with_input` | `(ref cmd: str, ref input: str, ref scratch_path: str) -> str` | 通过临时文件喂入 `input` |

argv 向量是被加引号拼接成 shell 命令行的，而不是直接 exec，因为 Magic 没有 exec ABI。只有需要的参数才加引号（`cmd.exe` 在命令行以引号*开头*时有自己的规则，因此单纯的程序名不加引号）。重定向辅助函数生成的是普通 shell 语法，这也是 stderr 捕获与 stdin 重定向的实现方式。

---

## thread

| 类型 / 函数 | 签名 | 说明 |
|-------------|------|------|
| `JoinHandle` | class | 持有一个已创建的线程 |
| `start` | `(entry: fn(int) -> int, arg: int) -> JoinHandle` | 创建线程；失败时 `is_valid()` 为 `false` |
| `JoinHandle.join` | `() -> int64` | 阻塞并返回入口函数结果；清空句柄 |
| `JoinHandle.is_valid` / `raw` | `() -> bool` / `() -> int64` | 检视句柄 |
| `join` | `(ref h: JoinHandle) -> int64` | `join` 的自由函数形式 |
| `handle_from_raw` | `(raw: int64) -> JoinHandle` | 包装 `spawn_raw` 的结果 |
| `spawn_raw` / `join_raw` | | 裸 `int64` 句柄 |
| `Mutex` | class | `lock` / `unlock` / `drop` |
| `Channel` | class | `send` / `recv` / `close`，**只支持 `int64` 载荷** |

之所以叫 `start` 而不是 `spawn`，是因为 `spawn` 是保留关键字。`join` 会清空句柄，因此调用两次是 no-op，而不是去 join 一个已回收的线程。

泛型 `Channel[T]` 依赖尚未落地的单态化泛型容器工作，因此 channel 目前只传 `int64`。

---

## hashlib

| 函数 | 签名 | 说明 |
|------|------|------|
| `md5` / `sha256` | `(ref data: str) -> str` | `str` 的小写十六进制摘要 |
| `md5_bytes` / `sha256_bytes` | `(ref data: list[byte]) -> str` | 原始字节的十六进制摘要 |
| `md5_raw` / `sha256_raw` | `(ref data: list[byte]) -> list[byte]` | 原始摘要字节 |
| `new_md5` / `new_sha256` | `() -> Hasher` | 流式上下文 |
| `Hasher.update_byte` / `update_bytes` / `update_str` | | 增量喂入数据 |
| `Hasher.is_valid` / `free` | `() -> bool` / `() -> int` | 管理上下文 |
| `hexdigest` / `digest` | `(ref h: Hasher) -> str` / `-> list[byte]` | 完成并读取 |

`md5` / `sha256` 接受 `str`，而 `str` 以 NUL 结尾，因此它们会在第一个 `0` 字节处停止；`list[byte]` 入口与 `Hasher` 会哈希每个字节。

`Hasher` 持有 drop glue 不会回收的运行时上下文——请调用 `free()`。`hexdigest` 只做 finalize 不释放，因此摘要可以读多次。

---

## sys

| 函数 | 签名 | 说明 |
|------|------|------|
| `exit` | `(code: int) -> int` | 以指定退出码终止进程 |
| `abort` | `() -> int` | `exit(1)` 的简写 |

## os

| 函数 | 签名 | 说明 |
|------|------|------|
| `get_env` | `(ref name: str) -> str` | 读取环境变量（不存在为空） |
| `has_env` | `(ref name: str) -> int` | 已设置且非空时返回 `1` |

---

## random

模块级生成器是 **Wichmann-Hill**，状态存放在运行时，因此同一个种子在任何平台都重放同一个序列（C `rand` 没有这个保证）。

| 函数 | 签名 | 说明 |
|------|------|------|
| `seed` | `(n: int) -> int` | 为全局生成器设种 |
| `seed_auto` | `() -> int` | 用墙上时钟与进程号设种 |
| `next_int` | `() -> int` | `[0, 2147483646]` 内均匀整数 |
| `randint` | `(a: int, b: int) -> int` | `[a, b]` 内均匀整数 |
| `random_below` | `(n: int) -> int` | `[0, n)` 内的值 |
| `random_range` | `(lo: int, hi: int) -> int` | `[lo, hi]` 内均匀整数 |
| `choice` | `(ref items: list[int]) -> int` | 随机取一个元素，空列表返回 `0` |
| `random_float` | `() -> float64` | `[0.0, 1.0)` 内均匀分布 |
| `uniform` | `(lo: float64, hi: float64) -> float64` | `[lo, hi)` 内均匀分布 |
| `normal` | `(mean: float64, stddev: float64) -> float64` | Box-Muller 正态随机数 |
| `exponential` | `(rate: float64) -> float64` | 指数分布；`rate <= 0` 返回 `0.0` |
| `shuffle` | `(mut items: list[int]) -> int` | 原地 Fisher-Yates；返回长度 |
| `shuffled` | `(ref items: list[int]) -> list[int]` | 打乱后的副本 |
| `sample_below` | `(n: int, count: int) -> list[int]` | 从 `[0, n)` 取 `count` 个互不相同的值 |

需要独立于全局状态的可复现序列时，用调用方持有状态的 `PrngState` API：`prng_seed`、`prng_next`、`prng_float`、`random_range_prng`、`choice_prng`、`shuffle_prng`。

> **行为变更。** `seed` / `randint` / `random_below` / `random_range` / `choice` 现在取自 Wichmann-Hill 而非 C `rand`，因此同一个种子产生的具体数值已经改变。

```magic
import random

def main():
    _: int = random.seed(42)
    return random.randint(1, 6)
```

---

## list

`list[int]` 的实用函数。

| 函数 | 签名 | 说明 |
|------|------|------|
| `sum` | `(ref items: list[int]) -> int` | 求和 |
| `maximum` / `minimum` | `(ref items: list[int]) -> int` | 最大 / 最小元素（空列表为 `0`） |
| `contains` | `(ref items: list[int], value: int) -> int` | 存在返回 `1` |
| `index_of` | `(ref items: list[int], value: int) -> int` | 下标，未找到为 `-1` |
| `reverse` | `(ref items: list[int]) -> list[int]` | 新的逆序列表 |

---

## collections

泛型 `HashMap[K,V]` / `Set[T]` 支持所有内建哈希与相等类型。`int` / `str` 组合沿用手写类，其余组合使用通用 C 哈希表。见 [`limitations.md`](limitations.md) §9。

| 类型 | 方法 | 说明 |
|------|------|------|
| `DequeInt` | `push_back` `push_front` `pop_front` `pop_back` `len` `is_empty` | `int` 双端队列 |
| `StackInt` | `push` `pop` `peek` `len` | LIFO 栈 |
| `MinHeap` | `push` `peek_min` `pop_min` `len` | `int` 二叉小顶堆 |
| `SetInt` / `SetStr` | `add` `contains` `remove` `len` | 线性扫描集合 |
| `MapStrInt` / `MapStrStr` | `set` `get` `has` `remove` `len` | 线性扫描映射，保持插入顺序 |
| `HashMapStrInt` / `HashMapStrStr` / `HashMapIntInt` / `HashMapIntStr` | `set` `get` `has` `remove` `len` | 由 C 哈希表支撑 |
| `HashSetInt` / `HashSetStr` | `add` `contains` `remove` `len` | 由 C 哈希表支撑 |
| `LinkedListInt` | `push_back` `push_front` `pop_front` `pop_back` `contains` `len` `is_empty` | **list 后备实现**，不是真的链表节点 |
| `BSTInt` | `insert` `contains` `len` | **有序 list 后备实现**，不是真的树节点 |
| `HashMap[K, V]` / `Set[T]` | 同具体哈希映射或集合 | 支持内建哈希类型；通用 C 实现还支持 `free` |

对不存在的键调用 `get` 返回零值、`false` 或 `""`，不抛异常；如需区分，请先用 `has` 判断。这些类都没有 `keys()` / `values()` 与迭代 API。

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

| 函数 | 签名 | 说明 |
|------|------|------|
| `sort_int` | `(mut xs: list[int]) -> None` | 原地快速排序 |
| `binary_search` | `(ref xs: list[int], value: int) -> int` | 在有序列表中的下标，未找到为 `-1` |
| `range` | `(start: int, end: int) -> list[int]` | 半开区间 `[start, end)` 的列表 |

`algo.range` 会构造一个列表，而循环里的 `range()` 形式不分配内存。

---

## io

| 函数 | 签名 | 说明 |
|------|------|------|
| `println` | `(s: str) -> int` | 打印字符串并换行；返回 `0` |
| `print_int` | `(n: int) -> int` | 打印整数；返回 `0` |

## convert

转换 intrinsic 的薄封装。

| 函数 | 签名 | 说明 |
|------|------|------|
| `int_to_str` | `(n: int) -> str` | 整数转十进制字符串 |
| `str_to_int` | `(ref s: str) -> int` | 解析十进制整数 |
| `chr` | `(code: int) -> str` | ASCII 码转单字符字符串 |
| `ord` | `(ref s: str) -> int` | 首字符码 |

## text

面向码点的辅助函数，作用于按字节存储的 `str`。

| 函数 | 签名 | 说明 |
|------|------|------|
| `grapheme_len` | `(ref s: str) -> int` | UTF-8 码点数 |
| `grapheme_at` | `(ref s: str, index: int) -> int` | 码点下标处的码点 |
| `char_at` | `(ref s: str, index: int) -> int` | 字节下标处的**字节** |

`str.char_len` / `str.char_code_at` 封装的是同一批 intrinsic，新代码建议用后者。两个模块都**没有**实现 grapheme *簇* 切分——组合记号会被单独计数。

---

## json

| 函数 | 签名 | 说明 |
|------|------|------|
| `loads` | `(ref s: str) -> JsonValue` | 解析一个 JSON 文档 |
| `dumps` | `(ref v: JsonValue) -> str` | 序列化回文本 |

`JsonValue` 是带 `kind` 标记与标量字段的 struct：

| `kind` | 含义 | 载荷字段 |
|--------|------|----------|
| `0` | null | — |
| `1` | bool | `bval: bool` |
| `2` | number | `nval: float64` |
| `3` | string | `sval: str` |
| `4` | array | `sval` 存**原始 JSON 文本** |
| `5` | object | `sval` 存**原始 JSON 文本** |

> **限制。** 数组与对象不会被解码：未解析的子串被原样保存，因此 `dumps(loads(x))` 能往返，但无法索引数组或按键取对象成员。只有标量可以作为值使用。见 [`limitations.md`](limitations.md) §17。

```magic
import json
import str

def main() -> int:
    v: json.JsonValue = json.loads("42")
    return str.eq(json.dumps(v), "42")
```

---

## base64

| 函数 | 签名 | 说明 |
|------|------|------|
| `encode` | `(ref s: str) -> str` | `str` 的标准 base64（在第一个 `0` 字节处停止） |
| `encode_bytes` | `(ref data: list[byte]) -> str` | 原始字节的 base64 |
| `decode` | `(ref s: str) -> list[byte]` | 解码为原始字节 |

## path

纯字符串操作，不触碰文件系统。

| 函数 | 签名 | 说明 |
|------|------|------|
| `join` | `(ref a: str, ref b: str) -> str` | 用分隔符连接两个部分 |
| `norm` | `(ref p: str) -> str` | 折叠分隔符、`.` 与 `..` |
| `basename` | `(ref p: str) -> str` | 最后一个部分 |
| `dirname` | `(ref p: str) -> str` | 最后一个部分之前的全部内容 |
| `ext` | `(ref p: str) -> str` | 含点的扩展名，无扩展名为 `""` |
| `is_abs` | `(ref p: str) -> bool` | 绝对路径判定（POSIX 根与盘符） |

## url

| 函数 | 签名 | 说明 |
|------|------|------|
| `parse` | `(ref url: str) -> UrlParts` | 把 URL 拆成各部分 |
| `encode` | `(ref s: str) -> str` | 百分号编码 |
| `decode` | `(ref s: str) -> str` | 百分号解码 |

`UrlParts` 字段：`scheme: str`、`host: str`、`port: int`、`path: str`、`query: str`。缺失端口为 `0`，缺失 path 与 query 为 `""`。

---

## requests

HTTP/1.1 客户端。`https://` URL 只在运行时构建时带了 TLS 后端才可用，见下方 [HTTPS / TLS](#https--tls)。

| 函数 | 签名 | 说明 |
|------|------|------|
| `get` | `(url: str) -> str` | HTTP GET；返回响应体（堆分配） |
| `post` | `(ref url: str, ref body: str) -> str` | 以 `text/plain` 体发起 POST |
| `get_with_headers` | `(ref url: str, ref headers: list[str]) -> str` | 带额外 `Name: value` 头行的 GET |
| `get_timeout` | `(ref url: str, timeout_ms: int) -> str` | 带收发超时的 GET |
| `last_error` | `() -> int` | 成功为 `0`，否则为下表中的失败码 |
| `ok` | `() -> bool` | 即 `last_error() == 0` |
| `last_status` | `() -> int` | HTTP 状态行的状态码，未解析到响应为 `0` |
| `tls_available` | `() -> int` | 本次构建链接了 TLS 后端时为 `1` |

### 区分诊断信息与响应体

失败时 `get` / `post` 返回以 `magic-http-error: ` 开头的诊断字符串。由于服务器可以返回任意内容，仅凭字符串并不可靠——**请检查 `requests.last_error()`**：

```magic
import requests

def main():
    body: str = requests.get("http://127.0.0.1:8765/")
    if requests.ok() == false:
        return 1
    return requests.last_status()
```

| 码 | 含义 |
|----|------|
| `0` | 成功 |
| `1` | URL 无效 |
| `2` | 不支持的 scheme（非 `http://` 或 `https://`） |
| `3` | 请求了 `https://` 但本次构建没有 TLS 后端 |
| `4` | TLS 握手或证书校验失败 |
| `5` | Winsock 初始化失败 |
| `6` | 连接失败（DNS 或 connect） |
| `7` | 发送失败 |
| `8` | 接收失败 |
| `9` | 响应超过 1 MiB 上限 |
| `10` | 内存不足 |
| `11` | 请求行/头超过 8 KiB 上限 |

`last_status()` 独立报告 HTTP 状态：`404` 是一次*成功*的交互，因此 `last_error()` 仍为 `0`，而 `last_status()` 返回 `404`。

### HTTPS / TLS

TLS 位于 `magic/csrc/magic_tls.h` 的编译期接缝之后。默认构建不链接任何 TLS 后端，因此 `https://` URL 会以错误码 `3` 与 `TLS not available in this build; ...` 失败，而不是静默降级为明文。`requests.tls_available()` 可判断当前是哪种构建。

启用方式：编译 `magic_http.c` 时加 `-DMAGIC_TLS_OPENSSL` 以及 OpenSSL 的 include/link 参数。后端启用后，连接默认校验对端证书与主机名（最低 TLS 1.2，对 DNS 名发送 SNI）。三个环境变量可调整信任配置：

| 变量 | 作用 |
|------|------|
| `MAGIC_TLS_CA_FILE` | 用指定 PEM 包代替系统信任库 |
| `MAGIC_TLS_CA_DIR` | OpenSSL 哈希格式的 CA 目录 |
| `MAGIC_TLS_INSECURE=1` | 关闭对端与主机名校验（仅供测试） |

要求：

- **JIT：** `PATH` 上需有 `gcc`，以便把 `magic_http.c` 编译为动态库并与 Winsock 链接（Windows 上是 `ws2_32`）。
- **AOT（`magic build`）：** 程序使用 `__http_get` 时会自动链接 HTTP 支持。

---

## socket

TCP 客户端与服务端，以及 UDP 数据报，均基于不透明 `int64` 句柄。句柄为 `int64(0)` 表示「未连接 / 未打开」，也是所有构造函数报告失败的方式。

### 类型

| 类型 | 用途 |
|------|------|
| `socket.TcpSocket` | 已连接的 TCP 流（客户端侧或 accept 得到的连接） |
| `socket.TcpListener` | 监听中的 TCP socket |
| `socket.UdpSocket` | 已绑定的 UDP socket |
| `socket.ConnectTask` / `WriteTask` / `ReadTask` / `AcceptTask` | 可等待的异步操作 |

### TCP 客户端

| 函数 | 签名 | 说明 |
|------|------|------|
| `connect` | `(ref host: str, port: int) -> TcpSocket` | 阻塞连接 |
| `send` | `(ref s: TcpSocket, ref data: str) -> int` | 发送字节数，出错 `-1` |
| `recv` | `(ref s: TcpSocket, max_bytes: int) -> str` | 收到的字节；出错或 EOF 返回 `""` |
| `close` | `(ref s: TcpSocket) -> int` | 关闭并清零句柄 |
| `set_timeout` | `(ref s: TcpSocket, timeout_ms: int) -> int` | 收发超时 |
| `peer_port` | `(ref s: TcpSocket) -> int` | 对端端口，未知为 `-1` |
| `connect_async` / `write_async` / `read_async` | 见异步小节 | 可等待版本 |

### TCP 服务端

| 函数 | 签名 | 说明 |
|------|------|------|
| `listen` | `(host: str, port: int, backlog: int) -> TcpListener` | 一步完成 bind 与 listen |
| `local_port` | `(ref srv: TcpListener) -> int` | 实际绑定的端口 |
| `accept` | `(ref srv: TcpListener) -> TcpSocket` | 阻塞 accept |
| `accept_timeout` | `(ref srv: TcpListener, timeout_ms: int) -> TcpSocket` | 带超时的 accept；超时时句柄为 `0` |
| `accept_ready` | `(ref srv: TcpListener) -> int` | 有连接待处理时为 `1` |
| `accept_async` | `(ref srv: TcpListener) -> AcceptTask` | poll 驱动的 accept 任务 |
| `listener_close` | `(ref srv: TcpListener) -> int` | 关闭并清零句柄 |
| `from_handle` | `(h: int64) -> TcpSocket` | 包装裸句柄，例如 `AcceptTask.get_handle()` |

`listen` 的 `host` 是**按值**传递的，因为底层 intrinsic 会消费该字符串；请传字面量或不再使用的字符串。空 host 绑定 IPv4 通配地址，`port` 为 `0` 表示让操作系统分配空闲端口——这时务必用 `local_port` 读回，而不是硬编码端口：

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

| 函数 | 签名 | 说明 |
|------|------|------|
| `udp_open` | `(host: str, port: int) -> UdpSocket` | 创建并绑定数据报 socket |
| `udp_local_port` | `(ref u: UdpSocket) -> int` | 实际绑定的端口 |
| `sendto` | `(ref u: UdpSocket, host: str, port: int, data: str) -> int` | 发送一个数据报 |
| `recvfrom` | `(ref u: UdpSocket, max_bytes: int) -> str` | 接收一个数据报 |
| `udp_peer_port` | `(ref u: UdpSocket) -> int` | 刚刚 `recvfrom` 那个数据报的发送方端口 |
| `udp_peer_ip4` | `(ref u: UdpSocket) -> int64` | 发送方 IPv4 地址（主机字节序），非 IPv4 为 `0` |
| `udp_connect` | `(ref u: UdpSocket, host: str, port: int) -> int` | 固定默认目标 |
| `udp_send` | `(ref u: UdpSocket, ref data: str) -> int` | 发往固定目标 |
| `udp_set_timeout` | `(ref u: UdpSocket, timeout_ms: int) -> int` | 收发超时 |
| `udp_close` | `(ref u: UdpSocket) -> int` | 关闭并清零句柄 |

`sendto` 与 `udp_open` 的 `host` 按值传递，原因同 `listen`。所有数据报都发往同一对端时，用 `udp_connect` + `udp_send`：那条路径借用而不是消费 `data`。

限制：

- `recv` / `recvfrom` 返回以 NUL 结尾的 `str`，因此含 `0` 字节的载荷会被截断。二进制数据报需要 `list[byte]` API，目前还没有。
- IPv6 对端地址没有数值化暴露；`udp_peer_ip4` 对它们返回 `0`，而 `udp_peer_port` 仍然有效。

### 异步 socket

`connect_async` / `write_async` / `read_async` 会把 socket 注册到共享 poll 集合（`__poll_register_sock`）。`accept_async` 有意不注册：`WSAPoll` 不接受监听 socket 上的 `POLLOUT`，而共享注册总会请求它，因此 accept 任务改为重试非阻塞 `accept`。

`AcceptTask` 目前只能用显式 `poll()` 驱动，不能 `await`：

```magic
task: socket.AcceptTask = socket.accept_async(srv)
ready: int = 0
while ready == 0:
    ready = task.poll()
conn: socket.TcpSocket = socket.from_handle(task.get_handle())
```

`await socket.accept_async(...)` 无法编译——类型检查器从一张固定的 async socket 方法表解析被 await 的任务类型，而表中没有 `accept_async`。

要求：

- **JIT：** `PATH` 上需有 `gcc`，以便把 `magic_socket.c` 编译为动态库并与 Winsock 链接（Windows 上是 `ws2_32`）。

---

## asyncio

| 类型 / 函数 | 签名 | 说明 |
|-------------|------|------|
| `PollHandle` | class | 可等待对象的基本形态：`poll() -> int`、`get() -> int` |
| `SleepTask` | class | `sleep_ms_async` 产生的定时任务 |
| `ExecutorTask` | class | `run_in_executor` 产生的线程池任务 |
| `EventLoop` | class | `drive(task)` 轮询直到完成 |
| `sleep_ms_async` | `(ms: int) -> SleepTask` | 可等待的睡眠 |
| `run_in_executor` | `(f: fn(int) -> int, x: int) -> ExecutorTask` | 在 C 线程池上运行阻塞函数 |
| `run` | `(task: PollHandle) -> int` | 驱动任务至完成并返回其值 |

`poll()` 在挂起时返回 `0`，成功返回 `1`，失败返回 `2`。

```magic
import asyncio

async def work() -> int:
    _: int = await asyncio.sleep_ms_async(30)
    return 42

def main() -> int:
    return asyncio.run(work())
```

async 函数体与 `gather` 的限制见 [`limitations.md`](limitations.md) §3 与 §4。

---

## errors

给不想抛异常的代码使用的显式结果值。它与内建的 `Result[T,E]` / `?` 机制无关，后者才是推荐路径。

| 类型 / 函数 | 签名 | 说明 |
|-------------|------|------|
| `ResultInt` | class | 字段 `ok: bool`、`value: int`、`error: str` |
| `ResultStr` | class | 字段 `ok: bool`、`value: str`、`error: str` |
| `ok_int` / `err_int` | `(value: int) -> ResultInt` / `(msg: str) -> ResultInt` | 构造函数 |
| `ok_str` / `err_str` | `(value: str) -> ResultStr` / `(msg: str) -> ResultStr` | 构造函数 |

## test

给 `.magic` 测试程序用的最小断言辅助。每个函数成功返回 `1`、失败返回 `0`，因此测试可以累加结果并返回。

| 函数 | 签名 |
|------|------|
| `assert_eq_int` | `(a: int, b: int) -> int` |
| `assert_eq_str` | `(ref a: str, ref b: str) -> int` |
| `assert_true` | `(v: bool) -> int` |
| `assert_false` | `(v: bool) -> int` |

---

## 示例

| 文件 | 用途 |
|------|------|
| `examples/stdlib_main.magic` | 最小 `math.mul` 演示 |
| `examples/stdlib_tour.magic` | math / str / list / convert / random 导览 |
| `examples/p1_syntax_tour.magic` | P1 新增的全部运算符、字面量与控制流形态 |
| `examples/http_get.magic` | 通过 `requests` 发起 HTTP GET（需本地服务器 + gcc） |
