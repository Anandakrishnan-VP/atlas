/**
 * ATLAS — Electron Preload IPC Bridge
 * Exposes safe, tightly-scoped desktop OS capabilities to the renderer UI.
 */

import { contextBridge, ipcRenderer } from "electron";

contextBridge.exposeInMainWorld("atlasDesktop", {
  isDesktop: true,
  platform: process.platform,
  pickFolder: (): Promise<{ canceled: boolean; folder?: string | null }> =>
    ipcRenderer.invoke("atlas:pick-folder"),
  openExternal: (url: string): Promise<boolean> =>
    ipcRenderer.invoke("atlas:open-external", url),
  getRuntimeInfo: (): Promise<{ isDesktop: boolean; platform: string; version: string; shortcut?: string }> =>
    ipcRenderer.invoke("atlas:runtime-info"),
  getAutoLaunch: (): Promise<{ openAtLogin: boolean }> =>
    ipcRenderer.invoke("atlas:get-auto-launch"),
  setAutoLaunch: (enabled: boolean): Promise<{ openAtLogin: boolean; error?: string }> =>
    ipcRenderer.invoke("atlas:set-auto-launch", enabled),
  syncHotkey: (
    enabled: boolean,
    combo?: string
  ): Promise<{ enabled: boolean; active: boolean; shortcut: string }> =>
    ipcRenderer.invoke("atlas:sync-hotkey", enabled, combo),
  openFullView: (viewId?: string): Promise<boolean> =>
    ipcRenderer.invoke("atlas:open-full-view", viewId),
  hideMini: (): Promise<boolean> =>
    ipcRenderer.invoke("atlas:hide-mini"),
  setMiniPinned: (pinned: boolean): Promise<{ pinned: boolean }> =>
    ipcRenderer.invoke("atlas:set-mini-pinned", pinned),
  setMiniBusy: (busy: boolean): Promise<{ busy: boolean }> =>
    ipcRenderer.invoke("atlas:set-mini-busy", busy),
  isMiniVisible: (): Promise<boolean> =>
    ipcRenderer.invoke("atlas:is-mini-visible"),
  notify: (title: string, body: string, viewId?: string): Promise<boolean> =>
    ipcRenderer.invoke("atlas:notify", title, body, viewId),
  onNavigateView: (callback: (viewId: string) => void) => {
    ipcRenderer.on("navigate-view", (_evt, viewId: string) => callback(viewId));
  },
  onFocusComposer: (callback: () => void) => {
    ipcRenderer.on("focus-composer", () => callback());
  },
});
