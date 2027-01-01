import { contextBridge, ipcRenderer } from "electron";
import type { LocalChatStreamEvent, XixiDesktopBridge } from "../shared/ipc";

const bridge: XixiDesktopBridge = {
  connection: {
    getConfig: () => ipcRenderer.invoke("connection:getConfig"),
    saveConfig: (input) => ipcRenderer.invoke("connection:saveConfig", input),
    clearToken: () => ipcRenderer.invoke("connection:clearToken"),
    testConnection: () => ipcRenderer.invoke("connection:testConnection"),
    fetchServer: (req) => ipcRenderer.invoke("connection:fetchServer", req),
  },
  localProviders: {
    probeCodexLogin: () => ipcRenderer.invoke("localProviders:probeCodexLogin"),
    discoverProviders: () => ipcRenderer.invoke("localProviders:discoverProviders"),
    testMinimalInference: (input) =>
      ipcRenderer.invoke("localProviders:testMinimalInference", input),
    readProbeDiagnostics: () => ipcRenderer.invoke("localProviders:readProbeDiagnostics"),
  },
  localChat: {
    sendTurn: (input) => ipcRenderer.invoke("localChat:sendTurn", input),
    cancelTurn: (runId) => ipcRenderer.invoke("localChat:cancelTurn", runId),
    getActiveRuns: () => ipcRenderer.invoke("localChat:getActiveRuns"),
    onEvent: (listener) => {
      const wrapped = (_event: Electron.IpcRendererEvent, payload: LocalChatStreamEvent) => {
        listener(payload);
      };
      ipcRenderer.on("localChat:event", wrapped);
      return () => {
        ipcRenderer.removeListener("localChat:event", wrapped);
      };
    },
  },
};

contextBridge.exposeInMainWorld("xixiDesktop", bridge);
