"""
SayCast - push-to-talk voice-to-chat for WoW (Windows), runs from the system tray.

Hold the talk button, speak, release. Speech is transcribed locally with
faster-whisper; after a short cancel window the app opens chat, pastes the text
and presses Enter.

Safety rules built in (on purpose):
  - Exactly one chat message per press. Never splits, repeats, or queues.
  - Lines starting with "/" are blocked unless they are a plain chat channel
    (/s /p /g /w ...), so voice can't trigger /cast, /use, macros, etc.
  - Only sends while the World of Warcraft window is in the foreground.
  - Never touches the game's memory or files.

Run from source:  python saycast.py     (build the .exe with build.bat)
Settings live in %APPDATA%\\SayCast\\settings.json (tray menu -> Open settings file).
"""

import ctypes
import ctypes.wintypes as wt
import hashlib
import importlib.util
import json
import os
import queue
import re
import sys
import threading
import time
import tkinter as tk
import types
import unicodedata
import winreg
import winsound
from collections import deque
from tkinter import ttk

APPDIR = os.path.join(os.environ.get("APPDATA", "."), "SayCast")
_old = os.path.join(os.path.dirname(APPDIR), "talk2txt")  # pre-rebrand folder: keep settings + GPU libs
if os.path.isdir(_old) and not os.path.exists(APPDIR):
    os.rename(_old, APPDIR)
os.makedirs(APPDIR, exist_ok=True)
CFG_FILE = os.path.join(APPDIR, "settings.json")
CLICK_FILE = os.path.join(APPDIR, "click_point.json")
LOG_FILE = os.path.join(APPDIR, "SayCast.log")
try:  # keep the log from growing forever
    if os.path.getsize(LOG_FILE) > 1_000_000:
        os.replace(LOG_FILE, LOG_FILE + ".old")
except OSError:
    pass
os.environ["HF_HUB_DISABLE_SYMLINKS_WARNING"] = "1"
if sys.stdout is None:  # windowed .exe has no console; libraries still print
    sys.stdout = sys.stderr = open(LOG_FILE, "a", buffering=1, encoding="utf-8")

import numpy as np
import pyperclip
import pystray
import sounddevice as sd
from PIL import ImageTk
from pynput import keyboard, mouse

from brand import DEFAULT_THEME, THEMES, logo

# ---------------------------------------------------------------- config ----
DEFAULTS = {
    "ptt": None,                 # set on first run; e.g. "mouse:x1", "key:f13", "char:`"
    "model": "small.en",         # tiny.en / base.en / small.en / medium.en / large-v3-turbo
    "device": "cpu",             # "cpu" or "cuda" (NVIDIA GPU; libraries download on first use)
    "cancel_window": 1.0,        # seconds to press Esc and cancel before sending; 0 = instant
    "chat_focus": "enter",       # "enter" (press Enter to open chat) | "click" (saved spot, Ctrl+Alt+C to set) | "none"
    "theme": DEFAULT_THEME,      # minimal | minimal-light | parchment | arcane | fel | frost | ember
    "beeps": True,
    "overlay": True,            # on-screen text for listening / what was heard / sent (no sound needed)
    "mode": "hold",              # "hold" = hold to talk | "toggle" = press once to start, again to stop
    "mic": "",                   # input device name; empty = Windows default
    "max_record": 30,            # safety: auto-stop a recording after this many seconds
    "min_hold": 0.35,            # ignore accidental taps (seconds)
    "window_title": "World of Warcraft",
    "extra_vocab": "",           # your own words/names, e.g. your guild and character names
    "replacements": {},          # shortcuts / fixes: {"heard": "written"} (editable in Settings)
    "language": "en",            # spoken language code, or "auto"; non-English uses the multilingual models
    "check_updates": False,      # opt-in: ask github.com for a newer release on start
    "release_tail": 0.2,         # keep listening this long after you let go, so the last word isn't clipped
    "practice": False,           # show what would be typed, but type nothing (safe way to try channels/whispers)
}
VERSION = "1.0.6"                # must match the release tag (v1.0.6); CI checks this
RELEASES_API = "https://api.github.com/repos/zedhand/SayCast/releases/latest"


def build_label() -> str:
    """'1.0.4 (f2dc712)': the version plus the git commit this exe was built from ('+' = uncommitted changes,
    'dev' = run from source). Shown in Settings, the tray tooltip and the log, so a stale build is obvious."""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    try:
        with open(os.path.join(base, "build_info.txt")) as f:
            return f"{VERSION} ({f.read().strip()})"
    except OSError:
        return f"{VERSION} (dev)"
MAX_CHARS = 255                  # WoW chat limit; longer text is trimmed, never split
CALIBRATE_KEY = "c"              # used with Ctrl+Alt
SAMPLE_RATE = 16000

ALLOWED_SLASH = {"/s", "/say", "/p", "/party", "/g", "/guild", "/w", "/whisper",
                 "/r", "/reply", "/y", "/yell", "/i", "/instance", "/ra", "/raid",
                 "/o", "/officer", "/1", "/2", "/3", "/4", "/5", "/e", "/emote", "/me"}
ONE_STEP = {"/e", "/emote", "/me"}  # emotes are plain one-line text, not a chat channel you can switch to

# Whisper sometimes "hears" these in silence or noise; drop them.
HALLUCINATIONS = {"thank you.", "thanks for watching!", "thank you for watching.",
                  "you", ".", "bye.", "thank you so much."}

# Hint for Whisper so game terms come out right (it only keeps the last ~220 tokens).
VOCAB = (
    "World of Warcraft group chat: LFM, LFG, LF2M, tank, healer, DPS, heals, CC, AoE, aggro, "
    "threat, taunt, kite, pull, wipe, inc, buff, debuff, mana, OOM, cooldown, CD, DoT, HoT, "
    "proc, crit, rez, battle rez, ress, summon, portal, port, ninja, need, greed, roll, "
    "GDKP, soft res, loot, BoE, BoP, ready check, pull timer, brb, afk, gg, wp, ty, np, "
    "Warrior, Paladin, Hunter, Rogue, Priest, Shaman, Mage, Warlock, Druid, Death Knight, "
    "Monk, Demon Hunter, Evoker, Fury, Arms, Protection, Holy, Retribution, Shadow, Discipline, "
    "Restoration, Balance, Feral, Guardian, Enhancement, Elemental, Frost, Fire, Arcane, "
    "Affliction, Demonology, Destruction, Beast Mastery, Marksmanship, Survival, Assassination, "
    "Outlaw, Subtlety, Stormwind, Orgrimmar, Ironforge, Thunder Bluff, Darnassus, Undercity, "
    "Shattrath, Dalaran, Valdrakken, Silvermoon, Auction House, Deadmines, Wailing Caverns, "
    "Shadowfang Keep, Scarlet Monastery, Stratholme, Scholomance, Blackrock Depths, Dire Maul, "
    "Molten Core, Onyxia, Blackwing Lair, Zul'Gurub, Naxxramas, Karazhan, Gruul, Serpentshrine, "
    "Black Temple, Sunwell, Ulduar, Icecrown Citadel, heroic, mythic, raid, dungeon, guild, "
    "whisper, invite, Warsong Gulch, Arathi Basin, Alterac Valley, PvP, PvE, GM. "
    "Slash party, slash guild, slash raid, slash say, slash yell, slash whisper."
)

# Fix capitalisation / spelling of things Whisper tends to write phonetically.
REPLACEMENTS = {
    "l f m": "LFM", "lfm": "LFM", "l f g": "LFG", "lfg": "LFG", "dps": "DPS", "d p s": "DPS",
    "aoe": "AoE", "a o e": "AoE", "cc": "CC", "cd": "CD", "cds": "CDs", "dot": "DoT", "dots": "DoTs",
    "hot": "HoT", "hots": "HoTs", "pvp": "PvP", "pve": "PvE", "gdkp": "GDKP", "oom": "OOM",
    "afk": "AFK", "brb": "BRB", "gg": "GG", "wp": "WP", "gm": "GM", "wow": "WoW",
    "boe": "BoE", "bop": "BoP", "bwl": "BWL", "zg": "ZG", "ssc": "SSC", "icc": "ICC",
    "tonk": "tank", "tonks": "tanks",
}


# Say "slash party ..." to pick the chat channel by voice. Only channels in ALLOWED_SLASH are possible,
# so "slash cast ..." stays plain text and can never become a command.
CHANNELS = {"say": "/s", "party": "/p", "guild": "/g", "raid": "/ra", "yell": "/y", "instance": "/i",
            "officer": "/o", "reply": "/r", "whisper": "/w", "tell": "/w",
            "emote": "/e", "me": "/e", "s": "/s", "p": "/p", "g": "/g", "ra": "/ra", "y": "/y", "i": "/i", "o": "/o", "r": "/r", "w": "/w",
            "one": "/1", "two": "/2", "three": "/3", "four": "/4", "five": "/5",
            "1": "/1", "2": "/2", "3": "/3", "4": "/4", "5": "/5"}
CHANNEL_RE = re.compile(r"^(?:forward\s+)?slash\s+(" + "|".join(CHANNELS) + r")\b[\s,.:;!?-]*(.*)$", re.I | re.S)


LANGUAGES = {"en": "English", "es": "Spanish", "de": "German", "fr": "French", "pt": "Portuguese",
             "it": "Italian", "ru": "Russian", "ko": "Korean", "zh": "Chinese", "auto": "Auto-detect"}


def model_name() -> str:
    """The *.en models only know English; any other language needs the multilingual model of the same size."""
    m = cfg["model"]
    return m if cfg["language"] == "en" else m.removesuffix(".en")


def newer(tag: str, current: str) -> bool:
    def v(s):
        return tuple(int(x) for x in re.findall(r"\d+", s)[:3])
    return v(tag) > v(current)


