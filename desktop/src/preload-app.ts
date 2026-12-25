import { contextBridge, ipcRenderer } from "electron";

contextBridge.exposeInMainWorld("decisionContextDesktop", {
  isDesktop: true,
  platform: process.platform,
  getVersion: (): Promise<string> => ipcRenderer.invoke("app:get-version"),
  getActiveServer: (): Promise<{ id: string; name: string; url: string } | null> =>
    ipcRenderer.invoke("app:get-active-server"),
  openServerSwitcher: (): Promise<void> =>
    ipcRenderer.invoke("app:open-server-switcher"),
});
