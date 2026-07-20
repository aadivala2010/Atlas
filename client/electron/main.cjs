const { app, BrowserWindow, dialog, ipcMain, screen, shell, powerMonitor } = require('electron')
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
  if (result.canceled || !result.filePaths[0]) { quitAtlas(); return null }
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

// Hard rule: Atlas never closes itself. The ONLY sanctioned exit is an explicit
// user action routed through quitAtlas(); everything else (window closes,
// programmatic app.quit() calls, errors) is blocked or recovered from.
function quitAtlas() {
  quitting = true
  app.quit()
}

function getDesktopBounds() {
  const displays = screen.getAllDisplays()
  const x = Math.min(...displays.map(d => d.bounds.x))
  const y = Math.min(...displays.map(d => d.bounds.y))
  const right  = Math.max(...displays.map(d => d.bounds.x + d.bounds.width))
  const bottom = Math.max(...displays.map(d => d.bounds.y + d.bounds.height))
  return { x, y, width: right - x, height: bottom - y }
}

// How far the window's ACTUAL bounds extend past the workArea on each side —
// that overlap is the strip the real taskbar draws over, and the interactive
// UI must pad clear of it. Measured from live window bounds, not from which
// mode we *think* we're in: if a resize to full-desktop didn't take (the
// injection-retry path once left the window at workArea size while insets
// still claimed 48px, double-counting the taskbar), this stays correct.
// ponytail: primary display only — extended taskbars on secondary monitors
// aren't accounted for, revisit if that setup comes up.
function getTaskbarInsets() {
  if (!mainWindow || mainWindow.isDestroyed()) return { top: 0, left: 0, right: 0, bottom: 0 }
  const w = screen.getPrimaryDisplay().workArea
  const b = mainWindow.getBounds()
  return {
    top: Math.max(0, w.y - b.y),
    left: Math.max(0, w.x - b.x),
    right: Math.max(0, (b.x + b.width) - (w.x + w.width)),
    bottom: Math.max(0, (b.y + b.height) - (w.y + w.height)),
  }
}

function sendTaskbarInsets() {
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.webContents.send('taskbar-insets', getTaskbarInsets())
  }
}

// resizable:false also blocks programmatic resizes on Windows — every bounds
// change must go through this or it silently no-ops at the old size.
function setWindowBounds(bounds) {
  if (!mainWindow || mainWindow.isDestroyed()) return
  mainWindow.setResizable(true)
  mainWindow.setBounds(bounds)
  mainWindow.setResizable(false)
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
    // Stay alive even without a bridge — the window's injection loop just keeps
    // retrying. Atlas never closes itself over an error.
    dialog.showErrorBox('Atlas — Bridge Error',
      `Python venv not found at:\n${pythonExe}\n\nRun setup_atlas.bat first.`)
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
      // Without this, Chromium throttles timers to ~1/sec (and eventually
      // ~1/min) whenever another window covers this one — the normal case
      // for a desktop-wallpaper window. The wallpaper watchdog and the
      // proactive/notification polls all run on timers.
      backgroundThrottling: false,
    },
  })

  const isDev = !app.isPackaged
  if (isDev) {
    mainWindow.loadURL('http://localhost:5173')
  } else {
    mainWindow.loadFile(path.join(__dirname, '..', 'dist', 'index.html'))
  }

  // Chat links must open in the real browser. This window is the desktop
  // wallpaper — letting it navigate to a URL (or spawn a child window) would
  // replace/cover the UI. Route every http(s) link to the default browser and
  // keep the wallpaper window on the app itself.
  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (/^https?:\/\//i.test(url)) shell.openExternal(url)
    return { action: 'deny' }
  })
  mainWindow.webContents.on('will-navigate', (e, url) => {
    if (/^https?:\/\//i.test(url) && !url.startsWith('http://localhost:5173')) {
      e.preventDefault()
      shell.openExternal(url)
    }
  })

  // Inject into WorkerW before showing so there's no flash as a normal window.
  // Never show at full-desktop size unless the injection is confirmed: an
  // uninjected frameless window is a normal top-level window and covers the taskbar.
  // Atlas never closes itself: swallow close requests, and if the window is
  // somehow destroyed anyway (crash, external kill), respawn it.
  mainWindow.on('close', (e) => {
    if (!quitting) e.preventDefault()
  })
  mainWindow.on('closed', () => {
    mainWindow = null
    if (!quitting) setTimeout(() => createWallpaperWindow(), 1000)
  })
  mainWindow.webContents.on('render-process-gone', () => {
    if (!quitting && mainWindow && !mainWindow.isDestroyed()) mainWindow.webContents.reload()
  })

  wallpaperModeActive = await enableWallpaperMode()
  if (wallpaperModeActive) {
    // Windows clamps a window to the workArea at creation, so the constructor's
    // full-desktop bounds never actually took — re-apply them post-injection.
    setWindowBounds(getDesktopBounds())
  }
  if (!wallpaperModeActive) {
    setWindowBounds(screen.getPrimaryDisplay().workArea)
    // Keep trying in the background; expand back to full desktop once injected
    enableWallpaperMode(Infinity, 5000).then(ok => {
      if (ok && mainWindow) {
        wallpaperModeActive = true
        setWindowBounds(getDesktopBounds())
        sendTaskbarInsets()
      }
    })
  }
  mainWindow.webContents.on('did-finish-load', sendTaskbarInsets)
  mainWindow.show()
  sendTaskbarInsets()
}

