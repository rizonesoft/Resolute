# C++ Thread-Safety and Memory-Safety Hot-Spot Audit (2026-11-25)

- Repository: `Resolute`
- Audited SHA: `0443c5d37b748b42c8a894aa8c159fea46721aba`
- Eligible project-owned C++ files: 34 (`*.cpp`, `*.h`, `*.hpp`, `*.cc`, `*.c`, excluding `sdk/` and `reskit/`)
- Scoring rule: sum of `git grep -Ec` line counts across five patterns (`threads`, `locks`, `atomics`, `callbacks`, `buffers`), sorted by total descending then path ascending; select top `min(5, nonzero)` files (or 0 if none match).

Patterns:
- `threads`: `std::thread|std::jthread|CreateThread|_beginthreadex|QueueUserWorkItem|SetTimer`
- `locks`: `std::mutex|std::shared_mutex|std::lock_guard|std::unique_lock|CRITICAL_SECTION|SRWLOCK|AcquireSRWLock`
- `atomics`: `std::atomic|Interlocked`
- `callbacks`: `PostMessage|SendMessage|RegisterWaitForSingleObject|SetWinEventHook|WndProc|CALLBACK|std::function`
- `buffers`: `reinterpret_cast|memcpy|memmove|memset|strcpy|wcscpy|sprintf|swprintf|new \[|malloc|HeapAlloc|VirtualAlloc|data\(\)|\.get\(\)`

| Rank | File | Total | Threads | Locks | Atomics | Callbacks | Buffers | Sel |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 1 | `tests/focus_guard.cpp` | 22 | 1 | 8 | 0 | 8 | 5 | yes |
| 2 | `tests/ui_headful_test.cpp` | 18 | 2 | 0 | 1 | 12 | 3 | yes |
| 3 | `src/main.cpp` | 16 | 0 | 0 | 0 | 3 | 13 | yes |
| 4 | `tests/focus_hook/focus_hook.cpp` | 13 | 0 | 0 | 1 | 2 | 10 | yes |
| 5 | `tests/ui_coverage_test.cpp` | 12 | 0 | 0 | 0 | 12 | 0 | yes |
| 6 | `tests/fixtures/fixtures.cpp` | 9 | 0 | 0 | 0 | 0 | 9 | no |
| 7 | `tests/parity/parity.cpp` | 9 | 0 | 0 | 0 | 0 | 9 | no |
| 8 | `tests/ui_render_test.cpp` | 9 | 0 | 0 | 0 | 3 | 6 | no |
| 9 | `tests/sdk_safety_audit_test.cpp` | 7 | 0 | 0 | 0 | 7 | 0 | no |
| 10 | `tests/ui_driven_test.cpp` | 6 | 0 | 0 | 0 | 6 | 0 | no |
| 11 | `tests/ui_host.h` | 4 | 0 | 0 | 0 | 4 | 0 | no |
| 12 | `tests/focus_hook_test.cpp` | 3 | 0 | 0 | 0 | 1 | 2 | no |
| 13 | `tests/helpers/refdata_blob.h` | 3 | 0 | 0 | 0 | 0 | 3 | no |
| 14 | `tests/fence_test.cpp` | 2 | 0 | 0 | 0 | 0 | 2 | no |
| 15 | `tests/helpers/flasher.cpp` | 2 | 0 | 0 | 0 | 2 | 0 | no |
| 16 | `tests/visual_pair_util.h` | 1 | 0 | 0 | 0 | 0 | 1 | no |

Selected files (5):
- `tests/focus_guard.cpp`
- `tests/ui_headful_test.cpp`
- `src/main.cpp`
- `tests/focus_hook/focus_hook.cpp`
- `tests/ui_coverage_test.cpp`

## Round 1: astra (`gpt-6.2-astra` via `codex`)

- Writer: agy
- Run: 2026-11-25T20:45:13Z
- Candidate: 0443c5d37b748b42c8a894aa8c159fea46721aba
- Effort: medium
- Writer model: gemini-pro-orchestrator
- Lenses: adversarial, integration, source-defect, consistency, quality, optimization, design, thread-safety, memory-safety
- Lines: 53
- Digest: 8941b2e7c87de15a

