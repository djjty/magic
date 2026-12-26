# RFC 006 — 借鉴 Rattle 语言设计:内存安全、编译快、执行快

> 状态:**已采纳为设计指导**(2026-12-24)
> 参考:[anthropics/rattle](https://github.com/anthropics/rattle) · [Rattle 与 Rust 的差异](https://rattlelang.ai/guide__language-differences.html)
> 英文版见 [`docs/rfcs/006-rattle-inspired-design.md`](../../docs/rfcs/006-rattle-inspired-design.md)

## 1. 动机

为 Magic 1.0 设定三条明确质量线,与 Rattle 的设计目标一致:

1. **内存安全** —— 无 GC,编译期检查,无静默泄漏。
2. **编译快** —— 增量构建,秒级以下的开发循环。
3. **执行快** —— 原生二进制性能有竞争力。

Rattle(Anthropic 的研究型系统语言)用一套可选择性借鉴的设计同时达成了这三点,且不要求 Magic 放弃 Python 风格语法或 LLVM 后端。

## 2. 采纳的内容

### 2.1 Linear / Drop / Copy 三分类(内存安全)

Rattle 的规则:**类型默认是线性的**(必须被恰好消费一次——未使用就离开作用域是错误)。`#[derive(Drop)]` 退化为 Rust 式仿射语义;`Copy` 类型可随意复制。

- Magic 已有 Rust 式所有权检查(`magic/ownership.py`,move/borrow/`Rc`/`Arc`/weak)。
- **采纳**:把 `Copy` 和 `Drop` 正式化为用户可见的 trait,对应内部已有的 `is_copy_type` 区分。为兼顾人体工学,默认仍是仿射(Drop 式)语义,但由 lint 暴露"值从未被消费"诊断——这是线性带来的免费泄漏检测。
- **不采纳**:严格线性作为默认——会破坏 Magic 的 Python 式体验;改为对资源类型(文件、socket、句柄)提供 opt-in 的"必须消费"检查。

### 2.2 泛型代码只编译一次(编译快)

Rattle 把类型大小/方法表传到运行时(Swift 风格),单态化只是可选优化——这是它对 Rust 7~27 倍编译速度优势的最大来源。

- Magic 的 G1-6 设计已经是这个形态:**一张通用 C 哈希表**(`magic/csrc/magic_gmap.c`)服务所有 `HashMap[K, V]`/`Set[T]`,用运行时 hash/eq 表替代按组合单态化。
- **采纳**:新的泛型标准库(容器、格式化)优先用表驱动实现;单态化只留给性能关键路径,且在 codegen 里显式(现状即如此:`instantiate_class`/`instantiate_function`)。
- **护栏**:在 `magic build` 输出里统计单态化实例数量,让编译期膨胀可见。

### 2.3 Region/arena 内存分配(执行快)

Rattle 的 `Region` trait 支持批量分配/释放。注意它自己的教训:400 万次小 `Vec` 分配比 Rust **慢 33.9 倍**——逐对象引用计数和通用分配器是要避开的税。

- **采纳**:新增 `arena` 标准库模块(bump 分配器、批量 drop),面向批处理负载(解析器、构建器、每帧游戏状态),基于现有 C 运行时实现。arena 内对象绕过 `Rc` 引用计数更新;释放 arena 一次清空。
- 与所有权组合:arena 句柄本身是资源类型(必须恰好 `free`/drop 一次)。

### 2.4 快编译机制

- **采纳**:按源码哈希做模块级 IR/类型检查缓存,`magic build` 只重编译变更模块;dev 构建默认 `-O0`(已是如此),`--debug` 保持轻量管线。
- **后采纳**:增量所有权检查——只重查被修改模块中的函数。

## 3. 暂不采纳

| Rattle 特性 | 原因 |
|---|---|
| 依赖类型 / `requires`/`ensures` 证明 | 对 Magic 范围过重;1.0 之后可做轻量 `assert` 契约 lint。 |
| 全验证后端 | Magic 用 LLVM,自写验证后端超出范围。 |
| 一切泛型都走运行时表 | 数值计算等性能关键代码受益于单态化;双轨保留。 |
| Bazel 构建图 | mago 的 `mago.toml` + lockfile 模型已够用。 |

## 4. 与路线图的整合

| 事项 | 落点 |
|---|---|
| `Copy`/`Drop` trait 语法 + 泄漏 lint | Gen 3(1.0 之后),新 RFC |
| 表驱动泛型护栏(构建摘要中的实例计数) | `magic/build.py` 摘要,小改动 |
| `arena` 标准库模块 | stdlib 第四阶段 |
| IR/类型检查缓存 | `magic/build.py`,工具链条目 |
| 泄漏检测 lint("值从未被消费") | `magic/linter`,工具链条目 |

## 5. 参考资料

- Rattle 仓库与文档:`GUIDE.md`、`REFERENCE.md`(类型默认线性除非实现 `Drop`;泛型代码只编译一次)
- 独立基准:[weklund/rattle-bench](https://github.com/weklund/rattle-bench) —— 编译速度对 Cargo 7.2~27.6 倍;小分配回退 33.9 倍
