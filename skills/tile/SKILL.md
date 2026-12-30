---
name: tile
description: Arrange the user's Terminal (or Chrome) windows in an even grid on one display, macOS only. Use when the user asks to sort, tile, grid, arrange or tidy their terminal windows.
---

macOS only (it scripts Terminal and Google Chrome through `osascript`). `tile` is on the Bash tool's PATH
while this plugin is enabled.

- `tile --dry` prints where each Terminal window would go and moves nothing. Run this first and show it.
- `tile` grids the Terminal windows, oldest first, on the main display. `tile terminal 2` uses display 2,
  `tile terminal all` spreads over every display, `tile chrome` does the same for Chrome windows.
- Windows in full screen or Split View are left alone.

The first run makes macOS ask the user to let the terminal control Terminal or Chrome (Automation), and
splitting tabs into windows needs Accessibility. Those prompts are the user's to answer: tell them what
appeared and wait. To re-grid automatically whenever a window opens or closes, point them at the
"Keep the grid" section of the README instead of setting up a background agent unasked.
