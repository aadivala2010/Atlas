# Atlas upgrade — test checklist (one test per feature)

Restart Atlas first (kill Atlas.exe + its Python children, relaunch with
launch_atlas.ps1) so all the new code is live.

### Feature 1 — Agent mode (multi-step)
On Telegram, send: **"find my resume in Documents and tell me how many words it is"**
- Expect: a quick "on it, gimme a sec" bubble, then Atlas searches for the file,
  reads it, and gives you ONE final answer — several tool steps, one reply.
- Bonus (safety rail): ask it to do something that would obviously take many
  steps; if it runs long it stops after ~2 minutes / 8 steps and tells you what
  it got done instead of going silent.

### Feature 1b — Destructive confirmation (channel-aware)
On the **desktop app**, type: **"delete the file test.txt on my Desktop"**
- Expect: Atlas does NOT delete immediately. It shows *"Heads up — that would
  delete... Want me to go ahead?"* with **Yes/No** buttons. Click No → nothing
  happens. (Try the same on Telegram → it asks there instead, with yes/no.)

### Feature 2 — Email (unchanged, still works — send + read via your app password)
Send: **"read my latest emails"** → Expect: it reads and summarizes them.
Send: **"email mom that I'll be late, subject: running late, body: be there in 20"**
→ Expect: it actually sends it (no OAuth, no read-only restriction).
- The morning briefing includes unread inbox mail (no Calendar — you don't use it).

### Feature 3 — Pattern noticing
Tell Atlas something with a deadline but don't ask for a reminder, e.g.
**"my passport renewal appointment is next Tuesday"**. Leave it for a day.
- Expect: within a day, on one of its 3-hour check-ins, Atlas OFFERS (doesn't
  act): *"you mentioned a passport appointment next Tuesday — want me to set a
  reminder?"* Reply **"yes"** → it creates the reminder itself. It won't offer
  the same thing twice.

### Feature 4 — Self-expanding toolkit
Ask for something it has no tool for, e.g. **"roll a 20-sided dice for me"**
- Expect: Atlas says *"i can't do that yet — want me to ask claude code to build
  that ability?"* Reply **yes** → it hires Claude Code (takes a minute or two),
  then tells you what it built and asks you to test it.
- Now ask again: **"roll a d20"** → the new tool runs. (If you ever add a tool
  file by hand, send **_reload** on Telegram or **/reload** on desktop to pick
  it up.)

### Model check
Everything above uses only **gemini-3.1-flash-lite** — no other model anywhere.
