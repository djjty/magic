[English](../docs/limitations.md) | **简体中文**

# Magic 已知限制

下列每一条都是对当前工作树中编译器的实测结论，不是从计划文档抄来的承诺。每条都记录了你**实际会看到的报错**、**成因**，以及可行的**绕行方案**。

之所以需要这份文档：这些限制大多不会以「暂不支持」的形式提示你，而是抛出一条底层错误信息。知道「错误信息 → 成因」的对应关系，决定了你是花两分钟绕过去，还是搭进去一个下午。

相关文档：[`guide.md`](guide.md) 描述当前行为，[`roadmap.md`](roadmap.md) 描述规划，[`language_spec.md`](language_spec.md) 描述设计目标。

---

## 1. 从文件编译保留顶层声明（已修复）

`compile_file()` 保留所有声明类别，包括 `enum`、`trait`、`impl`、`unsafe impl`、`type`、`const`、`static` 和 `extern fn`。`python -m magic`、`magic build`、`mago run` / `build` 同样适用。模块合并后，枚举、trait、类型别名与全局变量仍使用不带模块前缀的名称；名称冲突时会报错。

---

## 2. `elif` 解析（已修复）

`if` 可以跟零个或多个 `elif` 分支，最后可选一个 `else`。解析器将每个 `elif` 转换为上一个分支的 `else` 中的嵌套 `if`。仍不支持 `for … else`，仅支持 `while … else`。

---

## 3. `async` 函数只支持顺序直线体

`async def` 由 `magic/async_transform.py` 改写为状态机，而该改写不建模控制流。因此除了「一串顺序语句」以外的任何形态都会失败，且报错通常来自 LLVM 或所有权检查，而不是一条指明原因的诊断。

| 函数体形态 | 结果 |
|------------|------|
| 仅语句与顶层 `await` | 可用 |
| `while` 循环 | `ValueError: Operands must be the same type, got (i32*, i32)` |
| 分支内含赋值的 `if` / `else` | `TypeError: cannot store i32 to i32**` |
| `for x in xs` 或 `for i in range(n)` | `undefined variable: xs` / `undefined variable: n` |
| 嵌套在任何块内的 `await` | `unsupported expression: Await` |
| `try` 内的 `await` | `await inside try is not supported in async MVP`（有意为之） |
| 同一循环内既有 `await` 又有 `break`/`continue` | “a loop body inside an async function cannot use both `await` and `break`/`continue`”（有意为之） |

分支体只含 `return` 的裸 `if` 目前恰好能通过，但这是偶然结果，不要依赖。

绕行方案：async 函数只保留一串扁平的 `await`，把分支逻辑放进它调用的同步函数里。

---

## 4. `asyncio.gather` 只接受两个可等待对象，且固定返回 `list[int]`

`gather` **确实是并发的**——`magic/async_gather_desugar.py` 会合成一个任务类，在一轮内轮询两个子任务，并以「首个错误」语义返回。限制在形态上，不在并发性上：

- 恰好**两个**参数。`asyncio.gather(a, b, c)` 根本不会被识别为 gather 调用，最终报 `undefined function: asyncio.gather`。
- 结果类型固定为 `list[int]`，无法 gather 其他类型。
- 失败通过哨兵值 `-1` 判定。子任务如果正常返回 `-1`，会被当成错误。
- 只识别 `x = asyncio.gather(a, b)` 后 `await x`，或 `xs: list[int] = await asyncio.gather(a, b)` 两种写法。写在其他位置的 gather 调用不会被展开。

---

## 5. 闭包捕获的边界

闭包可以捕获多个值，包括拥有的类实例和列表。`Copy` 值和字符串按值捕获，`Rc`/`Arc` 捕获时保留引用，其余仿射值移入环境；此后使用原绑定会报 `use-after-move`。可重复调用的闭包可以借用移入的值，但不能在闭包体内消耗它。嵌套闭包可以延长外层环境的生命周期；普通的仿射借用绑定不能逃逸到闭包里。

lambda 必须使用 `=>`，如 `fn(x: int) => x + base`。原始 C 回调 ABI 不携带环境；此类接口请传具名函数。

## 6. `spawn` 的传递与返回值边界

