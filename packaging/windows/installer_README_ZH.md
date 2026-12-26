# Magic 0.5.0 Windows x64 安装包说明

本目录（`dist\installer\`）提供 Magic 语言编译器的自包含 Windows x64 安装包。安装后可直接在普通
Windows 终端中使用 `magic` 与 `mago` 命令，**不需要预先安装 Python、GCC、LLVM 或任何开发工具**，
也不需要管理员权限（按当前用户安装）。

| 文件 | 说明 |
| --- | --- |
| `Magic-0.5.0-windows-x64-setup.exe` | 安装包（Inno Setup 6，LZMA2 压缩，自包含） |
| `SHA256SUMS.txt` | 安装包与文档的 SHA-256 校验清单 |
| `build-info.json` | 本次构建的版本、大小、哈希、组件版本 |
| `VERIFICATION.txt` | 实际静默安装 / 洁净环境 / 迁移 / 卸载测试记录 |
| `README_ZH.md` | 本说明 |
| `THIRD_PARTY_NOTICES.md` | 第三方组件与许可证说明 |

## 一、系统要求

- Windows 10 / 11，x64（64 位）。
- 当前用户可写 `%LOCALAPPDATA%`（默认安装位置）。**不需要管理员权限**，安装过程不会弹 UAC。
- 约 450 MB 可用磁盘空间（安装后）；安装包约 61 MB（视版本/构建略有浮动，以 `build-info.json` 为准）。

> 仅支持 x64。不支持 32 位系统、Windows 7/8、ARM64 原生（x64 模拟未验证）。

## 二、安装

### 1. 图形界面安装

双击 `Magic-0.5.0-windows-x64-setup.exe`，按向导完成安装。默认安装到：

```
%LOCALAPPDATA%\Programs\Magic
```

安装完成后会：

- 创建命令：`magic`、`mago`、`magic-lsp`、`magic-dap`（位于 `<安装目录>\bin\`）；
- 把 `<安装目录>\bin` 追加到**当前用户**的 `PATH`（`HKCU\Environment\Path`，保持 `REG_EXPAND_SZ` 类型）；
- 在开始菜单创建 `Magic` 程序组：
  - `Magic Command Prompt`：打开一个已把 `magic` / `mago` 加入 `PATH` 的命令提示符；
  - `Magic README (Chinese)`：打开本说明；
  - `Uninstall Magic 0.5.0`：卸载。
- 在“设置 → 应用 → 已安装的应用”（或旧版“程序和功能”）中注册卸载项。

**重要：安装完成后请新开一个终端窗口**（已打开的旧终端/Explorer 不会自动刷新环境变量；
可直接用开始菜单里的 `Magic Command Prompt`）。

### 2. 静默安装（脚本 / 批量）

```powershell
# 示例：安装到自定义目录（路径可含空格），并写安装日志
$setup = "D:\path\to\Magic-0.5.0-windows-x64-setup.exe"
$args = @(
  '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/SP-',
  '/DIR="D:\Apps\Magic 0.5.0"',
  '/LOG="D:\temp\magic-setup.log"'
)
$p = Start-Process -FilePath $setup -ArgumentList $args -Wait -PassThru
"exit=$($p.ExitCode)"   # 0 表示成功
```

常用参数：`/VERYSILENT`（无界面）、`/SUPPRESSMSGBOXES`、`/NORESTART`、`/DIR="..."`、
`/LOG="..."`、`/NOICONS`（不建开始菜单）。本安装包固定为当前用户安装、Start Menu 程序组固定为
`Magic`（`magic.iss` 里设置了 `DisableProgramGroupPage=yes`，因此 Inno 的 `/GROUP=` 参数会被忽略）。

> 如果从受限制的目录（例如某些沙箱/同步盘/网络共享目录）直接启动时报
> `Unable to execute file in the temporary directory. Setup aborted. Error 5`，请先把
> `Magic-0.5.0-windows-x64-setup.exe` 复制到本机普通目录（例如 `%TEMP%`）再运行；
> 本项目的验收脚本也是这样做的（复制到 `%TEMP%` 下的测试目录后核对 SHA-256 再运行）。

### 3. 验证安装

新开一个 cmd / PowerShell 窗口：

```powershell
where.exe magic        # -> <安装目录>\bin\magic.exe
magic --version        # -> magic 0.5.0
mago                   # -> usage: mago <init|add|install|build|run|publish|search|info> ...  (返回码 1)
```

不依赖本机 Python/GCC 的验证方式（等价于 `VERIFICATION.txt` 中的测试）：只保留
`System32` 与 `<安装目录>\bin` 的 `PATH`。

```powershell
$install = "$env:LOCALAPPDATA\Programs\Magic"
$env:PATH = "$env:SystemRoot\System32;$install\bin"
$env:PYTHONHOME = $null; $env:PYTHONPATH = $null; $env:CONDA_PREFIX = $null
where.exe gcc      # 找不到（说明不是靠系统 GCC）
where.exe python   # 找不到（说明不是靠系统 Python）
magic --version
```

## 三、使用

### 1. JIT 直接运行 `.magic` 文件

```magic
# hello.magic
def main():
    t: int64 = __time64()
    print("Hello from Magic JIT")
    if t > int64(0):
        print(6 * 7)
        print("JIT runtime C module ok")
    return 0
