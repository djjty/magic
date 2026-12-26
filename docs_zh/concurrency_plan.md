[English](../docs/concurrency_plan.md) | **简体中文**

# Magic 并发能力设计与实施计划

> 文档版本：2026-12-24\
> 范围：语言级协程、一等函数/回调、OS 线程真并行、简洁并行语法糖  
> 衔接：[`stdlib_plan.md`](../docs/stdlib_plan.md) §1.4 / §2.2.17 / §3.2 Phase 0.7–0.8（深化扩展，不与之矛盾）  
> 设计契约：[`language_spec.md`](language_spec.md) §6、[`roadmap.md`](roadmap.md) §3 并行轨道（R7）  
> 验证命令：`python -m pytest tests/ -q`（勿依赖有问题的 pixi run）

---

## 实现状态（2026-12-24 更新）

线程与 async MVP 已包含并发 `gather`、executor 和 TCP reactor。

| 阶段 | 内容 | 状态 |
|------|------|------|
| **C-A1** | 函数类型 `fn(T)->R`、顶层取址、间接调用 `fp(x)`/`(fp)(x)`、高阶参数/返回、Copy 语义、C 回调 POC（`magic/csrc/magic_callback.c`） | ✅ 已实现（`tests/test_fn_ptr.py`） |
| **C-C0** | OS 线程真并行（`magic/csrc/magic_thread.c`，pthread/Win32）、Mutex、Channel、`stdlib/thread.magic`、build/jit 条件链接（非 Windows `-lpthread`） | ✅ 已实现（`tests/test_thread.py`） |
| **C-D1** | `spawn expr` → `JoinHandle[T]`、`.join()`、`par for x in xs:` 分块并行归约（脱糖到 `__thread_spawn`/`__thread_join`/`__par_for_sum_i32`） | ✅ 已实现（`tests/test_spawn.py`） |
| **C-C1** | `Arc[T]` 原子引用计数 + Send 检查 | ✅ 已实现（`tests/test_arc_send.py`） |
| **C-D2** | `parallel:` 结构化块 auto-join | ✅ 已实现（`tests/test_parallel_block.py`） |
| **C-B1** | `async def` / `await` 状态机 MVP + `Task`/`poll` | ✅ MVP 已实现（`tests/test_async.py`） |
| **C-B2** | `asyncio.gather` / `await all` | ✅ MVP 已实现：事件循环并发轮询子任务 |
| **C-R1** | `run_in_executor` + 线程池 executor；blocking→async 桥 | ✅ MVP 已实现 |
| **C-B3** | 非阻塞 TCP + poll/WSAPoll 接入事件循环 | ✅ TCP MVP：`connect_async`、`read_async`、`write_async`、`close_async`；手动驱动的 `AcceptTask.poll()` 也注册读事件 |

`connect_async` 失败时返回句柄为 `0` 的 `TcpSocket`，包括连接拒绝；
主机名仍通过同步 `getaddrinfo` 解析。`socket.set_timeout(s, ms)` 分别为每次
读写从首次轮询起计时（`0` 表示无超时）。读取在 EOF、超时或错误时返回 `""`，
沿用同步 API 的约定；写入会续写尚未发出的数据，成功返回总字节数，
超时或失败返回 `-1`（部分数据可能已发出）。Socket 未启用 linger，关闭会
立即清除句柄；`await socket.close_async(s)` 成功或已关闭时返回 `0`，关闭错误
时返回 `-1`。挂起的任务只注册所需的就绪事件，关闭时清除注册。

回环测试覆盖两个 socket 通过 `gather` 并发回显、对端无数据时超时、EOF 和
连接拒绝。请把 socket 的 `await` 放在直线代码中；此次不扩展 `while`/`for`
等控制流中的挂起支持。直接 `await socket.accept_async(...)`、异步 DNS、
异步 UDP 和 IOCP 不属于本次 TCP MVP。

**双轨指引（R7）：** CPU 并行 → `spawn` / `par for` / `parallel:`；I/O 并发 → `async`/`await`；async 中阻塞 → `run_in_executor`。**async 内 `?`** 与 sync 同语义（见 [`errors.md`](errors.md)）。

**剩余 MVP 限制：** `spawn` 仅顶层函数、单 `int`/`int64` 参数、`int` 返回；无闭包捕获或复杂类型 spawn 传递；`try` 内 `await` 禁止。stdlib 兄弟函数限制将由 **`private def`** 解决（Gen1 — 见 [`roadmap.md`](roadmap.md) G1-9）。JIT 与 AOT 均可跑线程。

---

## 0. 文档目的与分层模型

Magic 的「并发」与「并行」在本设计中**刻意分层**，避免混为一谈：

| 层次 | 含义 | 执行模型 | 典型 API |
|------|------|----------|----------|
| **并发（Concurrency）** | 单线程内多任务交错推进 | 协程挂起/恢复 + 事件循环 | `async def` / `await` / `Task` |
| **并行（Parallelism）** | 多核同时执行 | OS 线程（pthread / Win32） | `spawn` / `par for` / `Thread` / `channel` |
| **整合运行时** | I/O 并发 + CPU 并行 | 单线程 reactor + 线程池 executor | `asyncio.run` + `run_in_executor` |

**设计原则：**

