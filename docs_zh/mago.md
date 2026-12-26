[English](../docs/mago.md) | **简体中文**

# mago - Magic 包管理器

mago 是 Magic 项目的包管理器。它使用 `mago.toml` 清单、`mago.lock` 锁文件，以及 `.mpg` zip 归档进行分发。

## mago.toml

```toml
name = "my-app"
version = "0.1.0"
entry = "src/main.magic"   # optional; default src/{name}.magic

[dependencies]
other = "0.1.0"                      # installed package version
local = { path = "../other" }        # path to package dir or .mpg

[native]
myext = "csrc/myext.c"               # optional C extension sources (declared for future linking)
```

字段说明：

| 字段 | 必填 | 说明 |
|------|------|------|
| `name` | 是 | 包名 |
| `version` | 是 | 语义化版本字符串 |
| `entry` | 否 | 入口 `.magic` 文件（默认：`src/{name}.magic`） |
| `dependencies` | 否 | 依赖名到版本**范围**或 `{ path = "..." }` 的映射 |
| `[native]` | 否 | 扩展名到包根目录下 C 源文件路径的映射 |

## 版本范围

版本遵循 semver 2.0.0（`MAJOR.MINOR.PATCH`，可选 `-prerelease` 与 `+build`；build 元数据不参与排序）。依赖值是一个范围：

| 范围 | 匹配 |
|------|------|
| `1.2.3` | **恰好**该版本 |
| `^1.2.3` | `>=1.2.3, <2.0.0`（`^0.2.3` → `<0.3.0`，`^0.0.3` → `<0.0.4`） |
| `~1.2.3` | `>=1.2.3, <1.3.0`；`~1.2` → `<1.3.0`；`~1` → `<2.0.0` |
| `>=1.2.3` | 比较符；还支持 `>`、`<=`、`<`、`==`、`=`、`!=` |
| `*`、`x`、空 | 任意版本 |
| `>=1.0.0, <2.0.0` | 逗号分隔的合取 |

裸写 `1.2.3` 表示恰好该版本，**不是** `^1.2.3`，因此 `mago add foo 1.0.0` 就是字面意思。想放宽请自己写脱字符。

在匹配集合内选择**最高**的已安装版本，且只有在没有稳定版匹配时才会选预发布版——缓存里一个游离的 `2.0.0-rc.1` 不会在 `*` 下盖掉 `1.9.0`。

## 传递依赖

解析会读取每个包自己的 `mago.toml` 并把其依赖入队，因此锁文件与编译器的 `package_map` 描述的是整张图，而不只是你的直接依赖。包按拓扑顺序记录，依赖在前。

如果两个包依赖同一个包，必须有一个版本同时满足两边的要求。否则会得到指明各请求方的冲突：

```text
conflicting requirements for greet:
  app requires greet ^1.0.0
  other 2.0.0 requires greet ^2.0.0
installed versions: 1.0.0, 2.0.0
```

`path` 依赖会钉住版本并优先于范围，但前提是它确实满足其他包的要求。包之间的循环依赖会被报告而不是死循环。

解析过程本身**从不联网**——下载是 `mago install` 的职责，它先抓取、再离线重新解析。

> 图中每个包都必须进入 `package_map`，`package__` 符号前缀才会生效。这也是传递依赖解析的意义不止于便利的原因：没有进入该映射的包，其子模块会按裸模块名 mangling，可能与另一个包的同名子模块静默冲突。见 [`limitations.md`](limitations.md) §21。

## .mpg 归档格式

`.mpg` 文件是包含以下内容的 **zip** 归档：

```
mago.toml
src/*.magic
csrc/*.c          # optional
```

- `mago publish` 从项目根目录创建 `{name}-{version}.mpg`。
- `mago install path/to/pkg.mpg` 解压到 `~/.magic/packages/{name}-{version}/`。

可用 `MAGO_HOME` 覆盖缓存根目录（默认为 `~/.magic`）。

## mago.lock

执行 `mago install` 后，**版本 2** 的锁文件记录已解析的依赖**图**，而不只是一份扁平清单：

```toml
version = 2

[packages.leaf]
version = "1.0.0"
path = "/home/user/.magic/packages/leaf-1.0.0"
source = "installed"
depends_on = []

[packages.greet]
version = "0.1.0"
path = "/home/user/.magic/packages/greet-lib-0.1.0"
source = "installed"
depends_on = ["leaf"]
requirements = ["^0.1.0"]
checksum = "9f86d081884c7d65..."
url = "https://example.invalid/registry/greet-0.1.0.mpg"
```

| 字段 | 含义 |
|------|------|
| `depends_on` | 图的边，读者无需重读每个清单即可复现构建顺序 |
| `requirements` | 选中该版本的范围，用于诊断 |
| `checksum` | 该包所安装 `.mpg` 的 sha256（已知时） |
| `url` | 归档来源的 registry URL（已知时） |

包按拓扑顺序排列，因此该文件同时充当构建顺序。

