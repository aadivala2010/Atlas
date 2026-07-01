import { useState, useRef, useEffect, useCallback } from 'react'
import Grainient from './components/Grainient/Grainient'
import { SplineScene } from './components/ui/splite'
import './App.css'

const BRIDGE_BASE = import.meta.env.VITE_BRIDGE_URL || 'http://localhost:5000'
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

/f <name> = open folder/file | /app <name> = app | /web <url> = website

RULES: Do it (don't ask). Confirm success. No C:\\Windows/System32/Program Files. Plain text. Today: __TODAY__

Tools: create_folder, open_folder, search_files, read_file, edit_file, manage_file, move_rename, delete_file, list_directory, open_app, open_web, control_mouse, control_keyboard, manage_windows, manage_processes, system_info, media_control, notification, ocr_screen, browser_control, search_web, scrape_url, run_shell, system_control, clipboard_ops, send_email, read_emails, get_active_window, archive_ops, organize_folder, print_file, notes_ops, reminder_ops, find_duplicates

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
  fn("control_mouse", "Mouse", { operation: { type: "string" }, x: { type: "number" }, y: { type: "number" }, button: { type: "string" }, clicks: { type: "integer" }, amount: { type: "integer" }, origin_x: { type: "number" }, origin_y: { type: "number" } }, ["operation"]),
  fn("control_keyboard", "Keyboard", { operation: { type: "string" }, text: { type: "string" }, keys: { type: "array", items: { type: "string" } } }, ["operation"]),
  fn("manage_windows", "Windows", { operation: { type: "string" }, title: { type: "string" }, x: { type: "integer" }, y: { type: "integer" }, width: { type: "integer" }, height: { type: "integer" } }, ["operation"]),
  fn("manage_processes", "Processes", { operation: { type: "string" }, name: { type: "string" }, pid: { type: "integer" } }, ["operation"]),
  fn("system_info", "System info", { type: { type: "string" } }),
  fn("media_control", "Media", { command: { type: "string" } }, ["command"]),
  fn("notification", "Notify", { title: { type: "string" }, message: { type: "string" }, duration: { type: "integer" } }, ["title", "message"]),
  fn("ocr_screen", "OCR", { x: { type: "integer" }, y: { type: "integer" }, width: { type: "integer" }, height: { type: "integer" } }),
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
  const conversationRef = useRef([])   // single source of truth for AI history (never rendered)
  const genRef = useRef(0)             // bumped on /clear to invalidate in-flight turns
  const messagesEndRef = useRef(null)
  const inputRef = useRef(null)
  const MAX_TOOL_DEPTH = 6
  const MAX_HISTORY_TURNS = 20
  const TOOL_RESULT_STORE_CAP = 1500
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

  const addMessage = useCallback((role, text) => {
    setMessages(prev => [...prev, { role, text }])
  }, [])

  // Tool outputs (search/scrape/file reads) can run several KB. The model already
  // used the full content to answer this turn — shrink it before persisting so
  // future turns don't keep resending the whole blob to the LLM.
  const trimForStorage = (history) => history.map(msg =>
    msg.role === 'tool' && typeof msg.content === 'string' && msg.content.length > TOOL_RESULT_STORE_CAP
      ? { ...msg, content: msg.content.slice(0, TOOL_RESULT_STORE_CAP) + '... [truncated]' }
      : msg
  )

  const callBridge = async (action, data) => {
    try {
      const res = await fetch(BRIDGE_URL, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action, data }),
        signal: abortRef.current?.signal,
      })
      const json = await res.json()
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

  const processTurn = async (localHistory, depth = 0, useTools = true) => {
    if (depth >= MAX_TOOL_DEPTH) return { text: "Reached maximum tool call depth.", history: localHistory }

    const todayStr = new Date().toLocaleDateString('en-US', { weekday: 'long', year: 'numeric', month: 'long', day: 'numeric' })
    const modeInstruction = MODE_INSTRUCTIONS[currentMode] || MODE_INSTRUCTIONS.general
    const systemWithDate = `${SYSTEM_INSTRUCTION.replace('__TODAY__', todayStr)}\n\nACTIVE MODE: ${currentMode.toUpperCase()}\n${modeInstruction}`

    const requestBody = {
      system: systemWithDate,
      messages: localHistory,
      tools: openRouterTools,
      use_tools: useTools,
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
        newHistory.push({ role: 'tool', tool_call_id: call.id, name, content: String(toolResult) })
      }
      setToolStatus('')
      return processTurn(newHistory, depth + 1, true)
    }

    const textResponse = (message.content || "").trim() || "Done."
    return { text: textResponse, history: newHistory }
  }

  const handleSend = async () => {
    const text = input.trim()
    if (!text || isProcessing) return
    setInput('')

    if (text === '/clear') {
      genRef.current++
      abortRef.current?.abort()
      abortRef.current = null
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

    addMessage('user', text)
    setIsProcessing(true)
    const gen = genRef.current
    const rawHistory = [...conversationRef.current, { role: 'user', content: text }]
    const updatedHistory = rawHistory.slice(-MAX_HISTORY_TURNS * 2)
    abortRef.current = new AbortController()
    try {
      const result = await processTurn(updatedHistory, 0, shouldUseToolsForText(text))
      // Discard the result entirely if a /clear happened while we were waiting.
      if (genRef.current !== gen) return
      conversationRef.current = trimForStorage(result.history).slice(-MAX_HISTORY_TURNS * 2)
      addMessage('ai', result.text)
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
                  <div className="msg-bubble">{msg.text}</div>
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
                  placeholder="Ask me anything or run a command..."
                  value={input}
                  onChange={(e) => { setInput(e.target.value); autoResize(e) }}
                  onKeyDown={handleKey}
                  ref={inputRef}
                />
                <button id="send-btn" onClick={handleSend} disabled={isProcessing || !input.trim()}>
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