`spawn` 接受零个或多个位置实参，也支持捕获闭包。线程入口接收环境指针；`thread.spawn_raw` 仍使用单整数回调 ABI。借用形参、`Rc`、弱引用及非 `Send` 字段均不能跨线程。编译器无法证明函数值的捕获均为 `Send` 时（例如来自不透明工厂函数的闭包）也会拒绝；可改用带显式实参的具名函数，或在本地创建闭包。`Arc` 的引用计数是原子的，修改共享内容仍须单独同步。

工作线程可以返回 `int`、`int64` 或无值；`JoinHandle.join()` 仍返回 `int`（`int64` 会窄化，`None` 对应零）。未捕获的 Magic 异常会使 `join()` 返回 `-1`，且 `join_status() == 1`；异常对象和消息不会跨线程传递。`JoinHandle[T]` 尚未实现。全部状态见 [`guide.md`](guide.md#101-spawn-与-join)。

## 7. `par for` 只接受累加器形态的循环体

```text
par for body must be acc = acc + <expr>
```

这是唯一被识别的归约形式。`par for` 内的 `break` / `continue` 在解析期即被拒绝。没有并行 `map`，没有 `*`/`min`/`max` 归约，也无法在 `par for` 体内写入列表。

## 8. `Channel` 只能传 `int64`

`thread.Channel` 与 `__chan_*` intrinsic 传递 `int64` 值。泛型 `Channel[T]` 依赖第 9 条的泛型容器工作。

---

## 9. 泛型 `HashMap[K,V]` / `Set[T]` 支持内建类型

支持 `str`、`bool`、`float32`、`float64` 和 8、16、32、64 位有符号与无符号整数的任意组合。由 `int` / `str` 组成的四种映射，以及 `Set[int]` 和 `Set[str]`，仍使用原有实现；其余组合使用通用 C 哈希表。类、元组等不支持的类型参数在单态化时就会被拒绝。暂不支持自定义 `Hash` / `Eq` 实现和公共集合迭代接口。

---

## 10. 列表推导式与切片：只支持简单形态

两者现在都**可用**。切片同时支持列表与字符串，支持负下界与步长（`xs[1:4:2]`、`s[-2:]`、`s[::2]`），且是拷贝而非别名。步长为非正数会在运行期抛 `ValueError`。

推导式仅限一个 `for` 子句加一个可选 `if`：

| 形态 | 结果 |
|------|------|
| `[x * 2 for x in xs]` | 可用 |
| `[x for x in xs if x > 0]` | 可用 |
| `[i * i for i in range(4)]` | 可用 |
| `[x + y for x in xs for y in ys]` | `expected RBRACKET, got FOR` |
| `[x for x in xs if a if b]` | `expected RBRACKET, got IF` |
| `[[x for x in xs] for y in ys]` | `list comprehensions cannot produce list elements yet` |
| `[a for (a, b) in pairs]` | `expected NAME, got LPAREN` |
| `{k: v for k in xs}` | `unexpected character '{'`——语言里根本没有字典与集合字面量语法 |

需要第二重循环时请手写，或用显式 `for` 加 `append()` 嵌套。

## 11. 嵌套 ADT——已支持

`Option[Result[int, str]]`、`Option[Option[Option[int]]]`，以及 payload 为 `Option[T]` 的 `enum` 变体都可用，`match` 也可用。该限制在本文撰写期间被解决；如果你看到的旧版本仍写着不支持，那是过期内容。

## 12. 运算符重载——已支持，共七个 trait

`impl Add for Vec` 现在会被 `+` 路由到。可识别的 trait 及其方法名：

| Trait | 运算符 | 方法 |
|-------|--------|------|
| `Add` | `+` | `add` |
| `Sub` | `-` | `sub` |
| `Mul` | `*` | `mul` |
| `Div` | `/` | `div` |
| `Neg` | 一元 `-` | `neg` |
| `Ord` | `==` `!=` `<` `<=` `>` `>=` | `cmp` |
| `Index` | `x[i]` | `index` |

`%`、`**`、位运算与移位都没有对应 trait。比较统一走 `Ord::cmp`，因此写 `impl Eq` **不会**让 `==` 生效：

```text
operator == is not defined for `Vec`; add `impl Ord for Vec` with a `cmp` method
```

左操作数的 class 必须能静态确定，否则会得到 “operator + needs a known class on the left to look up `impl Add`”。

## 13. 宏与编译期求值的边界

用户定义的表达式宏和块宏在类型检查前展开。宏引入的绑定具备卫生性，
但自由名字没有通用的跨模块定义点解析。合并后的模块图使用扁平宏命名空间。
暂不支持语法模式、变参宏参数，或由调用方传入语句块。

`comptime!` 可折叠标量字面量、模块 `const` 引用和基础运算符，不能执行任意
函数或读取运行时值。`type_of!` 把折叠结果的类型名作为字符串返回，不能产生
类型标注或一等 `type` 值。如果展开需要运行时临时变量，则不允许在全局
初始化式、参数默认值，或外提会改变条件求值的位置使用。

见 [RFC 007](rfcs/007-hygienic-macros.md)。

`static` 与 `static mut` 现在**可用**了——这是在本文撰写期间落地的。不可变 `static` 的读取与 `const` 一样；`static mut` 的读**和**写都需要 `unsafe:` 块，编译器会明确提示：

```text
reading `static mut COUNTER` requires an unsafe: block
cannot assign to immutable `static LIMIT`; declare it `static mut` to make it writable
```

注意 `static mut` 不受借用检查跟踪——这正是读写它需要 `unsafe:` 的原因。行为类似全局变量的运行期状态（`logging` 的级别与文件 sink、`random` 的种子）仍然存放在 C 侧，通过 intrinsic 访问。

## 14. 默认参数与 `*args` 仅限自由函数和 `__init__`

```text
default parameter values are not supported on method `Box.bump`
`*xs` is not supported on method `Box.of`; only free functions may take *args
varargs ABI is not supported for extern fn
```

成因：`magic/desugar_callconv.py` 在类型检查之前规范化调用，因此必须仅凭调用点就确定被调者，而方法的接收者类型那时还不知道。构造函数通过类名解析，所以 `__init__` 是唯一例外。

`*args` 不是真正的变参 ABI：`def f(*xs: int)` 被编译成 `def f(xs: list[int])`，`f(1, 2)` 被编译成 `f([1, 2])`。

## 15. f-string 不支持格式说明符

```text
f-string format specifiers are not supported yet
f-string conversions (!r/!s/!a) are not supported yet
```

插值仅支持 `str`、`bool` 与数值类型，其他类型报 `cannot interpolate <type> into an f-string`。转义序列只支持 `\n`、`\t`、`\\`、`\"`、`\'`，其他转义会报错而不是原样透传。

---

## 16. `str` 是字节串，`str.len` 是字节数

`str` 是以 NUL 结尾的 UTF-8 字节缓冲。`str.len`、`str.char_at`、`str.slice`、`str.index_of` 等一律按**字节**计数：`str.len("é")` 是 `2`。需要码点时用 `str.char_len`，按码点取字符用 `str.char_str_at` / `str.char_code_at`。`to_lower` / `to_upper` 只处理 ASCII。

这是有意设计且不会更改——更改会静默改变现有代码的含义。完整说明见 [`guide.md`](guide.md) §4.7。

由于 `str` 以 NUL 结尾，任何经由 `str` 搬运字节的 API 都会在第一个 `0` 字节处截断。受影响的有 `file.read_all` / `file.write`（改用 `read_bytes` / `write_bytes`）、`socket.recv` / `socket.recvfrom`，以及 `hashlib.md5` / `sha256`（改用 `_bytes` 变体）。

## 17. `json` 把数组与对象存成原始文本

`json.JsonValue` 是带 `kind` 标记与若干标量字段的 struct。数组（`kind == 4`）与对象（`kind == 5`）把**未解析的 JSON 子串**存在 `sval` 里。`dumps` 会原样吐回，所以往返是对的，但无法索引数组或按键取对象成员。只有标量——null、bool、number、string——可以作为值使用。

## 18. `hashlib.Hasher` 必须显式 `free()`

`Hasher` 持有一个 drop glue 不会回收的 C 哈希上下文。用完请调用 `free()`；`hexdigest()` 只做 finalize 不释放，因此摘要可以读取多次。

## 19. HTTPS 需要在构建期选定 TLS 后端

默认构建不链接任何 TLS 后端。`https://` URL 会以 `requests.last_error() == 3` 失败，消息以 `TLS not available in this build` 开头，而不是静默降级为明文。此类构建下 `requests.tls_available()` 返回 `0`。

启用方式：编译 `magic/csrc/magic_http.c` 时加 `-DMAGIC_TLS_OPENSSL` 以及 OpenSSL 的 include/link 参数。后端就位后，默认开启对端证书与主机名校验；`MAGIC_TLS_INSECURE=1` 会同时关闭两者，仅供测试。

## 20. JIT 下 `requests` / `socket` / `thread` / `hashlib` 需要 `gcc`

native 运行时模块是按需编译成动态库的，因此触及它们的 JIT 运行需要 `PATH` 上有 `gcc`。AOT 构建直接链接 C 源码。

---

## 21. 两个包不能都写裸 `import util`

```text
module alias `util` is ambiguous after merging: `beta.magic` imports `beta__util`
but `alpha__util` is already bound to that name.
```

合并后的程序只有一个扁平的导入命名空间，同一个本地别名无法同时指向两个逻辑模块。此前的行为是静默绑定到先合并的那个，现在会明确报错并给出改法。

绕行方案：用带命名空间的模块名，`import alpha__util as alpha_util`。

相关地，依赖图中的每个包都必须进入 `package_map`，`package__` 前缀才会生效。传递依赖现在确实会进入（`magic/mago/resolver.py` 解析整张图），但手工拼的 `search_paths` 若没有配套的 `package_map`，两个包中同名的子模块会静默冲突到同一个符号上。

---

## 22. `--no-ownership-check` 会完全关闭内存安全

`python -m magic prog.magic --no-ownership-check` 跳过整个所有权与借用检查。此后 use-after-move、double-free、悬垂借用都会被接受并编译。

至少它不再是静默的。跳过检查现在会：

- 向 **stderr** 打印一条点名该开关的警告；
- 在生成的模块中埋入标记（`this build skipped the borrow checker`）；
- 在 `magic build` 的输出摘要中加一行说明。

`--no-typecheck` 更强：它同时跳过类型检查与所有权检查，并埋入同一个标记。

这两个开关都只应出现在调试会话里。

---

## 23. 工具链

| 方面 | 限制 |
|------|------|
| DAP | 需要 `gdb` 验证断点。使用非优化 AOT 行号表；导入模块和宏展开的行号定位有限，不支持 JIT 调试。 |
| 格式化器 | 若格式化会改变顶层声明指纹或不满足幂等，`magic fmt` 会原样返回源码而不是写出有损结果。遇到不支持的 AST 节点同样走这条回退。 |
| LSP | 工作区符号搜索索引顶层声明。跨文件导航解析显式模块导入和成员，不解析通配符导入引入的隐式名称。 |
| `await socket.accept_async(...)` | 无法编译：被 await 的任务类型来自一张固定表，其中没有 `accept_async`。请用显式 `poll()` 驱动 `AcceptTask`。 |

---

## 24. 进行中工作的状态

本文撰写期间有若干条目发生了变化。截至最后一次核实：

**已落地**——文件声明合并（第 1 条）、`elif`（第 2 条）、内建类型泛型集合（第 9 条）、嵌套 ADT（第 11 条）、运算符重载 trait（第 12 条）、列表推导式与字符串切片（第 10 条）、`static` / `static mut`（第 13 条）、未检查构建的可见警告与模块标记（第 22 条），以及[工作线程失败状态](guide.md#101-spawn-与-join)、[具体类自定义析构](traits.md#37-copy-与-drop)和[普通构建的增量类型检查](build.md#构建缓存)。

**仍未完成**——依赖以下任何一项之前请先看 `git log`：

- 通过 `Hash` / `Eq` trait 支持自定义集合类型，以及公共迭代接口（第 9 条）
- 泛型析构及复合记录的 `Copy`。`Drop` 不收集引用环，也暂不支持按下标移出或替换列表中的 `Drop` 元素。
- 类型化的线程返回值及泛化的 `par for`（第 6、7 条）
- 对涉及全图 lowering 或特化的模块逐模块检查，以及增量所有权检查（目前仍按整图检查）
- 通用的宏定义点卫生性和带类型的编译期反射（第 13 条）
- 基于 ADT 的 JSON DOM（第 17 条）
- `async` 只支持直线体（第 3 条）
