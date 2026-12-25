import path from "node:path";
import { pathToFileURL } from "node:url";
import {
  app,
  BrowserWindow,
  dialog,
  ipcMain,
  Menu,
  nativeTheme,
  screen,
  session,
  shell,
  Tray,
  type IpcMainInvokeEvent,
} from "electron";
import {
  ConfigStore,
  normalizeServerUrl,
  parseDeepLink,
  type DeepLinkTarget,
  type ServerEntry,
  type WindowBounds,
} from "./config-store";
import {
  attachNavigationGuards,
  probeServer,
  setupCertificateHandling,
  setupSessionPermissions,
} from "./security";
import { setupScreenSharePicker } from "./screen-picker";

const APP_ROOT = path.resolve(__dirname, "..");
const RENDERER_DIR = path.join(APP_ROOT, "renderer");
const LAUNCHER_HTML = path.join(RENDERER_DIR, "launcher.html");
const LAUNCHER_FILE_URL = pathToFileURL(LAUNCHER_HTML).href;
const ASSETS_DIR = path.join(APP_ROOT, "assets");
const WINDOW_ICON_PATH = path.join(ASSETS_DIR, "icon.png");

let configStore: ConfigStore;
let mainWindow: BrowserWindow | null = null;
let launcherWindow: BrowserWindow | null = null;
let tray: Tray | null = null;
let isQuitting = false;
let currentServerUrl: string | null = null;
let pendingConnectUrl: string | null = null;
let lastLauncherError: string | null = null;
let pendingDeepLink: DeepLinkTarget | null = null;

function extractServerArg(argv: string[]): string | null {
  for (const arg of argv) {
    if (arg.startsWith("--server=")) {
      return arg.slice("--server=".length).trim() || null;
    }
  }
  const envUrl = (process.env.DECISIONCONTEXT_SERVER_URL || "").trim();
  return envUrl || null;
}

function extractDeepLinkArg(argv: string[]): DeepLinkTarget | null {
  for (const arg of argv) {
    const parsed = parseDeepLink(arg);
    if (parsed) return parsed;
  }
  return null;
}

function getAllowedOrigin(): string | null {
  const target = currentServerUrl || pendingConnectUrl;
  if (!target) return null;
  try {
    return new URL(target).origin;
  } catch {
    return null;
  }
}

function getAllowedServerUrls(): string[] {
  const urls: string[] = [];
  if (currentServerUrl) urls.push(currentServerUrl);
  if (pendingConnectUrl) urls.push(pendingConnectUrl);
  return urls;
}

function syncLoginItemSettings(launchOnLogin: boolean): void {
  try {
    app.setLoginItemSettings({ openAtLogin: launchOnLogin });
  } catch {
    // Some Linux desktop environments do not support Electron login items.
  }
}

function clampBounds(saved: WindowBounds): Electron.Rectangle {
  const display =
    typeof saved.x === "number" && typeof saved.y === "number"
      ? screen.getDisplayNearestPoint({ x: saved.x, y: saved.y })
      : screen.getPrimaryDisplay();
  const area = display.workArea;
  const width = Math.min(Math.max(960, saved.width), area.width);
  const height = Math.min(Math.max(640, saved.height), area.height);
  const x =
    typeof saved.x === "number"
      ? Math.min(Math.max(saved.x, area.x), area.x + area.width - width)
      : Math.round(area.x + (area.width - width) / 2);
  const y =
    typeof saved.y === "number"
      ? Math.min(Math.max(saved.y, area.y), area.y + area.height - height)
      : Math.round(area.y + (area.height - height) / 2);
  return { x, y, width, height };
}

function isLauncherSender(event: IpcMainInvokeEvent): boolean {
  if (!launcherWindow || launcherWindow.isDestroyed()) return false;
  if (event.sender !== launcherWindow.webContents) return false;
  const frameUrl = event.senderFrame?.url || event.sender.getURL();
  return frameUrl.startsWith(LAUNCHER_FILE_URL);
}

function isAppSender(event: IpcMainInvokeEvent): boolean {
  if (!mainWindow || mainWindow.isDestroyed()) return false;
  return event.sender === mainWindow.webContents;
}