def check_for_update():
    """Opt-in (check_updates). Only asks GitHub for the latest release tag; sends nothing about you."""
    import urllib.request
    try:
        req = urllib.request.Request(RELEASES_API, headers={"User-Agent": "SayCast"})
        with urllib.request.urlopen(req, timeout=10) as r:
            tag = json.load(r)["tag_name"]
        if newer(tag, VERSION):
            notify(f"SayCast {tag} is available: github.com/zedhand/SayCast/releases")
    except Exception as e:
        log(f"[update] check failed: {e}")


def parse_shortcuts(text: str) -> dict:
    """Settings box, one per line: 'phrase = what to send'."""
    out = {}
    for line in text.splitlines():
        k, _, v = line.partition("=")
        if k.strip() and v.strip():
            out[k.strip()] = v.strip()
    return out


def load_glossary() -> "re.Pattern | None":
    """Casing map from the bold terms in docs/*.md (acronyms like LoS, BtA, PBAoE).
    Whisper's prompt only fits ~220 tokens, so these are fixed after transcription instead.
    shortcut: fixes casing only, not misheard words; add those to 'replacements'."""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    stop = {"map", "mag", "rap", "ids", "the", "and", "for", "you", "not", "can", "has", "all", "any", "new", "old"}
    keep3 = {"LoS", "BtA", "BiS", "PuG", "SnD"}  # 3-letter mixed-case terms: most (HoW, CoW, MoD) are real words
    terms: dict = {}
    try:
        for name in ("wow-glossary-classic.md", "wow-acronyms-slang.md"):
            with open(os.path.join(base, "docs", name), encoding="utf-8") as f:
                for m in re.finditer(r"^\* \*\*([^*]+?):?\*\*", f.read(), re.M):
                    for t in re.split(r"\s+(?:/|or)\s+", m.group(1).strip().rstrip(":")):
                        t = t.strip()
                        mixed = any(c.isupper() for c in t[1:]) and any(c.islower() for c in t)
                        allcaps = t.isupper() and len(t) >= 3
                        if len(t) == 3 and mixed and t not in keep3:
                            continue
                        if re.fullmatch(r"[A-Za-z0-9']+", t) and (mixed or allcaps) and t.lower() not in stop:
                            terms.setdefault(t.lower(), t)
    except OSError:
        return None
    if not terms:
        return None
    pat = "|".join(re.escape(k) for k in sorted(terms, key=len, reverse=True))
    GLOSSARY.update(terms)
    return re.compile(rf"\b(?:{pat})\b", re.I)


GLOSSARY: dict = {}
GLOSSARY_RE = load_glossary()
# -----------------------------------------------------------------------------

user32 = ctypes.windll.user32
cfg = dict(DEFAULTS)
kb = keyboard.Controller()
ms = mouse.Controller()
held_mods: set = set()
click_point = None  # (x_fraction, y_fraction) of WoW's client area
audio_chunks: list = []
recording = False
press_time = 0.0
cancel_flag = threading.Event()
cancel_armed = threading.Event()
model_ready = threading.Event()
jobs: "queue.Queue[np.ndarray]" = queue.Queue(maxsize=1)
model = None
ptt = None
capture_cb = None  # when set, the next press is used to pick the talk button
tray: "pystray.Icon | None" = None
stream = None
paused = False
level = 0.0                      # latest mic peak 0..1, for the settings window meter
history: deque = deque(maxlen=30)  # (time, status, text)
ui_q: "queue.Queue" = queue.Queue()  # callables to run on the Tk thread
rec_timer = None
overlay = None
gui_root = None
settings_win = None


def log(msg: str):
    print(msg, flush=True)


# --------------------------------------------------------------- settings ----
def load_cfg():
    global ptt, click_point
    try:
        with open(CFG_FILE, encoding="utf-8") as f:
            for k, v in json.load(f).items():  # drops obsolete keys and wrong-typed values
                if k in DEFAULTS and _type_ok(DEFAULTS[k], v):
                    cfg[k] = v
                elif k in DEFAULTS:
                    log(f"[settings] ignoring bad value for '{k}': {v!r}")
    except FileNotFoundError:
        pass
    except Exception as e:
        log(f"[settings] couldn't read {CFG_FILE}: {e}")
    for key, lo, hi in (("cancel_window", 0, 5), ("max_record", 1, 120), ("min_hold", 0, 2), ("release_tail", 0, 1)):
        cfg[key] = min(max(cfg[key], lo), hi)  # a hand-edited 1e9 would make every send wait forever
    ptt = str_to_ptt(cfg["ptt"])
    try:
        with open(CLICK_FILE) as f:
            click_point = tuple(json.load(f))
    except Exception:
        pass


def _type_ok(default, v) -> bool:
    if default is None:  # "ptt": a string or unset
        return v is None or isinstance(v, str)
    if isinstance(default, dict):  # "replacements": text -> text only
        return isinstance(v, dict) and all(isinstance(a, str) and isinstance(b, str) for a, b in v.items())
    if isinstance(default, bool):
        return isinstance(v, bool)
    if isinstance(default, (int, float)):
        return isinstance(v, (int, float)) and not isinstance(v, bool)
    return isinstance(v, type(default))


_cfg_lock = threading.Lock()


def save_cfg():
    # write-then-rename so a crash mid-write can't leave a half-written settings file
    with _cfg_lock:
        tmp = CFG_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)
        os.replace(tmp, CFG_FILE)


def ptt_to_str(x) -> str:
    if isinstance(x, mouse.Button):
        return "mouse:" + x.name
    if isinstance(x, keyboard.Key):
        return "key:" + x.name
    if getattr(x, "vk", None) is not None:  # key_filter matches on vk, so keep it
        return f"vk:{x.vk}"
    return "char:" + x.char


def str_to_ptt(s):
    if not s:
        return None
    kind, _, val = s.partition(":")
    try:
        if kind == "mouse":
            return mouse.Button[val]
        if kind == "key":
            return keyboard.Key[val]
        if kind == "char":
            if len(val) != 1:
                raise ValueError(val)
            scan = ctypes.windll.user32.VkKeyScanW
            scan.argtypes = [ctypes.c_wchar]
            vk = scan(val) & 0xFF  # old saves: char-only keys had no vk
            return keyboard.KeyCode.from_vk(vk) if vk != 0xFF else None
        if kind == "vk":
            return keyboard.KeyCode.from_vk(int(val))
    except (KeyError, ValueError):
        pass
    log(f"[settings] unknown talk button '{s}', pick a new one from the tray menu")
    return None


# ------------------------------------------------------------ feedback ------
def beep(freq: int, ms_: int = 70):
    if cfg["beeps"]:
        threading.Thread(target=winsound.Beep, args=(freq, ms_), daemon=True).start()


def notify(msg: str):
    log(msg)
    try:
        if tray:
            tray.notify(msg, "SayCast")
    except Exception:
        pass


def set_status(state: str, tip: str):
    colors = {"idle": "#2ecc71", "rec": "#e74c3c", "busy": "#f39c12", "load": "#3498db"}
    if tray:
        tray.icon = logo(colors[state], 4)
        tray.title = f"SayCast {build_label()} - {tip}"


# ----------------------------------------------------------------- WoW ------
kernel32 = ctypes.windll.kernel32
kernel32.OpenProcess.restype = wt.HANDLE
kernel32.CloseHandle.argtypes = [wt.HANDLE]


def exe_name(pid: int) -> str:
    """Lower-case exe file name of a process, or '' if it can't be read."""
    h = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        n = wt.DWORD(1024)
        ok = kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n))
        return os.path.basename(buf.value).lower() if ok else ""
    finally:
        kernel32.CloseHandle(h)


def wow_is_foreground() -> bool:
    """Title must match AND the process must be a WoW exe (Wow.exe, WowClassic.exe...), so a browser
    tab or chat window titled 'World of Warcraft' never receives the text."""
    hwnd = user32.GetForegroundWindow()
    length = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    if cfg["window_title"].lower() not in buf.value.lower():
        return False
    pid = wt.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    exe = exe_name(pid.value)
    if exe.startswith("wow"):
        return True
    log(f"[not WoW] window title matches but the process is '{exe or 'unknown'}'")
    return False


def wow_client_rect():
    """Screen-space (left, top, width, height) of the foreground window's client area."""
    hwnd = user32.GetForegroundWindow()
    rect = wt.RECT()
    user32.GetClientRect(hwnd, ctypes.byref(rect))
    origin = wt.POINT(0, 0)
    user32.ClientToScreen(hwnd, ctypes.byref(origin))
    return origin.x, origin.y, rect.right, rect.bottom


def calibrate_click():
    """Save the mouse position as a fraction of WoW's window so it survives moving/resizing."""
    global click_point
    if not wow_is_foreground():
        notify("Focus WoW first, then hover the chat line and press Ctrl+Alt+C")
        return
    left, top, w, h = wow_client_rect()
    x, y = ms.position
    if w <= 0 or h <= 0 or not (left <= x < left + w and top <= y < top + h):
        notify("Mouse isn't over the WoW window")
        return
    click_point = ((x - left) / w, (y - top) / h)
    with open(CLICK_FILE, "w") as f:
        json.dump(click_point, f)
    notify(f"Chat line saved ({click_point[0]:.3f}, {click_point[1]:.3f})")


def click_chat_line():
    left, top, w, h = wow_client_rect()
    target = (int(left + click_point[0] * w), int(top + click_point[1] * h))
    old = ms.position
    ms.position = target
    time.sleep(0.03)
    ms.click(mouse.Button.left)
    time.sleep(0.05)
    ms.position = old


def tap(key):
    kb.press(key)
    kb.release(key)


