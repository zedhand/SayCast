"""Regression tests for the two things SayCast must never get wrong:
1. never send a game command by voice, and 2. never leave a mouse button or key stuck down.
Run: python tests/test_safety.py   (CI runs it on every push)"""

import os
import random
import sys
import unittest
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import saycast as s  # noqa: E402
from pynput import keyboard, mouse  # noqa: E402

WORDS = ["slash", "forward", "party", "guild", "raid", "whisper", "say", "one", "/p", "/s", "/w", "/g", "/cast",
         "/use", "/", "fireball", "Bob,", "hello", "inc", "LFM", "dps", "|cffff0000", "\n", "/p /cast", "//",
         "/script", "/run", "/logout", "/quit", "/stopmacro", "/ra", "/1", "\x00", "‮", "emote", "me", "/e", "g", "s"]


class CommandGate(unittest.TestCase):
    def check(self, replacements):
        s.cfg["replacements"] = replacements
        rnd = random.Random(1)
        for _ in range(40000):
            txt = " ".join(rnd.choice(WORDS) for _ in range(rnd.randint(1, 7)))
            out = s.clean(txt)
            if out is None:
                continue
            self.assertLessEqual(len(out), s.MAX_CHARS)
            self.assertFalse(set(out) & {"\n", "\x00", "|", "‮"}, repr(out))
            channel, body = s.split_channel(out)
            first = channel or out
            if first.startswith("/"):
                self.assertIn(first.split(" ")[0].lower(), s.ALLOWED_SLASH, (txt, out))
            if channel:  # the body is typed as its own chat line, so it must never start a command
                self.assertFalse(body.lstrip().startswith("/"), (txt, out))
        s.cfg["replacements"] = {}

    def test_plain(self):
        self.check({})

    def test_with_shortcuts_that_try_to_smuggle_commands(self):
        self.check({"inc": "/cast Fireball", "ready check": "/run x"})

    def test_send_refuses_a_command_body(self):
        self.assertEqual(s._fake_send("/s /script x"), ([], False))


class NoStuckButtons(unittest.TestCase):
    """Windows must see a whole press or none of it, whatever happens mid-press."""

    def setUp(self):
        self.passed = []
        sup = lambda: self.passed.append(1)  # noqa: E731
        s.mouse_listener = SimpleNamespace(suppress_event=sup)
        s.kb_listener = SimpleNamespace(suppress_event=sup)
        self.rnd = random.Random(5)

    def flip(self):  # picking mode, talk button and cancel window can all change mid-press
        r = self.rnd
        if r.random() < 0.3:
            s.capture_cb = (lambda b: None) if r.random() < 0.5 else None
        if r.random() < 0.3:
            s.ptt = r.choice([mouse.Button.x1, mouse.Button.x2, keyboard.Key.f13, keyboard.Key.f14, None])
        if r.random() < 0.3:
            (s.cancel_armed.set if r.random() < 0.5 else s.cancel_armed.clear)()

    def run_presses(self, fn, events, n=20000):
        stuck = 0
        for _ in range(n):
            s.press_mode.clear()
            os_down = False
            for msg, data, down in events():
                self.flip()
                self.passed.clear()
                fn(msg, data)
                if not self.passed:  # Windows saw this event
                    os_down = down
            stuck += os_down
            while not s.hook_q.empty():
                s.hook_q.get()
        s.capture_cb, s.ptt = None, None
        s.cancel_armed.clear()
        return stuck

    def test_mouse(self):
        x1 = SimpleNamespace(mouseData=1 << 16)
        self.assertEqual(self.run_presses(s.mouse_filter, lambda: [(0x20B, x1, True), (0x20C, x1, False)]), 0)

    def test_key_held_with_auto_repeat(self):
        ev = SimpleNamespace(vkCode=0x7C)
        up = SimpleNamespace(vkCode=0x7C)
        self.assertEqual(self.run_presses(
            s.key_filter, lambda: [(0x100, ev, True)] * self.rnd.randint(1, 6) + [(0x101, up, False)]), 0)

    def test_esc_held_during_cancel_window(self):
        ev = SimpleNamespace(vkCode=0x1B)
        self.assertEqual(self.run_presses(
            s.key_filter, lambda: [(0x100, ev, True)] * self.rnd.randint(1, 6) + [(0x101, ev, False)]), 0)

    def test_normal_talk_press_is_swallowed(self):
        s.capture_cb, s.ptt = None, mouse.Button.x1
        s.press_mode.clear()
        x1 = SimpleNamespace(mouseData=1 << 16)
        s.mouse_filter(0x20B, x1)
        s.mouse_filter(0x20C, x1)
        self.assertEqual(len(self.passed), 2)
        s.ptt = None


