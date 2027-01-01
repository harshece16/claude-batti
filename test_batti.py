"""batti self-check. Stdlib only, no real terminal: a pty stands in for the session's window.

    python3 test_batti.py
"""
import json
import os
import tempfile
import unittest

import batti


def session(state, event="Stop", **kw):
    return dict({"session_id": "s1", "tty": "/dev/ttys003", "interactive": True, "pid": os.getpid(),
                 "state": state, "event": event, "since": 100.0}, **kw)


class Look(unittest.TestCase):
    def test_states(self):
        self.assertEqual(batti.look(session("needs_permission", "PermissionRequest")), "ask")
        self.assertEqual(batti.look(session("needs_input", "Notification")), "ask")
        self.assertEqual(batti.look(session("error", "StopFailure")), "error")
        self.assertEqual(batti.look(session("idle", "Stop")), "done")
        self.assertIsNone(batti.look(session("working", "PostToolUse")))

    def test_a_fresh_session_is_not_done(self):
        self.assertIsNone(batti.look(session("idle", "SessionStart")))

    def test_no_terminal_or_nobody_at_it(self):
        self.assertIsNone(batti.look(session("needs_permission", tty=None)))
        self.assertIsNone(batti.look(session("needs_permission", interactive=False)))


class Colour(unittest.TestCase):
    def test_reset_and_steady(self):
        self.assertEqual(batti.osc(None), "\033]111\007")
        self.assertEqual(batti.osc("done"), batti.osc("done", 0.7))      # done never breathes
        self.assertEqual(batti.osc("ask"), "\033]11;#663c00\007")

    def test_pulse_breathes_between_dim_and_full(self):
        dim, full = batti.osc("ask", 0), batti.osc("ask", batti.BREATH_S / 2)
        self.assertEqual(full, batti.osc("ask"))
        self.assertLess(int(dim[6:8], 16), int(full[6:8], 16))
        self.assertGreater(int(dim[6:8], 16), 0)


class Segment(unittest.TestCase):
    def test_counts_the_other_sessions_and_says_nothing_when_none_wait(self):
        rows = [session("needs_permission", "PermissionRequest", session_id="a"), session("error", "StopFailure", session_id="b"),
                session("idle", "Stop", session_id="c"), session("working", "PostToolUse", session_id="d")]
        self.assertEqual(batti.segment(rows), "2 need you · 1 done")
        self.assertEqual(batti.segment(rows, me="c"), "2 need you")
        self.assertEqual(batti.segment(rows[3:]), "")


class OnATerminal(unittest.TestCase):
    def setUp(self):
        self.master, slave = os.openpty()
        self.tty = os.ttyname(slave)
        self.addCleanup(os.close, self.master)
        self.addCleanup(os.close, slave)
        self.dir = tempfile.mkdtemp()
        self._saved = (batti.DIR, batti.OFF_FLAG)
        batti.DIR, batti.OFF_FLAG = self.dir, os.path.join(self.dir, "off")
        self.addCleanup(lambda: setattr(batti, "DIR", self._saved[0]) or setattr(batti, "OFF_FLAG", self._saved[1]))

    def seen(self):
        return os.read(self.master, 4096).decode()

    def save(self, s):
        with open(os.path.join(self.dir, "s1.json"), "w") as f:
            json.dump(s, f)

    def test_done_holds_a_tint_and_working_gives_the_background_back(self):
        batti.apply(session("idle", tty=self.tty))
        self.assertEqual(self.seen(), batti.osc("done"))
        batti.apply(session("working", "UserPromptSubmit", tty=self.tty))
        self.assertEqual(self.seen(), batti.RESET)

    def test_switched_off_only_resets(self):
        open(batti.OFF_FLAG, "w").close()
        batti.apply(session("idle", tty=self.tty))
        self.assertEqual(self.seen(), batti.RESET)

    def test_pulse_runs_until_the_session_moves_on_then_leaves_the_new_look(self):
        self.save(session("needs_permission", "PermissionRequest", tty=self.tty))
        ticks = []

        def sleep(_):
            ticks.append(1)
            if len(ticks) == 3:                                    # the prompt is answered, then the turn ends
                self.save(session("idle", "Stop", tty=self.tty, since=200.0))
        batti.pulse("s1", sleep=sleep)
        out = self.seen()
        self.assertEqual(out.count("\033]11;"), 4)                 # three breaths, then the steady tint
        self.assertTrue(out.endswith(batti.osc("done")))

    def test_pulse_stops_and_resets_when_claude_is_gone(self):
        self.save(session("needs_permission", "PermissionRequest", tty=self.tty, pid=2 ** 22 + 12345))
        batti.pulse("s1", sleep=lambda _: self.fail("should not wait on a dead session"))
        self.assertEqual(self.seen(), batti.RESET)

    def test_a_closed_window_never_raises(self):
        self.assertFalse(batti.write("/dev/ttys-gone", batti.RESET))


