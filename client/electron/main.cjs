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
let relayProcess = null
let phoneProcess = null
let wallpaperModeActive = false
let quitting = false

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

// 127.0.0.1, not localhost: localhost resolves to ::1 first on this machine and
// stalls ~2s per request before falling back to IPv4.
function callBridge(body) {
  return new Promise((resolve) => {
    const payload = JSON.stringify(body)
    const req = http.request({
      host: '127.0.0.1', port: 5000, path: '/api/execute', method: 'POST',
      headers: { 'Content-Type': 'application/json', 'Content-Length': Buffer.byteLength(payload) },
    }, res => {
      let data = ''
      res.on('data', chunk => { data += chunk })
      res.on('end', () => {
        try { resolve(JSON.parse(data)) } catch { resolve(null) }
      })
    })
    req.on('error', () => resolve(null))
    req.write(payload)
    req.end()
  })
}

const sleep = ms => new Promise(r => setTimeout(r, ms))

// Keep trying until the bridge confirms the window is parented into WorkerW.
// The bridge can take a long time to boot (model loading), and a failed
// injection must not go unnoticed — an uninjected window covers the taskbar.
async function enableWallpaperMode(retries = 60, interval = 1000) {
  for (let i = 0; i < retries; i++) {
    if (!mainWindow || mainWindow.isDestroyed()) return false
    const res = await callBridge({ action: 'set_wallpaper_mode', data: { hwnd: getHwnd(), enable: true } })
    if (res && res.status === 'success') return true
    await sleep(interval)
  }
  return false
}

function waitForBridge(retries = 40, interval = 500) {
  return new Promise((resolve) => {
    const attempt = () => {
      http.get('http://127.0.0.1:5000/docs', res => { res.resume(); resolve() })
        .on('error', () => { if (retries-- > 0) setTimeout(attempt, interval); else resolve() })
    }
    attempt()
  })
}

// Kill whatever is listening on the port before spawning our own bridge. A
// stale bridge from an earlier launch (or launch.bat) otherwise keeps the port,
// our fresh spawn silently fails to bind, and the app talks to old code forever.
function killPortHolder(port) {
  try {
    const out = require('child_process').execSync('netstat -aon -p tcp', { encoding: 'utf8' })
    const pids = new Set()
    for (const line of out.split(/\r?\n/)) {
      const parts = line.trim().split(/\s+/)
      if (parts[0] === 'TCP' && parts[1]?.endsWith(`:${port}`) && parts[3] === 'LISTENING' && /^\d+$/.test(parts[4]) && parts[4] !== '0') {
        pids.add(parts[4])
      }
    }
    for (const pid of pids) {
      try { require('child_process').execSync(`taskkill /PID ${pid} /F`) } catch {}
    }
  } catch {}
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
  killPortHolder(5000)
  // stdio must be ignored: with the default pipes, nobody drains the child's
  // stdout/stderr, so once the OS pipe buffer fills (~64KB of uvicorn logs and
  // prints) every write from the bridge blocks and the whole server freezes.
  bridgeProcess = spawn(pythonExe, [bridgeScript], { cwd: projectRoot, windowsHide: true, stdio: 'ignore' })
  bridgeProcess.on('error', err => console.error('[bridge] spawn error:', err))
}

function startRelay(projectRoot) {
  const pythonExe = path.join(projectRoot, '.venv', 'Scripts', 'python.exe')
  const relayScript = path.join(projectRoot, 'telegram_relay.py')
  if (!fs.existsSync(pythonExe) || !fs.existsSync(relayScript)) return
  // Exits harmlessly on its own if TELEGRAM_TOKEN isn't configured in .env.
  relayProcess = spawn(pythonExe, [relayScript], { cwd: projectRoot, windowsHide: true, stdio: 'ignore' })
  relayProcess.on('error', err => console.error('[relay] spawn error:', err))
}

function startPhoneServer(projectRoot) {
  const pythonExe = path.join(projectRoot, '.venv', 'Scripts', 'python.exe')
  const script = path.join(projectRoot, 'phone', 'phone_server.py')
  if (!fs.existsSync(pythonExe) || !fs.existsSync(script)) return
  killPortHolder(5050)
  // Exits harmlessly on its own if ATLAS_PHONE_KEY isn't configured in .env.
  phoneProcess = spawn(pythonExe, [script], { cwd: path.join(projectRoot, 'phone'), windowsHide: true, stdio: 'ignore' })
  phoneProcess.on('error', err => console.error('[phone] spawn error:', err))
  // The phone server is the remote lifeline — if it ever dies, resurrect it.
  // (Unless it exited immediately, e.g. no ATLAS_PHONE_KEY — don't spin.)
  const startedAt = Date.now()
  phoneProcess.on('exit', () => {
    if (!quitting && Date.now() - startedAt > 15000) {
      setTimeout(() => startPhoneServer(projectRoot), 3000)
    }
  })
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

  // Inject into WorkerW before showing so there's no flash as a normal window.
  // Never show at full-desktop size unless the injection is confirmed: an
  // uninjected frameless window is a normal top-level window and covers the taskbar.
  wallpaperModeActive = await enableWallpaperMode()
  if (!wallpaperModeActive) {
    mainWindow.setBounds(screen.getPrimaryDisplay().workArea)
    // Keep trying in the background; expand back to full desktop once injected
    enableWallpaperMode(Infinity, 5000).then(ok => {
      if (ok && mainWindow) {
        wallpaperModeActive = true
        mainWindow.setBounds(getDesktopBounds())
      }
    })
  }
  mainWindow.show()

  // Re-fit to the desktop whenever monitors are connected/disconnected —
  // bounds are otherwise frozen at launch-time display config (e.g. zoomed-looking
  // content if a monitor that was present at launch gets unplugged later).
  const refitBounds = () => {
    if (!mainWindow) return
    mainWindow.setBounds(wallpaperModeActive ? getDesktopBounds() : screen.getPrimaryDisplay().workArea)
  }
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
    startRelay(projectRoot)
    startPhoneServer(projectRoot)
    await waitForBridge()
    await createWallpaperWindow()
  })

  app.on('will-quit', () => {
    quitting = true
    if (bridgeProcess) bridgeProcess.kill()
    if (relayProcess) relayProcess.kill()
    if (phoneProcess) phoneProcess.kill()
  })

  app.on('window-all-closed', () => app.quit())
}
