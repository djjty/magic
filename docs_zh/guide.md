[English](../docs/guide.md) | **简体中文**

# Magic 语言使用指南

> 版本 0.2.0 · 面向新用户的完整入门与案例手册  
> 代码关键字保留英文；术语附少量英文对照。

---

## 目录

1. [简介与安装](#1-简介与安装)
2. [快速开始](#2-快速开始)
3. [数据类型](#3-数据类型)
4. [运算与控制流](#4-运算与控制流)
5. [函数](#5-函数)
6. [所有权与借用](#6-所有权与借用)
7. [类与结构](#7-类与结构)
8. [泛型](#8-泛型)
9. [错误处理](#9-错误处理)
10. [并发](#10-并发)
11. [async / await](#11-async--await)
12. [标准库导览](#12-标准库导览)
13. [包管理 mago](#13-包管理-mago)
14. [工具链](#14-工具链)
15. [常用编程案例](#15-常用编程案例)
16. [已知限制与路线图](#16-已知限制与路线图)
17. [常见问题 FAQ](#17-常见问题-faq)

---

## 1. 简介与安装

Magic 是一门**编译型**语言：前端为 Python 实现的词法/语法/类型/所有权分析，后端通过 **llvmlite** 生成 LLVM IR，可 **JIT 运行**或 **AOT** 链接为独立可执行文件。

### 1.1 安装

```bash
pip install -e .
```

依赖见 `pyproject.toml`：`Python >= 3.12`，`llvmlite >= 0.48`。

### 1.2 两种运行方式

| 方式 | 命令 | 说明 |
|------|------|------|
| **JIT** | `python -m magic prog.magic` | 编译后在进程内 LLVM JIT 执行；开发迭代快 |
| **AOT** | `python -m magic build prog.magic -o prog` | 生成 `.o` 并用 gcc/cc 链接；产物无需 Python |

JIT 额外选项：

```bash
python -m magic prog.magic --ir          # 打印 LLVM IR
python -m magic prog.magic --fn other    # 指定入口函数
python -m magic prog.magic --args 1 2    # 向入口传 int 参数（测试用）
```

AOT 构建支持优化与调试标志：

```bash
python -m magic build prog.magic -O2 -o prog        # -O0 .. -O3
python -m magic build prog.magic --debug -o prog    # 生成 DWARF 信息，默认 -O0
```

该优化级别同时作用于 LLVM 代码生成与 C 运行时源码。详见 [`build.md`](build.md)。

`magic build` 和 `mago build` 默认使用 `.magic-cache/`；传入 `--no-cache` 可关闭前端缓存。依赖图未变时复用检查后的 LLVM IR；依赖图变化时，源文件与依赖接口未变的普通模块可以复用已检查的函数体、方法体。构建摘要显示模块命中和重检数量；全图检查的回退条件见 [`build.md`](build.md#构建缓存)。原生代码生成与链接仍然执行。`monomorphizations: N` 报告唯一的泛型实例数，缓存命中时也会显示。

无源文件参数时进入 **REPL**。

### 1.3 命令行总览

| 子命令 | 作用 |
|--------|------|
| （默认） | JIT 运行 / REPL |
| `build` | AOT 原生构建 |
| `lint` | 代码风格与静态问题 |
| `fmt` | 格式化 |
| `mago` | 包管理 |
| `lsp` | Language Server |
| `dap` | Debug Adapter |

入口程序名：`magic`、`python -m magic`；亦可 `magic-lsp`、`magic-dap`、`mago`。

### 1.4 程序入口

- 推荐定义 **`def main():`**（可无返回值或返回 `int` 作为退出码）。
- 或使用**顶层语句**（编译为 `__magic_script()`）。
- AOT 时二者必居其一，否则报错。

---

## 2. 快速开始

### 2.1 第一个程序

```magic
def main():
    print("Hello, Magic")
    return 0
```

```bash
python -m magic hello.magic
```

`print` 为语句；`main` 的返回值会作为进程退出码打印到 stdout（JIT 模式下）。

### 2.2 变量与类型注解

Magic **没有** `let`/`var` 关键字。用赋值声明变量，可选类型注解：

```magic
def main() -> int:
    x: int32 = 42
    y: str = "hi"
    z = 100          # 无注解时默认为 int（即 int32）
    return x + __strlen(y)
```

- `int` 是 **`int32` 的别名**。
- 未注解的局部变量/参数默认 **`int`（int32）**。

### 2.3 构建原生程序

```bash
python -m magic build hello.magic -o hello
```

Windows 下可 `-o hello.exe`。需要 **gcc 或 cc** 在 PATH 中。详见 [`build.md`](./build.md)。

---

## 3. 数据类型

### 3.1 数值类型（全宽度）

| 类别 | 类型 |
|------|------|
| 有符号整数 | `int8` `int16` `int32`/`int` `int64` |
| 无符号整数 | `uint8` `uint16` `uint32` `uint64` |
| 浮点 | `float32` `float64` |
| 其他标量 | `bool` `char` `byte`（`char`/`byte` 为 8 位无符号别名） |

字面量默认类型：

| 字面量 | 默认类型 |
|--------|----------|
| `42` | `int`（int32） |
| `3.14` | `float64` |
| `true` / `false` | `bool` |
| `"hello"` | `str` |

**严格类型**：不同数值类型之间**无隐式转换**，需显式构造或转换函数。

```magic
def main() -> int:
    a: int8 = int8(1)
    b: int16 = int16(2)
    c: int32 = 3
    d: float64 = 2.5
    return int32(a) + int32(b) + c + int32(d)
```

整数除法 `/` 在除数为 0 时抛出异常；浮点 `/` 不检查除零。有符号整数 `/` 向零截断，而 `//` 是 floor 语义——见 [§4.7](#47-与-python-的三处语义偏离)。

### 3.2 字符串、列表、字节

```magic
def main() -> int:
    s: str = "abc"
    xs: list[int] = [1, 2, 3]
    ys: list = [10, 20]       # 无类型参数时元素默认为 int
    bs: bytes = [byte(1), byte(2)]   # bytes 即 list[byte] 别名
    append(xs, 4)
    return len(xs) + __strlen(s)
```

列表索引越界会在运行时抛出，可用 `try/except` 捕获（见第 9 节）。

### 3.3 显式转换

常用 intrinsics / `convert` 模块：

```magic
import convert

def main() -> int:
    n: int = convert.str_to_int("42")
    s: str = convert.int_to_str(7)
    ch: str = convert.chr(65)    # "A"
    code: int = convert.ord("B")
    return n + __strlen(s)
```

跨宽度数值用类型构造器：`int64(x)`、`float32(1.5)` 等。

### 3.4 `type` 元类型与反射

`type` 是**一等类型值**，用于编译期/运行时类型比较：

```magic
type MyInt = int32

def main() -> int:
    x: MyInt = 25
    t: type = MyInt
    if type(x) == t:
        return x
    return 0
```

| 构造 | 说明 |
|------|------|
| `type(x)` | 表达式 `x` 的静态类型 |
| `int32`、`str` 等 | 类型字面量 |
| `typeid(t)` | 类型的数值 ID |
| `isinstance(x, T)` | 类型谓词（含类继承） |
| `type Alias = int32` | 类型别名 |

```magic
def main() -> int:
    x: int32 = 5
    if isinstance(x, int32):
        return 1
    return 0
```

`print(int32)` 会输出可读类型名（经运行时类型名表）。

---

## 4. 运算与控制流

### 4.1 算术运算

| 运算符 | 含义 | 说明 |
|--------|------|------|
| `+` `-` `*` | 加、减、乘 | 两侧类型必须相同；`str + str` 为连接 |
| `/` | 除法 | 整数 `/` **向零截断**；除数为零抛 `ZeroDivisionError` |
| `//` | 向下取整除法 | **仅整数**；floor 语义，见 [§4.7](#47-与-python-的三处语义偏离) |
| `%` | 取余 | 取**除数**的符号，整数与浮点同理 |
| `**` | 幂 | 右结合；负整数指数抛 `ValueError` |

比较运算符为 `== != < <= > >=`，**不支持连写**：请写 `a < b and b < c`，不要写 `a < b < c`。

布尔值为 **`true` / `false`**（小写），不是 Python 的 `True`/`False`。

```magic
def main() -> int:
    q: int = 17 // 5        # 3
    r: int = 17 % 5         # 2
    p: int = 2 ** 10        # 1024
    return q + r + p
```

`math.mod(a, b)` 仍作为「除零安全」的备选保留，但现在正常写法是直接用 `%`。

### 4.2 位运算

| 运算符 | 含义 |
|--------|------|
| `&` `\|` `^` | 与、或、异或 |
| `~x` | 按位取反（`~5 == -6`） |
| `<<` `>>` | 左移、右移 |

有符号类型的 `>>` 是**算术右移**，保留符号位（`-48 >> 4 == -3`）；无符号类型是逻辑右移。移位量为负或不小于操作数位宽时抛 `ValueError`，而不是留成未定义行为。

位运算拒绝 `bool` 操作数，并提示改用 `and` / `or`。

```magic
const MASK: int = 0xFF

def main() -> int:
    packed: int = 0b1010_0000 | 0o17 & MASK
    return packed << 2 >> 1
```

### 4.3 逻辑运算

`and`、`or`、`not` 是短路的：`and` 的右侧只在左侧为真时求值，`or` 的右侧只在左侧为假时求值。

**它们要求 `bool` 操作数并返回 `bool`**——不像 Python 那样返回操作数之一。见 [§4.7](#47-与-python-的三处语义偏离)。

```magic
def classify(n: int) -> str:
    if n != 0 and n % 3 == 0:
        return "fizz"
    return "other"
```

### 4.4 条件表达式

```magic
def label(n: int) -> str:
    return "zero" if n == 0 else "nonzero"
```

只求值被选中的那一支，且两支类型必须相同。该形式右结合，因此 `a if p else b if q else c` 可以按预期串联。条件部分可以是 `bool` 或整数。

### 4.5 增强赋值

十二个运算符全部可用：

```text
+=  -=  *=  /=  //=  %=  **=  &=  |=  ^=  <<=  >>=
```

变量、属性、列表元素都支持：

```magic
def main() -> int:
    xs: list[int] = [1, 2, 3]
    i: int = 1
    total: int = 0
    total += 10
    total *= 2
    xs[i] += 5
    return total + xs[1]
```

`x op= e` 被改写为 `x = x op e`，目标的子表达式先绑定到临时变量，因此下标只求值一次。带副作用的下标表达式（`a[next()] += 1`）会被直接拒绝，而不是求值两次。

### 4.6 条件与循环

```magic
def main() -> int:
    total: int = 0
    i: int = 0
    while i < 5:
        total = total + i
        i = i + 1
    for j in range(3):
        total = total + j
    if total > 10:
        return total
    return 0
```

`for x in xs` 迭代列表；`for i in range(n)` 计数。

**`break` 与 `continue`** 在两种循环中都可用。`for` 中的 `continue` 仍会执行循环的自增，因此不会死循环：

```magic
def sum_odd_below(limit: int) -> int:
    acc: int = 0
    for i in range(limit):
        if i % 2 == 0:
            continue
        if i > 7:
            break
        acc += i
    return acc
```

两者在循环外会被拒绝（`break outside of a loop`），在 `par for` 体内同样被拒绝——并行归约下它们没有明确语义。

**`while … else`** 的 `else` 块仅在循环**未经 `break`** 正常结束时执行：

```magic
def main() -> int:
    i: int = 0
    r: int = 0
    while i < 3:
        i = i + 1
    else:
        r = 7          # 会执行：循环正常结束
    return r
```

没有 `for … else`。

用 `elif` 添加其他条件。Magic 按顺序求值，只执行第一个匹配的分支。末尾的 `else` 可省略。`async def` 支持直接返回值的简单分支，但分支内的 `await` 仍有限制（见 [`limitations.md`](limitations.md) §3）。

### 4.7 与 Python 的三处语义偏离

这三处写起来像 Python，行为却不同。写错时得到的是**错误结果**而不是报错，值得记住。

#### `and` / `or` 返回 `bool`，不返回操作数

```magic
# Python 写法 name = given or "anon"
# Magic 中是类型错误：`or` requires bool operands, got str on the left。
name: str = given if str.len(given) > 0 else "anon"
```

两侧操作数都必须是 `bool`，结果永远是 `bool`。`not` 同样是 `bool → bool`，所以 `not 0` 是类型错误，而不是 `true`。

理由是所有权：把操作数限定为 `bool` 使它们成为 Copy 类型，借用检查器因此不必推理「只在短路的一侧被 move」的值。

#### `%` 与 `//` 都是 floor 语义，除法恒等式成立

两者都跟随 Python 而非 C，并且互相一致：

| 表达式 | 结果 | C 会给出 |
|--------|------|----------|
| `-17 // 5` | `-4` | `-3` |
| `-17 % 5` | `3` | `-2` |
| `17 % -5` | `-3` | `2` |

因此 `(a // b) * b + a % b == a` 对所有符号组合都成立。这条恒等式正是关键：floor 的 `//` 搭配 C 式截断的 `%` 会在异号操作数上破坏它，而这类 bug 只在遇到负数输入时才暴露。

注意整数 `/` 是另一回事，它仍然向零截断。

#### `str.len` 数的是字节，不是字符

`str` 是以 NUL 结尾的 UTF-8 **字节**缓冲：

```magic
import str

def main() -> int:
    s: str = "café"
    b: int = str.len(s)         # 5 —— 字节数
    c: int = str.char_len(s)    # 4 —— 字符数
    return b - c
```

| 需求 | 函数 |
|------|------|
| 字节长度 | `str.len` / `str.byte_len` |
| **字符数** | `str.char_len` |
| 按字节下标取字节 | `str.char_at` / `str.byte_at` |
| 按字符下标取字符 | `str.char_str_at` / `str.char_code_at` |

`str.slice` 与 `str.index_of` 同样面向字节，因此在任意偏移处切分可能把一个多字节字符切成两半。`to_lower` / `to_upper` 只处理 ASCII。

这一点不会改：让 `len` 统计字符会静默改变现有代码的含义，而不是明确地报错。

### 4.8 数字与字符串字面量

整数支持三种非十进制进制，且任意位置都可用 `_` 分隔：

```magic
def main() -> int:
    mask: int = 0xFF
    binary: int = 0b1010_0000
    octal: int = 0o755
    big: int = 1_000_000
    wide: int64 = 0xDEAD_BEEF        # 超出 int32，需标注 int64
    ratio: float64 = 1_0.2_5
    return octal
```

字面量的取值仍然决定推断结果：`0xDEAD_BEEF` 放不进 `int32`，把它赋给 `int` 是类型错误。

字符串可用 `"` 或 `'`。**三引号**字符串可跨行，其中的 `#` 是数据而非注释开头；**原始**字符串（`r"…"`）保留反斜杠原样：

```magic
def main() -> int:
    banner: str = """P1 syntax tour
==============="""
    path: str = r"C:\temp\new"      # 不做转义处理
    print(banner)
    print(path)
    return 0
```

支持的转义只有 `\n`、`\t`、`\\`、`\"`、`\'`。其他转义会报错，而不是静默透传。

### 4.9 f-string

`f"…"` 会对 `{expr}` 插值。每个洞都是完整表达式，因此调用、下标、切片都能用；`{{` 与 `}}` 产生字面大括号：

```magic
def describe(label: str, value: int) -> str:
    return f"{label}={value} braces={{kept}}"
```

插值接受 `str`、`bool` 与数值类型。格式说明符（`{x:.2f}`）与转换（`{x!r}`）会**明确报错**而不是被忽略，因此格式化串不会静默丢掉格式。

### 4.10 切片与列表推导式

列表与字符串都支持 `xs[start:stop:step]`，三部分都可省略，负下界从末尾计数，语义与 Python 一致：

```magic
def main() -> int:
    xs: list[int] = [10, 20, 30, 40, 50]
    head: list[int] = xs[:2]        # [10, 20]
    tail: list[int] = xs[-2:]       # [40, 50]
    strided: list[int] = xs[::2]    # [10, 30, 50]
    return len(head) + len(tail) + len(strided)
```

切片是**拷贝**，写结果不会影响源列表。步长为 0 或负数会抛 `ValueError`。字符串切片行为一致，并且和 `str` 的其他 API 一样按字节索引。

列表推导式支持一个 `for` 子句加一个可选 `if`：

```magic
def main() -> int:
    xs: list[int] = [1, 2, 3, 4, 5]
    doubled: list[int] = [x * 2 for x in xs]
    odd: list[int] = [x for x in xs if x % 2 == 1]
    squares: list[int] = [i * i for i in range(4)]
    return len(doubled) + len(odd) + len(squares)
```

不支持：第二个 `for` 子句、第二个 `if`、元素本身是列表的推导式、解构目标。字典与集合推导式也没有，因为语言里没有 `{...}` 字面量语法。见 [`limitations.md`](limitations.md) §10。

---

## 5. 函数

### 5.1 定义与返回

```magic
def add(a: int, b: int) -> int:
    return a + b

def main() -> int:
    return add(2, 3)
```

### 5.2 借用参数 `ref` / `mut`

避免 Move 类型被移动出去，使用借用：

| 前缀 | 含义 |
|------|------|
| `ref` | 共享借用（只读） |
| `mut` | 可变借用 |
| （无） | 按值移动（Move 类型会转移所有权） |

```magic
def show(ref s: str) -> int:
    return __strlen(s)

def push_one(mut xs: list) -> None:
    append(xs, 1)

def main() -> int:
    msg: str = "hello"
    xs: list = [10]
    push_one(xs)
    return show(msg) + __strlen(msg) + xs[0]
```

### 5.3 函数指针（first-class function）

```magic
def double(x: int) -> int:
    return x + x

def apply(f: fn(int) -> int, x: int) -> int:
    return f(x)

def main() -> int:
    fp: fn(int) -> int = double
    return apply(fp, 7) + (fp)(3)
```

- 类型写法：`fn(int, int) -> int`
- 取函数地址：`fp = add`（函数名即值）
- 间接调用：`fp(1, 2)` 或 `(fp)(1, 2)`
- 可用 `type IntFn = fn(int) -> int` 定义别名

闭包使用 `=>`。每个实例有独立的捕获环境，因此同一个函数返回的多个闭包可以持有不同的值：

```magic
def offset(base: int, step: int) -> fn(int) -> int:
    return fn(x: int) => base + step * x

def main() -> int:
    inc: fn(int) -> int = offset(10, 2)
    return inc(5)
```

标量和 `Copy` 记录按值复制，`str` 保存快照，`Rc` 和 `Arc` 保留引用。列表、普通类实例等拥有值会移入环境，原绑定不能再使用；每次调用可以借用这些捕获。`Copy` 和离开作用域时的释放语义见 [`traits.md`](traits.md#37-copy-与-drop)。

### 5.4 默认参数、关键字实参与 `*args`

参数可带默认值；无默认值的参数不能排在有默认值的参数之后：

```magic
def describe(label: str, value: int, width: int = 8) -> str:
    return f"{label}={value} (w{width})"
```

调用方可以省略尾部的默认参数，也可以按名传参。关键字实参会被重排到位置槽，因此运行时看的是**声明顺序**，而不是调用顺序：

```magic
def main() -> int:
    print(describe("mask", 255))                   # width = 8
    print(describe("mask", 255, width=4))
    print(describe(label="sum", value=10))
    return 0
```

位置实参不能排在关键字实参之后。同一参数传两次、或指定不存在的参数名，都是编译错误。

`*args` 收集其余位置实参。它必须是最后一个参数，且必须标注**元素**类型：

```magic
def total(*values: int) -> int:
    sum: int = 0
    for value in values:
        sum += value
    return sum

def main() -> int:
    return total(1, 2, 3, 4)      # 10
```

它不是真正的变参 ABI：`*values: int` 被编译成单个 `values: list[int]` 参数，`total(1, 2)` 被编译成 `total([1, 2])`。因此 `extern fn` 无法使用 `*args`。

**限制**：默认参数与 `*args` 支持自由函数与 `__init__`，但不支持其他方法——调用点必须在类型检查之前就能解析，而那时方法的接收者类型尚未确定。见 [`limitations.md`](limitations.md) §14。

---

### 宏与编译期常量

用顶层 `macro` 定义模板，并用 `!` 调用。表达式模板写在定义同一行，
语句模板写成缩进块。块宏只能作为独立语句调用。

```python
macro twice(x): x + x

macro increment(dst, by):
    tmp: int = by
    dst = dst + tmp

def tick() -> void:
    print("tick")

def main() -> int:
    tmp: int = 40
    value: int = 0
    increment!(value, tmp)
    swap!(tmp, value)
    assert_eq!(tmp, 40)
    times!(2 + 3, tick())
    print(type_of!(2 + 3))  # int
    return twice!(comptime!(10 + 11))
```

`increment!` 中的 `tmp` 不会遮蔽调用方的 `tmp`；`dst` 明确写回调用方变量。
`assert_eq!` 在比较失败时抛出 `ValueError`，消息包含两个操作数的表达式。
`swap!` 要求两个可赋值的变量。`times!` 折叠非负 `int` 次数并重复执行
返回 `void` 的动作，不会在编译期执行动作。`comptime!` 折叠标量常量；
`type_of!` 返回类型名字符串，不是 `type` 值。REPL 支持宏的定义和调用，
输入多行定义时用空行结束。作用域和求值规则见 [RFC 007](rfcs/007-hygienic-macros.md)。

## 6. 所有权与借用

Magic 对 **Move 类型**（`str`、`list`、类实例）实行 Rust 风格**单所有者**模型；**Copy 类型**（数值、`bool`、`type` 等）按位复制。

### 6.1 Move 语义

赋值、传参、返回、`str + str`、写入字段等操作可能**移动**堆资源：

```magic
def take(s: str) -> int:
    return __strlen(s)

def main() -> int:
    a: str = "hi"
    b: str = a        # a 的所有权移给 b
    return take(b)
```

### 6.2 块级借用绑定

```magic
def demo() -> int:
    s: str = "h" + "i"
    if 1:
        ref y: str = s    # s 在 y 存活期间不可再 move
        _ = __strlen(y)
    t: str = s            # 块结束，借用失效，s 可再次 move
    return __strlen(t)
```

### 6.3 共享所有权 `Rc` / 弱引用 `weak`

```magic
class Node:
    value: int
    def __init__(self, v: int) -> None:
        self.value = v
    def get(self) -> int:
        return self.value

def main() -> int:
    a: Rc[Node] = Node(10)
    b: Rc[Node] = a
    return a.get() + b.get()
```

- `weak[T]` 须用 `__rc_upgrade(w)` 升级后才能使用。
- 编译器检测 **Rc 强引用环**（可用 `--allow-rc-cycles` 降级为警告）。

### 6.4 常见编译错误与修复

**use-after-move**（移动后再次使用）：

```magic
# 错误示例 — 编译失败
def main() -> int:
    s: str = "hi"
    t: str = s
    return __strlen(s)    # line N: use-after-move
```

修复：在移动前用完 `s`，或使用 `ref` 借用、或 `Rc` 共享。

**移动借用参数**：

```magic
# 错误：def bad(ref s: str) -> int: t: str = s  # move shared-borrow parameter
```

**spawn 未 join**：

```magic
# 错误：def main() -> int: t = spawn work(0); return 0  # must be joined
```

修复：调用 `t.join()`，或把 `spawn` 放在 `parallel:` 块内自动 join。

**借用冲突**：

```
borrow bindings are active for 's'
```

修复：缩小 `ref`/`mut` 绑定块的作用域，或先结束借用再 move。

### 6.5 自定义析构

具体类可以用 `impl Drop` 定义 `def drop(mut self) -> None`，在自有字段释放前关闭资源或记录日志。移动值不会触发析构，而是把责任交给新所有者，例如持有该值的列表。自定义析构与 `Copy` 互斥。示例和引用计数语义见 [`traits.md`](traits.md#37-copy-与-drop)。

---

## 7. 类与结构

```magic
class Point:
    x: int
    y: int

    def __init__(self, x: int, y: int) -> None:
        self.x = x
        self.y = y

    def sum(self) -> int:
        return self.x + self.y

def main() -> int:
    p = Point(3, 4)
    return p.sum()
```

- 支持**单继承**：`class Dog(Animal): pass`
- 方法第一个参数为 `self`；可用 `ref self` / `mut self`
- 含 **borrow 字段**的类有 v1 限制：只能在 `__init__` 中从 owning 形参赋值，且实例不能作为返回值

---

## 8. 泛型

### 8.1 泛型函数与类

```magic
def identity[T](x: T) -> T:
    return x

class Box[T]:
    value: T
    def __init__(self, v: T) -> None:
        self.value = v
    def get(self) -> T:
        return self.value

def main() -> int:
    return identity(42) + Box(10).get()
```

编译器按用法**单态化**（如 `identity__int`、`Box__int`）。

### 8.2 多类型参数与显式实例化

```magic
class Pair[K, V]:
    key: K
    val: V
    def __init__(self, k: K, v: V) -> None:
        self.key = k
        self.val = v

def main() -> int:
    p = Pair[int, int](1, 2)
    return p.key + p.val
```

### 8.3 嵌套泛型

```magic
class Nest[T]:
    items: list[T]
    def __init__(self) -> None:
        self.items = []
    def push(self, v: T) -> None:
        append(self.items, v)

def main() -> int:
    n = Nest[int]()
    n.push(10)
    return n.items[0]
```

### 8.4 标准库泛型集合

```magic
from collections import HashMap

def main() -> int:
    weights: HashMap[str, float64] = HashMap[str, float64]()
    weights.set("apple", 1.5)
    weights.set("pear", 2.5)
    if weights.get("apple") > 1.0:
        return weights.len()
    return 0
```

映射的键和值、集合元素均可使用字符串、布尔值、浮点数或任意内建位宽的整数。`set` 和查询方法借用字符串实参；映射保存自己的拷贝，`get` 返回独立的字符串。键不存在时，`get` 返回对应值类型的零值、`false` 或空字符串；用 `has` 区分键不存在与存入了默认值。浮点键将 `-0.0` 与 `0.0` 视为同一个键，所有 NaN 也视为同一个键。

---

## 9. 错误处理

### 9.1 try / except / finally

```magic
def safe_div(a: int, b: int) -> int:
    try:
        return a / b
    except:
        return -1

def main() -> int:
    return safe_div(10, 0)
```

### 9.2 类型化 except 与 raise

内置/用户异常类型：

```magic
def main() -> int:
    try:
        x = 1 / 0
    except ZeroDivisionError:
        return 2
    except:
        return 0
    return 0
```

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

`raise` 可带表达式：`raise 42` 或 `raise ValueError(7)`。

### 9.3 errors 模块（Result 风格）

```magic
import errors

def main() -> int:
    ok: errors.ResultInt = errors.ok_int(42)
    if ok.ok:
        return ok.value
    return 0
```

`errors` 提供 `ResultInt` / `ResultStr` 与 `ok_*` / `err_*` 构造器，用于显式错误值（非异常路径）。

---

## 10. 并发

> 线程相关 JIT 运行需要 **gcc** 链接 `magic_thread.c` 等 native 运行时。

### 10.1 spawn 与 join

```magic
def sq(n: int) -> int:
    return n * n

def main() -> int:
    t1 = spawn sq(10)
    t2 = spawn sq(20)
    return t1.join() + t2.join()
```

`spawn expr` 返回 **`JoinHandle`**，必须 **`join()`**，或在 `parallel:` 块中自动 join。

可以传入多个位置实参，如 `spawn work(3, "label", xs)`，也可以启动零参数闭包，如 `spawn fn() => base + step`。`spawn` 移走拥有的实参、复制标量、保留 `Arc` 引用。借用实参和非 `Send` 捕获（含 `Rc`、`weak`）会被拒绝。

`join()` 返回 `int`：工作线程有未捕获的 Magic 异常时返回 `-1`，但正常结果也可以是 `-1`。用 `h.join_status()` 区分：`0` 成功、`1` 工作线程失败、`2` 尚未 join、`3` 工作线程未能启动（此时 `join()` 同样返回 `-1`）。join 后仍可读取状态，异常本身不跨线程传递。`thread` 的原始接口行为不变。

### 10.2 par for（并行归约）

```magic
def main() -> int:
    xs: list[int] = [1, 2, 3, 4, 5]
    total: int = 0
    par for x in xs:
        total = total + x * x
    return total
```

循环体须为可并行归约的形式（编译器生成 `__par_for_sum_*` 等）。

### 10.3 parallel: 结构化块

```magic
def work(n: int) -> int:
    return n * n

def main() -> int:
    parallel:
        _: JoinHandle = spawn work(3)
        _: JoinHandle = spawn work(4)
    return 1
```

块结束时**自动 join** 尚未 join 的 `JoinHandle`。需要处理工作线程失败时，在块内显式 join 并读取状态。

### 10.4 Arc、Channel、Mutex

**Arc**（原子引用计数，可跨线程 Send）：

```magic
class Counter:
    count: int
    def __init__(self, n: int) -> None:
        self.count = n

def main() -> int:
    shared: Arc[Counter] = Counter(0)
    clone: Arc[Counter] = shared
    return clone.count
```

`Rc[T]` **不能**传入 `spawn`（非 Send）；跨线程共享请用 `Arc[T]`。

**Channel**（底层 intrinsics）：

```magic
def main() -> int:
    ch: int64 = __chan_new(int64(8))
    _: int = __chan_send(ch, int64(21))
    v: int64 = __chan_recv(ch)
    __chan_close(ch)
    return int32(v)
```

**Mutex**：`__mutex_new` / `__mutex_lock` / `__mutex_unlock` / `__mutex_free`。

`import thread` 提供更高层包装（如 `thread.spawn_raw`）。

---

## 11. async / await

Async MVP 已实现状态机 lowering 与 `asyncio` 模块基础 API。

### 11.1 基本用法

```magic
import asyncio

async def work() -> int:
    _: int = await asyncio.sleep_ms_async(30)
    return 42

def main() -> int:
    return asyncio.run(work())
```

也可手动驱动任务：

```magic
async def half(n: int) -> int:
    return n / 2

async def main_async() -> int:
    x: int = await half(10)
    return x

def entry() -> int:
    t = main_async()
    while t.poll() == 0:
        pass
    return t.get()
```

### 11.2 gather

```magic
import asyncio

async def fetch(n: int) -> int:
    _: int = await asyncio.sleep_ms_async(5)
    return n * 10

async def main_async() -> int:
    combined = asyncio.gather(fetch(2), fetch(3))
    xs: list[int] = await combined
    return xs[0] + xs[1]

def entry() -> int:
    return asyncio.run(main_async())
```

`gather` 是**真并发**的：编译器会合成一个任务，每轮同时轮询两个子任务，两者都完成后立即返回，并报告首个错误。它限制为**恰好两个**可等待对象，结果固定为 `list[int]`。

### 11.3 当前限制（务必知晓）

| 限制 | 说明 |
|------|------|
| **只支持直线体** | `async def` 的函数体如果含 `while`、`for`，或含赋值的 `if`，编译会失败，通常给出 `Operands must be the same type`、`undefined variable` 这类底层信息。`await` 必须出现在函数体顶层，不能嵌在块内。见 [`limitations.md`](limitations.md) §3 |
| **`await` 不能在 `try` 内** | 编译报错：`await inside try is not supported in async MVP` |
| **同一循环内 `await` + `break`/`continue`** | 明确拒绝，而不是错误编译 |
| **`asyncio.gather` 的形态** | 并发，但恰好两个可等待对象、结果固定 `list[int]`；子任务返回 `-1` 会被当成失败，因为 `-1` 是错误哨兵 |
| **async executor（C-R1）** | `run_in_executor(f, x)` 可用，提交到 C 线程池；线程池规模不可配置 |
| **非阻塞 I/O（C-B3）** | 部分实现：reactor poll 与 async socket `connect`/`read`/`write`。`accept_async` 只能显式 `poll()` 驱动，不能 `await` |

---

## 12. 标准库导览

全部 32 个模块位于 `magic/stdlib/`，通过 **`import 模块名`** 使用。完整 API 见 [`stdlib.md`](stdlib.md)，其中包括按块递增分配的 [`arena`](stdlib.md#arena)。

> **近期行为变更。** 三处 stdlib 修复会改变原本能跑的代码的结果：
>
> - `str.index_of` 现在返回匹配的**起始**下标。此前返回 `start + len(needle) - 1`，因此 `str.index_of("abcabc", "ca")` 曾返回 `3`，现在返回 `2`。
> - `datetime.format(dt, fmt)` 现在**会遵循 `fmt`**。此前它完全忽略该参数，总是输出 `YYYY-MM-DD HH:MM:SS`。
> - `random` 的模块级生成器改为 **Wichmann-Hill**（此前是 C `rand`），因此同一个种子产生的序列不同了——但现在跨平台稳定。

### 12.1 模块速查

| 模块 | 用途 |
|------|------|
| `math` | 整数数学（`gcd` `pow` `abs` …） |
| `str` | 字符串（`len` `concat` `eq` …） |
| `list` | `list[int]` 算法（`sum` `reverse` …） |
| `convert` | 类型转换 |
| `collections` | Deque、Map、Set、Heap、HashMap、LinkedList、BST 等 |
| `json` / `csv` | 序列化 |
| `file` / `fs` | 文件与目录 |
| `datetime` / `time` / `timezone` | 时间 |
| `os` / `sys` | 环境变量、argv、退出 |
| `random` / `hashlib` / `base64` | 随机与哈希 |
| `logging` | 简单日志 |
| `algo` | 排序、搜索等 |
| `path` / `url` | 路径与 URL |
| `io` | `println` 等 |
| `thread` / `asyncio` | 并发 |
| `socket` / `subprocess` / `requests` | 网络与进程（native，部分需 gcc） |
| `struct` / `test` / `errors` | 二进制布局、测试辅助、Result |

**约束**：stdlib 模块内**不能**直接调用同模块兄弟函数；用户代码通过 `import` 正常调用。

### 12.2 常用示例

**math + str + list**（见 `examples/stdlib_tour.magic`）：

```magic
import math
import str
import list

def main():
    g: int = math.gcd(12, 8)
    rep: str = str.repeat("ab", 2)
    xs: list[int] = [1, 2, 3, 4]
    return g + str.len(rep) + list.sum(xs)
```

**json**：

```magic
import json
import str

def main():
    v: json.JsonValue = json.loads("42")
    s: str = json.dumps(v)
    return str.eq(s, "42")
```

**file 读写**：

```magic
import file
import str

def main():
    f: file.File = file.open("out.txt", "wb")
    _: int = file.write(f, "hello")
    _: int = file.close(f)
    r: file.File = file.open("out.txt", "rb")
    body: str = file.read_all(r)
    _: int = file.close(r)
    return str.eq(body, "hello")
```

**hashlib**：

```magic
import hashlib
import str

def main():
    digest: str = hashlib.md5("abc")
    expected: str = "900150983cd24fb0d6963f7d28e17f72"
    return str.eq(digest, expected)
```

**datetime**：

```magic
import datetime
import str

def main():
    dt: datetime.DateTime = datetime.from_epoch(int64(946684800))
    s: str = datetime.format(dt, "%Y-%m-%d %H:%M:%S")
    return str.eq(s, "2000-01-01 00:00:00")
```

**sys.argv**：

```magic
import sys

def main():
    args: list[str] = sys.argv()
    return sys.argc()
```

底层亦可使用 intrinsics：`__argv()`、`__argc()`（AOT 时由 C 运行时填充）。

---

## 13. 包管理 mago

mago 管理 **`mago.toml`** 项目、**`mago.lock`** 锁文件与 **`.mpg`** 分发包。

### 13.1 mago.toml

```toml
name = "my-app"
version = "0.1.0"
entry = "src/main.magic"

[dependencies]
greet = "0.1.0"
# greet = { path = "../greet-lib" }

[native]
myext = "csrc/myext.c"
```

### 13.2 常用工作流

```bash
mago init my-app
mago add greet 0.1.0
mago install
mago run
mago build -o my-app
mago publish          # 生成 my-app-0.1.0.mpg
mago install pkg.mpg  # 安装到 ~/.magic/packages/
```

亦可通过 `python -m magic mago ...` 调用。

### 13.3 依赖与命名空间

应用入口示例（`examples/mago/demo-app`）：

```magic
import greet

def main():
    return greet.hello()
```

包内子模块导入：`import greet__format`（包名与模块名以 `__` 连接）。详见 [`mago.md`](./mago.md)。

---

## 14. 工具链

### 14.1 magic lint

```bash
python -m magic lint src/main.magic
```

检查项包括：`unused-variable`、`unused-import`、`shadowed-name`、`unreachable-code`、`empty-except`、`naming-convention` 等。
在顺序执行的代码中，`use-after-move` 会标出确定发生移动后的读取（包括再次作为赋值右值），`borrowed-value-store` 会标出将借用参数存为拥有值的写法。Linter 不会从未知函数调用或条件分支推断移动。

### 14.2 magic fmt

```bash
python -m magic fmt src/main.magic          # 打印格式化结果
python -m magic fmt src/main.magic --write  # 写回文件
```

格式化器支持表达式宏、块宏和 `name!(...)` 调用，不展开宏；独立注释保留原来的嵌套层级。遇到不支持的语法、行内注释或无法稳定格式化的结果时，保留原文。

### 14.3 LSP（VS Code）

从本地 `.vsix` 安装官方扩展（见 [README VS Code 小节](../README_ZH.md)）：

```bash
pip install -e .
cd editors/vscode && npm install && npm run compile && npx @vscode/vsce package
# VS Code → 扩展 → 从 VSIX 安装… → magic-0.5.0.vsix
```

打开 `.magic` 文件后会自动启动语言服务器（`python -m magic.lsp`）。

也可手动启动服务器：

```bash
python -m magic lsp
# 或 magic-lsp
```

**设置**（VS Code）：

| 设置 | 说明 |
|------|------|
| `magic.pythonPath` | 已安装 `magic` 的 Python（空则自动探测 `.venv` / PATH） |
| `magic.lspModule` | `python -m` 模块名（默认 `magic.lsp`） |
| `magic.trace.server` | LSP 跟踪：`off` / `messages` / `verbose` |
| `magic.build.debug` | 为 **Magic: Build File** 传入 `--debug`（默认 `false`） |

命令面板可执行 **Magic: Run File**（Ctrl+Alt+R）、**Magic: Build File**（Ctrl+Alt+B）和 **Magic: Restart Language Server**。macOS 上使用 Cmd 代替 Ctrl。

**能力**（stdio JSON-RPC）：

| 能力 | 支持 |
|------|------|
| `textDocument/publishDiagnostics` | 打开/编辑时类型与所有权诊断 |
| `hoverProvider` | 悬停类型/签名 |
| `completionProvider` | 补全关键字、符号、标准库模块名及成员 |
| `definitionProvider` | 跳转到本地定义、导入名称或模块成员，支持别名 |
| `documentSymbolProvider` | 大纲显示函数、类、枚举、trait、常量和类型别名 |
| `workspaceSymbolProvider` | 按不区分大小写的部分名称搜索顶层声明，包括未打开的 `.magic` 文件 |

### 14.4 DAP 调试（VS Code）

安装官方扩展后，在 `.magic` 文件上按 **F5**（调试类型 `magic`，默认 `program: "${file}"`）。

手动启动适配器：

```bash
python -m magic dap
# 或 magic-dap
```

- 需要 **GDB** 和 GCC 等原生链接工具。适配器构建带 DWARF 的非优化可执行文件，并通过 GDB/MI 调试。
- 已验证断点报告 GDB 实际绑定的行，可能与请求行不同。缺失或待绑定的位置保持未验证，不会回退到 `main`。
- 启动前或没有 GDB 时，适配器能从源码提供候选语句行，但无法验证。导入模块和宏展开的行映射仍有限；不支持 JIT 调试。
- 在**调试控制台**查看启动及后端状态。

---

## 15. 常用编程案例

以下均为完整可运行程序（保存为 `.magic` 后 `python -m magic file.magic`）。

### 15.1 读写文件

```magic
import file
import str

def main():
    path: str = "greeting.txt"
    w: file.File = file.open(path, "wb")
    _: int = file.write(w, "Hello, file\n")
    _: int = file.close(w)
    r: file.File = file.open(path, "rb")
    content: str = file.read_all(r)
    _: int = file.close(r)
    print(content)
    return str.eq(content, "Hello, file\n")
```

### 15.2 解析 JSON

```magic
import json
import str

def main():
    raw: str = "\"Magic\""
    v: json.JsonValue = json.loads(raw)
    out: str = json.dumps(v)
    return str.eq(out, "\"Magic\"")
```

### 15.3 计算 MD5

```magic
import hashlib
import str

def main():
    d: str = hashlib.sha256("hello")
    return __strlen(d)
```

### 15.4 并行求平方和

```magic
def square(x: int) -> int:
    return x * x

def main() -> int:
    xs: list[int] = [1, 2, 3, 4, 5]
    total: int = 0
    par for x in xs:
        total = total + square(x)
    return total
```

### 15.5 生产者-消费者（Channel + 线程）

```magic
def producer(ch: int64) -> int:
    _: int = __chan_send(ch, int64(100))
    return 0

def consumer(ch: int64) -> int:
    v: int64 = __chan_recv(ch)
    return int32(v)

def main() -> int:
    ch: int64 = __chan_new(int64(4))
    fp: fn(int64) -> int = producer
    h: int64 = __thread_spawn(fp, ch)
    result: int = consumer(ch)
    _: int64 = __thread_join(h)
    __chan_close(ch)
    return result
```

### 15.6 async 顺序任务

```magic
import asyncio

async def step(name: int) -> int:
    _: int = await asyncio.sleep_ms_async(10)
    return name * 2

async def pipeline() -> int:
    a: int = await step(1)
    b: int = await step(a)
    return b

def main() -> int:
    return asyncio.run(pipeline())
```

### 15.7 HashMap 词频计数

```magic
import collections
from collections import HashMap

def main() -> int:
    words: list[str] = ["a", "b", "a", "c", "a"]
    m = HashMap[str, int]()
    i: int = 0
    while i < len(words):
        w: str = words[i]
        if m.has(w) == 1:
            m.set(w, m.get(w) + 1)
        else:
            m.set(w, 1)
        i = i + 1
    return m.get("a")
```

### 15.8 简单 CLI（argv）

```magic
def main() -> int:
    args: list[str] = __argv()
    if len(args) < 2:
        return 1
    print(args[1])
    return 0
```

运行 AOT 可执行文件：`./cli hello`（`args[0]` 为程序名，`args[1]` 为第一个参数）。

JIT 模式下 `__argv()` 默认映射 **Python 的 `sys.argv`**（即 `python -m magic cli.magic hello` 中 `hello` 为 `args[1]`）。

### 15.9 构建并运行原生程序

```bash
python -m magic build hello.magic -o hello
./hello
```

```magic
def main():
    print("native binary")
    return 0
```

---

## 16. 已知限制与路线图

> 完整且经实测的清单——含每条限制**实际产生的报错信息**与绕行方案——见 **[`limitations.md`](limitations.md)**。下表只是摘要。

`elif` 已可用；从文件编译时也会保留 `enum`、`trait`、`impl`、`unsafe impl` 和 `type` 别名。见 [`limitations.md`](limitations.md) §1–2。

| 领域 | 现状 |
|------|------|
| `async` 函数体 | **仅支持直线体**——不能有 `while`、`for`、含赋值的 `if`；`await` 只能在函数体顶层。[§3](limitations.md) |
| `asyncio.gather` | 并发 poll，但恰好两个可等待对象、结果固定 `list[int]`；`-1` 是错误哨兵。[§4](limitations.md) |
| `await` in `try` | **禁止** |
| Async executor（C-R1） | **已实现**——`asyncio.run_in_executor` 提交到 C 线程池 |
| 非阻塞 I/O（C-B3） | **部分**——async socket MVP + reactor poll（`__poll_wait_ms`） |
| Poll 后端 | **WSAPoll**（Windows）/ **poll**（Unix）；IOCP/kqueue 留在后端接缝之后 |
| 闭包 | 可重复调用的闭包只能借用已移入的捕获；普通仿射借用不能逃逸。[§5](limitations.md) |
| `spawn` | 只允许 `Send` 实参和捕获；`join()` 返回 `int`。[§6](limitations.md) |
| `par for` | 只接受 `acc = acc + <expr>` 形态；没有并行 map。[§7](limitations.md) |
| `Channel` | 只能传 `int64` |
| 泛型 `HashMap`/`Set` | 支持所有内建哈希与相等类型；暂不支持自定义类型和迭代。[§9](limitations.md) |
| 列表推导式 | **已实现**，一个 `for` 加一个可选 `if`；不支持嵌套与多子句形态。[§10](limitations.md) |
| 切片 | 列表与字符串都**已实现**，含负下界与步长 |
| 嵌套 ADT | **已实现**——`Option[Result[…]]` 与 ADT payload 均可用。[§11](limitations.md) |
| 运算符重载 | **已实现**，覆盖 `Add` `Sub` `Mul` `Div` `Neg` `Ord` `Index`；`==` 走 `impl Ord` 的 `cmp`。`%`、`**` 与位运算没有对应 trait。[§12](limitations.md) |
| 宏与编译期求值 | **MVP**——支持局部绑定卫生的表达式与语句模板；编译期只支持标量折叠和类型名。[§13](limitations.md) |
| 全局状态 | **已实现**——`const`、`static`，以及 `static mut`（它不受借用检查跟踪，因此每次读写都必须位于 `unsafe:` 块内） |
| 方法上的默认参数 / `*args` | 仅自由函数与 `__init__`。[§14](limitations.md) |
| f-string 格式说明符 | 明确报错，不会被忽略。[§15](limitations.md) |
| `str` 语义 | `len` 是**字节**数；字符数用 `char_len`。[§16](limitations.md) |
| JSON 复合值 | 数组与对象存为**原始 JSON 文本**；只有标量可用。[§17](limitations.md) |
| `requests` | 支持 GET、POST、自定义 header 与超时；**HTTPS 仅在构建时带 TLS 后端时可用**——请检查 `requests.tls_available()`。[§19](limitations.md) |
| `--no-ownership-check` | **完全**关闭内存安全。它会在 stderr 警告、在模块中埋入标记，并在构建摘要中报告。[§22](limitations.md) |
| DAP | 依赖 gdb；断点 `verified`/行号可能不准 |
| `LinkedList` / `BST` | **list 后备实现**，非真 Rc 节点（见 `collections.magic` 注释） |
| stdlib 模块内 | 兄弟函数不可互调，请用 `private def` |
| 用户 `enum` / `match` / `trait` | **RFC 001–002 已实现**（ADT enum、约束、多方法 dyn、coherence）——但受上述合并器限制约束 |
| Send / Sync / `unsafe` | **RFC 003**——结构化检查、`!Send` 字段、`unsafe fn`、`unsafe:` 块 |
| `extern fn` | **RFC 004**——声明 + ABI 白名单；不支持 `*args` |
| Unicode | 经 `text.grapheme_*` 与 `str.char_*` 提供 **grapheme MVP**；完整 Unicode API 仍在演进 |

1.0 规划特性（Gen1–Gen3）与验收清单见 [语言规范](language_spec.md) 与 [路线图](roadmap.md)。

---

## 17. 常见问题 FAQ

### Q: JIT 报错找不到 `main`？

定义 `def main():`，或添加顶层语句，或使用 `--fn 函数名`。

### Q: `use-after-move` 是什么？

Move 类型（如 `str`）赋值/传参后原变量失效。用 `ref` 借用、复制数据，或改用 `Rc`/`Arc`。

### Q: 为什么 `spawn` 报错 must be joined？

每个 `JoinHandle` 必须 `join()`，或写在 `parallel:` 块里。

### Q: 同文件里两个函数不能互相调用？

**用户代码可以**。限制针对 **stdlib 模块内部**实现：模块内函数不能调用同模块另一个导出函数，需 inline 或 intrinsics。

### Q: 整数函数返回值当语句写 `math.gcd(1,2)` 报错？

返回 `int` 的函数调用不能作为裸表达式语句，请写 `_: int = math.gcd(1, 2)` 或放进表达式。

### Q: 需要 float 怎么办？

使用 `float32` / `float64` 及显式转换；`math` 模块主要为 **int32** 设计。

### Q: pixi run 能用吗？

文档与 CI 推荐 **`pip install -e .`** 与 **`python -m pytest`**；pixi 环境可能不稳定，请直接用系统 Python。

### Q: 如何跳过所有权检查（调试用）？

```bash
python -m magic prog.magic --no-ownership-check
```

它会**完全**关闭 use-after-move、double-free、悬垂借用的检查。跳过检查时会在 stderr 打印警告、在生成的模块中埋入 `this build skipped the borrow checker` 标记，并在 `magic build` 的摘要中说明。只在调试会话中使用。

---

## 延伸阅读

- [语言规范](language_spec.md) — 设计目标、优先级表与完整 BNF
- [已知限制](limitations.md) — 实测限制、对应报错与绕行方案
- [路线图](roadmap.md) — Gen1/2/3 里程碑与 1.0 清单
- [错误处理](errors.md) — Result/Option/? 与 try/except
- [Trait 与多态](traits.md) — trait、`dyn`、Send/Sync
- [外部函数接口](ffi.md) — C ABI 与 `extern` 草案
- [类型系统](./types.md)
- [所有权设计](./ownership_design.md)
- [标准库参考](./stdlib.md)
- [AOT 构建](./build.md)
- [mago 包管理](./mago.md)
- [并发规划](./concurrency_plan.md)

---

*本文档示例均来自 `tests/` 与 `examples/` 中可运行用例，并经 `python -m magic` / `python -m pytest` 验证。*
