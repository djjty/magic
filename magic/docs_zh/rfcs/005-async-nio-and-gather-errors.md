[English](../../docs/rfcs/005-async-nio-and-gather-errors.md) | **简体中文**

# RFC 005：异步 I/O、NIO 与 gather 错误语义

- **状态：** Draft
- **作者：** Magic 设计团队
- **日期：** 2026-07-24

## 摘要

本 RFC 规定 **reactor 层**（epoll / WSAPoll）、**异步 socket API**、**`run_in_executor` 生产参数**、**`gather` 失败语义**（首错 vs 聚合）、**async 中的 `?`**、**`await`-in-`try` 路线图**，以及 **单一全局 `asyncio.run` 事件循环**。它扩展 [`docs/concurrency_plan.md`](../concurrency_plan.md) MVP 与 `async_gather_desugar.py`。

## 动机

Magic async MVP（C-B1/B2/R1）已提供：

- `async def` / `await` 状态机
- `asyncio.gather(t1, t2)` 降级为并发 poll 的 `GatherTask`（`async_gather_desugar.py`）
- `run_in_executor` 线程池桥接（部分）
- Poll 原语已链接，**完整 async socket stdlib 仍缺**

生产级 async I/O 需要统一 reactor、明确 gather/`?` 错误传播、executor 参数文档，以及 `await` in `try` 路径。

## 详细设计

### 分层图

```
┌─────────────────────────────────────────────────────────────┐
│  用户代码：async def、await、asyncio.gather、? 运算符        │
├─────────────────────────────────────────────────────────────┤
│  stdlib/asyncio.magic — EventLoop、Task、sleep、gather       │
├─────────────────────────────────────────────────────────────┤
│  编译器：async_transform.py、async_gather_desugar.py         │
├─────────────────────────────────────────────────────────────┤
│  magic/csrc/magic_poll.c — epoll / WSAPoll                   │
│  magic/csrc/magic_thread.c — run_in_executor 线程池          │
├─────────────────────────────────────────────────────────────┤
│  OS：socket、pthread / Win32                                 │
└─────────────────────────────────────────────────────────────┘
```

**单一全局循环：** `asyncio.run(main)` 创建进程级 `EventLoop`（MVP 为线程局部；禁止重入嵌套 `asyncio.run`）。

### Reactor 层

**C API（`magic_poll.c`）：**

| 符号 | 作用 |
|------|------|
| `__poll_create()` | 创建 poll 集 |
| `__poll_register_sock(fd, events, userdata)` | 注册 socket |
| `__poll_wait_ms(timeout_ms)` | 等待就绪或超时 |
| `__poll_unregister(fd)` | 注销 |

| OS | 后端 |
|----|------|
| Linux | `epoll` |
| Windows | `WSAPoll` |
| macOS | `kqueue`（Phase 2）或 poll 回退 |

**EventLoop 每轮：** 排空就绪 Task → I/O poll（超时 = min(下一定时器, 0)）→ 唤醒 fd 就绪的 Task → 轮询 executor 完成队列。

### 异步 socket API（stdlib 草案）

```magic
async def connect_async(host: str, port: int) -> Socket:
    ...

async def read_async(ref mut sock: Socket, buf: *byte, n: int) -> int:
    ...
```

非阻塞 fd + reactor 注册；`await` 内部 `IoTask.poll()`。

**MVP：** TCP 客户端 connect/read/write；服务端 `accept` 为 Phase 2。

### `run_in_executor` 生产参数

| 参数 | 默认 | 说明 |
|------|------|------|
| 池大小 | `min(32, cpu_count + 4)` | `asyncio.configure_executor(n)` 可配 |
| 队列深度 | 256 | 满则 async 等待 |
| 关闭 | 循环退出时 join 工作线程 | |

闭包环境须 **`Send`**（RFC 003）。

### `gather` 失败语义

当前 MVP：双任务 poll 至 Ready；**无失败聚合**。

**1.0 提议：**

| 模式 | 行为 |
|------|------|
| **`gather(a, b)` 默认** | **首错优先** — 首个 Task 失败则取消其余 poll，错误传播给 await 方 |
| **`gather_all(...)`（新）** | **聚合** — 等待全部；返回聚合错误或列表（待定） |
| **部分成功** | 默认模式放弃其他 Task |

