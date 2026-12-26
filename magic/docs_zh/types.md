[English](../docs/types.md) | **简体中文**

# Magic 数据类型

本文档描述 Magic 语言支持的静态类型、字面量规则、显式转换、严格类型检查、`print` 格式，以及 `type` 元类型。

---

## 1. 类型清单

### 1.1 有符号整数

| 类型 | IR | 位宽 | 范围 |
|------|-----|------|------|
| `int8` | i8 | 8 | −128 … 127 |
| `int16` | i16 | 16 | −32 768 … 32 767 |
| `int32` / `int` | i32 | 32 | −2³¹ … 2³¹−1 |
| `int64` | i64 | 64 | −2⁶³ … 2⁶³−1 |

`int` 是 `int32` 的别名（规范名仍为 `int`，mangling 后缀保持 `int`）。

### 1.2 无符号整数

| 类型 | IR | 位宽 | 范围 |
|------|-----|------|------|
| `uint8` | i8 | 8 | 0 … 255 |
| `uint16` | i16 | 16 | 0 … 65 535 |
| `uint32` | i32 | 32 | 0 … 2³²−1 |
| `uint64` | i64 | 64 | 0 … 2⁶⁴−1 |

### 1.3 浮点

| 类型 | IR | 精度 |
|------|-----|------|
| `float32` | float | 32 位 IEEE 754 |
| `float64` | double | 64 位 IEEE 754 |

### 1.4 布尔、字符、字节

| 类型 | IR | 说明 |
|------|-----|------|
| `bool` | i1 | 真布尔；由比较、`true`/`false` 产生 |
| `char` | i8 (unsigned) | `uint8` 别名，字符码点 |
| `byte` | i8 (unsigned) | `uint8` 别名，原始字节 |

### 1.5 复合与其他

| 类型 | 说明 |
|------|------|
| `str` | 堆字符串 |
| `list[T]` | 同质列表；`list` 无参数时元素默认为 `int` |
| `class` | 用户类 |
| `void` / `None` | 无返回值 |
| `Rc[T]` / `weak[T]` | 引用计数 / 弱引用 |
| `type` | 元类型（见第 6 节） |

---

## 2. 字面量默认类型

| 字面量 | 默认类型 |
|--------|----------|
| 整数 `42` | `int`（`int32`） |
| 浮点 `3.14` | `float64` |
| `true` / `false` | `bool` |
| 字符串 `"hi"` | `str` |

无类型注解的局部变量/形参默认仍为 `int`（`int32`）。

---

## 3. 严格类型规则

Magic 采用**严格类型**：不同数值类型之间**无隐式转换**。

### 3.1 算术 `+ - * /`

- 两操作数必须是**同一数值类型**（`str + str` 字符串连接除外）。
- 结果类型与操作数相同。
- 整数 `/` 在除数为 0 时抛出 `ZeroDivisionError`；浮点 `/` 不检查除零。
- 有符号整数除法向零截断；无符号整数使用无符号除法。

### 3.2 比较 `== != < > <= >=`

- 两操作数必须是**同一类型**（数值、`bool` 或 `type`）。
- 结果类型为 `bool`（i1）。
- 无符号整数比较使用无符号语义；有符号整数使用有符号语义。

### 3.3 跨类型唯一途径：显式转换函数

见第 4 节。混合类型算术/比较在编译期报 `MagicTypeError`。

### 3.4 兼容性放宽（有意保留）

为兼容现有代码，以下场景**非**纯严格：

- `if` / `while` 条件可接受 `int` 真值（非零为真）或 `bool`。
- `bool` 表达式可用于 `-> int` 返回（i1 零扩展到 i32）。

---

## 4. 显式转换函数

语法：`TargetType(expr)`，其中 `TargetType` 为类型名。

| 函数 | 目标类型 |
|------|----------|
| `int8` … `int64` | 有符号整数 |
| `uint8` … `uint64` | 无符号整数 |
| `float32` / `float64` | 浮点 |
| `bool` | 布尔（非零 / 非 0.0 为真） |
| `char` / `byte` | `uint8` 别名 |

内部 lowering（LLVM）：

