<p align="center">
  <img src="https://raw.githubusercontent.com/djjty/magic/master/editors/vscode/assets/icon.png" alt="Magic Language" width="160">
</p>

# Magic VS Code Extension

Official VS Code support for the Magic programming language: syntax highlighting, Language Server (LSP), and Debug Adapter (DAP).

Licensed under the MIT License (see the bundled `LICENSE` file), matching the repository root.

## Prerequisites

1. **Magic toolchain** (language server and debug adapter):
   - **Windows binary installer (recommended)**: install `Magic-0.5.0-windows-x64-setup.exe` from [GitHub Releases](https://github.com/djjty/magic/releases/latest). It bundles `magic-lsp` and `magic-dap`.
   - **Source environment**: Python 3.12+ with the Magic package installed in the workspace `.venv` or on `PATH` (see the repository README).

   If the language server does not start automatically, set `magic.pythonPath` to an interpreter that can import `magic`. For the Windows binary installer, use the bundled interpreter at `<install>\python\python.exe` (default `%LOCALAPPDATA%\Programs\Magic\python\python.exe`).
2. **gcc** — required only by **Magic: Build File**.
3. **gdb** — optional, required only for F5 debugging.

## Install

### VS Code Marketplace (recommended)

Search for **Magic Language** in the Extensions view, or install extension ID `magic-lang.magic-languageuage`:

```powershell
code --install-extension magic-lang.magic-languageuage
```

Marketplace page: [Magic Language](https://marketplace.visualstudio.com/items?itemName=magic-lang.magic-languageuage)

### Offline VSIX

Download `magic-language-0.5.0.vsix` from [GitHub Releases](https://github.com/djjty/magic/releases/latest), then use **Extensions → … → Install from VSIX…**, or:

```powershell
code --install-extension magic-language-0.5.0.vsix
```

Open any `.magic` file — the language server starts automatically once a Magic runtime is configured.

## Settings

| Setting | Default | Description |
|---------|---------|-------------|
| `magic.pythonPath` | `""` | Python interpreter with `magic` installed. Empty = auto-detect `.venv` then PATH. |
| `magic.lspModule` | `magic.lsp` | Module passed to `python -m` for the language server. |
| `magic.trace.server` | `off` | LSP trace level: `off`, `messages`, or `verbose`. |
| `magic.build.debug` | `false` | Pass `--debug` to **Magic: Build File**. |

## Commands

- **Magic: Run File** (Ctrl+Alt+R): save and run the active `.magic` file in a task terminal.
- **Magic: Build File** (Ctrl+Alt+B): save and build a native executable; this also needs a native linker such as GCC.
- **Magic: Restart Language Server**: reconnect the language server, for example after changing Python settings.

On macOS, use Cmd in place of Ctrl. The editor title has a Run button; Build is also available in the editor context menu.

## Development

```bash
cd editors/vscode
npm install
npm run compile
npx @vscode/vsce package
```

Output: `magic-<version>.vsix` in this directory, where `<version>` is the `version` field of `package.json` (currently `0.5.0`).

### F5 Extension Development Host

1. Open `editors/vscode` in VS Code.
2. Run **Run Extension** (F5) from the Debug panel.
3. In the Extension Development Host, open a `.magic` file from the repo.

## Manual E2E Checklist

After installing the VSIX and `pip install -e .`:

- [ ] Open `examples/hello.magic` in the repo — syntax highlighting applies
- [ ] **Problems** panel shows type/ownership diagnostics on open/edit
- [ ] **Hover** on a symbol shows type/signature
- [ ] **Completion** (`Ctrl+Space`) includes keywords, symbols, and standard library modules and members
- [ ] **Go to Definition** (F12) follows `import` and `from … import` aliases into other files
- [ ] **Outline** lists declarations including enums, traits, and type aliases
- [ ] **Go to Symbol in Workspace** finds top-level declarations in unopened `.magic` files
- [ ] Run File and Build File run tasks in the terminal; restarting LSP restores navigation
- [ ] **F5** with GDB stops at a source line; a pending or missing location stays unverified
- [ ] **Magic Language Server** output and the **Debug Console** show launch messages

The debugger builds unoptimized native code. Imported-module and macro-expanded line mappings are limited, and JIT debugging is not supported.

## Architecture

- **Grammar**: TextMate (`syntaxes/magic.tmLanguage.json`) from Magic lexer keywords
- **LSP**: `python -m magic.lsp` via `vscode-languageclient`
- **DAP**: `python -m magic.dap` via `DebugAdapterExecutable`

The extension is published on the [VS Code Marketplace](https://marketplace.visualstudio.com/items?itemName=magic-lang.magic-languageuage), and version-matched `.vsix` artifacts are attached to [GitHub Releases](https://github.com/djjty/magic/releases/latest).

For a release, bump `version` in `package.json`, update this README, run `npm ci`, `npm run compile` and `npm run package`, then publish the resulting `magic-<version>.vsix`. After publishing, install from the Marketplace in a clean VS Code profile and run the Manual E2E Checklist above.
