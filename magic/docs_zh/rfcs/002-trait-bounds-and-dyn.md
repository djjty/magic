[English](../../docs/rfcs/002-trait-bounds-and-dyn.md) | **简体中文**

# RFC 002：Trait 约束与动态分发

- **状态：** Draft
- **作者：** Magic 设计团队
- **日期：** 2026-07-24

## 摘要

本 RFC 规定 **泛型 trait 约束**（`T: Send + Hash`）、通过 impl 合并实现的 **静态分发**、带 vtable 的 **`dyn Trait` 动态分发**、**对象安全**规则，以及 **`fn` 指针** 与 **`Fn` trait** 的关系。它建立在 Gen2 MVP（`trait_lower.py`、`dyn_lower.py`）之上，并与 [`docs/traits.md`](../traits.md) 一致。

## 动机

Magic 0.2.0 仅使用类继承。Gen2 引入 Rust 式 trait：

- **静态分发 MVP** 将 `impl Trait for Type` 方法合并进类（`magic/trait_lower.py`）。
- **动态分发 MVP** 注入带 vtable 字段的合成类 `__dyn_Trait`（`magic/dyn_lower.py`），当前限于 **单方法 trait**。

Magic 1.0 需要：

1. 受 trait 约束的泛型函数（`fn foo[T: Display + Send](x: T)`）。
2. 足以支撑 stdlib 的简化一致性（coherence）规则。
3. 生产可用的多方法 `dyn Trait` vtable。
4. 函数指针与 trait 对象的清晰边界。

## 详细设计

### 语法（BNF 草案）

```
trait_decl     ::= "trait" NAME [ type_params ] ":" NEWLINE INDENT method+ DEDENT
impl_decl      ::= "impl" trait_ref "for" type_expr ":" NEWLINE INDENT method+ DEDENT
bound_list     ::= bound ( "+" bound )*
dyn_type       ::= "dyn" NAME [ type_args ]
```

示例：

```magic
trait Hash:
    def hash(ref self) -> uint64

def cache_key[T: Hash + Send](x: T) -> uint64:
    return x.hash()

def print_dyn(x: dyn Display) -> None:
    s: str = x.fmt()
    print(s)
```

### 静态分发

**降级（已有）：** `trait_lower.py` 将 impl 方法合并到目标类；同名方法由 impl 覆盖。

**单态化：** 在 `T` 已知处，`fn foo[T: Trait](x: T)` 按具体 `T` 复制并 **直接调用** 合并后的方法 — 无 vtable。

| 上下文 | 机制 |
|--------|------|
| 具体类型已知 | 直接调用 |
| 泛型 `T: Trait` | 单态化后直接调用 |
| `dyn Trait` 值 | Vtable 间接调用 |

### 泛型 trait 约束

| 规则 | 说明 |
|------|------|
| **满足约束** | 单态化点须存在每个 bound 的 `impl Trait for U`。 |
| **多约束** | `T: A + B` 须同时有 A、B 的 impl。 |
| **标记 trait** | 空 trait 体（`Send`、`Sync`）— 无 vtable 项。 |
| **关联类型** | **延后** — MVP 用 trait 泛型参数代替。 |

### `dyn Trait` 与对象安全

**表示（扩展 `dyn_lower.py`）：**

```
struct DynDisplay {
    void* data;
    DisplayVtable* vt;
}
struct DisplayVtable {
    void (*drop)(void* data);
    str (*fmt)(void* data);
    // 方法顺序 = trait 定义顺序
}
```

**对象安全（MVP）：**

| 允许 | 禁止 |
|------|------|
| `ref self` 方法 | 按值的 `mut self` |
| 返回 Copy 或 `str` | Trait 上的泛型方法 |
| 无按值 `Self` 参数 | 短于 `'static` 的生命周期 |

**多方法 vtable：** 扩展 `_trait_method` 中 `len == 1` 限制，按 trait 方法顺序发射函数指针。

### `fn` 指针 vs `Fn` trait

| 特性 | `fn(T) -> R` | `Fn` trait |
|------|--------------|------------|
| 捕获 | 仅 **非捕获**（当前） | 闭包环境（未来） |
| 分发 | 直接/间接调用 | 静态或 vtable |
| Copy | 是 | 闭包环境可能非 Copy |

**MVP 决策：** **不统一类型**。函数指针用于 C 回调与线程入口；`Fn` trait 在闭包落地后用于高阶泛型。无自动 `fn -> dyn Fn` 强制转换。

### 一致性规则（简化）

1. **本地 crate 规则：** `impl Trait for Type` 要求 Trait 或 Type 在当前编译单元（或 prelude）定义。
2. **禁止重叠 impl：** 同 trait 同类型两个 impl → 编译错误。
3. **Blanket impl：** 延后。
4. **Stdlib 例外：** 编译器可提供 `#[builtin]` 内置 impl（如数值的 `Send`）。

### 代码生成概要

1. **静态：** 合并方法，直接 `@Type_method` 调用。
2. **动态：** 每 trait 全局 vtable；`drop` shim；`load vtable[i]; indirect call`。
3. **泛型约束：** 单态化点仅编译期验证 impl，无 vtable。

## 备选方案

| 方案 | 未采纳原因 |
|------|------------|
| 纯 Java 式 interface | 默认非静态分发；vtable 过重 |
| 用继承替代 trait | 已在 [`traits.md`](../traits.md) 中否决 |
| 永久单方法 dyn | 不足以支撑 `Read`/`Write` 类 trait |
| MVP 关联类型 | 实现成本高；泛型足够 1.0 |

## 迁移 / 兼容性

- 类继承保留；trait 为增量特性。
- 仅用静态 `impl` 的代码继续工作；首次使用 `dyn Trait` 引入 vtable 运行时。

## 测试计划

| 测试 | 验收标准 |
|------|----------|
| `tests/test_gen2.py` | 静态 trait impl 通过 |
| `tests/test_trait_bounds.py`（新） | 缺失 impl 时拒绝 `T: Send + Hash` |
| `tests/test_dyn_multi.py`（新） | 双方法 vtable 顺序稳定 |
| `tests/test_object_safety.py`（新） | 非法 trait 对象签名被拒绝 |

- **状态：** 已实现

## 状态清单（2026-07-24）

- [x] 泛型约束 `[T: Send + Hash]`（parser/typechecker）
- [x] 多方法 `dyn` vtable 字段（`vt_*`）
- [x] 按值 `self` 的对象安全拒绝
- [x] 一致性/孤儿规则与关联类型（`magic/trait_check.py`）
- [x] Blanket impl 重叠检测（`impl[T] Trait for T` 与具体 / 其他 blanket）
- [x] Blanket impl 运行时 lowering（按程序中使用的具体类型单态化；遵守约束）
- [x] 关联类型路径（`Trait.Item`、`T.Item`、`Self.Item`）

## 开放问题

1. **Vtable 指针身份** — 每 trait 全局 vs 每 impl 一份？
2. **`dyn Trait` + 泛型** — MVP 仅 `dyn Display`；`dyn Trait<T>` 与关联类型延后。
3. **Trait 对象大小** — 瘦指针 + vtable vs fat pointer？
4. **mago 包边界下的一致性规则** — 模块拆分后的 crate 边界？

## 参考文献

- [`docs/traits.md`](../traits.md)
- [`magic/trait_lower.py`](../../magic/trait_lower.py)
- [`magic/dyn_lower.py`](../../magic/dyn_lower.py)
- [`docs/concurrency_plan.md`](../concurrency_plan.md) Block A
- [`docs/roadmap.md`](../roadmap.md) Gen2
