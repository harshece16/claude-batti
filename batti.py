#!/usr/bin/env python3
"""batti (बत्ती, Hindi for a signal light): your terminal changes colour when a Claude Code session waits on you.

One file, stdlib only, zero tokens. It is a Claude Code hook: each event rewrites a small record
in ~/.claude/batti/<session_id>.json, and a change of state tints that session's terminal with an
OSC 11 escape written to its tty.

    pulsing orange   it asked for permission or for an answer
    pulsing red      the turn stopped with an error
    steady green     the turn is finished, the reply is waiting to be read
    your own colour  it is working, or you have answered

    batti.py scan [lines]     every session that waits on you, most urgent first, with what to read
    batti.py on | off | status
    batti.py segment          one short line for a status line: "2 need you · 1 done", or nothing
    batti.py demo             show the three looks in this terminal
    batti.py hook             (Claude Code runs this; the event arrives as JSON on stdin)
"""
import glob
import json
import math
import os
import re
import subprocess
import sys
import time

DIR = os.environ.get("BATTI_DIR") or os.path.expanduser("~/.claude/batti")
OFF_FLAG = os.path.join(DIR, "off")


def _rgb(name, default):
    """A colour from BATTI_<NAME>=#rrggbb, else the default."""
    v = os.environ.get("BATTI_" + name, "").lstrip("#")
    return tuple(int(v[i:i + 2], 16) for i in (0, 2, 4)) if re.fullmatch(r"[0-9a-fA-F]{6}", v) else default


# Brightest background per look. ponytail: defaults suit dark profiles; a light profile sets
# BATTI_ASK / _ERROR / _DONE (the terminal's own colour can't be asked for from outside it).
TINT = {"ask": _rgb("ASK", (0x66, 0x3c, 0x00)), "error": _rgb("ERROR", (0x70, 0x12, 0x12)),
        "done": _rgb("DONE", (0x06, 0x3a, 0x1e))}
PULSING = ("ask", "error")
RESET = "\033]111\007"      # back to the profile's background
TICK_S = 0.2
BREATH_S = 2.4
LABEL = {"ask": "NEEDS YOU", "error": "ERROR", "done": "DONE"}
ANSI = {"ask": "38;5;208", "error": "31", "done": "32"}

EVENT_STATE = {
    "SessionStart": "idle",
    "UserPromptSubmit": "working",
    "PostToolUse": "working",
    "PostToolUseFailure": "working",
    "PermissionRequest": "needs_permission",
    "Interrupt": "idle",            # Esc, or a denied permission that ended the turn
    "Stop": "idle",
    "StopFailure": "error",
}
# Notification types that mean "a person is needed". Not idle_prompt: that fires whenever a session
# has sat at its prompt for a minute, which is just "idle".
NEEDS_INPUT_TYPES = {"agent_needs_input", "elicitation_dialog", "elicitation_url_dialog"}


# ---- the look of a session ----------------------------------------------------------------

def look(s):
    """The glow a session record calls for: "ask", "error", "done" or None."""
    if not s or not s.get("tty") or not s.get("interactive"):
        return None
    state = s.get("state")
    if state in ("needs_permission", "needs_input"):
        return "ask"
    if state == "error":
        return "error"
    if state == "idle" and s.get("event") == "Stop":    # finished a turn; a fresh session is not "done"
        return "done"
    return None


def osc(lk, t=None):
    """The escape for a look. t = seconds into a pulse: breathes between 35% and 100% of the tint."""
    if lk is None:
        return RESET
    k = 1.0 if t is None or lk not in PULSING else 0.675 - 0.325 * math.cos(2 * math.pi * t / BREATH_S)
    return "\033]11;#%02x%02x%02x\007" % tuple(int(c * k) for c in TINT[lk])


def write(tty, text):
    """Send text to a terminal. Never blocks (a paused terminal) and never becomes our terminal."""
    try:
        fd = os.open(tty, os.O_WRONLY | os.O_NOCTTY | os.O_NONBLOCK)
    except OSError:
        return False
    try:
        os.write(fd, text.encode())
        return True
    except OSError:
        return False
    finally:
        os.close(fd)


def enabled():
    return not os.path.exists(OFF_FLAG)


