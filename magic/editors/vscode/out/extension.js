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
exports.activate = activate;
exports.deactivate = deactivate;
const path = __importStar(require("path"));
const vscode = __importStar(require("vscode"));
const node_1 = require("vscode-languageclient/node");
const pythonEnv_1 = require("./pythonEnv");
let client;
function traceSetting() {
    const value = vscode.workspace
        .getConfiguration("magic")
        .get("trace.server", "off");
    switch (value) {
        case "messages":
            return node_1.Trace.Messages;
        case "verbose":
            return node_1.Trace.Verbose;
        default:
            return node_1.Trace.Off;
    }
}
async function startLanguageClient(context) {
    const output = (0, pythonEnv_1.getOutputChannel)();
    const python = await (0, pythonEnv_1.ensureMagicPython)(output);
    if (!python) {
        return;
    }
    const lspModule = vscode.workspace
        .getConfiguration("magic")
        .get("lspModule", "magic.lsp");
    const cwd = vscode.workspace.workspaceFolders?.[0]?.uri.fsPath ??
        path.dirname(context.extensionUri.fsPath);
    const serverOptions = {
        run: {
            command: python,
            args: ["-m", lspModule],
            options: { cwd },
        },
        debug: {
            command: python,
            args: ["-m", lspModule],
            options: { cwd },
        },
    };
    const clientOptions = {
        documentSelector: [{ language: "magic", scheme: "file" }],
        synchronize: {
            configurationSection: "magic",
        },
        outputChannel: output,
    };
    client = new node_1.LanguageClient("magicLanguageServer", "Magic Language Server", serverOptions, clientOptions);
    client.setTrace(traceSetting());
    await client.start();
}
function registerDebugAdapter(context) {
    context.subscriptions.push(vscode.debug.registerDebugAdapterDescriptorFactory("magic", {
        createDebugAdapterDescriptor: async () => {
            const output = vscode.window.createOutputChannel("Magic Debug");
            const python = await (0, pythonEnv_1.ensureMagicPython)(output);
            if (!python) {
                throw new Error("Magic: Python environment not configured");
            }
            const cwd = vscode.workspace.workspaceFolders?.[0]?.uri.fsPath ??
                process.cwd();
            return new vscode.DebugAdapterExecutable(python, ["-m", "magic.dap"], {
                cwd,
            });
        },
    }));
    context.subscriptions.push(vscode.debug.registerDebugConfigurationProvider("magic", {
        resolveDebugConfiguration: (_folder, config) => {
            const resolved = { ...config };
            if (!resolved.type) {
                resolved.type = "magic";
            }
            if (!resolved.request) {
                resolved.request = "launch";
            }
            if (!resolved.name) {
                resolved.name = "Debug Magic File";
            }
            if (!resolved.program) {
                const active = vscode.window.activeTextEditor;
                if (active?.document.languageId === "magic") {
                    resolved.program = active.document.uri.fsPath;
                }
                else {
                    resolved.program = "${file}";
                }
            }
            else if (typeof resolved.program === "string" &&
                !path.isAbsolute(resolved.program)) {
                const root = vscode.workspace.workspaceFolders?.[0]?.uri.fsPath;
                if (root) {
                    resolved.program = path.join(root, resolved.program);
                }
            }
            return resolved;
        },
    }));
}
async function activate(context) {
    registerDebugAdapter(context);
    await startLanguageClient(context);
}
async function deactivate() {
    if (client) {
        await client.stop();
        client = undefined;
    }
}
//# sourceMappingURL=extension.js.map