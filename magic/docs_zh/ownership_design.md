[English](../docs/ownership_design.md) | **简体中文**

# Magic 语言 Rust 风格所有权内存管理设计

本文档描述如何将 Rust 所有权/借用模型映射到 Magic（Python 风格语法），以及编译器各阶段的分工。静态分析见 `magic/ownership.py`（**已接入** `compile.py`）；drop 见 `magic/runtime.py` + `magic/codegen.py`。

---

## 1. 所有权模型（Ownership）

### 1.1 核心原则

- 每个**堆资源**在任一时刻有且仅有一个**所有者**（owner）。
- 所有者变量离开作用域时，编译器插入 `drop`（即 `free` 或 RC 递减）。
- **Copy 类型**（所有数值类型、`bool`、`char`/`byte`、`type`）按值复制，无所有权转移；无 `drop`。
- **Move 类型**（`str`、`list`、类实例 `class`）默认按移动语义传递。

### 1.2 映射到 Magic 构造

| Magic 构造 | 所有权行为 |
|---|---|
| 局部变量 `x: str = "hi"` | `x` 拥有堆字符串 |
| 函数参数 `def f(s: str)` | 调用方将 `s` **移动**给形参；形参在函数返回时 drop |
| 返回值 `return s` | 将 `s` **移动**给调用方；返回后 callee 内 `s` 不可再用 |
| 类字段 `self.msg: str` | 实例**拥有**字段内的堆资源；实例 drop 时递归 drop 各 Move 字段 |
| 列表 `xs: list[str]` | 列表头+数据缓冲区为单一 heap 对象；元素为 Move 时在 drop 时逐元素释放 |
| 模块级 / 全局 | v1 不支持可变全局 |

### 1.3 与当前 malloc 模型的关系

1. **静态检查**（`ownership.py`）：禁止 use-after-move、冲突借用。
2. **代码生成**：在 owning 绑定结束点插入 `magic_drop_*`。
3. **运行时**（`runtime.py`）：类型化 drop 函数，含递归 `magic_drop_obj` 与带 `elem_kind` 的 `magic_drop_list`。

---

## 2. 移动语义（Move）

（与先前设计相同：赋值、传参、return、字符串 `+`、字段写入、构造函数均可能移动。）

---

## 3. 借用（Borrowing）

### 3.1 参数借用（已实现）

| 含义 | 写法 |
|---|---|
| 共享借用 | `def show(ref s: str) -> int` |
| 可变借用 | `def push_one(mut xs: list) -> None` |
| 按值移动 | 无前缀 |

### 3.2 局部借用绑定（已实现，块级生命周期）

```magic
def demo() -> int:
    s: str = "h" + "i"
    if 1:
        ref y: str = s      # y 与 s 别名同一指针；s 在 y 存活期间不可 move
        _ = __strlen(y)
    # 块结束：借用绑定失效，s 可再次 move
    t: str = s
    return __strlen(t)
```

- `mut y: T = x` 同理，且 `x` 在绑定存活期不可再被借用。
- 借用局部不在块结束时单独 drop（由 lender 负责）；块级 owned 局部在块出口 drop。

### 3.3 字段级借用（已实现，保守子集）

```magic
class Holder:
    label: ref str
    def __init__(self, ref s: str) -> None:
        self.label = s
```

**v1 限制（编译期强制）：**

- 借用字段只能在 `__init__` 中赋值。
- 赋值来源必须是**同一函数的 owning 形参**（不能借用局部变量）。
- 含借用字段的类实例**不能作为返回值**（含 `return Holder(...)`）。
- `magic_drop_obj` **跳过**借用字段，避免 double-free。

---

## 4. Drop / 自动释放（已实现）

### 4.1 插入点

1. **块/函数 fallthrough 末尾**：逆序 drop 仍 owned 的 Move 局部。
2. **early return / finally 出口**：`_emit_drop_scope`（Phase A）。
3. **异常 unwind**：try body 局部、handler `ActiveError` 在分支前 drop。
4. **重赋值前**：drop 旧值。
5. **顶层脚本**：与函数相同的 ownership 上下文。

### 4.2 列表与递归 drop（Phase B）

- 列表元素槽 **i64** 宽：有符号整数 `sext/trunc`，无符号 `zext/trunc`，`float64`/`float32` bitcast，str/list/obj `ptrtoint/inttoptr`。
- `magic_drop_list(list*, elem_kind, elem_type_id)`：`0=copy 数值元素`，`1=str`，`2=list`，`3=obj`。
- `magic_drop_obj` 按 type_id 分派，递归 drop **str / list[str] / 嵌套 class** 字段；借用字段跳过。
- 列表 `list[str]` 写入时对字符串 **heap copy**，避免 drop 字面量指针。

### 4.3 防 double-free 原则

- drop 后立即 `var_moved.add(name)`。
- 不确定是否 moved 时**不 free**（宁可泄漏）。

---

## 5. 错误定位（Phase C，已实现）

