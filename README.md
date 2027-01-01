# Batti

**Traffic lights for your Claude Code terminals.** *Batti* (बत्ती) is Hindi for a signal light.

When you run several Claude Code sessions in several terminal windows, the one that needs you is
never the one you are looking at. Batti changes that window's background colour, so one glance at
the screen tells you where to go.

![The three looks](assets/looks.svg)

*Illustration with the real default colours. The first two breathe; green holds still.*

| The window is | It means | You do |
|---|---|---|
| pulsing orange | a permission prompt or a question | answer it |
| pulsing red | the turn stopped with an error | look at it |
| steady green | the turn is finished, the reply is unread | read it |
| its own colour | Claude is working, or you have answered | nothing |

It is one Python file, standard library only. It runs as a Claude Code hook, so it costs zero tokens
and adds nothing to any session's context. The colour is a standard escape sequence (OSC 11)
written to the session's own terminal: no window-manager access, no Accessibility permission.

## Install

In Claude Code:

```
/plugin marketplace add harshece16/claude-batti
/plugin install batti@claude-batti
```

Sessions started after that light up. Needs `python3` on your PATH.

## What is waiting, and what to read

Ask Claude "what needs me?" (the `scan` skill), or run it yourself:

```
$ batti scan
NEEDS YOU  ttys009  api  2m
    Bash: Push branch to origin

DONE  ttys003  webapp  1m  asked: build the page
    Tests pass: 12 of 12.
    Ship it now or wait for the review?
```

Most urgent first: prompts, then errors, then finished turns with the last lines of the reply
(`batti scan 20` for more lines). Each line shows the terminal, the folder, how long it has waited
and, for a finished turn, what you asked.

```
batti on | off | status     off gives every terminal its own colour back
batti demo                  show the three looks in this terminal
```

`batti` is on the PATH of Claude's Bash tool while the plugin is enabled. For your own shell, clone
the repo and link it: `ln -s "$PWD/bin/batti" ~/.local/bin/batti`.

### In your status line

`batti segment` prints one short line about the *other* sessions, such as `2 need you · 1 done`, and
nothing when none wait. In [ccstatusline](https://github.com/sirmalloc/ccstatusline), add a Custom
Command widget with the full path to `bin/batti` followed by `segment`. Any status line that can run
a command works the same way; it takes about 0.03 s.

### Colours

The defaults suit dark terminal profiles. For a light one, set your own before starting Claude:

```
export BATTI_ASK=#ffe2b8 BATTI_ERROR=#ffd0d0 BATTI_DONE=#d6f5e0
```

## `tile`: put the terminals in a grid (macOS)

Many sessions also means many windows. `tile` arranges them in an even grid, oldest first.

```
tile --dry          print where each Terminal window would go, move nothing
tile                grid the Terminal windows on the main display
tile terminal 2     ... on display 2        tile terminal all   ... over every display
tile chrome         the same for Google Chrome windows
```

Windows in full screen or Split View are left alone. macOS asks once for permission to control
Terminal or Chrome (Automation); splitting tabs into windows also needs Accessibility.

**Keep the grid.** `tile --watch` stays running and re-grids when a window opens, closes, is
minimised or restored. To run it at login, copy `bin/tile` somewhere stable (the plugin folder
moves on every update) and save this as `~/Library/LaunchAgents/local.tile.plist`, with your path:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0"><dict>
  <key>Label</key><string>local.tile</string>
  <key>ProgramArguments</key><array>
    <string>/usr/bin/osascript</string><string>-l</string><string>JavaScript</string>
    <string>/Users/YOU/.local/bin/tile</string><string>--watch</string>
  </array>
  <key>RunAtLoad</key><true/><key>KeepAlive</key><true/>
</dict></plist>
```

Then `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/local.tile.plist`.

## How it works

- `hooks/hooks.json` registers `batti.py hook` for ten events (session start and end, prompt
  submitted, tool finished or failed, permission request, notification, interrupt, stop, stop
  failure). Each event rewrites `~/.claude/batti/<session_id>.json`.
- On a change of state the hook finds the Claude process above it, takes its tty and writes the
  colour there. A pulsing look runs as one small detached process that exits as soon as the session
  moves on, the window closes or Claude quits.
- The hook prints nothing, always exits 0 and takes about 0.03 s per event (measured on an M-series
  Mac).
- The record holds the first 300 characters of your prompt and the last 6,000 of the reply, for
  `scan`. It is readable only by you (mode 0600), never leaves the machine, and is deleted when the
  session ends.

## Limits

- **Tested on:** macOS Terminal.app with Claude Code 2.1.358. iTerm2 and Linux terminals accept the
  same escape sequence but are not tested yet; neither is tmux, or Claude Code installed through npm.
- A long command you have just approved keeps pulsing until it finishes: Claude Code has no hook
  event for "the dialog was answered".
- Sessions with no terminal (`claude -p`, background sessions) get a record but no colour.
- The terminal's own colour can't be read from outside it, so the tint is a fixed colour, not a
  blend with your theme.
- `tile` reads which windows are in full screen through private macOS calls; if a macOS update
  removes them it stops and moves nothing.

## Check

```
python3 test_batti.py          # 19 checks; a pty stands in for the terminal
claude plugin validate .
```

## Related

[claude-eta](https://github.com/harshece16/claude-eta) predicts how long the current turn will take,
in the status line. Batti tells you when a session wants you back.

MIT licence.
