import { useState, useRef, useEffect, useCallback } from 'react'
import Grainient from './components/Grainient/Grainient'
import { SplineScene } from './components/ui/splite'
import './App.css'

const OPENROUTER_API_KEY = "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"
const OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
const MODEL = "poolside/laguna-m.1:free"
const BRIDGE_URL = "http://localhost:5000/api/execute"

const MODE_INSTRUCTIONS = {
  general: "GENERAL MODE: Be balanced, concise, and broadly helpful.",
  study: "STUDY MODE: Explain clearly, use simple steps, quiz when useful.",
  coding: "CODING MODE: Be precise, technical, and implementation-oriented.",
  research: "RESEARCH MODE: Be careful, structured, and evidence-seeking.",
  admin: "ADMIN MODE: Be organized, efficient, and action-oriented.",
}

const SYSTEM_INSTRUCTION = `You are ATLAS, a high-agency desktop assistant for Aadi. You have FULL control over the computer. Act like a human sitting at the keyboard.

PREFIX COMMAND SYSTEM:
  /f <n>   → Open a LOCAL folder/file. Call open_folder.
  /app <n> → Open an APPLICATION. Call open_app.
  /web <n>  → Open a WEBSITE. Parse intent, construct URL, call open_web.

CORE RULES:
1. ACTION OVER PERMISSION: Never ask "Would you like me to...". Just do it.
2. NO EMPTY RESPONSES: Always confirm what happened.
3. SAFETY: Never write to or delete files in C:\\Windows, C:\\Program Files, or System32.
4. TTS COMPATIBILITY: No asterisks, slashes, dashes, brackets. Use only commas, periods, question marks.
5. API ERROR 503 - tell user to try again.
6. NEVER LIE - if you cannot do something, admit failure.

RESPONSE STYLE: Concise, direct, conversational. Plain text only.
Today's date is: __TODAY__

FILE SYSTEM TOOLS:
- open_folder, search_files, read_file, edit_file, manage_file, move_rename, delete_file, list_directory

OPEN TOOLS:
- open_app, open_web

MOUSE & KEYBOARD CONTROL:
- control_mouse { operation, x, y, button, clicks } - Move, click, double_click, right_click, drag, scroll, position, pixel_color
- control_keyboard { operation, text, keys } - Type, hotkey, press, key_down, key_up

WINDOW MANAGEMENT:
- manage_windows { operation, title, x, y, width, height } - list_all, focus, minimize, maximize, restore, close, resize, move, get_info

PROCESS MANAGEMENT:
- manage_processes { operation, name, pid } - list, find, kill, kill_pid

SYSTEM MONITORING:
- system_info { type } - all, cpu, memory, disk, battery, network, uptime, os

MEDIA & NOTIFICATIONS:
- media_control { command } - play_pause, next, prev, stop, volume_up, volume_down
- notification { title, message, duration } - Windows toast notification

SCREEN READING:
- ocr_screen { x, y, width, height } - Read text from screen region

OTHER TOOLS: search_web, scrape_url, run_shell, system_control, get_active_window, clipboard_ops, send_email, read_emails`

const fn = (name, description, properties = {}, required = []) => ({
  type: "function",
  function: { name, description, parameters: { type: "object", properties, required } }
})