def split_channel(text: str):
    """'/p hello there' -> ('/p', 'hello there'); '/w Bob hi' -> ('/w Bob', 'hi'); no body -> (None, text)."""
    if not text.startswith("/") or text.split(" ")[0].lower() in ONE_STEP:
        return None, text
    k = 2 if text.split(" ")[0].lower() in ("/w", "/whisper") else 1  # a whisper's first part includes the name
    parts = text.split(" ", k)
    if len(parts) > k and parts[k].strip():
        return " ".join(parts[:k]), parts[k]
    return None, text


def practice_steps(text: str) -> str:
    """What send_to_chat would type, for practice mode: '/g  +  hello' (channel step, then text step)."""
    channel, body = split_channel(text)
    return f"{channel}  +  {body}" if channel else text


def send_to_chat(text: str) -> bool:
    """Types the line into WoW chat. False if it could not be sent (the caller must not say 'Sent')."""
    focus = cfg["chat_focus"]
    if focus == "click" and not click_point:
        notify("Click mode is on but not set up: hover the chat line, press Ctrl+Alt+C")
        beep(330, 150)
        return False
    old_clip = None
    try:
        old_clip = pyperclip.paste()
    except Exception:
        pass
    def open_chat(how):
        if how == "enter":
            tap(keyboard.Key.enter)
        elif how == "click":
            click_chat_line()
        time.sleep(0.08)

    def paste(s):
        pyperclip.copy(s)
        time.sleep(0.03)
        with kb.pressed(keyboard.Key.ctrl):
            tap("v")
        time.sleep(0.08)

    try:
        # "/p hello" is two sends: first the channel ("/p" + Enter, which sends no message and closes the
        # box), then reopen chat and send the text. Plain text is just open, paste, Enter.
        channel, body = split_channel(text)
        if channel and body.lstrip().startswith("/"):  # last line of defence: clean() already blocks this
            log("[not sent] message body would be a slash command")
            return False
        open_chat(focus)
        paste(channel or text)
        tap(keyboard.Key.enter)
        time.sleep(0.15 if channel else 0.1)
        if channel:
            if not wow_is_foreground():
                log("[not sent] WoW lost focus after switching channel")
                return False
            open_chat("click" if focus == "click" else "enter")  # "I open chat myself" can't help on the 2nd open
            paste(body)
            tap(keyboard.Key.enter)
            time.sleep(0.1)
        return True
    finally:  # shortcut: restores text only; a copied image/file is not kept
        if old_clip is not None:
            pyperclip.copy(old_clip)


# ------------------------------------------------------------ recording -----
def audio_callback(indata, frames, t, status):
    global level
    level = float(np.abs(indata).max())
    if recording:
        audio_chunks.append(indata[:, 0].copy())


def start_recording():
    global recording, press_time, rec_timer
    if recording:
        return  # key auto-repeat while held
    if paused:
        show("Voice is paused", "#aaaaaa", 1200)
        beep(330, 150)
        return
    if not model_ready.is_set():
        show("Still loading the speech model...", "#5dade2", 1500)
        beep(330, 150)
        return
    try:
        if not stream:  # mic is only open while talking (or while Settings shows the level meter)
            open_stream()
    except Exception as e:
        notify(f"Can't open the microphone: {e}")
        beep(330, 150)
        return
    audio_chunks.clear()
    press_time = time.time()
    recording = True
    cancel_flag.set()  # a new press also cancels anything still waiting to send
    rec_timer = threading.Timer(cfg["max_record"], stop_recording)
    rec_timer.daemon = True
    rec_timer.start()
    set_status("rec", "listening")
    show("Listening...", "#ff6b6b")
    beep(880, 50)


def stop_recording(tail: bool = False):
    global recording
    if rec_timer:
        rec_timer.cancel()
    if not recording:
        return
    if tail and cfg["release_tail"] > 0:
        time.sleep(cfg["release_tail"])  # still recording: catches the end of the last word
    recording = False
    if not (settings_win is not None and settings_win.winfo_exists()):
        close_stream()
    if time.time() - press_time < cfg["min_hold"] or not audio_chunks:
        set_status("idle", "ready")
        show(None)
        return
    audio = np.concatenate(audio_chunks)
    if cfg["beeps"]:
        audio = audio[int(0.12 * SAMPLE_RATE):]  # don't transcribe our own start beep
    try:
        jobs.put_nowait(audio)
        set_status("busy", "transcribing")
        show("Transcribing...", "#f5b041")
    except queue.Full:
        log("[skip] still processing the previous message")
        show("Still sending the last message", "#ff6b6b", 1500)  # else "Listening..." would stay on screen


ptt_held = False  # key auto-repeat sends many "down"s; only the first counts (matters for toggle mode)


def ptt_down():
    global ptt_held
    if ptt_held:
        return
    ptt_held = True
    if cfg["mode"] == "toggle":
        stop_recording(tail=True) if recording else start_recording()
    else:
        start_recording()


def ptt_up():
    global ptt_held
    ptt_held = False
    if cfg["mode"] != "toggle":
        stop_recording(tail=True)


def note(status: str, text: str):
    history.append((time.strftime("%H:%M:%S"), status, text))


def clean(text: str) -> "str | None":
    text = re.sub(r"\s+", " ", text.replace("|", ""))  # '|' starts WoW colour/link codes; never speech
    text = "".join(c for c in text if unicodedata.category(c) not in ("Cc", "Cf")).strip()  # no NUL / RTL tricks
    if not text or text.lower() in HALLUCINATIONS:
        return None
    # Whisper can parrot its vocab hint on noise; a hint-only result isn't speech.
    if len(text) > 12 and text.lower().rstrip(".") in (VOCAB + " " + cfg["extra_vocab"]).lower():
        return None
    if GLOSSARY_RE:
        text = GLOSSARY_RE.sub(lambda m: GLOSSARY[m.group(0).lower()], text)
    for heard, written in {**REPLACEMENTS, **cfg["replacements"]}.items():
        text = re.sub(rf"\b{re.escape(heard)}\b", written, text, flags=re.I)
    m = CHANNEL_RE.match(text)  # "slash party don't pull" -> "/p don't pull"
    if m:
        cmd, rest = CHANNELS[m.group(1).lower()], m.group(2).strip()
        if cmd == "/w":  # a whisper needs a name; Whisper often writes "Bob, hello"
            rest = re.sub(r"^(\w+)[,.:;]\s*", r"\1 ", rest)
            if not re.match(r"\w", rest):
                log("[not sent] whisper needs a name")
                return None
        if cmd in ONE_STEP and not rest:
            log("[not sent] an emote needs some text")
            return None
        text = f"{cmd} {rest}".rstrip()  # channel only ("slash guild") just switches the chat box; no message is sent
    if text.startswith("/"):
        cmd = text.split(" ", 1)[0].lower()
        if cmd not in ALLOWED_SLASH:
            log(f"[blocked] slash command not allowed: {cmd}")
            return None
        channel, body = split_channel(text)
        if channel and body.lstrip().startswith("/"):  # the body is sent as its own chat line, so it must not be a command
            log("[blocked] the message after the channel starts with '/'")
            return None
    if len(text) > MAX_CHARS:
        log(f"[trim] {len(text)} chars -> {MAX_CHARS}")
        text = text[:MAX_CHARS]
        cut = text.rfind(" ")
        text = (text[:cut] if cut > MAX_CHARS * 0.8 else text).rstrip()  # prefer ending on a whole word
    return text


def worker():
    while True:
        audio = jobs.get()
        try:
            prompt = (VOCAB + " " + cfg["extra_vocab"]).strip()
            segments, _ = model.transcribe(audio, language=None if cfg["language"] == "auto" else cfg["language"],
                                           vad_filter=True, beam_size=1,
                                           condition_on_previous_text=False, initial_prompt=prompt)
            text = clean(" ".join(s.text for s in segments))
            if not text:
                log("[nothing heard]")
                show("Didn't catch that", "#aaaaaa", 1500)
                beep(330, 100)
                continue
            log(f"> {text}")

            cancel_flag.clear()
            if cfg["cancel_window"] > 0:
                show(f"{text}\n(sending - press Esc or the talk button to cancel)", "#f5b041",
                     int(cfg["cancel_window"] * 1000) + 300)
                cancel_armed.set()  # while armed, Esc is swallowed so WoW never sees it
                try:
                    cancelled = cancel_flag.wait(cfg["cancel_window"])
                finally:
                    cancel_armed.clear()
                if cancelled:
                    log("[cancelled]")
                    note("cancelled", text)
                    show("Cancelled", "#ff6b6b", 1200)
                    beep(330, 100)
                    continue
            if cfg["practice"]:  # show exactly what would be typed; touch no keys, so it works anywhere
                steps = practice_steps(text)
                log(f"[practice] would type: {steps}")
                note("practice (not typed)", text)
                show(f"PRACTICE MODE, nothing typed:\n{steps}", "#5dade2", 3500)
                beep(1000, 50)
                continue
            if not wow_is_foreground():
                log("[not sent] WoW isn't the active window")
                note("not sent (WoW not active)", text)
                show("Not sent: WoW isn't the active window", "#ff6b6b", 2000)
                beep(330, 150)
                continue
            if not send_to_chat(text):
                note("not sent", text)
                show("Not sent (see the log)", "#ff6b6b", 2000)
                beep(330, 150)
                continue
            note("sent", text)
            show(f"Sent: {text}", "#58d68d", 1500)
            beep(1320, 50)
        except Exception as e:
            log(f"[error] {e}")
            beep(220, 200)
        finally:
            jobs.task_done()
            set_status("idle", "ready")


CUDA_DIR = os.path.join(APPDIR, "cuda")
CUDA_PACKAGES = ["nvidia-cuda-runtime-cu12", "nvidia-cublas-cu12", "nvidia-cudnn-cu12"]