function buildAppMenu(): void {
  const cfg = configStore.getConfig();
  const isMac = process.platform === "darwin";

  const template: Electron.MenuItemConstructorOptions[] = [
    ...(isMac
      ? [
          {
            label: app.name,
            submenu: [
              { role: "about" as const },
              { type: "separator" as const },
              {
                label: "Switch Server…",
                accelerator: "CmdOrCtrl+Shift+S",
                click: () => openLauncherWindow(),
              },
              { type: "separator" as const },
              { role: "services" as const },
              { type: "separator" as const },
              { role: "hide" as const },
              { role: "hideOthers" as const },
              { role: "unhide" as const },
              { type: "separator" as const },
              { role: "quit" as const },
            ],
          },
        ]
      : []),
    {
      label: isMac ? "Workspace" : "File",
      submenu: [
        {
          label: "Switch Server…",
          accelerator: "CmdOrCtrl+Shift+S",
          click: () => openLauncherWindow(),
        },
        {
          label: "Reload Workspace",
          accelerator: "CmdOrCtrl+R",
          click: () => mainWindow?.webContents.reload(),
        },
        {
          label: "Force Reload",
          accelerator: "CmdOrCtrl+Shift+R",
          click: () => mainWindow?.webContents.reloadIgnoringCache(),
        },
        { type: "separator" },
        {
          label: "Preferences",
          submenu: [
            {
              label: "Minimize to Tray on Close",
              type: "checkbox",
              checked: cfg.minimizeToTray,
              click: (item) => {
                configStore.updatePreferences({ minimizeToTray: item.checked });
                buildAppMenu();
                updateTrayMenu();
              },
            },
            {
              label: "Launch at Login",
              type: "checkbox",
              checked: cfg.launchOnLogin,
              click: (item) => {
                configStore.updatePreferences({ launchOnLogin: item.checked });
                syncLoginItemSettings(item.checked);
                buildAppMenu();
              },
            },
          ],
        },
        ...(!isMac
          ? [{ type: "separator" as const }, { role: "quit" as const }]
          : []),
      ],
    },
    {
      label: "Edit",
      submenu: [
        { role: "undo" },
        { role: "redo" },
        { type: "separator" },
        { role: "cut" },
        { role: "copy" },
        { role: "paste" },
        { role: "selectAll" },
      ],
    },
    {
      label: "View",
      submenu: [
        { role: "resetZoom" },
        { role: "zoomIn" },
        { role: "zoomOut" },
        { type: "separator" },
        { role: "togglefullscreen" },
        { role: "toggleDevTools" },
      ],
    },
    {
      label: "Window",
      submenu: [
        { role: "minimize" },
        { role: "zoom" },
        ...(isMac ? [{ role: "front" as const }] : [{ role: "close" as const }]),
      ],
    },
    {
      label: "Help",
      submenu: [
        {
          label: "About DecisionContext",
          click: () => {
            void dialog.showMessageBox({
              type: "info",
              title: "About DecisionContext",
              message: `DecisionContext Desktop v${app.getVersion()}`,
              detail: currentServerUrl
                ? `Connected to: ${currentServerUrl}`
                : "Not currently connected to a server.",
            });
          },
        },
      ],
    },
  ];

  Menu.setApplicationMenu(Menu.buildFromTemplate(template));
}

function updateTrayMenu(): void {
  if (!tray) return;
  const active = configStore.getActiveServer();
  const contextMenu = Menu.buildFromTemplate([
    {
      label: "Open DecisionContext",
      click: () => focusPrimaryWindow(),
    },
    {
      label: active ? `Server: ${active.name}` : "No server connected",
      enabled: false,
    },
    { type: "separator" },
    {
      label: "Switch Server…",
      click: () => openLauncherWindow(),
    },
    {
      label: "Reload",
      enabled: Boolean(mainWindow && !mainWindow.isDestroyed()),
      click: () => mainWindow?.webContents.reload(),
    },
    { type: "separator" },
    {
      label: "Quit DecisionContext",
      click: () => {
        isQuitting = true;
        app.quit();
      },
    },
  ]);
  tray.setContextMenu(contextMenu);
}

