# Atlas Phone

Control the laptop from your iPhone with the same Atlas chat — no Telegram.

It's a mobile web app served by the laptop. The bridge stays locked to the
laptop (127.0.0.1); this server is the only thing listening on the network,
and every request needs the PIN (`ATLAS_PHONE_KEY` in the project `.env`).

The server starts automatically with the Atlas desktop app. To run it by
itself, double-click `start_phone.bat`.

## Reach it from anywhere: Tailscale

Tailscale is a free private VPN between only your devices. The laptop gets a
permanent address that works from any network in the world, encrypted, without
exposing anything to the public internet.

One-time setup:

1. **Laptop:** install Tailscale (already done if Atlas set it up), then sign
   in when the browser window opens.
2. **iPhone:** install the free "Tailscale" app from the App Store and sign in
   with the SAME account. Leave its VPN toggle on.
3. On the iPhone open `http://<laptop-name>:5050` (the Tailscale app shows the
   laptop's name/IP). This address never changes.

## On the same home Wi-Fi (no Tailscale needed)

1. Right-click `allow_firewall.bat` → **Run as administrator** (one time).
2. Open `http://<laptop-LAN-ip>:5050` on the phone.

## Make it feel like a real app

Open the address in Safari → Share button → **Add to Home Screen**. You get an
"Atlas" icon that opens fullscreen like a native app. Enter the PIN once; the
phone remembers it.

## Notes

- 5 wrong PIN attempts lock that device out for 5 minutes.
- The Atlas desktop app (or `bridge.py`) must be running on the laptop.