**Needs attention.** I verified that HEAD was `0443c5d37b748b42c8a894aa8c159fea46721aba` and reviewed the full contents of all five selected files. I traced SDK calls against the commit in `sdk.json`, `49e9e51d7af9397c6cf9d3749275b10bee5ffb6b`. The evidence below is static. I did not run a headful test or reproduce a crash.

1. **P1. The launcher trusts a window message as an array index.** `src/main.cpp:318`. **Path:** Desktop automation or another same-integrity process sends the launcher a sidebar `WM_COMMAND` with an out-of-range notification value. **Evidence:** traced. Line 317 takes the high word directly from the message. Line 318 indexes `kCategories` before checking either the range or the originating control. Line 321 passes the resulting label to `FilterByCategory`, which dereferences it at line 40. An invalid message can therefore cause an out-of-bounds read and crash the launcher.

2. **P1. Reordering the sidebar makes a valid selection display the wrong category.** `src/main.cpp:318`. **Path:** A user chooses **Move Up** or **Move Down** on a category, then selects the moved row. **Evidence:** traced. The pinned SDK swaps its displayed `m_items` at `shared/resolute-ui/src/controls/sidebar.cpp:877` and `:887`. Mouse and keyboard selection report the displayed index at `:782` and `:1082`. The launcher resolves that index against the original `kCategories` order, then uses the wrong label for both the filter and status text at `src/main.cpp:321` and `:326`. A bounds check fixes finding 1 but leaves this failure intact.

3. **P1. The focus guard can approve a case after losing the evidence needed to judge it.** `tests/focus_guard.cpp:501`. **Path:** The observer stalls during case teardown, posting the release request fails, or Windows cannot map the loss counter for readback. **Evidence:** traced. Line 500 zeros `g_lost`. Line 501 ignores a failed post or wait, and lines 179–183 silently close a mapping if readback fails. Line 521 then accepts zero. A late observer can also write `g_lost` at line 180 while the test thread reads or resets it. Adoption and release share the same auto-reset event at lines 172 and 186, so a late acknowledgment can satisfy the next request. `Drain` independently ignores flush failure at line 418 before removing the accumulated events. Each request needs an identifiable completion, and failure to obtain the records must invalidate the case.

4. **P1. The capture guard only checks the test runner’s GUI thread.** `tests/focus_guard.cpp:493`. **Path:** A case leaves mouse capture on a window owned by a secondary GUI thread or an adopted process. **Evidence:** traced. `testCaseEnded` passes `GetCapture()` from the listener thread to `Check`. `GetCapture()` reports capture for the calling thread. The PID-aware census inspects visibility and lifetime at lines 450–454, but never queries capture for the other GUI threads. The guard can consequently report zero violations while a watched window still holds the mouse.

5. **P2. Launcher startup invalidates windows across the desktop on every empty-state animation frame.** `src/main.cpp:533`. **Path:** Ordinary launcher startup, including startup with installed extensions. A DPI change reaches the same defect at line 429. **Evidence:** traced. `WM_CREATE` creates four controls at lines 250–260 and omits `contentView`. Line 533 nevertheless calls `ShowEmpty`. In the pinned SDK, `shared/resolute-ui/src/controls/contentview.cpp:71` schedules an animation whose update calls `Repaint` at line 74. `Repaint` passes the null member HWND to `InvalidateRect` at line 49. This causes desktop-wide redraws while the launcher itself has no empty-state window to display. [Win32 `InvalidateRect` contract](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-invalidaterect)

6. **P2. Observer shutdown closes synchronization handles before proving the observer has exited.** `tests/focus_guard.cpp:307`. **Path:** The observer is delayed past five seconds or the quit message cannot be posted. **Evidence:** traced. Lines 306–312 discard the post and wait results, close the thread and event handles, and clear `g_thread`. A live observer can subsequently call `SetEvent` at lines 142, 172 or 186 using a closed or recycled handle. On startup, lines 279–283 likewise ignore event creation and readiness failures. If thread creation fails, the early return in `Stop` leaves the successfully created events open.

