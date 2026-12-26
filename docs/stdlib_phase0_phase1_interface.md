# Magic 标准库 Phase 0 + Phase 1 接口对接文档

> 供 Phase 2/3 stdlib worker 使用。权威计划见 `docs/stdlib_plan.md`（勿改计划文件本身）。

## 1. 新增 Intrinsic 一览

注册三件套：`magic/builtins.py`（签名）→ `magic/runtime.py`（LLVM wrapper / 外部符号）→ `magic/codegen.py`（`BUILTIN_FUNCTIONS`、`_HEAP_STR_INTRINSICS`、`_BORROW_STR_BUILTIN_ARGS`）。

### 1.1 进程退出 (Phase 0.1)

| Intrinsic | 签名 | 所有权 | 平台 |
|-----------|------|--------|------|
| `__exit` | `(int) -> int` | N/A（调用 libc `exit`，不可达返回） | 全平台 |

现有 `stdlib/sys.magic` 的 `sys.exit` / `abort` 仍通过 `__exit` 包装，行为为**真进程退出**（AOT 与 JIT 均如此）。

### 1.2 argv / stdin (Phase 0.5)

| Intrinsic | 签名 | 所有权 | 平台 |
|-----------|------|--------|------|
| `__argv` | `() -> list[str]` | 返回 heap-owned `list[str]`；元素为 heap C 字符串 | 全平台 |
| `__read_stdin_line` | `() -> str` | heap-owned str | 全平台 |

**注意**：从 `__argv()` 列表用 `args[i]` 取出的 `str` 为**借用**（不单独 drop）；赋给局部变量时 `str_heap_owned=False`（见 codegen `_expr_is_heap_str`）。

C 侧：`magic_argv.c` — `magic_set_argv`、`magic_get_argv_list`（构建 `{i32 len, i32 cap, i64* data}` 与 LLVM `MagicList` 一致）。

### 1.3 时间 (Phase 1)

| Intrinsic | 签名 | 所有权 | 平台 |
|-----------|------|--------|------|
| `__time` | `() -> int` | 无（保留，墙钟秒 **i32 截断**） | 全平台 |
| `__time64` | `() -> int64` | 无，墙钟 Unix 秒 | Win32 / POSIX |
| `__now_ms` | `() -> int64` | 无，墙钟毫秒 | Win32 / POSIX |
| `__monotonic_ms` | `() -> int64` | 无，单调毫秒 | Win32 (`GetTickCount64`) / POSIX (`clock_gettime`) |
| `__sleep_ms` | `(int) -> int` | 无 | Win32 (`Sleep`) / POSIX (`nanosleep`) |

C 侧另有 `__perf_counter()`（`magic_time.c`），已在 runtime 声明，**尚未**加入 `BUILTIN_FUNCTIONS`；Phase 2 `time` 模块可按需暴露。

### 1.4 文件系统 (Phase 1，供 Phase 3 file/fs)

| Intrinsic | 签名 | 所有权 / 借用 | 平台 |
|-----------|------|----------------|------|
| `__fs_open` | `(str, str) -> int64` | path/mode：**借用** str；返回 FILE* 句柄 id | 全平台 (stdio) |
| `__fs_read_all` | `(int64) -> str` | heap-owned str | 全平台 |
| `__fs_write` | `(int64, str) -> int` | data：**借用** str | 全平台 |
| `__fs_close` | `(int64) -> int` | 关闭并释放句柄表项 | 全平台 |
| `__fs_exists` | `(str) -> int` | path：**借用** | 全平台 |
| `__fs_remove` | `(str) -> int` | path：**借用** | 全平台 |
| `__fs_mkdir` | `(str) -> int` | path：**借用** | 全平台 |
| `__fs_list_dir` | `(str) -> str` | path：**借用**；返回 `\n` 分隔路径 heap str | Win32 / POSIX |
| `__fs_stat_size` | `(str) -> int64` | path：**借用** | 全平台 |

句柄表在 `magic_fs.c`；`0` 表示无效句柄。

### 1.5 libm (Phase 1)

| Intrinsic | 签名 | 平台 |
|-----------|------|------|
| `__sin`, `__cos`, `__tan`, `__log`, `__log10`, `__exp`, `__sqrt`, `__floor`, `__ceil` | `(float64) -> float64` | 全平台（链接 `-lm`，Windows MinGW 亦需） |
| `__pow` | `(float64, float64) -> float64` | 同上 |

### 1.6 字符串转换 (Phase 1)

| Intrinsic | 签名 | 所有权 |
|-----------|------|--------|
| `__int64_to_str` | `(int64) -> str` | heap-owned（`_HEAP_STR_INTRINSICS`） |
| `__str_to_int64` | `(str) -> int64` | 参数 **借用** |
| `__float64_to_str` | `(float64) -> str` | heap-owned |
| `__str_to_float64` | `(str) -> float64` | 参数 **借用** |

实现于 `magic_convert.c`（`snprintf` / `strtoll` / `strtod`）。

---

## 2. 不透明资源句柄 (Phase 0.2)

### 2.1 约定

Phase 3 的 `File` / `Socket` 等 class 应声明：

```magic
class File {
    handle: int64   // 字段名必须为 handle，类型 int64
}
```

### 2.2 Drop 钩子

`magic_drop_obj` 按 type_id 分派字段 drop 时，若字段名为 **`handle`** 且注解为 **`int64`**，且值非 0，则调用 C 函数：

```c
void magic_handle_close(int64_t handle);
```

