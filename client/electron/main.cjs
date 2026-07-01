const { app, BrowserWindow, dialog, ipcMain, screen } = require('electron')
const path = require('path')
const fs = require('fs')
const http = require('http')
const { spawn } = require('child_process')

const CONFIG_PATH = path.join(app.getPath('userData'), 'config.json')

function readConfig() {
  try { return JSON.parse(fs.readFileSync(CONFIG_PATH, 'utf8')) } catch { return {} }
}

function writeConfig(cfg) {
  fs.writeFileSync(CONFIG_PATH, JSON.stringify(cfg, null, 2))
}

async function getProjectRoot() {
  const cfg = readConfig()
  if (cfg.projectRoot && fs.existsSync(path.join(cfg.projectRoot, 'bridge.py'))) {
    return cfg.projectRoot
  }
  const result = await dialog.showOpenDialog({
    title: 'Select Atlas project folder',
    buttonLabel: 'Use this folder',
    message: 'Pick the folder that contains bridge.py',
    properties: ['openDirectory'],
  })
  if (result.canceled || !result.filePaths[0]) { app.quit(); return null }
  const projectRoot = result.filePaths[0]
  writeConfig({ ...cfg, projectRoot })
  return projectRoot
}

let mainWindow = null
let bridgeProcess = null

function getDesktopBounds() {
  const displays = screen.getAllDisplays()
  const x = Math.min(...displays.map(d => d.bounds.x))
  const y = Math.min(...displays.map(d => d.bounds.y))
  const right  = Math.max(...displays.map(d => d.bounds.x + d.bounds.width))
  const bottom = Math.max(...displays.map(d => d.bounds.y + d.bounds.height))
  return { x, y, width: right - x, height: bottom - y }
}

function getHwnd() {
  if (!mainWindow) return '0'
  const buf = mainWindow.getNativeWindowHandle()
  return (process.arch === 'x64'
    ? buf.readBigUInt64LE(0)
    : BigInt(buf.readUInt32LE(0))
  ).toString()
}

function callBridge(body) {
  return new Promise((resolve) => {
    const payload = JSON.stringify(body)
    const req = http.request({
      host: 'localhost', port: 5000, path: '/api/execute', method: 'POST',
      headers: { 'Content-Type': 'application/json', 'Content-Length': Buffer.byteLength(payload) },
    }, res => { res.resume(); resolve() })
    req.on('error', resolve)
    req.write(payload)
    req.end()
  })
}

function waitForBridge(retries = 40, interval = 500) {
  return new Promise((resolve) => {
    const attempt = () => {
      http.get('http://localhost:5000/docs', res => { res.resume(); resolve() })
        .on('error', () => { if (retries-- > 0) setTimeout(attempt, interval); else resolve() })
    }
    attempt()
  })
}

function startBridge(projectRoot) {
  const pythonExe = path.join(projectRoot, '.venv', 'Scripts', 'python.exe')
  const bridgeScript = path.join(projectRoot, 'bridge.py')
  if (!fs.existsSync(pythonExe)) {
    dialog.showErrorBox('Atlas — Bridge Error',
      `Python venv not found at:\n${pythonExe}\n\nRun setup_atlas.bat first.`)
    app.quit()
    return
  }
  bridgeProcess = spawn(pythonExe, [bridgeScript], { cwd: projectRoot, windowsHide: true })
  bridgeProcess.on('error', err => console.error('[bridge] spawn error:', err))
}

async function createWallpaperWindow() {
  const bounds = getDesktopBounds()

  mainWindow = new BrowserWindow({
    ...bounds,
    frame: false,
    skipTaskbar: true,
    resizable: false,
    movable: false,
    show: false,
    backgroundColor: '#000000',
    webPreferences: {
      preload: path.join(__dirname, 'preload.cjs'),
      contextIsolation: true,
      nodeIntegration: false,
    },
  })

  const isDev = !app.isPackaged
  if (isDev) {
    mainWindow.loadURL('http://localhost:5173')
  } else {
    mainWindow.loadFile(path.join(__dirname, '..', 'dist', 'index.html'))
  }

  // Inject into WorkerW before showing so there's no flash as a normal window
  await callBridge({ action: 'set_wallpaper_mode', data: { hwnd: getHwnd(), enable: true } })
  mainWindow.show()

  // Re-fit to the desktop whenever monitors are connected/disconnected —
  // bounds are otherwise frozen at launch-time display config (e.g. zoomed-looking
  // content if a monitor that was present at launch gets unplugged later).
  const refitBounds = () => mainWindow?.setBounds(getDesktopBounds())
  screen.on('display-added', refitBounds)
  screen.on('display-removed', refitBounds)
  screen.on('display-metrics-changed', refitBounds)
}

// Revert: restore original Windows wallpaper and quit
ipcMain.handle('revert-wallpaper', async () => {
  await callBridge({ action: 'set_wallpaper_mode', data: { hwnd: getHwnd(), enable: false } })
  app.quit()
})

// Single-instance lock
const gotLock = app.requestSingleInstanceLock()
if (!gotLock) {
  app.quit()
} else {
  app.on('second-instance', () => {
    if (mainWindow) {
      if (mainWindow.isMinimized()) mainWindow.restore()
      mainWindow.focus()
    }
  })

  app.whenReady().then(async () => {
    // Register for Windows startup
    app.setLoginItemSettings({ openAtLogin: true })

    const projectRoot = await getProjectRoot()
    if (!projectRoot) return

    startBridge(projectRoot)
    await waitForBridge()
    await createWallpaperWindow()
  })

  app.on('will-quit', () => {
    if (bridgeProcess) bridgeProcess.kill()
  })

  app.on('window-all-closed', () => app.quit())
}