ipcMain.handle('get-taskbar-insets', () => getTaskbarInsets())

// Battery awareness: the renderer freezes the wallpaper video (the single
// biggest power draw) and slows its polls while on battery.
ipcMain.handle('get-on-battery', () => powerMonitor.isOnBatteryPower())
function sendPowerState() {
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.webContents.send('power-state', powerMonitor.isOnBatteryPower())
  }
}

// Re-fit to the desktop whenever monitors are connected/disconnected —
// bounds are otherwise frozen at launch-time display config (e.g. zoomed-looking
// content if a monitor that was present at launch gets unplugged later).
// Registered once (in whenReady) so window respawns don't stack duplicates.
const refitBounds = () => {
  if (!mainWindow) return
  setWindowBounds(wallpaperModeActive ? getDesktopBounds() : screen.getPrimaryDisplay().workArea)
  sendTaskbarInsets()
}

// Revert: restore original Windows wallpaper and quit. This (Ctrl+Shift+W in
// the renderer) is the ONLY way Atlas exits.
ipcMain.handle('revert-wallpaper', async () => {
  await callBridge({ action: 'set_wallpaper_mode', data: { hwnd: getHwnd(), enable: false } })
  quitAtlas()
})

// Single-instance lock
const gotLock = app.requestSingleInstanceLock()
if (!gotLock) {
  app.quit()
} else {
  // Windows can mark this window occluded (and Chromium throttles its
  // rendering and timers) even after backgroundThrottling:false below —
  // this is the known upstream gap, and an occluded-marked wallpaper
  // window stops painting while still visibly the desktop background.
  // Belt-and-suspenders: disable native occlusion detection outright.
  app.commandLine.appendSwitch('disable-features', 'CalculateNativeWinOcclusion')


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
    screen.on('display-added', refitBounds)
    screen.on('display-removed', refitBounds)
    screen.on('display-metrics-changed', refitBounds)
    powerMonitor.on('on-battery', sendPowerState)
    powerMonitor.on('on-ac', sendPowerState)

    await waitForBridge()
    await createWallpaperWindow()
  })

  // Backstop: block any quit that didn't come through quitAtlas() — Atlas
  // never closes itself.
  app.on('before-quit', (e) => {
    if (!quitting) e.preventDefault()
  })

  app.on('will-quit', () => {
    quitting = true
    if (bridgeProcess) bridgeProcess.kill()
    if (relayProcess) relayProcess.kill()
    if (phoneProcess) phoneProcess.kill()
  })

  // Never quit when windows close — the 'closed' handler respawns the window.
  app.on('window-all-closed', () => {})
}
