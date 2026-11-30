# Focus audit

D00 T02 §10, narrowed to launcher cases by Resolute-SDK `D00 T01 §3` (the five UI library and adopted-flasher headful cases now live and are audited in `sdk/tests/focus-audit.md`). Every place the launcher suite can put a window on the desktop, take the foreground, or hold input, with its disposition. `scripts/fence-debt.py` and `scripts/fence-inventory.py` read the fenced rows below: each named case must end a fenced run green or on the `Night-owed:` list.

The two tiers:

- **default**: background-safe. Windows are hidden and disabled (`sdk/tests/ui_host.h`), input arrives through `SendMessageW`, and the focus guard (`sdk/tests/focus_guard.cpp`) fails any case that shows a window, takes the foreground, holds the capture, or leaves a window behind. `ctest --preset debug` and `ctest --preset release` run this tier, any time.
- **fenced**: headful. The case needs the desktop, carries `[headful]` (excluded from the default presets), opens with the fence's gate (`sdk/tests/fence.h`), and declares its placement in a `[place:...]` tag the guard checks. `ctest --preset headful` runs it in the quiet-hours window or on the night runner's idle signal; `ctest --preset headful-visible` runs it on demand.

Synthetic input: none. No test calls `SendInput`, `keybd_event`, or `mouse_event`; every input is a message sent to a window the test owns.

## Test-side sites

| Site | Cases | Disposition | Tier | Placement intent |
| --- | --- | --- | --- | --- |
| `tests/launcher_wndproc_test.cpp` hidden launcher window | `Launcher WndProc ignores out-of-range and wrong-sender IDC_SIDEBAR WM_COMMAND` | keep: hidden disabled window, never shown | default | none: never visible |
| `scripts/capture-window.ps1` over the launcher | `Launcher capture, light at 100 percent`, `Launcher capture, dark at 100 percent` | fence: a capture needs the window on screen and in the foreground (the script fails closed otherwise) | fenced | `[place:dpi96]`: the capture proves rendering at 100 percent, so the window sits on the monitor at 96 DPI |
| `scripts/capture-window.ps1` over the launcher | `Launcher capture, light at 150 percent`, `Launcher capture, dark at 150 percent` | fence: as above | fenced | `[place:dpi144]`: the capture proves rendering at 150 percent, so the window sits on the monitor at 144 DPI |
| `tests/launcher_headful_test.cpp` pair case over the launcher | `Launcher pair at 150 percent compares against the composed baseline` | fence: a capture needs the window on screen and in the foreground; compares region by region against the section 10 baseline of record and never writes `docs/captures/runs/` (D00 T02 section 12) | fenced | `[place:dpi144]`: the pair proves rendering at 150 percent, so the launcher sits on the monitor at 144 DPI |