def cuda_dll_dirs() -> list:
    out = []
    for root, _, files in os.walk(CUDA_DIR):
        if any(f.lower().endswith(".dll") for f in files):
            out.append(root)
    return out


def add_cuda_to_path():
    for d in cuda_dll_dirs():
        os.add_dll_directory(d)
        if d not in os.environ["PATH"]:
            os.environ["PATH"] = d + os.pathsep + os.environ["PATH"]


def cuda_ready() -> bool:
    names = {f.lower() for d in cuda_dll_dirs() for f in os.listdir(d)}
    return {"cublas64_12.dll", "cudart64_12.dll"} <= names and any(n.startswith("cudnn") for n in names)


def download_cuda_libs():
    """One-time download of NVIDIA's CUDA 12 runtime DLLs (about 1 GB) from PyPI into %APPDATA%."""
    import tempfile
    import urllib.request
    import zipfile
    from urllib.parse import urlparse
    for pkg in CUDA_PACKAGES:
        with urllib.request.urlopen(f"https://pypi.org/pypi/{pkg}/json", timeout=30) as r:
            releases = json.load(r)["releases"]
        # newest release that actually has a Windows wheel (cublas's latest is Linux-only)
        wheel = next(u for v in sorted((v for v in releases if re.fullmatch(r"[\d.]+", v)),
                                       key=lambda v: [int(x) for x in v.split(".")], reverse=True)
                     for u in releases[v] if u["filename"].endswith("win_amd64.whl"))
        url = urlparse(wheel["url"])
        if url.scheme != "https" or url.hostname != "files.pythonhosted.org":  # PyPI's file host only
            raise RuntimeError(f"{pkg}: unexpected download address {wheel['url']}")
        tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".whl")
        try:
            got, last, digest = 0, -1, hashlib.sha256()
            with tmp, urllib.request.urlopen(wheel["url"], timeout=60) as req:
                while chunk := req.read(1 << 20):
                    tmp.write(chunk)
                    digest.update(chunk)
                    got += len(chunk)
                    pct = got * 100 // max(1, wheel["size"])
                    if pct // 5 != last:
                        last = pct // 5
                        show(f"Downloading GPU libraries ({pkg.split('-')[1]}): {pct}%", "#5dade2")
            if digest.hexdigest() != wheel["digests"]["sha256"]:
                raise RuntimeError(f"{pkg} download is corrupt (checksum mismatch)")
            with zipfile.ZipFile(tmp.name) as z:
                for m in z.namelist():
                    if m.lower().endswith(".dll") and "/bin/" in m:
                        z.extract(m, CUDA_DIR)
        finally:
            os.remove(tmp.name)


def fetch_model(name: str) -> str:
    """Download the model (or reuse the cached copy) showing a percentage on the overlay."""
    import huggingface_hub
    from faster_whisper.utils import _MODELS
    from tqdm.auto import tqdm
    last = [-1]

    class Progress(tqdm):
        def update(self, n=1):
            r = super().update(n)
            if self.total and self.total > 5_000_000:  # the big model file, not the small ones
                pct = int(self.n * 100 // self.total)
                if pct != last[0]:
                    last[0] = pct
                    set_status("load", f"downloading speech model {pct}%")
                    show(f"Downloading speech model: {pct}%", "#5dade2")
            return r

    return huggingface_hub.snapshot_download(
        _MODELS.get(name, name), tqdm_class=Progress,
        allow_patterns=["config.json", "preprocessor_config.json", "model.bin", "tokenizer.json", "vocabulary.*"])


load_gen = 0


def stub_av():
    """The exe is built without PyAV/ffmpeg (about 67 MB). faster-whisper imports it at load time but only uses
    it to decode audio *files*; SayCast hands it audio from memory, so an empty stand-in module is enough."""
    if importlib.util.find_spec("av") is None:
        sys.modules["av"] = types.ModuleType("av")


def modelcheck():
    """--modelcheck: load the default model and transcribe 2 s of silence, then exit. Verifies a built exe
    end to end without starting the tray, input hooks or microphone."""
    try:
        stub_av()
        from faster_whisper import WhisperModel
        m = WhisperModel(fetch_model("small.en"), device="cpu", compute_type="int8")
        list(m.transcribe(np.zeros(2 * SAMPLE_RATE, dtype="float32"), language="en", vad_filter=True, beam_size=1)[0])
        print("modelcheck ok")
    except Exception as e:
        print(f"modelcheck FAILED: {e!r}")
        sys.exit(1)


def reload_model():
    """(Re)load the speech model on a background thread. GPU falls back to CPU on any failure."""
    global load_gen
    load_gen += 1
    gen = load_gen  # a newer reload makes this one stale; stale loads must not replace the model
    model_ready.clear()

    def run():
        global model
        try:
            set_status("load", "loading speech model (first run downloads ~500 MB)")
            show("Loading speech model...", "#5dade2")
            device = cfg["device"]
            if device == "cuda":
                if not cuda_ready():
                    download_cuda_libs()
                add_cuda_to_path()
            stub_av()
            from faster_whisper import WhisperModel
            path = fetch_model(model_name())
            show("Loading speech model...", "#5dade2")
            try:
                m = WhisperModel(path, device=device,
                                 compute_type="float16" if device == "cuda" else "int8")
            except Exception as e:
                if device != "cuda" or gen != load_gen:
                    raise
                log(f"[gpu] failed, falling back to CPU: {e}")
                notify(f"GPU unavailable ({e}). Using CPU instead.")
                setcfg("device", "cpu")
                m = WhisperModel(path, device="cpu", compute_type="int8")
            if gen != load_gen:
                return
            model = m
            model_ready.set()
            set_status("idle", "ready")
            show(f"Ready ({cfg['device'].upper()}, {model_name()})", "#58d68d", 2000)
            beep(660, 80)
            beep(990, 120)
            if ptt:
                log(f"Ready. Hold {cfg['ptt']} to talk.")
        except Exception as e:
            if gen == load_gen:
                log(f"[error] model failed to load: {e}")
                notify(f"Model failed to load: {e}")
    threading.Thread(target=run, daemon=True).start()


# ------------------------------------------------------------- listeners ----
def finish_capture(x):
    global ptt, capture_cb
    capture_cb = None
    if x is None:
        show("Cancelled, talk button unchanged", "#aaaaaa", 1500)
        return
    ptt = x
    cfg["ptt"] = ptt_to_str(x)
    save_cfg()
    show(f"Talk button set to {cfg['ptt']}", "#58d68d", 2500)
    notify(f"Talk button set to {cfg['ptt']}. Unbind it in WoW if WoW uses it.")


def hand_off_capture(x):
    """Picking a new talk button must NOT run inside the input hook. pynput calls on_click synchronously from the
    mouse hook, and picking saves settings and pops a tray notification (a cross-process call into Explorer).
    While a hook callback is busy Windows delivers no mouse or key input to ANY program, so a slow or stuck
    call there freezes the whole desktop's mouse. Do the work on a separate thread instead."""
    global capture_cb
    cb, capture_cb = capture_cb, None
    if cb:
        threading.Thread(target=cb, args=(x,), daemon=True).start()


def on_click(x, y, button, pressed):
    if capture_cb and pressed and button not in (mouse.Button.left, mouse.Button.right):
        hand_off_capture(button)
    # the talk button itself is handled (and swallowed) in mouse_filter below


mouse_listener = kb_listener = None
hook_q: "queue.SimpleQueue[bool]" = queue.SimpleQueue()
press_mode: dict = {}  # (device, id) -> "swallow" | "pass" for the physical press in progress


def route(ident, is_talk: bool, down: bool) -> bool:
    """True = swallow this event. Decided once when a press starts and kept until its release (key auto-repeat
    included), so Windows sees a whole press or none of it. A half-seen press leaves the button stuck down and
    clicks stop working, e.g. when the press that PICKS the talk button is still held after the pick."""
    mode = press_mode.get(ident)
    if down and mode is None:
        mode = press_mode[ident] = ("swallow" if (is_talk and not capture_cb) else "pass", time.monotonic())
    if not down:
        press_mode.pop(ident, None)
    return bool(mode) and mode[0] == "swallow"


MAGIC = 0x53415943  # "SAYC": tags the release events we inject ourselves so our own hook ignores them


def talk_vk():
    """Virtual-key code of the talk button as GetAsyncKeyState sees it, or None."""
    if isinstance(ptt, mouse.Button):
        return {mouse.Button.x1: 5, mouse.Button.x2: 6, mouse.Button.middle: 4}.get(ptt)
    return getattr(ptt, "vk", None) or getattr(getattr(ptt, "value", None), "vk", None)


def release_talk_button():
    """If Windows thinks the talk button is held down, send the missing release. Used on exit and by the watchdog."""
    try:
        vk = talk_vk()
        if vk and user32.GetAsyncKeyState(vk) < 0:
            if isinstance(ptt, mouse.Button):
                up, data = {5: (0x100, 1), 6: (0x100, 2), 4: (0x40, 0)}[vk]  # XUP / MIDDLEUP
                user32.mouse_event(up, 0, 0, data, MAGIC)
            else:
                user32.keybd_event(vk, 0, 2, MAGIC)  # KEYEVENTF_KEYUP
            return True
    except Exception as e:
        log(f"[heal] couldn't release the talk button: {e}")
    return False


def watchdog_tick(suspect: int) -> int:
    """One check of the stuck-button watchdog; returns the new 'suspicious in a row' count. If Windows says the
    talk button is down but no press of it is in progress, that is a stuck button: release it after ~0.75 s."""
    vk = talk_vk()
    ident = ("m", ptt) if isinstance(ptt, mouse.Button) else ("k", vk)
    entry = press_mode.get(ident)
    if entry and time.monotonic() - entry[1] > cfg["max_record"] + 5:
        press_mode.pop(ident, None)  # a release we never saw: don't let it hide a stuck button forever
        entry = None
    if vk and not entry and user32.GetAsyncKeyState(vk) < 0:
        suspect += 1
        if suspect >= 3:
            if release_talk_button():
                log("[heal] the talk button was stuck down in Windows; released it")
            return 0
        return suspect
    return 0


def stuck_watchdog():
    suspect = 0
    while True:
        time.sleep(0.25)
        try:
            suspect = watchdog_tick(suspect)
        except Exception as e:
            log(f"[heal] watchdog error: {e}")


def hook_worker():
    """The OS input hook must return fast (about 300 ms or Windows drops it), so presses are queued here."""
    while True:
        try:
            ptt_down() if hook_q.get() else ptt_up()
        except Exception as e:
            log(f"[error] talk button handler: {e}")


def mouse_filter(msg, data):
    """Runs inside the OS hook: take the talk button for ourselves so WoW never sees it."""
    if getattr(data, "dwExtraInfo", 0) == MAGIC:  # our own injected release: always let it through
        return True
    btn = None
    if msg in (0x20B, 0x20C):  # WM_XBUTTONDOWN/UP
        btn = {1: mouse.Button.x1, 2: mouse.Button.x2}.get((data.mouseData >> 16) & 0xFFFF)
    elif msg in (0x207, 0x208):  # WM_MBUTTONDOWN/UP
        btn = mouse.Button.middle
    if btn is not None:
        down = msg in (0x20B, 0x207)
        stamp = getattr(data, "time", None)  # when Windows created the event (ms since boot)
        if stamp is not None and btn == ptt:
            lag = (kernel32.GetTickCount() - stamp) & 0xFFFFFFFF
            if 150 < lag < 0x7FFFFFFF:  # a "negative" lag is just clock resolution
                log(f"[hook] slow input hook: the talk button event reached us {lag} ms late")
        if route(("m", btn), btn == ptt, down):
            hook_q.put(down)
            mouse_listener.suppress_event()
    return True


def key_filter(msg, data):
    """Swallow the talk key, and Esc while the cancel window is open, so WoW never sees them."""
    if msg not in (0x100, 0x101, 0x104, 0x105) or getattr(data, "dwExtraInfo", 0) == MAGIC:  # key down/up (+ sys)
        return True
    down = msg in (0x100, 0x104)
    if down and data.vkCode == PANIC_VK and panic_pressed(data.vkCode):  # panic key: hooks off, input is yours
        threading.Thread(target=panic, daemon=True).start()
        return True
    if data.vkCode == 0x1B:  # Esc cancels a pending send, but only if it was pressed while the window was open
        if route(("k", 0x1B), cancel_armed.is_set(), down):
            if down:
                cancel_flag.set()
            kb_listener.suppress_event()
        return True
    vk = getattr(ptt, "vk", None) or getattr(getattr(ptt, "value", None), "vk", None)
    if route(("k", data.vkCode), vk is not None and data.vkCode == vk, down):
        hook_q.put(down)
        kb_listener.suppress_event()
    return True


CTRL_KEYS = {keyboard.Key.ctrl, keyboard.Key.ctrl_l, keyboard.Key.ctrl_r}
ALT_KEYS = {keyboard.Key.alt, keyboard.Key.alt_l, keyboard.Key.alt_r, keyboard.Key.alt_gr}


def is_calibrate_key(key) -> bool:
    if not (held_mods & CTRL_KEYS and held_mods & ALT_KEYS):
        return False
    vk = getattr(key, "vk", None)
    return vk == ord(CALIBRATE_KEY.upper()) or getattr(key, "char", None) == CALIBRATE_KEY


def on_key_press(key):
    if key in CTRL_KEYS or key in ALT_KEYS:
        held_mods.add(key)
    if capture_cb:
        hand_off_capture(None if key == keyboard.Key.esc else key)
        return
    if is_calibrate_key(key):
        threading.Thread(target=calibrate_click, daemon=True).start()  # it notifies/saves: keep it out of the hook


def on_key_release(key):
    held_mods.discard(key)


# ------------------------------------------------------------------- GUI ----
def theme() -> dict:
    return THEMES.get(cfg["theme"], THEMES[DEFAULT_THEME])


def load_pixel_font():
    """Register the bundled Press Start 2P font (SIL OFL) for this process only."""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    path = os.path.join(base, "assets", "PressStart2P-Regular.ttf")
    if os.path.exists(path):
        ctypes.windll.gdi32.AddFontResourceExW(path, 0x10, 0)  # FR_PRIVATE


def style_titlebar(w, T):
    """Colour the native title bar/border to match the theme (Windows 10 20H1+ dark mode, Windows 11 colours)."""
    def colorref(hexcol):
        r, g, b = (int(hexcol[i:i + 2], 16) for i in (1, 3, 5))
        return r | g << 8 | b << 16
    try:
        w.update_idletasks()
        hwnd = user32.GetParent(w.winfo_id()) or w.winfo_id()
        dwm = ctypes.windll.dwmapi
        r, g, b = (int(T["bg"][i:i + 2], 16) for i in (1, 3, 5))
        dark = ctypes.c_int(1 if (r * 299 + g * 587 + b * 114) / 1000 < 128 else 0)
        dwm.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark), 4)  # dark caption buttons
        for attr, col in ((35, T["panel"] if T["pixel"] else T["bg"]),  # caption
                          (36, T["accent"] if T["pixel"] else T["fg"]),  # caption text
                          (34, T["accent"] if T["pixel"] else T["edge"])):  # window border
            c = ctypes.c_int(colorref(col))
            dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(c), 4)
    except Exception as e:
        log(f"[theme] title bar styling unavailable: {e}")