**v1 兼容**：v1 锁文件仍可读取，但它只记录直接依赖，若直接信任会让传递依赖落在 `package_map` 之外。因此遇到 v1 锁文件会重新解析并升级为 v2，而不是照用。

## CLI 命令

| 命令 | 说明 |
|------|------|
| `mago init [name]` | 创建 `mago.toml`、`src/{name}.magic` 脚手架 |
| `mago add <name> <version\|path>` | 向 `mago.toml` 添加依赖 |
| `mago install` | 解析依赖、抓取缺失包并写入 `mago.lock` |
| `mago install pkg.mpg` | 将 `.mpg` 安装到全局缓存 |
| `mago build` | 编译入口与依赖，链接为原生可执行文件（支持 `--debug` 与 `-O0`…`-O3`） |
| `mago run` | JIT 运行项目入口（默认 `main`） |
| `mago publish` | 将项目打包为 `.mpg` 归档；加 `--upload` 还会上传到 registry |
| `mago publish --dry-run` | 打包并校验 `.mpg`，绝不上传 |
| `mago search [query]` | 按名称或描述查询 registry 包目录 |
| `mago info <pkg>` | 查看包的已发布版本、下载地址与校验和 |

亦可通过 `magic mago <subcommand> ...` 调用。

## Registry

配置优先级：`--registry` → `MAGO_REGISTRY` → 项目 `mago.toml` →
`~/.mago/config.toml` → `https://registry.magic-lang.dev`。内置地址仅为占位符，
不是已上线的服务。请在任一 TOML 文件中配置可用地址：

```toml
[registry]
url = "https://example.invalid/registry"
```

仅在依赖缺失时，安装才会访问 registry。`mago install --offline` 从不联网，
依赖未安装则直接失败。Registry 不可达时会报告请求地址与重试提示；
`search`/`info` 不会以本地数据代替远端结果。

**索引 schema。** 对于基地址 `B` 与包 `foo`，客户端请求 `B/foo.json`（若 `B` 本身以 `.json` 结尾则原样使用），并期望：

```json
{
  "name": "foo",
  "versions": [
    { "version": "1.0.0", "url": "https://.../foo-1.0.0.mpg", "sha256": "…" }
  ]
}
```

满足全部要求的最高版本会被下载，其 sha256 **在安装前校验**，随后校验和与 URL 被写入锁文件。不匹配则中止安装。

**包目录格式。** `mago search` 读取 `B/packages.json`，格式为
`{"packages":[{"name":"foo","description":"可选描述"}]}`。可选查询词按不区分大小写的
子串匹配。`mago info foo` 读取 `B/foo.json`。仅提供单包索引的 registry 支持安装
和 `info`，不支持 `search`。

`mago publish --upload` 通过 `PUT B/foo/<version>.mpg` 发送归档及
`X-Mago-Checksum`，可用 `--token` 或 `MAGO_REGISTRY_TOKEN` 提供 bearer token。
为兼容旧用法，`publish` 显式传 `--registry` 也会请求上传。
`--dry-run` 优先：生成归档、解压到临时目录校验、打印 sha256，绝不上传。

示例：

```bash
mago init my-lib
mago publish
mago install my-lib-0.1.0.mpg

cd ../my-app
mago add my-lib 0.1.0
mago install
mago run
mago build -o my-app
```

## 模块搜索路径

编译 mago 项目时，搜索路径顺序为：

1. 入口文件所在目录
2. 项目 `src/`
3. 各依赖的 `src/`（来自锁文件）
4. Magic 标准库
5. `MAGICPATH`

可向 `compile_file(..., search_paths=..., project_root=..., package_map=...)` 显式传入路径。

## 包命名空间 / name mangling

已安装依赖的模块使用**命名空间前缀**，避免与本地模块冲突：

| 位置 | 模块文件 | 逻辑名 | 符号 mangling |
|------|----------|--------|---------------|
| 本地项目 | `src/utils.magic` | `utils` | 入口：无；依赖：`utils__fn` |
| 包 `greet` 入口 | `src/greet.magic` | `greet` | `greet__hello` |
| 包 `greet` 子模块 | `src/format.magic` | `greet__format` | `greet__format__fn` |

导入规则：

- 包入口：`import greet`（解析依赖中的 `greet.magic`）
- 包子模块：`import greet__format`（包名与模块 stem 之间用双下划线）

本地模块仍使用原有的扁平 `<mod>__<sym>` mangling，且优先于依赖名。

## 循环导入

`ModuleLoader` 会检测导入环并报告：

```
circular import detected: /path/a.magic -> /path/b.magic -> /path/a.magic
```

## 端到端工作流

```bash
# 1. Create and publish a library
cd examples/mago/greet-lib
mago publish
mago install greet-lib-0.1.0.mpg

# 2. Build an app that depends on it
cd ../demo-app
mago install
mago run          # prints 42
mago build -o demo
```

使用路径依赖而非已发布包时：

```toml
[dependencies]
greet = { path = "../greet-lib" }
```

运行 `mago install` 刷新 `mago.lock`，然后执行 `mago run`。