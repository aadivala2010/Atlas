# Task: Add hands-free Voice Mode to Atlas

You are working in the Atlas repo (Electron + React client, Python FastAPI backend).
Follow this spec exactly. Do not invent extra features, extra files, extra services,
extra AI models, or extra dependencies. Everything you need already exists in the repo.

---

## 1. Architecture facts you must not violate

- **One shared agent.** `agent.py` (hosted by `bridge.py`) is the ONE agent. Desktop,
  Telegram, and phone are thin relays into it. Voice is the same: a new *channel*,
  not a new agent. Voice messages go to the existing `POST /api/agent/chat` with
  `{ "text": ..., "channel": "voice" }`. Do NOT create a new prompt, new tool set,
  or new conversation history for voice.
- **The live client is `client/src/App.jsx`.** The root-level `index.html` is legacy
  and dead — never touch it.
- **Always call the bridge at `http://127.0.0.1:5000`**, never `localhost` (IPv6
  resolution stalls ~2s per request on this machine). App.jsx already has a
  `BRIDGE_BASE` constant — use it.
- **No new AI models.** Speech-to-text is the existing faster-whisper endpoint.
  Wake-word detection is plain string matching on that transcript. Text-to-speech
  is the existing edge-tts endpoint. Nothing else.
- **No new pip/npm dependencies.** The browser's `getUserMedia`, `MediaRecorder`,
  and `AudioContext` cover all audio capture needs.

## 2. What already exists (reuse, don't rebuild)

- `bridge.py` → `GET /api/tts?text=...` — streams MP3 via edge-tts
  (voice `en-US-GuyNeural`, rate `+25%`). App.jsx already plays it: see
  `audioRef`, the `stopSpeaking()` logic (~line 345), and the `speak` logic that
  points an `Audio` element at the endpoint (~line 359).
- `bridge.py` → `POST /api/stt` — body is raw audio bytes (any container ffmpeg
  can decode; `audio/webm;codecs=opus` from MediaRecorder works). Returns
  `{ "text": "..." }`. It already runs faster-whisper `base.en` with the initial
  prompt "Hey Atlas, open Netflix." specifically so the wake phrase transcribes well.
- `bridge.py` → `POST /api/agent/chat` — body `{ "text": str, "channel": str }`.
  The shared transcript already records `channel` per message.
- `App.jsx` — `voiceEnabled` state = the TTS mute toggle (speaker button in header).
  `messages` state renders the chat. The robot is a Spline scene rendered by
  `<SplineScene>` inside `#robot-column > .robot-stage` (~line 640).

## 3. Feature spec

### 3.1 Two UI modes