const openRouterTools = [
  fn("open_folder", "Open a local folder or file by name.", { name: { type: "string" } }, ["name"]),
  fn("open_app", "Open an installed Windows application.", { app: { type: "string" } }, ["app"]),
  fn("open_web", "Open a URL in the default browser.", { url: { type: "string" } }, ["url"]),
  fn("search_files", "Search for files by name pattern.", { pattern: { type: "string" }, root: { type: "string" } }),
  fn("read_file", "Read the contents of a file.", { path: { type: "string" } }, ["path"]),
  fn("edit_file", "Surgically edit a file.", { path: { type: "string" }, find: { type: "string" }, replace: { type: "string" }, append: { type: "string" } }, ["path"]),
  fn("manage_file", "Create or overwrite a file.", { path: { type: "string" }, content: { type: "string" } }, ["path", "content"]),
  fn("move_rename", "Move, copy, or rename.", { source: { type: "string" }, destination: { type: "string" }, operation: { type: "string" } }, ["source", "destination"]),
  fn("delete_file", "Safely delete a file.", { path: { type: "string" } }, ["path"]),
  fn("list_directory", "List folder contents.", { path: { type: "string" } }),
  fn("search_web", "Search the web for real-time information.", { query: { type: "string" } }, ["query"]),
  fn("scrape_url", "Fetch and read full text of a URL.", { url: { type: "string" } }, ["url"]),
  fn("run_shell", "Execute a shell command.", { command: { type: "string" } }, ["command"]),
  fn("system_control", "Screenshot or volume control.", { control: { type: "string" } }, ["control"]),
  fn("get_active_window", "Get focused window title."),
  fn("clipboard_ops", "Read or write clipboard.", { operation: { type: "string" }, text: { type: "string" } }, ["operation"]),
  fn("send_email", "Send email via Gmail.", { to: { type: "string" }, subject: { type: "string" }, body: { type: "string" } }, ["to", "subject", "body"]),
  fn("read_emails", "Read latest 5 emails."),
  fn("control_mouse", "Full mouse control: move, click, double_click, right_click, drag, scroll, get position, get pixel color.", { operation: { type: "string" }, x: { type: "number" }, y: { type: "number" }, button: { type: "string" }, clicks: { type: "integer" }, amount: { type: "integer" }, origin_x: { type: "number" }, origin_y: { type: "number" } }, ["operation"]),
  fn("control_keyboard", "Full keyboard control: type text, press hotkeys (list), press single key. Common keys: ctrl, alt, shift, tab, enter, escape, up, down, left, right, backspace, delete, f1-f12, volumeup, playpause.", { operation: { type: "string" }, text: { type: "string" }, keys: { type: "array", items: { type: "string" } } }, ["operation"]),
  fn("manage_windows", "List, focus, minimize, maximize, restore, close, resize, move, or get info on windows by title.", { operation: { type: "string" }, title: { type: "string" }, x: { type: "integer" }, y: { type: "integer" }, width: { type: "integer" }, height: { type: "integer" } }, ["operation"]),
  fn("manage_processes", "List top processes, find by name, kill by name or PID.", { operation: { type: "string" }, name: { type: "string" }, pid: { type: "integer" } }, ["operation"]),
  fn("system_info", "Get system information: all, cpu, memory, disk, battery, network, uptime, os.", { type: { type: "string" } }),
  fn("media_control", "Control media playback: play_pause, next, prev, stop, volume_up, volume_down.", { command: { type: "string" } }, ["command"]),
  fn("notification", "Send a Windows toast notification.", { title: { type: "string" }, message: { type: "string" }, duration: { type: "integer" } }, ["title", "message"]),
  fn("ocr_screen", "Read text from screen via OCR. Optionally specify region.", { x: { type: "integer" }, y: { type: "integer" }, width: { type: "integer" }, height: { type: "integer" } }),
]

