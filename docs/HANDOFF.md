# Handoff

> Generated: 2026-12-06
> Project: SayCast (`C:\Projects\SayCast`)
> Session summary: Built a Windows push-to-talk voice-to-WoW-chat tray app (faster-whisper) from a pasted chat script, rebranded it SayCast, added GUI/themes/GPU/logo, and closed a list of known risks. The last build starts and logs "Ready"; end-to-end use in WoW with it is unverified.

## Goal

A one-file, easy-setup Windows app ("SayCast"): hold a mouse side button or key, speak, release. Whisper transcribes locally, then the app opens WoW chat, pastes the text and presses Enter. It must stay a safe chat aid (one message per press, slash commands blocked, WoW-only, never touches game memory). The default UI is minimalist; pixel-art WoW-flavoured themes are optional and must avoid Blizzard art or trademarks.

## Current State

**Working (verified by me):**
- `python saycast.py --selftest` passes. `pyflakes` is clean.
- `dist\SayCast.exe` (built by `build.bat`) launches, loads the model and logs `Ready. Hold mouse:x1 to talk.`
- Hook test with injected input: the mouse X1 talk button gives exactly one start and one stop. Esc is swallowed only while the cancel window is armed. Keyboard auto-repeat of the talk key counts once.
- GPU path tested from script: RTX 3070, `large-v3-turbo`, float16, 3 s clip in ~1 s. The CUDA DLLs are already in `%APPDATA%\SayCast\cuda`.
- Model download shows a percentage (tested with `tiny.en`).
- Theme screenshots, including title bar colouring (DWM), were checked for all 7 themes.
- The user said an earlier build "works pretty good" in WoW.

**Not verified:**
- Full speak-and-send into WoW with the latest exe.
- Settings window in the exe: mic picker, toggle mode, GPU switch, theme switch, tray Theme submenu clicking.
- Start with Windows (and the old `talk2txt` Run-key migration), the overlay over real WoW, and whether Forever's window title contains "World of Warcraft".

**The user's last report:** a "Failed to execute script 'saycast'" crash dialog. It was from an *older* exe, where the tray Theme submenu used `lambda i, it, k=k:`. pystray rejects callbacks with more than 2 positional params (`ValueError` in `_assert_action`). Fixed with `theme_item()`. The newest exe starts, so tell the user to run the fresh `dist\SayCast.exe`.

## Files in Play

| File | Why It Matters |
|------|---------------|
| `saycast.py` | The whole app (~1,100 lines): config, recording, worker, send, hooks, GPU, GUI, tray. |
| `brand.py` | 16x16 pixel logo (`logo(status, scale)`), `write_ico()`, `THEMES` dict. |
| `make_icon.py` | Writes `saycast.ico` for the build. |
| `build.bat` | pip-installs deps, makes the icon, then PyInstaller `--onefile --noconsole --icon --add-data assets --collect-all faster_whisper/ctranslate2/onnxruntime`. |
| `assets\PressStart2P-Regular.ttf` and `PressStart2P-OFL.txt` | Bundled pixel font (SIL OFL), loaded privately via `AddFontResourceExW`. |
| `README.md` | User-facing usage, safety rules, known limits. |
| `dist\SayCast.exe` | Latest build. |
| `%APPDATA%\SayCast\` | `settings.json`, `SayCast.log`, `click_point.json`, `cuda\`. Migrated from `%APPDATA%\talk2txt`. |

## What Has Been Tried (and Why It Failed)

### `DEVICE="auto"` for faster-whisper
- **What:** Original script default.
- **Why it failed:** It picked CUDA, and `cublas64_12.dll` was missing: `Library cublas64_12.dll is not found or cannot be loaded`. It now defaults to CPU, and GPU is an opt-in that downloads the DLLs.

### Downloading the latest `nvidia-cublas-cu12` from PyPI
- **What:** `download_cuda_libs()` first took the newest wheel's `urls`.
- **Why it failed:** The newest cublas release is Linux-only, so there was no `win_amd64` wheel and it raised `StopIteration`. It now picks the newest release that has a Windows wheel.

### Per-call `-I` on a test script
- **What:** Ran a test with `python -I`.
- **Why it failed:** `-I` ignores the user site-packages, so `numpy` wasn't found. Don't use `-I` for scripts that need installed deps.

### pystray menu callbacks with default args
- **What:** `lambda i, it, k=k: ...` for the Theme submenu.
- **Why it failed:** pystray accepts only 0-2 positional args (the `ValueError` above). Closures over the loop variable are used instead (`theme_item`).

### pynput suppression
- **What:** First idea was `suppress=True`.
- **Why it failed:** It would block everything. Instead the talk button and armed Esc are handled inside `win32_event_filter`, then `suppress_event()` is called. After a suppress, pynput does not call `on_click` or `on_press` for that event, so the handlers run inside the filter.

### PowerShell and path quirks
- **What:** A few `Get-Item` and `Get-ChildItem dist` calls and `bash` pipelines were blocked or not found.
- **Why it failed:** The harness blocked some path checks, and `build.bat` must be run as `& .\build.bat`. Avoid those patterns.

## Current Best Theory

The code is feature-complete for the requested scope; what remains is real-world verification, not new design. The highest-value check is a real in-game session: tray menu, settings window, speak, cancel with Esc, send, GPU switch.

## Next Steps

1. Run `dist\SayCast.exe` (rebuild first with `& .\build.bat` from `C:\Projects\SayCast` if `saycast.py` changed). Confirm the tray icon appears and the log shows `Ready`.
2. With the user in WoW, test one whisper-to-self message end to end. Watch `%APPDATA%\SayCast\SayCast.log` for `[not sent] WoW isn't the active window`. If it appears, check `window_title` in `settings.json` against the real title.
3. Click through: tray Theme submenu, settings Theme combobox (window rebuilds), mic picker, toggle mode, GPU switch (it should fall back to CPU on failure), Start with Windows (check the registry Run key `SayCast`).
4. Check that the overlay never steals focus in WoW (if WoW stops counting as the foreground window, sends will fail).
5. Optional: add a GitHub or release workflow, and consider code signing if SmartScreen is a concern.

## Key Constraints

- **Never use or suggest the built-in Claude browser pane.** When a page is needed, give a plain URL. This is a hard user rule from the global `CLAUDE.md`.
- User preference: easy setup, a single exe, one-file app. The default theme must be **minimal**, with pixel themes as options and no Blizzard assets or trademarks.
- Safety rules to preserve: one send per press, only allowed chat-channel slash commands, WoW must be the foreground window, 255-char trim, no game memory access.
- Ponytail mode was set to **lite** (build what was asked, name smaller options, end replies with what was skipped or the key risk).
- Python 3.14.7 on Windows 11. Use PowerShell for builds. Test scripts live in the scratchpad dir, not the project.
- Known unfixable or deliberate limits: chat already open when talking, overlay not visible in exclusive fullscreen, unsigned exe SmartScreen warning, no guarantee against bans.
- The talk button is now swallowed system-wide while SayCast runs (the back button stops working elsewhere). This is intentional.

## Memory Pointers

- Observations: #8729 (toggle_autostart defaults), #8746 (autostart migration runs on every launch), #8774 (config loader drops obsolete keys).
- Searches worth re-running: `search("SayCast pynput suppress Esc cancel")`, `search("SayCast GPU cuda cublas download")`.
