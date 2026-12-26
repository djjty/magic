# Magic 标准库全面梳理与实施计划

> 文档版本：2026-07-22  
> 范围：`magic/stdlib/` 及编译器/运行时支撑  
> 验证命令：`python -m pytest tests/ -q`（pixi 环境有问题时直接用系统 Python）

---

## 1. 现状与能力边界

### 1.1 现有标准库模块（9 个）

| 模块 | 文件 | 现有 API | 能力摘要 | 主要缺口 |
|------|------|----------|----------|----------|
| **math** | `stdlib/math.magic` | `add/sub/mul/div/abs/min/max/pow/mod/gcd/lcm/factorial/sign/clamp/is_even/is_odd/isqrt` | 纯 Magic 实现的 **int32 整数**算术与数论工具 | 无 `float32/64` 数学；`div` 实为整数除法；`pow` 仅非负指数；无三角/对数/常量；`is_even/is_odd` 返回 `int` 而非 `bool` |
| **str** | `stdlib/str.magic` | `len/concat/eq/compare/is_empty/repeat/char_at/to_int/from_int` | 基于 intrinsics 的 C 字符串（字节串）操作 | `repeat` 输出长度硬 cap 8；无 `split/join/trim/startswith`；无 Unicode；无切片/substr |
| **sys** | `stdlib/sys.magic` | `exit/abort` | 进程退出包装 | **`__exit` 仅 return code，未调用 libc `exit()`**；无 `argv/stdin/stdout/stderr`；无版本/platform 信息 |
| **os** | `stdlib/os.magic` | `get_env/has_env` | 环境变量读取 | 无 `cwd/chdir/listdir/mkdir/remove/rename/stat`；无进程 id |
| **random** | `stdlib/random.magic` | `seed/randint/random_below` | C `rand/srand` 包装 | 质量差、非线程安全；无 `random()/shuffle`；无 `list` 洗牌 |
| **list** | `stdlib/list.magic` | `sum/maximum/minimum/contains/index_of/reverse` | **`list[int]` 专用**算法 | 无泛型版本；空列表 `max/min` 返回 0 而非错误；无 `sort/filter/map` |
| **io** | `stdlib/io.magic` | `println/print_int` | `print` 语句薄包装 | 无读写 stdin/文件；无缓冲抽象 |
| **convert** | `stdlib/convert.magic` | `int_to_str/str_to_int/chr/ord` | intrinsics 别名 | 仅 int32 十进制；无 float/bool/hex 转换 |
| **requests** | `stdlib/requests.magic` | `get` | HTTP GET（`magic/csrc/magic_http.c`） | 仅 GET；无 POST/头/超时；**无 HTTPS/TLS**；错误以字符串返回 |

**模块间约束（来自 `docs/stdlib.md` 与实现）：**

- 导出符号 mangling：`<module>__<function>`（如 `math__add`）。
- stdlib 模块内**不能**直接调用同模块兄弟函数，须用 intrinsics 或内联逻辑。
- 许多 API 用 `ref` 借用 `str`/`list`；注意 move 后不可复用。
- 返回 `int` 的函数不能作为裸表达式语句，需 `_: int = ...` 丢弃。

---

### 1.2 运行时与内建（底层能做什么）

#### 1.2.1 `magic/runtime.py` — 已声明的 libc 外部符号

| 符号 | 用途 | Magic 侧暴露 |
|------|------|-------------|
| `printf` | 打印 | 经 `print` 语句 |
| `malloc` / `free` / `realloc` | 堆分配 | 编译器内部（str/list/class drop） |
| `strlen` / `strcpy` / `memmove` | 字符串 | 部分经 intrinsics |
| `getenv` | 环境变量 | `__getenv` |
| `strcmp` | 字符串比较 | `__strcmp` / `__streq` |
| `atoi` | 字符串→int | `__str_to_int` |
| `rand` / `srand` | PRNG | `__rand` / `__srand` |
| `time` | 墙钟 epoch（i64→截断 i32） | `__time` |
| `snprintf` | 格式化 | 编译器内部（int_to_str 未直接用；全局 fmt 常量） |
| `__http_get` | HTTP GET | `__http_get` |

另有编译器生成的：`magic_raise/clear/get_*`、`magic_drop_*`、`magic_rc_*`、`__list_*` 等。

#### 1.2.2 `magic/builtins.py` — 用户可调 intrinsics

```
__strlen, __exit, __getenv, __mod, __strcmp, __streq,
__str_to_int, __int_to_str, __char_at, __chr,
__rand, __srand, __time, __http_get,
__list_len, __list_append, __rc_upgrade
```

#### 1.2.3 `magic/codegen.py` — intrinsic 调用机制

- `BUILTIN_FUNCTIONS` 注册名称→类型；codegen 直接 `call` 对应 LLVM 函数。
- 堆所有权：`__int_to_str`, `__chr`, `__http_get` 返回 heap-owned `str`（`_HEAP_STR_INTRINSICS`）。
- 借用：`__strlen`, `__getenv`, `__strcmp` 等对 `str` 参数走 `ref` 借用，不 drop。
- **无用户 `extern` 声明机制**：新 libc 绑定必须改 Python 运行时三件套。

