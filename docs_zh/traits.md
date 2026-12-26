[English](../docs/traits.md) | **简体中文**

# Magic Trait 与多态

> 设计契约：**2026-07-24**（访谈 R4）  
> 另见：[`language_spec.md`](language_spec.md) §3.2、[`roadmap.md`](roadmap.md) Gen2、[`ownership_design.md`](ownership_design.md)

Magic 采用**类 Rust 的 trait 系统**：默认静态分发，显式 **`dyn Trait`** 运行时 vtable，以及 `T: Send` 等泛型约束。trait、`impl`、约束、关联类型与 `dyn Trait` 均**已实现**（RFC 001–003）；class 继承与之并存。

---

## 1. 设计摘要

| 方面 | 决策 |
|------|------|
| 模型 | **Rust 式 trait**（非纯 Java 式 interface） |
| 默认分发 | **静态**（单态化） |
| 运行时多态 | **`dyn Trait`** + vtable |
| 泛型约束 | `fn foo[T: Display + Send](x: T) -> int` |
| **Send / Sync** | **自动 trait** + **`unsafe impl`** 覆盖 |
| 时间线 | **Gen2 MVP 已交付**（2026-07）：用户 `enum`/`match`、`trait`/`impl` 静态分发、约束、关联类型、`dyn Trait` vtable、`unsafe impl Send` |

---

## 2. 当前状态

### 2.1 Class 继承

用户类型使用**单继承**与 `super`：

```magic
class Animal:
    def speak(self) -> int:
        return 0

class Dog(Animal):
    def speak(self) -> int:
        return 1
```

`isinstance` 与基于 class 的 `except` 可用。class 与 trait 并存，如何选择见 §4。

### 2.2 Send 检查

跨线程 API 执行 **Send** 规则（见 [`concurrency_plan.md`](concurrency_plan.md)）：

- `Arc[T]` 与 channel `send(T)` 要求 `T: Send`。
- 跨线程禁止 `Rc[T]`。

Send 按结构推导（所有字段 Send 则该 class Send），可用 `!Send` 字段标记退出，或用 `unsafe impl Send for T` 覆盖——见 RFC 003。

### 2.3 函数指针 vs trait 对象

`fn(T) -> R` 值可以是普通函数，也可以是带引用计数环境的闭包。复制函数值时共享环境；函数值不满足标量记录的 `Copy` 约束。函数值尚未与 `impl Fn(T) -> R` 统一。

### 2.4 Gen2 MVP 状态（2026-07）

| 特性 | 状态 |
|------|------|
| `trait` / `impl` | ✅ 静态分发、约束、blanket impl 重叠检查、关联类型（`trait_lower.py`） |
| `dyn Trait` | ✅ 已实现 — vtable 降级见 [`magic/dyn_lower.py`](../magic/dyn_lower.py)；测试见 `tests/test_gen2.py::test_dyn_trait_dispatch` 与 `tests/test_rfc002_traits.py` |
| `unsafe impl Send` | ✅ typechecker 中的 MVP 标记 |
| 自动 Send/Sync | ⚠️ 结构化规则 + `!Send` 字段标记（见 §2.2） |
| 运算符重载 trait | ✅ 已实现，覆盖 `Add` `Sub` `Mul` `Div` `Neg` `Ord` `Index` — 见 §3.5 |

---

## 3. 参考

### 3.1 Trait 定义与 impl

无函数体的 trait 方法用 `pass` 占位：

```magic
trait HasValue:
    def value(ref self) -> int:
        pass

class Cell:
    n: int
    def __init__(self) -> None:
        self.n = 5

impl HasValue for Cell:
    def value(ref self) -> int:
        return self.n
```

静态分发通过**带约束的类型参数**发生，调用被单态化为 `Cell::value`：

```magic
def read[T: HasValue](x: T) -> int:
    return x.value()
```

`impl` 中的方法**不会**成为该 class 的固有方法：直接对 `Cell` 写 `c.value()` 会报 `undefined method: Cell.value`。请通过约束或 `dyn` 访问。

### 3.2 动态分发（已实现）

`dyn Trait` 由 [`magic/dyn_lower.py`](../magic/dyn_lower.py) 降级为 vtable。把具体值传给 `dyn` 参数即可，分发在运行时完成：

```magic
def show(g: dyn HasValue) -> int:
    return g.value()

def main() -> int:
    c: Cell = Cell()
    return show(c)
```

一致性（coherence）与 blanket impl 重叠在编译期检查（RFC 002）。**Object safety** 尚未作为独立规则集强制执行：按值 `Self` 方法与 trait 对象上的泛型方法属于未测试区域。

### 3.3 泛型约束

```magic
def send_value[T: Send](x: T) -> int:
    return 0
```

多约束写作 `[T: Display + Send]`。关联类型在标注中投影为 `Trait.Item`、`T.Item` 或 `Self.Item`；无约束或有歧义的投影会被拒绝。

### 3.4 Send 与 Sync

| Trait | 含义 | 推导 |
|-------|------|------|
| **Send** | 可 **move** 到另一线程 | Copy 类型自动；结构体所有字段 Send 则 Send |
| **Sync** | 可通过 `Arc`/ref **跨线程共享** | 自动规则 + `Mutex[T]` 包装 |

**覆盖：**

```magic
unsafe impl Send for MyType:
    pass
```

编译器无法证明安全时使用（FFI 句柄、自定义原子）。`unsafe fn` 与 `unsafe:` 块均已实现（见 [`language_spec.md`](language_spec.md) §4）。

