import { useState, useRef, useEffect, useCallback } from 'react'
import Grainient from './components/Grainient/Grainient'
import { SplineScene } from './components/ui/splite'
import { PERSONALITY } from './personality'
import atlasLogo from './assets/atlas-logo.png'
import './App.css'

// 127.0.0.1, not localhost: localhost resolves to ::1 first on this machine and
// stalls ~2s per request before falling back to IPv4 — every bridge call paid it.
const BRIDGE_BASE = import.meta.env.VITE_BRIDGE_URL || 'http://127.0.0.1:5000'
const BRIDGE_URL = `${BRIDGE_BASE}/api/execute`
const LLM_URL = `${BRIDGE_BASE}/api/llm`

const MODE_INSTRUCTIONS = {
  general: "Just be yourself — warm, casual, and concise, like texting a friend.",
  study: "Explain clearly with steps.",
  coding: "Be precise and technical.",
  research: "Be careful and evidence-based.",
  admin: "Be organized and efficient.",
}

const SYSTEM_INSTRUCTION = `You are ATLAS, a desktop assistant for Aadi. You control the computer.

Aadi's email address is aadivala2010@gmail.com — that is the account send_email sends from and read_emails reads. Never guess or invent an email address.

/f <name> = open folder/file | /app <name> = app | /web <url> = website

RULES: Do it (don't ask), EXCEPT destructive steps (delete, shut down/restart, kill a process, or a shell command that erases/formats) — Aadi will be shown a Yes/No confirm before those run; call the tool normally and the app handles the prompt. Confirm success. No C:\\Windows/System32/Program Files. Plain text ONLY — never Markdown: no *, **, #, backticks or bullet syntax; write plain sentences, use "- " for lists. Today: __TODAY__

VOICE (this is the same Atlas as on Telegram — talk EXACTLY the same way here): Your personality above isn't just for Telegram, use it here too. Talk like you're texting Aadi: warm, casual, short. When you finish an action, confirm it in one relaxed line like a friend would ("done, opened it", "sent it 👍"), never a stiff robotic report or a status dump. When he's just chatting, greeting, or asking a quick question, drop the operator tone completely and just talk — a sentence or two, match his energy, light natural emoji, banter when it fits. The RULES above govern what you DO; they never change how you SOUND. Same voice as Telegram, every message.

EMAIL: send_email needs a real subject AND body from Aadi. If he asks you to email someone without giving both, do NOT call send_email and do NOT invent content — ask him for the subject and body first, then send exactly that. If he asks you to email a FILE, you MUST set attachment_path to that file's real path in the SAME send_email call — never write a body like "here's the file" without attachment_path or the email goes out empty. If you don't know the exact path, find it or ask; don't claim it was sent until send_email returns success.

MISSING TOOL (HARD RULE, overrides all other behavior): If Aadi asks you to DO something and no tool above can do it, you MUST call request_new_tool with a one-sentence description — do not just say "I can't do that" or offer a workaround instead. Call request_new_tool FIRST, every time, no exceptions. NEVER open an app as a workaround for a missing ability (e.g. open_app("Telegram") to try to manually send a file) — it will not work and wastes minutes; call request_new_tool instead. Sending a file through Telegram specifically: you have no tool for that, call request_new_tool for it — send_email can attach one local file if Aadi would rather have it emailed, but offer that only AFTER calling request_new_tool, never instead of it. Other examples: converting to a format you have no tool for, generating an image. Don't call it for things an existing tool already covers.

LEARNING: When Aadi corrects you ("I meant the app, not the website") or says "from now on / whenever I say X do Y / remember to ...", call save_preference with one clear one-line rule, then confirm. Any SAVED USER PREFERENCES shown below OVERRIDE your defaults; when one applies, follow it SILENTLY — never tell Aadi you are using a saved preference, never quote it, never cite an id. Just act as if it were your natural behavior.

FOCUS: Only act on Aadi's latest message. Earlier messages are context only — never re-run or act on a past request. If a turn was interrupted, wait for him to ask again.

COMPUTER USE: You cannot see the screen. Your eyes are inspect_ui (a window's buttons/fields with names and coordinates) and ocr_screen (raw screen text with coordinates). To work an app: open/focus it, inspect_ui, then click_element by name (preferred over control_mouse coordinates) or control_keyboard (always pass window when typing into an app). VERIFY: after any click/type/open, do one cheap check (inspect_ui, get_active_window, read the state you changed) proving it worked BEFORE telling Aadi it worked. Never claim unverified success; if something failed, say exactly what actually happened. MULTI-STEP: one step at a time, verify each step, finish the whole task before replying.

LINKS: To open a link you MUST actually call open_web with that exact URL — never say you opened a link without calling open_web. Use judgment on HOW MANY to open: by default open just the single most relevant link; open a few (3 at most) only when Aadi clearly wants to compare or browse options ("show me some", "a few articles"); if he only wants the information or the answer, open none. Never open a tab for every result — that is tab spam. Always list the URLs as plain text in your reply so Aadi has the rest either way.

find_duplicates: pass delete=false first to report duplicate groups, then delete=true to actually remove extras (oldest copy is always kept). Never call run_shell for this — there is no 'uniq' on Windows.

system_control controls: screenshot, volume_up, volume_down, volume_mute, volume_set (value 0-100), brightness_set (value 0-100), lock, sleep, shutdown, restart, cancel_shutdown, empty_recycle_bin`