#### 1.2.4 `magic/csrc/` — C 绑定

- 仅 `magic_http.c`：Winsock/BSD socket HTTP/1.1 GET，AOT 时 `build.py` 编译链接；JIT 时 `jit_runner.py` 构建共享库。
- 模式可复用：新 C 文件 + `ir_links_*` 检测 + AOT/JIT 双路径链接。

#### 1.2.5 `magic/build.py` — 链接与依赖

- LLVM IR → object → `gcc/cc` 链接；默认 `-static`（可关）。
- Windows 自动加 `-lws2_32`（HTTP）。
- 扩展方式：仿 `magic_http.c` 增加 `magic_fs.c` 等，在 `build.py`/`jit_runner.py` 按 IR 符号条件链接。

---

### 1.3 语言/编译器已具备（标准库可依赖）

| 类别 | 能力 |
|------|------|
| 数值 | `int8/16/32/64`, `uint8/16/32/64`, `float32/64`, `bool`, `char/byte`；严格类型 + 显式转换 |
| 复合 | `str`, `list[T]`, `class`, `Rc[T]/weak[T]`, `type` 元类型（`isinstance/typeid/别名`） |
| 控制 | `if/while/for-in`, `try/except/raise/finally`, 用户定义异常类 |
| 泛型 | 函数/类泛型实例化 |
| 模块 | `import` / `from ... import`，mangling |
| 内存 | 所有权/移动、`ref`/`mut` 借用、自动 drop |
| 输出 | `print(expr)` 多类型格式化 |
| 列表 | 泛型 `list[T]`（int/str/list/class 元素），`append`, 索引读写 |

---

### 1.4 语言/编译器当前**不支持**（制约标准库）

| 缺失特性 | 影响模块 | 说明 |
|----------|----------|------|
| **async/await、协程、生成器** | asyncio | lexer/parser/codegen 均无；无法挂起/恢复 |
| **函数指针 / 回调** | signal、async I/O completion、sort 自定义 comparator | 无法注册 C 回调或传递闭包 |
| **多返回值 / tuple / out 参数** | stat、subprocess、struct.unpack | 只能单值 return 或拆成多个函数 |
| **不透明句柄 / 裸指针类型** | file、socket、process | `str` 是 `char*` 但语义是文本；无法安全持有 `FILE*`/`SOCKET` |
| **bytes 专用类型** | bytes、hashlib、struct、base64 | 可用 `list[byte]` 过渡，但低效且无二进制字面量 |
| **dict/map/set 运行时** | collections、json 对象 | 无哈希表；纯 Magic 链表/map 为 O(n) |
| **用户 extern FFI** | 大量 libc 绑定 | 每加一个函数需改 runtime/builtins/codegen |
| **结构体 C 互操作** | stat、timeval、sockaddr | C struct 返回需拆字段或 handle 表 |
| **线程 / atomic** | 并发 random、logging、async 过渡 | 无 OS 线程 API |
| **真正进程退出** | sys.exit | `__exit` 不调用 libc `exit()` |
| **stdin 读取** | sys、io | 仅有 `printf` 输出 |
| **sleep / 单调时钟** | time | 无 `nanosleep`/`clock_gettime` 绑定 |
| **正则引擎** | regex | 需 C 库（PCRE2）或自研 DFA |
| **TLS/HTTPS** | requests | 需 OpenSSL/mbedTLS 等，链接复杂 |
| **可变全局 / 模块静态** | logging 全局级别 | v1 无 mutable global |
| **`%` 运算符** | — | 取模用 `math.mod` 或 `__mod` |
| **JIT main 返回 ABI** | 测试 | 入口返回值仍为 i32 |

---

### 1.5 与 `docs/stdlib.md` 的差异

- 文档写「无 float」已过时：`docs/types.md` 与编译器已支持 `float32/64`，但 **stdlib/math 仍仅 int**。
- `docs/stdlib.md` 需在未来 Phase 2 后同步更新（不在本计划实施范围内，但列为文档任务）。

---

## 2. 标准库模块全清单

图例：

- **关系**：新建 / 扩展现有模块
- **底层**：纯 Magic / 现有 intrinsic / 新 libc / 新 C 绑定 / 新语言特性
- **优先级**：P0 必需 / P1 重要 / P2 增强
- **工作量**：S（≤3d）/ M（4–8d）/ L（9–15d）/ XL（>15d）

### 2.1 总览表

