# SayCast

**Talk to your WoW chat instead of typing it.** Hold a button, speak, let go. SayCast transcribes your voice locally with Whisper and sends the line to WoW chat. Nothing leaves your PC.

## About

SayCast is a small Windows tray app for players who would rather talk than type mid-fight. It is built to be a safe chat aid and nothing more:

- **Private.** Speech recognition runs on your machine ([faster-whisper](https://github.com/SYSTRAN/faster-whisper)), on CPU or an NVIDIA GPU. No cloud, no account, no telemetry.
- **Easy.** One exe, one tray icon. First run asks you to press the button you want to talk with.
- **Safe by design.** One message per press, chat channels only, WoW must be the active window, and a ~1 second cancel window before anything is sent.
- **WoW-aware.** Whisper is primed with a built-in WoW vocabulary plus your own extra words (names, terms).
- **Looks the part.** Minimal dark/light themes by default, plus five optional pixel-art themes (Parchment, Arcane, Fel, Frost, Ember) using the free Press Start 2P font. No Blizzard art or trademarks.

SayCast is an independent fan project. It is not affiliated with or endorsed by Blizzard Entertainment.

## Install

1. Download `SayCast.exe` from the [Releases](https://github.com/zedhand/SayCast/releases) page, or build it yourself (below), or run from source: `pip install -r requirements.txt` then `python saycast.py`.
2. The unsigned exe may trigger a SmartScreen warning: **More info > Run anyway**. Startup takes a few seconds (single-file exe unpacks itself).
3. First run downloads the speech model (~500 MB for `small.en`).

## Use it

1. Run SayCast. A tray icon appears (it may hide under the **^** arrow; drag it out).
2. First run: press the mouse side button or key you want to hold to talk (the forward side button, X2, is a good pick: browsers use it less than the back button). SayCast swallows that button system-wide while it runs, so WoW (and other apps) never see it.
3. In WoW: hold the button, speak, release. You get ~1 second to cancel (Esc, or press the talk button again), then it opens chat, pastes, and presses Enter.

### Pick the chat channel by voice
Start with **"slash" + a channel** and SayCast sends the rest to that channel, whatever your chat box is set to:

> "Slash party, don't pull anything, we're waiting for mages" sends `/p don't pull anything, we're waiting for mages`

Channels: `say`, `party`, `guild`, `raid`, `yell`, `instance`, `officer`, `reply`, `one` to `five` (or `1` to `5`), the short names WoW uses (`s p g ra y i o r`), and `whisper`/`tell`/`w` followed by a name ("slash whisper Bob thanks for the heal"). `emote` (or `me`) sends a one-line emote: "slash emote waves hello" becomes `/e waves hello`. Anything else after "slash" (like "slash cast") is just sent as ordinary chat text, never as a command.

Say **only** the channel ("slash guild") to switch your chat box to it without sending anything. "Slash whisper Bob" with no message sets the whisper target.

WoW needs the channel and the text as separate sends, so SayCast types `Enter`, `/p`, `Enter`, then `Enter`, your text, `Enter`. The first step only switches channel and sends no message. Your chat box then stays on that channel until you switch it, which is normal WoW behaviour.

Left-click the tray icon for **Settings**:

| Setting | Notes |
|---|---|
| Talk button | Mouse side button or any key |
| How it works | Hold to talk, or press once to start and again to stop |
| Open chat by | Press Enter (default), click a saved spot on the chat line (set it with Ctrl+Alt+C while hovering it in WoW), or "I open chat" yourself |
| Microphone | Picker with a live level meter |
| Cancel window | Seconds you have to press Esc (or the talk button) before the line is typed. 0 = instant |
| Theme | Minimal (dark/light) or one of five pixel themes |
| Device | CPU, or NVIDIA GPU (downloads ~1 GB of CUDA libraries once into `%APPDATA%\SayCast\cuda`; falls back to CPU on failure) |
| Speech model | `tiny.en`, `base.en`, `small.en` (default), `medium.en`, `large-v3-turbo` |
| Language | English (default), Spanish, German, French, Portuguese, Italian, Russian, Korean, Chinese, or auto-detect. Non-English uses the multilingual model of the same size (a one-time download). The "slash party" channel words stay English |
| Extra words | Names and terms Whisper should spell correctly |
| Shortcuts | One per line, `phrase = text to send`. Example: `inc = Incoming!` or `ready check = Ready check, please`. Shortcut text still goes through the slash-command block |
| Check for updates | Off by default. When on, SayCast asks github.com once at start for the latest release number and shows a tray message if there is a newer one. Nothing about you is sent |
| Listen after release | Keeps recording this long (default 0.2 s) after you let go, so the last word isn't clipped |
| Practice mode | Shows what *would* be typed (for example `/g  +  hello`) and types nothing, so you can try channels and whispers without being in a group or having anyone online |
| Copy diagnostics | Copies the build, your settings and the last log lines to the clipboard, for a bug report |
| Beeps / On-screen text | Sound and overlay feedback for listening, what was heard, and sent |
| Pause voice | Nothing is recorded or sent while on |
| Recent messages | What was sent lately |
| Start with Windows | Optional |

Settings save as you change them. The tray menu has the same shortcuts: Settings, Change talk button, Theme, Pause voice, Input hooks, Start with Windows and Quit.

## If something goes wrong
- **Panic key: Ctrl+Alt+Shift+F12** switches off SayCast's mouse and keyboard hooks at once and releases the talk button. Turn them back on from the tray menu (**Input hooks**).
- Tray menu **Pause voice** stops recording and sending without removing the hooks. **Quit** removes everything.
- SayCast also checks every quarter second that Windows doesn't think your talk button is stuck down, and releases it if so (the log says `[heal]`).
- Settings has **Copy diagnostics** for bug reports. The build label (version and git commit) is in the Settings title, the tray tooltip and the log.

## Safety rules (on purpose)

- One chat message per press. Never splits, repeats or queues. (A spoken channel adds a channel-switch step first; it sends no message.) Over 255 characters is trimmed.
- Lines starting with `/` are blocked unless they are a chat channel (`/s /p /g /w /y /i /ra /o /r /1-5`) or an emote (`/e /me`). No `/cast`, `/use`, macros. The text typed after a channel switch can never start with `/` either, and `|` (WoW colour and link codes) is stripped.
- Only sends while the WoW window is the active window (title must contain "World of Warcraft" **and** the process must be a `Wow*.exe`, so a browser tab with that title is never typed into).
- Never reads or writes game memory or files. Input is synthetic keyboard/mouse only, so **no third-party tool is guaranteed ban-proof**. Use at your own risk.

## Known limits

- If the chat box is already open when you talk, the first Enter sends/closes it. Start with chat closed.
- The on-screen text needs WoW in windowed or borderless mode (not exclusive fullscreen).
- Your clipboard is restored after each send, but only text: a copied image or file is not kept. Windows clipboard history will record the spoken lines.
- The microphone is only open while you talk (and while Settings is open for the level meter). Opening it adds a fraction of a second after you press; the beep means it is ready.
- Some antivirus tools may flag SayCast, because it watches the keyboard and mouse for your talk button (that is how it works). The source is here to read, and every release has a SHA-256 checksum.
- Windows only.

## Build from source

Needs Python 3.10+ on PATH. From the project folder:

```
build.bat
```

This installs the pinned dependencies from `requirements.txt`, builds the icon, records the git commit in the build, and writes `dist\SayCast.exe`.

Self-checks (none start the tray, hooks or microphone), also available on `SayCast.exe`:
- `python saycast.py --selftest` checks the logic.
- `python saycast.py --modelcheck` loads the speech model and transcribes a second of silence.
- `python saycast.py --version` prints the version and git commit, for example `SayCast 1.0.6 (335a74d)`.
- `python tests/test_safety.py` runs the safety tests: no voice command can reach the game, and no key or button is ever left stuck down.

## Releasing

Bump `VERSION` in `saycast.py`, commit and push, then push a tag with the same number (`git tag v1.0.7 && git push origin v1.0.7`). CI refuses a tag that doesn't match `VERSION`, builds `SayCast.exe`, runs the self-checks on the built exe, and publishes it with a `.sha256` checksum.

## Files

- `saycast.py` the app. `brand.py` logo and themes. `make_icon.py` icon builder. `make_build_info.py` records the git commit in the build. `build.bat` builds the exe. `requirements.txt` pinned dependencies.
- `tests\test_safety.py` the safety tests. `.github\workflows\ci.yml` runs them on every push and builds the release on a tag.
- `assets\` Press Start 2P pixel font (SIL Open Font License, included).
- `docs\` WoW glossary and slang lists. The app reads them to fix the capitalisation of terms like LoS and BtA.
- Settings, log and calibration live in `%APPDATA%\SayCast\`.

## License

Free and open source under the [MIT License](LICENSE). Use it, change it, share it.

## Credits

[faster-whisper](https://github.com/SYSTRAN/faster-whisper), [pynput](https://github.com/moses-palmer/pynput), [pystray](https://github.com/moses-palmer/pystray), [Press Start 2P](https://fonts.google.com/specimen/Press+Start+2P) (OFL).
