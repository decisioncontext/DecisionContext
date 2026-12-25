import path from "node:path";
import {
  BrowserWindow,
  desktopCapturer,
  ipcMain,
  type DesktopCapturerSource,
  type Session,
} from "electron";

export interface PickerSourceItem {
  id: string;
  name: string;
  type: "screen" | "window";
  thumbnailDataUrl: string;
  appIconDataUrl: string | null;
}

export interface PickerPayload {
  sources: PickerSourceItem[];
  supportsLoopbackAudio: boolean;
}

interface ActivePickerRequest {
  window: BrowserWindow;
  sourcesById: Map<string, DesktopCapturerSource>;
  payload: PickerPayload;
  resolveSelection: (selection: { sourceId: string; includeAudio: boolean } | null) => void;
}

export function setupScreenSharePicker(
  ses: Session,
  getParentWindow: () => BrowserWindow | null
): void {
  let activeRequest: ActivePickerRequest | null = null;
  const supportsLoopbackAudio =
    process.platform === "win32" || process.platform === "darwin";

  ipcMain.handle("picker:get-sources", (event) => {
    if (!activeRequest || event.sender !== activeRequest.window.webContents) {
      return { sources: [], supportsLoopbackAudio };
    }
    return activeRequest.payload;
  });

  ipcMain.handle(
    "picker:select",
    (event, selection: { sourceId?: string; includeAudio?: boolean }) => {
      if (!activeRequest || event.sender !== activeRequest.window.webContents) {
        return;
      }
      const req = activeRequest;
      if (selection?.sourceId && req.sourcesById.has(selection.sourceId)) {
        req.resolveSelection({
          sourceId: selection.sourceId,
          includeAudio: Boolean(selection.includeAudio),
        });
      } else {
        req.resolveSelection(null);
      }
    }
  );

  ipcMain.handle("picker:cancel", (event) => {
    if (!activeRequest || event.sender !== activeRequest.window.webContents) {
      return;
    }
    activeRequest.resolveSelection(null);
  });

  ses.setDisplayMediaRequestHandler(async (_request, callback) => {
    let settled = false;
    const settle = (streams: Electron.Streams) => {
      if (settled) return;
      settled = true;
      callback(streams);
    };

    try {
      if (activeRequest) {
        activeRequest.resolveSelection(null);
        activeRequest = null;
      }

      const rawSources = await desktopCapturer.getSources({
        types: ["screen", "window"],
        thumbnailSize: { width: 320, height: 180 },
        fetchWindowIcons: true,
      });

      if (rawSources.length === 0) {
        settle({});
        return;
      }

      const sourcesById = new Map<string, DesktopCapturerSource>();
      const sources: PickerSourceItem[] = rawSources.map((src) => {
        sourcesById.set(src.id, src);
        return {
          id: src.id,
          name: src.name || (src.id.startsWith("screen:") ? "Entire Screen" : "Window"),
          type: src.id.startsWith("screen:") ? "screen" : "window",
          thumbnailDataUrl: src.thumbnail.toDataURL(),
          appIconDataUrl: src.appIcon && !src.appIcon.isEmpty() ? src.appIcon.toDataURL() : null,
        };
      });

      const parent = getParentWindow() ?? undefined;
      const pickerWindow = new BrowserWindow({
        width: 740,
        height: 560,
        minWidth: 580,
        minHeight: 440,
        parent,
        modal: Boolean(parent),
        resizable: true,
        minimizable: false,
        maximizable: false,
        show: false,
        autoHideMenuBar: true,
        title: "Share your screen — DecisionContext",
        webPreferences: {
          preload: path.join(__dirname, "preload-picker.js"),
          contextIsolation: true,
          nodeIntegration: false,
          sandbox: true,
        },
      });

      const selection = await new Promise<{ sourceId: string; includeAudio: boolean } | null>(
        (resolve) => {
          let resolved = false;
          const finish = (val: { sourceId: string; includeAudio: boolean } | null) => {
            if (resolved) return;
            resolved = true;
            if (activeRequest?.window === pickerWindow) {
              activeRequest = null;
            }
            resolve(val);
            if (!pickerWindow.isDestroyed()) {
              pickerWindow.close();
            }
          };

          activeRequest = {
            window: pickerWindow,
            sourcesById,
            payload: { sources, supportsLoopbackAudio },
            resolveSelection: finish,
          };

          pickerWindow.on("closed", () => finish(null));
          pickerWindow.once("ready-to-show", () => {
            if (!pickerWindow.isDestroyed()) pickerWindow.show();
          });

          const pickerHtml = path.join(__dirname, "..", "renderer", "picker.html");
          void pickerWindow.loadFile(pickerHtml).catch(() => finish(null));
        }
      );

      if (!selection) {
        settle({});
        return;
      }

      const chosen = sourcesById.get(selection.sourceId);
      if (!chosen) {
        settle({});
        return;
      }

      if (selection.includeAudio && supportsLoopbackAudio) {
        settle({ video: chosen, audio: "loopback" });
      } else {
        settle({ video: chosen });
      }
    } catch {
      settle({});
    }
  });
}
