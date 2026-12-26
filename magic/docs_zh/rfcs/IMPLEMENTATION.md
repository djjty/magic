[English](../../docs/rfcs/IMPLEMENTATION.md) | **简体中文**

# RFC 001–005 实现计划

本文档对照工作区基线（532 项通过测试，2026 年 7 月）跟踪 Magic Gen2/Gen3 RFC 的实现进度。

## 依赖关系图

```mermaid
flowchart TD
  R001[RFC 001 ADT and match]
  R002[RFC 002 Trait bounds and dyn]
  R003[RFC 003 Send Sync unsafe]
  R004[RFC 004 FFI ABI]
  R005[RFC 005 Async NIO gather]

  R001 --> R002
  R001 --> R004
  R003 --> R002
  R003 --> R004
  R003 --> R005
  R004 --> R005
  R002 --> R005
```

| RFC | 依赖 | 阻塞 |
|-----|------|------|
| 001 | — | 002（trait 中的 enum payload）、004（opaque enum ABI） |
| 002 | 001（名义类型）、003（Send 约束） | 005（executor Send） |
| 003 | — | 002、004、005 |
| 004 | 003（回调 Send） | 005（socket FFI） |
| 005 | 003、004 | — |

## 编译流水线（目标顺序）

```
macro_expand
→ enum_check（硬错误，lowering 前）
→ enum_lower（ADT 默认，--enum=legacy 可选）
→ trait_lower
→ dyn_lower
→ extern_lower（校验 + 保留声明）
→ desugar_result_try
→ desugar_asyncio_gather
→ typecheck
→ async_transform
→ ownership
→ codegen
```

## 阶段划分

### 阶段 1 — RFC 001：ADT 与 match

| 项目 | 基线 | 目标 |
|------|------|------|
| Enum 布局 | `enum_lower.py` 的 `int` tag | 标记联合 `{ i32 tag; payload… }` |
| Payload variant | 未解析 | `Variant(field: type)` 语法 |
| `match` | typecheck 前降级为 `if/elif` | 原生 `Match` AST → IR switch |
| 穷尽性 | `enum_check.py`，未接入 | `compile.py` lowering 前硬错误 |
| 通配符 / guard | 不支持 | `_` 与 `case Pat if cond:` |
| Option/Result | 独立 `adt.py` tag | 相同 tag 常量（0/1），共享布局规则 |

**验收测试：** `tests/test_rfc001_adt.py`、`tests/test_gen2.py`（unit enum）

### 阶段 2 — RFC 002：Trait 约束与 dyn

| 项目 | 基线 | 目标 |
|------|------|------|
| 泛型约束 | 仅 `[T]` 名称 | `[T: Send + Hash]` |
| `dyn Trait` | 单方法，stub `return 0` | 多方法 vtable，真实分发 |
| 对象安全 | 无 | 拒绝 `Self`、按值 `self`、泛型方法 |
| 一致性 | 仅 impl 合并 | 重复 impl 错误 |

**验收测试：** `tests/test_rfc002_traits.py`、`tests/test_gen2.py`

### 阶段 3 — RFC 003：Send、Sync、unsafe

| 项目 | 基线 | 目标 |
|------|------|------|
| Send | `types.py` 结构式 + 白名单 | + `unsafe impl` 覆盖 |
| Sync | 未实现 | 结构式 + `unsafe impl Sync` |
| `unsafe { }` | 未解析 | 块作用域、表达式形式 |
| 边界 | spawn/channel 部分 | + executor、Rc 禁止表 |

**验收测试：** `tests/test_rfc003_send_sync.py`、`tests/test_arc_send.py`

### 阶段 4 — RFC 004：FFI 与 ABI

| 项目 | 基线 | 目标 |
|------|------|------|
| `extern fn` | 解析 + LLVM declare | 类型白名单校验 |
| ABI 跨边界 Result | parser 允许 | 编译错误 |
| 链接 | 仅 codegen declare | `extern_lower` 校验 |
| Handle | — | 文档化 opaque `*byte` / int64 handle |
| mago `[native]` | 仅 manifest | AOT 链接 + 集成测试 |

**验收测试：** `tests/test_rfc004_ffi.py`、`tests/test_gen3.py`、`tests/test_mago.py`（native AOT）

### 阶段 5 — RFC 005：Async NIO 与 gather

| 项目 | 基线 | 目标 |
|------|------|------|
| Reactor | `magic_poll.c` MVP | 接入 async socket 辅助 |
| Async socket | 仅同步 `socket.magic` | `connect_async` / `read_async` / `write_async` |
| `gather` | 轮询两者；无失败语义 | 首错胜出 |
| Executor | `__executor_submit` | C 中记录池默认值 |
| async 中 `?` | 部分 | 与 sync 相同早返回 |

**验收测试：** `tests/test_rfc005_async.py`、`tests/test_async.py`

## 状态清单

| RFC | 状态 | 说明 |
|-----|------|------|
| 001 | 已实现 | ADT 布局、match、enum_check；Option/Result 与 enum 模型统一（M3） |
| 002 | 已实现 | 约束、多方法 dyn、对象安全、一致性/孤儿规则、关联类型、blanket 重叠检测与运行时 lowering、`Trait.Item` / `T.Item` / `Self.Item` 路径 |
| 003 | 已实现 | Sync 推导、unsafe 块、`!Send` 字段标记、`unsafe fn` |
| 004 | 已实现 | Extern 白名单、拒绝 Result/Option、mago `[native]` AOT 测试 |
| 005 | 已实现 | Async socket MVP + gather 首错；async `?` 运行时帧；poll 后端接缝（WSAPoll/poll）。Windows JIT：永久 native 运行时的 IR 在独立子进程（`magic.jit_worker`）中执行；进程内 MCJIT 复用单引擎并为入口符号加唯一后缀（避免逐次保留引擎导致堆损坏 0xc0000374 以及 async socket 卡死）。 |

## 中文 RFC 文档

`docs_zh/rfcs/` 的状态说明仅在此维护（项目约定）。