1. **函数指针（A）是一切回调与线程入口的前置**——signal、qsort comparator、线程 `start_routine`、async completion 均依赖。
2. **消息传递优先于共享可变状态**——channel 为跨线程默认模型；mutex 为 escape hatch。
3. **所有权模型约束线程安全**——跨线程传递遵循 `Send`；共享只读/受控可变遵循 `Sync` + `Arc`/`Mutex`（简化版 Rust 语义）。
4. **语法糖脱糖到底层原语**——用户写 `spawn` / `par for`，编译器生成 `Thread.spawn` + `channel`/`join`。
5. **与现有 Python 式缩进语法一致**——新关键字块级缩进，不引入 `{}` 块语法。

---

## 1. 现状与约束（设计依据）

### 1.1 词法 / 语法 / AST

| 组件 | 现状 | 对并发的含义 |
|------|------|--------------|
| `magic/lexer.py` | 关键字含 `def/ref/mut/for/...`；**无** `async/await/spawn/parallel/par/fn` | 需新增 token |
| `magic/tokens.py` | 同上 | 同上 |
| `magic/parser.py` | 缩进块（INDENT/DEDENT）；`def` 解析为 `FunctionDef`；**无** `async def` | 需扩展函数定义与语句 |
| `magic/ast_nodes.py` | `FunctionDef(name, type_params, params, return_type, body)`；`Call(func: str, args)` **仅支持名字调用** | 函数指针需 `CallExpr(callee: Expr, args)` 或 postfix `(f)(args)` |
| `For` | `for target in iter_expr:` 标准形式 | `par for` 可复用并加修饰符 |

**关键约束：** 当前 `Call.func` 是 **字符串**（函数名），不支持 `(fp)(x)` 间接调用。实现函数指针必须扩展表达式/调用 AST 与 parser postfix 规则。

### 1.2 类型系统

| 组件 | 现状 | 缺口 |
|------|------|------|
| `magic/types.py` | `MagicType` 枚举 + `ListType` / `RcType` / `WeakType` / `TypeParam` | **无** `FnType` |
| `magic/typechecker.py` | `FunctionSig(params: list[MagicType], return_type)`；`_resolve_callable(name)` 仅按名解析 | 无法类型检查函数值、高阶参数 |
| 泛型 | 函数/类单态化（`mangle_generic`） | 函数指针可指向单态化后的符号 |

**Copy 类型（`ownership.py` / [`types.md`](./types.md)）：** 所有数值、`bool`、`char`/`byte`、`type` 为 Copy；`str`/`list`/`class` 为 Move。函数指针应归入 **Copy**（指针宽，无 drop）。

### 1.3 代码生成

| 能力 | 现状 |
|------|------|
| 函数发射 | `_declare_function` → `ir.FunctionType` + 具名 `ir.Function`；存入 `self.functions[key]` |
| 调用 | **直接** `builder.call(self.functions[target], args)`；无 `invoke` 间接调用 |
| 入口 | AOT `main(argc, argv)` 包装；JIT 通过 ctypes 调 `main` |
| 异常 | setjmp/longjmp 风格 `magic_raise` |
| 协程 | **无**；llvmlite **无** `CoroutineType` / `llvm.coro.*` 绑定（已探针验证） |

**结论：** LLVM coroutine intrinsics 在 llvmlite 侧不可直接用；async 应走 **编译期 async→状态机变换**（见 §B）。

### 1.4 运行时 / 构建 / JIT

| 组件 | 现状 |
|------|------|
| `magic/runtime.py` | libc：`malloc/free/printf/...`；`magic_rc_*`（**非原子** i32 load/store）；**无** pthread/atomic |
| `magic/builtins.py` | 固定 intrinsic 表；**无**用户 `extern` |
| `magic/csrc/` | `magic_http/time/fs/...`；模式：C 实现 + IR 符号条件链接 |
| `magic/build.py` | `MagicRuntimeModule(source, symbols, extra_link_flags)`；Windows `-lws2_32`；**无** `-lpthread` |
| `magic/jit_runner.py` | 按需编译加载 runtime `.so/.dll`；与 AOT 共用模块表 |

**JIT 线程可行性：** 可行——JIT 加载的 `.so` 可含 pthread；Magic 生成代码调用 C 线程 API 与 AOT 相同。注意 Windows 需链接相应 import lib。

### 1.5 所有权 / 内存模型

| 机制 | 现状 | 多线程影响 |
|------|------|------------|
| Move / Borrow | 单线程静态分析 | 跨线程 move 需 `Send` 约束 |
| `Rc[T]` | header `{i32 strong, i32 weak}`，**普通** load/store | **非线程安全**；多线程共享须 `Arc[T]`（原子计数） |
| `weak[T]` | 同上 | 与 `Arc` 配对 |
| 循环检测 | 编译期 Rc 环检测 | `Arc` 环仍危险；文档禁止跨线程 Rc 环 |
| 全局可变 | v1 **不支持** | 线程局部存储（TLS）P2 再议 |

### 1.6 已有规划衔接

| 来源 | 内容 | 本设计关系 |
|------|------|------------|
| `stdlib_plan.md` §1.4 | 缺失 async、函数指针、线程/atomic | 本文件为 Phase 0.7/0.8 **深化** |
| `stdlib_plan.md` §2.2.17 | asyncio 需协程 + I/O 多路复用 | §B + Phase 5 对齐 |
| `stdlib_plan.md` §3.2 | Phase 0.7 协程、0.8 函数指针 | 拆为更可执行的子阶段（§6） |
| [`ownership_design.md`](./ownership_design.md) | Rc/weak/drop/借用 | 扩展 `Arc`/`Send`/`Sync`（§C.4） |
| [`types.md`](./types.md) | 类型清单 | 增补 `fn(...)`、`Arc[T]`、`Task[T]` |

