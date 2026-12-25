import { contextBridge, ipcRenderer } from "electron";

contextBridge.exposeInMainWorld("pickerApi", {
  getSources: () => ipcRenderer.invoke("picker:get-sources"),
  selectSource: (sourceId: string, includeAudio: boolean) =>
    ipcRenderer.invoke("picker:select", { sourceId, includeAudio }),
  cancel: () => ipcRenderer.invoke("picker:cancel"),
});