7. **P2. A popup driver timer can survive its case and act on a later popup.** `tests/ui_headful_test.cpp:111`. **Path:** Popup creation fails, the popup closes before the first 50 ms tick, or timer installation fails. **Evidence:** traced. `ShowScripted` discards the timer ID. Only `Drive` kills it, so an early return from `PopupMenu::Show` leaves the timer armed. The next case overwrites `g_script` at line 110. A stale callback can then send that case’s keys, destroy its owner, or post `WM_QUIT` at line 75. Conversely, if `SetTimer` fails, the modal loop has no driver or five-second deadline. Line 115 also removes any pending `WM_QUIT`, including a genuine shutdown request that the SDK modal loop deliberately reposted.

8. **P2. The overflow-menu worker’s deadline does not bound the modal call.** `tests/ui_headful_test.cpp:232`. **Path:** The system menu appears after the worker’s last poll, or a key post fails while the modal menu remains open. **Evidence:** traced. The worker exits after 100 polls without canceling the UI thread’s menu. Lines 225 and 228–230 also ignore `PostMessageW` failure. The UI thread enters the SDK’s `TrackPopupMenu` through lines 237–238 and can remain there after the worker exits. It never reaches `join` or the assertion until someone dismisses the menu or the outer test timeout kills the process.

9. **P2. The hook’s last-resort failure event leaks handles and has unsynchronized ownership.** `tests/focus_hook/focus_hook.cpp:93`. **Path:** Both marker destinations are unwritable and the adopted process raises multiple focus or show events. In-context callbacks can execute on different GUI threads. **Evidence:** traced. Each callback opens or creates another event handle and assigns it to the same `g_failMutex` at lines 93–95. Even serial callbacks lose every previous handle. Concurrent callbacks additionally race on the slot, and the release export at lines 102–105 closes whichever handle occupies it. The guard already retains its own event handle at `tests/focus_guard.cpp:399`.

10. **P2. Two path readers treat a required buffer size as a successful string read.** `tests/focus_guard.cpp:319` and `tests/ui_headful_test.cpp:471`. **Path:** An operator runs from a long checkout path or uses a long temporary-directory path. **Evidence:** traced. Both calls use uninitialized `MAX_PATH` arrays and accept any nonzero result before constructing a `std::wstring` from the array. Both APIs can return the required size when the buffer is too small. Neither call site establishes that a terminated string was written. The guard uses the result for marker creation and deletion, and the capture case embeds it in a child command line. [Win32 `GetTempPathW` contract](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-gettemppathw) · [Win32 `GetCurrentDirectory` contract](https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-getcurrentdirectory)

11. **P2. Refresh reports success without rescanning extensions, and repeated requests interfere.** `src/main.cpp:357`. **Path:** A user adds or removes an extension and clicks Refresh, or presses Alt+R twice within two seconds. **Evidence:** traced. The scan runs at line 258. The Refresh handler only starts an animation, then writes `Ready` at line 371. Each invocation starts another animation against the same status bar and icon ID. The first completion hides progress and removes the spinner while the later request is still updating it.

12. **P2. Valid extension metadata can produce incorrect catalogue entries.** `src/main.cpp:54`. **Path:** An extension producer emits formatted JSON with a line break after a colon, or a description containing an escaped quote. **Evidence:** traced. The scanner skips space, tab and colon, but rejects the line break. Line 58 stops at the first quote even when escaped. Lines 126–144 consume the resulting empty or truncated strings as the extension’s name, description, version and category. A valid category can disappear from its sidebar filter.

13. **P2. Launcher sorting can disagree with both the values and the displayed sort indicator.** `src/main.cpp:386`. **Path:** A user sorts by Size or selects a category after sorting. **Evidence:** traced. Lines 67–76 format sizes into display strings before the comparator applies `_wcsicmp`. Ascending order therefore places `10 KB` before `2 KB`. Separately, `FilterByCategory` at line 38 rebuilds the visible vector in discovery order. The selection handler at lines 321–324 leaves the existing sort indicator in place without reapplying its ordering.

