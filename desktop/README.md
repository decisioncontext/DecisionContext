# DecisionContext Desktop App

Native Electron wrapper for **DecisionContext** on **Linux**, **Windows**, and **macOS**. It connects to any DecisionContext server (local dev, LAN HTTPS, or hosted) with full Chromium WebRTC calls/huddles, a native screen-share picker, system tray support, deep links (`decisioncontext://`), and per-host self-signed LAN certificate pinning.

## Quick Start (Development)

1. Start your DecisionContext server (for example, `./scripts/dev.sh` on `http://127.0.0.1:3001`).
2. Install desktop dependencies and launch:

```bash
cd desktop
npm install
npm run dev
```

Or use the root helper script (defaults `DECISIONCONTEXT_SERVER_URL=http://127.0.0.1:3001`):

```bash
./scripts/desktop-dev.sh
# or connect directly to a LAN HTTPS server:
DECISIONCONTEXT_SERVER_URL=https://192.168.1.50:8443 ./scripts/desktop-dev.sh
```

You can also pass `--server=<url>` on the command line, or press `Cmd/Ctrl+Shift+S` at any time to switch workspaces.

## LAN HTTPS Certificates (`scripts/lan-share.sh`)

When connecting to a self-signed LAN HTTPS server, the launcher probes `/api/health`, displays the server's SHA-256 certificate fingerprint, and lets you inspect and pin it per `host:port` (stored in Electron `userData/config.json`). You can clear pinned certificates from the launcher footer at any time.

## Deep Links (`decisioncontext://`)

- `decisioncontext://open?node=<node_id>&room=<room_id>`
- `decisioncontext://?room=<room_id>`
- `decisioncontext://room/<room_id>`
- `decisioncontext://node/<node_id>`
- `decisioncontext://invite/<token>`

## Download

Linux (`.AppImage`, `.deb`) and Windows (`.exe`) builds are on the [releases page](https://github.com/vantage-security/DecisionContext/releases). They are not signed yet, so Windows warns before the first start; compare the file with `SHA256SUMS.txt`. On macOS, build it yourself as below.

The desktop app connects to a DecisionContext server; it does not contain one.

## Building Installers

All built packages are written to `desktop/release/`.

```bash
cd desktop

# Run TypeScript check + unit tests
npm run typecheck
npm test

# Build Linux packages (.AppImage, .deb, .tar.gz)
npm run dist:linux

# Build Windows packages (NSIS .exe installer + .zip)
npm run dist:win

# Build both Linux and Windows locally
npm run dist:local

# Build macOS packages (.dmg + .zip, run on macOS)
npm run dist:mac
```

> **Note on cross-building Windows from Linux:** `scripts/build-win.mjs` automatically disables `win.signAndEditExecutable` when `wine` is absent on Linux so the NSIS installer and `.zip` archive build cleanly without Wine. For custom `.exe` icon embedding and Authenticode signing, build on Windows or install Wine.