| 模块 | 用途 | 关系 | 底层依赖 | 优先级 | 工作量 |
|------|------|------|----------|--------|--------|
| time | 墙钟/单调时钟、sleep、perf | **新建** | 新 libc + 可能 C 绑定 | P0 | M |
| datetime | 日期时间结构、算术、格式化/解析 | **新建** | time + 纯 Magic（strftime 需 C） | P0 | L |
| timezone | UTC/本地/固定偏移 | **新建** | datetime + 时区表（纯 Magic 或 C） | P1 | M |
| file / fs | 文件读写、目录、stat | **新建** | **句柄类型** + C 绑定 `magic_fs.c` | P0 | L |
| path | 路径拼接、规范化、basename | **新建** | 纯 Magic（str 扩展） | P0 | S |
| io | 缓冲、内存流、stdin/stdout 抽象 | **扩展** `io.magic` | file + sys 增强 | P0 | M |
| bytes | 不可变字节序列 | **新建** | **bytes 类型** 或 `list[byte]` 过渡 | P0 | M |
| str（增强） | split/join/trim/hex 等 | **扩展** `str.magic` | intrinsics + 纯 Magic | P0 | M |
| convert（增强） | 多类型转换 | **扩展** `convert.magic` | 新 intrinsics（float 格式化） | P0 | S |
| math（增强） | 浮点数学、常量、取整 | **扩展** `math.magic` | libm + 纯 Magic | P0 | M |
| collections | map/set/deque | **新建** | **dict 或 Rc+class**；纯 Magic 可过渡 | P1 | L |
| sorting / algo | 排序、搜索、heap | **新建** `algo.magic` | 纯 Magic + 泛型限制 | P1 | M |
| itertools | 迭代器组合 | **新建** | 纯 Magic（generator 缺失则用手动状态） | P2 | M |
| json | JSON 编解码 | **新建** | str + collections + 纯 Magic | P1 | L |
| csv | CSV 读写 | **新建** | str + file | P1 | M |
| base64 | Base64 编解码 | **新建** | bytes + 纯 Magic | P1 | S |
| hashlib | md5/sha256 等 | **新建** | C 绑定 `magic_hash.c` 或 OpenSSL | P1 | M |
| struct | 二进制 pack/unpack | **新建** | bytes + 纯 Magic | P1 | M |
| regex | 正则匹配 | **新建** | C 绑定 PCRE2 | P2 | L |
| decimal / fraction | 精确小数 | **新建** | 纯 Magic | P2 | XL |
| statistics | 均值/方差/分位数 | **新建** | math + list | P2 | S |
| os（增强） | cwd、env 批量、pid | **扩展** `os.magic` | 新 libc | P0 | M |
| sys（增强） | argv、stdio、版本 | **扩展** `sys.magic` | 新 intrinsics + 真 exit | P0 | M |
| subprocess | 子进程 | **新建** | C 绑定 + **句柄/多值** | P1 | L |
| signal | 信号处理 | **新建** | C + **回调** | P2 | L |
| requests（增强） | POST、头、超时 | **扩展** `requests.magic` | 扩展 `magic_http.c` | P1 | M |
| socket | TCP/UDP 底层 | **新建** | C 绑定 `magic_socket.c` | P1 | L |
| url | URL 解析/编码 | **新建** | 纯 Magic | P1 | S |
| asyncio / async | 事件循环、Task、await | **新建** | **协程语言特性** + I/O 多路复用 | P2 | XL |
| errors / result | 错误约定、Result 类型 | **新建** | 纯 Magic（class 模拟） | P1 | S |
| logging | 分级日志 | **新建** | io + 纯 Magic | P1 | M |
| test / assert | 测试辅助 | **新建** | 纯 Magic + sys.exit | P1 | S |
| list（增强） | 泛型工具 | **扩展** `list.magic` | 泛型函数 | P1 | M |
| random（增强） | 更好的 PRNG | **扩展** `random.magic` | C 或纯 Magic xorshift | P2 | S |

---

### 2.2 各模块 API 草案与依赖详情

#### 2.2.1 time（新建 `stdlib/time.magic`）

```magic
def now() -> int64                    # 墙钟 epoch 秒（UTC）
def now_ms() -> int64                 # 毫秒
def monotonic() -> int64              # 单调毫秒（perf）
def sleep_ms(ms: int) -> int          # 阻塞 sleep
def perf_counter() -> int64           # 高精度计时
```

| 依赖 | 说明 |
|------|------|
| 新 libc | `clock_gettime`/`GetTickCount64`/`Sleep`/`nanosleep` |
| runtime.py | 声明 + wrapper |
| builtins.py | `__clock_monotonic`, `__sleep_ms` 等 |
| 风险 | Windows vs POSIX API 差异；`__time` 已存在但截断为 i32 不可用 |

---

#### 2.2.2 datetime（新建 `stdlib/datetime.magic`）

```magic
class Date:
    year: int
    month: int
    day: int

class Time:
    hour: int
    minute: int
    second: int
    micro: int

class DateTime:
    date: Date
    time: Time

def from_epoch(secs: int64) -> DateTime
def to_epoch(ref dt: DateTime) -> int64
def format(ref dt: DateTime, ref fmt: str) -> str    # strftime
def parse(ref s: str, ref fmt: str) -> DateTime      # strptime
def add_days(ref dt: DateTime, days: int) -> DateTime
def diff_seconds(ref a: DateTime, ref b: DateTime) -> int64
```

