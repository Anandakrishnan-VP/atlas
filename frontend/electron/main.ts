/**
 * ATLAS — Electron Main Process (Native Desktop Application Shell)
 * Role: Runs ATLAS as standalone PC software with single-instance lock, silent local
 *       orchestrator lifecycle, OS System Tray, and native folder-picker/OS IPC.
 * Depends on: electron, child_process, net, frontend/server.ts
 */

import {
  app,
  BrowserWindow,
  Menu,
  Tray,
  dialog,
  globalShortcut,
  ipcMain,
  nativeImage,
  nativeTheme,
  session,
  shell,
} from "electron";
import { ChildProcess, spawn } from "child_process";
import net from "net";
import path from "path";
import fs from "fs";

let mainWindow: BrowserWindow | null = null;
let tray: Tray | null = null;
let serverProc: ChildProcess | null = null;
let activePort = 3000;
let isQuitting = false;
let activeShortcutLabel = "Off (Permission required)";

// Clean geometric desktop icon embedded as SVG data URL -> nativeImage
const TRAY_SVG = `<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64" viewBox="0 0 64 64">
  <rect x="4" y="4" width="56" height="56" rx="14" fill="#18181B"/>
  <path d="M32 16L19 48H25.5L28.4 40.5H35.6L38.5 48H45L32 16ZM29.9 35.5L32 29.8L34.1 35.5H29.9Z" fill="#FFFFFF"/>
</svg>`;

function getAppRoot(): string {
  // Works both in dev (`electron .`) and packaged app resources
  const candidate = path.resolve(__dirname, "..");
  if (fs.existsSync(path.join(candidate, "frontend", "server.ts"))) {
    return candidate;
  }
  return process.cwd();
}

function findAvailablePort(startPort: number): Promise<number> {
  return new Promise((resolve) => {
    const srv = net.createServer();
    srv.unref();
    srv.on("error", () => resolve(findAvailablePort(startPort + 1)));
    srv.listen(startPort, "127.0.0.1", () => {
      srv.close(() => resolve(startPort));
    });
  });
}

async function waitForServer(port: number, timeoutMs = 20000): Promise<boolean> {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    try {
      const res = await fetch(`http://127.0.0.1:${port}/`);
      if (res.ok) return true;
    } catch {
      // Wait cleanly
    }
    await new Promise((r) => setTimeout(r, 300));
  }
  return false;
}

function startLocalServices(port: number): void {
  const rootDir = getAppRoot();
  const serverScript = path.join(rootDir, "frontend", "server.ts");
  const tsxCli = path.join(rootDir, "node_modules", "tsx", "dist", "cli.mjs");

  const useBundledTsx = fs.existsSync(tsxCli);
  const cmd = useBundledTsx ? process.execPath : "npx";
  const args = useBundledTsx ? [tsxCli, serverScript] : ["tsx", serverScript];

  serverProc = spawn(cmd, args, {
    cwd: rootDir,
    env: {
      ...process.env,
      PORT: String(port),
      ATLAS_DESKTOP: "1",
      ...(useBundledTsx ? { ELECTRON_RUN_AS_NODE: "1" } : {}),
    },
    windowsHide: true,
    shell: !useBundledTsx && process.platform === "win32",
    stdio: ["ignore", "pipe", "pipe"],
  });

  serverProc.stdout?.on("data", (d) => process.stdout.write(d));
  serverProc.stderr?.on("data", (d) => process.stderr.write(d));
}

function getBrandAsset(...segments: string[]): string | null {
  const candidates = [
    path.join(getAppRoot(), "assets", "brand", ...segments),
    path.join(process.resourcesPath || "", "app.asar.unpacked", "assets", "brand", ...segments),
    path.join(process.resourcesPath || "", "assets", "brand", ...segments),
  ];
  for (const p of candidates) {
    if (p && fs.existsSync(p)) return p;
  }
  return null;
}

function getAppWindowIcon(): Electron.NativeImage | string {
  if (process.platform === "win32") {
    const ico = getBrandAsset("ico", "atlas-app.ico");
    if (ico) return ico;
  }
  const png256 = getBrandAsset("png", "atlas-icon-256.png");
  if (png256) return nativeImage.createFromPath(png256);
  return nativeImage.createFromDataURL(
    `data:image/svg+xml;base64,${Buffer.from(TRAY_SVG).toString("base64")}`
  );
}

