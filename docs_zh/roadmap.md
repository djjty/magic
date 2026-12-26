[English](../docs/roadmap.md) | **简体中文**

# Magic 语言路线图

> 设计契约：**2026-07-24**  
> 当前版本：**0.4.0（实验性）**；tag **1.0-rc.1**（2026-07-24）  
> 目标：**1.0** — 见 [验收清单](#6-magic-10-验收清单)

---

## 1. 愿景

**Magic** = 类 Python 语法 + 类 Rust 内存安全 + 双轨并发（线程 + async）+ 独立 AOT 二进制。

治理：**MIT** 许可证；语言/stdlib/ABI 的 semver 划分待定。

---

## 2. 发布代际

```mermaid
flowchart LR
  G0[0.2_当前]
  G1[Gen1_基础]
  G2[Gen2_表达力]
  G3[Gen3_生态]
  V1[1.0_发布]
  G0 --> G1 --> G2 --> G3 --> V1
```

| 代际 | 主题 | 交付物 |
|------|------|--------|
| **0.4（现在）** | MVP | 所有权、数值类型、线程、async MVP、31 stdlib 模块、mago 本地 + registry 客户端、VS Code 扩展、LSP/DAP |
| **Gen 1** | 基础 | `let`、字面量推断、元组/解构、`Option`/`Result`/`?`、支持内建类型的泛型 HashMap/Set、模块 `const`、UTF-8 grapheme str API、**`private def`** |
| **Gen 2** | 表达力 | `enum`/`match`、Rust 式 `trait`/`dyn`、闭包 + 捕获、spawn 复杂类型、Send/Sync auto + unsafe |
| **Gen 3** | 生态 | Hygienic 宏、编译期 type 运算、用户 `extern`、mago `[native]`、ABI 文档、mago registry |
| **1.0** | 稳定发布 | [§6 清单](#6-magic-10-验收清单) 全部项 |

---

## 3. Gen 1 — 基础（明细）

| ID | 特性 | 状态 | 说明 |
|----|------|------|------|
| G1-1 | `let` 不可变绑定 | ✅ 完成 | 语法 + 与所有权交互 |
| G1-2 | 字面量类型推断 | ✅ 完成 | int32 / int64 / float64，另含 `0x`/`0b`/`0o` 与 `_` 分隔符 |
| G1-3 | `Option[T]` / `Result[T,E]` | ✅ 完成 | 独立 enum；嵌套现在也可用 |
| G1-4 | `?` 运算符 | ✅ 完成 | 与 try/except 双轨；现已作为 postfix 运算符绑定 |
| G1-5 | 元组 + 解构 | ✅ 完成 | 多返回值；解构必须带括号 `(a, b) = f()` |
| G1-6 | 泛型 `HashMap[K,V]` / `Set[T]` | ✅ 内建类型已完成 | 支持所有内建哈希与相等类型组合，适用于 JIT 和 AOT。`int` / `str` 组合保留原实现，其余使用通用 C 哈希表。自定义类型和迭代接口留待后续；见 [`limitations.md`](limitations.md) §9 |
| G1-7 | 模块 `const` | ✅ 完成 | `static` / `static mut` 也已加入——见 G3-7 |
| G1-8 | UTF-8 grapheme `str` API | ✅ 完成 | `char_len` / `char_code_at` / `char_str_at`；`len` 按设计仍是**字节**数 |
| G1-9 | 模块内 `private def` | ✅ 完成 | 修复 stdlib 架构债 |

**并行轨道（Gen 1）**：async executor（C-R1）✅ `run_in_executor` 已落地；NIO（C-B3）⚠️ 部分（reactor poll + async socket）；**真并发 `gather`** ✅ 已落地，限两个可等待对象且返回 `list[int]`

---

## 4. Gen 2 — 表达力

| ID | 特性 | 状态 | 说明 |
|----|------|------|------|
| G2-1 | `enum` + `match` | ✅ 完成 | 带 payload 的变体与穷尽性（RFC 001） |
| G2-2 | `trait` + `dyn Trait` | ✅ 完成 | 约束、关联类型、vtable 降级（RFC 002） |
| G2-3 | 闭包 + 捕获 | ✅ 完成 | 每个闭包实例拥有独立环境，支持多个捕获值、拥有的类实例和列表，以及可逃逸的嵌套闭包 |
| G2-4 | 带捕获环境的 `spawn` | ✅ 完成 | 支持零个或多个类型化实参及闭包，检查 `Send`，返回可查询完成状态的 `JoinHandle` |
| G2-5 | Send/Sync auto + `unsafe impl` | ✅ 完成 | 结构化规则、`!Send` 字段、`unsafe fn`、`unsafe:`（RFC 003） |
| G2-6 | 运算符重载 | ✅ 完成 | `Add` `Sub` `Mul` `Div` `Neg` `Ord` `Index`；`%`、`**` 与位运算没有对应 trait |
| G2-7 | 嵌套 ADT、列表推导式、字符串切片 | ✅ 完成 | 在 P5 文档整理期间落地 |

---

## 5. Gen 3 — 生态

| ID | 特性 | 状态 | 说明 |
|----|------|------|------|
| G3-1 | Hygienic 宏 | ✅ MVP 完成 | 局部绑定卫生的表达式和语句模板；提供 `assert_eq!`、`swap!`、`times!`（[RFC 007](rfcs/007-hygienic-macros.md)） |
| G3-2 | 编译期 `type` 运算 | ✅ MVP 完成 | `comptime!` 折叠标量，`type_of!` 返回其类型名；通用的带类型反射留待后续 |
| G3-3 | 用户 `extern fn` + mago `[native]` | ✅ 完成 | RFC 004；仅支持可用 C 表示的参数类型 |
| G3-4 | 稳定 C ABI 文档 | ⚠️ 部分 | RFC 004 覆盖 `extern fn` 与 opaque handle |
| G3-5 | mago 远程 registry | ✅ 客户端完成 | 分层配置、`search`/`info`、校验和验证与发布预演/上传；默认地址仅占位，未托管服务 |
| G3-6 | `docs/language_spec.md` 完整 | ✅ 完成 | 全部公开语法 BNF，以及 13 级优先级表 |
| G3-7 | `static` / `static mut` | ✅ 完成 | 不可变 `static` 的读取与 `const` 相同；`static mut` 的读写都需要 `unsafe:` 块，并有意置于借用检查之外 |

---

## 6. Magic 1.0 验收清单

用户确认的「完整语言」**最低标准**：

- [x] **Gen 1** 语言特性（§3）— 泛型集合覆盖所有内建哈希与相等类型
- [x] **Gen 2** 语言特性（§4），含 G2-3 和 G2-4
- [ ] Async **executor** + **非阻塞 I/O** + **真并发 gather** — executor 与 gather 已完成，NIO 部分完成
- [x] 用户 **`extern`** + mago **`[native]`** 链接
- [x] **宏绑定卫生与编译期标量求值**（Gen 3 MVP）
- [x] [`language_spec.md`](language_spec.md) 覆盖全部公开语法
- [ ] **mago 远程 registry** — 客户端已完成，无托管索引
- [ ] VS Code 扩展上架 **Marketplace**
- [ ] 全量 **pytest** + build/mago/vscode **e2e** 通过
- [x] `elif` 可以解析（见 [`limitations.md`](limitations.md) §2）
- [x] 所有顶层声明都能通过模块合并器（见 [`limitations.md`](limitations.md) §1）
- [x] 具体类可实现 `Drop`（见 [`traits.md`](traits.md#37-copy-与-drop)）
- [x] `JoinHandle.join_status()` 区分工作线程失败与正常返回的 `-1`

### 工具链 1.0（同样必需）

- [x] Formatter：支持宏定义与调用，注释缩进稳定
- [x] LSP：工作区符号 + 跨文件导航
- [x] Lint：对确定的所有权问题和移动后使用发出警告
- [x] Lint：对未使用且静态可识别的资源绑定发出 `value-never-consumed` 告警
- [x] 构建：按内容缓存模块解析结果和整图检查后的 IR，并报告单态化实例数
- [x] 构建：普通函数和类可逐模块复用类型检查结果；涉及全图状态的特性回退全图检查
- [x] DAP：验证非优化 AOT 入口源码的**行号断点**
- [ ] **JIT 调试**

### 文档 1.0

- [x] 中英文**同等维护**
- [x] 诚实、经实测的[已知限制文档](limitations.md)
- [ ] **Cookbook**（按场景；无单独迁移指南）

---

## 7. 开放决策（触达特性时再定）

| 主题 | 状态 |
|------|------|
| 线程返回类型与异常内容 | 工作线程失败时 `join()` 返回 `-1`，通过 `join_status()` 区分失败和正常结果；`JoinHandle[T]` 与跨线程异常内容待实现 |
| RFC 006 `Copy` / `Drop` | 标量记录类可派生 `Copy`，具体非泛型类可实现 `Drop`；通用 `impl Copy` 和泛型析构待实现 |
| 增量类型检查 | 普通函数和方法按模块检查；trait、泛型等全图 lowering 和所有权检查仍按整图执行 |
| RFC 006 arena | JIT/AOT 支持 `str`、`int` 和 `list[int]` 快照；通用区域绑定类型后续实现 |
| C ABI 稳定 header vs opaque handle | extern MVP 时定 |
| 宏 derive 首批清单 | 宏 MVP 时定 |
| Semver 划分（语言 / stdlib / ABI） | 待定 |

---

## 8. 当前基线 — 已交付

- LLVM 数学 intrinsics；collections HashMap（固定 K/V）；Arc/Send；`parallel` 块
- 完整运算符集：`and`/`or`/`not`、`%`、`//`、`**`、位运算、十二个复合赋值、条件表达式、`break`/`continue`、`while…else`、进制字面量、三引号与原始字符串、f-string、默认/关键字/变参实参、列表与字符串切片、列表推导式
- 经 `Add`/`Sub`/`Mul`/`Div`/`Neg`/`Ord`/`Index` 实现的运算符重载
- stdlib Phase 3（file、json、socket、hashlib…）；async MVP；mago；官方 VS Code 扩展
- AOT 构建标志：`--debug` 与 `-O0`…`-O3` 已贯通 LLVM 代码生成与 C 运行时
- 模块级 `const`、`static` 与 `static mut`
- `--no-ownership-check` 不再静默：stderr 警告、模块中埋入标记、构建摘要中加一行说明
- 实测限制清单见 [`limitations.md`](limitations.md)，摘要表见 [`guide.md`](guide.md) §16

---

## 9. 如何使用本路线图

1. **实现者**：选取 Gen1 ID，确保测试 + 规范同步更新  
2. **用户**：0.4.0 为实验版；1.0 清单 = 稳定性承诺  
3. **访谈记录**：完整决策表见内部计划 `magic_语言完整性框架`

---

## 10. 相关文档

| 文档 | 内容 |
|------|------|
| [`language_spec.md`](language_spec.md) | 设计目标（语法、类型、并发、工具链） |
| [`limitations.md`](limitations.md) | 实测已知限制 |
| [`errors.md`](errors.md) | Result/Option/? 与 try/except（R3） |
| [`traits.md`](traits.md) | Trait 语义 + Send/Sync（R4） |
| [`ffi.md`](ffi.md) | C ABI + extern 语法草案（R6） |
| [`concurrency_plan.md`](concurrency_plan.md) | 实现状态（R7 gather/executor/NIO） |
| [`guide.md`](guide.md) | 当前行为与已知限制 |

---

*最后更新：2026-07-28*