def apply_style(root, T):
    s = ttk.Style(root)
    s.theme_use("clam")
    font = (T["font"], T["size"])
    b = T["border"]
    field_fg = T.get("field_fg", T["fg"])
    s.configure(".", background=T["bg"], foreground=T["fg"], font=font, bordercolor=T["edge"],
                lightcolor=T["bg"], darkcolor=T["bg"], troughcolor=T["field"], focuscolor=T["bg"])
    s.configure("TButton", background=T["panel"], foreground=T["fg"], borderwidth=b, relief="solid",
                padding=(10, 5), bordercolor=T["edge"], lightcolor=T["panel"], darkcolor=T["panel"])
    s.map("TButton", background=[("active", T["accent"])], foreground=[("active", T["on_accent"])],
          bordercolor=[("active", T["accent"])])
    s.configure("TCombobox", fieldbackground=T["field"], background=T["panel"], foreground=field_fg,
                arrowcolor=T["accent"], bordercolor=T["edge"], lightcolor=T["field"], darkcolor=T["field"],
                selectbackground=T["field"], selectforeground=field_fg, borderwidth=b)
    s.map("TCombobox", fieldbackground=[("readonly", T["field"])], foreground=[("readonly", field_fg)],
          selectbackground=[("readonly", T["field"])], selectforeground=[("readonly", field_fg)],
          bordercolor=[("focus", T["accent"])])
    s.configure("TSpinbox", fieldbackground=T["field"], foreground=field_fg, arrowcolor=T["accent"],
                bordercolor=T["edge"], background=T["panel"], borderwidth=b)
    s.configure("TCheckbutton", background=T["bg"], foreground=T["fg"], indicatorbackground=T["field"],
                indicatorforeground=T["on_accent"], bordercolor=T["edge"], indicatormargin=4)
    s.map("TCheckbutton", indicatorbackground=[("selected", T["accent"])],
          background=[("active", T["bg"])], foreground=[("active", T["accent"])])
    s.configure("Horizontal.TProgressbar", troughcolor=T["field"], background=T["accent"],
                bordercolor=T["edge"], lightcolor=T["accent"], darkcolor=T["accent"])
    s.configure("Title.TLabel", font=(T["font"], int(T["size"] * (2 if T["pixel"] else 1.8)), "bold"),
                foreground=T["accent"])
    root.option_add("*TCombobox.font", font)
    root.option_add("*TSpinbox.font", font)
    s.configure("Head.TLabel", font=(T["font"], int(T["size"] * (1.3 if T["pixel"] else 1.15)), "bold"),
                foreground=T["accent"])
    s.configure("Dim.TLabel", foreground=T["dim"])
    root.option_add("*TCombobox*Listbox.background", T["field"])
    root.option_add("*TCombobox*Listbox.foreground", field_fg)
    root.option_add("*TCombobox*Listbox.selectBackground", T["accent"])
    root.option_add("*TCombobox*Listbox.selectForeground", T["on_accent"])
    root.option_add("*TCombobox*Listbox.font", font)


