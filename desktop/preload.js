const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("sheeshify", {
  openPath: (p) => ipcRenderer.invoke("open-path", p),
  pickFolder: () => ipcRenderer.invoke("pick-folder"),
});
