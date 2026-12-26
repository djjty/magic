# Magic brand assets

Transparent-background brand artwork for the Magic programming language.

The mark is an original vector illustration: a luminous four-point wish-star at
the tip of a violet wand, set on a deep-indigo rounded badge. Gold and cyan
sparks make the "magic" theme readable even at 16 px. The badge exterior is
fully transparent (alpha 0), so it sits cleanly on light or dark surfaces.

| File | Purpose |
|------|---------|
| [`magic-logo.svg`](magic-logo.svg) | Master vector mark (1024×1024 viewbox, transparent exterior) |
| [`magic-logo.png`](magic-logo.png) | 1024×1024 transparent PNG |
| [`magic-logo-256.png`](magic-logo-256.png) | 256×256 PNG used for the VS Code extension icon |
| [`magic-logo.ico`](magic-logo.ico) | Multi-resolution Windows icon (16, 24, 32, 48, 64, 128, 256 px) used by the installer and native launchers |
| [`magic-banner.svg`](magic-banner.svg) | Self-contained vector lockup (mark + wordmark + subtitle) for the README header |
| [`magic-banner.png`](magic-banner.png) | 1600×600 transparent banner used at the top of both READMEs |

Where the mark is used:

- `Magic-0.5.0-windows-x64-setup.exe` and the installed `magic` / `mago` /
  `magic-lsp` / `magic-dap` launchers (embedded Win32 icon resource, built from
  `magic-logo.ico` by `packaging/windows/build_installer.ps1`);
- installer Start Menu shortcuts and the uninstall display icon;
- the VS Code extension icon inside `magic-0.5.0.vsix` and on the Marketplace
  listing (`editors/vscode/package.json` → `icon`);
- the top of [`README.md`](../README.md) and [`README_ZH.md`](../README_ZH.md).

Palette: midnight indigo `#090720` → violet `#4C1D95` / `#6D28D9` / `#8B5CF6`,
ice cyan `#A5F3FC` / `#E0F2FE`, wish-gold `#FDE68A` / `#FBBF24`, with white
highlights.

The artwork is original to this project and is covered by the repository's
[MIT license](../LICENSE).
