import { app, BrowserWindow, dialog, ipcMain, safeStorage } from "electron";
import path from "node:path";
import type { LocalChatStreamEvent } from "../shared/ipc";
import { CodexAppServerAdapter } from "./codexAdapter";
import { ConnectionStore } from "./connectionStore";
import { registerIpcHandlers } from "./ipcHandlers";
import { LocalChatOrchestrator } from "./localChatOrchestrator";

let mainWindow: BrowserWindow | null = null;
let orchestrator: LocalChatOrchestrator | null = null;
let forceClosing = false;

function broadcastChatEvent(event: LocalChatStreamEvent): void {
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.webContents.send("localChat:event", event);
  }
}

function createWindow(): void {
  mainWindow = new BrowserWindow({
    width: 1440,
    height: 920,
    minWidth: 960,
    minHeight: 640,
    title: "Xixi · AI 原生科研工作台",
    backgroundColor: "#ffffff",
    webPreferences: {
      preload: path.join(__dirname, "preload.cjs"),
      sandbox: true,
      contextIsolation: true,
      nodeIntegration: false,
      webSecurity: true,
    },
  });

  mainWindow.on("close", (event) => {
    if (forceClosing || !orchestrator) return;
    const active = orchestrator.getActiveRuns();
    if (active.length === 0) return;
    event.preventDefault();
    const choice = dialog.showMessageBoxSync(mainWindow!, {
      type: "warning",
      buttons: ["停止分析并退出", "取消"],
      defaultId: 1,
      cancelId: 1,
      title: "当前有正在进行的 Codex 分析",
      message: `检测到 ${active.length} 项正在进行的本机 Codex 分析。退出将先通知服务器取消并回收本机子进程。`,
    });
    if (choice === 0) {
      forceClosing = true;
      void orchestrator.cancelAllAndShutdown().finally(() => {
        mainWindow?.close();
      });
    }
  });

  const devUrl = process.env.XIXI_RENDERER_URL;
  if (devUrl) {
    void mainWindow.loadURL(devUrl);
  } else {
    void mainWindow.loadFile(path.join(__dirname, "..", "dist", "index.html"));
  }
}

void app.whenReady().then(() => {
  const userDataDir = app.getPath("userData");
  const connectionStore = new ConnectionStore(userDataDir, safeStorage);
  const codexAdapter = new CodexAppServerAdapter(userDataDir);
  orchestrator = new LocalChatOrchestrator(connectionStore, codexAdapter, broadcastChatEvent);

  registerIpcHandlers(ipcMain, {
    connectionStore,
    codexAdapter,
    chatOrchestrator: orchestrator,
  });

  createWindow();

  app.on("activate", () => {
    if (BrowserWindow.getAllWindows().length === 0) {
      createWindow();
    }
  });
});

app.on("before-quit", (event) => {
  if (!orchestrator || forceClosing) return;
  const active = orchestrator.getActiveRuns();
  if (active.length > 0) {
    event.preventDefault();
    forceClosing = true;
    void orchestrator.cancelAllAndShutdown().finally(() => {
      app.quit();
    });
  }
});

app.on("window-all-closed", () => {
  if (process.platform !== "darwin") {
    app.quit();
  }
});