- **Chat mode** (current UI, default): everything as today.
- **Voice mode**: the header, chat column, message list, input box, suggestions,
  weather widget — ALL text UI — are hidden. Only two things are visible: the live
  wallpaper video (unchanged, fullscreen background) and the robot, **centered
  horizontally** in the window and scaled up (~1.4× its chat-mode size). Do NOT
  center it vertically — its vertical position stays exactly as in chat mode.

  **Layout — read carefully, this is where the robot gets clipped today.**
  `#main` (App.css ~line 103) is a two-column grid (`1fr 1fr`): `#chat-column`
  on the left, `#robot-column` on the right, and BOTH columns have
  `overflow: hidden` — so today, whenever the robot extends past its column edge
  toward the chat panel, it gets visibly cut off. Do not "move" the robot left
  over the chat column — that guarantees clipping. Instead, in voice mode:
  `#chat-column` gets `display: none` and `#robot-column` gets
  `grid-column: 1 / -1` so the robot's own panel becomes the full window width;
  horizontal centering then happens inside its own panel with no edge to clip
  against. If the 1.4× scale-up (CSS `transform: scale()` on `.robot-stage`)
  clips at the top/bottom or side edges, also set `#robot-column`
  `overflow: visible` in voice mode. Verify visually that no part of the robot
  is cut off at any window size.

  No text appears on screen in voice mode, ever — no transcripts, no captions,
  no status labels. The only allowed status signal is a non-text visual (e.g. a
  soft pulsing glow ring behind the robot while it is actively capturing the
  user's speech). Implement the mode switch as a boolean React state `voiceMode`
  plus a CSS class (e.g. `voice-mode` on the app root) with a short CSS
  transition. Keep the `<SplineScene>` element mounted in the same DOM position
  when toggling (unmounting or re-parenting it reloads the scene, which is
  slow) — the changes above are CSS-only.

### 3.2 Always-on wake word

- The mic is captured once on app start via
  `navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } })`
  and stays open for the app's lifetime. `echoCancellation: true` is required —
  it stops Atlas's own TTS coming out of the speakers from re-entering the mic.
- Run a simple energy-based VAD in the renderer: an `AudioContext` +
  `AnalyserNode` on the mic stream, compute time-domain RMS every ~50ms
  (`getFloatTimeDomainData`). Tune two constants at the top of the file:
  `SPEECH_RMS` (start threshold, try 0.015) and `SILENCE_MS = 2000` (end-of-
  utterance gate — 2s of silence, matching the backend's expectations).
- Utterance segmentation: when RMS crosses `SPEECH_RMS`, start a **fresh**
  `MediaRecorder` on the mic stream (`audio/webm;codecs=opus`). When RMS has
  stayed below threshold for `SILENCE_MS`, stop the recorder, assemble the blob,
  and POST it to `/api/stt`. Hard-cap any utterance at 15s. IMPORTANT: create a
  new MediaRecorder per utterance — do NOT use one long-running recorder with
  `timeslice`, because webm chunks after the first lack container headers and
  whisper can't decode them. To avoid clipping the first syllable, keep a short
  rolling pre-buffer OR simply accept the ~100ms loss (acceptable; the wake word
  is robust to it).
- **In chat mode**, the only thing done with a transcript is wake-word matching.
  If it doesn't match, discard it — it must NOT be sent to `/api/agent/chat`,
  shown, or logged. (Privacy: ambient speech never leaves the machine — `/api/stt`
  is local whisper on 127.0.0.1.)
- Wake-word match (case-insensitive, punctuation-stripped):
  `/\bhey,?\s*(atlas|at\s?las|atlus|adlas)\b/i` — the alternates cover common
  whisper mishearings. On match: enter voice mode. If the same utterance contains
  words AFTER the wake phrase (e.g. "hey Atlas, what's the weather"), treat the
  remainder as the first command and send it immediately (section 3.3) instead of
  waiting for a new utterance.

### 3.3 Voice mode conversation loop

State machine with three states: `listening` → `thinking` → `speaking` → back to
`listening`. Keep a `turnIdRef` counter; every interruption or mode exit
increments it, and every async continuation (STT response handler, agent response
handler, TTS `onended`) must check it still matches before acting — stale turns
do nothing.

1. **listening**: VAD segments an utterance exactly as in 3.2, POST to `/api/stt`.
2. Check the transcript for the **exit phrase** first:
   `/\b(go\s+)?back\s+to\s+chat(\s+mode)?\b|\bexit\s+voice(\s+mode)?\b/i`.
   On match: exit voice mode (section 3.5). The exit phrase is NOT sent to the agent.
3. If the transcript is empty/whitespace or under 2 characters, ignore it and keep
   listening.
4. Otherwise → **thinking**: POST `/api/agent/chat` with
   `{ text: transcript, channel: "voice" }`. Reuse or mirror the existing send
   path in App.jsx (it already handles `pending` confirmations and errors) — but
   remember: nothing renders on screen. The exchange still lands in the shared
   history via the backend, so it will appear in the chat list when the user
   toggles back (append it to the local `messages` state too, so chat mode is
   up to date without a refetch).
5. → **speaking**: play the reply through the existing TTS playback path.
   **Voice mode ignores `voiceEnabled`** — Atlas speaks in voice mode even if the
   mute toggle is off. (Leave `voiceEnabled` itself untouched; just bypass the
   check when `voiceMode` is true.)
6. When playback ends → **listening**.

### 3.4 Interruption (barge-in)

While in **speaking** state, keep the VAD running. If speech is detected and
*sustained for 300ms* (single 50ms spikes don't count — this plus echo
cancellation prevents Atlas triggering itself):

- Immediately stop TTS playback (existing `stopSpeaking()`).
- Increment `turnIdRef` — the interrupted turn's remaining handlers become no-ops.
  If an agent request is still in flight, abort the fetch with the existing
  `AbortController` pattern (`abortRef`) and ignore its result.
- Begin capturing the user's utterance right away (the 300ms detection window's
  audio should be part of the recording — start the MediaRecorder when the spike
  starts, cancel it if the 300ms sustain check fails).
- Process the new utterance as a normal `listening` step.

The same barge-in rule applies during **thinking** (user talks before the reply
arrives): abort the in-flight request and start over with the new utterance.

### 3.5 Entering/exiting voice mode

Three triggers, all fully symmetric toggles:

1. Wake word "hey Atlas" (enter only), per 3.2.
2. Spoken exit phrase (exit only), per 3.3 step 2.
3. Keyboard: **Shift+Tab+V**, in-app (works whenever the Atlas window is focused).
   Implement in the renderer with a module-level `Set` of currently-held keys
   updated on `keydown`/`keyup` (`e.key`); when a `keydown` for `v`/`V` fires
   while the set contains both `Shift` and `Tab`, `preventDefault()` and toggle
   `voiceMode`. Also `preventDefault()` the Tab `keydown` while Shift is held so
   focus doesn't jump while entering the chord. Clear the held-keys set on window
   `blur` (missed keyups otherwise leave stale keys).

On **exit**: increment `turnIdRef`, stop any TTS, abort any in-flight agent
request, restore the chat UI (which now shows the voice exchanges from the shared
history), and drop back to wake-word-only listening. On **enter** mid-TTS from
chat mode: stop the chat-mode TTS first.

### 3.6 Backend change (one, small)

In `agent.py` `handle_message(text, channel)`: when `channel == "voice"`, make the
agent answer for the ear, not the eye — inject a one-line style hint into the turn
(e.g. appended to the system context for that call, or as a bracketed prefix the
same way other channel metadata is handled — match the existing pattern in the
file): *"The user is speaking by voice and will hear this read aloud by TTS: keep
it short and conversational; no markdown, no code blocks, no emoji, no lists;
spell out anything unpronounceable."* Do not fork the personality, tools, or
history — it's a per-turn hint only.

## 4. Gotchas / environment

- **Electron mic permission**: in `client/electron` main process, add a
  `session.defaultSession.setPermissionRequestHandler` that grants `'media'`
  requests, or getUserMedia may silently fail in the packaged app.
- **Restart procedure**: Atlas.exe watchdogs the Python services. To test backend
  changes: kill Atlas.exe, kill the leftover python children, relaunch via
  `launch_atlas.ps1` (never launch another way). `bridge.py` changes need this
  app restart, not a client rebuild. Client changes need a rebuild — and the
  build fails at the signing step with exit 1 while still producing a working
  build; that's normal. Kill Atlas before rebuilding or the build can't replace
  the exe.
- faster-whisper decodes webm/opus via its bundled PyAV — no `/api/stt` changes
  needed.
- STT latency is ~1–1.5s on CPU after the 2s silence gate; that's the expected
  floor, don't try to optimize it.

## 5. Acceptance checklist (verify each one by actually doing it)

- [ ] App starts in chat mode; saying random speech near the mic does nothing and
      sends nothing to `/api/agent/chat`.
- [ ] Saying "Hey Atlas" switches to voice mode: all text UI hidden, robot
      horizontally centered (vertical position unchanged) and larger, wallpaper
      still playing.
- [ ] No part of the robot is clipped/cut off in voice mode — check all four
      edges, and re-check after resizing the window smaller and larger.
- [ ] "Hey Atlas, what time is it" (one breath) answers without needing a second
      utterance.
- [ ] In voice mode, a spoken question gets a spoken reply **with the mute toggle
      off**.
- [ ] Talking over Atlas mid-reply stops the speech within ~300ms and Atlas
      answers the new utterance; the abandoned reply is not spoken afterwards.
- [ ] Saying "go back to chat mode" returns to chat mode; the voice conversation
      is visible in the chat history; the exit phrase itself does not appear as a
      user message.
- [ ] Shift+Tab+V toggles voice mode both directions.
- [ ] No text of any kind renders during voice mode.
- [ ] Voice replies are short/speakable (no markdown read aloud); the same
      question typed in chat mode still answers in normal chat style.
- [ ] Atlas's own speaker output does not trigger the wake word or barge-in
      (leave TTS playing near the mic for 10s to confirm).
