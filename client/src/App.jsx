import { useState, useRef, useEffect, useCallback } from 'react'
import './App.css'

// Live-video wallpapers, toggled with /1../4 — files live in client/public/live-bg
// so they build into dist/ the same way for dev server and packaged Electron app.
const WALLPAPERS = [
  'majestic-waterfall-in-mountains-wallpaperwaifu-com.mp4',
  'mount-fujiyama.1920x1080.mp4',
  'singularity-cosmic-vortex-moewalls-com.mp4',
]

// 127.0.0.1, not localhost: localhost resolves to ::1 first on this machine and
// stalls ~2s per request before falling back to IPv4 — every bridge call paid it.
const BRIDGE_BASE = import.meta.env.VITE_BRIDGE_URL || 'http://127.0.0.1:5000'
const BRIDGE_URL = `${BRIDGE_BASE}/api/execute`
// The one shared agent lives in bridge.py (agent.py) — desktop, Telegram, and
// the phone UI are all thin doors into the exact same conversation. This
// client holds no system prompt, no tool list, and no conversation state of
// its own anymore; it just sends text and renders what comes back.
const AGENT_CHAT_URL = `${BRIDGE_BASE}/api/agent/chat`
const AGENT_STATUS_URL = `${BRIDGE_BASE}/api/agent/status`
const AGENT_HISTORY_URL = `${BRIDGE_BASE}/api/agent/history`
const AGENT_CLEAR_URL = `${BRIDGE_BASE}/api/agent/clear`
const AGENT_CANCEL_URL = `${BRIDGE_BASE}/api/agent/cancel`
// Desktop shell chrome (taskbar + search). Plain UI data straight from the
// bridge, like the weather widget — deliberately NOT routed through the agent.
const WINDOWS_URL = `${BRIDGE_BASE}/api/windows`
const WINDOW_FOCUS_URL = `${BRIDGE_BASE}/api/windows/focus`
const WINDOW_CLOSE_URL = `${BRIDGE_BASE}/api/windows/close`
const SEARCH_URL = `${BRIDGE_BASE}/api/search`
const SEARCH_OPEN_URL = `${BRIDGE_BASE}/api/search/open`
const NOTIFS_URL = `${BRIDGE_BASE}/api/notifications`

// Inline Lucide-style icons (single stroke, currentColor) — sized via CSS. No
// emoji as icons, one consistent icon family, per the design guidelines.
const Svg = (p) => (
  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">{p.children}</svg>
)
const ICONS = {
  volume: <Svg><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5" /><path d="M15.5 8.5a5 5 0 0 1 0 7M19 5a10 10 0 0 1 0 14" /></Svg>,
  volumeOff: <Svg><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5" /><line x1="23" y1="9" x2="17" y2="15" /><line x1="17" y1="9" x2="23" y2="15" /></Svg>,
  camera: <Svg><path d="M23 19a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4l2-3h6l2 3h4a2 2 0 0 1 2 2z" /><circle cx="12" cy="13" r="4" /></Svg>,
  cloud: <Svg><path d="M18 10h-1.26A8 8 0 1 0 9 20h9a5 5 0 0 0 0-10z" /></Svg>,
  mail: <Svg><rect x="2" y="4" width="20" height="16" rx="2" /><path d="m22 7-10 5L2 7" /></Svg>,
  folder: <Svg><path d="M4 20h16a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13c0 1.1.9 2 2 2z" /></Svg>,
  flag: <Svg><path d="M4 15s1-1 4-1 5 2 8 2 4-1 4-1V3s-1 1-4 1-5-2-8-2-4 1-4 1z" /><line x1="4" y1="22" x2="4" y2="15" /></Svg>,
  list: <Svg><line x1="8" y1="6" x2="21" y2="6" /><line x1="8" y1="12" x2="21" y2="12" /><line x1="8" y1="18" x2="21" y2="18" /><line x1="3" y1="6" x2="3.01" y2="6" /><line x1="3" y1="12" x2="3.01" y2="12" /><line x1="3" y1="18" x2="3.01" y2="18" /></Svg>,
  trash: <Svg><polyline points="3 6 5 6 21 6" /><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2" /></Svg>,
  rocket: <Svg><path d="M4.5 16.5c-1.5 1.26-2 5-2 5s3.74-.5 5-2c.71-.84.7-2.13-.09-2.91a2.18 2.18 0 0 0-2.91-.09z" /><path d="M12 15l-3-3a22 22 0 0 1 2-3.95A12.88 12.88 0 0 1 22 2c0 2.72-.78 7.5-6 11a22.35 22.35 0 0 1-4 2z" /><path d="M9 12H4s.55-3.03 2-4c1.62-1.08 5 0 5 0" /><path d="M12 15v5s3.03-.55 4-2c1.08-1.62 0-5 0-5" /></Svg>,
  lock: <Svg><rect x="3" y="11" width="18" height="11" rx="2" /><path d="M7 11V7a5 5 0 0 1 10 0v4" /></Svg>,
  window: <Svg><rect x="2" y="4" width="20" height="16" rx="2" /><path d="M2 8.5h20M6 6.2h.01M9 6.2h.01" /></Svg>,
  waterfall: <Svg><path d="M12 3c-4 5-7 8.5-7 12a7 7 0 0 0 14 0c0-3.5-3-7-7-12z" /></Svg>,
  mountain: <Svg><path d="M3 20 9 8l4 6 3-4 5 10z" /></Svg>,
  vortex: <Svg><circle cx="12" cy="12" r="3" /><ellipse cx="12" cy="12" rx="9" ry="3.5" transform="rotate(-25 12 12)" /><ellipse cx="12" cy="12" rx="9" ry="3.5" transform="rotate(25 12 12)" /></Svg>,
  search: <Svg><circle cx="11" cy="11" r="7" /><line x1="21" y1="21" x2="16.65" y2="16.65" /></Svg>,
  app: <Svg><rect x="3" y="3" width="7" height="7" rx="1" /><rect x="14" y="3" width="7" height="7" rx="1" /><rect x="3" y="14" width="7" height="7" rx="1" /><rect x="14" y="14" width="7" height="7" rx="1" /></Svg>,
  file: <Svg><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" /><polyline points="14 2 14 8 20 8" /></Svg>,
  globe: <Svg><circle cx="12" cy="12" r="10" /><line x1="2" y1="12" x2="22" y2="12" /><path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z" /></Svg>,
  bell: <Svg><path d="M18 8A6 6 0 0 0 6 8c0 7-3 9-3 9h18s-3-2-3-9" /><path d="M13.73 21a2 2 0 0 1-3.46 0" /></Svg>,
  sparkle: <Svg><path d="M12 3l1.9 5.7L19.6 10l-5.7 1.9L12 17.6l-1.9-5.7L4.4 10l5.7-1.9z" /></Svg>,
  sliders: <Svg><line x1="4" y1="21" x2="4" y2="14" /><line x1="4" y1="10" x2="4" y2="3" /><line x1="12" y1="21" x2="12" y2="12" /><line x1="12" y1="8" x2="12" y2="3" /><line x1="20" y1="21" x2="20" y2="16" /><line x1="20" y1="12" x2="20" y2="3" /><line x1="1" y1="14" x2="7" y2="14" /><line x1="9" y1="8" x2="15" y2="8" /><line x1="17" y1="16" x2="23" y2="16" /></Svg>,
  close: <Svg><line x1="18" y1="6" x2="6" y2="18" /><line x1="6" y1="6" x2="18" y2="18" /></Svg>,
}

