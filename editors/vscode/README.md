# Magic VS Code Extension

Official VS Code support for the Magic programming language: syntax highlighting, Language Server (LSP), and Debug Adapter (DAP).

Licensed under the MIT License (see the bundled `LICENSE` file), matching the repository root.

## Prerequisites

1. **Python 3.12+** with the Magic package installed:

   ```bash
   cd /path/to/magic
   pip install -e .
   ```

2. **gdb + gcc** (optional, required only for F5 debugging)

## Install from VSIX

1. Build the extension (see below) or use a pre-built artifact from the repo.
2. In VS Code: **Extensions** → **…** menu → **Install from VSIX…**
3. Select `editors/vscode/magic-0.5.0.vsix` (the version matches `package.json`).
4. Open any `.magic` file — LSP starts automatically.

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

This extension is distributed as a local `.vsix` today. Use the checklist below before publishing to the VS Code Marketplace.

## Marketplace publish checklist

Before publishing `magic` to the [VS Code Marketplace](https://marketplace.visualstudio.com/):

- [ ] **Blocker:** add `repository`, `homepage`, `bugs` and `icon` to `package.json`. These are
      deliberately absent today because the repository has no configured git remote and no
      published homepage; the Marketplace renders whatever URL is declared, so a fabricated
      link is worse than none. Fill them in from the real remote before the first publish.
- [ ] Bump `version` in `package.json` and align `magic-*.vsix` artifact name
- [ ] Update `README.md` changelog section with user-visible language/tooling changes
- [ ] Run `npm run compile` and `npx @vscode/vsce package` locally; smoke-test the VSIX
- [ ] Verify `engines.vscode` minimum version matches supported VS Code releases
- [ ] Confirm `publisher` field and Marketplace publisher account ownership
- [ ] Review bundled assets: grammar, snippets, license (`LICENSE`, MIT)
- [ ] Ensure extension does not ship secrets or environment-specific paths
- [ ] Document Python prerequisite (`pip install -e .`) in README for Marketplace users
- [ ] Tag matching release in the git repository and attach built `.vsix` if distributing offline
- [ ] After publish: install from Marketplace in a clean VS Code profile and run the Manual E2E Checklist above