14. **P2. A Windows theme change overrides the launcher’s explicit Light or Dark choice.** `src/main.cpp:443`. **Path:** A user selects an explicit launcher appearance and Windows later broadcasts `ImmersiveColorSet`. **Evidence:** traced. The handler unconditionally sets the active palette from `IsDarkMode()`. That function reads the Windows personalization setting at pinned `shared/resolute-ui/src/theme.cpp:137`, while `SetDark` at line 202 changes the palette flag without changing the selected mode. The launcher can consequently report one mode while rendering the other palette.

15. **P2. The overflow-order regression test discards the ordering it claims to verify.** `tests/ui_coverage_test.cpp:296`. **Path:** A toolbar change rearranges hidden commands or duplicates one while preserving menu membership. **Evidence:** traced. The test inserts menu IDs into `std::set`, which sorts and deduplicates them. Lines 314–318 check only that previous members remain and Refresh eventually appears. The headful test also derives its expected Refresh position from the current menu builder at `tests/ui_headful_test.cpp:200`. Both tests can pass with the wrong menu order.

16. **P2. Failure unwinding can leave a live control window pointing at a destroyed C++ wrapper.** `tests/ui_coverage_test.cpp:331` and `tests/ui_headful_test.cpp:241`. **Path:** An animation fails to settle or a headful assertion aborts after toolbar creation. **Evidence:** traced. The explicit `DestroyWindow` calls at `tests/ui_coverage_test.cpp:332` and `tests/ui_headful_test.cpp:244` are skipped. In both cases the toolbar wrapper unwinds before its parent host. The pinned toolbar destructor only cancels animations at `shared/resolute-ui/src/controls/toolbar.cpp:10`. Its HWND still holds the wrapper address in `GWLP_USERDATA` at line 625, and message handlers retrieve it at line 628. This leaves a dangling WndProc target during teardown, precisely when the harness needs to preserve the original failure.

17. **P3. Extracted extension icons have no releasing owner.** `src/main.cpp:133`. **Evidence:** traced. `ExtractIconExW` returns an owned `HICON`, line 137 puts it in the raw `ListItem::icon` field, and neither the clear at line 89 nor launcher shutdown calls `DestroyIcon`. The current implementation scans once, bounding the leak to one handle per successfully extracted icon for the process lifetime.

18. **P3. Every case pays at least 100 ms for fixed observer sleeps.** `tests/focus_guard.cpp:416`. **Evidence:** traced. The listener calls `Drain` at lines 472 and 490. Each call sleeps for 50 ms before attempting the flush acknowledgment, including cases with no adopted process or pending records. That adds at least ten seconds per hundred cases while providing no delivery guarantee when the observer is delayed.

19. **P3. The launcher maintains a background brush that its paint handler never uses.** `src/main.cpp:454`. **Evidence:** traced. `UpdateBrushes` allocates the palette brush at line 169. Every `WM_PAINT` allocates and deletes another at lines 454–456. The class registration separately hardcodes `RGB(30, 30, 30)` at line 499 even though the pinned design contract defines the `background` role and its light and dark values at `DESIGN.md:55` and `:78`.

20. **P3. A non-ASCII executable name can fail the visual-pair fixture check.** `tests/ui_headful_test.cpp:629`. **Evidence:** traced. The capture command carries fixture names as UTF-16 at lines 458–465. The assertion constructs `expectedUtf8` by narrowing each `wchar_t` to one `char`. That does not encode UTF-8, so a correctly recorded Unicode filename can fail the comparison at line 631.

LENS adversarial: findings
LENS integration: findings
LENS source-defect: findings
LENS consistency: findings
LENS quality: findings
LENS optimization: findings
LENS design: findings
LENS thread-safety: findings
LENS memory-safety: findings
HIGHEST: P1
OVERALL: needs-attention

