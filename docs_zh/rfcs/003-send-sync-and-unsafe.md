[English](../../docs/rfcs/003-send-sync-and-unsafe.md) | **简体中文**

# RFC 003：`Send`、`Sync` 与 `unsafe`

- **状态：** Draft
- **作者：** Magic 设计团队
- **日期：** 2026-07-24

## 摘要

本 RFC 规定 **`Send`/`Sync` 自动 trait 推导**、**`unsafe impl` 覆盖**、**`unsafe { }` 块语义**，以及 **`spawn`、channel、FFI 回调、闭包环境** 的跨线程边界规则。它形式化 `typechecker.py` 中部分已有实现，并与 [`docs/traits.md`](../traits.md)、[`docs/errors.md`](../errors.md)、[`docs/concurrency_plan.md`](../concurrency_plan.md) 对齐。

## 动机

Magic 今日已执行简化 Send 检查：

- `Channel.send(T)` 与 `spawn` 要求 `T: Send`（`magic/types.py` 白名单 + 字段规则）。
- **`Rc[T]` 禁止跨线程**（`test_arc_send.py`）。
- 已解析 **`unsafe impl Send for Type`**（`test_gen2.py`）。

Magic 1.0 完整方案需要自动 trait 推导、`Sync`、`unsafe` 块语义，以及闭包捕获的 Send 检查。

## 详细设计

### 自动 trait 推导

**Send：** 类型 `T` 在所有 owned 字段均为 `Send` 时为 `Send`。

**Sync：** 类型 `T` 在 `&T` 为 `Send` 时为 `Sync` — 通常所有字段 `Sync`，或通过 `Mutex` 内部可变。

| Trait | 自动？ | 覆盖 |
|-------|--------|------|
| `Send` | 是 — 结构式 | `unsafe impl Send for T` |
| `Sync` | 是 — 结构式 | `unsafe impl Sync for T` |

**内置规则**（扩展 `types.py` 中 `is_send_type`）：

| 类型 | Send | Sync |
|------|------|------|
| 数值、`bool`、`char`、`byte`、`type` | ✅ | ✅ |
| 非捕获 `fn(...)` | ✅ | ✅ |
| `str`、`list[T]` | `T: Send` 则 ✅ | `T: Sync` 则 ✅ |
| 用户 `class` | 全字段 Send 则 ✅ | 全字段 Sync 则 ✅ |
| `Rc[T]` | 仅单线程 | 仅单线程 |
| `Arc[T]` | `T: Send + Sync` | 同左 |
| `Mutex[T]` | ❌ | `T: Send` 时 wrapper ✅ |

**`Rc` 跨线程禁止：** 在 `Channel.send`、`spawn` 参数等处 **编译错误**。

### `unsafe impl` 覆盖

```magic
unsafe impl Send for RawHandle:
    pass
```

规则：MVP 仅自动 trait；编译器 **不验证** 安全性；须在注释中说明不变量。

### `unsafe { }` 块语义

| 方面 | 规则 |
|------|------|
| **作用域** | 块内语句与表达式 |
| **放宽检查** | 裸指针解引用、FFI、手动 Send 证明 |
| **保留检查** | 所有权 move/借用（除非 API 显式 unsafe） |
| **嵌套** | 允许 |
| **`unsafe fn`** | MVP 延后 — 仅块 |

Unsafe 块 **不关闭** 借用检查器。

### 边界规则

#### `spawn` / `Channel`

| 检查点 | 规则 |
|--------|------|
| `spawn` 参数/捕获 | 全部须 `Send`；`Rc` **错误** |
| `Channel.send(T)` | `T: Send` |
| 跨线程 | **`raise` 禁止** — 用 `Result` + channel（[`errors.md`](../errors.md)） |

#### FFI

线程入口回调须 `Send`；C 指针须在 `unsafe` 内使用；**`extern fn` 不得按 ABI 返回 `Result`**（见 RFC 004）。

#### 闭包环境（路线图）

```
closure_env Send  当且仅当  所有捕获变量类型: Send
```

### 规则表（速查）

| API | 须 Send | 禁止 Rc | 备注 |
|-----|---------|-----------|------|
| `spawn` | 参数+捕获 | ✅ | |
| `Channel.send` | `T` | ✅ | move |
| `Arc::new` | `T` + Sync | ✅ | |
| `run_in_executor` | 闭包 env | ✅ | RFC 005 |
| 跨线程 `raise` | — | — | **禁止** |

### 检查器算法概要

```
is_send(T):
  若在 unsafe_send_impls → true
  结构式递归字段；Rc 单线程 Send 但 cross_thread API 单独拒绝 Rc
  闭包 → 所有捕获 Send

check_cross_thread(api, types):
  若 is_rc(T) → error
  若 not is_send(T) → error
```

在 `spawn`、`Channel.send`、`run_in_executor` 调用点由类型检查器调用。

## 备选方案

| 方案 | 未采纳原因 |
|------|------------|
| 仅手动 impl Send | Stdlib 过于冗长 |
| 运行时 Send 检查 | 系统语言须编译期 |
| 允许跨线程 `Rc` | 非原子 RC 头竞态 |
| `unsafe` 关闭所有权 | 违背 Magic 核心模型 |

## 迁移 / 兼容性

- 现有 `unsafe impl Send` 测试仍有效。
- 更严结构式 Send 可能破坏依赖不完整检查的旧代码 — 次版本 + lint。
- 跨线程 `raise` 永久禁止。

## 测试计划

| 测试 | 验收标准 |
|------|----------|
| `tests/test_arc_send.py` | Arc OK；Rc 拒绝 |
| `tests/test_gen2.py` | `unsafe impl Send` 接受 |
| `tests/test_send_structural.py`（新） | 含 `!Send` 字段的 class 在 spawn 处拒绝 |
| `tests/test_unsafe_block.py`（新） | FFI 仅在 unsafe 内 |

- **状态：** 已实现

## 状态清单（2026-07-24）

- [x] `is_sync_annotation` 结构式推导
- [x] `unsafe impl Sync` 解析
- [x] `unsafe:` 块语句
- [x] unsafe 内 typecheck 的 extern fn 注册
- [x] `!Send` 字段标记语法（`field: !Send T`）
- [x] `unsafe fn` 声明（调用须在 `unsafe:` 块内）

## 开放问题

1. **`!Send` 字段标记语法** — 显式 opt-out 还是仅推导？
2. **`Sync` MVP 范围** — 全结构式还是仅 `Arc`/`Mutex`？
3. **stdlib 中的 `unsafe fn`** — 谁可以声明？
4. **`dyn Trait` 的 Send** — vtable + data 均为 Send 时是否自动？

## 参考文献

- [`magic/ownership.py`](../../magic/ownership.py)
- [`magic/types.py`](../../magic/types.py)
- [`magic/typechecker.py`](../../magic/typechecker.py)
- [`docs/traits.md`](../traits.md)
- [`docs/errors.md`](../errors.md)
- [`docs/concurrency_plan.md`](../concurrency_plan.md) §4.4
- [`tests/test_arc_send.py`](../../tests/test_arc_send.py)
