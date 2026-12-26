# Magic Cookbook（1.0 草案）

场景化示例，另见 [`guide.md`](guide.md) 与 [`limitations.md`](limitations.md)。

## 运算符、字面量与控制流

```magic
const MASK: int = 0xFF

def classify(n: int) -> str:
    # 条件表达式 + 短路逻辑。`and` 要求 bool 操作数并返回 bool，
    # 不会像 Python 那样返回操作数之一。
    return "zero" if n == 0 else "fizz" if n != 0 and n % 3 == 0 else "other"

def loop_tour() -> int:
    acc: int = 0
    for i in range(10):
        if i % 2 == 0:
            continue
        if i > 7:
            break
        acc += i
    n: int = 0
    while n < 3:
        n += 1
    else:
        acc *= 2          # 仅在循环未被 break 时执行
    return acc

def main() -> int:
    packed: int = 0b1010_0000 | 0o17 & MASK
    banner: str = """多行
字面量"""
    raw: str = r"a raw \n stays literal"
    print(banner)
    print(raw)
    print(f"packed={packed} loops={loop_tour()} braces={{kept}}")
    print(classify(9))
    return 0
```

覆盖每个优先级层级与全部切片形态的完整导览见 `examples/p1_syntax_tour.magic`。

## 默认参数、关键字实参与变参

```magic
def describe(label: str, value: int, width: int = 8) -> str:
    return f"{label}={value} (w{width})"

def total(*values: int) -> int:
    sum: int = 0
    for value in values:
        sum += value
    return sum

def main() -> int:
    print(describe("mask", 255))
    print(describe("mask", 255, width=4))
    print(describe(label="sum", value=total(1, 2, 3, 4)))
    return 0
```

## 异步并发

```magic
import asyncio

async def fetch(n: int) -> int:
    _: int = await asyncio.sleep_ms_async(10)
    return n * 2

async def go() -> int:
    xs: list[int] = await asyncio.gather(fetch(1), fetch(2))
    return xs[0] + xs[1]

def entry() -> int:
    return asyncio.run(go())
```

`gather` 会并发轮询两个子任务，但只接受**恰好两个**可等待对象，且结果固定为 `list[int]`。`async def` 的函数体要保持顺序直线——不要出现 `while`、`for`，或含赋值的 `if`。见 [`limitations.md`](limitations.md) §3 与 §4。

## 多核并行

```magic
def square(n: int) -> int:
    return n * n

def main() -> int:
    t: JoinHandle = spawn square(10)
    return t.join()
```

`spawn` 只接受一个 `int` / `int64` 实参。更大的数据请打包进 channel 或 `Arc` 下标。`par for` 与 `parallel:` 块见 [`concurrency_plan.md`](concurrency_plan.md)。

## `Result` 与 `?` 提前返回

```magic
def parse(ref s: str) -> Result[int, str]:
    if __strlen(s) == 0:
        return Err("empty")
    return Ok(42)

def main() -> Result[int, str]:
    v: int = parse("42")?
    return Ok(v)
```

`?` 现在是 postfix 运算符，因此 `foo()? + 1` 解析为 `(foo()?) + 1`。双轨错误处理见 [`errors.md`](errors.md)。

## 用户 `enum` + `match`

```magic
enum Status:
    Ok
    Fail

def main() -> int:
    s: Status = Status.Ok
    match s:
        case Status.Ok:
            return 0
        case Status.Fail:
            return 1
```

## Trait 静态分发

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

def read[T: HasValue](x: T) -> int:
    return x.value()

def show(g: dyn HasValue) -> int:
    return g.value()
```

`impl` 中的方法要通过约束或 `dyn` 访问——它不会成为该 class 的固有方法，所以对普通 `Cell` 写 `c.value()` 解析不到。

> `enum`、`trait`、`impl` 与 `type` 别名在程序**从文件**编译时会被丢弃，因此上面两个示例目前只能走 `compile_source`。见 [`limitations.md`](limitations.md) §1。

## 运算符重载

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

可用 trait：`Add` `Sub` `Mul` `Div` `Neg` `Ord` `Index`。六个比较运算符统一走 `Ord::cmp`；`%`、`**` 与位运算没有对应 trait。

## 列表推导式

```magic
def main() -> int:
    xs: list[int] = [1, 2, 3, 4, 5]
    odd: list[int] = [x for x in xs if x % 2 == 1]
    squares: list[int] = [i * i for i in range(4)]
    return len(odd) + len(squares)
```

一个 `for` 子句加一个可选 `if`。更复杂的场景请用显式循环加 `append()` 嵌套。

## 表达式宏（仅内建）

```magic
def main() -> int:
    return double!(21)
```

整个宏系统就是两个内建宏 `double!(x)` 与 `inc!(x)`。没有 `macro` 定义语法，未知的 `name!(...)` 会报 `unsupported expression: MacroCall`。

## 用 `mago` 管理包

```bash
mago init my-app
mago add greet ^0.1.0
mago install
mago build -O2 -o my-app
```

版本范围、传递依赖与 registry 见 [`mago.md`](mago.md)。安装说明见 [`../README_ZH.md`](../README_ZH.md)。
