/// <reference types="vite/client" />
import type { XixiDesktopBridge } from "../shared/ipc";

declare global {
  interface Window {
    xixiDesktop?: XixiDesktopBridge;
  }
}

export {};
