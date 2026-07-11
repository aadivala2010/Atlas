import { useState, useRef, useEffect, useCallback } from 'react'
import Grainient from './components/Grainient/Grainient'
import { SplineScene } from './components/ui/splite'
import { PERSONALITY } from './personality'
import './App.css'

// 127.0.0.1, not localhost: localhost resolves to ::1 first on this machine and
// stalls ~2s per request before falling back to IPv4 — every bridge call paid it.
const BRIDGE_BASE = import.meta.env.VITE_BRIDGE_URL || 'http://127.0.0.1:5000'
const BRIDGE_URL = `${BRIDGE_BASE}/api/execute`
const LLM_URL = `${BRIDGE_BASE}/api/llm`

const MODE_INSTRUCTIONS = {
  general: "Be concise and helpful.",
  study: "Explain clearly with steps.",
  coding: "Be precise and technical.",
  research: "Be careful and evidence-based.",
  admin: "Be organized and efficient.",
}

const SYSTEM_INSTRUCTION = `You are ATLAS, a desktop assistant for Aadi. You control the computer.

Aadi's email address is aadivala2010@gmail.com — that is the account send_email sends from and read_emails reads. Never guess or invent an email address.

/f <name> = open folder/file | /app <name> = app | /web <url> = website

RULES: Do it (don't ask). Confirm success. No C:\\Windows/System32/Program Files. Plain text ONLY — never Markdown: no *, **, #, backticks or bullet syntax; write plain sentences, use "- " for lists. Today: __TODAY__

EMAIL: send_email needs a real subject AND body from Aadi. If he asks you to email someone without giving both, do NOT call send_email and do NOT invent content — ask him for the subject and body first, then send exactly that.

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
  fn("send_email", "Send email", { to: { type: "string" }, subject: { type: "string" }, body: { type: "string" } }, ["to", "subject", "body"]),
  fn("read_emails", "Read emails"),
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
]

function App() {
  const [messages, setMessages] = useState([
    { role: 'ai', text: 'Your personal agent is operational. How can I help?' }
  ])
  const [input, setInput] = useState('')
  const [isProcessing, setIsProcessing] = useState(false)
  const [toolStatus, setToolStatus] = useState('')
  const [currentMode, setCurrentMode] = useState('general')
  const [theme, setTheme] = useState('dark')
  const [voiceEnabled, setVoiceEnabled] = useState(false)
  const [vtsEnabled, setVtsEnabled] = useState(false) // wake-word ("hey atlas") mic listening; off by default, same as TTS
  const [micListening, setMicListening] = useState(false)
  const conversationRef = useRef([])   // single source of truth for AI history (never rendered)
  const genRef = useRef(0)             // bumped on /clear to invalidate in-flight turns
  const messagesEndRef = useRef(null)
  const inputRef = useRef(null)
  const audioRef = useRef(null)
  const handleSendRef = useRef(null)   // always points at the latest handleSend closure, for the mic pipeline effect below
  const pendingCodingRef = useRef(false) // true while waiting for the project name after /coding
  const MAX_TOOL_DEPTH = 12  // room for see-act-VERIFY cycles (~5 verified steps)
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
    // Out of tool budget: make one last call *without* tools so the model reports
    // what it accomplished so far, instead of a hardcoded error string.
    const outOfBudget = depth >= MAX_TOOL_DEPTH
    if (depth > MAX_TOOL_DEPTH + 1) return { text: "Stopped: too many tool calls.", history: localHistory }

    const todayStr = new Date().toLocaleDateString('en-US', { weekday: 'long', year: 'numeric', month: 'long', day: 'numeric' })
    const modeInstruction = MODE_INSTRUCTIONS[currentMode] || MODE_INSTRUCTIONS.general
    const systemWithDate = `${PERSONALITY}\n\n${SYSTEM_INSTRUCTION.replace('__TODAY__', todayStr)}\n\nACTIVE MODE: ${currentMode.toUpperCase()}\n${modeInstruction}${prefsBlock ? `\n\n${prefsBlock}` : ''}`

    const requestBody = {
      system: systemWithDate,
      messages: localHistory,
      tools: openRouterTools,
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

  const handleSend = async (overrideText) => {
    const text = (overrideText ?? input).trim()
    if (!text || isProcessing) return
    setInput('')
    if (inputRef.current) inputRef.current.style.height = 'auto'

    // Any slash command cancels a pending /coding project-name prompt — it
    // must not swallow the next message as a project name.
    if (pendingCodingRef.current && text.startsWith('/')) pendingCodingRef.current = false

    if (text === '/clear') {
      genRef.current++
      abortRef.current?.abort()
      abortRef.current = null
      pendingCodingRef.current = false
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

    if (text === '/onvts') {
      setVtsEnabled(true)
      return
    }

    if (text === '/mutevts') {
      setVtsEnabled(false)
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

    addMessage('user', text)
    setIsProcessing(true)
    const gen = genRef.current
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
      addMessage('ai', result.text)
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

  const autoResize = (e) => {
    e.target.style.height = 'auto'
    e.target.style.height = Math.min(e.target.scrollHeight, 96) + 'px'
  }

  useEffect(() => { handleSendRef.current = handleSend })

  // Wake-word ("hey atlas") voice input. Off by default — /onvts opens the mic
  // and starts listening, /mutevts tears it down. While on, a volume-based VAD
  // decides when speech starts/stops. Every utterance gets recorded and
  // transcribed once 2s of silence follows it — if it contains "hey atlas"
  // (or Atlas was mid-reply, i.e. a barge-in interrupt) the text after the wake
  // phrase is dropped into the input box and sent automatically.
  useEffect(() => {
    if (!vtsEnabled) return
    let stream, audioCtx, analyser, dataArr, recorder
    let chunks = []
    let pollTimer, silenceTimer
    let speaking = false, speechFrames = 0, bargeIn = false, stopped = false
    let noiseFloor = 0.01, recordingStartedAt = 0

    const NOISE_ALPHA = 0.05         // how fast the floor adapts to ambient noise while quiet
    const MARGIN = 0.015             // how far above the floor counts as "someone's talking"
    const SPEECH_FRAMES_TO_START = 2 // ~200ms of loud audio confirms speech onset
    const POLL_MS = 100
    const SILENCE_MS = 2000          // 2s of continuous silence ends the utterance
    const MAX_RECORDING_MS = 12000   // safety valve: force-end if silence is never detected

    const rmsOf = () => {
      analyser.getByteTimeDomainData(dataArr)
      let sumSquares = 0
      for (let i = 0; i < dataArr.length; i++) {
        const v = (dataArr[i] - 128) / 128
        sumSquares += v * v
      }
      return Math.sqrt(sumSquares / dataArr.length)
    }

    // Sample ambient noise for ~800ms before engaging speech detection, so a
    // noisy room (fan, hum) doesn't get misread as continuous speech forever.
    const calibrate = async () => {
      const samples = []
      for (let i = 0; i < 8; i++) {
        samples.push(rmsOf())
        await new Promise(r => setTimeout(r, 100))
      }
      noiseFloor = samples.reduce((a, b) => a + b, 0) / samples.length
    }

    const startRecording = () => {
      chunks = []
      try {
        const mimeType = window.MediaRecorder?.isTypeSupported?.('audio/webm;codecs=opus') ? 'audio/webm;codecs=opus' : ''
        recorder = mimeType ? new MediaRecorder(stream, { mimeType }) : new MediaRecorder(stream)
        recorder.ondataavailable = (e) => { if (e.data.size > 0) chunks.push(e.data) }
        recorder.onerror = (e) => console.error('[voice] MediaRecorder error:', e.error?.message || e)
        recorder.start()
      } catch (e) {
        console.error('[voice] failed to start recording:', e.message)
        recorder = null
      }
    }

    const finishRecording = () => new Promise((resolve) => {
      if (!recorder) { resolve(null); return }
      const rec = recorder
      recorder = null
      rec.onstop = () => resolve(new Blob(chunks, { type: 'audio/webm' }))
      rec.stop()
    })

    const onSpeechStart = () => {
      if (audioRef.current && !audioRef.current.paused) {
        stopSpeaking()
        bargeIn = true
      }
      startRecording()
    }

    const onSpeechEnd = async () => {
      const wasBargeIn = bargeIn
      bargeIn = false
      // Keep showing "Listening..." through transcription instead of snapping back
      // to the idle placeholder — that revert-then-repopulate is what read as a
      // stall. It only clears once we know whether there's anything to send.
      const blob = await finishRecording()
      if (!blob || blob.size < 3000 || stopped) { setMicListening(false); console.log('[voice] clip too short, discarded', blob?.size); return }
      let text = ''
      try {
        const res = await fetch(`${BRIDGE_BASE}/api/stt`, { method: 'POST', body: blob })
        if (res.ok) text = ((await res.json()).text || '').trim()
        else console.error('[voice] STT HTTP', res.status)
      } catch (e) { console.error('[voice] STT failed:', e.message) }
      console.log('[voice] heard:', JSON.stringify(text), wasBargeIn ? '(barge-in)' : '')
      if (!text || stopped) { setMicListening(false); return }
      // Match on "atlas" alone, not the full "hey atlas" — whisper drops/garbles
      // the "hey" often enough on real mic audio that requiring it hurt recall.
      const wakeIdx = text.toLowerCase().indexOf('atlas')
      const command = wasBargeIn ? text : (wakeIdx !== -1 ? text.slice(wakeIdx + 'atlas'.length).replace(/^[,.\s]+/, '') : '')
      if (!command) { setMicListening(false); return }
      setMicListening(false)
      setInput(command)
      // Pass the command in directly rather than relying on handleSend reading
      // input state — the state update above and this call aren't guaranteed to
      // be ordered, so handleSend could otherwise read stale (pre-update) input.
      handleSendRef.current?.(command)
    }

    let lastLoud = null
    const poll = () => {
      if (stopped) return
      try {
        const rms = rmsOf()
        const loud = rms > noiseFloor + MARGIN
        if (loud !== lastLoud) {
          console.log('[voice]', loud ? 'speech onset' : 'quiet', 'rms=' + rms.toFixed(4), 'floor=' + noiseFloor.toFixed(4))
          lastLoud = loud
        }
        if (!loud && !speaking) noiseFloor = noiseFloor * (1 - NOISE_ALPHA) + rms * NOISE_ALPHA

        if (loud) {
          speechFrames++
          // Only a sustained loud stretch cancels the pending silence timer — a
          // single-frame noise blip shouldn't reset the 2s countdown to zero.
          if (speechFrames >= SPEECH_FRAMES_TO_START && silenceTimer) { clearTimeout(silenceTimer); silenceTimer = null }
          if (!speaking && speechFrames >= SPEECH_FRAMES_TO_START) {
            speaking = true
            recordingStartedAt = Date.now()
            setMicListening(true)
            onSpeechStart()
          }
        } else {
          speechFrames = 0
          if (speaking && !silenceTimer) {
            silenceTimer = setTimeout(() => { speaking = false; silenceTimer = null; onSpeechEnd() }, SILENCE_MS)
          }
        }

        // Safety valve: if the noise floor is misjudged and silence never reads as
        // silence, don't get stuck listening forever — force the utterance through.
        if (speaking && Date.now() - recordingStartedAt > MAX_RECORDING_MS) {
          if (silenceTimer) { clearTimeout(silenceTimer); silenceTimer = null }
          speaking = false
          onSpeechEnd()
        }
      } catch (e) {
        console.error('[voice] poll error:', e.message)
      }
      pollTimer = setTimeout(poll, POLL_MS)
    }

    const init = async () => {
      console.log('[voice] requesting mic access...')
      try {
        stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } })
      } catch (e) { console.error('[voice] mic permission denied:', e.message); return }
      console.log('[voice] mic access granted')
      audioCtx = new (window.AudioContext || window.webkitAudioContext)()
      if (audioCtx.state === 'suspended') await audioCtx.resume()
      const source = audioCtx.createMediaStreamSource(stream)
      analyser = audioCtx.createAnalyser()
      analyser.fftSize = 1024
      dataArr = new Uint8Array(analyser.fftSize)
      source.connect(analyser)
      await calibrate()
      console.log('[voice] mic ready, audioCtx state:', audioCtx.state, 'noise floor:', noiseFloor.toFixed(4))
      poll()
    }
    init()

    return () => {
      stopped = true
      clearTimeout(pollTimer)
      clearTimeout(silenceTimer)
      if (recorder && recorder.state !== 'inactive') recorder.stop()
      stream?.getTracks().forEach(t => t.stop())
      audioCtx?.close()
      setMicListening(false)
    }
  }, [vtsEnabled])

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
              <div ref={messagesEndRef} />
            </div>
            <div id="input-dock">
              <div id="input-bar">
                <textarea
                  id="user-input"
                  rows="1"
                  placeholder={micListening ? "🎤 Listening..." : "Ask me anything or run a command..."}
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