```

```powershell
magic hello.magic
```

输出：

```
Hello from Magic JIT
42
JIT runtime C module ok
0
```

说明：`__time64()` 需要 C 运行时模块 `magic_time.c`；`magic` 会自动用**安装包自带的 gcc** 把它编译成
`%USERPROFILE%\.magic\runtime\magic_rt_*.dll` 再加载（首次约 1–2 秒，之后复用缓存）。
你不需要把 GCC 加入系统 `PATH`——启动器只在自身进程内把自带 MinGW 的 `bin` 放到 `PATH` 前面。

### 2. AOT 编译为独立原生 exe

```powershell
magic build hello.magic -o hello.exe
.\hello.exe
```

`magic build` 默认使用 `-static` 链接；生成的 exe 只依赖 Windows 自带的
`KERNEL32.dll` / `msvcrt.dll`，可以在没有 Python、GCC、MinGW 的机器上直接运行
（把 `hello.exe` 复制到其他 Windows x64 机器即可）。

其他常用形式：`magic build hello.magic`（生成 `hello.exe`）、`magic --ir hello.magic`（打印 LLVM IR）、
`magic --help`。

### 3. `mago` 包管理器

```powershell
cd D:\work
mago init demo --path demo        # 创建 demo\mago.toml 和 demo\src\demo.magic
cd demo
# 编辑 src\demo.magic，例如加入 print("Hello from mago project") / print(40 + 2)
mago run                          # JIT 运行项目，返回码为 main 的返回值
mago build                        # 生成 src\demo.exe（原生可执行文件）
.\src\demo.exe
mago add greet --path ..\greet-lib   # 添加本地路径依赖
mago install                      # 解析/安装依赖
```

`mago` 子命令：`init`、`add`、`install`、`build`、`run`、`publish`、`search`、`info`。
`publish` / `search` / `info` 依赖网络与包注册表配置；默认内置注册表地址可能不可用，请按项目文档
通过 `--registry` 或环境变量指定。

### 4. 编辑器支持

- `magic-lsp`：LSP 服务（stdio，Content-Length JSON-RPC），已做 `initialize` 握手测试。
- `magic-dap`：调试适配器（stdio JSON-RPC），已做 `initialize` 握手测试；实际设置断点/单步调试
  需要可用的 gdb（本安装包**未捆绑 gdb**，仅捆绑 C 编译器；未安装 gdb 时 DAP 的 `launch` 会报告
  后端不可用）。

### 5. 安装目录里有什么

```
<安装目录>\
  bin\            magic.exe  mago.exe  magic-lsp.exe  magic-dap.exe   （带 Magic 图标的原生启动器，约 113 KB/个）
                  magic-env.exe                                      （PATH 增删辅助程序，安装/卸载时调用）
  magic.ico       Magic 徽标（安装器、开始菜单快捷方式与卸载项使用）
  runner.py       启动器调用的命令分发脚本（设置 sys.argv[0] 为 magic/mago/...）
  python\         便携式 CPython 3.14.3 运行时（含 Lib\site-packages\magic、llvmlite、llvmlite.libs）
  mingw64\        MinGW-w64 GCC 8.1.0 C 工具链（gcc/cc1/as/ld/头文件/库；已裁剪 C++/Fortran/gdb/32 位）
  README_ZH.md    本说明
  THIRD_PARTY_NOTICES.md
  LICENSE         Magic 的 MIT 许可证
  VERSION         0.5.0
  unins000.exe    卸载程序