class Watchdog(unittest.TestCase):
    """A talk button that Windows thinks is held, with no press in progress, must be released within ~1 s."""

    def setUp(self):
        self.calls = []
        self.state = {"down": True}
        s.user32 = SimpleNamespace(GetAsyncKeyState=lambda v: -1 if self.state["down"] else 0,
                                   mouse_event=lambda *a: self.calls.append(a), keybd_event=lambda *a: self.calls.append(a))
        s.ptt = mouse.Button.x1
        s.press_mode.clear()

    def tearDown(self):
        s.user32 = __import__("ctypes").windll.user32
        s.ptt = None
        s.press_mode.clear()

    def test_stuck_button_is_released_with_our_marker(self):
        n = 0
        for _ in range(2):
            n = s.watchdog_tick(n)
        self.assertEqual(self.calls, [])  # needs ~0.75 s of "stuck" in a row, not one glance
        n = s.watchdog_tick(n)
        self.assertEqual(n, 0)
        self.assertEqual(self.calls, [(0x100, 0, 0, 1, s.MAGIC)])  # XBUTTON1 up, tagged so our hook ignores it

    def test_a_real_press_in_progress_is_never_touched(self):
        s.press_mode[("m", mouse.Button.x1)] = ("swallow", __import__("time").monotonic())
        n = 0
        for _ in range(20):
            n = s.watchdog_tick(n)
        self.assertEqual(self.calls, [])

    def test_a_lost_release_does_not_hide_a_stuck_button_forever(self):
        s.press_mode[("m", mouse.Button.x1)] = ("swallow", __import__("time").monotonic() - 3600)
        n = 0
        for _ in range(3):
            n = s.watchdog_tick(n)
        self.assertEqual(len(self.calls), 1)

    def test_nothing_happens_when_the_button_is_up(self):
        self.state["down"] = False
        n = 0
        for _ in range(10):
            n = s.watchdog_tick(n)
        self.assertEqual(self.calls, [])

    def test_our_own_release_is_ignored_by_the_hook(self):
        s.mouse_listener = SimpleNamespace(suppress_event=lambda: self.calls.append("SUPPRESSED"))
        s.press_mode[("m", mouse.Button.x1)] = ("swallow", __import__("time").monotonic())
        s.mouse_filter(0x20C, SimpleNamespace(mouseData=1 << 16, dwExtraInfo=s.MAGIC))
        self.assertEqual(self.calls, [])


class Rebinding(unittest.TestCase):
    def test_picking_a_button_runs_off_the_hook_thread(self):
        import threading
        done = threading.Event()
        seen = {}
        def cb(x):
            seen["thread"] = threading.current_thread()
            seen["x"] = x
            done.set()
        s.capture_cb = cb
        s.on_click(0, 0, mouse.Button.x1, True)
        self.assertIsNone(s.capture_cb)  # cleared at once, so a second event can't pick twice
        self.assertTrue(done.wait(2))
        self.assertIsNot(seen["thread"], threading.current_thread())  # never inside the input-hook callback
        self.assertEqual(seen["x"], mouse.Button.x1)