### 1.7 编译流水线（不变）

```
lex → parse → typecheck → check_ownership → LLVMCodeGen.emit_module
```

并发特性各阶段在 **typecheck / ownership / codegen** 插入新 pass 或扩展（async 变换建议在 typecheck 之后、codegen 之前）。

---

## 2. 块 A — 函数指针 / 一等函数与回调

> **优先级 P0** | 估计 **8–12 人日** | 一切并发 API 的前置

### 2.1 语法草案

```magic
# 函数类型（参数可 ref/mut，与 def 一致）
type IntCmp = fn(ref a: int, ref b: int) -> int

def add(a: int, b: int) -> int:
    return a + b

def call_twice(f: fn(int) -> int, x: int) -> int:
    return f(x) + f(x)

def main() -> int:
    fp: fn(int, int) -> int = add          # 顶层函数名 decay 为 fn 值
    _: int = call_twice(add, 3)             # 传函数值
    return fp(1, 2)                          # 直接调用 fn 值 → 3
```

**MVP 限制（v1）：**

- 仅 **无捕获** 函数：顶层函数、单态化后的泛型实例、static 方法（不含 `self` 闭包）。
- **不支持** 捕获局部变量的闭包（Phase A+ 可选）。
- C 回调需 **`extern "C"` 装饰** 或命名约定 `_magic_cabi_*` 保证 ABI。

**间接调用语法（二选一，推荐 1）：**

```magic
# 1) postfix 调用（推荐，与现有 method call 一致）
fp: fn(int) -> int = add
y: int = fp(10)

# 2) 显式括号
y2: int = (fp)(10)
```

Parser 改动：`Name`/`Attribute` postfix 遇到 `(` 时，若类型为 `fn(...)` 则生成 `CallExpr(callee=node, args=...)`，而非仅 `Call(func=name)`。

### 2.2 AST / 类型系统改动

| 改动 | 说明 |
|------|------|
| `FnType` dataclass | `params: list[tuple[TypeAnnotation, str\|None]]`, `return_type: TypeAnnotation`；可选 `c_abi: bool` |
| `TypeAnnotation` 并集 | 加入 `FnType` |
| `Call` 扩展 | `CallExpr(callee: Expr, args: list[Expr])` 或让 `Call` 的 `func` 改为 `str \| Expr` |
| `FunctionDef` | 可选 `is_cabi: bool` |
| `FunctionSig` | 扩展存完整 `TypeAnnotation`（含 fn 参数 borrow） |
| typechecker | 高阶函数参数匹配；`CallExpr` 实参检查；函数名在值上下文 decay 为 `FnType` |

**类型别名：** `type Handler = fn(int) -> void` 复用现有 `TypeAlias` + 展开。

### 2.3 Codegen 方案

1. **函数值表示：** `{i8*, i8*}` 或单指针 `{fn_ptr}`；推荐 **单 i8\*** 存函数地址，签名 entirely static 在 `FnType`。
2. **取址：** 顶层 `add` → `bitcast @add to i8*` 或 typed `@add` → `ptrtoint`（调试友好用 typed）。
3. **间接调用：** `builder.invoke(fn_ptr_ty, fn_val, args)` 或 `inttoptr` + `call`。
4. **单态化符号：** 泛型 `identity__int` 可取址为 `fn(int)->int`。
5. **与直接 call 共存：** 名字调用 `foo(x)` 仍走直接 `call @foo` 优化路径。

**C 回调桥（signal / qsort / thread entry）：**

```c
// magic/csrc/magic_callback.c
typedef int (*magic_fn_i32_i32)(int, int);
int magic_trampoline_i32_i32(void* ctx, int a, int b) {
    magic_fn_i32_i32 f = (magic_fn_i32_i32)ctx;
    return f(a, b);
}
```

Magic 侧注册 `{fn_ptr, optional_userdata}` 到 C 层；线程入口类似 `void* (*start)(void* arg)`。

### 2.4 运行时 / C 绑定

- 初期 **无需** 新 C 文件，仅 LLVM 层函数指针。
- 回调 POC：`magic/csrc/magic_callback.c` + `__register_at_exit` 或 `qsort` 测试。

### 2.5 所有权与安全

| 规则 | 说明 |
|------|------|
| `fn(...)` 为 **Copy** | 赋值/传参复制指针，无 drop |
| 函数值不含堆资源 | 无 use-after-move 问题 |
| 借用参数 | `fn(ref s: str) -> int` 类型合法，但 **函数指针本身** 不延长被借数据生命周期；文档：回调调用方须保证指针有效 |
| C 回调 | 禁止 Move 类型参数跨 C 边界 unless `Arc` + userdata（P1） |

### 2.6 对现有特性影响

- `Call(func=str)` 保留；新增 `CallExpr` 路径。
- `algo.sort_int` 未来可 `sort(ref mut xs, cmp: fn(ref int, ref int) -> int)`。
- ownership 对 fn 值仅 COPY 模式。

### 2.7 风险与取舍

| 风险 | 缓解 |
|------|------|
| 泛型 fn 取址歧义 | 必须显式单态实例或类型注解 |
| 方法值 `obj.method` | MVP 不支持；需 vtable（P2） |
| JIT/AOT ABI 不一致 | 统一 C calling convention；Windows x64 注意 |

