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
  Notification,
  Tray,
  dialog,
  globalShortcut,
  ipcMain,
  nativeImage,
  nativeTheme,
  screen,
  session,
  shell,
} from "electron";
import { ChildProcess, spawn } from "child_process";
import net from "net";
import path from "path";
import fs from "fs";

let mainWindow: BrowserWindow | null = null;
let miniWindow: BrowserWindow | null = null;
let tray: Tray | null = null;
let serverProc: ChildProcess | null = null;
let activePort = 3000;
let isQuitting = false;
let activeShortcutLabel = "Off (Permission required)";
let notifPollTimer: NodeJS.Timeout | null = null;
let isPollingNotifs = false;
let miniPinned = false;
let miniBusy = false;
let miniSuppressBlurUntil = 0;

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

function openFullView(viewId?: string): void {
  if (miniWindow && miniWindow.isVisible()) {
    miniWindow.hide();
  }
  if (!mainWindow) {
    createWindow();
  } else {
    if (mainWindow.isMinimized()) mainWindow.restore();
    mainWindow.show();
    mainWindow.focus();
  }
  if (viewId) {
    mainWindow?.webContents.send("navigate-view", viewId);
  }
}

function positionMiniWindow(): void {
  if (!miniWindow) return;
  const [winW, winH] = miniWindow.getSize();
  const margin = 12;
  let anchorX: number | null = null;
  let anchorY: number | null = null;
  let workArea = screen.getPrimaryDisplay().workArea;

  if (tray) {
    try {
      const tb = tray.getBounds();
      if (tb && tb.width > 0 && tb.height > 0) {
        workArea = screen.getDisplayNearestPoint({ x: tb.x, y: tb.y }).workArea;
        anchorX = Math.round(tb.x + tb.width / 2 - winW / 2);
        // Place above taskbar when tray is near bottom, below menu bar when tray is near top
        const trayInUpperHalf = tb.y < workArea.y + workArea.height / 2;
        anchorY = trayInUpperHalf ? tb.y + tb.height + margin : tb.y - winH - margin;
      }
    } catch {
      // Fallback to bottom-right of primary workArea
    }
  }

  let x = anchorX !== null ? anchorX : workArea.x + workArea.width - winW - margin;
  let y = anchorY !== null ? anchorY : workArea.y + workArea.height - winH - margin;
  x = Math.max(workArea.x + margin, Math.min(x, workArea.x + workArea.width - winW - margin));
  y = Math.max(workArea.y + margin, Math.min(y, workArea.y + workArea.height - winH - margin));
  miniWindow.setPosition(x, y, false);
}

function createMiniWindow(): void {
  miniWindow = new BrowserWindow({
    width: 390,
    height: 400,
    minWidth: 340,
    minHeight: 280,
    resizable: false,
    maximizable: false,
    minimizable: false,
    fullscreenable: false,
    frame: false,
    alwaysOnTop: true,
    skipTaskbar: true,
    show: false,
    title: "Mini ATLAS",
    icon: getAppWindowIcon(),
    backgroundColor: "#F6F7F9",
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
    },
  });

  miniWindow.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: false });

  miniWindow.on("blur", () => {
    setTimeout(() => {
      if (!miniWindow || isQuitting || miniPinned || miniBusy) return;
      if (Date.now() < miniSuppressBlurUntil) return;
      if (!miniWindow.isFocused() && miniWindow.isVisible()) {
        miniWindow.hide();
      }
    }, 120);
  });

  miniWindow.on("close", (evt) => {
    if (!isQuitting) {
      evt.preventDefault();
      miniWindow?.hide();
    }
  });

  miniWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (url.startsWith("https://") || url.startsWith("http://")) {
      shell.openExternal(url);
    }
    return { action: "deny" };
  });

  miniWindow.loadURL(`http://127.0.0.1:${activePort}/mini.html`);
}

function toggleMiniWindow(): void {
  miniSuppressBlurUntil = Date.now() + 350;
  if (!miniWindow) {
    createMiniWindow();
    miniWindow?.once("ready-to-show", () => {
      positionMiniWindow();
      miniWindow?.show();
      miniWindow?.focus();
      miniWindow?.webContents.send("focus-composer");
    });
    return;
  }
  if (miniWindow.isVisible()) {
    miniWindow.hide();
    return;
  }
  positionMiniWindow();
  miniWindow.show();
  miniWindow.focus();
  miniWindow.webContents.send("focus-composer");
}

