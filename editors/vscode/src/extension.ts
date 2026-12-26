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
let lifecycle = Promise.resolve();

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

  const next = new LanguageClient(
    "magicLanguageServer",
    "Magic Language Server",
    serverOptions,
    clientOptions,
  );
  await next.setTrace(traceSetting());
  await next.start();
  client = next;
}

function restartLanguageClient(context: vscode.ExtensionContext): Promise<void> {
  lifecycle = lifecycle.then(async () => {
    const previous = client;
    client = undefined;
    await previous?.dispose();
    await startLanguageClient(context);
  }).catch((error: unknown) => {
    getOutputChannel().appendLine(`Magic: language server startup failed: ${String(error)}`);
    void vscode.window.showErrorMessage("Magic: language server startup failed. See the Magic output.");
  });
  return lifecycle;
}

async function runFile(build: boolean): Promise<void> {
  const document = vscode.window.activeTextEditor?.document;
  if (!document || document.languageId !== "magic" || document.uri.scheme !== "file") {
    void vscode.window.showWarningMessage("Magic: open a saved .magic file first.");
    return;
  }
  if (document.isDirty && !(await document.save())) {
    return;
  }
  const python = await ensureMagicPython(getOutputChannel());
  if (!python) {
    return;
  }
  const folder = vscode.workspace.getWorkspaceFolder(document.uri);
  const args = ["-m", "magic", ...(build ? ["build"] : []), document.uri.fsPath];
  if (build && vscode.workspace.getConfiguration("magic", document.uri).get("build.debug", false)) {
    args.push("--debug");
  }
  const task = new vscode.Task(
    { type: "magic", command: build ? "build" : "run" },
    folder ?? vscode.TaskScope.Global,
    build ? "Build File" : "Run File",
    "Magic",
    new vscode.ProcessExecution(python, args, { cwd: path.dirname(document.uri.fsPath) }),
  );
  if (build) {
    task.group = vscode.TaskGroup.Build;
  }
  await vscode.tasks.executeTask(task);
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
        folder: vscode.WorkspaceFolder | undefined,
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
          !path.isAbsolute(resolved.program) &&
          !resolved.program.includes("${")
        ) {
          const root = folder?.uri.fsPath ?? vscode.workspace.workspaceFolders?.[0]?.uri.fsPath;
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
  context.subscriptions.push(
    vscode.commands.registerCommand("magic.runFile", () => runFile(false)),
    vscode.commands.registerCommand("magic.buildFile", () => runFile(true)),
    vscode.commands.registerCommand("magic.restartLsp", () => restartLanguageClient(context)),
  );
  await restartLanguageClient(context);
}

export async function deactivate(): Promise<void> {
  await lifecycle;
  if (client) {
    await client.dispose();
    client = undefined;
  }
}