- Implemented: #1 Added `resolute_launcher::ResolveSidebarCommandLabel` in `src/launcher_guard.h` (called directly by `src/main.cpp:316-320`) validating `IDC_SIDEBAR` `WM_COMMAND` sender HWND and category index bounds in 74d2020c5c79c612fcf4c51b69ccfaab91792913, c8a7804e8f33b3f28e6d4821d5988f315a345951, and 5dd51e6d9399480dab4920b80f8e41fd9a7d6adf; verified directly through `src/main.cpp`'s production `WndProc` via `tests/launcher_wndproc_test.cpp` (`Launcher WndProc ignores out-of-range and wrong-sender IDC_SIDEBAR WM_COMMAND`, failed with unchecked `src/main.cpp:319:38` with UBSan `runtime error: index 99 out of bounds for type 'const SidebarItem[6]'`, `rc=8`, passes after fix under sanitizer preset) plus helper unit tests in `tests/sdk_safety_audit_test.cpp`.
- Filed: D00 T04 §49 (#2 reordered sidebar category resolution in `src/main.cpp:318`).
- Filed: D00 T04 §50 (#3 fail-closed focus-guard evidence readback, per-request correlation, and locked `g_lost` in `tests/focus_guard.cpp:501`).
- Filed: D00 T04 §50 (#4 cross-thread and adopted-process mouse capture verification in `tests/focus_guard.cpp:493`).
- Implemented: #5 Guarded `contentView.UpdateDpi` and `contentView.ShowEmpty` in `src/main.cpp:432, 536` on `contentView.Handle()` and guarded `ContentView::Repaint`/`ShowEmpty` on `m_hwnd` (with `bool Repaint()`) in `Resolute-SDK` `d6138208ffd9ae7b842fc7b538eb30b2bbe22482` (pinned in `sdk.json`) in 74d2020c5c79c612fcf4c51b69ccfaab91792913 and c8a7804e8f33b3f28e6d4821d5988f315a345951; verified via `tests/sdk_safety_audit_test.cpp` (`Uncreated ContentView ShowEmpty and Repaint do not invalidate desktop windows`, failed before null-HWND guard on `REQUIRE_FALSE( cv.Repaint() )`, `rc=8`, passes after fix under sanitizer preset).
- Filed: D00 T04 §50 (#6 proving observer thread exit before closing synchronization handles in `tests/focus_guard.cpp:279-312`).
- Filed: D00 T04 §50 (#7 RAII popup driver timer cleanup and `WM_QUIT` preservation in `tests/ui_headful_test.cpp:111`).
- Filed: D00 T04 §50 (#8 bounding modal overflow menu dismissal on worker deadline expiry in `tests/ui_headful_test.cpp:225-238`).
- Filed: D00 T04 §50 (#9 synchronized, leak-free failure-event handle ownership in `tests/focus_hook/focus_hook.cpp:93`).
- Filed: D00 T04 §50 (#10 capacity-checked `GetTempPathW` and `GetCurrentDirectoryW` buffers in `tests/focus_guard.cpp:319` and `tests/ui_headful_test.cpp:471`).
- Filed: D00 T04 §49 (#11 real extension rescan and single-flight progress animation on Refresh in `src/main.cpp:357`).
- Filed: D00 T04 §49 (#12 multiline JSON and escaped-quote parsing for extension metadata in `src/main.cpp:54`).
- Filed: D00 T04 §49 (#13 numeric Size sorting and re-applying active sort after `FilterByCategory` in `src/main.cpp:38, 386`).
- Filed: D00 T04 §49 (#14 preserving explicit Light/Dark launcher mode on `ImmersiveColorSet` in `src/main.cpp:443`).
- Filed: D00 T04 §50 (#15 asserting exact ordered overflow menu IDs instead of `std::set` in `tests/ui_coverage_test.cpp:296` and `tests/ui_headful_test.cpp:200`).
- Filed: D00 T04 §50 (#16 RAII `DestroyWindow` teardown before wrapper destruction on Catch2 failure unwind in `tests/ui_coverage_test.cpp:331` and `tests/ui_headful_test.cpp:241`).
- Filed: D00 T04 §49 (#17 releasing extracted `HICON` handles on rescan and shutdown in `src/main.cpp:133`).
- Filed: D00 T04 §50 (#18 replacing fixed 50 ms observer sleeps in `Drain` with event-driven sync in `tests/focus_guard.cpp:416`).
- Filed: D00 T04 §49 (#19 reusing the palette background brush in `WM_PAINT` and removing hardcoded `RGB(30, 30, 30)` in `src/main.cpp:454, 499`).
- Filed: D00 T04 §50 (#20 proper UTF-16 to UTF-8 conversion for non-ASCII visual-pair fixture names in `tests/ui_headful_test.cpp:629`).