function createTray(): void {
  tray = new Tray(getTrayIcon());
  tray.setToolTip("ATLAS — Click for Mini Assistant");
  nativeTheme.on("updated", () => {
    try {
      tray?.setImage(getTrayIcon());
    } catch {
      // Ignore transient theme updates
    }
  });
  const menu = Menu.buildFromTemplate([
    {
      label: "Mini ATLAS",
      click: () => toggleMiniWindow(),
    },
    {
      label: "Open Full View",
      click: () => openFullView(),
    },
    {
      label: "PC Health & Permissions",
      click: () => openFullView("pc"),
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
  tray.on("click", () => {
    toggleMiniWindow();
  });
  tray.on("double-click", () => {
    openFullView();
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
  toggleMiniWindow();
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

function showNativeNotification(title: string, body: string, viewId = "tasks"): void {
  try {
    if (!Notification.isSupported()) return;
    const notif = new Notification({
      title: String(title || "ATLAS"),
      body: String(body || ""),
      icon: getAppWindowIcon(),
    });
    notif.on("click", () => {
      if (!mainWindow) {
        createWindow();
      } else {
        if (mainWindow.isMinimized()) mainWindow.restore();
        mainWindow.show();
        mainWindow.focus();
      }
      mainWindow?.webContents.send("navigate-view", viewId);
    });
    notif.show();
  } catch {
    // Ignore transient OS notification errors cleanly
  }
}

function startNativeNotificationPoller(): void {
  if (notifPollTimer) clearInterval(notifPollTimer);
  const poll = async () => {
    if (isQuitting || isPollingNotifs) return;
    isPollingNotifs = true;
    try {
      const res = await fetch(`http://127.0.0.1:${activePort}/api/notifications/pending`);
      if (!res.ok) return;
      const data: any = await res.json();
      const pending = Array.isArray(data?.notifications) ? data.notifications : [];
      if (!pending.length) return;
      const shownIds: string[] = [];
      for (const n of pending) {
        if (!n?.id) continue;
        showNativeNotification(n.title || "ATLAS Reminder", n.message || "", "tasks");
        shownIds.push(String(n.id));
      }
      if (shownIds.length) {
        await fetch(`http://127.0.0.1:${activePort}/api/notifications/native-shown`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ ids: shownIds }),
        });
      }
    } catch {
      // Backend may still be booting or restarting
    } finally {
      isPollingNotifs = false;
    }
  };
  poll();
  notifPollTimer = setInterval(poll, 3000);
}

// Single-instance desktop app lock
if (process.platform === "win32") {
  app.setAppUserModelId("com.atlas.desktop");
}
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

    ipcMain.handle("atlas:open-full-view", async (_evt, viewId?: string) => {
      openFullView(viewId);
      return true;
    });

    ipcMain.handle("atlas:hide-mini", async () => {
      miniWindow?.hide();
      return true;
    });

    ipcMain.handle("atlas:set-mini-pinned", async (_evt, pinned: boolean) => {
      miniPinned = Boolean(pinned);
      return { pinned: miniPinned };
    });

    ipcMain.handle("atlas:set-mini-busy", async (_evt, busy: boolean) => {
      miniBusy = Boolean(busy);
      return { busy: miniBusy };
    });

    ipcMain.handle("atlas:is-mini-visible", async () => {
      return Boolean(miniWindow && miniWindow.isVisible());
    });

    ipcMain.handle("atlas:notify", async (_evt, title: string, body: string, viewId?: string) => {
      showNativeNotification(title || "ATLAS", body || "", viewId || "assistant");
      return true;
    });

    activePort = await findAvailablePort(3000);
    startLocalServices(activePort);
    await waitForServer(activePort, 20000);

    createTray();
    createWindow();
    createMiniWindow();
    const initialHotkey = getSavedHotkeyState();
    applyHotkeyState(initialHotkey.enabled, initialHotkey.combo);
    startNativeNotificationPoller();
  });

  app.on("before-quit", () => {
    isQuitting = true;
    if (notifPollTimer) {
      clearInterval(notifPollTimer);
      notifPollTimer = null;
    }
    globalShortcut.unregisterAll();
    serverProc?.kill();
  });

  app.on("window-all-closed", () => {
    if (process.platform !== "darwin" && isQuitting) {
      app.quit();
    }
  });
}
