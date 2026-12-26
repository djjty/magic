# Magic Cookbook (1.0 draft)

Scenario-based recipes for common Magic tasks. See also [`guide.md`](guide.md)
and [`limitations.md`](limitations.md).

## Operators, literals and control flow

```magic
const MASK: int = 0xFF

def classify(n: int) -> str:
    # Conditional expression plus short-circuit logic. `and` requires bool
    # operands and returns bool -- it does not return one of its operands.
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
        acc *= 2          # runs only when the loop is not broken out of
    return acc

def main() -> int:
    packed: int = 0b1010_0000 | 0o17 & MASK
    banner: str = """multi-line
literal"""
    raw: str = r"a raw \n stays literal"
    print(banner)
    print(raw)
    print(f"packed={packed} loops={loop_tour()} braces={{kept}}")
    print(classify(9))
    return 0
```

The full tour, including every precedence tier and the slicing forms, is
`examples/p1_syntax_tour.magic`.

## Default, keyword and variadic arguments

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

## Async HTTP-style workflow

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

`gather` polls both children concurrently, but takes **exactly two** awaitables
and always yields `list[int]`. Keep the body of an `async def` straight-line — no
`while`, `for`, or `if` with assignments. See [`limitations.md`](limitations.md)
§3 and §4.

## CPU parallelism with `spawn`

```magic
def square(n: int) -> int:
    return n * n

def main() -> int:
    t: JoinHandle = spawn square(10)
    return t.join()
```

`spawn` takes exactly one `int` / `int64` argument. Pack anything larger into a
channel or an `Arc` index.

## `Result` and `?` early return

```magic
def parse(ref s: str) -> Result[int, str]:
    if __strlen(s) == 0:
        return Err("empty")
    return Ok(42)

def main() -> Result[int, str]:
    v: int = parse("42")?
    return Ok(v)
```

## User `enum` + `match`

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

## Trait static dispatch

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

Reach an `impl` method through a bound or through `dyn` — it is not added to the
class as an inherent method, so `c.value()` on a plain `Cell` does not resolve.

> `enum`, `trait`, `impl` and `type` aliases are dropped when a program is
> compiled from a **file**, so the two recipes above only run through
> `compile_source` today. See [`limitations.md`](limitations.md) §1.

## Operator overloading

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

Available traits: `Add` `Sub` `Mul` `Div` `Neg` `Ord` `Index`. All six comparison
operators route through `Ord::cmp`; there is nothing for `%`, `**` or bitwise.

## List comprehensions

```magic
def main() -> int:
    xs: list[int] = [1, 2, 3, 4, 5]
    odd: list[int] = [x for x in xs if x % 2 == 1]
    squares: list[int] = [i * i for i in range(4)]
    return len(odd) + len(squares)
```

One `for` clause and one optional `if`. For anything more, nest an explicit loop
with `append()`.

## Expression macros (built-in only)

```magic
def main() -> int:
    return double!(21)
```

The whole macro system is two built-ins, `double!(x)` and `inc!(x)`. There is no
`macro` definition syntax, and an unknown `name!(...)` reports
`unsupported expression: MacroCall`.

## Package workflow with `mago`

```bash
mago init my-app
mago add greet
mago build
```

See [`../README.md`](../README.md) for installation.
