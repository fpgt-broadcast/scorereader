# Changelog

## Unreleased
- **ScoreBridge Cloud (new, not deployed yet):** a ScoreBridge can send its console data over the internet, so ScoreReader doesn't have to be on the gym's network. New **Source: ScoreBridge Cloud** (bridge id + token, `--cloud-bridge`), the AWS stack in `cloud/` (IoT Core, relay, accounts API with 2FA sign-in, pairing codes, tokens, alarms) and a factory tool that gives each bridge its own certificate. Design and security: `docs/CLOUD.md`.
- **ScoreBridge firmware 1.2.0** (needs compiling before flashing): optional cloud link over TLS on port 443 (outbound only), its own device key made on the board, "Cloud" status and on/off on its settings page.

## 2.3.0 — 2026-11-27
- **Security:** the dashboard only answers to an IP address, `localhost`, a plain computer name or a `.local` name (others get 421), so a web page can't reach it by pointing its own domain at your network. Add other names with `SCOREREADER_ALLOWED_HOSTS`.
- **Security:** device search and ScoreBridge network settings can only be started from ScoreReader's own dashboard, not by another website open in the same browser. ScoreBridge addresses are checked before use.
- **Security:** MQTT clients can no longer publish fake scoreboard data on the `bot/…` topics; only ScoreReader writes them.
- **ScoreBridge firmware 1.1.1** (needs compiling before flashing): settings changes from other websites are refused, and wireless updates (OTA) only work once a settings password is set.

## 2.2.0 — 2026-11-27
- **New dashboard:** four tabs (Home, Teams, Diagnostics, Settings). Home shows where the data comes from, the game right now with that sport's own details (down & distance, shot clock, balls-strikes-outs, shots, fouls …), the vMix data-source address, and the other network outputs in a folding box.
- **First-run setup:** a step-by-step setup opens on a new install. It searches for ScoreBridges on the network (by name, then a quick scan) and for USB devices (ScoreBot, ScoreBridge on USB, other USB-serial cables), then walks through scoreboard brand and sport, vMix and network outputs. Older installs skip it; **Settings → Run setup again** brings it back.
- **Settings apply straight away:** MQTT and the dashboard port no longer need a ScoreReader restart. After a port change the dashboard reopens on the new port; a port that's already in use changes nothing.
- **Webhook output:** POSTs the score as JSON to a URL of your choice whenever it changes (Settings → Network outputs).
- **ScoreBridge network settings:** set the ScoreBridge to DHCP or a static IP from ScoreReader, over USB or the network (Settings → Scoreboard input), or put a USB-connected ScoreBridge on the network during setup. Needs ScoreBridge firmware 1.1 (not yet tested on a board).
- **Renamed:** the "MQTT (OSE)" settings are now just "MQTT", under Network outputs.
- **Hardware (new `hardware/` folder):** ways to read a console without a ScoreBot.
- **Hardware (new `hardware/` folder):** ways to read a console without a ScoreBot.
  - **ScoreBridge:** a WT32-ETH01 carrier board (KiCad project, Gerbers/BOM/CPL for PCBWay, schematic). It has a current-loop input on an optocoupler, plus RS-232 and RS-485 inputs. It comes with a 3D-printed case and ESP32 firmware that streams the raw console bytes to ScoreReader's TCP source (port 10001) or over USB.
  - **Nano bridge:** an Arduino Nano sketch for current-loop consoles over USB.
  - None of it has been built or tested on hardware yet.

## 2.1.2 — 2026-11-08
- **Windows download is now a `.zip`:** `ScoreReader-windows-x64.zip` contains a `ScoreReader` folder with `ScoreReader.exe`; extract it and run the `.exe`. The single self-extracting `.exe` was being flagged by Windows Defender as a virus (a false positive common to packaged Python apps); a plain folder, plus real version details on the `.exe` (Properties > Details), makes that much less likely.
- **Release version:** release builds take their version from the tag, so the apps always report the right version (2.1.1 shipped saying 2.1.0).

