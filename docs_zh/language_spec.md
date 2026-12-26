[English](../docs/language_spec.md) | **简体中文**

# Magic 语言规范（设计目标）

> 版本：**0.2.0 基线** → **1.0 目标**（设计契约 2026-07-24）  
> 状态：对**规划**特性为规范性文档；对**已实现**特性为描述性文档。  
> 若有歧义，以 `tests/` 与 [`guide.md`](guide.md) 描述的当前行为为准。

---

## 1. 语言定位

| 属性 | 决策 |
|------|------|
| 范式 | **混合**：Python 风格语法 + Rust 风格所有权/类型 |
| 执行 | JIT（`python -m magic`）+ AOT（`magic build`） |
| 内存 | 静态所有权/借用；**默认严格**（仅 CLI 可跳过 debug 检查） |
| 并发 | **双轨并重**：OS 线程（`spawn`/channel）与 `async`/`await` 同等一等公民 |
| 许可证（目标） | **MIT** |

---

## 2. 词法结构

### 2.1 当前

- 缩进块（INDENT/DEDENT）；缩进禁止使用 Tab
- `#` 行注释
- 标识符 `[a-zA-Z_]\w*`
- 字符串字面量支持 `"` 与 `'`，**三引号** `"""…"""` / `'''…'''` 表示多行文本，**原始串** `r"…"`，**格式化串** `f"…"`（前缀可组合为 `rf` / `fr`）。全程 UTF-8 字节；grapheme API 见 `text` 模块
- 转义序列：`\n`、`\t`、`\\`、`\"`、`\'`。其他转义会报错，而不是原样透传
- 整数字面量支持十进制、`0x` 十六进制、`0b` 二进制、`0o` 八进制，均可使用 `_` 分隔；浮点字面量同样支持 `_`。**默认推断**给出 `int32` / `int64` / `float64`
- `true` / `false`
- **`let`** 不可变绑定；**`const`** 模块常量；**`private def`**
- 完整运算符集——见[优先级表](#附录-a运算符优先级)

### 2.2 规划（1.0）

| 特性 | 状态 | 规范 |
|------|------|------|
| **宏定义** | ✅ MVP | 顶层 `macro name(...):` 定义表达式或语句模板，`name!(...)` 在类型检查前展开；宏引入的局部绑定使用新鲜内部名。见 [RFC 007](rfcs/007-hygienic-macros.md)。 |
| **`static` / `static mut`** | ✅ 已实现 | `static NAME: T = expr` 是不可变全局，读取方式与 `const` 相同。`static mut` 的读**和**写都需要 `unsafe:` 块，并且有意不受借用检查跟踪。给不可变 `static` 赋值会被拒绝。见 §4 |

---

## 3. 类型系统

### 3.1 已实现

- 数值：`int8`…`int64`、`uint8`…`uint64`、`float32`/`float64`、`bool`、`char`/`byte`
- `str`、`list[T]`、用户 `class`
- 智能指针：`Rc[T]`、`Arc[T]`、`weak[T]`
- 函数指针：`fn(T, ...) -> R`
- `type` 元类型、`type(x)`、`typeid`、`isinstance`、类型别名
- 泛型：单/多参数；`HashMap[K,V]` / `Set[T]` 支持 `str`、`bool`、浮点数及定宽整数类型的任意组合。见 [`limitations.md`](limitations.md) §9。
- **`Option[T]`** / **`Result[T,E]`** bootstrap ADT（`Some`/`None`、`Ok`/`Err`、**`?`** 运算符）；与用户 `enum` **同一标记联合布局**（RFC 001 M3）；可对 `Option`/`Result` 模式 `match`
- **`enum` + `match`**：带 payload 的变体与穷尽性检查（RFC 001）
- **`trait` / `impl` / `dyn Trait`**：约束、blanket impl 重叠检查、运行期 blanket 降级、关联类型（标注中的 `Trait.Item`、`T.Item`、`Self.Item`）
- **`!Send` 字段标记**、**`unsafe fn`**、**`unsafe:`** 块（RFC 003）
- **元组** `(T1, T2, …)` + 解构与多返回值
- 模块 **`const`**（编译期常量）

见 [`types.md`](types.md)。

这些声明在从源码文本和文件编译时均可用，包括 `python -m magic`、`magic build` 和 mago。

### 3.2 规划（1.0）

| 类型 | 设计 |
|------|------|
| **`enum` + `match`** | *（已实现——见 §3.1）* |
| **`trait` / `dyn Trait`** | *（已实现——见 §3.1）* |
| **Send / Sync** | *（已实现——结构化 + `!Send` + `unsafe impl`）* |
| **运算符重载** | *（已实现——`Add` `Sub` `Mul` `Div` `Neg` `Ord` `Index`，见 [`traits.md`](traits.md) §3.5。`%`、`**` 与位运算没有对应 trait）* |
| **编译期 type 运算** | `comptime!` 折叠标量常量；`type_of!` 把折叠结果的类型名作为 `str` 返回。 |
| **单态化** | 无硬实例上限（接受编译时间增长） |

---

## 4. 内存与所有权

### 4.1 规则（当前 + 目标）

- **Copy** 类型：所有数值、`bool`、`char`/`byte`、`type`、`fn` 指针
- **Move** 类型：`str`、`list`、类实例、`Rc`/`Arc`/`weak`
- 参数：默认 move；`ref` / `mut` 借用
- 具体非泛型类可用 `def drop(mut self) -> None` 实现 `Drop`。最终释放时先调用钩子，再释放自有字段。`Drop` 类不是 `Copy`，见 [`traits.md`](traits.md#37-copy-与-drop)。
- **模块级全局**：`const` 表示编译期常量，`static` 表示不可变全局，`static mut` 表示可变全局。`static mut` **不受**借用检查跟踪，这正是它的每次读写都必须位于 `unsafe:` 块内的原因——这就是它的契约
- **`unsafe` 块**、**`unsafe fn`** 用于 Send/Sync 覆盖、`static mut` 访问与 FFI 边界
- `--no-ownership-check` 会关闭本节全部检查。它会在 stderr 警告、在模块中埋入标记，并在构建摘要中报告；见 [`limitations.md`](limitations.md) §22

见 [`ownership_design.md`](ownership_design.md)。

---

## 5. 错误处理（双轨）

详见 [`errors.md`](errors.md) 中的完整双轨设计。

| 机制 | 角色 |
|------|------|
| **`Result[T,E]` / `Option[T]` / `?`** | 库 API 主路径（Gen1） |
| **`try` / `except` / `raise`** | 保留用于 I/O、脚本、迁移；**`except SomeError:`** 按 class 捕获保留 |
| **Panic / 致命** | `raise` 用于不可恢复错误（精确划分待定） |

**Async 中的 `?`**：与同步 `?` 语义完全一致（无需额外 `await` 包装）。

`spawn` 工作线程的未捕获 Magic 异常会使 `join() == -1`、`join_status() == 1`，但异常本身不会传给调用 join 的线程。

---

## 6. 并发

### 6.1 线程（已实现 MVP）

- `spawn`、`JoinHandle`、`.join()`、`.join_status()`、`par for`、`parallel:` 自动 join
- `Channel`、`Mutex`、`Arc[T]` + Send 检查（跨线程禁止 Rc）

### 6.2 Async（部分实现 → 1.0）

| 项 | 当前 | 目标 |
|----|------|------|
| `async def` / `await` | 状态机 MVP，**仅支持直线体**（async 体内任何 `if`/`while`/`for` 都会失败，见 [`limitations.md`](limitations.md) §3） | 任意控制流中可 `await` |
| `asyncio.gather` | **并发 poll 已实现**——合成一个任务类，每轮同时轮询两个子任务，首个错误生效。限制为**恰好两个**可等待对象、结果固定 `list[int]` | 任意参数个数与元素类型 |
| `run_in_executor` | **已实现**——`asyncio.run_in_executor(f, x)` 提交到 C 线程池（`__executor_submit`）；测试见 `tests/test_async.py::test_asyncio_run_in_executor` | 可配置线程池规模 |
| 非阻塞 I/O | **部分实现**——reactor poll（`__poll_wait_ms`，Windows 用 WSAPoll、Unix 用 `poll`）以及 async socket `connect_async` / `read_async` / `write_async`。`accept_async` 只能显式 poll，不能 `await` | 完整 NIO 面，IOCP / kqueue 后端 |
| `try` 内 `await` | 禁止（`await inside try is not supported in async MVP`） | 1.0 后再评估 |
| 同一循环内 `await` + `break`/`continue` | 明确报错，而不是错误编译 | 状态机支持控制流后放开 |

**指引**：CPU 并行 → 线程；I/O 并发 → async；async 中阻塞 → executor。

---

## 7. 模块与包

### 7.1 当前

- 扁平模块：`import foo` → `foo__symbol` 名称修饰
- mago：本地 `.mpg`、`mago.toml`、锁文件、path 依赖

### 7.2 规划

| 特性 | 设计 |
|------|------|
| **`private def`** | 同文件私有函数可内部互调；导出仍 mangled |
| **`extern fn`** | 用户 C ABI 声明 |
| **mago `[native]`** | 包内 `csrc/*.c` 构建/安装时链接 |
| **mago registry** | 远程包索引（1.0） |
| **ABI 稳定** | extern 落地时再定（header vs opaque handle） |

---

## 8. 标准库

当前有 32 个模块（见 [`stdlib.md`](stdlib.md)），其中包括 `arena`。UTF-8 grapheme API 与可选 TLS/HTTPS 已落地。**1.0 增补**：稳定的复合 JSON（数组与对象目前仍以原始文本存储）、regex、面向字节的 socket IO。

**内部规则变更**：stdlib 可用 **`private def`** 替代 class 绕行写法。

---

## 9. 工具链

| 工具 | 当前 | 1.0 目标 |
|------|------|----------|
| `magic build` | AOT + 条件 runtime | 不变 |
| `magic lint` / `fmt` | 基础规则 | + 所有权提示；**宏感知 fmt** |
| LSP | hover/补全/诊断/outline | + **workspace 符号**、跨文件（mago 感知） |
| DAP | gdb，行号断点常未验证 | **可靠行号断点** + **JIT 调试** |
| VS Code | `.vsix` | **Marketplace 发布** |

---

## 10. 文档策略

- **中英文同等维护**（`docs/` + `docs_zh/`）
- **Cookbook** 按场景（CLI、并发、Web、数据）— 不做单独 Python/Rust/C 迁移指南
- 本规范 + [`roadmap.md`](roadmap.md) 为权威规划文档

---

## 11. 与 Python 的语义偏离

Magic 借用了 Python 的拼写，但并不总是借用它的语义。下面三处差异会**静默给出错误结果**而不是报错，因此它们是规范性的，在此显著标注。

### 11.1 `and` / `or` 是 `bool → bool`，不返回操作数

Python 的 `a and b` 求值为**其中一个操作数**，Magic 不是：

- 两侧操作数都必须是 `bool`。`1 and true` 是类型错误（``` `and` requires bool operands, got int on the left ```）。
- 结果永远是 `bool`。
- `not` 是 `bool → bool`；`not 1` 是类型错误。

短路求值是保留的——左侧无法决定结果时才求值右侧——但依赖「返回操作数」的惯用法无法照搬：

```magic
# Python 的 name = given or "anon" 在 Magic 中**不成立**。
name: str = given if str.len(given) > 0 else "anon"
```

这条约束的理由是所有权，而不是品味：把操作数限定为 `bool` 就使它们成为 Copy 类型，所有权检查器因此永远不必建模「条件性 move」。

位运算 `&` 与 `|` **不能**代替：对 `bool` 使用它们会被拒绝，并提示改用 `and` / `or`。

### 11.2 `%` 与 `//` 都是 floor 语义，且除法恒等式成立

两个运算符都跟随 Python，而不是 C：

- `//` 向下取整（`-17 // 5 == -4`），而 C 的 `sdiv` 会截断为 `-3`。
- `%` 取**除数**的符号（`-17 % 5 == 3`），而 C 的 `srem` 会给出 `-2`。
- 因此 `(a // b) * b + a % b == a` 对所有符号组合都成立。

这条恒等式正是关键。floor 的 `//` 搭配截断的 `%` 会在异号操作数上破坏它——而这正是那种只在生产环境遇到负数输入才暴露的 bug。

| 表达式 | Magic | C `sdiv`/`srem` 会给出 |
|--------|-------|------------------------|
| `17 // 5`、`17 % 5` | `3`、`2` | `3`、`2` |
| `-17 // 5`、`-17 % 5` | `-4`、`3` | `-3`、`-2` |
| `17 // -5`、`17 % -5` | `-4`、`-3` | `-3`、`2` |
| `-17 // -5`、`-17 % -5` | `3`、`-2` | `3`、`-2` |

整数 `/` 是另一回事，它仍然**向零截断**，与 C 一致。除数为零时抛 `ZeroDivisionError`。`//` 要求整数操作数；`%` 也支持浮点，同样取除数符号。

### 11.3 `str.len` 是字节数

`str` 是以 NUL 结尾的 UTF-8 **字节**缓冲，整个 `str` 模块都按字节索引：

```magic
import str

def main() -> int:
    s: str = "café"
    return str.len(s)        # 5 字节，不是 4 个字符
```

| 需求 | 函数 |
|------|------|
| 字节长度 | `str.len` / `str.byte_len` |
| **字符（码点）数** | `str.char_len` |
| 按字节下标取字节 | `str.char_at` / `str.byte_at` |
| 按码点下标取码点 | `str.char_code_at` / `str.char_str_at` |

`str.slice` 与 `str.index_of` 同样面向字节，因此把一个多字节字符切成两半是可能的，结果是非法 UTF-8。`to_lower` / `to_upper` 只处理 ASCII。

这是有意设计且不会更改：让 `len` 统计字符会静默改变现有代码的含义，而不是明确地报错。

---

## 12. 相关文档

| 文档 | 内容 |
|------|------|
| [`guide.md`](guide.md) | 用户教程（当前行为） |
| [`limitations.md`](limitations.md) | 实测已知限制，以及每条对应的报错信息 |
| [`roadmap.md`](roadmap.md) | Gen1/2/3 里程碑与 1.0 清单 |
| [`errors.md`](errors.md) | 双轨错误：Result/Option/? 与 try/except |
| [`traits.md`](traits.md) | Rust 式 trait、`dyn`、Send/Sync |
| [`ffi.md`](ffi.md) | C ABI + `extern` + mago `[native]` 草案 |
| [`types.md`](types.md) | 类型规则 |
| [`ownership_design.md`](ownership_design.md) | 所有权 |
| [`concurrency_plan.md`](concurrency_plan.md) | 并发实现说明 |

---

## 附录 A：运算符优先级

共十三级，由松到紧。除 `**` 与条件表达式外全部左结合。整体对齐 Python，只有一处增补：`?` 属于 postfix 链，因此 `foo()? + 1` 是 `(foo()?) + 1`。

| # | 层级 | 运算符 | 结合性 |
|---|------|--------|--------|
| 1 | 条件表达式 | `x if c else y` | 右结合 |
| 2 | 逻辑或 | `or` | 左结合，短路 |
| 3 | 逻辑与 | `and` | 左结合，短路 |
| 4 | 逻辑非 | `not x`（前缀） | 右结合 |
| 5 | 比较 | `<` `<=` `>` `>=` `==` `!=` | 左结合 |
| 6 | 按位或 | `\|` | 左结合 |
| 7 | 按位异或 | `^` | 左结合 |
| 8 | 按位与 | `&` | 左结合 |
| 9 | 移位 | `<<` `>>` | 左结合 |
| 10 | 加减 | `+` `-` | 左结合 |
| 11 | 乘除 | `*` `/` `//` `%` | 左结合 |
| 12 | 一元 | `-x` `~x`（前缀） | 右结合 |
| 13 | 幂 | `**` | 右结合 |
| — | postfix | `f(…)` `x[i]` `x[i:j:k]` `.attr` `?` | 左结合 |

需要留意的推论：

- `1 << 2 + 3` 是 `1 << (2 + 3)`，因为移位比 `+` 松。
- `-2 ** 2` 是 `-(2 ** 2)` = `-4`，因为一元负号比 `**` 松。
- `2 ** -1` 能解析，因为指数重新进入一元层。
- `2 ** 3 ** 2` 是 `2 ** (3 ** 2)`。
- `not a == b` 是 `not (a == b)`，因为 `not` 比比较松。
- 比较**不能连写**：`a < b < c` 解析为 `(a < b) < c`，随后在类型检查阶段报 `comparison requires operands of the same type`。请写 `a < b and b < c`。

这些运算符的运行期检查：`/`、`//`、`%` 除数为零抛 `ZeroDivisionError`；`**` 负整数指数抛 `ValueError`；`<<`、`>>` 移位量为负或不小于操作数位宽时抛 `ValueError`。有符号操作数的 `>>` 是算术移位（保留符号），无符号是逻辑移位。

---

## 附录 B：语法 BNF

终结符用 `大写`，字面量用 `"引号"`。`INDENT` / `DEDENT` / `NEWLINE` 来自缩进扫描器。

### B.1 声明

```bnf
program        ::= decl*
decl           ::= enum_decl | trait_decl | impl_decl | unsafe_impl | extern_decl
                 | class_decl | func_decl | import | type_alias | const_decl
                 | static_decl | macro_decl | stmt
class_decl     ::= [ copy_derive ] "class" NAME [ generic_params ]
                   [ "(" NAME ( "," NAME )* ")" ] ":" NEWLINE
                   INDENT ( class_field | func_decl | "pass" NEWLINE )+ DEDENT
class_field    ::= NAME ":" [ "ref" | "mut" ] [ "!" "Send" ] type_expr NEWLINE
copy_derive    ::= "#[" "derive" "(" "Copy" ")" "]" NEWLINE
enum_decl      ::= "enum" NAME ":" NEWLINE INDENT variant+ DEDENT
variant        ::= NAME [ "(" field ( "," field )* ")" ] NEWLINE
field          ::= NAME ":" type_expr
match_stmt     ::= "match" expr ":" NEWLINE INDENT case+ DEDENT
case           ::= "case" pattern [ "if" expr ] ":" NEWLINE block
trait_decl     ::= "trait" NAME ":" NEWLINE INDENT ( method_sig | assoc_type )+ DEDENT
assoc_type     ::= "type" NAME ":" [ type_expr ] NEWLINE
impl_decl      ::= "impl" [ generic_params ] NAME "for" NAME ":" NEWLINE
                   INDENT ( func_decl | assoc_type_bind )+ DEDENT
assoc_type_bind::= "type" NAME "=" type_expr NEWLINE
type_expr      ::= ... | NAME "." NAME | collection_type
collection_type ::= [ NAME "." ] "HashMap" "[" type_expr "," type_expr "]"
                  | [ NAME "." ] "Set" "[" type_expr "]"
unsafe_impl    ::= "unsafe" "impl" NAME "for" NAME ":" NEWLINE block
extern_decl    ::= "extern" "fn" NAME "(" params ")" [ "->" type_expr ] [ "=" NAME ] NEWLINE
const_decl     ::= "const" NAME ":" type_expr "=" expr NEWLINE
static_decl    ::= "static" [ "mut" ] NAME ":" type_expr "=" expr NEWLINE
macro_decl     ::= "macro" NAME "(" [ NAME ( "," NAME )* ] ")" ":"
                   ( expr NEWLINE | NEWLINE block )
```

宏参数名不能重复。块宏调用是独立语句；表达式宏可用在表达式中。
位置参数是 AST 片段，不会在传入展开器时求值。`assert_eq!`、`swap!` 和
`times!` 是标准语句宏；`times!` 需要常量次数和一个返回 `void` 的动作，
例如 `times!(2 + 3, tick())`。

`impl Drop for NAME` 沿用 `impl_decl` 语法，目标必须是具体非泛型类，且只定义 `def drop(mut self) -> None`。

### B.2 函数签名——默认参数、关键字实参、变参

```bnf
func_decl      ::= [ "private" ] [ "unsafe" ] [ "async" ] "def" NAME
                   [ generic_params ] "(" [ params ] ")" [ "->" type_expr ] ":"
                   NEWLINE block
params         ::= param ( "," param )* [ "," vararg ] | vararg
param          ::= [ "ref" | "mut" ] NAME [ ":" type_expr ] [ "=" expr ]
vararg         ::= "*" NAME ":" type_expr
generic_params ::= "[" type_param ( "," type_param )* "]"
type_param     ::= NAME [ ":" NAME ( "+" NAME )* ]
```

parser 强制的规则：

- 无默认值的参数不能排在有默认值的参数之后。
- `*args` 必须是最后一个参数且必须带元素类型标注；它被降级为单个 `list[T]` 参数，`f(1, 2)` 降级为 `f([1, 2])`。
- `extern fn` 拒绝 `*args`——不存在变参 C ABI。
- 默认参数与 `*args` 仅允许出现在自由函数与 `__init__` 上，见 [`limitations.md`](limitations.md) §14。

### B.3 调用

```bnf
call_args      ::= [ arg ( "," arg )* ]
arg            ::= expr | NAME "=" expr
```

位置实参不能排在关键字实参之后。关键字实参会被重排到位置槽，缺失的尾部实参用默认值补齐，两者都发生在类型检查之前，因此后续阶段只见到位置调用。

### B.4 语句

```bnf
stmt           ::= simple_stmt | compound_stmt
simple_stmt    ::= assign | aug_assign | ann_assign | tuple_unpack | expr_stmt
                 | return_stmt | "pass" | "break" | "continue" | raise_stmt
                 | print_stmt
ann_assign     ::= [ "let" | "ref" | "mut" ] NAME ":" type_expr [ "=" expr ] NEWLINE
assign         ::= target "=" expr NEWLINE
aug_assign     ::= target aug_op expr NEWLINE
aug_op         ::= "+=" | "-=" | "*=" | "/=" | "//=" | "%=" | "**="
                 | "&=" | "|=" | "^=" | "<<=" | ">>="
target         ::= NAME | primary "." NAME | primary "[" expr "]"
tuple_unpack   ::= "(" NAME ( "," NAME )* ")" "=" expr NEWLINE
print_stmt     ::= "print" "(" expr ")" NEWLINE
compound_stmt  ::= if_stmt | while_stmt | for_stmt | try_stmt | parallel_block
                 | match_stmt | unsafe_block
if_stmt        ::= "if" expr ":" NEWLINE block
                   ( "elif" expr ":" NEWLINE block )* [ "else" ":" NEWLINE block ]
while_stmt     ::= "while" expr ":" NEWLINE block [ "else" ":" NEWLINE block ]
for_stmt       ::= [ "par" ] "for" NAME "in" expr ":" NEWLINE block
parallel_block ::= "parallel" ":" NEWLINE block
unsafe_block   ::= "unsafe" ":" NEWLINE block
```

十二个增强赋值运算符全部支持。解构形式必须带括号：`(a, b) = pair()`，不能写 `a, b = pair()`。

`print` 必须带括号。`if` 和 `elif` 的条件按源码顺序求值，只执行第一个匹配的分支；若都不匹配，则执行末尾的 `else`（如果有）。

增强赋值被降级为 `target = target <op> value`，目标的子表达式先绑定到临时变量，保证只求值一次。带副作用的下标表达式会被直接拒绝（`a[idx()] += 1` 报 "side effects"），而不是求值两次。

`break` / `continue` 在循环外是语法错误（`break outside of a loop`），在 `par for` 体内同样被拒绝。`while … else` 的 `else` 块仅在循环未经 `break` 正常结束时执行；没有 `for … else`。

### B.5 表达式

```bnf
expr           ::= or_expr [ "if" or_expr "else" expr ]
or_expr        ::= and_expr ( "or" and_expr )*
and_expr       ::= not_expr ( "and" not_expr )*
not_expr       ::= "not" not_expr | comparison
comparison     ::= bitor ( ( "<" | "<=" | ">" | ">=" | "==" | "!=" ) bitor )*
bitor          ::= bitxor ( "|" bitxor )*
bitxor         ::= bitand ( "^" bitand )*
bitand         ::= shift ( "&" shift )*
shift          ::= additive ( ( "<<" | ">>" ) additive )*
additive       ::= term ( ( "+" | "-" ) term )*
term           ::= unary ( ( "*" | "/" | "//" | "%" ) unary )*
unary          ::= ( "-" | "~" ) unary | power
power          ::= postfix [ "**" unary ]
postfix        ::= atom ( "(" call_args ")" | subscript | "." NAME | "?" )*
subscript      ::= "[" expr "]" | "[" [ expr ] ":" [ expr ] [ ":" expr ] "]"
atom           ::= NUMBER | FLOAT | STRING | FSTRING | "true" | "false" | NAME
                 | "(" expr ")" | tuple | list_literal | list_comp | lambda
                 | "await" atom | spawn_expr | "super" "(" ")" | macro_expr
lambda         ::= "fn" "(" [ params ] ")" "=>" expr
spawn_expr     ::= "spawn" ( lambda | spawn_callee [ "(" [ expr ( "," expr )* ] ")" ] )
spawn_callee   ::= NAME [ "." NAME ] | "(" expr ")"
list_literal   ::= "[" [ expr ( "," expr )* ] "]"
list_comp      ::= "[" expr "for" NAME "in" expr [ "if" expr ] "]"
macro_expr     ::= NAME "!" "(" [ expr ( "," expr )* ] ")"
```

`list_comp` 只支持一个 `for` 子句加一个可选 `if`，且元素本身不能是列表。没有字典与集合推导式，因为语言里没有 `{...}` 字面量语法。见 [`limitations.md`](limitations.md) §10。

### B.6 字面量

```bnf
NUMBER         ::= "0" ( "x" | "X" ) hexdigit ( hexdigit | "_" )*
                 | "0" ( "b" | "B" ) bindigit ( bindigit | "_" )*
                 | "0" ( "o" | "O" ) octdigit ( octdigit | "_" )*
                 | digit ( digit | "_" )*
FLOAT          ::= digit ( digit | "_" )* "." digit ( digit | "_" )*
                   [ ( "e" | "E" ) [ "+" | "-" ] digit+ ]
STRING         ::= [ string_prefix ] ( short_string | long_string )
FSTRING        ::= f_prefix ( short_string | long_string )
string_prefix  ::= "r" | "f" | "rf" | "fr"      # 大小写不敏感
short_string   ::= '"' char* '"' | "'" char* "'"
long_string    ::= '"""' any* '"""' | "'''" any* "'''"
```

数字分隔符与进制前缀在 lexer 内处理完毕，因此 `0xDEAD_BEEF` 到达 parser 时已是普通整数。三引号字符串会暂停缩进处理直到闭合定界符，其中的 `#` 是数据而非注释。`r` 前缀让反斜杠保持原样。

### B.7 f-string

```bnf
f_body         ::= ( literal_text | "{{" | "}}" | "{" expr "}" )*
```

每个 `{expr}` 由子 parser 作为完整表达式解析，因此切片（`f"{a[1:2]}"`）与嵌套调用都可用。`{{` 与 `}}` 表示字面大括号；单独的 `}` 是错误。格式说明符（`{x:.2f}`）与转换（`{x!r}`）会**明确报错**，不会被静默忽略。插值接受 `str`、`bool` 与数值类型。

---

*由设计访谈 R3–R12（2026-07-24）生成，并已对照实现更新。决策变更时请同步更新。*
