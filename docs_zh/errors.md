[English](../docs/errors.md) | **简体中文**

# Magic 错误处理

> 设计契约：**2026-07-24**（访谈 R3）  
> 另见：[`language_spec.md`](language_spec.md) §5、[`roadmap.md`](roadmap.md) Gen1、[`guide.md`](guide.md) §9

Magic 采用**双轨**错误模型：类 Rust 的 **`Result` / `Option` / `?`** 用于库 API，类 Python 的 **`try` / `except` / `raise`** 用于 I/O、脚本与迁移。两轨在 1.0 目标下**长期共存**。

---

## 1. 设计摘要

| 机制 | 角色 | 代际 |
|------|------|------|
| **`Option[T]`** | 可选值（`Some` / `None`） | Gen1 — **规划** |
| **`Result[T, E]`** | 可恢复错误即值 | Gen1 — **规划** |
| **`?` 运算符** | 传播 `Result` 错误 | Gen1 — **规划** |
| **`try` / `except` / `finally`** | 异常控制流 | **当前（0.2.0）** |
| **`raise`** | 不可恢复 / 致命错误（精确划分待定） | **当前（0.2.0）** |
| **`errors` 模块** | 显式 `ResultInt` / `ResultStr` 结构体 | **当前（0.2.0）** |

**关键决策：**

- `Option[T]` 为**独立 enum**，非 `Result[T, void]` 别名。
- 按 class 的 **`except SomeError:`** 与 `Result` **双轨保留**。
- **`async def` 内 `?`** 与同步 **`?` 语义完全一致**（无需额外 `await` 包装）。
- **`raise` 跨线程**：**禁止** — 异常不跨线程传播；跨线程错误用 `Result` + `Channel` 传递。

---

## 2. 当前（0.2.0）

### 2.1 try / except / finally

```magic
def safe_div(a: int, b: int) -> int:
    try:
        return a / b
    except:
        return -1
```

带类型的 `except` 匹配异常 **class**（含用户定义）：

```magic
class ValueError:
    code: int

def main() -> int:
    try:
        raise ValueError(7)
    except ValueError:
        return 1
    return 0
```

可运行示例见 [`guide.md`](guide.md) §9。

### 2.2 `errors` 模块（enum 前的值风格）

在语言级 `Result[T, E]` 之前，标准库提供具体结果结构体：

```magic
import errors

def main() -> int:
    ok: errors.ResultInt = errors.ok_int(42)
    if ok.ok:
        return ok.value
    return 0
```

这是当前的**非异常路径**。1.0 时库代码应迁移到 `Result[T, E]` + `?`，`errors` 可能保留以兼容。

### 2.3 当前 async 与错误

- **`try` 内 `await`** 在 0.2.0 **禁止**（所有权 / 状态机限制）。
- 尚无 `?` 运算符。

---

## 3. 规划（1.0 — Gen1）

### 3.1 Option 与 Result

```magic
enum Option[T]:
    Some(T)
    None

enum Result[T, E]:
    Ok(T)
    Err(E)
```

独立 `Option` 与 `Result` enum；模式匹配依赖规划的 `match`（Gen2），或 interim 的 `if` / `isinstance` 风格检查。

### 3.2 `?` 运算符

```magic
def read_config(ref path: str) -> Result[Config, IOError]:
    text: str = read_file(path)?          # 传播 Err
    return Ok(parse(text))
```

在 `async def` 中，`?` 传播时**不**包装为 `await` — 编译器在 async 状态机内与同步代码同样 lowering。

### 3.3 何时用哪条轨道

| 场景 | 推荐 |
|------|------|
| 库公开 API | `Result[T, E]` + `?` |
| 脚本、快速原型 | `try` / `except` |
| I/O 边界（迁移期） | 均可；新代码优先 `Result` |
| 不可恢复 bug | `raise`（类 panic；策略待定） |
| 基于 class 的领域错误 | **`except MyError:` 仍支持** |

---

## 4. 与其他特性的关系

| 特性 | 交互 |
|------|------|
| **所有权** | `Result`/`Option` 变体遵循 move 规则；`?` 早退须正确 drop 局部变量 |
| **Async** | `?` 与 sync 相同；完整 async stdlib 依赖 executor（C-R1） — 见 [`concurrency_plan.md`](concurrency_plan.md) |
| **Trait（Gen2）** | `Error` trait + `From` 可能统一错误类型 |
| **FFI** | C 边界可能用 int 错误码或 opaque handle — 见 [`ffi.md`](ffi.md) |

---

## 5. 跨线程错误（2026-07-24 定稿）

**决策：** `raise` **不得**跨线程边界传播（含 `spawn` 工作线程与 executor 任务）。子线程未捕获异常视为该线程致命错误，**不会**在父线程变为可捕获异常。

**推荐模式：** 工作函数返回 `Result[T, E]`，经 `Channel` 传递：

```magic
def worker(ch: Channel[Result[int, str]]) -> void:
    r: Result[int, str] = compute()
    ch.send(r)

def main() -> int:
    ch: Channel[Result[int, str]] = Channel[Result[int, str]]()
    spawn worker(ch)
    r: Result[int, str] = ch.recv()
    if r.tag == 0:
        return r.value
    return 1
```

双轨模型不变：单线程用 `try`/`except`；并发错误传递用 `Result` + channel。

## 6. 开放项（按计划延后）

| 主题 | 状态 |
|------|------|
| panic 与可恢复 `raise` 划分 | 实现时再定 |
| `errors` 模块弃用时间线 | `Result[T,E]` 落地后定 |

---

## 相关文档

| 文档 | 内容 |
|------|------|
| [`language_spec.md`](language_spec.md) | 完整语言设计目标 |
| [`roadmap.md`](roadmap.md) | Gen1 里程碑 G1-3、G1-4 |
| [`guide.md`](guide.md) | 当前 try/except 用法 |
| [`traits.md`](traits.md) | 未来 `Error` trait 约束 |
| [`concurrency_plan.md`](concurrency_plan.md) | Async executor（C-R1）与 gather 语义 |