function getTrayIcon(): Electron.NativeImage | string {
  const dark = nativeTheme.shouldUseDarkColors;
  if (process.platform === "win32") {
    const ico = getBrandAsset("ico", dark ? "atlas-tray-dark-mode.ico" : "atlas-tray-light-mode.ico");
    if (ico) return ico;
  }
  if (process.platform === "darwin") {
    const png16 = getBrandAsset("png", "atlas-tray-light-mode-16.png");
    const png32 = getBrandAsset("png", "atlas-tray-light-mode-32.png");
    if (png16 && png32) {
      const img = nativeImage.createEmpty();
      img.addRepresentation({ scaleFactor: 1.0, width: 16, height: 16, buffer: fs.readFileSync(png16) });
      img.addRepresentation({ scaleFactor: 2.0, width: 32, height: 32, buffer: fs.readFileSync(png32) });
      img.setTemplateImage(true);
      return img;
    }
  }
  const png24 = getBrandAsset("png", dark ? "atlas-tray-dark-mode-24.png" : "atlas-tray-light-mode-24.png");
  if (png24) return nativeImage.createFromPath(png24);
  return nativeImage.createFromDataURL(
    `data:image/svg+xml;base64,${Buffer.from(TRAY_SVG).toString("base64")}`
  );
}

function createTray(): void {
  tray = new Tray(getTrayIcon());
  tray.setToolTip("ATLAS — Personal PC Assistant");
  nativeTheme.on("updated", () => {
    try {
      tray?.setImage(getTrayIcon());
    } catch {
      // Ignore transient theme updates
    }
  });
  const menu = Menu.buildFromTemplate([
    {
      label: "Open ATLAS",
      click: () => {
        if (!mainWindow) createWindow();
        else {
          mainWindow.show();
          mainWindow.focus();
        }
      },
    },
    {
      label: "PC Health & Permissions",
      click: () => {
        if (!mainWindow) createWindow();
        mainWindow?.show();
        mainWindow?.webContents.send("navigate-view", "pc");
      },
    },
    { type: "separator" },
    {
      label: "Quit ATLAS",
      click: () => {
        isQuitting = true;
        app.quit();
      },
    },
  ]);
  tray.setContextMenu(menu);
  tray.on("double-click", () => {
    mainWindow?.show();
    mainWindow?.focus();
  });
}

function createWindow(): void {
  mainWindow = new BrowserWindow({
    width: 1260,
    height: 820,
    minWidth: 960,
    minHeight: 640,
    title: "ATLAS",
    icon: getAppWindowIcon(),
    backgroundColor: "#F6F7F9",
    autoHideMenuBar: true,
    show: false,
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
    },
  });

  mainWindow.once("ready-to-show", () => {
    mainWindow?.show();
  });

  mainWindow.on("close", (evt) => {
    if (!isQuitting && tray) {
      evt.preventDefault();
      mainWindow?.hide();
    }
  });

  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (url.startsWith("https://") || url.startsWith("http://")) {
      shell.openExternal(url);
    }
    return { action: "deny" };
  });

  mainWindow.loadURL(`http://127.0.0.1:${activePort}/`);
}

function summonWindow(): void {
  if (!mainWindow) {
    createWindow();
    return;
  }
  if (mainWindow.isVisible() && mainWindow.isFocused()) {
    mainWindow.hide();
    return;
  }
  if (mainWindow.isMinimized()) mainWindow.restore();
  mainWindow.show();
  mainWindow.focus();
  mainWindow.webContents.send("focus-composer");
}

function getSavedHotkeyState(): { enabled: boolean; combo: string } {
  const rootDir = getAppRoot();
  let enabled = false;
  let combo = "Alt+Space";
  try {
    const permPath = path.join(rootDir, "data", "pc_permissions.json");
    if (fs.existsSync(permPath)) {
      const perms = JSON.parse(fs.readFileSync(permPath, "utf-8"));
      enabled = Boolean(perms?.global_hotkey);
    }
  } catch {
    enabled = false;
  }
  try {
    const setPath = path.join(rootDir, "data", "atlas_settings.json");
    if (fs.existsSync(setPath)) {
      const settings = JSON.parse(fs.readFileSync(setPath, "utf-8"));
      if (typeof settings?.global_hotkey_combo === "string" && settings.global_hotkey_combo.trim()) {
        combo = settings.global_hotkey_combo.trim();
      }
    }
  } catch {
    combo = "Alt+Space";
  }
  return { enabled, combo };
}