```

启动器根据自身所在位置定位安装根目录（不写死路径）。启动时会：

1. 在**当前进程内**把 `<安装目录>\mingw64\bin` 与 `<安装目录>\mingw64\x86_64-w64-mingw32\bin`
   放到 `PATH` 最前面；
2. 清除 `PYTHONHOME`、`PYTHONPATH`、`VIRTUAL_ENV`、`CONDA_*` 等宿主变量；
3. 用 `python.exe -I`（隔离模式）运行 `runner.py`，使 `magic` 只导入安装目录里的包，
   不会使用本机安装的 Python 包。

`magic` 里启动的子进程（如 JIT 的 `magic.jit_worker`）继承上述已调整的 `PATH` 和已清理的环境变量。
启动器以 `python -I -B -X utf8` 运行并设置 `PYTHONDONTWRITEBYTECODE=1`，因此不会在安装目录内写入
`__pycache__` 等字节码文件（即使有少量运行时文件生成，卸载时也会连同整个安装目录一并清理）。

## 四、卸载

任选其一：

- 设置 → 应用 → 已安装的应用 → `Magic 0.5.0` → 卸载；
- 开始菜单 → `Magic` → `Uninstall Magic 0.5.0`；
- 静默卸载：

```powershell
& "$env:LOCALAPPDATA\Programs\Magic\unins000.exe" /VERYSILENT /SUPPRESSMSGBOXES /NORESTART
```

卸载会：

- 删除整个安装目录（`bin`、`python`、`mingw64`、文档以及运行时可能在安装目录内产生的
  字节码/缓存等全部内容）；
- 通过安装目录内的 `bin\magic-env.exe` 从 `HKCU\Environment\Path` 中**仅移除** `<安装目录>\bin` 这一项，
  其余条目、顺序与大小写逐字保持不变，`REG_EXPAND_SZ` 类型也保持不变；安装/卸载时该辅助程序还会
  广播 `WM_SETTINGCHANGE`，新开的终端/资源管理器可立即看到变化；
- 删除开始菜单程序组与卸载注册项。

不会删除：用户自己的 `.magic` JIT 缓存（`%USERPROFILE%\.magic\runtime`）、项目里的
`.magic-cache`、以及用户创建的 `.magic` 源码。需要彻底清理时可手动删除
`%USERPROFILE%\.magic` 与项目下的 `.magic-cache`。

> 提示：卸载程序记录的是**原安装位置**。如果手动整体移动了安装目录，请先运行一次原目录的
> `unins000.exe`（或重新安装后卸载），再删除移动后的目录；也可以直接删除移动后的目录并手工从
> `PATH` 移除旧路径。

## 五、迁移 / 绿色使用

整个安装目录是自包含、可整体移动的：把 `<安装目录>` 复制或剪切到任意新路径（含空格/中文路径均可），
然后直接运行：

```powershell
& "D:\Tools\Magic Copy\bin\magic.exe" --version
& "D:\Tools\Magic Copy\bin\magic.exe" jit_demo.magic
& "D:\Tools\Magic Copy\bin\magic.exe" build jit_demo.magic -o jit_demo.exe
& "D:\Tools\Magic Copy\bin\mago.exe" run --project demo
```

`VERIFICATION.txt` 中的“Relocation”部分就是把安装目录复制到
`...\Moved Install\Magic Copy` 后，再在仅含 `System32` + 新 `bin` 的 `PATH` 下完成
`magic --version`、JIT、AOT、`mago init/run/build` 的实测结果；并且验证了卸载原安装后
移动后的副本仍然可用。

注意：如果希望直接输入 `magic` / `mago` 而非完整路径，需要把新位置的 `bin` 放入 `PATH`
（并移除旧路径），或重新运行安装包安装到新位置。

## 六、已知限制

- **仅 Windows 10/11 x64**；按当前用户安装（`%LOCALAPPDATA%\Programs\Magic`），不提供
  “为所有用户安装 / 自定义为 Program Files”的模式，也没有 MSI 包。
- 安装包体积较大（约 61 MB），因为捆绑了完整 CPython、llvmlite（含约 115 MB 的 LLVM 库）
  与 GCC 8.1 C 工具链；这是“无需预装 Python/GCC”的代价。
- 工具链为 **C 编译器**：`gcc` 可用于编译 C 代码；不包含 `g++`/`gfortran`/`gdb`/`ld.gold`/32 位库。
  `magic-dap` 的调试功能需要额外自行安装 gdb。
- 未捆绑 OpenSSL：Magic 的 TLS/HTTPS 特性（`magic_http.c` 的 OpenSSL 路径）在没有系统 OpenSSL 的
  机器上不可用；普通文件、时间、进程、网络套接字等本地功能正常。如需要 TLS，可安装带 OpenSSL
  的系统工具链并设置 `MAGIC_OPENSSL_*` 环境变量（参见 `magic/build.py`）。
- 安装程序界面为英文（Inno Setup 6.0.5 未自带简体中文语言文件）；本说明为中文。
- `magic-lsp` / `magic-dap` 仅做了 `initialize` 握手烟测，未做完整编辑器集成测试。
- `mago publish` / `search` / `info` 需要可访问的包注册表，离线环境不可用。
- 安装包未做代码签名，首次运行时 Windows SmartScreen 可能提示“未知发布者”，请核对
  `SHA256SUMS.txt` 中的 SHA-256 后选择“仍要运行”。
- JIT 缓存位于 `%USERPROFILE%\.magic\runtime`；若 `USERPROFILE` 不可写，JIT 会在编译运行时 DLL 时失败
  （`magic build` 不受影响）。

## 七、校验哈希

```powershell
Get-FileHash .\Magic-0.5.0-windows-x64-setup.exe -Algorithm SHA256
Get-Content .\SHA256SUMS.txt
```

或：

```cmd
certutil -hashfile Magic-0.5.0-windows-x64-setup.exe SHA256
```

`SHA256SUMS.txt` 每行格式为 `<64 位小写十六进制>  <文件名>`，与 `sha256sum` 兼容：
在 Git Bash / WSL 中执行 `sha256sum -c SHA256SUMS.txt` 即可。

> 本次构建的精确哈希、大小、时间与组件版本见 `build-info.json` 与 `SHA256SUMS.txt`。

## 八、从源码重新构建（维护者）

构建脚本位于 `packaging\windows\`：

| 文件 | 作用 |
| --- | --- |
| `fetch_tools.ps1` | 下载并校验 Inno Setup 6.0.5 + innoextract 1.9，解压到 `tools\`（无需管理员） |
| `build_installer.ps1` | 组装 `stage\`、编译启动器、调用 ISCC 生成安装包、写文档/哈希 |
| `magic.iss` | Inno Setup 安装脚本（按用户安装、PATH 增删、开始菜单、卸载） |
| `launcher.c` | 原生启动器（`magic.exe` 等）源码 |
| `envpath.c` | `magic-env.exe` 源码：安装/卸载时以 Win32 Unicode API 精确增删用户 `PATH` |
| `runner.py` | 启动器调用的命令分发脚本 |
| `sanitized.ps1` | 洁净环境进程运行辅助函数 |
| `verify_installer.ps1` | 端到端验收脚本（静默安装 → 洁净环境 → 迁移 → 卸载 → 清理） |
| `installer_README_ZH.md` | 本说明的源文件（构建时复制到 `dist\installer\README_ZH.md` 与 `docs_zh\installer.md`） |
| `THIRD_PARTY_NOTICES.md` | 第三方组件声明 |

前置条件（在构建机上）：

1. Magic 仓库根目录（含 `magic\_version.py`、`LICENSE`、`packaging\windows\`）。
2. 一个可重定位的 CPython 3.12+（本次使用 `uv python install 3.14.3` 安装的
   `%APPDATA%\uv\python\cpython-3.14.3-windows-x86_64-none`）；脚本默认自动选取最新的 3.14.x，
   也可用 `-PythonDir` 指定。
3. `.pixi\envs\default\Lib\site-packages` 中有 `llvmlite` 0.48.x 与 `llvmlite.libs`
   （`llvmlite>=0.48,<0.49`；本次为 0.48.0），可用 `-LlvmliteSitePackages` 指定其他位置。
4. MinGW-w64 GCC 8.1.0 x64 位于 `C:\mingw64`（可用 `-MingwDir` 指定）。
5. 首次构建先运行 `fetch_tools.ps1` 获取 Inno Setup 编译器（需网络；之后可离线）。

```powershell
cd <仓库根目录>
powershell -ExecutionPolicy Bypass -File packaging\windows\fetch_tools.ps1
powershell -ExecutionPolicy Bypass -File packaging\windows\build_installer.ps1 -Verify
```

`build_installer.ps1` 默认在成功后删除 `stage\`；加 `-KeepStage` 可保留。加 `-Verify` 会在构建后
自动执行 `verify_installer.ps1`（约 2–4 分钟，期间会临时修改当前用户 `PATH` 并在结束时恢复/校验）。
仅重新验收已有安装包：

```powershell
powershell -ExecutionPolicy Bypass -File packaging\windows\verify_installer.ps1 `
  -InstallerPath dist\installer\Magic-0.5.0-windows-x64-setup.exe `
  -ReportPath dist\installer\VERIFICATION.txt
