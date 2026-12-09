import * as vscode from "vscode";
import {
  LanguageClient,
  LanguageClientOptions,
  ServerOptions,
} from "vscode-languageclient/node";

let client: LanguageClient | undefined;

export function activate(context: vscode.ExtensionContext): void {
  const config = vscode.workspace.getConfiguration("tff");
  const executable = config.get<string>("executablePath", "tff");
  const safeMode = config.get<boolean>("safeMode", false);

  const args = ["lsp", "--stdio"];
  const workspaceRoot = vscode.workspace.workspaceFolders?.[0]?.uri.fsPath;
  if (workspaceRoot) {
    args.push("--project", workspaceRoot);
  }
  if (safeMode) {
    args.push("--safe-mode");
  }

  const serverOptions: ServerOptions = {
    command: executable,
    args,
  };

  const clientOptions: LanguageClientOptions = {
    documentSelector: [{ scheme: "file", language: "sql" }],
    synchronize: {
      fileEvents: vscode.workspace.createFileSystemWatcher("**/*.{sql,yaml,yml}"),
    },
  };

  client = new LanguageClient(
    "tff",
    "Transformation Fitness Functions (tff)",
    serverOptions,
    clientOptions
  );

  context.subscriptions.push(client);
  void client.start();
}

export async function deactivate(): Promise<void> {
  if (client) {
    await client.stop();
  }
}
