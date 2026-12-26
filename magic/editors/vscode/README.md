# Magic VS Code Extension

Official VS Code support for the Magic programming language: syntax highlighting, Language Server (LSP), and Debug Adapter (DAP).

Licensed under the [MIT License](LICENSE), matching the repository root.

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
3. Select `editors/vscode/magic-0.4.2.vsix` (the version matches `package.json`).
4. Open any `.magic` file — LSP starts automatically.

## Settings

| Setting | Default | Description |
|---------|---------|-------------|
| `magic.pythonPath` | `""` | Python interpreter with `magic` installed. Empty = auto-detect `.venv` then PATH. |
| `magic.lspModule` | `magic.lsp` | Module passed to `python -m` for the language server. |
| `magic.trace.server` | `off` | LSP trace level: `off`, `messages`, or `verbose`. |

## Development

```bash
cd editors/vscode
npm install
npm run compile
npx @vscode/vsce package
```

Output: `magic-<version>.vsix` in this directory, where `<version>` is the `version` field of `package.json` (currently `0.4.2`).

### F5 Extension Development Host

1. Open `editors/vscode` in VS Code.
2. Run **Run Extension** (F5) from the Debug panel.
3. In the Extension Development Host, open a `.magic` file from the repo.

## Manual E2E Checklist

After installing the VSIX and `pip install -e .`:

- [ ] Open `examples/hello.magic` in the repo — syntax highlighting applies
- [ ] **Problems** panel shows type/ownership diagnostics on open/edit
- [ ] **Hover** on a symbol shows type/signature
- [ ] **Completion** (`Ctrl+Space`) includes keywords, symbols, stdlib modules
- [ ] **Go to Definition** (F12) jumps to the symbol definition
- [ ] **Outline** (document symbols) lists functions/classes
- [ ] **F5** starts Magic debug session (requires gdb; breakpoints may show `verified: false`)
- [ ] **Output** panels: `Magic Language Server` and `Magic Debug` show startup logs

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