### 3.5 运算符重载

每个可重载运算符对应一个内建 trait 与一个方法名。为你的 class 实现该 trait，类型检查阶段就会把运算符改写为对应的方法调用：

| Trait | 运算符 | 方法 |
|-------|--------|------|
| `Add` | `+` | `add` |
| `Sub` | `-` | `sub` |
| `Mul` | `*` | `mul` |
| `Div` | `/` | `div` |
| `Neg` | 一元 `-` | `neg` |
| `Ord` | `==` `!=` `<` `<=` `>` `>=` | `cmp` |
| `Index` | `x[i]` | `index` |

```magic
class Vec:
    x: int
    def __init__(self) -> None:
        self.x = 21

impl Add for Vec:
    def add(ref self, ref other: Vec) -> int:
        return self.x + other.x

def main() -> int:
    a: Vec = Vec()
    b: Vec = Vec()
    return a + b          # 42
```

六个比较运算符全部走 `Ord::cmp`，因此写 `impl Eq` 不会让 `==` 生效。`%`、`**` 与位运算、移位没有对应 trait；左操作数的 class 必须能静态确定：

```text
operator == is not defined for `Vec`; add `impl Ord for Vec` with a `cmp` method
operator + needs a known class on the left to look up `impl Add`
```

### 3.6 集成点

| 子系统 | Trait 角色 |
|--------|------------|
| **spawn / channel** | 传递值须 `T: Send` |
| **HashMap K/V** | 支持所有内建哈希与相等类型；自定义 `Hash + Eq` 尚在规划中。见 [`limitations.md`](limitations.md) §9 |
| **迭代器** | `trait Iterator` 用于 collections stdlib 重构 |
| **错误** | `trait Error` + `From` 用于 `Result` 转换 — 见 [`errors.md`](errors.md) |

---

### 3.7 Copy 与 Drop

数值标量和 `bool` 默认是 `Copy`。没有基类和析构方法的非泛型类，在字段全部为自有标量时可用 `#[derive(Copy)]`。按值传参或绑定时会复制实例内容，因此修改新实例不会改变原实例。泛型函数可以使用内建的 `T: Copy` 约束：

```magic
#[derive(Copy)]
class Point:
    x: int

    def __init__(self, x: int) -> None:
        self.x = x

def duplicate[T: Copy](value: T) -> T:
    return value
```

类、集合和资源句柄默认仍为仿射值：所有权可以转移，仍持有的值在退出作用域时自动释放。具体、非泛型类可以通过内建的 `Drop` trait 自定义析构：

```magic
class Ticket:
    id: int

    def __init__(self, id: int) -> None:
        self.id = id

impl Drop for Ticket:
    def drop(mut self) -> None:
        print(self.id)
```

钩子由编译器在最终释放时调用一次，不能手动调用。移动值只会转移析构责任。先执行实际类型的钩子、再执行基类钩子，然后按布局顺序释放自有字段（同一类中按声明顺序）。列表按索引从小到大释放元素。`Drop` 值可以移入列表字面量或通过 `append` 入列表，但暂不能用下标移出或替换。析构中未捕获的异常不会打断清理或覆盖正在展开的异常；请在钩子内处理清理错误。

`Rc` 和 `Arc` 在释放最后一个强引用时才调用析构。强引用环不会被回收，不能指望 `Drop` 自动破环。`Drop` 与 `Copy`、`#[derive(Copy)]` 互斥，只用作析构钩子，不能作为泛型约束或 `dyn` 接口。通用 `impl Copy` 和复合记录字段的 `Copy` 仍未实现。`magic lint` 会对已绑定但从未被观察的可识别拥有资源发出 `value-never-consumed` 告警；它不检查每条控制流路径。

## 4. 从 Class 迁移

Class 仍用于**拥有数据 + 方法**。Trait 增加**共享行为**而无需继承菱形：

| 模式 | class 方案 | trait 方案 |
|------|-----------|------------|
| 接口式 API | 抽象基类 | `trait` + `impl for` |
| 运行时插件 | `fn` 指针或 class | `dyn Trait` |
| 泛型算法 | 单态化 class 方法 | `T: Trait` 约束 |

现有 class 代码**不必**迁移；trait 是增补而非替换 class。

---

## 5. 开放项

| 主题 | 状态 |
|------|------|
| `%`、`**`、位运算与移位的运算符重载 | 没有对应 trait |
| `dyn` 的 object-safety 规则集 | 未独立强制 |
| `dyn Trait` 持有 `ref`/`mut` 借用 | 未测试，按仅 `'static` + Arc 对待 |
| `fn` 与 `Fn` trait 统一 | 待定 |
| 迭代器 trait 设计 | collections 重构前定 |
| 首批可派生 stdlib trait（`Clone`、`Debug`） | 取决于通用 derive 支持；RFC 007 模板不能定义新的 derive |

---

## 相关文档

| 文档 | 内容 |
|------|------|
| [`language_spec.md`](language_spec.md) | 类型系统设计目标 |
| [`roadmap.md`](roadmap.md) | Gen2 G2-2、G2-5 |
| [`types.md`](types.md) | 当前类型清单 |
| [`ownership_design.md`](ownership_design.md) | Move/借用 + Arc |
| [`concurrency_plan.md`](concurrency_plan.md) | 当前 Send 检查 |
| [`limitations.md`](limitations.md) | 经实测的已知限制 |