当前 `magic_handle_close` 在 `magic_fs.c` 中关闭 FILE* 句柄表项（与 `__fs_close` 相同逻辑）。后续 socket/subprocess 可扩展该函数或改为按 type_id 分派。

### 2.3 用法示例（Phase 3 参考）

```magic
class File {
    handle: int64
}

impl File {
    def drop(self):
        pass   // 可选；对象头 drop 已自动调 magic_handle_close
}
```

构造时用 `__fs_open` 填充 `handle`；勿在 Magic 侧手动 `__fs_close` 若依赖 drop 关闭（二选一，避免 double-close）。

---

## 3. bytes 过渡 (Phase 0.3)

- **无独立 `MagicType.BYTES`**。
- 编译器/typechecker/ownership/codegen 注入别名：`type bytes = list[byte]`（`ListType(element=MagicType.BYTE)`）。
- 用法与 `list[byte]` 相同：字面量 `[byte(1), byte(2)]`、`len`、`append`、`xs[i]`、按宽度编解码 drop。
- Phase 2 `io`/`convert` 可接受 `bytes` 或 `list[byte]` 互换。

---

## 4. argv / stdin 调用方式

### 4.1 Magic 源码

```magic
def main():
    args: list[str] = __argv()
    line: str = __read_stdin_line()
```

### 4.2 AOT

- 用户 `def main()` 编译为 `magic_user_main()`（无参）。
- 链接器入口 `main(int argc, char** argv)`：`magic_set_argv(argc, argv)` → `magic_user_main()`。
- `magic_set_argv` **拷贝** argv 字符串到 owned 存储（避免悬挂指针）。

### 4.3 JIT

- `run_jit(ir, "main", argv=[...])` 可选 `argv`；默认 `sys.argv`。
- 若 IR 含 `__argv` / `magic_set_argv`，`jit_runner` 在 MCJIT 执行前通过 **ctypes CDLL** 调用已编译 runtime `.dll/.so` 上的 `magic_set_argv`（非 engine 符号地址）。
- `__argv()` 在 C 中构建 list（`magic_get_argv_list`），避免 LLVM 内联循环 ABI 问题。

---

## 5. C 模块链接触发条件

统一机制：`magic/build.py` / `magic/jit_runner.py` → `MAGIC_RUNTIME_MODULES` + `_ir_calls_symbol()`（匹配含 ` call ` 且 `@symbol` 或 `@"symbol"` 的行，**declare 不算**）。

| C 源文件 | 触发符号（任一 call） | 额外链接 |
|----------|----------------------|----------|
| `magic_http.c` | `__http_get` | Windows: `-lws2_32` |
| `magic_time.c` | `__time64`, `__now_ms`, `__monotonic_ms`, `__sleep_ms`, `__perf_counter` | — |
| `magic_fs.c` | `__fs_*`, `magic_handle_close` | — |
| `magic_argv.c` | `magic_set_argv`, `magic_argc`, `magic_argv_strdup`, `magic_read_stdin_line`, `magic_get_argv_list`, `__argv` | AOT executable 常因 `main` 包装始终需要 |
| `magic_convert.c` | `__int64_to_str`, `__str_to_int64`, `__float64_to_str`, `__str_to_float64` | — |
| `magic_math.c` | `__sin`…`__pow` | `-lm` |

API：`link_magic_runtime_objects()`（AOT）、`load_jit_runtime_modules()`（JIT，缓存于 `~/.magic/runtime/`）。

---

## 6. Phase 2/3 接入建议

1. **time 模块**：直接 wrap `__time64` / `__now_ms` / `__monotonic_ms` / `__sleep_ms`；可选暴露 `__perf_counter`。
2. **math 模块**：wrap `__sin` 等；无需再链 libm。
3. **convert / str**：优先 `__int64_to_str` 等，而非重复 C。
4. **file / fs 模块**：基于 `__fs_*` + `class { handle: int64 }` + drop；或封装 path 字符串 API。
5. **sys.argv**：wrap `__argv()`；文档说明 `args[i]` 借用语义。

新增 C 模块：在 `MAGIC_RUNTIME_MODULES` 增加 `MagicRuntimeModule`，并在 builtins/runtime/codegen 三处登记 intrinsics。

---

## 7. 改动文件清单

**新增 C**

- `magic/csrc/magic_argv.c`
- `magic/csrc/magic_time.c`
- `magic/csrc/magic_fs.c`
- `magic/csrc/magic_math.c`
- `magic/csrc/magic_convert.c`

**编译器 / 运行时**

- `magic/builtins.py`
- `magic/runtime.py`
- `magic/codegen.py`
- `magic/build.py`
- `magic/jit_runner.py`
- `magic/typechecker.py`
- `magic/ownership.py`

**测试**

- `tests/test_time.py`
- `tests/test_file.py`
- `tests/test_phase0_infra.py`
- `tests/test_stdlib.py`（`sys.exit` 改为 subprocess）

**文档**

- `docs/stdlib_phase0_phase1_interface.md`（本文件）

---

## 8. 测试结果

```text
python -m pytest tests/ -q --ignore=tests/test_stdlib_core.py --ignore=tests/test_stdlib_text.py
261 passed
```

- **261 = 原 250 基线 + 11 项 Phase 0/1 新增测试**（time/file/argv/convert/libm/bytes 等）。
- `tests/test_stdlib_core.py`、`tests/test_stdlib_text.py` 为 **Phase 2/3 预置测试**（尚未实现对应 stdlib 模块），**不在本任务范围**；全量含二者约 59 failed / 237 passed。

命令：`python -m pytest tests/ -q`（勿用 `pixi run`）。
