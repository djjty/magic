"use strict";
var __createBinding = (this && this.__createBinding) || (Object.create ? (function(o, m, k, k2) {
    if (k2 === undefined) k2 = k;
    var desc = Object.getOwnPropertyDescriptor(m, k);
    if (!desc || ("get" in desc ? !m.__esModule : desc.writable || desc.configurable)) {
      desc = { enumerable: true, get: function() { return m[k]; } };
    }
    Object.defineProperty(o, k2, desc);
}) : (function(o, m, k, k2) {
    if (k2 === undefined) k2 = k;
    o[k2] = m[k];
}));
var __setModuleDefault = (this && this.__setModuleDefault) || (Object.create ? (function(o, v) {
    Object.defineProperty(o, "default", { enumerable: true, value: v });
}) : function(o, v) {
    o["default"] = v;
});
var __importStar = (this && this.__importStar) || (function () {
    var ownKeys = function(o) {
        ownKeys = Object.getOwnPropertyNames || function (o) {
            var ar = [];
            for (var k in o) if (Object.prototype.hasOwnProperty.call(o, k)) ar[ar.length] = k;
            return ar;
        };
        return ownKeys(o);
    };
    return function (mod) {
        if (mod && mod.__esModule) return mod;
        var result = {};
        if (mod != null) for (var k = ownKeys(mod), i = 0; i < k.length; i++) if (k[i] !== "default") __createBinding(result, mod, k[i]);
        __setModuleDefault(result, mod);
        return result;
    };
})();
Object.defineProperty(exports, "__esModule", { value: true });
exports.resolvePythonPath = resolvePythonPath;
exports.ensureMagicPython = ensureMagicPython;
exports.getOutputChannel = getOutputChannel;
const cp = __importStar(require("child_process"));
const fs = __importStar(require("fs"));
const path = __importStar(require("path"));
const vscode = __importStar(require("vscode"));
const OUTPUT_CHANNEL = "Magic Language Server";
function workspaceRoot() {
    const folders = vscode.workspace.workspaceFolders;
    return folders?.[0]?.uri.fsPath;
}
function venvPython(root) {
    const candidates = process.platform === "win32"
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
function whichPython(command) {
    try {
        const result = cp.execFileSync(process.platform === "win32" ? "where" : "which", [command], { encoding: "utf8", windowsHide: true });
        const first = result.split(/\r?\n/).find((line) => line.trim().length > 0);
        return first?.trim();
    }
    catch {
        return undefined;
    }
}
function validateMagicImport(python) {
    try {
        cp.execFileSync(python, ["-c", "import magic; import magic.lsp; import magic.dap"], { encoding: "utf8", windowsHide: true, timeout: 15000 });
        return true;
    }
    catch {
        return false;
    }
}
function resolvePythonPath() {
    const configured = vscode.workspace
        .getConfiguration("magic")
        .get("pythonPath", "")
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
async function ensureMagicPython(output) {
    const python = resolvePythonPath();
    if (!python) {
        output.appendLine("Magic: no Python interpreter found. Set magic.pythonPath or install Python 3.12+.");
        void vscode.window.showWarningMessage("Magic: no Python interpreter found. Set magic.pythonPath in settings.");
        return undefined;
    }
    if (validateMagicImport(python)) {
        output.appendLine(`Magic: using Python at ${python}`);
        return python;
    }
    output.appendLine(`Magic: ${python} cannot import magic. Run "pip install -e ." in the repository root.`);
    void vscode.window.showWarningMessage('Magic: Python cannot import magic. Run "pip install -e ." in the repo root.');
    return undefined;
}
function getOutputChannel() {
    return vscode.window.createOutputChannel(OUTPUT_CHANNEL);
}
//# sourceMappingURL=pythonEnv.js.map