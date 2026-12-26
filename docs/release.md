**English** | [简体中文](../docs_zh/release.md)

# Magic 0.5.0 release checklist

## Validate and tag

- Check `python -m magic --version` prints `magic 0.5.0`. Hatch reads
  `magic/_version.py`, the same version exported as `magic.__version__`.
  Check `CHANGELOG.md` and the VS Code extension version separately.
- Run `python -m pytest tests -q` and `.\scripts\e2e.ps1` from the repo root.
  The smoke script checks exit codes and output for JIT, `magic build`, and
  `mago build` in a fresh project. It needs Python, llvmlite and a C compiler.
- Run `python -m build` and smoke-test the wheel in a clean virtual environment.
- Once the release commit is reviewed and the above checks pass, tag that commit:
  `git tag -a v0.5.0 -m "Magic 0.5.0"`. Push the tag to the configured release
  remote and attach the Python distributions and tested VSIX to the release.
  For example, with remote `origin`: `git push origin v0.5.0`.

## Build and publish the VS Code extension

1. In `editors/vscode`, run `npm ci`, `npm run compile` and `npm run package`.
2. Install the resulting `magic-0.5.0.vsix` with
   `code --install-extension magic-0.5.0.vsix`, then smoke-test syntax, Run File,
   Build File and the language server in a Magic workspace.
3. Before Marketplace publication, create or confirm the publisher in Visual
   Studio Marketplace and match its ID in `package.json`. Complete public
   repository, homepage, issue tracker and icon metadata as described in the
   [extension checklist](../editors/vscode/README.md).
4. With authorized publisher credentials, run `npx vsce login <publisher>`
   and `npx vsce publish --packagePath magic-0.5.0.vsix`. Verify the public
   listing and install its published build. Local packaging does not complete
   the Marketplace item on the roadmap.

## Publish a mago package

1. In the package project, confirm the `mago.toml` name and version, and run
   `mago install --offline` and `mago build` with dependencies already cached.
2. Run `mago publish --dry-run`. Confirm the `.mpg` contains the expected
   sources and that the digest is printed. The dry run does not contact a server.
3. Set `MAGO_REGISTRY` to the real release registry and supply
   `MAGO_REGISTRY_TOKEN` through the release environment. The built-in
   URL is only a placeholder. Run `mago publish --upload` from the same package
   directory.
4. Run `mago info <pkg>` and `mago search <pkg>` to check the published index
   and catalog, then install the exact package version into a disposable
   `MAGO_HOME` and verify the checksum in `mago.lock`. See [mago](mago.md)
   for the registry protocol and configuration order.