function setupTray(): void {
  if (tray) return;
  const iconFile =
    process.platform === "darwin" ? "trayTemplate.png" : "tray.png";
  tray = new Tray(path.join(ASSETS_DIR, iconFile));
  tray.setToolTip("DecisionContext");
  tray.on("click", () => {
    if (mainWindow && !mainWindow.isDestroyed()) {
      if (mainWindow.isVisible()) {
        mainWindow.hide();
      } else {
        focusPrimaryWindow();
      }
    } else {
      openLauncherWindow();
    }
  });
  updateTrayMenu();
}

function focusPrimaryWindow(): void {
  if (mainWindow && !mainWindow.isDestroyed()) {
    if (mainWindow.isMinimized()) mainWindow.restore();
    mainWindow.show();
    mainWindow.focus();
    return;
  }
  openLauncherWindow();
}

function saveMainWindowBounds(): void {
  if (!mainWindow || mainWindow.isDestroyed()) return;
  const isMaximized = mainWindow.isMaximized();
  const bounds = isMaximized ? mainWindow.getNormalBounds() : mainWindow.getBounds();
  configStore.setWindowBounds({
    width: bounds.width,
    height: bounds.height,
    x: bounds.x,
    y: bounds.y,
    isMaximized,
  });
}

function ensureMainWindow(): BrowserWindow {
  if (mainWindow && !mainWindow.isDestroyed()) {
    return mainWindow;
  }

  const cfg = configStore.getConfig();
  const rect = clampBounds(cfg.windowBounds);
  const bgColor = nativeTheme.shouldUseDarkColors ? "#131615" : "#EFF1EF";

  const win = new BrowserWindow({
    x: rect.x,
    y: rect.y,
    width: rect.width,
    height: rect.height,
    minWidth: 960,
    minHeight: 640,
    show: false,
    title: "DecisionContext",
    icon: WINDOW_ICON_PATH,
    backgroundColor: bgColor,
    webPreferences: {
      preload: path.join(__dirname, "preload-app.js"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });

  if (cfg.windowBounds.isMaximized) {
    win.maximize();
  }

  attachNavigationGuards(win.webContents, getAllowedOrigin);

  let resizeTimer: NodeJS.Timeout | null = null;
  const scheduleSaveBounds = () => {
    if (resizeTimer) clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => saveMainWindowBounds(), 250);
  };
  win.on("resize", scheduleSaveBounds);
  win.on("move", scheduleSaveBounds);

  win.on("close", (event) => {
    saveMainWindowBounds();
    const prefs = configStore.getConfig();
    if (!isQuitting && prefs.minimizeToTray) {
      event.preventDefault();
      win.hide();
    }
  });

  win.on("closed", () => {
    if (mainWindow === win) {
      mainWindow = null;
    }
    updateTrayMenu();
  });

  win.webContents.on(
    "did-fail-load",
    (_event, errorCode, errorDescription, validatedURL, isMainFrame) => {
      if (!isMainFrame || errorCode === -3) return;
      lastLauncherError = `Could not load ${validatedURL || currentServerUrl || "server"}: ${errorDescription} (${errorCode})`;
      openLauncherWindow();
    }
  );

  mainWindow = win;
  return win;
}

function openLauncherWindow(): void {
  if (launcherWindow && !launcherWindow.isDestroyed()) {
    launcherWindow.show();
    launcherWindow.focus();
    launcherWindow.webContents.send("launcher:refresh");
    return;
  }

  const bgColor = nativeTheme.shouldUseDarkColors ? "#131615" : "#EFF1EF";
  const win = new BrowserWindow({
    width: 600,
    height: 680,
    minWidth: 520,
    minHeight: 560,
    resizable: true,
    show: false,
    title: "Connect to DecisionContext",
    icon: WINDOW_ICON_PATH,
    backgroundColor: bgColor,
    autoHideMenuBar: true,
    webPreferences: {
      preload: path.join(__dirname, "preload-launcher.js"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });

  attachNavigationGuards(win.webContents, () => null, RENDERER_DIR);

  win.once("ready-to-show", () => {
    if (!win.isDestroyed()) win.show();
  });

  win.on("closed", () => {
    if (launcherWindow === win) {
      launcherWindow = null;
    }
  });

  launcherWindow = win;
  void win.loadFile(LAUNCHER_HTML);
}

async function connectToServer(
  rawUrl: string,
  name?: string
): Promise<{
  ok: boolean;
  server?: ServerEntry;
  error?: string;
  needsCertTrust?: boolean;
  certInfo?: unknown;
}> {
  let normalized: string;
  try {
    normalized = normalizeServerUrl(rawUrl);
  } catch (err) {
    return {
      ok: false,
      error: err instanceof Error ? err.message : "Invalid server URL.",
    };
  }

  pendingConnectUrl = normalized;
  const probe = await probeServer(normalized, configStore);
  if (!probe.ok) {
    pendingConnectUrl = null;
    return {
      ok: false,
      error: probe.error || "Unable to reach DecisionContext server.",
      needsCertTrust: probe.needsCertTrust,
      certInfo: probe.certInfo,
    };
  }

  const entry = configStore.upsertServer(normalized, name);
  configStore.setActiveServer(entry.id);
  currentServerUrl = entry.url;
  pendingConnectUrl = null;
  lastLauncherError = null;

  const targetUrl = pendingDeepLink
    ? `${entry.url}${pendingDeepLink.pathQuery}`
    : entry.url;
  pendingDeepLink = null;

  const win = ensureMainWindow();
  await win.loadURL(targetUrl);
  win.show();
  win.focus();

  if (launcherWindow && !launcherWindow.isDestroyed()) {
    launcherWindow.close();
  }

  buildAppMenu();
  updateTrayMenu();

  return { ok: true, server: entry };
}

function handleDeepLink(target: DeepLinkTarget): void {
  if (mainWindow && !mainWindow.isDestroyed() && currentServerUrl) {
    const dest = `${currentServerUrl}${target.pathQuery}`;
    void mainWindow.loadURL(dest);
    focusPrimaryWindow();
    return;
  }
  pendingDeepLink = target;
  const active = configStore?.getActiveServer();
  if (active) {
    void connectToServer(active.url, active.name);
  } else {
    openLauncherWindow();
  }
}

function registerIpcHandlers(): void {
  ipcMain.handle("app:get-version", (event) => {
    if (!isAppSender(event)) return "";
    return app.getVersion();
  });

  ipcMain.handle("app:get-active-server", (event) => {
    if (!isAppSender(event)) return null;
    return configStore.getActiveServer();
  });

  ipcMain.handle("app:open-server-switcher", (event) => {
    if (!isAppSender(event)) return;
    openLauncherWindow();
  });

  ipcMain.handle("launcher:get-state", (event) => {
    if (!isLauncherSender(event)) return null;
    const cfg = configStore.getConfig();
    return {
      version: app.getVersion(),
      servers: cfg.servers,
      activeServerId: cfg.activeServerId,
      trustedCertCount: Object.keys(cfg.trustedCerts).length,
      preferences: {
        minimizeToTray: cfg.minimizeToTray,
        launchOnLogin: cfg.launchOnLogin,
      },
      lastError: lastLauncherError,
    };
  });

  ipcMain.handle("launcher:test-server", async (event, rawUrl: string) => {
    if (!isLauncherSender(event)) {
      return { ok: false, error: "Unauthorized" };
    }
    return probeServer(rawUrl, configStore);
  });

  ipcMain.handle(
    "launcher:trust-cert-and-connect",
    async (
      event,
      payload: {
        url: string;
        name?: string;
        hostPort: string;
        fingerprint: string;
        subjectName: string;
        issuerName: string;
      }
    ) => {
      if (!isLauncherSender(event)) {
        return { ok: false, error: "Unauthorized" };
      }
      configStore.trustCert(payload.hostPort, {
        fingerprint: payload.fingerprint,
        subjectName: payload.subjectName,
        issuerName: payload.issuerName,
      });
      return connectToServer(payload.url, payload.name);
    }
  );

  ipcMain.handle(
    "launcher:connect-server",
    async (event, payload: { url: string; name?: string }) => {
      if (!isLauncherSender(event)) {
        return { ok: false, error: "Unauthorized" };
      }
      return connectToServer(payload.url, payload.name);
    }
  );

  ipcMain.handle("launcher:remove-server", (event, id: string) => {
    if (!isLauncherSender(event)) return;
    configStore.removeServer(id);
    if (configStore.getActiveServer() === null) {
      currentServerUrl = null;
    }
    updateTrayMenu();
  });

  ipcMain.handle("launcher:clear-trusted-certs", (event) => {
    if (!isLauncherSender(event)) return;
    configStore.clearTrustedCerts();
  });

  ipcMain.handle(
    "launcher:update-preferences",
    (
      event,
      prefs: { minimizeToTray?: boolean; launchOnLogin?: boolean }
    ) => {
      if (!isLauncherSender(event)) return null;
      const updated = configStore.updatePreferences(prefs);
      if (typeof prefs.launchOnLogin === "boolean") {
        syncLoginItemSettings(updated.launchOnLogin);
      }
      buildAppMenu();
      return updated;
    }
  );

  ipcMain.handle("launcher:open-external", (event, url: string) => {
    if (!isLauncherSender(event)) return;
    if (/^https?:\/\//i.test(url)) {
      void shell.openExternal(url);
    }
  });
}

const gotSingleInstanceLock = app.requestSingleInstanceLock();
if (!gotSingleInstanceLock) {
  app.quit();
} else {
  app.on("second-instance", (_event, argv) => {
    const deep = extractDeepLinkArg(argv);
    if (deep) {
      handleDeepLink(deep);
      return;
    }
    const serverArg = extractServerArg(argv);
    if (serverArg) {
      void connectToServer(serverArg);
      return;
    }
    focusPrimaryWindow();
  });

  app.on("open-url", (event, rawUrl) => {
    event.preventDefault();
    const deep = parseDeepLink(rawUrl);
    if (deep) {
      handleDeepLink(deep);
    }
  });

  if (process.defaultApp && process.argv.length >= 2) {
    app.setAsDefaultProtocolClient("decisioncontext", process.execPath, [
      path.resolve(process.argv[1]),
    ]);
  } else {
    app.setAsDefaultProtocolClient("decisioncontext");
  }

  app.on("before-quit", () => {
    isQuitting = true;
  });

  app.on("window-all-closed", () => {
    // Keep tray alive when minimizeToTray is active unless user explicitly quit.
    const minimizeToTray = configStore?.getConfig().minimizeToTray ?? true;
    if (!minimizeToTray && process.platform !== "darwin") {
      app.quit();
    }
  });

  app.on("activate", () => {
    focusPrimaryWindow();
  });

  void app.whenReady().then(async () => {
    configStore = new ConfigStore(path.join(app.getPath("userData"), "config.json"));
    syncLoginItemSettings(configStore.getConfig().launchOnLogin);

    setupCertificateHandling(
      app,
      configStore,
      () => mainWindow ?? launcherWindow,
      getAllowedServerUrls
    );
    setupSessionPermissions(session.defaultSession, getAllowedOrigin);
    setupScreenSharePicker(session.defaultSession, () => mainWindow);
    registerIpcHandlers();
    buildAppMenu();
    setupTray();

    pendingDeepLink = extractDeepLinkArg(process.argv);
    const cliServer = extractServerArg(process.argv);

    if (cliServer) {
      const res = await connectToServer(cliServer);
      if (!res.ok) {
        lastLauncherError = res.error || `Failed to connect to ${cliServer}`;
        openLauncherWindow();
      }
      return;
    }

    const active = configStore.getActiveServer();
    if (active) {
      currentServerUrl = active.url;
      const win = ensureMainWindow();
      const targetUrl = pendingDeepLink
        ? `${active.url}${pendingDeepLink.pathQuery}`
        : active.url;
      pendingDeepLink = null;
      await win.loadURL(targetUrl).catch(() => {
        // did-fail-load handles opening the launcher with error info
      });
      if (!launcherWindow || launcherWindow.isDestroyed()) {
        win.show();
      }
      updateTrayMenu();
      return;
    }

    openLauncherWindow();
  });
}
