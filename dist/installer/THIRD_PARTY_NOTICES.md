# Third-party notices for the Magic Windows installer

`Magic-0.5.0-windows-x64-setup.exe` bundles the following third-party components
inside the installed application directory.  Magic itself is licensed under the
MIT License (see `LICENSE`).

| Component | Version | Location in install dir | License / notes |
| --- | --- | --- | --- |
| Magic (`magic-lang`) | 0.5.0 | `python\Lib\site-packages\magic\` | MIT License — Magic contributors; see `LICENSE` |
| CPython (python-build-standalone, uv-managed build) | 3.14.3 | `python\` | PSF License Version 2; see `python\LICENSE.txt` (bundled as `LICENSE_PYTHON.txt` if present, otherwise the license ships inside the CPython distribution) |
| llvmlite (pip wheel cp314-win_amd64) | 0.48.0 | `python\Lib\site-packages\llvmlite\`, `llvmlite.libs\` | BSD 2-Clause; licence texts in `python\Lib\site-packages\llvmlite-0.48.0.dist-info\licenses\` |
| LLVM (as statically linked into llvmlite.dll) | 22.x | inside `llvmlite\binding\llvmlite.dll` | Apache License 2.0 with LLVM Exceptions; see llvmlite's bundled LLVM licence text in its dist-info |
| MinGW-w64 GCC toolchain (WinLibs build, x86_64-posix-sjlj-rev0) | GCC 8.1.0 | `mingw64\` | GCC is GPLv3 with the GCC Runtime Library Exception; binutils GPLv3; MinGW-w64 runtime ZPL/MIT-style; licence texts are in `mingw64\licenses\` (copied from the toolchain) |
| MSVC runtime `msvcp140-*.dll` (vendored with the llvmlite wheel) | VS 2022 redistributable | `python\Lib\site-packages\llvmlite.libs\` | Microsoft Visual C++ Redistributable licence; redistributed as shipped in the llvmlite PyPI wheel |

## Notes

- The MinGW-w64 distribution is redistributed unmodified apart from removing
  components not needed by Magic (C++ and Fortran compilers/front-ends, gdb,
  gcov, 32-bit libraries, OpenSSL under `opt`, docs).  The corresponding
  licence files were copied with the toolchain into `mingw64\licenses\`; GCC
  source is available from the upstream GCC / MinGW-w64 / WinLibs projects.
- No changes were made to the bundled CPython, llvmlite, or GCC binaries.
- The Magic package is copied from the canonical repository working tree
  (`magic\` at version 0.5.0); no source code is modified by the installer
  build.
- The Inno Setup compiler is a build-time tool only and is not included in the
  installed product or the installer payload beyond Inno Setup's standard
  self-extracting installer stub (Inno Setup is free software by Jordan Russell
  and Martijn Laan; see its licence in `packaging\windows\tools\InnoSetup6\app\license.txt`).