### 2.8 阶段 A 落地步骤

1. `types.py`：`FnType` + parse `fn(...)` 类型语法  
2. `lexer/parser`：`fn` 关键字；postfix call on fn 值  
3. `typechecker`：高阶类型、`CallExpr`  
4. `codegen`：取址 + indirect call  
5. `ownership.py`：fn 为 Copy  
6. `tests/test_fn_ptr.py`：传参、返回、排序 comparator POC  

---

## 3. 块 B — 协程 / async / await（单线程并发）

> **优先级 P1**（依赖 A 用于 completion 回调） | 估计 **18–28 人日**

### 3.1 语法草案

```magic
async def fetch(ref url: str) -> str:
    resp: str = await http_get_async(url)
    return resp

async def main() -> int:
    a: Task[str] = spawn_async(fetch, "http://example.com")
    b: Task[str] = spawn_async(fetch, "http://other.com")
    x: str = await a
    y: str = await b
    print(x)
    print(y)
    return 0

def entry() -> int:
    return asyncio.run(main())
```

**关键字：** `async`（修饰 `def`）、`await`（前缀表达式）。

### 3.2 实现路线选型

| 方案 | 优点 | 缺点 | llvmlite 可行性 | 工作量 |
|------|------|------|-----------------|--------|
| **LLVM coroutine intrinsics** | LLVM 官方、可组合 | llvmlite **无** coro API；需手写 IR 或升级 | ❌ 当前不可行 | 高 |
| **CPS 变换** | 语义清晰 | 全程序 CPS 影响大；与异常/drop 交织复杂 | ✅ | 很高 |
| **Async→状态机（推荐）** | 与 Python/Rust async 同类；局部 transform | 需处理 try/await、drop 在 suspend 点 | ✅ | 中高 |

**推荐结论：编译期 async 函数 → 状态机 struct + `poll/resume` 方法**，不采用 LLVM coro intrinsics，不做全程序 CPS。

### 3.3 语义模型

- `async def f(...) -> T` 脱糖为返回 `Task[T]`（或 `Coroutine[T, E]`）的 **生成器状态机**。
- `await expr`：`expr` 须为 `Task[U]` 或 `Awaitable[U]`；挂起当前协程，将控制权交还 **事件循环**。
- 协程栈：状态存于 **堆分配帧**（`CoroutineFrame` class）；局部变量变为帧字段。
- **单线程**：`await` 不阻塞 OS 线程；事件循环在 `poll` 就绪 Task 间切换。

**最小 desugaring 示意：**

```magic
# 源码
async def foo() -> int:
    x: int = await bar()
    return x + 1

# 概念脱糖（非用户可见）
class foo__Frame:
    state: int
    x: int
    # ...
    def poll(ref mut self) -> Poll[int]:
        match self.state:
            case 0:
                t: Task[int] = bar()
                self.state = 1
                return Pending(t)
            case 1:
                return Ready(self.x + 1)
```

编译器自动生成 `state` 编号与 `Poll`/`Pending`/`Ready` 枚举（stdlib 或内建）。

### 3.4 AST / 类型系统改动

| 节点 | 说明 |
|------|------|
| `AsyncFunctionDef` | 或 `FunctionDef(is_async=True)` |
| `Await(expr)` | 新表达式 |
| 返回类型 | `async def` 的 `-> T` 表示 `Task[T]` 对外；内部检查一致 |
| typechecker | `await` 仅在 `async def` 内；传播 `Task` 泛型 |

**与 A 的关系：** I/O completion 注册 `fn(void* -> void)` 回调，回调内 `waker.wake()` 将 `Task` 标为 Ready。

### 3.5 Codegen 方案

1. **新 pass `async_transform(program) -> program'`**（在 ownership 前或后，需与 drop 协同设计）。
2. 每个 `async def` 生成：
   - `struct Frame`（字段 = 原局部 + state id）
   - `fn poll(frame*) -> i8 tag + union result` 或 Magic class 方法
3. `await` 点：保存 state；返回 `Pending` 给调度器。
4. 非 async 代码 **不变**；直接 `call` 同步函数。

**Drop 与 suspend：** 在 `await` 前 **不得** 持有已 move 且未存帧的局部；ownership pass 需感知 suspend 点，将 owned 值 **移入帧**。

### 3.6 标准库：`stdlib/asyncio.magic`

| 组件 | 职责 |
|------|------|
| `Task[T]` | 状态：Pending / Ready(T) / Failed |
| `EventLoop` | `run_until_complete`；`call_soon`；驱动 `poll` |
| `Waker` | 跨 C 回调唤醒 Task |
| `sleep_ms_async` | 定时器堆（纯 Magic 或 C timerfd/WaitableTimer） |
| `gather` / `await_all` | 多 Task 并发等待（单线程交错） |

**非阻塞 I/O 分层：**

```
stdlib/asyncio.magic
    ↑ Magic 包装
magic/csrc/magic_poll.c   — select / poll / WSAPoll / epoll（Linux）/ IOCP（P2）
    ↑
libc / Winsock
```

Phase B **最小** 可先用 **线程池 + blocking I/O + channel 回传** 模拟 async（见 §5 过渡），再换真 reactor。

### 3.7 所有权与安全

