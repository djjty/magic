import * as path from "path";
import * as vscode from "vscode";
import {
  LanguageClient,
  LanguageClientOptions,
  ServerOptions,
  Trace,
} from "vscode-languageclient/node";
import { ensureMagicPython, getOutputChannel } from "./pythonEnv";

let client: LanguageClient | undefined;

function traceSetting(): Trace {
  const value = vscode.workspace
    .getConfiguration("magic")
    .get<string>("trace.server", "off");
  switch (value) {
    case "messages":
      return Trace.Messages;
    case "verbose":
      return Trace.Verbose;
    default:
      return Trace.Off;
  }
}

async function startLanguageClient(
  context: vscode.ExtensionContext,
): Promise<void> {
  const output = getOutputChannel();
  const python = await ensureMagicPython(output);
  if (!python) {
    return;
  }

  const lspModule = vscode.workspace
    .getConfiguration("magic")
    .get<string>("lspModule", "magic.lsp");
  const cwd =
    vscode.workspace.workspaceFolders?.[0]?.uri.fsPath ??
    path.dirname(context.extensionUri.fsPath);

  const serverOptions: ServerOptions = {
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

  const clientOptions: LanguageClientOptions = {
    documentSelector: [{ language: "magic", scheme: "file" }],
    synchronize: {
      configurationSection: "magic",
    },
    outputChannel: output,
  };

  client = new LanguageClient(
    "magicLanguageServer",
    "Magic Language Server",
    serverOptions,
    clientOptions,
  );
  client.setTrace(traceSetting());
  await client.start();
}

function registerDebugAdapter(context: vscode.ExtensionContext): void {
  context.subscriptions.push(
    vscode.debug.registerDebugAdapterDescriptorFactory("magic", {
      createDebugAdapterDescriptor: async () => {
        const output = vscode.window.createOutputChannel("Magic Debug");
        const python = await ensureMagicPython(output);
        if (!python) {
          throw new Error("Magic: Python environment not configured");
        }
        const cwd =
          vscode.workspace.workspaceFolders?.[0]?.uri.fsPath ??
          process.cwd();
        return new vscode.DebugAdapterExecutable(python, ["-m", "magic.dap"], {
          cwd,
        });
      },
    }),
  );

  context.subscriptions.push(
    vscode.debug.registerDebugConfigurationProvider("magic", {
      resolveDebugConfiguration: (
        _folder: vscode.WorkspaceFolder | undefined,
        config: vscode.DebugConfiguration,
      ) => {
        const resolved: vscode.DebugConfiguration = { ...config };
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
          } else {
            resolved.program = "${file}";
          }
        } else if (
          typeof resolved.program === "string" &&
          !path.isAbsolute(resolved.program)
        ) {
          const root = vscode.workspace.workspaceFolders?.[0]?.uri.fsPath;
          if (root) {
            resolved.program = path.join(root, resolved.program);
          }
        }
        return resolved;
      },
    }),
  );
}

export async function activate(
  context: vscode.ExtensionContext,
): Promise<void> {
  registerDebugAdapter(context);
  await startLanguageClient(context);
}

export async function deactivate(): Promise<void> {
  if (client) {
    await client.stop();
    client = undefined;
  }
}