- AST 节点继承 `NodeSpan`（`line` / `col`）。
- `MagicCompileError` / `MagicTypeError` / `MagicOwnershipError` 支持 `line N:` 前缀。
- Parser 在关键节点填充行号；typechecker / ownership 在报错时传递节点行号。

---

## 6. 编译流水线

```python
typecheck(program)
check_ownership(program)  # 可 --no-ownership-check 跳过；--allow-rc-cycles 降级 Rc 环为警告
LLVMCodeGen().emit_module(program)
```

---

## 7. 测试与验收

- **179+** 项 pytest 通过（含数值类型、`type` 元类型、`test_rc`、`test_cycle_detection`、`test_block_lifetime`、`test_drop_paths`、`test_recursive_drop`、`test_error_locations`、`test_borrow_local`、`test_borrow_field`）。Copy 类型见 [`types.md`](./types.md)。
- JIT 抽样：`list_demo`、`hello`、`generics_demo`、`borrow_demo`、`exception_demo` 无崩溃。

---

## 8. 剩余限制（v1）

| 限制 | 说明 |
|---|---|
| 循环引用 | **静态检测 + weak 断环**（`magic/cycle.py`）；`Rc` 强引用环报错，至少一条 `weak[T]` 边可打破环；`--allow-rc-cycles` 降级为警告 |
| 字段借用来源 | 仅允许形参；禁止借用局部、禁止返回含借用字段的对象 |
| 字面量 str | 不 drop；`magic_empty_str` 永不 free |
| list[class] elem_type_id | 列表元素为 class 时需类型元数据；部分场景 type_id 为 0 兜底 |
| 泛型实例 | 单态化类/函数的部分 drop 路径仍保守 |
| Rc 字段 drop | 类字段可标注 `Rc[T]`/`weak[T]` 用于环检测；payload drop 对 Rc 字段仍走 `magic_drop_obj` 保守路径 |

---

## 10. Rc[T] 与 weak[T]（阶段 3，已实现）

### 10.1 语义

- `Rc[T]`：引用计数共享所有权；赋值/传参为 **clone（retain）**，可多次使用同一变量。
- `weak[T]`：不拥有对象；使用前须 `__rc_upgrade(w)` 得到 `Rc[T]` 或 null（strong 已为 0）。

### 10.2 堆布局

Rc 分配的堆块在 class payload **之前** 放置 8 字节 header `{ i32 strong, i32 weak }`：

```
[ strong (4) | weak (4) | payload fields... ]
 ^header (malloc 返回)     ^Rc[T] 指针指向此处
```

- `Rc[T]` 值为 **payload 指针**（`malloc 返回 + RC_HEADER_SIZE`），字段 `gep` 偏移与普通实例一致。
- 普通 `class` 实例（非 Rc）仍为 `malloc(payload_size)`，无 header，drop 走 `magic_drop_obj` 不变。

### 10.3 运行时原语（`runtime.py`）

| 函数 | 行为 |
|---|---|
| `magic_rc_retain` | strong++ |
| `magic_rc_release` | strong--；为 0 时 `magic_drop_obj_payload`（仅 drop 字段），weak==0 时 `free(header)` |
| `magic_weak_increment` | weak++（从 Rc 创建 weak 绑定时） |
| `magic_weak_drop` | weak--；weak==0 且 strong==0 时 `free(header)` |
| `magic_weak_upgrade` | strong>0 则 retain 并返回 payload，否则 null |

### 10.4 编译器插入点

- 块/函数出口：Rc 局部 → `magic_rc_release`；weak 局部 → `magic_weak_drop`。
- Rc 传参/赋值：对源 retain；重赋值前 release 旧值。
- `Node()` 赋给 `Rc[Node]`：带 header 的 `_emit_rc_class_constructor`。

### 10.5 循环引用（阶段 4，已实现）

- **强引用图**：节点为类，边为字段类型 `Rc[OtherClass]`（含 `Rc[Self]`）；`weak[T]` 字段不参与建边。
- **环检测**：在 `check_ownership` 阶段（类注册完成后）对强引用图做 DFS；发现纯 `Rc` 环时报 `MagicOwnershipError`（带字段行号），提示改用 `weak[T]`。
- **逃逸阀**：CLI `--allow-rc-cycles` / `compile_source(..., allow_rc_cycles=True)` 将环降级为 `MagicRcCycleWarning` 警告。

---

## 9. 演进路线

1. ~~Phase A：unwind/return drop~~ **已完成**
2. ~~Phase B：i64 元素 + 递归 drop~~ **已完成**
3. ~~Phase C：AST 行号~~ **已完成**
4. ~~Phase E：局部/字段借用~~ **已完成（保守子集）**
5. ~~Phase F：`Rc[T]` / `weak[T]` 共享所有权~~ **已完成（阶段 3）**
6. ~~循环引用静态检测（阶段 4）~~ **已完成**
7. **未来**：Rc 字段完整 drop（release/weak_drop）、更精确的 list[class] drop 元数据