- 协程帧为 **Move 容器**；`Task` 持有 `Rc[Frame]` 或 owned frame。
- `await` 期间帧存活；取消（P2）须 drop 帧内 owned 字段。
- `Send`：async 跨线程 executor 时，帧类型须 `Send`（Phase 5）。

### 3.8 风险与取舍

| 风险 | 缓解 |
|------|------|
| try/except/finally 与 await 交织 | 参考 Rust `Pin` 简化版；MVP 禁止 `await` 在 `try` 内（或有限支持） |
| 与 ownership 冲突 | suspend 点明确「升堆」规则 |
| 开发量 | MVP 仅 `await Task` + 单线程 loop；无 generator `yield` |

---

## 4. 块 C — 多线程真并行（多核）

> **线程原语 P0** | **Arc/Send P1** | 估计 **12–20 人日**（不含语法糖）

### 4.1 架构定位

```
┌─────────────────────────────────────────┐
│  Magic 用户代码：spawn / par for / channel │
├─────────────────────────────────────────┤
│  stdlib/thread.magic, sync.magic, channel.magic │
├─────────────────────────────────────────┤
│  magic/csrc/magic_thread.c (pthread / Win32)     │
│  magic/csrc/magic_sync.c   (mutex, cond, atomic) │
│  magic/csrc/magic_channel.c (MPMC queue)         │
├─────────────────────────────────────────┤
│  OS: pthread / libwinpthread / Win32 API         │
└─────────────────────────────────────────┘
```

与 **async（B）** 关系：默认 **独立**；整合时 reactor 线程 + `ThreadPoolExecutor`（§5 Phase 5）。

### 4.2 线程原语 API（stdlib）

```magic
class Thread:
    def spawn(f: fn() -> int, ref name: str) -> Thread   # MVP: 无参 thunk；P1: fn(void*) + Arc 传参
    def join(ref mut self) -> int
    def detach(ref mut self) -> None

# C 绑定（builtins / runtime）
# __thread_spawn(entry: fn(void*) -> void*, arg: void*) -> handle
# __thread_join(handle) -> void*
# __thread_detach(handle) -> void
```

**`magic/csrc/magic_thread.c`：**

- POSIX：`pthread_create` / `pthread_join` / `pthread_detach`
- Windows：`_beginthreadex`（CRT 安全）或 `CreateThread`；链接 `-lpthread`（MinGW）或原生 API

**`build.py`：**

```python
MagicRuntimeModule(
    MAGIC_THREAD_C_SOURCE,
    ("__thread_spawn", "__thread_join", "__thread_detach"),
    lambda triple: ["-lpthread"] if not _is_windows_target(triple) else [],
)
```

MinGW 静态链接时注意 `-static` 与 `-lpthread` 顺序（已有 `-static` 默认）。

### 4.3 同步原语

| 原语 | Magic API | C 实现 |
|------|-----------|--------|
| Mutex | `class Mutex` / `lock(ref mut self) -> Guard` | `pthread_mutex_t` / `CRITICAL_SECTION` |
| CondVar | `Cond.wait(ref mut self, ref mut mutex)` | `pthread_cond_t` / `CONDITION_VARIABLE` |
| Atomic | `AtomicInt.load/store/fetch_add` | C11 `_Atomic` / `Interlocked*` |
| Channel | `Channel[T].send` / `.recv` | 有界队列 + mutex 或 lock-free（P2） |

**推荐并发安全模型：**

```magic
def worker(ref mut ch: Channel[int]) -> int:
    msg: int = ch.recv()
    return msg * 2

def main() -> int:
    ch: Channel[int] = Channel[int].new(16)
    t: Thread = Thread.spawn(worker_entry, "w")  # worker_entry 闭包脱糖为 fn+Arc 上下文
    ch.send(21)
    _: int = t.join()
    return 0
```

Channel **转移所有权**：`send` 对 Move 类型为 move；Copy 类型为 copy。避免共享 `mut` 全局。

### 4.4 所有权与线程安全（Send / Sync / Arc）

#### 4.4.1 现状：`Rc[T]` 非原子

`magic_rc_retain/release` 使用普通 `load`/`store`（见 `runtime.py`），**多线程 data race**。禁止将 `Rc[T]` 跨线程共享（编译期报错或 lint）。

#### 4.4.2 引入 `Arc[T]`

- 新类型 `Arc[T]`：header 使用 **atomic fetch_add/sub**（至少 `seq_cst` 或 `acq_rel`）。
- API 与 `Rc` 类似：clone = retain；drop = release。
- `weak[T]` 可升级为 `Arc` 配套（P1）。

#### 4.4.3 Send / Sync（简化 trait）

不引入完整 Rust trait 系统；用 **编译期标记 + 内置规则**：

| 标记 | 含义 | 默认规则 |
|------|------|----------|
| **Send** | 可 **move** 到另一线程 | 所有 Copy 类型；`str`/`list`/`class` 若所有字段 Send 则 Send；`Arc[T]` 当 `T: Send` |
| **Sync** | 可 **通过 `Arc`/ref** 跨线程共享 | 纯 Copy 类；`Mutex[T]` 包装后 Sync |

**检查点：**

- `Thread.spawn` 的参数包须 `Send`
- `Channel.send(T)` 须 `T: Send`
- `Arc[T]` 要求 `T: Send + Sync`（与 Rust 一致，可简化 MVP 为 `T: Send` only + 文档）

**跨线程 move 示例：**

```magic
def producer(ch: Channel[str]) -> int:   # str move into channel — OK if str: Send
    s: str = "hello"
    ch.send(s)   # s moved
    return 0
```