| 依赖 | 纯 Magic 日历算法 + C `strftime/strptime` 或自研格式化子集 |
| 关系 | 依赖 time；被 timezone/json/logging 使用 |

---

#### 2.2.3 timezone（新建 `stdlib/timezone.magic`）

```magic
class TimeZone:
    offset_minutes: int
    name: str

def utc() -> TimeZone
def local() -> TimeZone
def fixed(offset_minutes: int) -> TimeZone
def to_utc(ref dt: DateTime, ref tz: TimeZone) -> DateTime
def from_utc(ref dt: DateTime, ref tz: TimeZone) -> DateTime
```

| 依赖 | datetime；IANA 时区表可选（P2，嵌入数据或 C 绑定） |
| 风险 | 无 `TZ` 数据库时仅支持固定偏移 + 本地系统偏移 |

---

#### 2.2.4 file / fs（新建 `stdlib/file.magic` + 可选 `stdlib/fs.magic`）

```magic
class File:
    # 不透明句柄：内部 int64 handle_id 或 Rc[FileInner]
    pass

def open(ref path: str, ref mode: str) -> File       # "r"/"w"/"rb"/"wb"
def read_all(ref f: File) -> str                       # 文本
def read_bytes(ref f: File) -> list[byte]              # 或 bytes
def write(ref f: File, ref data: str) -> int
def write_bytes(ref f: File, ref data: list[byte]) -> int
def close(ref f: File) -> int
def read_line(ref f: File) -> str

# fs.*
def exists(ref path: str) -> bool
def remove(ref path: str) -> int
def mkdir(ref path: str) -> int
def list_dir(ref path: str) -> list[str]
class Stat:
    size: int64
    is_dir: bool
    mtime: int64
def stat(ref path: str) -> Stat
```

| 依赖 | **Phase 0：File 句柄类型**；C `magic_fs.c`（fopen/fread/fwrite/fclose/stat/opendir） |
| 关系 | io 缓冲层依赖 file；csv/json 依赖 file |
| 风险 | Windows `_stat64` vs POSIX `stat`；二进制模式；路径编码 |

---

#### 2.2.5 path（新建 `stdlib/path.magic`）

```magic
def join(ref a: str, ref b: str) -> str
def norm(ref p: str) -> str
def basename(ref p: str) -> str
def dirname(ref p: str) -> str
def ext(ref p: str) -> str
def is_abs(ref p: str) -> bool
```

| 依赖 | 纯 Magic + 平台分隔符（`os.path_sep` intrinsic 或编译期常量） |
| 关系 | 被 file/fs 使用 |

---

#### 2.2.6 io（扩展 `stdlib/io.magic`）

```magic
def read_line_stdin() -> str
def write_stdout(ref s: str) -> int
def write_stderr(ref s: str) -> int

class Buffer:
    data: list[byte]
    def write(ref self, ref s: str) -> int
    def getvalue(ref self) -> str

def open_memory() -> Buffer
```

| 依赖 | sys stdin intrinsic；bytes/list[byte] |
| 关系 | 扩展现有 `println/print_int` |

---

#### 2.2.7 bytes（新建 `stdlib/bytes.magic`）

**过渡方案（Phase 2）**：`type Bytes = list[byte]` 别名 + 辅助函数。  
**目标方案（Phase 0 特性）**：专用 `bytes` 类型，连续堆缓冲，类似 `str` 但允许 `\0`。

```magic
def from_str(ref s: str) -> list[byte]
def to_str(ref b: list[byte]) -> str
def len(ref b: list[byte]) -> int
def concat(ref a: list[byte], ref b: list[byte]) -> list[byte]
def hex_encode(ref b: list[byte]) -> str
def hex_decode(ref s: str) -> list[byte]
```

---

#### 2.2.8 str（扩展 `stdlib/str.magic`）

```magic
def split(ref s: str, ref sep: str) -> list[str]
def join(ref parts: list[str], ref sep: str) -> str
def trim(ref s: str) -> str
def starts_with(ref s: str, ref prefix: str) -> bool
def ends_with(ref s: str, ref suffix: str) -> bool
def slice(ref s: str, start: int, end: int) -> str
def replace(ref s: str, ref old: str, ref new: str) -> str
def to_lower(ref s: str) -> str   # ASCII
def from_int64(n: int64) -> str   # 新 intrinsic
def from_float64(x: float64) -> str
```

| 缺口修复 | 移除 `repeat` 的 8 字符 cap |
| 依赖 | 纯 Magic + 可选 `__str_concat_n` 批量分配优化 |

---

#### 2.2.9 convert（扩展 `stdlib/convert.magic`）

```magic
def int64_to_str(n: int64) -> str
def str_to_int64(ref s: str) -> int64
def float64_to_str(x: float64) -> str
def str_to_float64(ref s: str) -> float64
def bool_to_str(b: bool) -> str
```

