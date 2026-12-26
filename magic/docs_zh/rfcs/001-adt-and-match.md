[English](../../docs/rfcs/001-adt-and-match.md) | **简体中文**

# RFC 001：代数数据类型与 `match`

- **状态：** 已实现
- **作者：** Magic 设计团队
- **日期：** 2026-07-24

## 摘要

本 RFC 规定带 **payload 的 enum**（代数数据类型）、**标记联合内存布局**、**drop/move 语义**，以及带 **编译期穷尽性检查** 的 **`match` 解构**。它定义从当前 Gen2 MVP（通过 `enum_lower.py` 将 enum 降级为 `int` 标签）到原生 ADT 代码生成的迁移路径，以及引导期 `Option`/`Result`（见 `magic/adt.py`）与用户 enum 的 **统一路线图**。

## 动机

Magic 现已支持 `enum` / `match` 表面语法，但编译器在类型检查前将 enum 降为整型常量、将 `match` 降为 `if/elif` 链（`magic/enum_lower.py`）。穷尽性在降级前检查（`magic/enum_check.py`），对无 payload 的 unit enum 正确，但对带字段的 variant 不足。

Gen1 引导期 ADT（`Option[T]`、`Result[T, E]`）在 `magic/adt.py` 中使用 tag 常量，并在类型检查器/代码生成中有专用路径。用户 enum 应收敛到同一表示，使 `match` 能统一解构 payload，并共享 drop 逻辑。

Magic 1.0（Gen2，路线图 G2-1）目标：

1. 带 payload 的 variant，在 variant 边界正确处理 move/drop。
2. 支持通配符、绑定与可选 guard 的 `match`。
3. 非穷尽 `match` 为 **编译错误**（unit enum 已在 MVP 实现）。
4. 对现有测试与 cookbook 提供清晰的 int 降级迁移故事。

## 详细设计

### 语法（BNF 草案）

扩展 [`language_spec.md`](../language_spec.md) §3：

```
enum_decl      ::= "enum" NAME [ type_params ] ":" NEWLINE INDENT variant+ DEDENT
variant        ::= NAME [ "(" field_list ")" ]
field_list     ::= field ( "," field )*
field          ::= NAME ":" type_expr

match_stmt     ::= "match" expr ":" NEWLINE INDENT case+ [ wildcard_case ] DEDENT
case           ::= "case" pattern [ "if" expr ] ":" NEWLINE INDENT stmt+ DEDENT
pattern        ::= enum_pattern | bind_pattern | "_"
enum_pattern   ::= NAME "." NAME [ "(" pattern_list ")" ]
bind_pattern   ::= NAME
pattern_list   ::= pattern ( "," pattern )*
```

示例：

```magic
enum Shape:
    Circle(r: float64)
    Rect(w: float64, h: float64)

def area(s: Shape) -> float64:
    match s:
        case Shape.Circle(r) if r > 0.0:
            return 3.14159 * r * r
        case Shape.Rect(w, h):
            return w * h
        case _:
            return 0.0
```

Unit variant 可省略括号：`enum Color: Red | Green | Blue`（管道语法为待定糖；MVP 沿用缩进名称）。

### 类型规则

| 规则 | 说明 |
|------|------|
| **Enum 类型** | `Shape` 为与 `int` 不同的名义类型。 |
| **Variant 构造** | `Shape.Circle(r)` 返回 `Shape`；字段类型须匹配声明。 |
| **构造时 move** | Move 类型字段 move 进 enum；Copy 字段复制。 |
| **match 中借用** | `ref self` + `match self` 可在模式中绑定 `ref r: float64`（Phase 2）；MVP 仅按值 match。 |
| **穷尽性** | 每个 variant 须出现在 `case` 中，或通配符 `_` 覆盖剩余。 |
| **Guard** | `case Pat if cond:` — `cond` 须为 `bool`；guard 内可使用模式绑定。 |
| **泛型 enum** | 延后；`Option[T]` 在 G2-3 前仍为内置。 |

类型检查器扩展：

1. 将 `match` 主体解析为 enum 或引导期 ADT。
2. 跟踪各 arm 覆盖的 variant 集合；若并集 ≠ 全部 variant 则报错。
3. 将 payload 绑定与 variant 字段类型统一。
4. 拒绝覆盖同一 variant 的重复模式（guard 不相交证明为 Phase 2）。

### 内存布局（标记联合）

所有 enum 值共享 **tagged union** 布局：

```
struct EnumShape {
    i32 tag;           // variant 判别符，每个 enum 内稳定
    union payload {
        struct { float64 r; } circle;
        struct { float64 w; float64 h; } rect;
    } u;
}
```

规则：

| 方面 | 规则 |
|------|------|
| **Tag 宽度** | variant ≤ 2³¹ 时用 `i32`；溢出为编译错误。 |
| **对齐** | union 按最大字段对齐；tag 与 union 起始对齐。 |
| **空 payload** | Unit variant：仅 tag（可选零大小 union 成员）。 |
| **大小** | `sizeof(tag) + max(sizeof(variant payloads))` + 尾部填充。 |
| **Drop** | 按 tag 分支；仅 drop 活跃 payload 字段。 |
| **Move** | 若全为 Copy 或已移出则整体按位 move；否则赋值时逐字段 move。 |
| **Clone** | 非默认；后续由 `Clone` trait 提供。 |

引导期 ADT 对齐：

| 类型 | Tag 常量（`adt.py`） | 统一目标 |
|------|----------------------|----------|
| `Option[T]` | `NONE=0`, `SOME=1` | 与 `enum Option[T]: None \| Some(T)` 同布局 |
| `Result[T,E]` | `OK=0`, `ERR=1` | 与 `enum Result[T,E]: Ok(T) \| Err(E)` 同布局 |