`str`/`list` 内部指针不共享 alias 时 Send；含 `ref` 借用字段的 class **!Send**。

#### 4.4.4 数据竞争

- **默认：** 无 `Sync` 的 `mut` 共享 → 类型错误。
- **Escape：** `Mutex[T]` / channel 串行化访问。
- ownership **不** 跨线程追踪 borrow；线程边界 **只允许 move 或 Arc**。

### 4.5 线程池与数据并行

```magic
class ThreadPool:
    def new(n: int) -> ThreadPool
    def submit(ref mut self, f: fn() -> int) -> TaskHandle[int]  # 阻塞 future，非 async
    def shutdown(ref mut self) -> None

def par_map(ref xs: list[int], f: fn(int) -> int) -> list[int]:
    pool: ThreadPool = ThreadPool.new(4)
    # ... spawn len(xs) jobs, collect via channel
    return result
```

Work-stealing 调度器为 **P2**；MVP 用固定队列 + N worker 线程。

### 4.6 JIT 考量

- 线程 API 在共享库中；JIT 与 AOT 同一 `magic_thread.c`。
- 注意：JIT 进程内多线程 + LLVM JIT 默认 **需验证** 线程安全；建议 JIT 测试主线程 spawn 子线程调用已 JIT 的函数（应可行，代码页 RX）。

### 4.7 风险与取舍

| 风险 | 缓解 |
|------|------|
| `-static` + pthread | 文档说明 MinGW 需 `-Wl,--whole-archive -lpthread` 等 |
| Arc 与 Rc 双轨 | 命名区分；禁止 implicit 转换 |
| Send 推断不全 | MVP 白名单 + 显式 `unsafe Send` 注解（P2 可选） |

---

## 5. 块 D — 简洁并行语法（重点）

### 5.1 候选方案对比

| 方案 | 示例 | 优点 | 缺点 | 推荐度 |
|------|------|------|------|--------|
| **① `spawn`** | `t = spawn worker(x)` | 极简；类似 Go/rust thread spawn | 需约定返回 `Thread`/`JoinHandle` | ⭐⭐⭐ **首选** |
| **② `parallel:` 块** | 见下 | 结构化并发；作用域结束 auto-join | 新块语法；实现需收集 join 列表 | ⭐⭐⭐ **首选（结构化）** |
| **③ `par for`** | `par for x in xs: f(x)` | 数据并行直观 | 循环变量/结果收集需定义 | ⭐⭐ **MVP 含** |
| **④ `go f(x)`** | `go f(x)` | 极短 | 无 join；易泄漏；Go 语义误导 | ⭐ 仅 fire-and-forget 别名 |
| **⑤ `await all([...])`** | async 专用 | 并发等待多个 Task | 仅 async 层；不解决 CPU 并行 | ⭐⭐ **async 层首选** |
| **⑥ `pool.map(f, xs)`** | 库调用 | 熟悉 | 非语法糖；依赖 ThreadPool | ⭐⭐ 标准库提供 |

### 5.2 推荐首选：**`spawn` + `parallel` 块 + `par for`**

**理由：** 贴合 Magic 缩进语法；`parallel` 提供 **structured concurrency**（作用域 join，防线程泄漏）；`spawn` 覆盖一般情况；`par for` 覆盖数据并行 MVP。

#### 示例 1：`spawn`（一般并行）

```magic
def heavy(n: int) -> int:
    # ... CPU work ...
    return n * n

def main() -> int:
    t1: JoinHandle[int] = spawn heavy(10)
    t2: JoinHandle[int] = spawn heavy(20)
    a: int = t1.join()
    b: int = t2.join()
    return a + b
```

**脱糖：**

```magic
# spawn heavy(10)  →
#   __spawn_fn(__thunk_heavy_10, captures...)
# 其中 __thunk 为编译器生成的 fn() -> int 包装
```

#### 示例 2：`parallel` 块（结构化并发）

```magic
def main() -> int:
    parallel:
        t1: JoinHandle[int] = spawn heavy(10)
        t2: JoinHandle[int] = spawn heavy(20)
        a: int = t1.join()
        b: int = t2.join()
    # 块结束：编译器插入 __parallel_scope_exit，join 尚未 join 的 handle（若有）
    return a + b
```

**脱糖：** 块入口 `__parallel_enter()`；块内记录 spawn 列表；块出口 **逆序 join 所有未 join 的 JoinHandle**（或编译期要求显式 join，MVP 严格模式）。

#### 示例 3：`par for`（数据并行 MVP）

```magic
def square(x: int) -> int:
    return x * x

def main() -> int:
    xs: list[int] = range(0, 100)
    ys: list[int] = []
    par for x in xs:
        y: int = square(x)
        append(ys, y)   # MVP：内部 mutex 保护 ys；P1：预分配 + 索引写入
    return len(ys)
```

**脱糖（MVP）：**

```magic
pool: ThreadPool = __default_pool()
for x in xs:
    pool.submit(__lambda_square_x, x)   # 编译器生成 thunk
pool.wait_all()
# 或：分块 par for → 固定 4 线程各处理 xs 的一段
```

#### 示例 4：async 层 `await all`

```magic
async def main() -> int:
    results: list[str] = await all([fetch("a"), fetch("b"), fetch("c")])
    return len(results)
```

**脱糖：** `gather(tasks...)` 注册到 event loop，全部 Ready 后返回 list。