class Scan(unittest.TestCase):
    def test_most_urgent_first_with_what_to_read(self):
        reply = "Built the page.\n\nTests pass: 12 of 12.\nShip it now or wait for the review?"
        text = batti.scan([
            session("idle", last=reply, cwd="/Users/x/Projects/webapp", task="build the page", since=940.0),
            session("working", "PostToolUse", cwd="/x/busy"),
            session("needs_permission", "PermissionRequest", tty="/dev/ttys009", detail="Bash: Push branch to origin",
                    cwd="/Users/x/api", since=880.0),
        ], lines=2, now=1000.0)
        self.assertEqual(text.splitlines(), [
            "NEEDS YOU  ttys009  api  2m",
            "    Bash: Push branch to origin",
            "",
            "DONE  ttys003  webapp  1m  asked: build the page",
            "    Tests pass: 12 of 12.",
            "    Ship it now or wait for the review?",
        ])

    def test_nothing_waiting(self):
        self.assertEqual(batti.scan([session("working", "PostToolUse")]), "nothing is waiting on you")


class Hook(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self._saved = (batti.DIR, batti.apply)
        batti.DIR = self.dir
        self.calls = []
        batti.apply = lambda s: self.calls.append((s.get("state"), s.get("event")))
        self.addCleanup(lambda: setattr(batti, "DIR", self._saved[0]) or setattr(batti, "apply", self._saved[1]))

    def ev(self, name, **kw):
        batti.record(dict({"session_id": "s1", "hook_event_name": name, "cwd": "/x"}, **kw),
                    proc=(4242, "/dev/no-such-tty", True))     # pid 4242: nobody; never a real terminal

    def test_glow_is_told_of_changes_only(self):
        self.ev("SessionStart")
        self.ev("UserPromptSubmit", prompt="go")
        self.ev("PostToolUse", tool_name="Bash")
        self.ev("PostToolUse", tool_name="Bash")
        self.ev("PermissionRequest", tool_name="Bash")
        self.ev("Notification", notification_type="permission_prompt", message="Claude needs your permission")
        self.ev("PostToolUse", tool_name="Bash")
        self.ev("Stop", last_assistant_message="done")
        self.ev("Notification", notification_type="idle_prompt", message="Claude is waiting for your input")
        self.ev("SessionEnd")
        self.assertEqual(self.calls, [("idle", "SessionStart"), ("working", "UserPromptSubmit"),
                                      ("needs_permission", "PermissionRequest"), ("working", "PostToolUse"),
                                      ("idle", "Stop"), (None, "Stop")])

    def test_a_first_stop_after_start_counts(self):
        self.ev("SessionStart")
        self.ev("Stop")
        self.assertEqual(self.calls[-1], ("idle", "Stop"))

    def test_claude_typed_in_capitals_is_found(self):
        table = {10: (9, "??", "/bin/zsh -c hook"), 9: (8, "ttys013", "CLAUDE"), 8: (1, "ttys013", "-zsh")}
        self.assertEqual(batti.claude_process(10, table.get), (9, "/dev/ttys013", True))

    def test_npm_install_and_print_mode(self):
        table = {10: (9, "pts/3", "node /usr/lib/node_modules/@anthropic-ai/claude-code/cli.js -p hi"), 9: (1, "pts/3", "bash")}
        self.assertEqual(batti.claude_process(10, table.get), (10, "/dev/pts/3", False))

    def test_an_interrupted_turn_gives_the_colour_back(self):
        self.ev("PermissionRequest", tool_name="Bash", tool_input={"command": "rm -rf build"})
        self.ev("Interrupt", reason="permission_denied")
        self.assertEqual(self.calls, [("needs_permission", "PermissionRequest"), ("idle", "Interrupt")])
        self.assertIsNone(batti.look(batti._load(batti._path("s1"))))

    def test_records_are_private_and_dead_sessions_are_dropped(self):
        self.ev("Stop", last_assistant_message="done")                      # pid 4242: nobody
        batti.record({"session_id": "s2", "hook_event_name": "Stop", "cwd": "/x"}, proc=(os.getpid(), None, True))
        self.assertEqual(os.stat(batti._path("s1")).st_mode & 0o777, 0o600)
        self.assertEqual([s["session_id"] for s in batti.sessions()], ["s2"])
        self.assertFalse(os.path.exists(batti._path("s1")))


if __name__ == "__main__":
    unittest.main()
