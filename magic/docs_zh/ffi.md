[English](../docs/ffi.md) | **简体中文**

# Magic 外部函数接口（FFI）

> 设计契约：**2026-07-24**（访谈 R6）  
> 另见：[`language_spec.md`](language_spec.md) §7、[`roadmap.md`](roadmap.md) Gen3、[`mago.md`](mago.md)

Magic **0.2.0** 仅通过编译器维护的 **intrinsics**（`magic/builtins.py`、`magic/csrc/*.c`）暴露 C。**Gen3 / 1.0** 增加用户 **`extern fn`** 与 **mago `[native]`** 包链接。

---

## 1. 设计摘要

| 方面 | 决策 |
|------|------|
| 用户 FFI 范围 | **C ABI** + **mago `[native]`**（包内 `csrc/*.c` 自动链接） |
| Python 嵌入 | **1.0 范围外** |
| ABI 稳定 | **延后**至 extern MVP 落地（header vs opaque handle） |
| 调用约定 | **C 默认**（`cdecl`）；平台特定变体待定 |
| 时间线 | **Gen3** — Magic 1.0 验收清单必需项 |

---

## 2. 当前（0.2.0）

### 2.1 编译器 intrinsics

编译器在 build/JIT 时链接选定 C 符号：

```
magic/csrc/magic_thread.c   — pthread / Win32 线程
magic/csrc/magic_http.c     — 阻塞 HTTP（部分）
magic/csrc/magic_fs.c       — 文件系统
...
```

用户**不能**编写：

```magic
# 0.2.0 不支持
extern fn strlen(s: *byte) -> int
```

新增 libc API  today 需改 Python（`builtins.py`、`runtime.py`）与 C 源码。

### 2.2 类型布局（非正式）

| Magic 类型 | C 侧现状 |
|------------|----------|
| `int32` / `int64` | 定宽整数 |
| `str` | 堆对象；**无稳定公开 header** |
| `list[T]` | 堆对象；**无稳定公开 header** |
| `class` | 堆对象 + 类 drop 分发 |
| `fn(T)->R` | 函数指针（`i8*` 或 typed） |

跨边界布局**尚未**对外文档化。

---

## 3. 规划（1.0 — Gen3）

### 3.1 用户 `extern fn`（语法草案）

```magic
extern fn libc_strlen(s: *byte) -> int

def main() -> int:
    n: int = libc_strlen("hello")
    return n
```

**草案规则（以实现为准）：**

- MVP 仅 **C 兼容** 参数/返回：整数、浮点、指针、`fn` 指针。
- **FFI 跨边界 `ref str`**：MVP 可能**禁止** — 用 `*byte` + 显式长度或文档化 `magic_str_t*` handle。
- 指针操作可能需要 **`unsafe` 块**。
- 链接名默认 Magic 符号；`link "c"` / `link "userlib"` 属性待定。

### 3.2 mago `[native]` 包

`mago.toml` 清单（草案）：

```toml
[package]
name = "mylib"
version = "0.1.0"

[native]
sources = ["csrc/*.c"]
# link = ["-lm"]   # 可选额外 flags
```

`mago build` / `magic build` 时：

1. 编译包 `csrc/*.c` 为 object。
2. 与 Magic AOT 输出链接（JIT 加载 runtime `.so` 处同理）。
3. 暴露与 C 符号匹配的 Magic `extern` 声明。

**开放**：JIT 动态加载包 native 代码 — 须与 AOT 一并验证。

### 3.3 跨 FFI 错误处理

| 方式 | 说明 |
|------|------|
| 返回 `int` 错误码 | C 被调方最简单 |
| 出参结构体 | Magic 侧构造 `Result` |
| 不直接跨边界传 `Result` | 避免布局耦合，直至 `magic_abi.h` 存在 |

语言级错误模型见 [`errors.md`](errors.md)。

### 3.4 ABI 文档（延后）

稳定化候选（MVP 后）：

| 选项 | 优点 | 缺点 |
|------|------|------|
| **`magic_abi.h`** | str/list 稳定 struct 布局 | 承诺负担 |
| **仅 opaque handle** | 易演进 | 样板多 |

首个用户 `extern` 落地时再定。

---

## 4. 平台说明

| 平台 | 注意 |
|------|------|
| **Linux / macOS** | `cdecl`；`-lpthread` 等通过 build flags |
| **Windows（MinGW）** | 静态/动态链接顺序；socket 用 `-lws2_32` |
| **`__stdcall`** | MVP 不暴露；仅 C 默认 |

AOT 使用 gcc/clang 兼容链接（见 [`build.md`](build.md)）。

---

## 5. 所有权与安全

| 规则 | 理由 |
|------|------|
| C 来的指针属 **`unsafe`** | 编译器无法追踪生命周期 |
| MVP 禁止 Move 类型按值跨 FFI | 布局 + drop 责任不清 |
| FFI 回调须 `Send` | 与 `spawn` 联用时 |

---

## 6. 开放项（按计划延后）

| 主题 | 状态 |
|------|------|
| 稳定 C header vs opaque handle | extern MVP 时定 |
| `ref str` / `str*` ABI | MVP 时文档化 |
| C 以外 Windows 调用约定 | 待定 |
| JIT + mago `[native]` 动态加载 | 1.0 前须测试 |

---

## 相关文档

| 文档 | 内容 |
|------|------|
| [`language_spec.md`](language_spec.md) | 模块、extern、mago |
| [`roadmap.md`](roadmap.md) | Gen3 G3-3、G3-4 |
| [`mago.md`](mago.md) | 当前包清单 |
| [`build.md`](build.md) | AOT 链接流水线 |
| [`traits.md`](traits.md) | 回调 `Send`/`Sync` |
| [`concurrency_plan.md`](concurrency_plan.md) | C 回调 POC（`magic_callback.c`） |
