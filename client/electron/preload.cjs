const { contextBridge, ipcRenderer } = require('electron')
contextBridge.exposeInMainWorld('electronAPI', {
  isElectron: true,
  revertWallpaper: () => ipcRenderer.invoke('revert-wallpaper'),
  getTaskbarInsets: () => ipcRenderer.invoke('get-taskbar-insets'),
  onTaskbarInsets: (cb) => {
    const listener = (_e, insets) => cb(insets)
    ipcRenderer.on('taskbar-insets', listener)
    return () => ipcRenderer.removeListener('taskbar-insets', listener)
  },
  getOnBattery: () => ipcRenderer.invoke('get-on-battery'),
  onPowerState: (cb) => {
    const listener = (_e, onBattery) => cb(onBattery)
    ipcRenderer.on('power-state', listener)
    return () => ipcRenderer.removeListener('power-state', listener)
  },
})