## 2.1.1 — 2026-11-08
- **Shorter data.json / XML / CSV:** outputs now carry only the fields used in the sport (clock, scores, period, team names and colours, plus that sport's own fields such as down & distance, shots and corners, or fouls and shot clock). Fields with no data yet are blank. The raw Daktronics RTD and Sportzcast contract fields no longer appear unless **Settings → Advanced → Include every raw field** is on; the dashboard still lists everything.
- **Soccer over RTD:** now has `home_shots`, `home_corners` and `home_saves` (and guest), the same names as current-loop soccer.

## 2.1.0 — 2026-11-08
- **Mac app:** the Mac download is now `ScoreReader-macos-arm64.dmg` with `ScoreReader.app` (drag it to Applications). It runs in the menu bar and Dock with its own name and logo, without a Terminal window, and opens the dashboard when it starts. Its settings and logs are in `~/Library/Application Support/ScoreReader`.
- **Logo:** a new ScoreReader icon (a seven-segment S with a signal), used for the Windows app, the Mac Dock and menu bar, and the dashboard's browser tab.
- **Windows:** `ScoreReader.exe` shows the logo, and its window is titled "ScoreReader <version>", so the taskbar shows the name and logo.
- **Mac menu bar:** live status and score, Open dashboard, Re-init bot, Demo mode, Open logs folder and Quit. Closing the Terminal window keeps ScoreReader running in the menu bar (the log goes on in `logs/scorereader.log`). The app menu has **Quit ScoreReader** (⌘Q). `--no-menubar` turns the icon off.

## 2.0.0 — 2026-11-08
- **Every ScoreConnect scoreboard brand:** about 300 brand/sport layouts across 50 brands, in the new `scoreboards/` package, picked in Settings or with `--scoreboard ID`. The ScoreBot is configured for the chosen brand and wiring automatically, and MQTT payloads come from the Sportzcast contract. These are untested on real boards; Daktronics All Sport 5000 stays the default with the original decoders.
- **Settings panel** in the dashboard: data source (including demo and replay), scoreboard brand, team names, abbreviations and colors, vMix, MQTT, files and ports. Source changes apply live.
- **Mac, Linux and Raspberry Pi:** launchers, an installer (packages, udev rule, optional systemd service) and CI builds for macOS arm64, Linux x64 and Linux arm64.
- **Fixed:** command-line options (`--demo`, `--replay`, `--no-mqtt` …) were written into `scorereader_config.json` when the sport was changed from the dashboard. Demo and replay are now never saved.
- **Fixed:** team names were missing from data.json and vMix in current-loop mode.
- **Changed:** remembering the board state across restarts is now optional and off by default.
- **Fixed:** changing a setting could change the built-in defaults (shared nested dicts in `deep_merge`).
- **Daktronics console sports:** console codes other than football (6601) and soccer (7601), such as basketball, baseball, hockey, volleyball and wrestling, now switch automatically to ScoreConnect's layout for that sport instead of being read as football.
- **Fixed:** on the built-in RTD path, MQTT sent a football-shaped message for every sport; basketball, baseball, softball, hockey, lacrosse and volleyball now send their own.
- **Fixed:** switching back to the built-in Daktronics decoders after using another brand now restores the Daktronics ScoreBot setup.
- **Docs:** shorter README for operators; full details moved to `docs/REFERENCE.md`, and per-brand wire formats are in `docs/vendors/`.

## 1.0.0 — 2026-11-07
First release. It replaced ScoreConnect III 1.5.0.1 after that update broke the ScoreBot, and has since been used live for football and soccer.

- **ScoreLinkII/ScoreBot support:**
  - Talks to the bot directly over USB (MCP2221): switches GP2 between command and data mode, and probes or configures the PIC.
  - On Windows, uses the system's built-in HID DLLs, so `hidapi` isn't needed.
- **Daktronics current-loop decoder:**
  - Football (code 6601), with clock, play clock, score, quarter, possession, timeouts, down, to-go and ball-on.
  - Soccer (code 7601), with clock, score, half, shots and corners.
  - Picks the sport from the console code automatically.
- **Daktronics RTD decoder** for every sport in the RTD manual.
- **vMix output:** a JSON/XML/CSV Data Source, plus direct TCP `SetText` push.
- **ScoreConnect-compatible MQTT broker** (1883 + WebSocket 8083) publishing `bot/N/json`, `sbdata` and `raw`, for OSE.
- **Derived fields:** `down_distance` ("1st & 10") and `possession` (H/V/blank).
- **`custom_fields`** to remap any value to a different address and byte.
- **Live dashboard** with an address/byte inspector.
- **Debugging tools:** raw capture logging, `--replay`, `--sniff`, `--demo`.