Phase 1 保留独立代码生成路径，但 **布局相同**，以便主版本内二进制兼容迁移。

### `match` 降级（代码生成概要）

**Phase A（当前 MVP）：** `enum_lower.py` → int tag + if/elif；无 payload。

**Phase B（本 RFC）：**

1. 在 int 降级前对高层 `Match` AST **解析/类型检查**。
2. 通过扩展的 `enum_check.py` 检查穷尽性（含通配符与 payload 模式）。
3. **代码生成**对 `tag` 发射 switch（LLVM `switch` 或小 N 时链式比较）：
   - 从 union GEP 提取 payload 字段到局部变量。
   - 在绑定作用域内执行 arm 体。
   - arm 结束时：若绑定未消费 matched 值则 drop subject（按 owned 规则）。
4. **Guard：** tag 匹配后内嵌 `if guard`。

### match 边界的 drop 与 move

| 场景 | 行为 |
|------|------|
| 按值 `match x:` | Move `x` 进入 match；arm 后 drop 未用 payload。 |
| 绑定 `case V(a, b):` | 从 payload move 出 `a`、`b`。 |
| 通配符 `case _:` | Drop 整个值（所有字段）。 |
| 部分 move | 禁止 — arm 须消费或 drop 全部 move 字段。 |

所有权 pass（`ownership.py`）在 match arm 处增加子作用域：每个 arm 为绑定独立 scope。

### 统一路线图：引导期 vs 用户 enum

| 里程碑 | 动作 |
|--------|------|
| **M0（现在）** | `Option`/`Result` 在类型检查器；用户 enum → int 降级 |
| **M1** | 原生 enum 布局；用户 unit enum 停止 int 降级 |
| **M2** | Payload enum；`Some(x)` 内部与 `Option.Some(x)` 同构造器 |
| **M3** | 表面语法统一：prelude 中 `Option`/`Result` 变为 `enum` |
| **M4** | 从类型检查器移除 `adt.py` tag 特例 |

### 从 `enum_lower` int 降级的迁移

1. **特性开关** `--enum=adt|legacy`（稳定后默认 `adt`）。
2. **Legacy 模式**在过渡期保留 `tests/test_gen2.py` 行为。
3. 源码兼容：无 payload 的 unit enum 语法不变；运行时表示从 `int` 变为 tagged union — **次版本**变更并附发布说明。
4. 更新 [`cookbook.md`](../cookbook.md) 中的示例。

## 备选方案

| 方案 | 未采纳原因 |
|------|------------|
| 永久使用 int enum | 无 payload，与 `Option`/`Result` 互操作差，类型安全弱 |
| 所有 payload 堆分配 | 额外分配；不符合系统语言目标 |
| Python 式字符串 enum | 无穷尽性，无 move 语义 |
| 独立 `switch` 语句 | 与 `match` 重复；倾向 Rust 式单一构造 |

## 迁移 / 兼容性

- **0.4.x → 1.0：** Unit enum 运行时表示变更；关闭 `--enum=legacy` 时 lint 提示迁移。
- **`errors` 模块 struct：** 保留至 M3；不阻塞用户 enum ADT。
- **反射：** enum 的 `typeid` 返回稳定 enum 名；variant 元数据待定。

## 测试计划

| 测试 | 验收标准 |
|------|----------|
| `tests/test_gen2.py` | Unit enum + 穷尽 match 仍通过（legacy 或 ADT 模式） |
| `tests/test_enum_payload.py`（新） | 构造/解构 payload；move 字段 |
| `tests/test_enum_drop.py`（新） | Drop 仅作用于活跃 variant 字段 |
| `tests/test_enum_exhaustive.py`（新） | 缺失 variant → 编译错误并列出名称 |
| `tests/test_enum_guard.py`（新） | Guard 为 false 跳过 arm |
| `tests/test_option_result_layout.py`（新） | `Option`/`Result` tag 与 `adt.py` 一致 |
| AOT + JIT | 两后端 tag 值一致 |

## 状态（2026-07-24）

- [x] 标记联合 ADT 布局（`enum_lower` ADT 模式，默认）
- [x] `enum_check` 接入 `compile.py`（硬错误）
- [x] `match` IR 代码生成，含通配符与 guard
- [x] Payload variant 语法与 MethodCall 模式
- [x] 通过 `MAGIC_ENUM_MODE=legacy` 启用 legacy int 模式
- [x] Option/Result tag 常量与 `adt.py` 对齐（M2 布局规则）
- [x] Option/Result 表面语法与标记联合 enum 模型统一（M3；`magic/adt_unify.py`）

## 开放问题

1. **Variant 语法** — 管道 `Red \| Green` 还是仅缩进？
2. **用户泛型 enum** — 延至 G2-3 还是仅单态化？
3. **`ref` 模式** — 1.0 必需还是之后？
4. **带 guard 的穷尽性** — 证明不相交还是强制通配符？
5. **Enum 的 C ABI** — FFI 边界仅用 opaque handle（见 RFC 004）？

## 参考文献

- [`magic/enum_lower.py`](../../magic/enum_lower.py) — 当前 int 降级
- [`magic/enum_check.py`](../../magic/enum_check.py) — 穷尽性 MVP
- [`magic/adt.py`](../../magic/adt.py) — 引导期 Option/Result tag
- [`docs/language_spec.md`](../language_spec.md) §3
- [`docs/errors.md`](../errors.md)
- [`docs/roadmap.md`](../roadmap.md) G2-1
- [`docs/cookbook.md`](../cookbook.md)
