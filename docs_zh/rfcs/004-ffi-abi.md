[English](../../docs/rfcs/004-ffi-abi.md) | **简体中文**

# RFC 004：外部函数接口与 ABI

- **状态：** Draft
- **作者：** Magic 设计团队
- **日期：** 2026-07-24

## 摘要

本 RFC 规定用户 **`extern fn` 声明**、**C 可表示类型白名单**、**错误不跨 ABI**（整型错误码，禁止 `Result`）、**mago `[native]`** JIT/AOT 链接、**Windows `cdecl`**，以及 **ABI 稳定性分级**。建议 **优先 opaque handle**，而非立即发布 `magic_abi.h`，与 [`docs/ffi.md`](../ffi.md) 及 `extern_lower.py` Gen3 桩一致。

## 动机

Magic 0.4.0 仅通过编译器 intrinsic 暴露 C（`magic/builtins.py`、`magic/csrc/*.c`）。Gen3 / Magic 1.0 需要用户 FFI、mago 原生包链接、可预测 ABI，以及 JIT/AOT 统一故事。

## 详细设计

### 建议：优先 opaque handle

| 方案 | MVP 决策 |
|------|----------|
| **`magic_abi.h` 公开 struct 布局** | 延至 Tier 2 |
| **Opaque handle（`magic_handle_t*`）** | **推荐 MVP** |

`str`、`list[T]`、用户类堆布局仍在演进。FFI 应传递：标量、opaque `void*`、或显式 `(ptr, len)` 字节对。

### C 可表示类型白名单

| Magic 类型 | FFI | C 映射 |
|------------|-----|--------|
| `int8`…`int64`、`uint*` | ✅ | 定宽整数 |
| `float32/64` | ✅ | IEEE |
| `bool` | ✅ | `i8` 0/1 |
| `*byte` / `*T` | ✅（unsafe） | C 指针 |
| `fn(...)` | ✅ | 函数指针，C 调用约定 |
| `str`、`list`、`class` | ❌ 按值 | 用 handle 或 `(ptr,len)` |
| `Option`/`Result` | ❌ | Magic 侧构造 |

### `extern fn` 语法

```magic
extern fn libc_strlen(s: *byte) -> int

def main() -> int:
    n: int = unsafe { return libc_strlen("hello") }
    return 0
```

**降级：** `extern_lower.py` 保留声明供代码生成外部链接。

### 错误不跨 ABI

| 模式 | 用法 |
|------|------|
| 返回 `int` 状态（0=成功） | C 风格 |
| 出参 `*int32 err` | 丰富错误码 |
| 出参指针 | opaque handle |

Magic 包装层构造 `Result[Handle, int]`。**禁止**按值传递 `Result`/`Option` 跨 FFI。

### mago `[native]` JIT/AOT 链接

```toml
[native]
sources = ["csrc/*.c"]
link = ["-lm"]
```

**AOT（`build.py`）：** Magic object → runtime objects → `link_extra_c_objects` → gcc 链接。

**JIT：** 加载 runtime `.so`；**待定：** dlopen 包原生库须与 `extern` 符号匹配；MVP 要求预构建产物并文档化限制。

### Windows `cdecl`

Linux / macOS / MinGW 均用 **C 默认（cdecl）**；MVP 不暴露 `__stdcall`。

### ABI 稳定性分级

| 层级 | 内容 | 承诺 |
|------|------|------|
| **T0 — 内部** | Intrinsic、RC 头 | 不稳定 |
| **T1 — FFI MVP** | 整数、指针、`fn`、opaque handle | 主版本内稳定 |
| **T2 — 文档化** | 可选 `magic_abi.h` | 次版本弃用期 |
| **T3 — 完整对象** | 稳定 `magic_str_t` 等 | 1.0 之后 |

### 代码生成概要

1. `extern_decl` → LLVM `declare` 无 body。
2. Magic 侧在 `unsafe` 内 `call`。
3. 链接期解析；缺失符号 → 错误并提示 mago。

## 备选方案

| 方案 | 未采纳原因 |
|------|------------|
| MVP 发布完整 `magic_abi.h` | 1.0 前布局变动大 |
| ABI 传递 `Result` | 与 C 布局强耦合 |
| Windows 默认 stdcall | MinGW/gcc 生态用 cdecl |

## 迁移 / 兼容性

- Intrinsic 保留；用户 `extern` 为增量。
- T1 在发布说明中记录；破坏 T1 须主版本升级。

## 测试计划

| 测试 | 验收标准 |
|------|----------|
| `tests/test_extern_decl.py`（新） | 解析 + 类型检查 |
| `tests/test_extern_link_aot.py`（新） | AOT 链接 C shim |
| `tests/test_ffi_no_result.py`（新） | 拒绝 Result 签名 |
| Windows CI | cdecl 调用 CRT/Winsock |

- **状态：** 已实现

## 状态清单（2026-07-24）

- [x] `extern_lower` C 可表示类型白名单
- [x] 拒绝 extern 签名中的 Option/Result
- [x] mago `[native]` AOT 链接集成测试（`tests/test_mago.py`）

## 开放问题

1. **`link_name` 属性语法** — `@link("strlen")` 还是关键字？
2. **JIT 动态加载 mago native** — 进程内 dlopen 还是必须 AOT？
3. **可变参数 extern** — 延后还是支持 `...`？
4. **wchar / Windows UTF-16** — 并行 `*u16` 路径？

## 参考文献

- [`docs/ffi.md`](../ffi.md)
- [`magic/extern_lower.py`](../../magic/extern_lower.py)
- [`magic/build.py`](../../magic/build.py)
- [`docs/build.md`](../build.md)
- [`docs/mago.md`](../mago.md)
- [`docs/errors.md`](../errors.md)
- [`docs/roadmap.md`](../roadmap.md) Gen3