### 5.3 最小可行语法子集（MVP）

| 包含 | 不包含（后续） |
|------|----------------|
| `spawn expr` → `JoinHandle` | `go` 无 join 糖 |
| `handle.join()` | `parallel` 块 auto-join（可先文档要求手动 join） |
| `par for x in xs:`（Copy 元素 + 线程池） | work-stealing |
| `Channel[T]` + `send/recv` | 无界 lock-free channel |
| `Mutex[T]` | `RwLock` |
| `await` / `async def`（Phase B 最小） | 完整 IOCP/epoll 整合 |
| `await all([...])` | `async with` |

### 5.4 语法实现要点

| 关键字 | lexer | parser | 说明 |
|--------|-------|--------|------|
| `spawn` | 前缀语句 / 表达式 | `SpawnStmt` 或 `SpawnExpr` | 可设计为表达式：`spawn f(x)` 作 RHS |
| `parallel` | 块前缀 | `ParallelBlock(body)` | 类似 `try:` 新语句 |
| `par` | 修饰 `for` | `ParFor` | `par` + `for` 两 token |
| `async` / `await` | 见 §B | 见 §B | |

---

## 6. 分阶段实施计划

### 6.1 依赖分层（总览）

```mermaid
flowchart LR
    A[A 函数指针] --> C0[C 线程+channel]
    A --> B[B async/await]
    C0 --> D[D 语法糖 MVP]
    C0 --> C1[C Arc/Send]
    B --> R[整合 runtime]
    C1 --> R
    D --> R
```

### 6.2 分阶段详情

| 阶段 | 内容 | 依赖 | 涉及文件 | 验证 | 工作量 | 优先级 |
|------|------|------|----------|------|--------|--------|
| **C-A1** | 函数类型 + 取址 + 间接 call + 高阶参数 | — | `types.py`, `lexer.py`, `tokens.py`, `parser.py`, `ast_nodes.py`, `typechecker.py`, `codegen.py`, `ownership.py`, `tests/test_fn_ptr.py` | JIT + AOT 回调 POC | 8–12d | **P0** |
| **C-C0** | `magic_thread.c` + `magic_sync.c` + `magic_channel.c`；`Thread`/`Mutex`/`Channel` stdlib | C-A1（线程 entry 为 fn 指针） | `csrc/*.c`, `runtime.py`, `builtins.py`, `build.py`, `jit_runner.py`, `stdlib/thread.magic`, `stdlib/sync.magic`, `stdlib/channel.magic`, `tests/test_thread.py` | 双线程 channel 传递 int/str | 10–14d | **P0** |
| **C-D1** | `spawn` + `JoinHandle.join`；`par for` 脱糖（线程池） | C-C0, C-A1 | `parser`, `codegen`, `stdlib/thread.magic`, `tests/test_spawn.py`, `tests/test_par_for.py` | CPU 并行求和 | 5–8d | **P0** |
| **C-C1** | `Arc[T]` 原子 RC + `Send` 检查 + 跨线程 move 规则 | C-C0 | `types.py`, `runtime.py`, `ownership.py`, `typechecker.py`, `tests/test_arc_send.py` | Arc 跨线程 + TSAN 可选 | 8–12d | **P1** |
| **C-D2** | `parallel:` 块 structured join | C-D1 | `parser`, `codegen`, `ownership.py` | 泄漏检测测试 | 3–5d | **P1** |
| **C-B1** | `async/await` 状态机 pass + 最小 `Task` + 单线程 loop | C-A1 | `parser`, `ast`, `async_transform.py`(新), `codegen.py`, `stdlib/asyncio.magic`, `tests/test_async.py` | 两 async 交替 await | 18–25d | **P1** |
| **C-B2** | `await all` / `gather`；`sleep_ms_async` | C-B1 | `stdlib/asyncio.magic`, `csrc/magic_poll.c`(可选) | 并发 timer 测试 | 5–10d | **P1** |
| **C-R1** | 线程池 executor + `run_in_executor`；blocking→async 桥 | C-B1, C-C1 | `stdlib/asyncio.magic`, `stdlib/thread.magic` | HTTP 阻塞 offload | 8–12d | **P2** |
| **C-B3** | 非阻塞 TCP + poll/WSAPoll 接入循环 | C-B2, socket stdlib | `csrc/magic_poll.c`, `csrc/magic_socket.c`, `stdlib/socket.magic` | 并发回环回显、超时、连接拒绝 | 12–18d | **P2** |
| **C-P2** | work-stealing pool；闭包捕获；`RwLock` | 上述 | 多文件 | benchmark | 15+d | **P2** |

### 6.3 每阶段任务拆解（P0 示例：C-A1）

1. **类型：** `FnType` 解析 `fn(int, ref str) -> bool`  
2. **Parser：** postfix `fp(args)`；函数名值上下文  
3. **Typecheck：** 实参 borrow/move 与 fn 签名匹配  
4. **Codegen：** `@fn` 常量 + `invoke`  
5. **Ownership：** fn Copy  
6. **测试：** `test_fn_ptr.py` + qsort comparator AOT  

### 6.4 与 stdlib_plan Phase 对齐

| stdlib_plan | 本计划 |
|-------------|--------|
| Phase 0.8 函数指针 | **C-A1** |
| Phase 0.7 协程 | **C-B1**（拆分更细） |
| Phase 4 asyncio | **C-B2 + C-B3 + C-R1** |
| §1.4 线程/atomic | **C-C0 + C-C1** |