- 整数间：`trunc` / `sext`（有符号）/ `zext`（无符号）
- 整数 ↔ 浮点：`sitofp` / `uitofp` / `fptosi` / `fptoui`
- 浮点间：`fpext` / `fptrunc`
- `bool(x)`：`x != 0`；`int(bool)`：`zext i1 → i32`

### 示例

```magic
def demo() -> int:
    a: int32 = 100
    b: int64 = int64(a)
    c: float64 = float64(b)
    d: int32 = int32(c)
    u: uint32 = uint32(d)
    return int32(u)
```

---

## 5. `print` 格式

`print(expr)` 按表达式静态类型选择 `printf` 格式串：

| 类型 | 格式 | 说明 |
|------|------|------|
| `int8`/`int16`/`int32`（有符号） | `%d` | 先 sext 到 i32 |
| `uint8`/`uint16`/`uint32` | `%u` | 先 zext 到 i32 |
| `int64` | `%lld` | |
| `uint64` | `%llu` | |
| `float32` / `float64` | `%f` | float32 提升为 double |
| `bool` | `%d` | 0 或 1 |
| `str` | `%s` | |
| `type` | `%s` | 经类型名表打印名称 |

---

## 6. `type` 元类型

### 6.1 运行时表示

- `type` 值为 `i32` **type_id**，全局类型名表将 id 映射为字符串。
- 原始类型 id 从 256 起固定分配；用户类 id 从 1 起按程序注册。

### 6.2 一等类型值

类型名出现在**值位**时求值为 type_id 常量：

```magic
t: type = int32
print(t)          # 打印 "int32"
if t == int32:
    print(1)
```

消歧：类型名后紧跟 `(` 视为转换/构造调用，否则为 `type` 值。

### 6.3 反射

```magic
x: int32 = 10
print(type(x))    # "int32"
print(typeid(type(x)))  # 260（int32 的 type_id）
```

### 6.4 类型别名

```magic
type MyInt = int32
type Alias = MyInt

def f(x: Alias) -> int:
    return x
```

别名在 typecheck/parse 阶段展开，零运行时开销。

### 6.5 `isinstance`

- **非 class** 或静态可判定：编译期折叠为 `true`/`false` 常量。
- **class 实例**：对象头含隐藏 `type_id`；沿 MRO 动态判定继承关系。

```magic
class Animal:
    pass
class Dog(Animal):
    pass

def check(d: Dog) -> int:
    if isinstance(d, Animal):
        return 1
    return 0
```

---

## 7. `list[T]` 与数值类型

列表元素槽为 i64 宽，按元素类型编解码：

- 有符号整数：`sext` / `trunc`
- 无符号整数：`zext` / `trunc`
- `float64`：`bitcast` i64 ↔ double
- `float32`：zext/trunc + bitcast

```magic
def sum_int64() -> int:
    xs: list[int64] = [int64(1), int64(2)]
    xs[0] = int64(10)
    return int32(xs[0] + xs[1])
```

---

## 8. 示例程序

```magic
def main() -> int:
    a: uint32 = uint32(200)
    b: int8 = int8(a)          # trunc → -56
    c: float64 = float64(a)
    d: bool = a > uint32(100)

    xs: list[float64] = [1.5, 2.5]
    total: float64 = xs[0] + xs[1]

    print(a)                   # %u
    print(int64(9000000000))   # %lld
    print(total)               # %f
    print(type(xs))            # list

    if d and bool(b):
        return int32(total)
    return 0
```

---

## 9. 已知限制 / 后续工作

| 限制 | 说明 |
|------|------|
| JIT/main 返回值 ABI | 顶层入口返回值仍为 `int32`；其他数值类型需 `int32(...)` 包装返回 |
| 超大 `int64` 字面量 | 字面量先解析为 i32 再 sext；安全大值请用 `int64(1000000000)` 等形式 |
| `%` / `//`、位运算 | 不在本次数值矩阵范围；取模仍用 `math.mod`（int32） |
| `if`/`while` int 真值 | 见 §3.4，非纯严格模式 |
| `char`/`byte` | 8 位无符号别名；与字符串交互仍通过 `__char_at` / `__chr` |

---

## 10. 相关文档

- 所有权与 Copy 类型集合：[`ownership_design.md`](./ownership_design.md)
- 标准库：[`stdlib.md`](./stdlib.md)
- 构建与运行：[`build.md`](./build.md)