class Overlay:
    """Small click-through, never-focused text box so you can see status without sound."""

    def __init__(self, root):
        self.w = tk.Toplevel(root)
        self.w.overrideredirect(True)
        self.w.attributes("-topmost", True, "-alpha", 0.92)
        self.frame = tk.Frame(self.w)
        self.frame.pack()
        self.lbl = tk.Label(self.frame, text="", padx=18, pady=8, wraplength=900, justify="center")
        self.lbl.pack(padx=2, pady=2)
        self.restyle()
        self.job = None
        self.w.update_idletasks()
        hwnd = user32.GetParent(self.w.winfo_id()) or self.w.winfo_id()
        # NOACTIVATE | TOOLWINDOW | TRANSPARENT(click-through): must never steal focus from WoW
        user32.SetWindowLongW(hwnd, -20, user32.GetWindowLongW(hwnd, -20) | 0x08000000 | 0x80 | 0x20)
        self.w.withdraw()

    def restyle(self):
        T = theme()
        px = T["border"] if T["pixel"] else 1
        self.frame.config(bg=T["accent"])
        self.lbl.config(bg=T["panel"] if T["pixel"] else "#1b1b24", fg=T["fg"],
                        font=(T["font"], T["size"] - (4 if T["pixel"] else -6), "bold" if not T["pixel"] else "normal"))
        self.lbl.pack_configure(padx=px, pady=px)

    def show(self, text, color, ms):
        if self.job:
            self.w.after_cancel(self.job)
            self.job = None
        if text is None:
            self.w.withdraw()
            return
        self.lbl.config(text=text, fg=color)
        self.w.update_idletasks()
        x = (self.w.winfo_screenwidth() - self.w.winfo_reqwidth()) // 2
        self.w.geometry(f"+{x}+60")
        self.w.deiconify()
        if ms:
            self.job = self.w.after(ms, self.w.withdraw)


def show(text, color="#ffffff", ms=0):
    """Thread-safe overlay message; show(None) hides it."""
    if cfg["overlay"] or text is None:
        ui_q.put(lambda: overlay and overlay.show(text, color, ms))


def setcfg(key, value):
    cfg[key] = value
    save_cfg()


def input_devices() -> list:
    try:
        devs = sd.query_devices()
        idx = sd.query_hostapis(sd.default.hostapi)["devices"]
        return [devs[i]["name"] for i in idx if devs[i]["max_input_channels"] > 0]
    except Exception:
        return []


_stream_lock = threading.Lock()


def close_stream():
    global stream, level
    with _stream_lock:
        if stream:
            try:
                stream.close()
            except Exception:
                pass
            stream = None
        level = 0.0


def open_stream():
    global stream
    with _stream_lock:
        if stream:
            try:
                stream.close()
            except Exception:
                pass
            stream = None
        _open_stream_locked()


def _open_stream_locked():
    global stream
    dev = None
    if cfg["mic"]:
        for i, d in enumerate(sd.query_devices()):
            if d["name"] == cfg["mic"] and d["max_input_channels"] > 0:
                dev = i
                break
    stream = sd.InputStream(device=dev, samplerate=SAMPLE_RATE, channels=1, dtype="float32",
                            callback=audio_callback)
    stream.start()


FOCUS_LABELS = {"enter": "Press Enter",
                "click": "Click saved spot",
                "none": "I open chat"}
MODE_LABELS = {"hold": "Hold to talk", "toggle": "Press to start, again to stop"}
MODELS = ["tiny.en", "base.en", "small.en", "medium.en", "large-v3-turbo"]


def open_settings_window():
    global settings_win
    root = gui_root
    if settings_win is not None and settings_win.winfo_exists():
        settings_win.deiconify()
        settings_win.lift()
        settings_win.focus_force()
        return
    T = theme()
    apply_style(root, T)
    K = 0.66 if T["pixel"] else 1.0  # the pixel font is much wider, so use narrower fields

    def cwid(n):
        return max(8, int(n * K))
    w = settings_win = tk.Toplevel(root)
    w.title(f"SayCast {build_label()}")
    w.resizable(False, False)
    w.configure(bg=T["bg"])
    style_titlebar(w, T)
    try:
        w._icon = ImageTk.PhotoImage(logo(None, 4))
        w.iconphoto(True, w._icon)
    except Exception:
        pass
    head = ttk.Frame(w, padding=(12, 6, 12, 0))
    head.pack(fill="x")
    w._logo = ImageTk.PhotoImage(logo(None, 2))
    ttk.Label(head, image=w._logo).pack(side="left", padx=(0, 8))
    ttk.Label(head, text="SAYCAST" if T["pixel"] else "SayCast", style="Head.TLabel").pack(side="left")
    tk.Frame(w, height=T["border"], bg=T["accent"]).pack(fill="x", padx=12, pady=(6, 0))
    f = ttk.Frame(w, padding=(12, 8, 12, 10))
    f.pack()
    r = [0]
    field_kw = dict(bg=T["field"], fg=T.get("field_fg", T["fg"]), relief="flat", font=(T["font"], T["size"]),
                    highlightthickness=T["border"], highlightbackground=T["edge"],
                    highlightcolor=T["accent"], selectbackground=T["accent"],
                    selectforeground=T["on_accent"])

    def row(label, widget):  # full-width row
        ttk.Label(f, text=label).grid(row=r[0], column=0, sticky="w", pady=2, padx=(0, 10))
        widget.grid(row=r[0], column=1, columnspan=3, sticky="ew", pady=2)
        r[0] += 1

    def pair(label_a, widget_a, label_b, widget_b):  # two settings side by side
        ttk.Label(f, text=label_a).grid(row=r[0], column=0, sticky="w", pady=2, padx=(0, 10))
        widget_a.grid(row=r[0], column=1, sticky="ew", pady=2, padx=(0, 18))
        ttk.Label(f, text=label_b).grid(row=r[0], column=2, sticky="w", pady=2, padx=(0, 10))
        widget_b.grid(row=r[0], column=3, sticky="ew", pady=2)
        r[0] += 1

    def combo(key, labels, width=None):
        inv = {v: k for k, v in labels.items()}
        c = ttk.Combobox(f, state="readonly", width=width or cwid(26), values=list(labels.values()))
        c.set(labels.get(cfg[key], cfg[key]))
        c.bind("<<ComboboxSelected>>", lambda e: setcfg(key, inv[c.get()]))
        return c

    def check(text, value, command):
        v = tk.BooleanVar(value=value)
        return ttk.Checkbutton(f, text=text, variable=v, command=lambda: command(v.get())), v

    def spin(key, hi, step):  # number box that ignores typed text which isn't a number
        sb = ttk.Spinbox(f, from_=0, to=hi, increment=step, width=6)

        def changed():
            try:
                setcfg(key, max(0.0, min(float(hi), float(sb.get()))))
            except ValueError:
                pass
        sb.config(command=changed)
        sb.set(cfg[key])
        return sb

    pf = ttk.Frame(f)  # talk button: current key + change button
    ptt_lbl = ttk.Label(pf, text="", style="Head.TLabel", width=11)
    ptt_lbl.pack(side="left")
    ttk.Button(pf, text="Change...", command=change_ptt).pack(side="left")

    theme_labels = {k: v["label"] for k, v in THEMES.items()}

    def theme_changed(e):
        set_theme({v: k for k, v in theme_labels.items()}[th.get()])
    th = ttk.Combobox(f, state="readonly", width=cwid(26), values=list(theme_labels.values()))
    th.set(theme_labels.get(cfg["theme"], theme_labels[DEFAULT_THEME]))
    th.bind("<<ComboboxSelected>>", theme_changed)
    pair("Talk button", pf, "Theme", th)
    pair("How it works", combo("mode", MODE_LABELS), "Open chat by", combo("chat_focus", FOCUS_LABELS))

    try:
        if not stream:
            open_stream()  # feeds the level meter while this window is open
    except Exception as ex:
        notify(f"Can't open the microphone: {ex}")
    mics = ["(Windows default)"] + input_devices()
    mic = ttk.Combobox(f, state="readonly", width=cwid(60), values=mics)
    mic.set(cfg["mic"] or mics[0])

    def mic_changed(e):
        setcfg("mic", "" if mic.get() == mics[0] else mic.get())
        try:
            open_stream()
        except Exception as ex:
            notify(f"Can't open that microphone: {ex}")
    mic.bind("<<ComboboxSelected>>", mic_changed)
    row("Microphone", mic)
    meter = ttk.Progressbar(f, maximum=100, length=200)
    row("Mic level", meter)

    model = ttk.Combobox(f, state="readonly", width=cwid(26), values=MODELS)
    model.set(cfg["model"])
    model.bind("<<ComboboxSelected>>", lambda e: (setcfg("model", model.get()), reload_model()))
    lang_inv = {v: k for k, v in LANGUAGES.items()}
    lang = ttk.Combobox(f, state="readonly", width=cwid(26), values=list(LANGUAGES.values()))
    lang.set(LANGUAGES.get(cfg["language"], "English"))
    lang.bind("<<ComboboxSelected>>", lambda e: (setcfg("language", lang_inv[lang.get()]), reload_model()))
    pair("Speech model", model, "Language", lang)

    dev_labels = {"cpu": "CPU (works everywhere)", "cuda": "NVIDIA GPU (~1 GB download)"}
    dev_inv = {v: k for k, v in dev_labels.items()}
    dev = ttk.Combobox(f, state="readonly", width=cwid(26), values=list(dev_labels.values()))
    dev.set(dev_labels.get(cfg["device"], dev_labels["cpu"]))
    dev.bind("<<ComboboxSelected>>", lambda e: (setcfg("device", dev_inv[dev.get()]), reload_model()))
    pair("Run speech on", dev, "Cancel window (s)", spin("cancel_window", 5, 0.5))
    pair("Listen after release (s)", spin("release_tail", 1, 0.1), "", ttk.Label(f, text=""))

    c1, _ = check("Beeps", cfg["beeps"], lambda v: setcfg("beeps", v))
    c2, _ = check("On-screen text", cfg["overlay"], lambda v: setcfg("overlay", v))
    c3, autostart_var = check("Start with Windows", autostart_on(), lambda v: toggle_autostart())
    c4, paused_var = check("Pause voice", paused, lambda v: set_paused(v))
    c5, _ = check("Check for updates (contacts github.com)", cfg["check_updates"],
                  lambda v: setcfg("check_updates", v))
    c6, _ = check("Practice mode (type nothing)", cfg["practice"], lambda v: setcfg("practice", v))
    for i, c in enumerate((c1, c2, c3, c4, c5, c6)):  # two columns
        c.grid(row=r[0] + i // 2, column=(i % 2) * 2, columnspan=2, sticky="w", pady=1)
    r[0] += 3

    tf = ttk.Frame(f)  # extra words and shortcuts side by side
    ttk.Label(tf, text="Extra words (names)", style="Dim.TLabel").grid(row=0, column=0, sticky="w")
    vocab = tk.Text(tf, width=cwid(31), height=3, wrap="word", insertbackground=T["accent"], **field_kw)
    vocab.insert("1.0", cfg["extra_vocab"])
    vocab.bind("<FocusOut>", lambda e: setcfg("extra_vocab", vocab.get("1.0", "end").strip()))
    vocab.grid(row=1, column=0, padx=(0, 12))
    ttk.Label(tf, text="Shortcuts: say = send", style="Dim.TLabel").grid(row=0, column=1, sticky="w")
    shortcuts = tk.Text(tf, width=cwid(31), height=3, wrap="word", insertbackground=T["accent"], **field_kw)
    shortcuts.insert("1.0", "\n".join(f"{k} = {v}" for k, v in cfg["replacements"].items()))
    shortcuts.bind("<FocusOut>", lambda e: setcfg("replacements", parse_shortcuts(shortcuts.get("1.0", "end"))))
    shortcuts.grid(row=1, column=1)
    tf.grid(row=r[0], column=0, columnspan=4, sticky="w", pady=(8, 2))
    r[0] += 1

    hist = tk.Listbox(f, width=cwid(68), height=4, activestyle="none", **field_kw)
    row("Recent", hist)

    bf = ttk.Frame(f)

    def copy_diagnostics():
        w.clipboard_clear()
        w.clipboard_append(diagnostics_text())
        show("Diagnostics copied to the clipboard", "#58d68d", 2000)
    ttk.Button(bf, text="Settings folder", command=lambda: os.startfile(APPDIR)).pack(side="left")
    ttk.Button(bf, text="Copy diagnostics", command=copy_diagnostics).pack(side="left", padx=8)
    ttk.Button(bf, text="Close", command=lambda: close()).pack(side="left", padx=8)
    ttk.Button(bf, text="Quit SayCast", command=lambda: tray and tray.stop()).pack(side="left")
    bf.grid(row=r[0], column=0, columnspan=4, sticky="w", pady=(8, 0))
    r[0] += 1

    def save_texts():
        setcfg("extra_vocab", vocab.get("1.0", "end").strip())
        setcfg("replacements", parse_shortcuts(shortcuts.get("1.0", "end")))
    w._save_vocab = save_texts

    def close():
        w._save_vocab()
        w.destroy()
        if not recording:
            close_stream()
    w.protocol("WM_DELETE_WINDOW", close)

    shown = [None]

    def poll():
        if not w.winfo_exists():
            return
        meter["value"] = min(100, level ** 0.5 * 100)
        ptt_lbl.config(text=cfg["ptt"] or "(not set)")
        paused_var.set(paused)
        autostart_var.set(autostart_on())
        snap = list(history)
        if snap != shown[0]:
            shown[0] = snap
            hist.delete(0, "end")
            for t, st, tx in reversed(snap):
                hist.insert("end", f"{t}  [{st}]  {tx}")
        w.after(150, poll)
    poll()
    w.lift()
    w.focus_force()


def set_theme(name: str):
    """Switch theme from any thread (tray menu or settings window)."""
    def apply():
        setcfg("theme", name)
        overlay and overlay.restyle()
        if settings_win is not None and settings_win.winfo_exists():
            settings_win._save_vocab()
            settings_win.destroy()
            open_settings_window()
    ui_q.put(apply)


def gui_thread():
    global gui_root, overlay
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # crisp text on high-DPI screens
    except Exception:
        pass
    load_pixel_font()
    gui_root = tk.Tk()
    gui_root.withdraw()
    overlay = Overlay(gui_root)

    def pump():
        while True:
            try:
                ui_q.get_nowait()()
            except queue.Empty:
                break
            except Exception as e:
                log(f"[ui error] {e}")
        gui_root.after(50, pump)
    pump()
    gui_root.mainloop()


# ------------------------------------------------------------------ tray ----
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def launch_cmd() -> str:
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    return f'"{pyw}" "{os.path.abspath(__file__)}"'


def autostart_on() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, "SayCast")
        return True
    except OSError:
        return False