// Icon + label shown per WALLPAPERS index in the Control Center's wallpaper picker.
const WALLPAPER_META = [
  { icon: 'waterfall', label: 'Waterfall' },
  { icon: 'mountain', label: 'Mount Fuji' },
  { icon: 'vortex', label: 'Cosmic Vortex' },
]

// Empty-state quick actions — a pool the UI cycles a rotating window of 4 from,
// so the same four don't show every time. Disappear once the conversation starts.
const SUGGESTION_POOL = [
  { icon: 'camera', label: 'Take a screenshot', prompt: 'Take a screenshot' },
  { icon: 'cloud', label: 'Weather in Lancaster', prompt: "What's the weather in Lancaster, PA right now?" },
  { icon: 'mail', label: 'Read my emails', prompt: 'Read my latest emails' },
  { icon: 'folder', label: 'Open Downloads', prompt: 'Open my Downloads folder' },
  { icon: 'flag', label: 'Latest F1 news', prompt: "What's the latest Formula 1 news?" },
  { icon: 'rocket', label: 'Next rocket launch', prompt: "When's the next rocket launch?" },
  { icon: 'list', label: 'Show my to-do list', prompt: 'Show my to-do list' },
  { icon: 'volume', label: 'Set volume to 30%', prompt: 'Set the volume to 30%' },
  { icon: 'sun', label: 'Set brightness 50%', prompt: 'Set brightness to 50%' },
  { icon: 'window', label: "What's open?", prompt: 'What windows are open right now?' },
  { icon: 'trash', label: 'Empty recycle bin', prompt: 'Empty the recycle bin' },
  { icon: 'lock', label: 'Lock my PC', prompt: 'Lock my computer' },
]

// Fisher-Yates — a fresh order per app launch so even the groupings vary.
const shuffled = (arr) => {
  const a = [...arr]
  for (let i = a.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1))
    ;[a[i], a[j]] = [a[j], a[i]]
  }
  return a
}

// "Double texting" like Atlas on Telegram: split a reply into a few short chat
// bubbles instead of one wall of text. Mirrors humanize.py's split_bubbles —
// paragraphs first, long ones split once near a sentence boundary, capped at 3.
const MAX_BUBBLE_LEN = 240
const MAX_BUBBLES = 3
const splitBubbles = (text) => {
  const paras = String(text || '').split('\n\n').map(p => p.trim()).filter(Boolean)
  const bubbles = []
  for (const p of paras) {
    if (p.length > MAX_BUBBLE_LEN) {
      const mid = Math.floor(p.length / 2)
      let best = -1, bestDist = Infinity
      const re = /[.!?](\s+|$)/g
      let m
      while ((m = re.exec(p)) !== null) {
        const idx = m.index + m[0].length
        const d = Math.abs(idx - mid)
        if (d < bestDist) { bestDist = d; best = idx }
      }
      if (best > 0 && best < p.length) bubbles.push(p.slice(0, best).trim(), p.slice(best).trim())
      else bubbles.push(p)
    } else {
      bubbles.push(p)
    }
  }
  if (bubbles.length > MAX_BUBBLES) {
    const head = bubbles.slice(0, MAX_BUBBLES - 1)
    const tail = bubbles.slice(MAX_BUBBLES - 1).join(' ')
    return [...head, tail]
  }
  return bubbles.filter(Boolean)
}