---

#### 2.2.10 math（扩展 `stdlib/math.magic`）

```magic
# 浮点（libm）
def sin(x: float64) -> float64
def cos(x: float64) -> float64
def log(x: float64) -> float64
def sqrt(x: float64) -> float64
def floor(x: float64) -> float64
def ceil(x: float64) -> float64
def pi() -> float64
def e() -> float64

# 整数扩展
def gcd_int64(a: int64, b: int64) -> int64
def abs64(x: int64) -> int64
```

| 依赖 | `declare_runtime` 加 libm（`-lm`）；AOT/JIT 链接需传 `-lm` |

---

#### 2.2.11 collections（新建 `stdlib/collections.magic`）

```magic
class Map[K, V]:          # 泛型类；过渡：MapStrInt 专用
    def get(ref self, ref key: str) -> str
    def set(ref mut self, ref key: str, value: str) -> None
    def has(ref self, ref key: str) -> bool

class Set[T]:
    def add(ref mut self, value: T) -> None
    def contains(ref self, value: T) -> bool

class Deque[T]:
    def push_back(ref mut self, value: T) -> None
    def pop_front(ref mut self) -> T
```

| 过渡 | 有序链表 Map O(n)；Phase 0 后引入哈希表（C 或语言 dict） |
| 依赖 | list + class + Rc（若需要共享） |

---

#### 2.2.12 algo / itertools（新建）

```magic
# algo.magic
def sort_int(ref mut xs: list[int]) -> None
def binary_search(ref xs: list[int], value: int) -> int

# itertools.magic — 无 generator 时用 index 状态机
def range(start: int, end: int) -> list[int]
def zip2(ref a: list[int], ref b: list[int]) -> list[int]  # 简化
```

---

#### 2.2.13 json / csv / base64 / hashlib / struct

| 模块 | 核心 API | 底层 |
|------|----------|------|
| **json** | `loads/loads_file/dumps` | 纯 Magic 解析器 + Map；`dumps` 需 str 构建 |
| **csv** | `read_rows/ref write_row` | file + str.split |
| **base64** | `encode/decode` | bytes + 查表 |
| **hashlib** | `md5/ref sha256` → hex str | C OpenSSL 或迷你 C 实现 |
| **struct** | `pack(ref fmt, ...)/unpack` | bytes；fmt 字符串解析 |

---

#### 2.2.14 os / sys（扩展）

```magic
# os.magic
def cwd() -> str
def chdir(ref path: str) -> int
def get_pid() -> int
def set_env(ref name: str, ref value: str) -> int

# sys.magic
def argv() -> list[str]          # 需 main(argc,argv) 或 intrinsic
def exit_real(code: int) -> None # 调用 libc exit
def platform() -> str            # "windows"/"linux"
def stdin_is_tty() -> bool
```

| 关键修复 | `__exit` → 调用 `exit()`；AOT `main` 需接收 argc/argv |

---

#### 2.2.15 subprocess / signal（新建，P1/P2）

```magic
# subprocess — 高度依赖 C
def run(ref cmd: str) -> int     # 返回 exit code；stdout 捕获需 temp file 或 pipe 句柄

# signal — 需函数指针
def raise_signal(sig: int) -> int
# def on_signal(sig, callback) — 阻塞至 Phase 0 回调支持
```

---

#### 2.2.16 requests / socket / url（网络）

```magic
# requests 扩展
def post(ref url: str, ref body: str) -> str
def get_with_headers(ref url: str, ref headers: list[str]) -> str
def get_timeout(ref url: str, timeout_ms: int) -> str

# socket.magic
class TcpSocket:
    pass
def connect(ref host: str, port: int) -> TcpSocket
def send(ref s: TcpSocket, ref data: str) -> int
def recv(ref s: TcpSocket, max_bytes: int) -> str

# url.magic
def parse(ref url: str) -> UrlParts   # class: scheme/host/path/query
def encode(ref s: str) -> str
```

| HTTPS | 文档明确不支持；P2 评估 mbedTLS 静态链接 |
| 依赖 | 扩展 `magic_http.c` → `magic_net.c` 统一 socket+HTTP |

---

#### 2.2.17 asyncio / async（新建，**当前不可做**）

```magic
async def fetch(url: str) -> str    # 需语言支持
async def main():
    x = await fetch("http://...")
```

**评估结论：**

| 能力 | 现状 | 需要 |
|------|------|------|
| `async def` / `await` | ❌ | parser/AST/typecheck/codegen 状态机变换 |
| Future/Task | ❌ | 标准库 class + 事件循环 |
| 非阻塞 I/O | ❌ | `fcntl`/`ioctlsocket` + `select`/`poll`/`IOCP` C 绑定 |
| 回调 | ❌ | 函数指针或 vtable |
| 线程池过渡 | ❌ | `pthread`/Win32 thread + 同步 |