class NewFeatures(unittest.TestCase):
    def tearDown(self):
        s.cfg.clear()
        s.cfg.update(s.DEFAULTS)
        s.user32 = __import__("ctypes").windll.user32

    def test_release_tail_keeps_recording_a_moment_after_release(self):
        import time as real_time
        import numpy as np
        slept = []
        old_time = s.time
        s.time = SimpleNamespace(sleep=slept.append, time=real_time.time, strftime=real_time.strftime)
        try:
            for tail, expected in ((True, [0.2]), (False, [])):
                slept.clear()
                s.cfg["release_tail"] = 0.2
                s.recording, s.press_time = True, real_time.time() - 5
                s.audio_chunks[:] = [np.zeros(16000, dtype="float32")]
                s.stop_recording(tail=tail)
                self.assertEqual(slept, expected)
                self.assertFalse(s.recording)
                while not s.jobs.empty():
                    s.jobs.get()
        finally:
            s.time = old_time

    def test_practice_mode_types_nothing(self):
        import threading
        import numpy as np
        sent = []
        spoken = {"text": "slash guild hello there"}
        s.model = SimpleNamespace(transcribe=lambda *a, **k: ([SimpleNamespace(text=spoken["text"])], None))
        s.cfg.update(practice=True, cancel_window=0, beeps=False)
        old = (s.send_to_chat, s.wow_is_foreground)
        s.send_to_chat = lambda text: sent.append(text) or True
        s.wow_is_foreground = lambda: True
        before = len(s.history)
        threading.Thread(target=s.worker, daemon=True).start()
        s.jobs.put(np.zeros(16000, dtype="float32"))
        for _ in range(100):
            if len(s.history) > before:
                break
            __import__("time").sleep(0.05)
        s.send_to_chat, s.wow_is_foreground = old
        self.assertEqual(sent, [])  # practice mode never types
        self.assertTrue(s.history[-1][1].startswith("practice"))
        self.assertEqual(s.history[-1][2], "/g hello there")

    def test_panic_key_switches_hooks_off(self):
        import time as real_time
        hits = []
        old_panic = s.panic
        s.panic = lambda: hits.append(1)
        try:
            s.user32 = SimpleNamespace(GetAsyncKeyState=lambda v: -1)  # Ctrl+Alt+Shift all held
            self.assertTrue(s.key_filter(0x100, SimpleNamespace(vkCode=0x7B)))  # returns True = not suppressed
            real_time.sleep(0.3)
            self.assertEqual(hits, [1])
            s.user32 = SimpleNamespace(GetAsyncKeyState=lambda v: 0)  # F12 alone does nothing
            s.key_filter(0x100, SimpleNamespace(vkCode=0x7B))
            real_time.sleep(0.2)
            self.assertEqual(hits, [1])
        finally:
            s.panic = old_panic
        s.hooks_on = False
        s.stop_hooks()  # safe to call when the hooks are already off

    def test_diagnostics_text(self):
        import tempfile
        old = s.LOG_FILE
        with tempfile.NamedTemporaryFile("w", suffix=".log", delete=False, encoding="utf-8") as f:
            f.write("useful line\nDownloading bytes: 1.0MB/s it/s\n\x1b[Anoise\nanother useful line\n")
        s.LOG_FILE = f.name
        try:
            text = s.diagnostics_text()
        finally:
            s.LOG_FILE = old
            os.remove(f.name)
        self.assertIn(s.build_label(), text)
        self.assertIn("useful line", text)
        self.assertNotIn("it/s", text)
        self.assertNotIn("\x1b", text)

    def test_release_tail_setting_is_clamped(self):
        import tempfile
        old = s.CFG_FILE
        d = tempfile.mkdtemp()
        s.CFG_FILE = os.path.join(d, "settings.json")
        try:
            with open(s.CFG_FILE, "w") as f:
                f.write('{"release_tail": 99, "practice": "yes"}')
            s.cfg.clear()
            s.cfg.update(s.DEFAULTS)
            s.load_cfg()
            self.assertEqual(s.cfg["release_tail"], 1)
            self.assertIs(s.cfg["practice"], False)  # a wrong-typed value is ignored
        finally:
            s.CFG_FILE = old


if __name__ == "__main__":
    unittest.main(verbosity=1)