---

## 7. 优先级 / 工作量 / 风险 / 开放问题

### 7.1 优先级汇总

| 优先级 | 交付物 |
|--------|--------|
| **P0** | 函数指针；OS 线程 + mutex + channel；`spawn` + `par for` MVP |
| **P1** | `Arc`/`Send`；`parallel` 块；`async/await` + 单线程 loop + `await all` |
| **P2** | reactor + 非阻塞 I/O；work-stealing；闭包；完整 Python asyncio 对齐 |

### 7.2 粗粒度工作量（1 人日 ≈ 1d）

| 里程碑 | 累计估计 |
|--------|----------|
| P0 MVP（A + 线程 + spawn/par for） | **23–34d** |
| + P1（Arc/Send + async 最小 + parallel 块） | **+34–52d** |
| + P2（完整 runtime + I/O） | **+35–50d** |

### 7.3 风险矩阵

| 风险 | 影响 | 缓解 |
|------|------|------|
| async + ownership + try/finally | 高 | MVP 限制 await 位置；分阶段放开 |
| llvmlite 无 coro | 中 | 已选状态机路线 |
| Windows pthread / 静态链接 | 中 | CI 双平台；条件链接 |
| `Rc` vs `Arc` 用户混淆 | 中 | 编译期禁止 Rc 跨线程 |
| `par for` 结果 race | 中 | MVP 要求 Copy 结果或 mutex 聚合 |
| JIT 多线程 | 低 | 测试覆盖 spawn in JIT |

### 7.4 开放问题

1. **`JoinHandle[T]` 是否泛型 class？** 建议 `class JoinHandle[T]`，`join() -> T` move 结果。  
2. **`spawn` 是否允许 async 函数？** P1 前禁止；之后 `spawn_async` 单独语法。  
3. **`parallel` 块内异常传播？** 首个失败 cancel 其他 join（P1 设计）。  
4. **Channel 有界默认容量？** 建议默认 64，可构造参数。  
5. **是否引入 `unsafe` 块绕过 Send？** MVP 否；P2 可选用于 C 互操作。  
6. **AOT 默认 `-static` 是否改为并发友好动态链接？** 建议 build flag，文档说明。  

---

## 8. 最快可落地 MVP 与重投入项

### 8.1 最快可落地 MVP 子集（建议 4–6 周）

1. **函数指针**：`fn(T)->R`、取址、间接调用、 comparator 传 C  
2. **`magic_thread.c`**：`spawn/join` + **`Channel[int]`** + **`Mutex`**  
3. **语法糖**：`spawn f(x)` + `join()`；`par for i in range(...):`（Copy 累加/写预分配数组）  
4. **测试**：`tests/test_fn_ptr.py`, `tests/test_thread.py`, `tests/test_spawn.py`  
5. **文档**：[`types.md`](./types.md) 增补 fn/Arc（实施时同步，非本文件范围）  

**暂不包含：** `async/await`、`Arc`、非阻塞 I/O、work-stealing、`parallel` 块 auto-join。

### 8.2 重投入项清单

| 项 | 原因 |
|----|------|
| 完整 **async 状态机** + suspend 点 ownership | 与 try/drop 全交互 |
| **非阻塞 I/O**（epoll/IOCP）整合 event loop | 平台 C 层 + 生命周期 |
| **Work-stealing** 线程池 | 调度器复杂度 |
| **闭包**（捕获环境） | 堆分配 + fn 环境 struct + Send 推断 |
| **方法 fn 指针** / vtable | 面向对象与 fn 交织 |
| **Generator `yield`**（非 async） | 另一套状态机 |
| **完整 Python asyncio API 对齐** | 表面积过大 |

---

## 9. 推荐实现路线一句话结论

| 块 | 推荐路线 |
|----|----------|
| **A 函数指针** | `FnType` + 函数名取址 + LLVM `invoke` 间接调用；MVP 无捕获顶层函数；Copy 语义 |
| **B async/await** | 编译期 **async→状态机** + `Task`/`Poll`；单线程 `EventLoop`；**不用** LLVM coro intrinsics |
| **C 多线程** | **pthread/Win32** C 绑定 + **channel 消息传递** 为主；**Arc** 原子 RC + 简化 **Send/Sync** 检查 |

---

## 10. 附录：推荐并行语法完整示例

```magic
import thread
import sync

def compute(ref mut ch: sync__Channel[int], n: int) -> int:
    v: int = n * n
    ch.send(v)
    return 0

def main() -> int:
    ch: sync__Channel[int] = sync__Channel[int].new(8)
    parallel:
        h0: thread__JoinHandle[int] = spawn compute(ch, 10)
        h1: thread__JoinHandle[int] = spawn compute(ch, 20)
        a: int = ch.recv()
        b: int = ch.recv()
        _: int = h0.join()
        _: int = h1.join()
    return a + b
```

```magic
# 数据并行
def main() -> int:
    xs: list[int] = range(0, 1000)
    total: int = 0
    par for x in xs:
        total = total + x * x    # MVP：编译器脱糖为分块局部和再归约
    return total
```

```magic
# async 层（P1 后）
async def main() -> int:
    xs: list[str] = await all([fetch("a"), fetch("b")])
    return len(xs)
```

---

*本计划为规划文档；实施时以 P0 MVP 为闸门，每阶段结束运行 `python -m pytest tests/ -q` 全量回归。*