function App() {
  const [messages, setMessages] = useState([
    { role: 'ai', text: 'Your personal agent is operational. How can I help?' }
  ])
  const [input, setInput] = useState('')
  const [isProcessing, setIsProcessing] = useState(false)
  const [currentMode, setCurrentMode] = useState('general')
  const [conversationHistory, setConversationHistory] = useState([])
  const messagesEndRef = useRef(null)
  const inputRef = useRef(null)
  const MAX_TOOL_DEPTH = 6
  const RETRYABLE_STATUS_CODES = new Set([429, 500, 503])

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages])

  const addMessage = useCallback((role, text) => {
    setMessages(prev => [...prev, { role, text }])
  }, [])

  const callBridge = async (action, data) => {
    try {
      const res = await fetch(BRIDGE_URL, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action, data })
      })
      const json = await res.json()
      return json.message || json.output || "Action completed."
    } catch (e) {
      return "Error: Could not connect to Python Bridge."
    }
  }

  const shouldUseToolsForText = (text) => {
    const value = (text || "").trim().toLowerCase()
    if (!value) return false
    if (value.length <= 20 && /^(hi|hello|hey|yo|sup|what'?s up|hii+|hello jarvis|hey jarvis)$/.test(value)) return false
    if (/^(thanks|thank you|ok|okay|cool|nice|great|good morning|good night)$/.test(value)) return false
    return /(^\/f\b|^\/app\b|^\/web\b|^(open|launch|start|go to)\b|^(search|find|read|write|edit|delete|rename|move|copy|email|mail|clipboard|screenshot|volume|mute)\b|^(what is|who is|when is|tell me about|latest|current|today'?s|news|price|stock|score|weather)\b)/.test(value)
  }

  const callOpenRouter = async (requestBody, attempt = 0) => {
    const res = await fetch(OPENROUTER_URL, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'Authorization': `Bearer ${OPENROUTER_API_KEY}`,
        'X-Title': 'Atlas'
      },
      body: JSON.stringify(requestBody)
    })
    if (res.ok) return res.json()
    const rawError = await res.text()
    if (RETRYABLE_STATUS_CODES.has(res.status) && attempt < 1) {
      const retryAfter = Number(res.headers.get('retry-after'))
      const delayMs = Number.isFinite(retryAfter) && retryAfter > 0 ? retryAfter * 1000 : 1800
      await new Promise(resolve => setTimeout(resolve, delayMs))
      return callOpenRouter(requestBody, attempt + 1)
    }
    if (res.status === 429) throw new Error("This model is rate limiting right now. Please wait a bit and try again.")
    if (res.status === 503) throw new Error("The model is temporarily overloaded. Please try again in a moment.")
    throw new Error(`API Error ${res.status}: ${rawError}`)
  }

  const processTurn = async (localHistory, depth = 0, useTools = true) => {
    if (depth >= MAX_TOOL_DEPTH) return { text: "Reached maximum tool call depth.", history: localHistory }

    const todayStr = new Date().toLocaleDateString('en-US', { weekday: 'long', year: 'numeric', month: 'long', day: 'numeric' })
    const modeInstruction = MODE_INSTRUCTIONS[currentMode] || MODE_INSTRUCTIONS.general
    const systemWithDate = `${SYSTEM_INSTRUCTION.replace('__TODAY__', todayStr)}\n\nACTIVE MODE: ${currentMode.toUpperCase()}\n${modeInstruction}`

    const requestBody = {
      model: MODEL,
      messages: [{ role: 'system', content: systemWithDate }, ...localHistory],
      temperature: 0.2,
      max_tokens: useTools ? 1024 : 512
    }
    if (useTools) {
      requestBody.tools = openRouterTools
      requestBody.tool_choice = "auto"
    }
    const data = await callOpenRouter(requestBody)
    const message = data.choices?.[0]?.message
    if (!message) throw new Error("No response from the model.")
    const newHistory = [...localHistory, message]

    const toolCalls = message.tool_calls || []
    if (toolCalls.length > 0) {
      for (const call of toolCalls) {
        const name = call.function?.name
        let args = {}
        try { args = JSON.parse(call.function?.arguments || '{}') } catch (e) { args = {} }
        let toolResult
        try { toolResult = await callBridge(name, args) }
        catch (e) { toolResult = `Error executing ${name}: ${e.message}` }
        newHistory.push({ role: 'tool', tool_call_id: call.id, content: String(toolResult) })
      }
      return processTurn(newHistory, depth + 1, true)
    }

    const textResponse = (message.content || "").trim() || "Done."
    return { text: textResponse, history: newHistory }
  }

  const handleSend = async () => {
    const text = input.trim()
    if (!text || isProcessing) return
    setInput('')
    addMessage('user', text)
    setIsProcessing(true)
    const updatedHistory = [...conversationHistory, { role: 'user', content: text }]
    try {
      const result = await processTurn(updatedHistory, 0, shouldUseToolsForText(text))
      setConversationHistory(result.history)
      addMessage('ai', result.text)
    } catch (e) {
      addMessage('ai', "Error: " + e.message)
    } finally {
      setIsProcessing(false)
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
          color1="#000000" color2="#3B82F6" color3="#A855F7"
          timeSpeed={0.25} colorBalance={0} warpStrength={1}
          warpFrequency={5} warpSpeed={2} warpAmplitude={50}
          blendAngle={0} blendSoftness={0.05} rotationAmount={500}
          noiseScale={2} grainAmount={0.1} grainScale={2}
          grainAnimated={false} contrast={1.5} gamma={1}
          saturation={1} centerX={0} centerY={-0.02} zoom={0.9}
        />
      </div>

      <div className="ui-layer">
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
                    <div className="typing-indicator">
                      <div className="typing-dot"></div>
                      <div className="typing-dot"></div>
                      <div className="typing-dot"></div>
                    </div>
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