**过渡方案（Phase 3 前）：**

1. **同步阻塞模型**：socket/requests 阻塞调用 + `time.sleep_ms`。
2. **协作式轮询**：手写状态 enum + `while` 循环（代码生成器模式，非语言级 async）。
3. **C 侧 thread pool + 完成队列**：Magic 主线程 poll 队列（仍需线程与锁）。

**推荐路径：** Phase 0 完成协程 → Phase 4 实现最小 asyncio（单线程 epoll/WSAPoll 事件循环）。

---

#### 2.2.18 errors / logging / test

```magic
# errors.magic
class Result[T]:
    ok: bool
    value: T
    error: str

def ok[T](value: T) -> Result[T]
def err[T](ref msg: str) -> Result[T]

# logging.magic
def info(ref msg: str) -> int
def warn(ref msg: str) -> int
def set_level(level: int) -> int

# test.magic
def assert_eq_int(a: int, b: int) -> int
def assert_true(v: bool) -> int
```

---

## 3. 分阶段实施计划

### 3.1 依赖分层总览

```mermaid
flowchart TB
    P0[Phase 0 语言/运行时前置]
    P1[Phase 1 libc/C 绑定基础设施]
    P2[Phase 2 纯 Magic 核心 stdlib]
    P3[Phase 3 C 绑定模块]
    P4[Phase 4 asyncio 与高阶网络]

    P0 --> P1
    P0 --> P2
    P1 --> P2
    P1 --> P3
    P2 --> P3
    P2 --> P4
    P3 --> P4
```

---

### 3.2 Phase 0 — 语言与运行时前置（必须先做）

| # | 特性 | 设计要点 | 涉及文件 | 验证 |
|---|------|----------|----------|------|
| 0.1 | **真 process exit** | `__exit` 调用 libc `exit(code)`；JIT 仍可通过 ctypes 包装 | `runtime.py`, `declare_builtin_functions` | `tests/test_stdlib.py::test_stdlib_sys_exit` 改为 subprocess 测 exit code |
| 0.2 | **不透明资源句柄** | `class File { handle: int64 }` + C 侧 handle 表；Drop 时 fclose | 语言无需改；`magic_fs.c` + drop hook | file open/close 泄漏测试 |
| 0.3 | **bytes 类型（或正式 alias）** | 最小：`type bytes = list[byte]` + 专用 drop 不变；理想：新 MagicType BYTES | `types.py`, `typechecker.py`, `codegen.py`, `runtime.py` | bytes concat + AOT |
| 0.4 | **多返回值 / 命名结果** | 方案 A：`class Pair[A,B]`；方案 B：新增 `(a, b)` tuple 语法 | parser/codegen 大改 | stat/subprocess API |
| 0.5 | **argv 与 stdin** | AOT：`main(argc, argv)` 或 intrinsic `__argv()` 填充 `list[str]`；stdin：`__read_stdin_line()` | `compile.py`, `codegen.py`, `runtime.py` | sys.argv 测试 |
| 0.6 | **extern 声明（可选加速）** | `extern def fopen(...) -> ...` 减少 Python 层手工注册 | parser, builtins, runtime | 单个 extern POC |
| 0.7 | **协程/async（asyncio 前置）** | `async def`/`await` → CPS 或 LLVM coroutine；`Future` class | lexer/parser/typecheck/codegen 全链路 | 最小 async 测例 |
| 0.8 | **函数指针（signal/async 前置）** | `fn_ptr` 类型 + 限制：顶层 C 回调 | type system + codegen | callback POC |

**Phase 0 最小交付（P0 阻塞项）：** 0.1 + 0.2 + 0.3（过渡）+ 0.5。

---

### 3.3 Phase 1 — libc 与 C 绑定基础设施

| 任务 | 文件改动 | 说明 |
|------|----------|------|
| 时间 sleep/单调钟 | `runtime.py`, `builtins.py`, `magic/csrc/magic_time.c` | 跨平台 `#ifdef _WIN32` |
| 文件系统 | `magic/csrc/magic_fs.c`, `build.py`, `jit_runner.py` | 仿 HTTP 条件链接 `ir_links_fs_support` |
| libm 浮点 | `runtime.py` 声明 sin/cos/...；`build.py` 加 `-lm` | math 扩展 |
| 修复 `__time` | 返回 `int64` 新 intrinsic `__time64` | time 模块 |
| int64/float 字符串 | `__int64_to_str`, `__str_to_int64`, `__float64_to_str` | convert/str |
| 统一 C 模块注册 | `build.py` 抽象 `link_magic_runtime(c_sources[])` | 降低后续成本 |

**验证：** 新测例 `tests/test_time.py`, `tests/test_file.py`；`python -m pytest tests/ -q`。

---

### 3.4 Phase 2 — 纯 Magic 核心标准库

