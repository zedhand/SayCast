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
         "/script", "/run", "/logout", "/quit", "/stopmacro", "/ra", "/1", "\x00", "‮"]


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


if __name__ == "__main__":
    unittest.main(verbosity=1)
