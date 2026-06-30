const { contextBridge, ipcRenderer } = require('electron')
contextBridge.exposeInMainWorld('electronAPI', {
  isElectron: true,
  revertWallpaper: () => ipcRenderer.invoke('revert-wallpaper'),
})