// Weather icons — multi-tone (sun amber, cloud slate, moon pale) so the widget
// reads at a glance. Small deliberate set: sun / moon / partly-sun / cloud+moon
// / cloud; everything wetter falls back to the cloud with the word in the status.
const WX = {
  sunny: (<svg viewBox="0 0 24 24" fill="none" stroke="#fbbf24" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><circle cx="12" cy="12" r="4.3" /><path d="M12 1.8v2.4M12 19.8v2.4M4 4l1.7 1.7M18.3 18.3l1.7 1.7M1.8 12h2.4M19.8 12h2.4M4 20l1.7-1.7M18.3 5.7 20 4" /></svg>),
  partlySunny: (<svg viewBox="0 0 24 24" fill="none" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round"><g stroke="#fbbf24"><circle cx="8" cy="7.5" r="2.9" /><path d="M8 1.9v1.5M2.4 7.5H.9M4 3.5 3 2.4M12.1 3.5 13 2.4M2.6 12.9 1.6 14" /></g><path stroke="#a3b4c9" d="M18 20H9.2a4.1 4.1 0 1 1 .9-8.1A5 5 0 0 1 20 13.4 3.3 3.3 0 0 1 18 20Z" /></svg>),
  cloudy: (<svg viewBox="0 0 24 24" fill="none" stroke="#a3b4c9" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d="M17.5 19H7A5 5 0 1 1 8.1 9.1 6 6 0 0 1 19.7 11 4 4 0 0 1 17.5 19Z" /></svg>),
  moon: (<svg viewBox="0 0 24 24" fill="none" stroke="#cbd5f5" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d="M20.5 13.4A8.2 8.2 0 1 1 10.6 3.5a6.4 6.4 0 0 0 9.9 9.9Z" /></svg>),
  cloudMoon: (<svg viewBox="0 0 24 24" fill="none" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round"><path stroke="#cbd5f5" d="M15.5 3.3a4.6 4.6 0 1 0 5.2 5.2 3.6 3.6 0 0 1-5.2-5.2Z" /><path stroke="#a3b4c9" d="M18 20H9.2a4.1 4.1 0 1 1 .9-8.1A5 5 0 0 1 20 13.4 3.3 3.3 0 0 1 18 20Z" /></svg>),
  rain: (<svg viewBox="0 0 24 24" fill="none" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path stroke="#a3b4c9" d="M6 16.326A7 7 0 1 1 15.71 8h1.79a4.5 4.5 0 0 1 .5 8.973" /><path stroke="#6aa8ff" d="M8 19v2M12 19.5v2M16 19v2" /></svg>),
  heavyRain: (<svg viewBox="0 0 24 24" fill="none" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path stroke="#a3b4c9" d="M6 16.326A7 7 0 1 1 15.71 8h1.79a4.5 4.5 0 0 1 .5 8.973" /><path stroke="#6aa8ff" d="M8 18.5l-1 3M12 18.5l-1 3M16 18.5l-1 3M10.2 20l-.7 2M13.8 20l-.7 2" /></svg>),
  thunder: (<svg viewBox="0 0 24 24" fill="none" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path stroke="#a3b4c9" d="M6 16.326A7 7 0 1 1 15.71 8h1.79a4.5 4.5 0 0 1 .5 8.973" /><path stroke="#fbbf24" d="M13 16.5l-3 4.2h3.2L11 24" /></svg>),
  thunderRain: (<svg viewBox="0 0 24 24" fill="none" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path stroke="#a3b4c9" d="M6 16.326A7 7 0 1 1 15.71 8h1.79a4.5 4.5 0 0 1 .5 8.973" /><path stroke="#fbbf24" d="M12.7 17l-2.2 3.2h2.8L11.4 23.5" /><path stroke="#6aa8ff" d="M8 18.6v2.2M16.5 18.6v2.2" /></svg>),
  snow: (<svg viewBox="0 0 24 24" fill="none" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path stroke="#a3b4c9" d="M6 16.326A7 7 0 1 1 15.71 8h1.79a4.5 4.5 0 0 1 .5 8.973" /><path stroke="#cfe3ff" strokeWidth="2.2" d="M8.5 19h.01M12 19h.01M15.5 19h.01M10.2 21.5h.01M13.8 21.5h.01" /></svg>),
}

// Lancaster, PA. Open-Meteo — free, no key, CORS-open, returns °F + WMO code + is_day.
const WEATHER_URL = 'https://api.open-meteo.com/v1/forecast?latitude=40.0379&longitude=-76.3055&current=temperature_2m,weather_code,is_day&temperature_unit=fahrenheit&timezone=America%2FNew_York'

const mapWeather = (code, isDay) => {
  const day = isDay === 1 || isDay === true
  let icon, label
  if (code <= 1) { icon = day ? 'sunny' : 'moon'; label = 'Clear' }
  else if (code === 2) { icon = day ? 'partlySunny' : 'cloudMoon'; label = 'Partly cloudy' }
  else if (code === 3) { icon = 'cloudy'; label = 'Overcast' }
  else if (code === 45 || code === 48) { icon = 'cloudy'; label = 'Fog' }
  else if (code >= 51 && code <= 57) { icon = 'rain'; label = 'Drizzle' }        // drizzle / freezing drizzle
  else if (code === 61 || code === 66) { icon = 'rain'; label = 'Light rain' }
  else if (code === 63) { icon = 'rain'; label = 'Rain' }
  else if (code === 65 || code === 67) { icon = 'heavyRain'; label = 'Heavy rain' }
  else if (code === 80 || code === 81) { icon = 'rain'; label = 'Rain showers' }
  else if (code === 82) { icon = 'heavyRain'; label = 'Heavy showers' }
  else if (code >= 71 && code <= 77) { icon = 'snow'; label = 'Snow' }
  else if (code === 85 || code === 86) { icon = 'snow'; label = 'Snow showers' }
  else if (code === 95) { icon = 'thunder'; label = 'Thunderstorm' }
  else if (code === 96 || code === 99) { icon = 'thunderRain'; label = 'Thunderstorm' }
  else { icon = 'cloudy'; label = 'Cloudy' }
  return { icon, label }
}

function App() {
  const [messages, setMessages] = useState([
    { role: 'ai', text: 'Your personal agent is operational. How can I help?' }
  ])
  const [input, setInput] = useState('')
  const [isProcessing, setIsProcessing] = useState(false)
  const [toolStatus, setToolStatus] = useState('')
  // 'auto' follows the sampled wallpaper brightness (the old, only behaviour);
  // 'light'/'dark' pin it. See the data-adaptive note on .ui-layer below.
  const [theme, setTheme] = useState('auto')
  const [wallpaper, setWallpaper] = useState(0)
  const [prevWallpaper, setPrevWallpaper] = useState(null) // outgoing video, kept mounted under the incoming one for the crossfade
  const [bgReady, setBgReady] = useState(false)            // incoming video has decoded a frame — only then is it safe to fade it in
  const [bgBright, setBgBright] = useState(false) // sampled video luminance — drives adaptive chrome contrast
  const videoRef = useRef(null)
  const [voiceEnabled, setVoiceEnabled] = useState(false) // TTS output only — Atlas can speak replies; there is no voice INPUT
  const [weather, setWeather] = useState(null) // { tempF, icon, label } | { error:true } | null (loading)
  const [suggPool] = useState(() => shuffled(SUGGESTION_POOL)) // fixed random order for this session
  const [suggStart, setSuggStart] = useState(0)                // window offset, advances on a timer
  const [chipsIn, setChipsIn] = useState(true)                 // false = mid-rotation fade-out; swap happens while invisible
  const [pendingAction, setPendingAction] = useState(null)     // {type:'confirm',desc} | {type:'build',capability} — echoed straight from the server, no local approve/deny logic
  const [islandPanel, setIslandPanel] = useState(null)         // null | 'controls' | 'search' — what the island is morphed open to
  const [taskWindows, setTaskWindows] = useState([])           // open windows, for the island's taskbar strip
  const [searchQ, setSearchQ] = useState('')
  const [searchResults, setSearchResults] = useState([])
  const [searchSel, setSearchSel] = useState(0)
  const [notifs, setNotifs] = useState([])                     // notification center feed
  const [notifUnread, setNotifUnread] = useState(0)
  // Window spans the full monitor (video reaches the true edge), but the real
  // taskbar draws on top of whatever strip it occupies — pad the interactive
  // layer clear of it so controls near an edge never end up under it.
  const [taskbarInsets, setTaskbarInsets] = useState({ top: 0, left: 0, right: 0, bottom: 0 })
  // On battery the wallpaper video is by far the biggest power draw (1080p30
  // decode + composite, forced alive even when covered). Freeze it on its
  // current frame — a paused muted video costs nothing — and idle the
  // brightness sampler. Resumes automatically on AC.
  const [onBattery, setOnBattery] = useState(false)
  const onBatteryRef = useRef(false)
  const searchInputRef = useRef(null)
  const genRef = useRef(0)             // bumped on /clear to invalidate in-flight turns
  const messagesEndRef = useRef(null)
  const inputRef = useRef(null)
  const audioRef = useRef(null)
  const abortRef = useRef(null)
  const escTimerRef = useRef(null)

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages])

  useEffect(() => {
    inputRef.current?.focus()
  }, [])

  // Track AC/battery from main, and pause/resume the wallpaper accordingly.
  useEffect(() => {
    if (!window.electronAPI?.getOnBattery) return
    window.electronAPI.getOnBattery().then(setOnBattery)
    return window.electronAPI.onPowerState(setOnBattery)
  }, [])
  useEffect(() => {
    onBatteryRef.current = onBattery
    const v = videoRef.current
    if (v) {
      if (onBattery) v.pause()
      else v.play().catch(() => {})
    }
  }, [onBattery])

  // Wallpaper videos vary wildly in brightness — sample a downscaled frame
  // every 800ms and flip the header/chip/text contrast so it never washes
  // out against a bright sky or disappears into a dark scene. Only the
  // top ~60% is sampled since that's where the chat text actually sits —
  // averaging the whole frame let a bright patch elsewhere mask a
  // washed-out chat area.
  // Hysteresis (140 up / 115 down) avoids flicker right at the threshold.
  useEffect(() => {
    const canvas = document.createElement('canvas')
    canvas.width = 16
    canvas.height = 9
    const ctx = canvas.getContext('2d', { willReadFrequently: true })
    const id = setInterval(() => {
      const v = videoRef.current
      if (!v || v.readyState < 2 || onBatteryRef.current) return // frozen frame on battery — keep last contrast
      try {
        ctx.drawImage(v, 0, 0, 16, 9)
        const { data } = ctx.getImageData(0, 0, 16, 9)
        let sum = 0, count = 0
        for (let y = 0; y < 9; y++) {
          if (y >= 6) continue // top ~60% of rows
          for (let x = 0; x < 16; x++) { // full width — chat is centered now
            const i = (y * 16 + x) * 4
            sum += 0.299 * data[i] + 0.587 * data[i + 1] + 0.114 * data[i + 2]
            count++
          }
        }
        const avg = sum / count
        setBgBright(prev => avg > (prev ? 115 : 140))
      } catch { /* frame not ready yet */ }
    }, 800)
    return () => clearInterval(id)
  }, [])

  // Weather for the top-right widget. Refreshes every 15 min; failures degrade
  // to an "unavailable" state rather than throwing.
  useEffect(() => {
    let cancelled = false
    const load = async () => {
      try {
        const res = await fetch(WEATHER_URL)
        if (!res.ok) throw new Error('http ' + res.status)
        const c = (await res.json()).current
        if (!cancelled) setWeather({ tempF: Math.round(c.temperature_2m), ...mapWeather(c.weather_code, c.is_day) })
      } catch {
        if (!cancelled) setWeather({ error: true })
      }
    }
    load()
    const id = setInterval(load, 15 * 60 * 1000)
    return () => { cancelled = true; clearInterval(id) }
  }, [])

  // ── Widget column (fills the old robot space) ───────────────────────────
  // Everything here is battery-cheap by design: minute-cadence timers and
  // event-driven listeners only — no per-second ticks, no animation loops.
  const [now, setNow] = useState(() => new Date())
  useEffect(() => {
    let id
    const arm = () => { id = setTimeout(() => { setNow(new Date()); arm() }, 60000 - (Date.now() % 60000)) }
    arm()
    return () => clearTimeout(id)
  }, [])

  // Battery widget — Chromium's battery API is push-based, zero polling.
  const [battery, setBattery] = useState(null) // { level, charging } | null
  useEffect(() => {
    if (!navigator.getBattery) return
    let bat, update
    navigator.getBattery().then(b => {
      bat = b
      update = () => setBattery({ level: Math.round(b.level * 100), charging: b.charging })
      update()
      b.addEventListener('levelchange', update)
      b.addEventListener('chargingchange', update)
    })
    return () => {
      if (bat) { bat.removeEventListener('levelchange', update); bat.removeEventListener('chargingchange', update) }
    }
  }, [])

  // Upcoming reminders from the bridge's existing reminder store.
  const [reminders, setReminders] = useState([])
  useEffect(() => {
    let stopped = false
    const load = async () => {
      try {
        const res = await fetch(`${BRIDGE_BASE}/api/reminders`)
        if (!res.ok) return
        const data = await res.json()
        if (!stopped) setReminders(data.reminders || [])
      } catch { /* bridge down — keep the last list */ }
    }
    load()
    const id = setInterval(load, 60000)
    return () => { stopped = true; clearInterval(id) }
  }, [])

  // "in 5m" / "in 2h" / "Tue 4:30 PM" — future-facing sibling of relTime below.
  const fmtUntil = (ts) => {
    const s = ts - Date.now() / 1000
    if (s < 60) return 'now'
    if (s < 3600) return `in ${Math.round(s / 60)}m`
    if (s < 86400) return `in ${Math.round(s / 3600)}h`
    const d = new Date(ts * 1000)
    return d.toLocaleDateString([], { weekday: 'short' }) + ' ' + d.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })
  }

  // Rotate the visible 4 suggestion pills while the empty state is showing, so
  // it isn't always the same four. Only runs when they're actually on screen.
  // The swap is done behind a fade — re-keying them in place would pop the old
  // set out on the same frame the new set starts fading in.
  useEffect(() => {
    if (messages.length > 1 || isProcessing) return
    let swap
    const id = setInterval(() => {
      setChipsIn(false)
      swap = setTimeout(() => {
        setSuggStart(s => (s + 4) % SUGGESTION_POOL.length)
        setChipsIn(true)
      }, 320) // must outlast the .3s fade-out so the swap is never seen
    }, 6500)
    return () => { clearInterval(id); clearTimeout(swap) }
  }, [messages.length, isProcessing])

  // Taskbar: poll the open-window list. 2s is responsive enough to feel live
  // without the enumerate showing up in Atlas's own CPU use.
  useEffect(() => {
    let stopped = false
    const poll = async () => {
      try {
        const res = await fetch(WINDOWS_URL)
        if (!res.ok || stopped) return
        const data = await res.json()
        if (!stopped) setTaskWindows(data.windows || [])
      } catch { /* bridge down — keep the last list rather than blanking the bar */ }
    }
    poll()
    const id = setInterval(poll, onBattery ? 10000 : 2000)
    return () => { stopped = true; clearInterval(id) }
  }, [onBattery])

  // Search: debounced so a fast typist fires one indexed query, not one per key.
  useEffect(() => {
    if (islandPanel !== 'search') return
    const q = searchQ.trim()
    if (q.length < 2) { setSearchResults([]); return }
    let stale = false
    const id = setTimeout(async () => {
      try {
        const res = await fetch(`${SEARCH_URL}?q=${encodeURIComponent(q)}`)
        if (!res.ok || stale) return
        const data = await res.json()
        if (!stale) { setSearchResults(data.results || []); setSearchSel(0) }
      } catch { /* ignore — next keystroke retries */ }
    }, 180)
    return () => { stale = true; clearTimeout(id) }
  }, [searchQ, islandPanel])

  // Focus the search box once the island has opened onto it.
  useEffect(() => {
    if (islandPanel === 'search') searchInputRef.current?.focus()
  }, [islandPanel])

  // Seed from main's current insets, then stay live across display/taskbar changes.
  useEffect(() => {
    if (!window.electronAPI) return
    window.electronAPI.getTaskbarInsets().then(setTaskbarInsets)
    return window.electronAPI.onTaskbarInsets(setTaskbarInsets)
  }, [])

  // Notification center: poll the feed, and mark everything read when (and
  // only when) the bell panel is actually opened.
  useEffect(() => {
    let stopped = false
    const load = async () => {
      try {
        const res = await fetch(NOTIFS_URL)
        if (!res.ok) return
        const data = await res.json()
        if (!stopped) { setNotifs(data.notifications || []); setNotifUnread(data.unread || 0) }
      } catch { /* bridge down — next poll */ }
    }
    load()
    const id = setInterval(load, 30000)
    return () => { stopped = true; clearInterval(id) }
  }, [])
  useEffect(() => {
    if (islandPanel !== 'notify' || notifUnread === 0) return
    fetch(`${NOTIFS_URL}/read`, { method: 'POST' }).catch(() => {})
    setNotifUnread(0)
  }, [islandPanel, notifUnread])

  const clearNotifs = () => {
    setNotifs([]); setNotifUnread(0)
    fetch(`${NOTIFS_URL}/clear`, { method: 'POST' }).catch(() => {})
  }

  // "2m ago" — coarse on purpose; the 30s poll re-renders often enough.
  const relTime = (ts) => {
    const s = Math.max(0, Date.now() / 1000 - ts)
    if (s < 60) return 'now'
    if (s < 3600) return `${Math.floor(s / 60)}m ago`
    if (s < 86400) return `${Math.floor(s / 3600)}h ago`
    return `${Math.floor(s / 86400)}d ago`
  }


  // Click anywhere outside the island collapses it — without this an open
  // panel has no dismissal except re-clicking the exact dock button that
  // opened it.
  useEffect(() => {
    if (!islandPanel) return
    const onDown = (e) => { if (!e.target.closest('.island')) setIslandPanel(null) }
    window.addEventListener('pointerdown', onDown)
    return () => window.removeEventListener('pointerdown', onDown)
  }, [islandPanel])

  // Drop the outgoing wallpaper only once the incoming one has fully faded over
  // it, so its removal is invisible rather than a cut.
  useEffect(() => {
    if (prevWallpaper === null || !bgReady) return
    const id = setTimeout(() => setPrevWallpaper(null), 800)
    return () => clearTimeout(id)
  }, [prevWallpaper, bgReady])

  useEffect(() => {
    const onKey = (e) => {
      if (e.ctrlKey && e.shiftKey && e.key === 'W') {
        e.preventDefault()
        window.electronAPI?.revertWallpaper()
        return
      }
      if (e.key !== 'Escape') return
      if (escTimerRef.current) {
        clearTimeout(escTimerRef.current)
        escTimerRef.current = null
        if (abortRef.current) {
          abortRef.current.abort()
          abortRef.current = null
        }
        // Aborting the fetch only drops OUR side; the server keeps running the
        // turn and holding the agent lock, so the next message would block
        // behind it. Tell the server to cancel so the lock frees now.
        genRef.current++
        fetch(AGENT_CANCEL_URL, { method: 'POST' }).catch(() => {})
        setIsProcessing(false)
        setToolStatus('')
      } else {
        escTimerRef.current = setTimeout(() => { escTimerRef.current = null }, 500)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  // The bubble renders raw text. Chat replies are already cleaned server-side
  // (agent.py's clean_text), but proactive check-ins come from a separate
  // Gemini call in proactive.py that isn't — keep this as a cheap, idempotent
  // safety net for those rather than special-casing the two message sources.
  const stripMarkdown = (t) => String(t)
    .replace(/^#{1,6}\s+/gm, '')
    .replace(/\*\*([^*\n]+)\*\*/g, '$1')
    .replace(/__([^_\n]+)__/g, '$1')
    .replace(/^(\s*)\*\s+/gm, '$1• ')
    .replace(/`([^`\n]+)`/g, '$1')

  const addMessage = useCallback((role, text) => {
    setMessages(prev => [...prev, { role, text: role === 'ai' ? stripMarkdown(text) : text }])
  }, [])

  // Post an assistant reply as one or more short bubbles with a brief typing
  // pause between them — the same "double texting" feel Atlas has on Telegram.
  // `gen` (optional) lets a /clear mid-send abort the remaining bubbles.
  const addAiBubbles = useCallback(async (text, gen) => {
    const bubbles = splitBubbles(text)
    if (bubbles.length === 0) return
    for (let i = 0; i < bubbles.length; i++) {
      if (i > 0) {
        setToolStatus('typing…')
        await new Promise(r => setTimeout(r, Math.min(1600, Math.max(500, bubbles[i].length * 12))))
        if (gen !== undefined && genRef.current !== gen) return
        setToolStatus('')
      }
      addMessage('ai', bubbles[i])
    }
  }, [addMessage])

  // Proactive check-ins: poll the bridge for anything Atlas wants to say on its
  // own. This poll doubles as the desktop "presence" heartbeat — while the app
  // is open and polling, the proactive brain routes check-ins here instead of
  // Telegram (Aadi's choice: desktop if open, else Telegram). Arriving messages
  // render as double-texted bubbles, plus an OS toast if the window isn't focused.
  useEffect(() => {
    let stopped = false
    if (typeof Notification !== 'undefined' && Notification.permission === 'default') {
      try { Notification.requestPermission() } catch { /* ignore */ }
    }
    const poll = async () => {
      try {
        const res = await fetch(`${BRIDGE_BASE}/api/proactive/poll`)
        if (!res.ok) return
        const data = await res.json()
        for (const msg of (data.messages || [])) {
          if (stopped) break
          await addAiBubbles(msg)
          speakText(msg)
          if (typeof Notification !== 'undefined' && Notification.permission === 'granted' && document.hidden) {
            try { new Notification('Atlas', { body: String(msg).slice(0, 120) }) } catch { /* ignore */ }
          }
        }
      } catch { /* bridge down or app closing — ignore */ }
    }
    poll()
    const id = setInterval(poll, 15000)
    return () => { stopped = true; clearInterval(id) }
  }, [addAiBubbles])

  // Turn bare URLs in a message into clickable links. In the packaged app the
  // click is caught by main.cjs's window-open handler and opened in the real
  // browser; in the plain browser build it's a normal new-tab link.
  const linkify = (text) => String(text)
    .split(/(https?:\/\/[^\s<>()]+[^\s<>().,;:!?'"])/g)
    .map((part, i) => /^https?:\/\//i.test(part)
      ? <a key={i} href={part} target="_blank" rel="noreferrer" className="msg-link">{part}</a>
      : part)

  const stopSpeaking = () => {
    if (audioRef.current) {
      audioRef.current.pause()
      audioRef.current.src = ''
      audioRef.current = null
    }
  }

  const speakText = (text) => {
    if (!voiceEnabled || !text) return
    const clean = text.replace(/\*\*(.+?)\*\*/g, '$1').replace(/`([^`]+)`/g, '$1').replace(/\[.*?\]/g, '').replace(/[_*~`#>\-=\[\](){}|\\/]/g, ' ').replace(/\s+/g, ' ').trim().slice(0, 1800)
    if (!clean) return
    stopSpeaking()
    // Point <audio> straight at the streaming endpoint so playback starts on the
    // first chunk instead of waiting for a full fetch+blob download.
    const audio = new Audio(`${BRIDGE_BASE}/api/tts?text=${encodeURIComponent(clean)}`)
    audioRef.current = audio
    audio.onended = () => { if (audioRef.current === audio) audioRef.current = null }
    audio.onerror = () => { console.error('TTS playback failed'); if (audioRef.current === audio) audioRef.current = null }
    audio.play().catch(e => console.error('TTS failed:', e.message))
  }

  const callBridge = async (action, data) => {
    try {
      const res = await fetch(BRIDGE_URL, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action, data }),
        signal: abortRef.current?.signal,
      })
      const json = await res.json()
      if (json.status === 'error') return `ERROR: ${json.message || json.output || 'action failed'}`
      return json.message || json.output || "Action completed."
    } catch (e) {
      if (e.name === 'AbortError') throw e
      return "Error: Could not connect to Python Bridge."
    }
  }

  // The one call every real message goes through now — the agent (system
  // prompt, tool list, tool-call loop, destructive-confirm/request-new-tool
  // gating) all live server-side in agent.py. This client just sends text and
  // renders whatever comes back.
  const sendToAgent = async (text) => {
    const res = await fetch(AGENT_CHAT_URL, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text, channel: 'desktop' }),
      signal: abortRef.current?.signal,
    })
    if (!res.ok) {
      const rawError = await res.text()
      if (res.status === 429) throw new Error("Rate limited. Please wait a moment and try again.")
      let detail = rawError
      try { detail = JSON.parse(rawError).detail || rawError } catch {}
      throw new Error(`Error ${res.status}: ${detail}`)
    }
    const data = await res.json()
    return { text: data.text || 'Done.', pending: data.pending || null }
  }

  // Live "Running X…" indicator while the agent works — the tool-call loop
  // runs server-side now, so polling bridge's status is the only way to see
  // progress mid-turn (mirrors what the phone UI already does).
  useEffect(() => {
    if (!isProcessing) return
    let cancelled = false
    const poll = async () => {
      try {
        const res = await fetch(AGENT_STATUS_URL)
        if (!res.ok || cancelled) return
        const s = await res.json()
        if (!cancelled) setToolStatus(s.busy ? (s.tool || '') : '')
      } catch { /* transient — ignore, next tick retries */ }
    }
    poll()
    const id = setInterval(poll, 1000)
    return () => { cancelled = true; clearInterval(id) }
  }, [isProcessing])

  // Seed the message list from the shared conversation on launch, so opening
  // the desktop app after texting Telegram/phone shows what already happened
  // there — it's the same conversation, not a separate one.
  useEffect(() => {
    (async () => {
      try {
        const res = await fetch(AGENT_HISTORY_URL)
        if (!res.ok) return
        const data = await res.json()
        const seeded = (data.messages || []).map(m => ({ role: m.role, text: m.text }))
        if (seeded.length) setMessages(seeded)
      } catch { /* bridge not up yet — keep the default greeting */ }
    })()
  }, [])

  const handleSend = async (overrideText) => {
    const text = (overrideText ?? input).trim()
    if (!text || isProcessing) return
    setInput('')
    if (inputRef.current) inputRef.current.style.height = 'auto'

    // A confirm/build question is open — clear the local pill UI now. Whatever
    // the user sends next (typed or via the pill) is just forwarded below; the
    // SERVER, not this client, decides whether it resolves the question.
    if (pendingAction) setPendingAction(null)

    if (text === '/clear') {
      genRef.current++
      abortRef.current?.abort()
      abortRef.current = null
      setMessages([{ role: 'ai', text: 'Your personal agent is operational. How can I help?' }])
      setIsProcessing(false)
      setToolStatus('')
      fetch(AGENT_CLEAR_URL, { method: 'POST' }).catch(() => {})
      return
    }

    if (text === '/light' || text === '/dark' || text === '/auto') {
      setTheme(text.slice(1))
      return
    }

    const wallpaperMatch = /^\/([1-9]\d*)$/.exec(text)
    if (wallpaperMatch) {
      changeWallpaper(Number(wallpaperMatch[1]) - 1)
      return
    }

    if (text === '/voice') {
      setVoiceEnabled(true)
      return
    }

    if (text === '/mute') {
      setVoiceEnabled(false)
      stopSpeaking()
      return
    }

    if (text === '/reload') {
      addMessage('user', text)
      const r = await callBridge('reload_tools', {})
      addMessage('ai', String(r))
      return
    }

    addMessage('user', text)
    setIsProcessing(true)
    const gen = genRef.current
    abortRef.current = new AbortController()
    try {
      const result = await sendToAgent(text)
      // Discard the result entirely if a /clear happened while we were waiting.
      if (genRef.current !== gen) return
      setPendingAction(result.pending)
      await addAiBubbles(result.text, gen)
      speakText(result.text)
    } catch (e) {
      if (e.name !== 'AbortError' && genRef.current === gen) addMessage('ai', "Error: " + e.message)
    } finally {
      if (genRef.current === gen) {
        abortRef.current = null
        setIsProcessing(false)
        setToolStatus('')
        inputRef.current?.focus()
      }
    }
  }

  const handleKey = (e) => {
    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); handleSend() }
  }

  // Whether Atlas speaks replies (TTS output) — toggled from the island.
  const toggleVoice = () => { if (voiceEnabled) stopSpeaking(); setVoiceEnabled(v => !v) }

  // The one way to change wallpaper — hands the outgoing index to the crossfade
  // layer instead of swapping the src underneath a single <video>, which cuts
  // to black while the new file decodes.
  const changeWallpaper = (i) => {
    if (i === wallpaper || i >= WALLPAPERS.length) return
    setPrevWallpaper(wallpaper)
    setBgReady(false)
    setWallpaper(i)
  }

  const focusWindow = async (hwnd) => {
    try {
      await fetch(WINDOW_FOCUS_URL, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ hwnd }),
      })
    } catch { /* window vanished between poll and click — next poll drops it */ }
  }

  const closeWindow = async (hwnd) => {
    // Drop the tab immediately — the next /api/windows poll reconciles if the
    // app refused to close (unsaved-changes prompt, etc.).
    setTaskWindows(ws => ws.filter(w => w.hwnd !== hwnd))
    try {
      await fetch(WINDOW_CLOSE_URL, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ hwnd }),
      })
    } catch { /* bridge down — poll will restore the tab */ }
  }

  const openSearchHit = async (hit) => {
    if (!hit) return
    setIslandPanel(null)
    setSearchQ('')
    try {
      await fetch(SEARCH_OPEN_URL, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path: hit.path, launchKind: hit.launchKind || 'file' }),
      })
    } catch { /* ignore */ }
  }

  const onSearchKey = (e) => {
    // Escape/Enter must not reach the window-level handlers (double-Esc cancel).
    if (e.key === 'Escape') { e.stopPropagation(); setIslandPanel(null); setSearchQ(''); return }
    if (e.key === 'ArrowDown') { e.preventDefault(); setSearchSel(s => Math.min(s + 1, Math.max(searchResults.length - 1, 0))); return }
    if (e.key === 'ArrowUp') { e.preventDefault(); setSearchSel(s => Math.max(s - 1, 0)); return }
    if (e.key === 'Enter') {
      e.preventDefault(); e.stopPropagation()
      const hit = searchResults[searchSel]
      if (hit) { openSearchHit(hit); return }
      // No local match — Enter falls through to the web-search row's action.
      // window.open is routed to the real browser by main.cjs's window-open
      // handler; in the dev browser it's just a new tab.
      const q = searchQ.trim()
      if (q.length >= 2) {
        window.open(`https://www.google.com/search?q=${encodeURIComponent(q)}`)
        setIslandPanel(null)
        setSearchQ('')
      }
    }
  }

  // Switching directly between two open panels (controls -> search or vice
  // versa) used to hard-swap the DOM content mid-flight — no transition value
  // actually changes when both states are "expanded", so it just snapped.
  // Closing first lets the existing open/close animation (already tuned) run
  // in both directions; the reopen waits for the content fade-out (.26s) so
  // the swap happens while the panel is invisible.
  const swapTimerRef = useRef(null)
  const toggleIsland = (panel) => setIslandPanel(p => {
    // A queued swap from a previous rapid click must not fire on top of this
    // one — clear it unconditionally before deciding anything.
    clearTimeout(swapTimerRef.current)
    if (p === panel) return null
    if (p) { swapTimerRef.current = setTimeout(() => setIslandPanel(panel), 300); return null }
    return panel
  })

  // What the panel row actually renders. During the close animation
  // islandPanel is already null, so keep showing whichever panel was last
  // open — otherwise closing Search falls through to the Control Center
  // branch of the ternary and CC visibly flashes in mid-collapse.
  const lastPanelRef = useRef('controls')
  if (islandPanel) lastPanelRef.current = islandPanel
  const shownPanel = islandPanel ?? lastPanelRef.current

  // Section headers for the search panel — kept in whatever order the kinds
  // first appear in (backend already ranks apps/folders/files), so this is
  // just inserting labels at the boundaries, not re-sorting anything.
  const SEARCH_SECTION_LABEL = { app: 'Apps', folder: 'Folders', file: 'Documents' }
  const searchSections = []
  for (const r of searchResults) {
    const last = searchSections[searchSections.length - 1]
    if (!last || last.kind !== r.kind) searchSections.push({ kind: r.kind, items: [r] })
    else last.items.push(r)
  }

  const showSuggestions = messages.length <= 1 && !isProcessing
  // The whole UI's contrast keys off data-adaptive; theme decides what feeds it.
  // That is why Dark/Light appeared dead before: the sampler always won.
  const adaptive = theme === 'auto' ? (bgBright ? 'bright' : 'dim') : (theme === 'light' ? 'bright' : 'dim')
  const visibleSuggestions = Array.from({ length: 4 }, (_, i) => suggPool[(suggStart + i) % suggPool.length])

  // The wallpaper must NEVER stop. `loop` + onEnded cover the normal path,
  // but a video can also stop without 'ended' ever firing: an OS
  // sleep/resume or GPU reset wedges the decoder (playing but frozen), power
  // throttling pauses it, or a media error kills it outright. This watchdog
  // checks every 3s and revives whichever way it died.
  useEffect(() => {
    let lastTime = -1
    const id = setInterval(() => {
      const v = videoRef.current
      if (!v || onBatteryRef.current) return // paused on purpose — don't revive
      if (v.error) { v.load(); v.play().catch(() => {}); lastTime = -1; return }
      if (v.paused || v.ended) {
        v.play().catch(() => {})
      } else if (v.currentTime === lastTime) {
        // "Playing" but the clock hasn't moved since last tick: wedged decoder.
        v.currentTime = 0
        v.play().catch(() => {})
      }
      lastTime = v.currentTime
    }, 3000)
    return () => clearInterval(id)
  }, [wallpaper])

  const autoResize = (e) => {
    e.target.style.height = 'auto'
    e.target.style.height = Math.min(e.target.scrollHeight, 96) + 'px'
  }


  return (
    <div className="app-shell">
      <div className="bg-layer">
        {prevWallpaper !== null && (
          <video
            key={`prev-${prevWallpaper}`}
            className="bg-video prev"
            src={`${import.meta.env.BASE_URL}live-bg/${WALLPAPERS[prevWallpaper]}`}
            autoPlay loop muted playsInline
          />
        )}
        <video
          ref={videoRef}
          key={wallpaper}
          className={`bg-video${bgReady ? ' ready' : ''}`}
          src={`${import.meta.env.BASE_URL}live-bg/${WALLPAPERS[wallpaper]}`}
          autoPlay loop muted playsInline
          // On battery, freeze on the first decoded frame (autoplay would
          // otherwise restart a freshly-mounted video regardless of power).
          onLoadedData={(e) => { setBgReady(true); if (onBatteryRef.current) e.currentTarget.pause() }}
          // Belt-and-suspenders: the native `loop` attribute has been
          // observed not restarting these files in Electron's Chromium —
          // 'ended' never fires at all for a video actually honoring loop,
          // so this only ever kicks in when native loop silently failed.
          onEnded={(e) => { const v = e.currentTarget; v.currentTime = 0; v.play().catch(() => {}) }}
          // Nothing in the app ever pauses the wallpaper on purpose, so any
          // pause (power throttling, occlusion, sleep) is unwanted — resume
          // instantly instead of waiting for the 3s watchdog tick.
          onPause={(e) => { if (!onBatteryRef.current) e.currentTarget.play().catch(() => {}) }}
        />
      </div>

      <div
        className="ui-layer"
        data-theme={theme}
        data-adaptive={adaptive}
        data-wallpaper={wallpaper}
        style={{
          paddingTop: taskbarInsets.top,
          paddingRight: taskbarInsets.right,
          paddingBottom: taskbarInsets.bottom,
          paddingLeft: taskbarInsets.left,
        }}
      >
        {/* Dynamic-island: one element that morphs between the collapsed pill and
            the open Control Center. The panel stays mounted at all times — the
            grid row collapses to 0fr — so both directions animate. */}
        <div className={`island${islandPanel ? ' expanded' : ''}`}>
          <div className="island-bar">
            {/* Controls */}
            <nav className="island-group" aria-label="Atlas controls">
              <button
                className={`dock-btn ${voiceEnabled ? 'active' : ''}`}
                onClick={toggleVoice}
                title={voiceEnabled ? 'Spoken replies on' : 'Spoken replies off'}
                aria-label={voiceEnabled ? 'Turn spoken replies off' : 'Turn spoken replies on'}
                aria-pressed={voiceEnabled}
              >{voiceEnabled ? ICONS.volume : ICONS.volumeOff}</button>
              <button
                className={`dock-btn ${islandPanel === 'controls' ? 'active' : ''}`}
                onClick={() => toggleIsland('controls')}
                title="Control Center"
                aria-label="Toggle Control Center"
                aria-expanded={islandPanel === 'controls'}
              >{ICONS.sliders}</button>
            </nav>

            <div className="dock-sep" />

            {/* Taskbar — open windows */}
            <nav
              className="island-tasks"
              aria-label="Open windows"
              // Vertical wheel scrolls the strip horizontally — there's no
              // visible scrollbar to grab inside a 52px bar.
              onWheel={(e) => { if (e.deltaY) e.currentTarget.scrollLeft += e.deltaY }}
            >
              {taskWindows.length === 0 && <span className="tasks-empty">No open windows</span>}
              {taskWindows.map(w => (
                <button
                  key={w.hwnd}
                  className={`task-btn${w.active ? ' active' : ''}${w.minimized ? ' minimized' : ''}`}
                  onClick={() => focusWindow(w.hwnd)}
                  title={`${w.title}${w.app ? ` — ${w.app}` : ''}`}
                >
                  <span className="task-dot" />
                  <span className="task-title">{w.title}</span>
                  {/* span, not button: nested buttons are invalid HTML and the
                      whole tab is already a button. */}
                  <span
                    className="task-close"
                    role="button"
                    aria-label={`Close ${w.title}`}
                    title="Close window"
                    onClick={(e) => { e.stopPropagation(); closeWindow(w.hwnd) }}
                  >{ICONS.close}</span>
                </button>
              ))}
            </nav>

            <div className="dock-sep" />

            {/* Search */}
            <button
              className={`dock-btn ${islandPanel === 'search' ? 'active' : ''}`}
              onClick={() => toggleIsland('search')}
              title="Search files, apps and folders"
              aria-label="Search"
              aria-expanded={islandPanel === 'search'}
            >{ICONS.search}</button>

            {/* Notifications */}
            <button
              className={`dock-btn bell-btn ${islandPanel === 'notify' ? 'active' : ''}`}
              onClick={() => toggleIsland('notify')}
              title="Notifications"
              aria-label={notifUnread > 0 ? `Notifications, ${notifUnread} unread` : 'Notifications'}
              aria-expanded={islandPanel === 'notify'}
            >
              {ICONS.bell}
              {notifUnread > 0 && <span className="bell-badge">{notifUnread > 9 ? '9+' : notifUnread}</span>}
            </button>
          </div>

          <div className="island-panel">
            {shownPanel === 'notify' ? (
              <div className="cc-inner notify-inner">
                <div className="notify-head">
                  <span className="cc-label">Notifications</span>
                  {notifs.length > 0 && (
                    <button className="notify-clear" onClick={clearNotifs}>Clear all</button>
                  )}
                </div>
                <div className="notify-list">
                  {notifs.length === 0 && <div className="search-empty">Nothing yet — job results, reminders, and new emails land here.</div>}
                  {notifs.map(n => (
                    <div className="notify-row" key={n.id}>
                      <span className="hit-icon">
                        {n.source === 'email' ? ICONS.mail
                          : n.source === 'job' ? ICONS.rocket
                          : n.source === 'reminder' ? ICONS.flag
                          : n.source === 'claude' ? ICONS.sparkle
                          : ICONS.cloud}
                      </span>
                      <span className="hit-text">
                        <span className="hit-name">{n.title}</span>
                        {n.body && <span className="notify-body">{n.body}</span>}
                      </span>
                      <span className="notify-time">{relTime(n.ts)}</span>
                    </div>
                  ))}
                </div>
              </div>
            ) : shownPanel === 'search' ? (
              <div className="cc-inner search-inner">
                <input
                  ref={searchInputRef}
                  className="search-input"
                  placeholder="Search files, apps, folders…"
                  value={searchQ}
                  onChange={(e) => setSearchQ(e.target.value)}
                  onKeyDown={onSearchKey}
                  aria-label="Search query"
                />
                {/* idle (collapsed to zero height) until a query is actually
                    searchable — 1 char never fetches, so it must not reserve
                    the 180px results floor either. */}
                <div className={`search-results${searchQ.trim().length >= 2 ? '' : ' idle'}`}>
                  {searchQ.trim().length >= 2 && searchResults.length === 0 && (
                    <div className="search-empty">No matches</div>
                  )}
                  {(() => {
                    let i = -1
                    return searchSections.map(section => (
                      <div className="search-section" key={section.kind}>
                        <div className="search-section-label">
                          {SEARCH_SECTION_LABEL[section.kind] || section.kind}
                        </div>
                        {section.items.map(r => {
                          i += 1
                          const idx = i
                          return (
                            <button
                              key={r.path}
                              className={`search-hit${idx === searchSel ? ' sel' : ''}`}
                              onMouseEnter={() => setSearchSel(idx)}
                              onClick={() => openSearchHit(r)}
                              title={r.kind === 'app' ? r.name : r.path}
                            >
                              <span className="hit-icon">
                                {r.kind === 'app'
                                  ? (r.icon ? <img src={r.icon} alt="" width="18" height="18" /> : ICONS.app)
                                  : r.kind === 'folder' ? ICONS.folder : ICONS.file}
                              </span>
                              <span className="hit-text">
                                <span className="hit-name">{r.name}</span>
                                {r.kind !== 'app' && <span className="hit-path">{r.path}</span>}
                              </span>
                            </button>
                          )
                        })}
                      </div>
                    ))
                  })()}
                  {searchQ.trim().length >= 2 && (
                    <a
                      className="search-hit search-web"
                      href={`https://www.google.com/search?q=${encodeURIComponent(searchQ.trim())}`}
                      target="_blank" rel="noreferrer"
                      title="Search the web"
                    >
                      <span className="hit-icon">{ICONS.globe}</span>
                      <span className="hit-text">
                        <span className="hit-name">Search the web for "{searchQ.trim()}"</span>
                      </span>
                    </a>
                  )}
                </div>
              </div>
            ) : (
              <div className="cc-inner">
                <div className="cc-row">
                  <span className="cc-label">Appearance</span>
                  <div className="cc-seg">
                    <button className={theme === 'auto' ? 'active' : ''} onClick={() => setTheme('auto')} title="Follow the wallpaper's brightness">Auto</button>
                    <button className={theme === 'light' ? 'active' : ''} onClick={() => setTheme('light')}>Light</button>
                    <button className={theme === 'dark' ? 'active' : ''} onClick={() => setTheme('dark')}>Dark</button>
                  </div>
                </div>
                <div className="cc-row">
                  <span className="cc-label">Wallpaper</span>
                  <div className="cc-wallpapers">
                    {WALLPAPER_META.map((w, i) => (
                      <button key={w.label} className={`cc-wp ${wallpaper === i ? 'active' : ''}`} onClick={() => changeWallpaper(i)}>
                        {ICONS[w.icon]}<span>{w.label}</span>
                      </button>
                    ))}
                  </div>
                </div>
                <div className="cc-row">
                  <span className="cc-label">Weather · Lancaster, PA</span>
                  <div className="cc-weather-val">
                    {weather && !weather.error ? WX[weather.icon] : WX.cloudy}
                    <span>{weather && !weather.error ? `${weather.tempF}°F · ${weather.label}` : 'Unavailable'}</span>
                  </div>
                </div>
              </div>
            )}
          </div>
        </div>
        <div id="main">
          {/* Left: Chat */}
          <div id="chat-column">
            <div id="messages">
              {messages.map((msg, i) => (
                <div key={i} className={`msg ${msg.role}`}>
                  <div className="msg-meta"><span className="msg-who">{msg.role === 'user' ? 'You' : 'Atlas'}</span></div>
                  <div className="msg-bubble">{linkify(msg.text)}</div>
                </div>
              ))}
              {showSuggestions && (
                <div className={`suggestions${chipsIn ? '' : ' out'}`}>
                  {visibleSuggestions.map((s) => (
                    <button key={s.label} className="suggestion-chip" onClick={() => handleSend(s.prompt)}>
                      {ICONS[s.icon]}<span>{s.label}</span>
                    </button>
                  ))}
                </div>
              )}
              {isProcessing && (
                <div className="msg ai">
                  <div className="msg-meta"><span className="msg-who">Atlas</span></div>
                  <div className="msg-bubble">
                    {toolStatus ? (
                      <span style={{ opacity: 0.7, fontSize: '0.85em' }}>Running {toolStatus}...</span>
                    ) : (
                      <div className="typing-indicator">
                        <div className="typing-dot"></div>
                        <div className="typing-dot"></div>
                        <div className="typing-dot"></div>
                      </div>
                    )}
                  </div>
                </div>
              )}
              {pendingAction && !isProcessing && (
                <div className="confirm-actions" style={{ display: 'flex', gap: '8px', margin: '4px 0 10px' }}>
                  <button className="suggestion-chip" onClick={() => handleSend('yes')}>
                    <span>{pendingAction.type === 'build' ? 'Yes, build it' : 'Yes, go ahead'}</span>
                  </button>
                  <button className="suggestion-chip" onClick={() => handleSend('no')}>
                    <span>No</span>
                  </button>
                </div>
              )}
              <div ref={messagesEndRef} />
            </div>
            <div id="input-dock">
              <div id="input-bar">
                <textarea
                  id="user-input"
                  rows="1"
                  placeholder="Ask me anything or run a command..."
                  value={input}
                  onChange={(e) => { setInput(e.target.value); autoResize(e) }}
                  onKeyDown={handleKey}
                  ref={inputRef}
                />
                <button id="send-btn" onClick={() => handleSend()} disabled={isProcessing || !input.trim()}>
                  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" width="16" height="16">
                    <line x1="22" y1="2" x2="11" y2="13"/><polygon points="22 2 15 22 11 13 2 9 22 2"/>
                  </svg>
                </button>
              </div>
            </div>
          </div>

          {/* Right: glanceable widgets — static DOM in the old robot column.
              Minute-cadence updates only, so this stays battery-free. */}
          <aside id="widget-column">
            <div className="widget-card clock-card">
              <div className="clock-time">{now.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })}</div>
              <div className="clock-date">{now.toLocaleDateString([], { weekday: 'long', month: 'long', day: 'numeric' })}</div>
            </div>

            <div className="widget-card wx-card">
              <div className="wx-icon">{weather && !weather.error ? WX[weather.icon] : WX.cloudy}</div>
              <div>
                <div className="wx-temp">{weather && !weather.error ? `${weather.tempF}°` : '--'}</div>
                <div className="wx-label">{weather && !weather.error ? weather.label : 'Weather unavailable'}</div>
              </div>
            </div>

            {battery && (
              <div className="widget-card batt-card">
                <div className="batt-track"><div className="batt-fill" style={{ width: `${battery.level}%` }} /></div>
                <span className="batt-pct">{battery.charging ? '⚡ ' : ''}{battery.level}%</span>
              </div>
            )}

            <div className="widget-card rem-card">
              <div className="widget-title">Up next</div>
              {reminders.length === 0
                ? <div className="rem-empty">Nothing scheduled — ask Atlas to remind you of something.</div>
                : reminders.slice(0, 5).map(r => (
                  <div key={r.id} className="rem-row">
                    <span className="rem-msg">{r.message}</span>
                    <span className="rem-when">{fmtUntil(r.fire_at)}</span>
                  </div>
                ))}
            </div>
          </aside>
        </div>
      </div>
    </div>
  )
}

export default App