```

脚本不会改动 `examples\`、`magic\` 源码；仅在 `packaging\windows\stage\`、`packaging\windows\_smoke\`
（临时）和 `dist\installer\` 中写入。构建可重复：同一组源码/工具链重跑会得到功能相同的新安装包
（Inno Setup 内嵌时间戳，因此哈希不保证逐字节一致；哈希以随附清单为准）。

## 九、故障排查

| 现象 | 处理 |
| --- | --- |
| 新终端里 `magic` 仍提示不是内部或外部命令 | 重开终端；或直接用开始菜单 `Magic Command Prompt`；确认 `HKCU\Environment\Path` 含 `<安装目录>\bin` |
| `magic` 被其他软件（如另一个 Python 安装的 `magic`）抢先 | 在终端执行 `where magic`；本安装包默认把 `<安装目录>\bin` **追加**到 PATH 末尾；可手动把它移到前面 |
| JIT 报 `no C compiler` / runtime 编译失败 | 确认 `<安装目录>\mingw64\bin\gcc.exe` 存在且可执行；检查 `%USERPROFILE%` 是否可写；重装安装包 |
| AOT 链接报错 | 检查安装目录是否完整（`mingw64\lib`、`mingw64\x86_64-w64-mingw32\lib`）；不要在安装未完成时运行 |
| 卸载后 `PATH` 中有残留 | 运行 `verify_installer.ps1` 可自动校验/恢复；或手动在“环境变量”中删除 `<安装目录>\bin` |
| SmartScreen 拦截 | 核对 `SHA256SUMS.txt` 后选择“仍要运行” |
| 启动安装包即报 `Unable to execute file in the temporary directory ... Error 5` | 不要从受限/沙箱/同步盘目录直接运行；把 `setup.exe` 复制到本机普通目录（如 `%TEMP%`）后运行（验收脚本即采用此方式） |