def theme_item(key: str, label: str):
    # pystray only accepts callbacks with 0-2 positional params, so close over `key` instead of a default arg
    return pystray.MenuItem(label, lambda i, it: set_theme(key), radio=True,
                            checked=lambda i: cfg["theme"] == key)


def migrate_autostart():
    """Old 'talk2txt' Run entry pointed at the old exe; swap it for SayCast."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0,
                            winreg.KEY_SET_VALUE | winreg.KEY_QUERY_VALUE) as k:
            winreg.QueryValueEx(k, "talk2txt")
            winreg.DeleteValue(k, "talk2txt")
            winreg.SetValueEx(k, "SayCast", 0, winreg.REG_SZ, launch_cmd())
    except OSError:
        pass


def toggle_autostart(icon=None, item=None):
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if autostart_on():
            winreg.DeleteValue(k, "SayCast")
        else:
            winreg.SetValueEx(k, "SayCast", 0, winreg.REG_SZ, launch_cmd())


def change_ptt(icon=None, item=None):
    global capture_cb
    capture_cb = finish_capture
    if not hooks_on:
        start_hooks()  # picking a button needs the hooks
    show("Press the mouse side button or key you want to use for talking\n"
         "Suggested: the forward side button (X2)  -  Esc = cancel", "#5dade2")
    log("Waiting for you to press the new talk button...")


hooks_on = False
_hooks_lock = threading.Lock()


def start_hooks():
    """Install the mouse and keyboard hooks (the talk button, Esc-to-cancel, button picking)."""
    global mouse_listener, kb_listener, hooks_on
    with _hooks_lock:
        if hooks_on:
            return
        press_mode.clear()
        mouse_listener = mouse.Listener(on_click=on_click, win32_event_filter=mouse_filter)
        kb_listener = keyboard.Listener(on_press=on_key_press, on_release=on_key_release,
                                        win32_event_filter=key_filter)
        mouse_listener.start()
        kb_listener.start()
        hooks_on = True


def stop_hooks():
    """Remove every hook so SayCast no longer sees or swallows any input, then release the talk button."""
    global hooks_on
    with _hooks_lock:
        if not hooks_on:
            return
        hooks_on = False
        for listener in (mouse_listener, kb_listener):
            listener.stop()
        press_mode.clear()
    release_talk_button()


def toggle_hooks(icon=None, item=None):
    stop_hooks() if hooks_on else start_hooks()


PANIC_VK = 0x7B  # F12, with Ctrl+Alt+Shift held


def panic_pressed(vk: int) -> bool:
    return vk == PANIC_VK and all(user32.GetAsyncKeyState(k) < 0 for k in (0x11, 0x12, 0x10))


def panic():
    stop_hooks()
    log("[panic] input hooks switched off")
    show("SayCast input hooks OFF (panic key). Tray menu > Input hooks to turn them back on.", "#ff6b6b", 6000)
    notify("SayCast input hooks are OFF. Turn them back on from the tray menu.")


def diagnostics_text() -> str:
    """Everything needed to understand a problem report, for the Settings 'Copy diagnostics' button."""
    import platform
    try:
        with open(LOG_FILE, encoding="utf-8", errors="replace") as f:
            noise = re.compile(r"it/s|Download complete|Reconstruct|Fetching|Downloading bytes|\x1b\[")
            tail = [ln.rstrip() for ln in f.readlines()[-600:] if ln.strip() and not noise.search(ln)][-40:]
    except OSError:
        tail = ["(no log yet)"]
    return "\n".join([f"SayCast {build_label()}", f"Windows {platform.platform()}, Python {sys.version.split()[0]}",
                      f"hooks on: {hooks_on}, paused: {paused}", f"settings: {json.dumps(cfg)}", "--- log ---", *tail])


def set_paused(v: bool):
    global paused
    paused = v
    set_status("idle", "paused" if paused else "ready")


def quit_app(icon, item):
    icon.stop()


def setup(icon):
    icon.visible = True
    set_status("load", "starting")
    threading.Thread(target=gui_thread, daemon=True).start()
    reload_model()
    if cfg["check_updates"]:
        threading.Thread(target=check_for_update, daemon=True).start()
    threading.Thread(target=worker, daemon=True).start()
    start_hooks()
    threading.Thread(target=hook_worker, daemon=True).start()
    threading.Thread(target=stuck_watchdog, daemon=True).start()
    try:
        open_stream()  # startup check only; the mic is closed again until you talk
        close_stream()
    except Exception as e:
        notify(f"Can't open the microphone: {e}")
    if not ptt:  # first run: open settings (tray icon may be hidden in the ^ overflow) and ask for a button
        ui_q.put(open_settings_window)
        change_ptt()


def clean_stale_temp():
    """A killed or crashed one-file exe leaves its ~250 MB unpack folder in %TEMP%. We hold the
    single-instance lock here, so any other SayCast folder (spotted by our font file) is stale."""
    if not getattr(sys, "frozen", False):
        return
    import glob
    import shutil
    mine = os.path.normcase(sys._MEIPASS)
    for d in glob.glob(os.path.join(os.path.dirname(mine), "_MEI*")):
        if os.path.normcase(d) != mine and os.path.exists(os.path.join(d, "assets", "PressStart2P-Regular.ttf")):
            shutil.rmtree(d, ignore_errors=True)


def _fake_send(text: str, focus: str = "enter", wow_active: bool = True) -> tuple:
    """Run send_to_chat against a fake keyboard, clipboard and clock; returns (keystrokes, result) (self-test)."""
    global time, pyperclip, tap, kb, wow_is_foreground
    from contextlib import nullcontext
    from types import SimpleNamespace
    saved = (time, pyperclip, tap, kb, wow_is_foreground, cfg["chat_focus"])
    clip, keys = [""], []
    time = SimpleNamespace(sleep=lambda s: None)
    pyperclip = SimpleNamespace(paste=lambda: "old", copy=lambda s: clip.__setitem__(0, s))
    tap = lambda k: keys.append("ENTER" if k == keyboard.Key.enter else "PASTE:" + clip[0])  # noqa: E731
    kb = SimpleNamespace(pressed=lambda k: nullcontext())
    wow_is_foreground = lambda: wow_active  # noqa: E731
    cfg["chat_focus"] = focus
    try:
        ok = send_to_chat(text)
    finally:
        time, pyperclip, tap, kb, wow_is_foreground, cfg["chat_focus"] = saved
    return keys, ok


def selftest():
    global ptt, mouse_listener
    assert build_label().startswith(VERSION + " (")
    assert split_channel("/p hi there") == ("/p", "hi there") and split_channel("/w Bob hi") == ("/w Bob", "hi")
    assert split_channel("hello /p") == (None, "hello /p") and split_channel("/s") == (None, "/s")
    assert split_channel("/w Bob") == (None, "/w Bob")
    # a channel line is two sends: Enter, "/p", Enter, then Enter, text, Enter
    assert _fake_send("/p don't pull") == (["ENTER", "PASTE:/p", "ENTER", "ENTER", "PASTE:don't pull", "ENTER"], True)
    assert _fake_send("/w Bob thanks") == (["ENTER", "PASTE:/w Bob", "ENTER", "ENTER", "PASTE:thanks", "ENTER"], True)
    assert _fake_send("hello there") == (["ENTER", "PASTE:hello there", "ENTER"], True)  # plain text is unchanged
    # WoW loses focus after the channel step: stop, send no text, and report failure (never "Sent")
    assert _fake_send("/p hi", wow_active=False) == (["ENTER", "PASTE:/p", "ENTER"], False)
    from types import SimpleNamespace
    hits = []
    old_ptt, old_ml = ptt, mouse_listener
    ptt, mouse_listener = mouse.Button.x1, SimpleNamespace(suppress_event=lambda: hits.append(1))
    ev = SimpleNamespace(mouseData=1 << 16)  # XBUTTON1
    mouse_filter(0x20C, ev)  # release of a press we never saw (the one that PICKED the button): must reach Windows
    assert not hits
    mouse_filter(0x20B, ev)
    mouse_filter(0x20C, ev)  # normal press + release: both swallowed
    assert len(hits) == 2 and not press_mode
    ptt, mouse_listener = old_ptt, old_ml
    assert str_to_ptt(ptt_to_str(mouse.Button.x1)) == mouse.Button.x1
    assert str_to_ptt(ptt_to_str(keyboard.Key.f13)) == keyboard.Key.f13
    assert str_to_ptt(ptt_to_str(keyboard.KeyCode.from_vk(0xC0))) == keyboard.KeyCode.from_vk(0xC0)
    assert str_to_ptt("char:a").vk == 0x41 and str_to_ptt(ptt_to_str(keyboard.KeyCode.from_char("a"))).vk == 0x41
    assert str_to_ptt("garbage") is None
    assert exe_name(os.getpid()).startswith("python") or exe_name(os.getpid()).endswith(".exe")
    assert exe_name(0) == "" and not _type_ok(1.0, "1") and _type_ok(1.0, 1) and not _type_ok(True, 1)
    assert _type_ok(None, "mouse:x1") and not _type_ok({}, "x")
    assert clean("l f m heroic dps and tank") == "LFM heroic DPS and tank"
    assert GLOSSARY_RE and clean("pull los then bta gear") == "pull LoS then BtA gear", clean("pull los then bta gear")
    assert clean("Slash party, don't pull anything we're waiting for mages.") == "/p don't pull anything we're waiting for mages."
    assert clean("slash guild gg") == "/g GG" and clean("forward slash two hi") == "/2 hi"
    assert clean("slash whisper Bob, thanks for the heal") == "/w Bob thanks for the heal"
    assert clean("Slash guild.") == "/g" and clean("slash raid") == "/ra" and clean("slash whisper Bob") == "/w Bob"
    assert clean("slash whisper") is None  # a whisper needs a name
    assert _fake_send("/g") == (["ENTER", "PASTE:/g", "ENTER"], True)  # channel only: switch the box, send no message
    assert _fake_send("/w Bob") == (["ENTER", "PASTE:/w Bob", "ENTER"], True)
    # the short names WoW uses: "slash g", "Slash G." etc.
    assert clean("slash g hello guild") == "/g hello guild" and clean("Slash G. hello") == "/g hello"
    assert clean("slash s hi there") == "/s hi there" and clean("slash p pull in 5") == "/p pull in 5"
    assert clean("slash ra ready") == "/ra ready" and clean("slash w Bob hey") == "/w Bob hey"
    assert clean("slash gold is high") == "slash gold is high"  # a word that merely starts with a letter is not a channel
    # emotes are one plain line (WoW has no switchable "emote channel"), never the two-step channel send
    assert clean("slash emote waves hello") == "/e waves hello" and clean("slash me dances") == "/e dances"
    assert clean("slash emote") is None and clean("slash meet at the bank") == "slash meet at the bank"
    assert _fake_send("/e waves") == (["ENTER", "PASTE:/e waves", "ENTER"], True)
    assert split_channel("/e waves") == (None, "/e waves") and practice_steps("/g hi") == "/g  +  hi"
    assert clean("slash cast fireball") == "slash cast fireball"  # unknown words stay plain chat text
    # the text after a channel is sent as its own chat line, so it may never be a command
    assert clean("/s /script x") is None and clean("/p /cast fireball") is None and clean("/w Bob /run x") is None
    assert _fake_send("/s /script x") == ([], False)
    assert clean("hi |cffff0000red|r") == "hi cffff0000redr"  # no WoW colour/link escape codes
    cfg["replacements"] = {"boom": "/cast Fireball"}
    assert clean("slash party boom") is None  # a shortcut can't smuggle a command in either
    cfg["replacements"] = {}
    cfg["replacements"] = parse_shortcuts("inc = Incoming!\n junk line \nready check = Ready check, please\n= x")
    assert cfg["replacements"] == {"inc": "Incoming!", "ready check": "Ready check, please"}
    assert clean("ok inc from the left") == "ok Incoming! from the left"
    assert clean("ready check") == "Ready check, please"
    cfg["replacements"] = {}
    cfg["model"], cfg["language"] = "small.en", "en"
    assert model_name() == "small.en"
    cfg["language"] = "es"
    assert model_name() == "small"
    cfg["model"] = "large-v3-turbo"
    assert model_name() == "large-v3-turbo"
    cfg["model"], cfg["language"] = "small.en", "en"
    assert newer("v1.0.1", "1.0.0") and newer("v1.10.0", "1.9.0") and not newer("v1.0.0", "1.0.0")
    for plain in ("how do I tow the cow to the map", "set bonus and hard res", "the mod is a rap and a pom"):
        assert clean(plain) == plain, clean(plain)  # glossary must never recase ordinary words
    assert clean("/cast Fireball") is None
    assert clean("/s hello") == "/s hello" and clean("/S  hello") == "/S hello"
    assert clean("//cast x") is None and clean("  /use item") is None and clean("/") is None
    cfg["replacements"] = {"slash cast": "/cast"}
    assert clean("slash cast fireball") is None  # a user replacement can't sneak a command past the gate
    cfg["replacements"] = {}
    assert clean("Thank you.") is None
    long = clean("/s " + "a" * 400)
    assert long.startswith("/s ") and len(long) == MAX_CHARS
    assert len(clean("a" * 400)) == MAX_CHARS
    words = clean("word " * 80)
    assert len(words) <= MAX_CHARS and words.endswith("word"), words[-8:]
    print("selftest ok")


def main():
    sys.setswitchinterval(0.001)  # let the input-hook thread get the interpreter lock back within ~1 ms
    # one copy at a time (the handle must stay alive for the whole run)
    global _mutex
    _mutex = ctypes.windll.kernel32.CreateMutexW(None, False, "SayCast-single-instance")
    if ctypes.windll.kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
        return
    clean_stale_temp()
    log(f"SayCast {build_label()} starting")
    load_cfg()
    migrate_autostart()
    if not os.path.exists(CFG_FILE):
        save_cfg()
    global tray
    menu = pystray.Menu(  # default=True: left-clicking the tray icon opens Settings
        pystray.MenuItem("Settings...", lambda i, it: ui_q.put(open_settings_window), default=True),
        pystray.MenuItem("Change talk button", change_ptt),
        pystray.MenuItem("Theme", pystray.Menu(*(theme_item(k, t["label"]) for k, t in THEMES.items()))),
        pystray.MenuItem("Pause voice", lambda i, it: set_paused(not paused), checked=lambda i: paused),
        pystray.MenuItem("Input hooks (Ctrl+Alt+Shift+F12 turns them off)", toggle_hooks, checked=lambda i: hooks_on),
        pystray.MenuItem("Start with Windows", toggle_autostart, checked=lambda i: autostart_on()),
        pystray.MenuItem("Quit", quit_app),
    )
    tray = pystray.Icon("SayCast", logo("#3498db", 4), "SayCast", menu)
    tray.run(setup)
    release_talk_button()
    os._exit(0)


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        selftest()
    elif "--modelcheck" in sys.argv:
        modelcheck()
    elif "--version" in sys.argv:
        print(f"SayCast {build_label()}")
    else:
        main()