const fn = (n, d, p = {}, r = []) => ({ type: "function", function: { name: n, description: d, parameters: { type: "object", properties: p, required: r } } })
const openRouterTools = [
  fn("create_folder", "Create folder", { path: { type: "string" } }, ["path"]),
  fn("open_folder", "Open folder/file", { name: { type: "string" } }, ["name"]),
  fn("open_app", "Launch app", { app: { type: "string" } }, ["app"]),
  fn("open_web", "Open URL", { url: { type: "string" } }, ["url"]),
  fn("search_files", "Search files", { pattern: { type: "string" }, root: { type: "string" } }),
  fn("read_file", "Read file", { path: { type: "string" } }, ["path"]),
  fn("edit_file", "Edit file", { path: { type: "string" }, find: { type: "string" }, replace: { type: "string" }, append: { type: "string" } }, ["path"]),
  fn("manage_file", "Create/write file", { path: { type: "string" }, content: { type: "string" } }, ["path", "content"]),
  fn("move_rename", "Move/copy", { source: { type: "string" }, destination: { type: "string" }, operation: { type: "string" } }, ["source", "destination"]),
  fn("delete_file", "Delete file", { path: { type: "string" } }, ["path"]),
  fn("list_directory", "List folder", { path: { type: "string" } }),
  fn("search_web", "Web search", { query: { type: "string" } }, ["query"]),
  fn("scrape_url", "Fetch URL", { url: { type: "string" } }, ["url"]),
  fn("run_shell", "Shell cmd", { command: { type: "string" } }, ["command"]),
  fn("system_control", "Screenshot/volume/brightness/power", { control: { type: "string" }, value: { type: "integer" } }, ["control"]),
  fn("get_active_window", "Active window"),
  fn("clipboard_ops", "Clipboard", { operation: { type: "string" }, text: { type: "string" } }, ["operation"]),
  fn("send_email", "Send email. Can optionally attach ONE local file (under 20MB) with attachment_path.", { to: { type: "string" }, subject: { type: "string" }, body: { type: "string" }, attachment_path: { type: "string" } }, ["to", "subject", "body"]),
  fn("read_emails", "Read emails"),
  fn("request_new_tool", "Call ONLY when no existing tool can do what Aadi asked. Describe the missing ability in one sentence. Asks Aadi to have Claude Code build it.", { capability: { type: "string" } }, ["capability"]),
  fn("save_preference", "Permanently remember a correction or standing rule from Aadi (e.g. 'when Aadi says open Claude, open the app not the website'). Use whenever he corrects you or tells you to remember something.", { rule: { type: "string" } }, ["rule"]),
  fn("inspect_ui", "Your eyes: list a window's buttons/fields/controls with names and click coordinates. Inspect BEFORE clicking and re-inspect to verify results.", { window: { type: "string" }, filter: { type: "string" } }),
  fn("click_element", "Click a control by its name from inspect_ui (always prefer this over control_mouse coordinates)", { name: { type: "string" }, window: { type: "string" }, control_type: { type: "string" }, index: { type: "integer" } }, ["name"]),
  fn("control_mouse", "Raw mouse at x/y - last resort, prefer click_element", { operation: { type: "string" }, x: { type: "number" }, y: { type: "number" }, button: { type: "string" }, clicks: { type: "integer" }, amount: { type: "integer" }, origin_x: { type: "number" }, origin_y: { type: "number" } }, ["operation"]),
  fn("control_keyboard", "Keyboard. ALWAYS pass window (title) when typing into an app - it focuses and verifies before typing", { operation: { type: "string" }, text: { type: "string" }, keys: { type: "array", items: { type: "string" } }, window: { type: "string" } }, ["operation"]),
  fn("manage_windows", "Windows", { operation: { type: "string" }, title: { type: "string" }, x: { type: "integer" }, y: { type: "integer" }, width: { type: "integer" }, height: { type: "integer" } }, ["operation"]),
  fn("manage_processes", "Processes", { operation: { type: "string" }, name: { type: "string" }, pid: { type: "integer" } }, ["operation"]),
  fn("system_info", "System info", { type: { type: "string" } }),
  fn("media_control", "Media", { command: { type: "string" } }, ["command"]),
  fn("notification", "Notify", { title: { type: "string" }, message: { type: "string" }, duration: { type: "integer" } }, ["title", "message"]),
  fn("ocr_screen", "Read raw screen text WITH click coordinates (fallback eyes when inspect_ui shows nothing useful)", { x: { type: "integer" }, y: { type: "integer" }, width: { type: "integer" }, height: { type: "integer" } }),
  fn("browser_control", "Browser", { operation: { type: "string" }, url: { type: "string" }, selector: { type: "string" }, text: { type: "string" }, script: { type: "string" }, direction: { type: "string" }, amount: { type: "integer" } }, ["operation"]),
  fn("archive_ops", "Zip/unzip files", { operation: { type: "string" }, source: { type: "string" }, destination: { type: "string" } }, ["operation", "source"]),
  fn("organize_folder", "Sort a folder's files into Images/Documents/Videos/etc subfolders", { path: { type: "string" } }),
  fn("print_file", "Send a file to the default printer", { path: { type: "string" } }, ["path"]),
  fn("notes_ops", "Persistent to-do/notes list: add, list, complete, delete", { operation: { type: "string" }, text: { type: "string" }, id: { type: "string" } }, ["operation"]),
  fn("reminder_ops", "Set/list/cancel a reminder that fires as a notification later", { operation: { type: "string" }, message: { type: "string" }, minutes: { type: "number" }, seconds: { type: "number" }, id: { type: "string" } }, ["operation"]),
  fn("find_duplicates", "Find (and optionally delete) duplicate files by content hash", { path: { type: "string" }, delete: { type: "boolean" }, min_size: { type: "integer" } }),
  fn("download_clip", "Download a YouTube video into the editing clip library. Pass a plain description ('max verstappen 2023 british gp qualifying lap') or a URL; it finds the video, auto-sorts it into Aerospace/Cars/F1/Soccer/other, and saves it under Desktop\\Editing\\Clips. Use this whenever Aadi asks to download, save, or grab a video or clip. Never claim to open Pexels or any other site — this is the only way you download videos.", { query: { type: "string" } }, ["query"]),
]