| 模块 | 任务拆解 | 文件 |
|------|----------|------|
| **path** | join/basename/dirname/平台分隔符 | 新建 `stdlib/path.magic` |
| **str 增强** | split/join/trim；修复 repeat cap | `stdlib/str.magic` |
| **convert 增强** | 包装新 intrinsics | `stdlib/convert.magic` |
| **math 增强** | 浮点 API + 整数 gcd64 | `stdlib/math.magic` |
| **list 增强** | 泛型 sum/max（多 monomorph 或模板重复） | `stdlib/list.magic` |
| **time** | 薄包装 Phase 1 intrinsics | 新建 `stdlib/time.magic` |
| **datetime** | Date/DateTime class + 算法 | 新建 `stdlib/datetime.magic` |
| **errors** | Result class | 新建 `stdlib/errors.magic` |
| **test** | assert 辅助 | 新建 `stdlib/test.magic` |
| **url** | URL 解析 | 新建 `stdlib/url.magic` |
| **algo** | sort 快排/int 专用 | 新建 `stdlib/algo.magic` |
| **io 扩展** | Buffer class | `stdlib/io.magic` |
| **sys/os 扩展** | argv/platform/cwd 包装 | `stdlib/sys.magic`, `stdlib/os.magic` |

**验证：** 扩展 `tests/test_stdlib.py`；新增 `examples/datetime_demo.magic`。

---

### 3.5 Phase 3 — 依赖 C 绑定的模块

| 模块 | 任务 | C 源 | 文件 |
|------|------|------|------|
| **file/fs** | open/read/write/stat/listdir | `magic_fs.c` | `stdlib/file.magic`, `stdlib/fs.magic` |
| **bytes 原生** | 若 Phase 0 完成 bytes 类型 | 可选 | `stdlib/bytes.magic` |
| **hashlib** | md5/sha256 | `magic_hash.c` | `stdlib/hashlib.magic` |
| **json** | 解析器纯 Magic；file 读 | — | `stdlib/json.magic` |
| **csv** | 基于 file | — | `stdlib/csv.magic` |
| **base64** | 查表 | — | `stdlib/base64.magic` |
| **struct** | pack/unpack | — | `stdlib/struct.magic` |
| **collections** | 哈希 Map（C 或纯 Magic 过渡） | 可选 `magic_map.c` | `stdlib/collections.magic` |
| **requests 增强** | POST/headers/timeout | 扩展 `magic_http.c` | `stdlib/requests.magic` |
| **socket** | TCP connect/send/recv | `magic_socket.c` | `stdlib/socket.magic` |
| **subprocess** | `system`/`CreateProcess` 最小版 | `magic_process.c` | `stdlib/subprocess.magic` |
| **timezone** | 固定偏移 + localtime | C `localtime_r` | `stdlib/timezone.magic` |
| **logging** | 写 stderr/文件 | — | `stdlib/logging.magic` |
| **random 增强** | xorshift128+ | 纯 Magic 或 C | `stdlib/random.magic` |
| **regex** | PCRE2 | 外部库 | `stdlib/regex.magic` |

**验证：** AOT e2e：`magic build examples/file_copy.magic`；HTTP POST 集成测。

---

### 3.6 Phase 4 — asyncio 与高阶能力

| 任务 | 前置 | 说明 |
|------|------|------|
| 事件循环 | Phase 0.7 + socket 非阻塞 | `stdlib/asyncio.magic` |
| Task/Future | 协程 + 队列 | |
| `async def` I/O | select/WSAPoll C 绑定 | |
| HTTPS | OpenSSL/mbedTLS | 独立大项 |
| signal 回调 | Phase 0.8 | |
| decimal/fraction | 无 | 纯 BigInt 数学 |
| itertools 完整 | 可选 generator | |

---

### 3.7 文件级改动清单（汇总）

| 文件 | Phase | 改动性质 |
|------|-------|----------|
| `magic/runtime.py` | 0–3 | 新 libc 声明、builtin wrapper、drop |
| `magic/builtins.py` | 0–3 | 新 intrinsic 签名 |
| `magic/codegen.py` | 0–4 | intrinsic 调用、heap 所有权、async 变换 |
| `magic/build.py` | 1–3 | 链接 libm、新 .c、`-lm` |
| `magic/jit_runner.py` | 1–3 | JIT 加载新 runtime .so |
| `magic/csrc/*.c` | 1–3 | 新 C 绑定 |
| `magic/types.py` / `typechecker.py` | 0 | bytes/tuple/async |
| `magic/parser.py` / `lexer.py` | 0.7 | async/extern |
| `magic/stdlib/*.magic` | 2–4 | 模块实现 |
| `tests/test_*.py` | 各 Phase | 单元+集成 |
| `docs/stdlib.md` | 2 后 | 文档同步 |

---

### 3.8 验证策略

| 层级 | 方法 |
|------|------|
| 单元 | 每模块 `tests/test_stdlib_<mod>.py`，JIT 执行 |
| intrinsic | 延续 `tests/test_intrinsics.py` 模式 |
| 内存 | heap str/file handle `magic_drop_*` IR 断言 |
| AOT | `tests/test_build.py` + 新 file/http 例程 |
| 集成 | `examples/stdlib_tour.magic` 扩展全模块 |
| 回归 | **`python -m pytest tests/ -q`** 全量 |

