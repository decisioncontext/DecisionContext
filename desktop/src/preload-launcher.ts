import { contextBridge, ipcRenderer } from "electron";

contextBridge.exposeInMainWorld("launcherApi", {
  getState: () => ipcRenderer.invoke("launcher:get-state"),
  testServer: (url: string) => ipcRenderer.invoke("launcher:test-server", url),
  trustCertAndConnect: (payload: {
    url: string;
    name?: string;
    hostPort: string;
    fingerprint: string;
    subjectName: string;
    issuerName: string;
  }) => ipcRenderer.invoke("launcher:trust-cert-and-connect", payload),
  connectServer: (url: string, name?: string) =>
    ipcRenderer.invoke("launcher:connect-server", { url, name }),
  removeServer: (id: string) => ipcRenderer.invoke("launcher:remove-server", id),
  clearTrustedCerts: () => ipcRenderer.invoke("launcher:clear-trusted-certs"),
  updatePreferences: (prefs: { minimizeToTray?: boolean; launchOnLogin?: boolean }) =>
    ipcRenderer.invoke("launcher:update-preferences", prefs),
  openExternal: (url: string) => ipcRenderer.invoke("launcher:open-external", url),
});
