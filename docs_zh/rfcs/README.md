[English](../../docs/rfcs/README.md) | **简体中文**

# Magic RFC 索引

RFC（Request for Comments）文档为 Magic 1.0 语言特性提出具体设计方案。每份 RFC 编号固定，以 **Draft** 起步，并与 [`docs/rfcs/`](../../docs/rfcs/) 下的英文版交叉链接。

| RFC | 标题 | 状态 |
|-----|------|------|
| [001](001-adt-and-match.md) | 代数数据类型与 `match` | Draft |
| [002](002-trait-bounds-and-dyn.md) | Trait 约束与动态分发 | Draft |
| [003](003-send-sync-and-unsafe.md) | `Send`/`Sync` 与 `unsafe` | Draft |
| [004](004-ffi-abi.md) | 外部函数接口与 ABI | Draft |
| [005](005-async-nio-and-gather-errors.md) | 异步 I/O、NIO 与 gather 错误语义 | Draft |
| [007](007-hygienic-macros.md) | 卫生宏与编译期求值 | MVP |

## 流程

1. RFC 以 **Draft** 起步，并引用编译器中已有的实现桩代码。
2. 验收需通过 RFC **测试计划**章节，并更新 [`language_spec.md`](../language_spec.md)。
3. 破坏性变更须在 **迁移 / 兼容性**章节说明，并按 [`semver.md`](../semver.md) 标注版本策略。

## 相关文档

- [语言规范](../language_spec.md)
- [路线图](../roadmap.md)
- [完整使用指南](../guide.md)