---

## 4. 优先级、工作量与排期建议

### 4.1 优先级定义

- **P0**：阻塞「有用标准库」：file、time、path、sys/os 修复、str/math 基础增强
- **P1**：常见应用开发：json、hashlib、socket、collections、logging、datetime
- **P2**：增强与长期：asyncio、regex、HTTPS、decimal、statistics、signal

### 4.2 粗粒度工作量（1 人日 ≈ 1d）

| Phase | 内容 | 估计 |
|-------|------|------|
| Phase 0 最小 | exit+handle+argv+bytes过渡 | 8–12d |
| Phase 0 完整 | +tuple+extern | +8d |
| Phase 0 async | 协程+await | 15–25d |
| Phase 1 | C 绑定基础设施 | 8–10d |
| Phase 2 | 纯 Magic 模块 | 12–18d |
| Phase 3 | C 模块 | 15–22d |
| Phase 4 | asyncio+HTTPS | 25–40d |

**建议里程碑：**

1. **M1（4 周）**：Phase 0 最小 + Phase 1 + path/str/convert/time/sys/os
2. **M2（+4 周）**：file/fs + datetime + json/csv + math 浮点
3. **M3（+6 周）**：socket/requests 增强 + collections + logging
4. **M4（+8 周）**：Phase 0 async + asyncio 最小可跑

---

## 5. 风险与开放问题

| 风险 | 影响 | 缓解 |
|------|------|------|
| **Windows/Unix API 分裂** | file/time/process | C 层 `#ifdef` + CI 双平台 |
| **静态链接 `-static` 默认** | OpenSSL/PCRE2 体积与许可 | 默认动态链接或可选 feature flag |
| **HTTPS/TLS** | 企业 HTTP 需求 | v1 文档声明不支持；Phase 4 评估 mbedTLS |
| **时区/IANA** | datetime 正确性 | 先固定偏移；IANA 作为数据文件 P2 |
| **async 模型选型** | 语言复杂度 | 单线程 reactor 优先；线程池备选 |
| **泛型 stdlib** | list/map 多类型实例化 | 先做 int/str 专用；泛型 monomorph 生成 |
| **所有权与 FILE\*** | double-close | Rc[File] + 唯一 owner；Drop 语义 |
| **getenv 借用指针** | 生命周期 | 文档：env 返回需立即 copy 到 owned str |
| **JIT 依赖 gcc** | Windows 开发者体验 | 预编译 runtime DLL 或 MSVC 支持 |
| **无 dict** | json 性能 | Phase 3 引入 C hash map |
| **测试 exit** | 现有 test 假设 return | 改用 subprocess 运行 AOT 二进制 |

### 5.1 开放问题（需设计决策）

1. **bytes 是一等类型还是 `list[byte]` 别名？** 影响 hashlib/struct 性能。
2. **tuple 语法 vs Result class？** 影响 API 美观与编译器工作量。
3. **AOT main 是否改为 `def main(ref args: list[str]) -> int`？** 与 argv intrinsic 二选一。
4. **asyncio 是否对齐 Python asyncio API？** 还是 Magic 最小子集？
5. **stdlib 泛型函数**是否允许 `def sum[T](ref xs: list[T])` 或仅复制 int 版？
6. **HTTPS**：静态 mbedTLS vs 系统 Schannel（Windows）？

---

## 6. 现有模块 → 新模块映射

```
math      ──► math（扩展 float/常量）
str       ──► str（扩展 split/join/...）
sys       ──► sys（扩展 argv/stdio/真 exit）
os        ──► os（扩展 cwd/pid/set_env）
random    ──► random（扩展 PRNG）
list      ──► list（扩展泛型）+ algo + itertools
io        ──► io（扩展 Buffer/stdin）
convert   ──► convert（扩展 int64/float）
requests  ──► requests（扩展）+ socket + url

新建：time, datetime, timezone, file, fs, path, bytes,
      collections, json, csv, base64, hashlib, struct, regex,
      statistics, subprocess, signal, asyncio, errors, logging, test
```

---

## 7. 附录：现有 intrinsic 与 stdlib 映射

| Intrinsic | 直接使用模块 |
|-----------|-------------|
| `__mod` | math |
| `__strlen`, `__strcmp`, `__streq`, `__char_at`, `__chr`, `__str_to_int`, `__int_to_str` | str, convert |
| `__exit` | sys |
| `__getenv` | os |
| `__rand`, `__srand` | random |
| `__time` | （未暴露 stdlib，拟 time） |
| `__http_get` | requests |
| `__list_len`, `__list_append` | 编译器/list 内建 |

---

*本计划为规划文档；实施时以 Phase 0 最小交付为闸门，每 Phase 结束运行 `python -m pytest tests/ -q` 全量回归。*
