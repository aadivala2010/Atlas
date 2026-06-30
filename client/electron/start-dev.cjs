// Waits for the Vite dev server, then launches Electron
const { spawn } = require('child_process')
const http = require('http')
const electronBin = require('electron')

function waitForVite(url, retries = 30) {
  return new Promise((resolve, reject) => {
    const attempt = () => {
      http.get(url, res => { res.resume(); resolve() }).on('error', () => {
        if (retries-- > 0) setTimeout(attempt, 500)
        else reject(new Error('Vite did not start in time'))
      })
    }
    attempt()
  })
}

waitForVite('http://localhost:5173').then(() => {
  spawn(electronBin, ['.'], { stdio: 'inherit' })
}).catch(err => { console.error(err); process.exit(1) })