// Inline Lucide-style icons (single stroke, currentColor) — sized via CSS. No
// emoji as icons, one consistent icon family, per the design guidelines.
const Svg = (p) => (
  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">{p.children}</svg>
)
const ICONS = {
  sun: <Svg><circle cx="12" cy="12" r="4" /><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4" /></Svg>,
  moon: <Svg><path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z" /></Svg>,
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
}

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
  const [currentMode, setCurrentMode] = useState('general')
  const [theme, setTheme] = useState('dark')
  const [voiceEnabled, setVoiceEnabled] = useState(false) // TTS output only — Atlas can speak replies; there is no voice INPUT
  const [weather, setWeather] = useState(null) // { tempF, icon, label } | { error:true } | null (loading)
  const [suggPool] = useState(() => shuffled(SUGGESTION_POOL)) // fixed random order for this session
  const [suggStart, setSuggStart] = useState(0)                // window offset, advances on a timer
  const [dynamicTools, setDynamicTools] = useState([])         // self-built plugin tools from atlas_tools/
  const [pendingAction, setPendingAction] = useState(null)     // {type:'confirm',action,args,desc} | {type:'build',capability} awaiting Yes/No
  const conversationRef = useRef([])   // single source of truth for AI history (never rendered)
  const genRef = useRef(0)             // bumped on /clear to invalidate in-flight turns
  const messagesEndRef = useRef(null)
  const inputRef = useRef(null)
  const audioRef = useRef(null)
  const pendingCodingRef = useRef(false) // true while waiting for the project name after /coding
  const pendingEditingRef = useRef(false) // true while waiting for the video description after /editing
  const MAX_TOOL_DEPTH = 8    // agent-mode safety rail: max 8 tool-call steps per task
  const AGENT_TIMEOUT_MS = 120000  // 2-minute wall clock, then report partial progress
  const turnStartRef = useRef(0)   // set when a turn begins, for the timeout rail
  // Token budget: history + tool blobs are resent on EVERY call (and every
  // tool-loop iteration), so these caps are the main cost dial. FOCUS rule
  // means old turns are context only — 8 turns is plenty.
  const MAX_HISTORY_TURNS = 8
  const TOOL_RESULT_STORE_CAP = 800
  const TOOL_RESULT_SEND_CAP = 4000
  const abortRef = useRef(null)
  const escTimerRef = useRef(null)

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages])

  useEffect(() => {
    inputRef.current?.focus()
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

  // Rotate the visible 4 suggestion pills while the empty state is showing, so
  // it isn't always the same four. Only runs when they're actually on screen.
  useEffect(() => {
    if (messages.length > 1 || isProcessing) return
    const id = setInterval(() => setSuggStart(s => (s + 4) % SUGGESTION_POOL.length), 6500)
    return () => clearInterval(id)
  }, [messages.length, isProcessing])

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
        setIsProcessing(false)
        setToolStatus('')
      } else {
        escTimerRef.current = setTimeout(() => { escTimerRef.current = null }, 500)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  // The bubble renders raw text, and Gemini leaks Markdown despite the
  // plain-text rule — convert what slips through instead of showing * and **.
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

  // Tool outputs (search/scrape/file reads) can run several KB. The model already
  // used the full content to answer this turn — shrink it before persisting so
  // future turns don't keep resending the whole blob to the LLM.
  const trimForStorage = (history) => history.map(msg =>
    msg.role === 'tool' && typeof msg.content === 'string' && msg.content.length > TOOL_RESULT_STORE_CAP
      ? { ...msg, content: msg.content.slice(0, TOOL_RESULT_STORE_CAP) + '... [truncated]' }
      : msg
  )

  // Cap history length, then drop leading orphans: a naive slice can start the
  // window on a tool result whose functionCall pair was cut off, which Gemini
  // rejects with a 400. Always start on a real user message.
  const sliceHistory = (history) => {
    const sliced = history.slice(-MAX_HISTORY_TURNS * 2)
    const firstUser = sliced.findIndex(m => m.role === 'user')
    return firstUser <= 0 ? sliced : sliced.slice(firstUser)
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
      // Make failures unmistakable to the model — otherwise a bare "Access denied"
      // string can read like a success and Atlas confirms work it never did.
      if (json.status === 'error') return `ERROR: ${json.message || json.output || 'action failed'}`
      return json.message || json.output || "Action completed."
    } catch (e) {
      if (e.name === 'AbortError') throw e
      return "Error: Could not connect to Python Bridge."
    }
  }

  // Self-built plugin tools (atlas_tools/) — fetched from the bridge so agent
  // mode can call them like any built-in. Refreshed on mount and via /reload.
  const loadDynamicTools = useCallback(async () => {
    try {
      const res = await fetch(`${BRIDGE_BASE}/api/tools`)
      const json = await res.json()
      setDynamicTools(Array.isArray(json.tools) ? json.tools : [])
    } catch { /* bridge not up yet — ignore, they'll load on next /reload */ }
  }, [])

  useEffect(() => { loadDynamicTools() }, [loadDynamicTools])

  // Destructive tool calls that must get Aadi's Yes/No here on the desktop
  // before they run — mirrors the same rule on the Telegram side. Returns a
  // human description if the call is destructive, else null.
  const destructiveDesc = (name, args) => {
    const a = args || {}
    if (name === 'delete_file') return `delete "${a.path || '?'}" (to Recycle Bin)`
    if (name === 'find_duplicates' && a.delete) return `delete duplicate files under "${a.path || '?'}"`
    if (name === 'manage_processes' && ['kill', 'terminate', 'end'].includes(String(a.operation || '').toLowerCase())) return `kill process "${a.name || a.pid || '?'}"`
    if (name === 'system_control' && ['shutdown', 'restart', 'sleep', 'empty_recycle_bin'].includes(String(a.control || '').toLowerCase())) return `run system power action: ${a.control}`
    if (name === 'run_shell' && /\b(del|erase|rmdir|rd|remove-item|rm|format|diskpart)\b/i.test(String(a.command || ''))) return `run a shell command that deletes/formats: ${a.command}`
    return null
  }

  const shouldUseToolsForText = (text) => {
    const value = (text || "").trim().toLowerCase()
    if (!value) return false
    if (value.length <= 20 && /^(hi|hello|hey|yo|sup|what'?s up|hii+|hello (jarvis|atlas)|hey (jarvis|atlas))$/.test(value)) return false
    if (/^(thanks|thank you|ok|okay|cool|nice|great|good morning|good night)$/.test(value)) return false
    return true
  }

  const callLLM = async (requestBody) => {
    const res = await fetch(LLM_URL, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(requestBody),
      signal: abortRef.current?.signal,
    })
    if (res.ok) return res.json()
    const rawError = await res.text()
    if (res.status === 429) throw new Error("Rate limited. Please wait a moment and try again.")
    let detail = rawError
    try { detail = JSON.parse(rawError).detail || rawError } catch {}
    throw new Error(`Error ${res.status}: ${detail}`)
  }

  const processTurn = async (localHistory, depth = 0, useTools = true, prefsBlock = '') => {
    // Out of tool budget (8 steps) OR out of time (2 min): make one last call
    // *without* tools so the model reports what it accomplished so far, instead
    // of a hardcoded error string.
    const outOfTime = turnStartRef.current && (Date.now() - turnStartRef.current) > AGENT_TIMEOUT_MS
    const outOfBudget = depth >= MAX_TOOL_DEPTH || outOfTime
    if (depth > MAX_TOOL_DEPTH + 1) return { text: "Stopped: too many tool calls.", history: localHistory }

    const todayStr = new Date().toLocaleDateString('en-US', { weekday: 'long', year: 'numeric', month: 'long', day: 'numeric' })
    const modeInstruction = MODE_INSTRUCTIONS[currentMode] || MODE_INSTRUCTIONS.general
    const systemWithDate = `${PERSONALITY}\n\n${SYSTEM_INSTRUCTION.replace('__TODAY__', todayStr)}\n\nACTIVE MODE: ${currentMode.toUpperCase()}\n${modeInstruction}${prefsBlock ? `\n\n${prefsBlock}` : ''}`

    const requestBody = {
      system: systemWithDate,
      messages: localHistory,
      tools: [...openRouterTools, ...dynamicTools],
      use_tools: useTools && !outOfBudget,
      temperature: 0.2,
      max_tokens: useTools ? 1024 : 512
    }
    const data = await callLLM(requestBody)
    const message = data.message
    if (!message) throw new Error("No response from the model.")
    const newHistory = [...localHistory, message]

    const toolCalls = message.tool_calls || []
    if (toolCalls.length > 0) {
      // Feature 4: model wants an ability it lacks — ask permission on desktop.
      // Halt returns the PRE-call history (drops the orphaned tool-call turn so
      // Gemini won't 400 on the next request); pendingAction drives the buttons.
      const buildCall = toolCalls.find(c => c.function?.name === 'request_new_tool')
      if (buildCall) {
        let a = {}; try { a = JSON.parse(buildCall.function?.arguments || '{}') } catch { a = {} }
        const cap = (a.capability || '').trim()
        if (cap) {
          setPendingAction({ type: 'build', capability: cap })
          return { text: `I can't do that yet. Want me to have Claude Code build a tool for it?\n(${cap})`, history: localHistory, halt: true }
        }
      }
      // Any destructive step pauses for a Yes/No confirm on the desktop.
      for (const c of toolCalls) {
        let a = {}; try { a = JSON.parse(c.function?.arguments || '{}') } catch { a = {} }
        const desc = destructiveDesc(c.function?.name, a)
        if (desc) {
          setPendingAction({ type: 'confirm', action: c.function?.name, args: a, desc })
          return { text: `Heads up — that would ${desc}. Want me to go ahead?`, history: localHistory, halt: true }
        }
      }
      for (const call of toolCalls) {
        const name = call.function?.name
        let args = {}
        try { args = JSON.parse(call.function?.arguments || '{}') } catch (e) { args = {} }
        setToolStatus(name)
        let toolResult
        try { toolResult = await callBridge(name, args) }
        catch (e) { toolResult = `Error executing ${name}: ${e.message}` }
        // Cap even the live-turn copy — one oversized result (big scrape, huge
        // file) gets resent on every remaining iteration of the tool loop.
        let content = String(toolResult)
        if (content.length > TOOL_RESULT_SEND_CAP) content = content.slice(0, TOOL_RESULT_SEND_CAP) + '... [truncated]'
        newHistory.push({ role: 'tool', tool_call_id: call.id, name, content })
      }
      setToolStatus('')
      return processTurn(newHistory, depth + 1, true, prefsBlock)
    }

    const textResponse = (message.content || "").trim() || "Done."
    return { text: textResponse, history: newHistory }
  }

  // Aadi answered a pending Yes/No confirm (destructive step, or "build a new
  // tool?"). Runs the action only on approval. This is the desktop side of the
  // channel-aware permission rule.
  const resolvePending = async (approved) => {
    const pending = pendingAction
    setPendingAction(null)
    if (!pending) return
    if (!approved) {
      addMessage('ai', pending.type === 'build' ? "No worries, skipping that." : "Okay, skipped that — nothing changed.")
      return
    }
    setIsProcessing(true)
    try {
      if (pending.type === 'build') {
        addMessage('ai', "On it — hiring Claude Code to build that. Give me a minute or two...")
        const r = await callBridge('build_tool', { capability: pending.capability })
        await callBridge('reload_tools', {})
        await loadDynamicTools()
        addMessage('ai', String(r))
      } else {
        addMessage('ai', "Okay, doing it now.")
        const r = await callBridge(pending.action, pending.args)
        addMessage('ai', String(r))
      }
    } catch (e) {
      addMessage('ai', "Error: " + e.message)
    } finally {
      setIsProcessing(false)
    }
  }

  const handleSend = async (overrideText) => {
    const text = (overrideText ?? input).trim()
    if (!text || isProcessing) return
    setInput('')
    if (inputRef.current) inputRef.current.style.height = 'auto'

    // A confirm/build question is open — interpret a typed yes/no as the answer.
    // Anything else clears the prompt and is handled as a fresh request.
    if (pendingAction) {
      if (/^(y|ya|yea|yeah|yep|yes|sure|ok|okay|do it|go|go ahead|confirm|yup|build it)\b/i.test(text)) {
        addMessage('user', text); resolvePending(true); return
      }
      if (/^(n|no|nope|nah|don'?t|cancel|stop|skip|forget it|nevermind|never ?mind|leave it)\b/i.test(text)) {
        addMessage('user', text); resolvePending(false); return
      }
      setPendingAction(null)
    }

    // Any slash command cancels a pending /coding or /editing prompt — it
    // must not swallow the next message as a project name or video query.
    if (text.startsWith('/')) {
      if (pendingCodingRef.current) pendingCodingRef.current = false
      if (pendingEditingRef.current) pendingEditingRef.current = false
    }

    if (text === '/clear') {
      genRef.current++
      abortRef.current?.abort()
      abortRef.current = null
      pendingCodingRef.current = false
      pendingEditingRef.current = false
      conversationRef.current = []
      setMessages([{ role: 'ai', text: 'Your personal agent is operational. How can I help?' }])
      setIsProcessing(false)
      setToolStatus('')
      return
    }

    if (text === '/light') {
      setTheme('light')
      return
    }

    if (text === '/dark') {
      setTheme('dark')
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
      await loadDynamicTools()
      addMessage('ai', String(r))
      return
    }

    if (text === '/coding') {
      addMessage('user', text)
      addMessage('ai', 'Which project do you want to code in?')
      pendingCodingRef.current = true
      return
    }

    if (pendingCodingRef.current) {
      pendingCodingRef.current = false
      addMessage('user', text)
      // Backing out ("nevermind", "cancel", ...) must not create a project
      // folder named after the refusal.
      const isCancel = /^(nevermind|never ?mind|nvm|cancel|cancel that|no|nope|nah|no thanks|forget it|forget about it|stop|exit|quit|nothing|none|actually no|don'?t|leave it)[.! ]*$/i.test(text)
      if (isCancel) {
        addMessage('ai', 'Okay, no coding session.')
        return
      }
      callBridge('open_coding_session', { project: text }).then(result => addMessage('ai', result))
      return
    }

    if (text === '/editing') {
      addMessage('user', text)
      addMessage('ai', 'What video do you want to download?')
      pendingEditingRef.current = true
      return
    }

    if (pendingEditingRef.current) {
      pendingEditingRef.current = false
      addMessage('user', text)
      // Same backing-out guard as /coding — don't search YouTube for "nevermind".
      const isCancel = /^(nevermind|never ?mind|nvm|cancel|cancel that|no|nope|nah|no thanks|forget it|forget about it|stop|exit|quit|nothing|none|actually no|don'?t|leave it)[.! ]*$/i.test(text)
      if (isCancel) {
        addMessage('ai', 'Okay, no download.')
        return
      }
      addMessage('ai', 'On it — searching and downloading, give me a moment...')
      callBridge('download_clip', { query: text }).then(result => addMessage('ai', result))
      return
    }

    addMessage('user', text)
    setIsProcessing(true)
    const gen = genRef.current
    turnStartRef.current = Date.now()   // start the 2-minute agent-mode clock
    const rawHistory = [...conversationRef.current, { role: 'user', content: text }]
    const updatedHistory = sliceHistory(rawHistory)
    abortRef.current = new AbortController()
    try {
      // Pull saved preferences once per turn and fold them into the system prompt
      // so learned overrides ("open the app, not the website") take effect.
      let prefsBlock = ''
      try {
        const p = await callBridge('get_preferences', {})
        if (typeof p === 'string' && p.startsWith('SAVED USER PREFERENCES')) prefsBlock = p
      } catch (e) { if (e.name === 'AbortError') throw e }
      const result = await processTurn(updatedHistory, 0, shouldUseToolsForText(text), prefsBlock)
      // Discard the result entirely if a /clear happened while we were waiting.
      if (genRef.current !== gen) return
      conversationRef.current = sliceHistory(trimForStorage(result.history))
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

  // Header toggles — expose theme + whether Atlas speaks replies (TTS output).
  const toggleTheme = () => setTheme(t => (t === 'dark' ? 'light' : 'dark'))
  const toggleVoice = () => { if (voiceEnabled) stopSpeaking(); setVoiceEnabled(v => !v) }

  const showSuggestions = messages.length <= 1 && !isProcessing
  const visibleSuggestions = Array.from({ length: 4 }, (_, i) => suggPool[(suggStart + i) % suggPool.length])

  const autoResize = (e) => {
    e.target.style.height = 'auto'
    e.target.style.height = Math.min(e.target.scrollHeight, 96) + 'px'
  }


  return (
    <div className="app-shell">
      <div className="bg-layer">
        <Grainient
          color1={theme === 'light' ? '#ffffff' : '#000000'}
          color2="#3B82F6"
          color3={theme === 'light' ? '#06B6D4' : '#A855F7'}
          timeSpeed={0.25} colorBalance={0} warpStrength={1}
          warpFrequency={5} warpSpeed={2} warpAmplitude={50}
          blendAngle={0} blendSoftness={0.05} rotationAmount={500}
          noiseScale={2} grainAmount={0.1} grainScale={2}
          grainAnimated={false} contrast={1.5} gamma={1}
          saturation={1} centerX={0} centerY={-0.02} zoom={0.9}
        />
      </div>

      <div className="ui-layer" data-theme={theme}>
        <header id="app-header">
          <div className="brand">
            <img className="brand-mark" src={atlasLogo} alt="Atlas" />
            <span className="brand-name">ATLAS</span>
          </div>
          <div className="header-controls">
            <button
              className={`ctl-btn ${voiceEnabled ? 'active' : ''}`}
              onClick={toggleVoice}
              title={voiceEnabled ? 'Spoken replies on' : 'Spoken replies off'}
              aria-label={voiceEnabled ? 'Turn spoken replies off' : 'Turn spoken replies on'}
              aria-pressed={voiceEnabled}
            >{voiceEnabled ? ICONS.volume : ICONS.volumeOff}</button>
            <button
              className="ctl-btn"
              onClick={toggleTheme}
              title={theme === 'dark' ? 'Switch to light' : 'Switch to dark'}
              aria-label={theme === 'dark' ? 'Switch to light theme' : 'Switch to dark theme'}
            >{theme === 'dark' ? ICONS.moon : ICONS.sun}</button>
          </div>
          <div className="wx-widget" title={weather && !weather.error ? `${weather.label} in Lancaster, PA` : 'Lancaster, PA weather'}>
            <div className="wx-icon">{weather && !weather.error ? WX[weather.icon] : WX.cloudy}</div>
            <div className="wx-temp">{weather && !weather.error ? `${weather.tempF}°F` : '—°'}</div>
          </div>
        </header>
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
                <div className="suggestions">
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
                  <button className="suggestion-chip" onClick={() => resolvePending(true)}>
                    <span>{pendingAction.type === 'build' ? 'Yes, build it' : 'Yes, go ahead'}</span>
                  </button>
                  <button className="suggestion-chip" onClick={() => resolvePending(false)}>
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

          {/* Right: Robot — oversized stage that overflows so it's never clipped */}
          <div id="robot-column">
            <div className="robot-stage">
              <SplineScene
                scene="https://prod.spline.design/kZDDjO5HuC9GJUM2/scene.splinecode"
                style={{ width: '100%', height: '100%' }}
              />
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}

export default App