function applyHotkeyState(enabled: boolean, combo = "Alt+Space"): { enabled: boolean; active: boolean; shortcut: string } {
  try {
    globalShortcut.unregisterAll();
  } catch {
    // Ignore unregister errors during shutdown
  }
  if (!enabled) {
    activeShortcutLabel = "Off (Permission required)";
    return { enabled: false, active: false, shortcut: activeShortcutLabel };
  }
  const allowed = ["Alt+Space", "CommandOrControl+Shift+Space", "CommandOrControl+Shift+A"];
  const primary = allowed.includes(combo) ? combo : "Alt+Space";
  const candidates = Array.from(new Set([primary, "CommandOrControl+Shift+Space", "CommandOrControl+Shift+A"]));
  let registered = false;
  for (const acc of candidates) {
    try {
      if (globalShortcut.register(acc, summonWindow)) {
        activeShortcutLabel = acc.replace("CommandOrControl", "Ctrl");
        registered = true;
        break;
      }
    } catch {
      // Try next candidate if primary key combo is claimed by OS
    }
  }
  if (!registered) {
    activeShortcutLabel = "Unavailable (in use)";
  }
  return { enabled: true, active: registered, shortcut: activeShortcutLabel };
}

// Single-instance desktop app lock
const gotLock = app.requestSingleInstanceLock();
if (!gotLock) {
  app.quit();
} else {
  app.on("second-instance", () => {
    if (mainWindow) {
      if (mainWindow.isMinimized()) mainWindow.restore();
      mainWindow.show();
      mainWindow.focus();
    }
  });

  app.whenReady().then(async () => {
    // Allow microphone access cleanly for localhost UI voice input inside Electron
    session.defaultSession.setPermissionCheckHandler((_wc, permission) => {
      return permission === "media" || permission === "audioCapture" || permission === "microphone";
    });
    session.defaultSession.setPermissionRequestHandler((_wc, permission, callback) => {
      callback(permission === "media" || permission === "audioCapture" || permission === "microphone");
    });

    // Register native desktop IPC helpers
    ipcMain.handle("atlas:pick-folder", async () => {
      if (!mainWindow) return { canceled: true };
      const res = await dialog.showOpenDialog(mainWindow, {
        title: "Choose Folder ATLAS May Read",
        properties: ["openDirectory"],
      });
      return { canceled: res.canceled, folder: res.filePaths?.[0] || null };
    });

    ipcMain.handle("atlas:open-external", async (_evt, url: string) => {
      if (typeof url === "string" && (url.startsWith("https://") || url.startsWith("http://"))) {
        await shell.openExternal(url);
        return true;
      }
      return false;
    });

    ipcMain.handle("atlas:runtime-info", async () => ({
      isDesktop: true,
      platform: process.platform,
      version: app.getVersion(),
      shortcut: activeShortcutLabel,
    }));

    ipcMain.handle("atlas:get-auto-launch", async () => {
      try {
        return { openAtLogin: Boolean(app.getLoginItemSettings().openAtLogin) };
      } catch {
        return { openAtLogin: false };
      }
    });

    ipcMain.handle("atlas:set-auto-launch", async (_evt, enabled: boolean) => {
      try {
        app.setLoginItemSettings({ openAtLogin: Boolean(enabled) });
        return { openAtLogin: Boolean(app.getLoginItemSettings().openAtLogin) };
      } catch (err: any) {
        return { openAtLogin: false, error: err?.message || "Could not update login setting" };
      }
    });

    ipcMain.handle("atlas:sync-hotkey", async (_evt, enabled: boolean, combo?: string) => {
      return applyHotkeyState(Boolean(enabled), combo || "Alt+Space");
    });

    activePort = await findAvailablePort(3000);
    startLocalServices(activePort);
    await waitForServer(activePort, 20000);

    createTray();
    createWindow();
    const initialHotkey = getSavedHotkeyState();
    applyHotkeyState(initialHotkey.enabled, initialHotkey.combo);
  });

  app.on("before-quit", () => {
    isQuitting = true;
    globalShortcut.unregisterAll();
    serverProc?.kill();
  });

  app.on("window-all-closed", () => {
    if (process.platform !== "darwin" && isQuitting) {
      app.quit();
    }
  });
}