与 [`errors.md`](../errors.md) 一致：**async 中 `?` 与 sync 相同**，无额外 `await`。

### `?` in async

状态机在 frame 存 `Result`/`Option`；`?` 分支到 early return，完成失败 `Task`。

### `await`-in-`try` 路线图

| 阶段 | 支持 |
|------|------|
| **MVP（0.4）** | **禁止** — `await` 在 `try` 内为编译错误 |
| **M1** | `try` 仅包裹 sync 代码 |
| **M2** | 允许 `await` in `try`，frame 提升与 suspend 点 drop 文档化 |
| **M3** | `finally` + `await`（Rust 式严格 drop） |

### 单一全局 `asyncio.run`

```magic
def entry() -> int:
    return asyncio.run(main())
```

初始化 reactor + executor → 运行 `main` Task → 关闭 executor 与 poll fd → 返回退出码。

## 备选方案

| 方案 | 未采纳原因 |
|------|------------|
| 每 async 一线程 | I/O 不可扩展 |
| LLVM coroutine | llvmlite 无 coro API |
| gather 始终聚合错误 | 与 Python asyncio 首异常默认不符 |
| 每 Task OS 线程 | 违背单线程并发模型 |

## 迁移 / 兼容性

- 现有双参数 `gather` 测试保持；增量添加失败测试。
- `await` in `try` 在 M2 前仍禁止。
- Executor 默认池大小变更须发布说明。

## 测试计划

| 测试 | 验收标准 |
|------|----------|
| `tests/test_async.py` | 基础 await |
| `tests/test_gather_first_error.py`（新） | 第二 Task 失败时首 Task 取消 |
| `tests/test_run_in_executor.py`（新） | 阻塞函数 offload；Send 检查 |
| `tests/test_poll_socket.py`（新） | 异步 echo 客户端 |
| `tests/test_async_question.py`（新） | async 中 `?` 传播 Err |
| `tests/test_await_in_try_reject.py`（新） | M2 前编译错误 |

- **状态：** 部分实现（运行时缺口已关闭；IOCP/kqueue 后端延后）

## 状态清单（2026-07-24）

- [x] `gather` 首错字段（`failed`、`err`）desugar
- [x] Executor 默认值在 `magic_thread.c` 中文档化
- [x] 异步 socket stdlib MVP（`socket.magic` + `magic_socket.c` poll 辅助）
- [x] 返回 `Result` 的 async fn 上 async `?` desugar（见 `tests/test_rfc005_async.py`）
- [x] async `?` 经状态机帧的完整 runtime/codegen
- [x] Windows 异步 socket echo e2e（FIONREAD + WSAPoll 读就绪修复）
- [x] Windows JIT 测试隔离：永久 native 运行时的 IR 在子进程执行（`magic/jit_worker.py`）；进程内复用单 MCJIT 引擎并为入口符号加唯一后缀
- [x] Poll 后端选择接缝（`magic_poll_backend.h`；Windows 用 WSAPoll，其他平台用 `poll`）
- [ ] IOCP / kqueue 专用后端（仅有接缝；MVP 为 WSAPoll/poll）

## 开放问题

1. **取消 API** — 1.0 提供显式 `Task.cancel()` 还是之后？
2. **`gather` 元数** — 如何泛化超过两个 Task（当前 desugar 限制）？
3. **Windows IOCP** — 服务端规模是否替代 WSAPoll？（MVP 已修复 Windows `read_async` 挂起：`FIONREAD` + `POLLIN|POLLRDNORM`，见 `magic_socket.c`；全局 poll 为 connect/write 注册 `POLLOUT`）
4. **循环局部 vs 全局 executor** — 每进程一个池是否足够？**

## 参考文献

- [`docs/concurrency_plan.md`](../concurrency_plan.md)
- [`magic/async_gather_desugar.py`](../../magic/async_gather_desugar.py)
- [`magic/async_transform.py`](../../magic/async_transform.py)
- [`docs/errors.md`](../errors.md)
- [`magic/csrc/magic_poll.c`](../../magic/csrc/magic_poll.c) — poll 层（若存在）
- [`magic/csrc/magic_thread.c`](../../magic/csrc/magic_thread.c) — executor
- [`docs/roadmap.md`](../roadmap.md) R7
