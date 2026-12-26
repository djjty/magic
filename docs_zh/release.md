[English](../docs/release.md) | **简体中文**

# Magic 0.5.0 发布检查单

## 验证与打标签

- 确认 `python -m magic --version` 输出 `magic 0.5.0`。构建工具 Hatch
  和 `magic.__version__` 共用 `magic/_version.py`。另行核对
  `CHANGELOG.md` 与 VS Code 扩展的版本。
- 在仓库根目录运行 `python -m pytest tests -q` 与 `.\scripts\e2e.ps1`。
  脚本会在新项目中验证 JIT、`magic build`、`mago build` 的输出和退出码，需要
  Python、llvmlite 与 C 编译器。
- 运行 `python -m build`，在干净的虚拟环境中安装 wheel 并做冒烟验证。
- 发布提交评审通过且检查全绿后，为该提交打上标签：
  `git tag -a v0.5.0 -m "Magic 0.5.0"`。推送到配置好的发布远端，
  并将 Python 构建产物和已测试的 VSIX 附到发布条目。例如远端为
  `origin` 时，使用 `git push origin v0.5.0`。

## 构建 VSIX 并上架

1. 进入 `editors/vscode`，运行 `npm ci`、`npm run compile` 和 `npm run package`。
2. 运行 `code --install-extension magic-0.5.0.vsix` 安装生成的 VSIX，
   在 Magic 工作区验证语法高亮、Run File、Build File 和语言服务器。
3. 上架前，在 Visual Studio Marketplace 创建或核对发布者，使发布者 ID
   与 `package.json` 一致，并按[扩展检查单](../editors/vscode/README.md)
   填写公开仓库、主页、问题追踪和图标。
4. 使用有发布权限的凭据运行 `npx vsce login <publisher>`，
   再运行 `npx vsce publish --packagePath magic-0.5.0.vsix`。
   核对公开页面并验证从 Marketplace 安装的版本。本地打包不算完成路线图的上架项。

## 发布 mago 包

1. 在包项目中核对 `mago.toml` 的名称与版本。依赖已缓存后，运行
   `mago install --offline` 和 `mago build`。
2. 运行 `mago publish --dry-run`，核对 `.mpg` 的源码与打印出的 sha256。
   预演不会访问服务器。
3. 设置 `MAGO_REGISTRY` 指向实际发布主机，并通过发布环境提供
   `MAGO_REGISTRY_TOKEN`。内置地址只是占位符。在同一个包目录运行
   `mago publish --upload`。
4. 用 `mago info <pkg>` 和 `mago search <pkg>` 核对单包索引与总目录。
   用临时 `MAGO_HOME` 安装该确切版本，并检查 `mago.lock` 内的校验和。
   详见 [mago 使用说明](mago.md)。