def apply(s):
    """A session changed state: start its pulse, hold its tint, or give the background back."""
    if not s or not s.get("tty") or not s.get("interactive"):
        return
    lk = look(s) if enabled() else None
    if lk in PULSING:
        subprocess.Popen([sys.executable, os.path.abspath(__file__), "pulse", s["session_id"]],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
    else:
        write(s["tty"], osc(lk))


def _path(sid):
    return os.path.join(DIR, f"{sid}.json")


def _load(path):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _alive(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except PermissionError:
        return True
    except (OSError, ValueError, TypeError):
        return pid is None


def pulse(sid, sleep=time.sleep):
    """Breathe the tint until the session moves on, then leave what its new state calls for."""
    me = _load(_path(sid))
    lk, t0 = look(me), time.time()
    if lk not in PULSING:
        return
    while True:
        cur = _load(_path(sid))
        moved = (cur.get("state"), cur.get("since")) != (me.get("state"), me.get("since"))
        if moved or not enabled() or not _alive(me.get("pid")):
            break
        if not write(me["tty"], osc(lk, time.time() - t0)):
            return                              # the window is gone
        sleep(TICK_S)
    after = look(cur) if moved and enabled() else None
    if after not in PULSING:                    # a new pulse paints for itself
        write(me["tty"], osc(after))


# ---- the hook -----------------------------------------------------------------------------

def _ps(pid):
    try:
        out = subprocess.run(["ps", "-o", "ppid=,tty=,command=", "-p", str(pid)],
                             capture_output=True, text=True, timeout=2).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return None
    parts = out.split(None, 2)
    return (int(parts[0]), parts[1], parts[2]) if len(parts) == 3 else None


def claude_process(start_pid=None, lookup=None):
    """Walk up from the hook to the Claude process: -> (pid, tty, interactive).

    Hooks may run under a shell, so the direct parent isn't always Claude. `interactive` is False
    for `claude -p` / `--print`, which has nobody at a keyboard.
    """
    lookup = lookup or _ps
    pid = start_pid or os.getppid()
    for _ in range(6):
        info = lookup(pid)
        if not info:
            break
        ppid, tty, cmd = info
        args = cmd.split()
        argv0 = os.path.basename(args[0]).lower() if args else ""
        # "claude" (any capitals: the name is whatever was typed), or the npm install's `node …/claude…`
        if argv0 == "claude" or (argv0 == "node" and len(args) > 1 and "claude" in args[1].lower()):
            interactive = not ({"-p", "--print"} & set(args))
            return pid, (f"/dev/{tty}" if tty and tty not in ("??", "?") else None), interactive
        pid = ppid
    return None, None, False


def tool_line(ev):
    """A tool call in a few words: "Bash: Run the tests", "Edit: engine.py"."""
    tool = ev.get("tool_name") or "a tool"
    ti = ev.get("tool_input") or {}
    path = ti.get("file_path") or ti.get("notebook_path") or ""
    what = (ti.get("description") or ti.get("command") or (os.path.basename(path) if path else "")
            or ti.get("url") or ti.get("query") or ti.get("pattern") or "")
    return " ".join(f"{tool}: {what}".strip(": ").split())[:160]


def describe(ev):
    """One short line on what the session wants."""
    name = ev.get("hook_event_name")
    if name == "PermissionRequest":
        return tool_line(ev)
    if name == "Notification":
        return (ev.get("message") or "")[:160]
    if name == "StopFailure":
        return (ev.get("error") or ev.get("last_assistant_message") or ev.get("message")
                or "stopped with an error")[:160]
    return ""


def next_state(ev):
    name = ev.get("hook_event_name")
    if name == "Notification":
        kind = ev.get("notification_type") or ""
        if kind == "permission_prompt" or "permission" in (ev.get("message") or "").lower():
            return "needs_permission"
        if kind in NEEDS_INPUT_TYPES:
            return "needs_input"
        return None                     # not about the user: leave the state alone
    return EVENT_STATE.get(name)


def record(ev, now=None, proc=None):
    """One hook event: update the session's record and, on a change, its terminal."""
    now = now or time.time()
    sid, name = ev.get("session_id"), ev.get("hook_event_name")
    if not sid or not name:
        return None
    os.makedirs(DIR, mode=0o700, exist_ok=True)
    path = _path(sid)
    if name == "SessionEnd":
        apply(dict(_load(path), state=None))
        # with the session's own .tmp files: a hook killed mid-write leaves one behind
        for f in [path] + glob.glob(glob.escape(path) + ".*.tmp"):
            try:
                os.unlink(f)
            except FileNotFoundError:
                pass
        return None
    cur = _load(path)
    before = (cur.get("state"), cur.get("event"))
    state = next_state(ev)
    if state is None:
        return cur or None
    if not cur.get("pid"):              # find the Claude process once per session
        pid, tty, interactive = proc or claude_process()
        cur.update(pid=pid, tty=tty, interactive=interactive)
    if state != cur.get("state"):
        cur["since"] = now
    # keep the permission detail when the matching Notification arrives with a generic message
    if not (state == "needs_permission" and name == "Notification" and cur.get("detail")):
        cur["detail"] = describe(ev)
    cur.update(session_id=sid, state=state, cwd=ev.get("cwd") or cur.get("cwd"), updated=now, event=name)
    if name == "Stop" and ev.get("last_assistant_message"):
        cur["last"] = ev["last_assistant_message"][-6000:]      # what `scan` shows
    if name == "UserPromptSubmit":
        task = re.sub(r"<[^>]*>", " ", ev.get("prompt") or "")  # injected prompts arrive wrapped in markup
        cur["task"] = " ".join(task.split())[:300]
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        # 0600: the record holds the start of your prompt and the end of the reply
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
            json.dump(cur, f)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):         # the write failed: don't leave the half-written file
            os.unlink(tmp)
    if state != before[0] or (name == "Stop" and before[1] != "Stop"):
        apply(cur)                      # only on a change: most events are working -> working
    return cur


def hook():
    """Runs inside every Claude Code session: print nothing, never fail, never get in the way."""
    try:
        record(json.load(sys.stdin))
    except Exception:
        pass
    return 0


# ---- scan ---------------------------------------------------------------------------------

def sessions(now=None):
    """Every live session's record. Records of sessions that have died are removed."""
    now = now or time.time()
    out = []
    for path in glob.glob(os.path.join(DIR, "*.json")):
        s = _load(path)
        stale = not s.get("pid") and now - (s.get("updated") or 0) > 86400
        if not s or stale or not _alive(s.get("pid")):
            if s.get("tty") and s.get("interactive"):
                write(s["tty"], RESET)
            try:
                os.unlink(path)
            except OSError:
                pass
            continue
        out.append(s)
    return out


def _age(seconds):
    m = int(seconds // 60)
    return f"{m // 60}h{m % 60:02d}m" if m >= 60 else f"{m}m"


def must_read(s, lines=8):
    """The part of a waiting session worth reading: what it wants, or the end of its last reply."""
    if look(s) != "done":
        return [s.get("detail") or "waiting for an answer"]
    text = [ln.rstrip() for ln in (s.get("last") or "").splitlines() if ln.strip()]
    return text[-lines:] or ["(no reply recorded)"]


def scan(records, lines=8, now=None, color=False):
    """Every session that waits on you, most urgent first, with what to read in it."""
    now = now or time.time()
    order = {"ask": 0, "error": 1, "done": 2}
    rows = sorted((s for s in records if look(s)), key=lambda s: (order[look(s)], s.get("since") or 0))
    paint = (lambda code, t: f"\033[{code}m{t}\033[0m") if color else (lambda code, t: t)
    out = []
    for s in rows:
        lk = look(s)
        folder = os.path.basename((s.get("cwd") or "").rstrip("/")) or "?"
        head = f"{LABEL[lk]}  {os.path.basename(s['tty'])}  {folder}  {_age(now - (s.get('since') or now))}"
        out.append(paint("1;" + ANSI[lk], head) + (f"  asked: {s['task'][:70]}" if s.get("task") else ""))
        out += ["    " + (paint("1", ln) if "?" in ln else ln) for ln in must_read(s, lines)]
        out.append("")
    return "\n".join(out).rstrip() or "nothing is waiting on you"


def segment(records, me=None):
    """One short line for a status line: how many other sessions wait on you. Empty when none do."""
    looks = [look(s) for s in records if s.get("session_id") != me]
    need, done = sum(lk in PULSING for lk in looks), looks.count("done")
    return " · ".join(p for p in (f"{need} need you" if need else "", f"{done} done" if done else "") if p)


def demo(tty="/dev/tty", sleep=time.sleep):
    """Show the three looks in this terminal, then give its colour back."""
    try:
        for lk, secs in (("ask", 4.8), ("error", 4.8), ("done", 2.0)):
            print(f"{LABEL[lk]:<10} {'pulsing' if lk in PULSING else 'steady'}", flush=True)
            t0 = time.time()
            while time.time() - t0 < secs:
                write(tty, osc(lk, time.time() - t0))
                sleep(TICK_S)
    finally:
        write(tty, RESET)


def main(argv):
    cmd = argv[0] if argv else "status"
    if cmd == "hook":
        return hook()
    if cmd == "pulse" and len(argv) > 1:
        pulse(argv[1])
    elif cmd == "scan":
        lines = int(argv[1]) if len(argv) > 1 and argv[1].isdigit() else 8
        print(scan(sessions(), lines, color=sys.stdout.isatty()))
    elif cmd in ("on", "off"):
        os.makedirs(DIR, mode=0o700, exist_ok=True)
        if cmd == "off":
            open(OFF_FLAG, "w").close()
        elif os.path.exists(OFF_FLAG):
            os.unlink(OFF_FLAG)
        for s in sessions():
            apply(s)
        print("batti " + cmd)
    elif cmd == "status":
        print(("on" if enabled() else "off") + f", {sum(1 for s in sessions() if look(s))} waiting on you")
    elif cmd == "segment":
        me = None
        if not sys.stdin.isatty():      # a status line pipes its JSON in; the session it names is the one you are looking at
            try:
                me = json.load(sys.stdin).get("session_id")
            except ValueError:
                pass
        print(segment(sessions(), me))
    elif cmd == "demo":
        demo()
    else:
        print(__doc__.strip().split("\n\n")[-1])
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
