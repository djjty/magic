import * as cp from "child_process";
import * as fs from "fs";
import * as path from "path";
import * as vscode from "vscode";

const OUTPUT_CHANNEL = "Magic Language Server";

function workspaceRoot(): string | undefined {
  const folders = vscode.workspace.workspaceFolders;
  return folders?.[0]?.uri.fsPath;
}

function venvPython(root: string): string | undefined {
  const candidates =
    process.platform === "win32"
      ? [path.join(root, ".venv", "Scripts", "python.exe")]
      : [
          path.join(root, ".venv", "bin", "python"),
          path.join(root, ".venv", "bin", "python3"),
        ];
  for (const candidate of candidates) {
    if (fs.existsSync(candidate)) {
      return candidate;
    }
  }
  return undefined;
}

function whichPython(command: string): string | undefined {
  try {
    const result = cp.execFileSync(
      process.platform === "win32" ? "where" : "which",
      [command],
      { encoding: "utf8", windowsHide: true },
    );
    const first = result.split(/\r?\n/).find((line: string) => line.trim().length > 0);
    return first?.trim();
  } catch {
    return undefined;
  }
}

function validateMagicImport(python: string): boolean {
  try {
    cp.execFileSync(
      python,
      ["-c", "import magic; import magic.lsp; import magic.dap"],
      { encoding: "utf8", windowsHide: true, timeout: 15000 },
    );
    return true;
  } catch {
    return false;
  }
}

export function resolvePythonPath(): string | undefined {
  const configured = vscode.workspace
    .getConfiguration("magic")
    .get<string>("pythonPath", "")
    .trim();
  if (configured) {
    return configured;
  }

  const root = workspaceRoot();
  if (root) {
    const fromVenv = venvPython(root);
    if (fromVenv) {
      return fromVenv;
    }
  }

  return whichPython("python") ?? whichPython("python3");
}

export async function ensureMagicPython(
  output: vscode.OutputChannel,
): Promise<string | undefined> {
  const python = resolvePythonPath();
  if (!python) {
    output.appendLine(
      "Magic: no Python interpreter found. Set magic.pythonPath or install Python 3.12+.",
    );
    void vscode.window.showWarningMessage(
      "Magic: no Python interpreter found. Set magic.pythonPath in settings.",
    );
    return undefined;
  }

  if (validateMagicImport(python)) {
    output.appendLine(`Magic: using Python at ${python}`);
    return python;
  }

  output.appendLine(
    `Magic: ${python} cannot import magic. Run "pip install -e ." in the repository root.`,
  );
  void vscode.window.showWarningMessage(
    'Magic: Python cannot import magic. Run "pip install -e ." in the repo root.',
  );
  return undefined;
}

export function getOutputChannel(): vscode.OutputChannel {
  return vscode.window.createOutputChannel(OUTPUT_CHANNEL);
}
