---
schema_version: 1
id: framework-core
domain: 01-framework
status: draft
title: "TODO-01 -- Framework Core"
depends_on: [cpp-toolchain-and-gates, cpp-test-backbone]
track: F1
---

# TODO-01 -- Framework Core

> **Goal:** One framework that every tool consumes, owning everything a Resolute tool does before it does anything specific: startup, settings, logging, localization, update, elevation, preferences, About, DPI, and theme. Written once, so a correction lands once.

> [!IMPORTANT]
> **Current state (verified 2026-09-16):** None of this exists in C++. In the AutoIt tree it exists fourteen times. `ReBar.au3` is 1,556 lines of pure framework and every tool carries a near-copy of it: all fourteen privately define `_SetWorkingDirectories`, `_GenerateIniFile`, `_LoadConfiguration`, and `_SaveConfiguration`; thirteen privately define `_ShowPreferencesDlg` and `_SetProcessPriority`; thirteen carry a private `Includes/Localization.au3` of 122 to 491 lines. Roughly 21,000 of that tree's 43,000 lines are those copies. The measurable consequence is that seven tools write settings into a `.lng` file and seven into `.ini`, because the path was typed out fourteen separate times. Every script also carries `#AutoIt3Wrapper_Res_HiDpi=N`, so the whole suite renders bitmap-scaled on a high-resolution display.
>
> <!-- claim: exists resolute_au3/SDK/Concrete/ReBar/ReBar.au3 -->
> <!-- claim: lines resolute_au3/SDK/Concrete/ReBar/ReBar.au3 = 1556 -->
> <!-- claim: count "ReBar Framework" resolute_au3/SDK/Concrete/ReBar/ReBar.au3 = 4 -->
> **Note 2026-11-15:** the fourteen-script `Res_HiDpi=N` count above was measured on 2026-09-16 and is no longer re-measured here: each AutoIt tool is leaving for its own repository (`docs/plans/2026-11-15-app-split.md`), so the count in this tree falls with every move. The measurement stands as recorded.

## Inputs

- [`resolute_au3/SDK/Concrete/ReBar/ReBar.au3`](../../resolute_au3/SDK/Concrete/ReBar/ReBar.au3) -- the framework being ported, and the closest thing to a specification this file has
- [`resolute_au3/SDK/Includes/`](../../resolute_au3/SDK/Includes) -- the shared includes `ReBar` consumes: `About.au3`, `Update.au3`, `Logging.au3`, `Localization.au3`, `Versioning.au3`
- -> XREF: [`00-workspace/TODO-01 §4`](../00-workspace/TODO-01-toolchain-and-gates.md) -- the build this framework is the first real consumer of
- -> XREF: [`00-workspace/TODO-02 §1`](../00-workspace/TODO-02-test-backbone.md) -- the harness these assertions run under
- -> XREF: [`00-workspace/TODO-03 §3`](../00-workspace/TODO-03-codebase-intake.md) -- the UI library this framework adopts, renamed by that section
- -> XREF: [`01-framework/TODO-02 §1`](./TODO-02-design-system.md) -- the design contract every surface here is held to
- -> XREF: [`02-repair-contract/TODO-01 §1`](../02-repair-contract/TODO-01-repair-contract.md) -- the second layer, which sits on this one
- -> XREF: [`03-launcher/TODO-01 §1`](../03-launcher/TODO-01-launcher.md) -- the launcher, this framework's first product consumer
- -> XREF: [`04-tools-port/TODO-01 §1`](../04-tools-port/TODO-01-tool-ports.md) -- the ports, every one of which consumes this
- -> XREF: [`07-quality/TODO-01 §1`](../07-quality/TODO-01-quality-bar.md) -- the conformance profile, which is largely "consumes this framework correctly"
- -> XREF: [`08-docs-localization/TODO-01 §2`](../08-docs-localization/TODO-01-docs-and-localization.md) -- the language packs the localization layer loads
- -> XREF: D01 T03 §1 -- the surface specification this framework builds from ([TODO-03](./TODO-03-framework-surfaces.md))

## Outcome

- A tool is the framework plus its own logic, and its own logic is the only thing in its source file.
- Settings live in one place, written by one writer, and survive a restart.
- Every tool logs, in one format, to one place.
- Every surface string resolves from a pack, and a missing key is reported rather than rendered blank.
- The update check works, and can announce a consolidation in the user's language.
- A privileged action is refused by name when the privilege is absent.
- Every window is DPI-correct and follows the system theme.
- A tool placed alone in an empty folder still does all of the above.
- A tool that crashes says so, leaves a report, and leaves its repair undoable.
- Two copies of a tool cannot change the same thing at the same time.
- Every tool can be run unattended from a script and branched on by its exit code.

**Adjacency:** list=not-applicable (the framework holds no records a user browses; the tools built on it do); document=applicable @ D01 T01 §7; settings=applicable @ D01 T01 §2; reporting=applicable @ D01 T01 §3; notifications=applicable @ D01 T01 §5; permissions=applicable @ D01 T01 §6; audit=applicable @ D01 T01 §3; exchange=applicable @ D01 T01 §4; reverse=not-applicable (the framework changes nothing on a user's system; the repair contract owns undo)

**Adjacency rationale:** Settings anchors on §2 because the settings writer is the single defect this framework exists to stop recurring, and it is the surface every other section reads through. Exchange anchors on §4 because a language pack is a file a translator edits by hand and hands back, which makes it untrusted input with an encoding and a missing-key story rather than a lookup table. Audit and reporting pair on §3 because the log is both, and the AutoIt suite demonstrated what happens when six tools skip it.

## Implementation Order

| Order | Section | Deliverable                                     | Depends On             | Status |
| :---: | :-----: | ----------------------------------------------- | ---------------------- | :----: |
|   1   |   §1    | Application shell and lifecycle                 | D00 T01 §4, D00 T02 §1 |  [ ]   |
|   2   |   §2    | Settings: one writer, one path                  | §1                     |  [ ]   |
|   3   |   §3    | Logging and the log surface                     | §1, D01 T03 §4         |  [ ]   |
|   4   |   §4    | Localization and the pack loader                | §2                     |  [ ]   |
|   5   |   §5    | Update check and consolidation announcement     | §2, §4, §8, D01 T03 §5 |  [ ]   |
|   6   |   §6    | Elevation and its refusal path                  | §3, §4, §8, D01 T03 §6 |  [ ]   |
|   7   |   §7    | Adopt the UI library and its surfaces           | §4, D00 T03 §3, D01 T03 §1, D01 T03 §2, D01 T03 §3, D01 T02 §8, D01 T02 §9 |  [ ]   |
|   8   |   §8    | Extend the UI library for the tools             | §7                     |  [ ]   |
|   9   |   §9    | Standalone proof in an empty folder             | §2, §4, §5, §7         |  [ ]   |
|  10   |   §10   | Crash handling and single instance              | §1, §2, §3, §8, D01 T03 §6     |  [ ]   |
|  11   |   §11   | Command line and exit codes                     | §1, §3, §6             |  [ ]   |
|  12   |   §12   | About dialog, from the registry                 | §7, D06 T01 §10, D01 T03 §7 |  [ ]   |
|  13   |   §13   | F1 context help through the surface map         | §7, D06 T01 §14        |  [ ]   |
|  14   |   §14   | Embedded dataset loader                         | §1, D00 T06 §2, D00 T06 §5 |  [ ]   |

---

## 1. Application Shell and Lifecycle

> **Moved:** 2026-12-07 to docs/plans/2026-11-15-app-split.md (moved to rizonesoft/Resolute-SDK: 05-framework/TODO-01-framework-core.md section 1, commit `3f19613`).


**Surface:** no

Everything else in this file hangs off the shell. It decides what a tool is structurally, and getting the seam wrong here is what produced fourteen copies last time.

**Fidelity:** no surface of its own. The shell constructs windows; the surfaces live in §7.
**Needs:** C++ toolchain (compile)

**Groomed 2026-11-13 (found when this section came up to be built):** two items sat here that this section cannot run. "Apply the saved process priority and the memory-trim behaviour at startup" reads values `§2` persists, and `§2` depends on this section; it moves to `§2`. "Prove the incompatibility and shutdown notices row by row" needs the message dialogs, which `§8` builds after `§7`; it moves to `§10`, which now depends on `§8`. For the same reason `§5` (the update notices) and `§6` (the refusal) now depend on `§8`: each shows a message, and no message dialog exists before `§8`. This section still raises the incompatibility and shutdown conditions; it hands them to the notice layer through a seam that `§10` proves.

- [ ] Create the source layout exactly as `AGENTS.md` declares it, before writing any framework code. Done when: every directory in that table exists and every later section can name its target file without inventing one. Cheaper substitute that fails the checkpoint: letting each section choose its own file, which is how fourteen tools came to hold fourteen settings paths.
- [ ] Define the tool descriptor in `src/framework/ToolDescriptor.h`: display name, short name, version, product URL, update short name, and icon. Done when: the type carries values only and no behavior, and a tool supplies one to start.
- [ ] Implement startup: resolve working directories, load configuration, initialize logging, resolve the language, construct the main window, in a documented order. Done when: the order is written in the header and a tool with a minimal descriptor starts.
- [ ] Implement shutdown: persist configuration, flush the log, release resources. Done when: a forced close still writes the configuration, proven by a readback.
- [ ] Draw the seam explicitly: the framework owns lifecycle and shared surface, the tool owns its own logic and its own window contents. Done when: the seam is documented and nothing tool-specific exists on the framework side.
- [ ] Add assertions for the lifecycle order and the shutdown persist. Done when: both run under Catch2.
- [ ] Start with no splash and close with no Donate dialog (`docs/framework/string-audit.md`, `D01 T03 §7`): the tool's window is its first surface, no delay is added to startup to show a message, closing raises nothing but shutdown's own notice, and nothing writes a `[Donate]` section or the computer's name to the settings file, an existing section being left as it is. Done when: the audit's rows naming this section each name a check here that passes, the settings file compared before and after a first run and close. **Filed 2026-11-13** from `D01 T03 §7`.
- [ ] Commit: `"framework: application shell and lifecycle"`

- [ ] Extend `scripts/conformance-check.py` with evaluators for `C01` when this section ships (or record there why a clause needs none): a shipped-owner clause without an evaluator is a checker error by design (`D07 T01 §3`), so the gate goes red until the evaluator lands. Done when: the matrix cells for `C01` evaluate to pass or fail from this section's evidence, quoted in the checkpoint.
**Test checkpoint:** A minimal tool built on the shell starts and exits cleanly for both architectures. The documented startup order matches the asserted order. A forced close persists configuration, proven by readback. All three quoted.
-> XREF: D01 T03 §6 -- the incompatibility and shutdown notices this section raises
-> XREF: D01 T03 §7 -- the verdicts that remove the splash and the Donate dialog from startup and shutdown

## 2. Settings: One Writer, One Path

> **Moved:** 2026-12-07 to docs/plans/2026-11-15-app-split.md (moved to rizonesoft/Resolute-SDK: 05-framework/TODO-01-framework-core.md section 2, commit `3f19613`).


**Surface:** no

This section exists because the AutoIt suite typed its settings path fourteen times and got it wrong seven times. One writer, one resolver, and no tool ever computes a settings path again.

**Fidelity:** no surface of its own; the preferences dialog in §7 is the surface.
**Needs:** C++ toolchain (compile)

- [ ] Implement the settings path resolver from the tool descriptor, producing exactly one path per tool. Done when: no tool can compute its own path, because the framework exposes no way to. Cheaper substitute: a helper that returns a directory and lets each tool append its own filename, which is precisely the AutoIt failure.
- [ ] Implement typed read and write with defaults, backed by an `.ini` matching the format the AutoIt tools use. Done when: a file written by the AutoIt tool reads back identically through the new reader, proven on a committed fixture.
- [ ] Write atomically and read back before reporting success. Done when: a write to a read-only location reports failure rather than claiming success, and the original file is intact afterwards.
- [ ] Route settings by mode: installed resolves under `%LOCALAPPDATA%\Rizonesoft\<Tool>\` (Local, because machine-specific settings must not roam; cost of changing is one constant), portable resolves to `<Tool>.ini` next to the exe, matching the AutoIt locations, with any deviation recorded and reasoned. Done when: both modes resolve to those locations and the Local-over-Roaming choice is recorded with its cost.
- [ ] Detect the mode in a fixed order: a next-to-exe `<Tool>.ini` wins and its `Portable` key decides (absent-or-1 means portable, 0 means installed and the local file is ignored); otherwise the Inno install marker written by `D06 T01 §3` means installed; otherwise the tool is portable and the local ini is created on first write. Done when: each rule is asserted on fixtures, including `Portable=0` beside the exe resolving installed, and a startup log line names the mode, the path, and the rule that fired.
- [ ] Fail loud when portable resolves in a directory the tool cannot write. Done when: startup reports the cause naming the directory, rather than falling back silently or dying on first write.
- [ ] Migrate an existing `<Tool>.lng` settings file to `<Tool>.ini` on first start, with a log line. Done when: a fixture `.lng` taken from the AutoIt tree migrates and the line is written.
- [ ] Add assertions for round trip, defaults, atomic-write failure, migration, and the four mode-detection rules. Done when: eight assertions run.
- [ ] Record why settings stay INI rather than moving to JSON, TOML, the registry, or a packaged store, with the cost of changing. Done when: this section names the AutoIt readback parity, portable file-beside-exe, dependency-free, and human-editable reasons, states that structured per-tool data lives in a data file rather than settings, and states the migration a future format would owe.
- [ ] Apply the saved process priority and the memory-trim behaviour at startup (groom 2026-09-23 gap scan) : `D01 T03 §2` specifies the priority combo and the reduce-memory checkbox and `§2` persists them, but nothing applies either, so both are settings with no consumer, and `AGENTS.md` names process priority as framework-owned. Done when: a saved priority reads back as the process's priority class after startup, the save-above-high guard refuses silently raising past High, and the reduce-memory setting drives one trim path, each quoted from a drive. **Moved 2026-11-13** from `§1`, which is built before these values can be persisted.
- [ ] Commit: `"framework: one settings writer and one settings path"`

- [ ] Extend `scripts/conformance-check.py` with evaluators for `C02`, `C03` when this section ships (or record there why a clause needs none): a shipped-owner clause without an evaluator is a checker error by design (`D07 T01 §3`), so the gate goes red until the evaluator lands. Done when: the matrix cells for `C02`, `C03` evaluate to pass or fail from this section's evidence, quoted in the checkpoint.
**Test checkpoint:** `ctest` runs eight settings assertions green. An `.ini` written by the shipped AutoIt tool reads back identically. Mode detection is asserted per rule with the startup line quoted; portable in a read-only directory fails naming the directory. A write to a read-only target reports failure with the original intact. A fixture `.lng` migrates with its log line. All quoted.

## 3. Logging and the Log Surface

> **Moved:** 2026-12-07 to docs/plans/2026-11-15-app-split.md (moved to rizonesoft/Resolute-SDK: 05-framework/TODO-01-framework-core.md section 3, commit `3f19613`).


**Surface:** yes

Six of fourteen AutoIt tools write no log at all, including every browser optimizer, which terminates and restarts a user's browser silently. In the framework this is one implementation no tool can opt out of by forgetting.

**Fidelity:** the shared log viewer, against `docs/captures/house-style/`.
**Job:** a user or a support reader can find out what a tool did to their machine and when. Consumer: the log files, read back by the viewer.
**Treatment:** one line per action, written through a single call no tool can bypass, including actions the user did not trigger explicitly. Cheaper substitute that fails the checkpoint: logging only user-initiated actions, which leaves every scheduled or automatic operation invisible.
**Chrome:** consume the framework's standard window and list surface. Do not build a second log format.
**Needs:** C++ toolchain (compile)

- [ ] Implement the log writer with the AutoIt log format preserved, so existing readers and support habits still work. Done when: a line written by the new writer matches the shape of one from the AutoIt tool, compared on a fixture.
- [ ] Implement the action log call every destructive or notable operation uses. Done when: it is the only way to write a log line and takes the action and its target as arguments.
- [ ] Honor the enable switch and the size cap, with rotation. Done when: disabling stops the writes and a small cap triggers rotation, both observed.
- [ ] Guarantee a log line cannot be lost for an action already performed. Done when: an action followed by forced termination still leaves its line, proven by a driven run.
- [ ] Add assertions for format, rotation, and the disable switch. Done when: three assertions run.
- [ ] Resolve the log directory per mode, mirroring `§2`'s settings path (groom 2026-09-23 gap scan) : the crash report (`§10`), the restore record (`D02 T01 §4`), the launcher's suite log viewer (`D03 T01 §5`), and Repair History (`D05 T04 §2`) all need the log location, and no item provides one while the Verification forbids tool-side paths. Done when: one resolver returns the portable and installed log directories, every consumer calls it, and a fixture proves both modes, quoted.
- [ ] Give the log surface what it shows (`D01 T03 §4`, `docs/framework/log-surface.md`): every line is written with its level as an argument, never inferred from its text; the writer tells a listener when it has added a line (with that level), rotated the file, cleared it, stopped being able to write (with the path and the Windows reason) or recovered, without the listener rereading the file; and the count of lines written at the error level since an action started comes from those levels. Done when: a listener fixture receives each of the five notifications, a line's with the right level and a stop's with its reason (a seeded full disk and a refused folder), a plain line containing the word "error" is counted as plain, and nothing in the writer inspects a message's text. **Filed 2026-11-13** from `D01 T03 §4`.
- [ ] Commit: `"framework: one log format, one log writer"`

- [ ] Extend `scripts/conformance-check.py` with evaluators for `C04`, `C05` when this section ships (or record there why a clause needs none): a shipped-owner clause without an evaluator is a checker error by design (`D07 T01 §3`), so the gate goes red until the evaluator lands. Done when: the matrix cells for `C04`, `C05` evaluate to pass or fail from this section's evidence, quoted in the checkpoint.
**Test checkpoint:** Three logging assertions run green. A line from the new writer matches the AutoIt shape on a fixture. Disabling produces no writes; a small cap rotates. An action followed by forced termination still leaves its line. All quoted.
-> XREF: D01 T03 §4 -- the log surface this writer feeds

## 4. Localization and the Pack Loader

> **Moved:** 2026-12-07 to docs/plans/2026-11-15-app-split.md (moved to rizonesoft/Resolute-SDK: 05-framework/TODO-01-framework-core.md section 4, commit `3f19613`).


**Surface:** no

`Firemin` has 35 language packs and three browser tools built from the same source have none. In the framework a tool cannot have fewer languages than the framework does, because it does not own the loader.

**Fidelity:** no surface of its own; every surface in §7 renders through it.
**Needs:** C++ toolchain (compile)

- [ ] Implement the pack loader reading the existing `.lng` format, so the 35 packs in `resolute_au3/Resolute/Language/Firemin/` load unchanged. Done when: all 35 load and their key counts are reported.
- [ ] Resolve a key through tool pack, then common pack, then the built-in English fallback. Done when: the order is asserted and a key present only in the common pack resolves.
- [ ] Report missing keys rather than rendering blank. Done when: driving a tool with a deliberately incomplete pack lists every key the surface asked for and did not get.
- [ ] Treat a pack as untrusted input: wrong encoding, truncated file, or duplicate key produces a named message and a log line, not a crash. Done when: three malformed fixture packs are handled and each produces its message.
- [ ] Support the language list in preferences, resolving display names without hardcoding them per tool. Done when: the list renders for every pack present.
- [ ] Add assertions for resolution order, missing-key reporting, and the three malformed cases. Done when: five assertions run.
- [ ] Resolve the language as `docs/framework/language-page.md` specifies (`D01 T03 §3`): an empty or absent `Language` means the Windows display languages in the user's order, the first with a usable pack winning (matching `iw` for Hebrew and `no` for Norwegian Bokmal, and a region-less pack for a regional request), else English; a stored code whose pack is gone or unreadable means English, with the reason kept for the page. Done when: each case is driven with fixture packs and a stubbed Windows language list, and the resolved language is asserted. **Filed 2026-11-13** from `D01 T03 §3`.
- [ ] Report each pack's state for the Language page (`D01 T03 §3`): for every `.lng` file in the language folder, its file name, its own name, whether it can be used, the reason when it cannot (wrong encoding, truncated, no `[Language]` section, duplicate key), a `Code` that disagrees with the file name, and the share of the tool's keys it translates, counting a key the language's common pack supplies as translated; English is always reported, from the built-in text when no `en.lng` exists. Done when: fixture packs for each state are scanned and every field is asserted, and a missing or unreadable folder reports as such; the scan runs off the UI thread and reports when it ends. **Filed 2026-11-13** from `D01 T03 §3`.
- [ ] Hold a second language for the Preferences dialog (`D01 T03 §3`): the dialog previews a chosen language and opens in the stored one while the rest of the tool keeps the language it started with, so the loader resolves strings for two languages at once, and a pack is read whole and checked before the dialog switches to it. Done when: a fixture resolves one key in two languages side by side, and a pack corrupted after the scan is refused at the switch with its reason while the first language keeps resolving. **Filed 2026-11-13** from `D01 T03 §3`.
- [ ] Commit: `"framework: localization and the pack loader"`

- [ ] Extend `scripts/conformance-check.py` with evaluators for `C06`, `C07` when this section ships (or record there why a clause needs none): a shipped-owner clause without an evaluator is a checker error by design (`D07 T01 §3`), so the gate goes red until the evaluator lands. Done when: the matrix cells for `C06`, `C07` evaluate to pass or fail from this section's evidence, quoted in the checkpoint.
**Test checkpoint:** All 35 Firemin packs load with key counts reported. Resolution order is asserted. An incomplete pack produces a missing-key list. Three malformed packs each produce a named message and a log line. All quoted.
-> XREF: D01 T03 §3 -- the Language page that shows what this loader resolves and reports

## 5. Update Check and Consolidation Announcement

> **Moved:** 2026-12-07 to docs/plans/2026-11-15-app-split.md (moved to rizonesoft/Resolute-SDK: 05-framework/TODO-01-framework-core.md section 5, commit `3f19613`).


**Surface:** yes

The update mechanism already works and its file format is already deployed to users. What it cannot do is tell somebody their product has been consolidated into another one, which four retiring products need it to do.

**Fidelity:** the update notice, against `docs/captures/house-style/`.
**Job:** a user learns a newer version exists, or that their product has been consolidated into another one, in their own language. Consumer: the update file on the server, and the notice on screen.
**Treatment:** the server supplies a successor name only, and the language pack supplies the sentence around it. Cheaper substitute that fails the checkpoint: a free-text message from the server, which reaches every user in one language regardless of their own.
**Chrome:** consume the framework's message layer and localization loader. Do not build a second notice dialog.
**Needs:** C++ toolchain (compile)

- [ ] Implement the check against `<UpdateServer>/<ShortName>.ru`, with `.ruz` on a beta build, matching the AutoIt behavior. Done when: both resolve correctly for a descriptor and the AutoIt URLs are reproduced exactly.
- [ ] Parse the update file's `[Update]` section with `LatestBuild` and `UpdateURL`, ignoring unknown keys. Done when: a file carrying extra keys parses without error, which is what keeps already-shipped builds compatible.
- [ ] Add the optional `Successor` key carrying a display name only, rendered through a language-pack template. Done when: a fixture update file naming a successor produces the announcement in the pack's language. Cheaper substitute that fails the checkpoint: a free-text message from the server, which arrives in one language regardless of the user's.
- [ ] Handle the offline and malformed cases without blocking startup. Done when: for a check that ran by itself, an unreachable server and a truncated file each produce one log line, the status bar's result line and no notice; and for a check the user asked for, the same two failures each produce the explanatory notice `docs/framework/update-notices.md` specifies, all four observed. **Corrected 2026-11-13 (`D01 T03 §5`'s plan review):** "no dialog" was written for every check, which would leave a user who pressed Check for updates with no answer.
- [ ] Honor the check frequency setting, including never. Done when: each setting is driven and the observed behavior matches.
- [ ] Add assertions for URL derivation, unknown-key tolerance, the successor template, and the offline path. Done when: four assertions run.
- [ ] Honour the update dialog's don't-show-again choice and validate every link the update file carries (groom 2026-09-23 gap scan) : `D01 T03 §5` specifies the `CheckBox_NoUpdate` control with no setting key or consumer here, and the dialog opens `UpdateURL` and the successor link from the downloaded file unchecked (`resolute_au3/SDK/Includes/Update.au3:98`). Done when: the checkbox writes one settings key that suppresses the next notice for that version, quoted, and a non-https or unknown-host link is refused with one log line and the registry home link opened instead, from a fixture file.
- [ ] Parse the update file's version for both old and new clients (groom 2026-09-23 gap scan) : AutoIt clients compare a whole-number `LatestBuild` (`Update.au3:93`, `:109`) and the C++ dialog compares versions (`D01 T03 §5`), but this section parses only `LatestBuild`. Done when: the parser reads the version key `D06 T01 §5` defines, falls back to `LatestBuild` when it is absent, and a fixture file carrying both proves the C++ client reads the version, quoted.
- [ ] Run the check as `docs/framework/update-notices.md` specifies (`D01 T03 §5`): off the UI thread as a task of the status layer, one at a time, cancellable, ended as a failure when it has not finished within 15 seconds; its failures told apart (no connection, a connection refused or reset, a server whose identity cannot be verified, the server refusing with its status, a response that is not an update file, a time-out, and anything else with its Windows reason) and handed to the notice with the caller that asked (the user, or the schedule); a skipped version suppressing only a notice from a scheduled check; and `UpdateLastCheck` and the successor's show-once record (`UpdateSuccessorShown`) written through the settings writer with read-back, a write that fails being logged and never changing the result the user is shown. Done when: each failure is produced from a fixture server and arrives named, a cancel leaves no notice, a seeded slow server ends at the limit, and the skip and show-once rules are driven for both callers with settings read-back. **Filed 2026-11-13** from `D01 T03 §5`.
- [ ] Commit: `"framework: update check and the consolidation announcement"`

**Test checkpoint:** Four update assertions run green. A fixture naming a successor renders the announcement from the language pack, quoted in two languages. A file with unknown keys parses. An unreachable server produces one log line and no notice for a check that ran by itself, and the explanatory notice for one the user asked for. All quoted.

## 6. Elevation and Its Refusal Path

> **Moved:** 2026-12-07 to docs/plans/2026-11-15-app-split.md (moved to rizonesoft/Resolute-SDK: 05-framework/TODO-01-framework-core.md section 6, commit `3f19613`).


**Surface:** yes

Every AutoIt tool requests elevation at startup and then assumes it holds for the session. None re-checks at the action. This section puts the check where the damage would happen.

**Fidelity:** the refusal notice, reusing the shared message dialog in `docs/captures/house-style/`. No new dialog.
**Job:** a user without the privilege a tool needs is told which action needs what, before anything is changed. Consumer: the log, and the action path that does not run.
**Treatment:** the check sits immediately before the privileged call, not at startup. Cheaper substitute that fails the checkpoint: checking once at startup and treating the answer as true for the session, which is what all fourteen AutoIt tools do.
**Chrome:** consume the framework's message layer and logging. Do not build a second refusal dialog.
**Needs:** C++ toolchain (compile)

- [ ] Implement the elevation check as a guard taking the action name and returning whether it may proceed. Done when: it is the only elevation primitive the framework exposes.
- [ ] Refuse by name: the message states which action needs what privilege, before anything is attempted. Done when: an unelevated session produces the named refusal and nothing is changed.
- [ ] Log every refusal exactly once. Done when: a refused action writes one line naming the tool and the action, asserted.
- [ ] Support the case where a tool can still do something useful unelevated. Done when: the framework exposes the distinction and this section records that each tool declares its own answer.
- [ ] Add assertions for the guard, the refusal message, and the single log line. Done when: three assertions run unelevated.
- [ ] Decide the manifest execution level and add the elevated relaunch (groom 2026-09-23 gap scan) : this section only refuses, `D01 T03 §6` requires the refusal to offer a next step, and `D03 T01` assumes tools prompt for UAC at launch, but no item decides `asInvoker` against `requireAdministrator`; with the latter the guard never fires in the window and its checkpoint is unreachable. Done when: the decision is dated with its reason, the refusal offers "restart as administrator" that relaunches with the same command line and writes one log line, and both the unelevated refusal and the elevated relaunch are driven, quoted.
- [ ] Prove the elevation refusal row by row against `docs/framework/notices.md`'s matrix (`D01 T03 §6`): the refusal's text and buttons, and its three outcomes (agreed, declined as a non-error, refused or failed). Done when: every matrix row naming this section names a check here that passes. **Filed 2026-11-13** from `D01 T03 §6`.
- [ ] Commit: `"framework: gate privileged actions at the call site"`

- [ ] Extend `scripts/conformance-check.py` with evaluators for `C31` when this section ships (or record there why a clause needs none): a shipped-owner clause without an evaluator is a checker error by design (`D07 T01 §3`), so the gate goes red until the evaluator lands. Done when: the matrix cells for `C31` evaluate to pass or fail from this section's evidence, quoted in the checkpoint.
**Test checkpoint:** Three elevation assertions run green in an unelevated session, each proving the action was refused by name, nothing changed, and exactly one log line was written. The refusal message is quoted.
-> XREF: D01 T03 §6 -- the refusal notice this section shows

## 7. Adopt the UI Library and Its Surfaces

> **Moved:** 2026-12-07 to docs/plans/2026-11-15-app-split.md (moved to rizonesoft/Resolute-SDK: 05-framework/TODO-02-framework-surfaces.md sections 1, 2, and 3, commit `3f19613`).


**Surface:** yes

Most of this section already exists. `shared/resolute-ui` is 6,865 lines of Direct2D and DirectWrite carrying theme, typography, DPI, animation, icons, and six controls, and it renders the launcher today at 1.39 MB fully static. What it does **not** have is an About dialog, a preferences host, or any binding to the settings and localization layers built in §2 and §4.

This section connects the two, and it is adoption rather than construction. DPI and dark mode are not built here: Direct2D is vector-crisp by construction and the theme system already carries a semantic palette with four elevation levels, animated crossfade, DWM accent reading, and high-contrast detection.

**Fidelity:** the standard tool window, the About dialog, and the preferences dialog, against `docs/captures/house-style/`. Layout and terminology match the captures; DPI and theme are the approved deviations.
**Job:** a user recognizes any tool in the suite as part of one product, and changes a shared setting in the place they already know. Consumer: the rendered surfaces, and the settings writer behind preferences.
**Treatment:** one implementation of each surface, parameterized by the tool descriptor. Cheaper substitute that fails the checkpoint: a base surface each tool is free to override, which is how fourteen About dialogs drifted apart.
**Chrome:** consume the framework's own settings writer and localization loader. A tool may add a preferences page; it may not fork the dialog.
**Needs:** C++ toolchain (compile)

- [ ] Bind the UI library's text rendering to the localization loader from §4, so every string on every control resolves from a pack. Done when: driving with an incomplete pack lists the missing keys and nothing renders as bare English.
- [ ] Bind the theme mode to the settings writer from §2, so light, dark, and follow-system persist. Done when: each is driven and survives a restart, proven by readback.
- [ ] Build the About dialog on the library's controls, from the tool descriptor, with no per-tool copy (**Groomed 2026-09-23:** the registry-backed rows arrive with `D06 T01 §17`, moved from this file's §12; this item ships the dialog every tool has before the registry exists). Done when: two different tools render correct About dialogs with no tool-side code.
- [ ] Build the preferences host covering language, logging, update frequency, and process priority. Done when: every control persists through the §2 writer and survives a restart.
- [ ] Let a tool add its own preferences page without forking the host. Done when: a tool contributes a page and the framework's pages are unchanged.
- [ ] Account for the surface: every control on all three surfaces is working or deferred to a named section. Done when: the account is written and each deferral resolves.
- [ ] Compare each rendered surface against its house-style capture and list every difference. Done when: three comparisons are recorded and each difference is either approved or fixed.
- [ ] Build the per-tool log surface `D01 T03 §4` specifies (groom 2026-09-23 gap scan) : `§3` builds the writer before the UI library is adopted, so the surface it is titled for (level icons, copy, follow-tail, clear, the empty state, the three failure presentations, the General page Clear button, and File > Logging open-file and open-folder) has no build item. Done when: every control on the `D01 T03 §4` spec is working on a driven tool window or deferred to a named section, quoted.
- [ ] Wire every Help and File menu target to a real destination (groom 2026-09-23 gap scan) : `D01 T03 §1` specifies update check, publisher home, downloads, support, and issue creation, but only the About and F1 entries have build items. Done when: each target opens the destination the tool descriptor names (re-pointed at the `D06 T01 §10` registry when it ships), driven per entry with the launcher seam mocked, quoted.
- [ ] Prove the standard window row by row against `docs/framework/standard-window.md`'s action and state matrix (`D01 T03 §1`): one behavioural check per row (each menu item, the heading icon, each acting status bar segment, each message button), driving the trigger and asserting the expected result and the failure presentation the row names, including that a tool's interface has no call to add, remove or reorder a menu item. Done when: every matrix row names a check here that passes, and a row without one fails the account. **Filed 2026-11-13** from `D01 T03 §1`'s plan review (a specification cannot prove behaviour, so its matrix's rows are checked where the window is built).
- [ ] Prove the Preferences dialog row by row against `docs/framework/preferences.md`'s matrix (`D01 T03 §2`): one behavioural check per row, driving the trigger and reading back the control, the settings file and, where the row names one, the consumer (the process priority from Windows, the log writer, the trim timer, the scheduled update check). Done when: every matrix row names a check here that passes. **Filed 2026-11-13** from `D01 T03 §2`.
- [ ] Activate the smoke run's preferences step per tool: `scripts/smoke-run.py` (`D07 T01 §4`) opens Preferences in each tool once this dialog exists, changes one setting, saves, and reads it back. Done when: the smoke report shows the preferences step run, not skipped, for every tool built on the framework. **Arrived 2026-11-13** from `D07 T01 §4`'s deferral, which named the specification `D01 T03 §2` where the build is here.
- [ ] Prove the Language page row by row against `docs/framework/language-page.md`'s matrix (`D01 T03 §3`): one behavioural check per row, driving the trigger and reading back the control, the settings file and the language the dialog and the restarted tool show, with fixture packs for each faulty state. Done when: every matrix row names a check here that passes. **Filed 2026-11-13** from `D01 T03 §3`.
- [ ] Prove the tool-page contract row by row against `docs/framework/tool-pages.md`'s matrix (`D01 T03 §3`): a fixture tool declares a page using every control kind, with an action whose effect and whose failure are both driven and read back, and a second fixture declares each refused form; one behavioural check per row. Done when: every matrix row names a check here that passes, and the declaration check a tool's own suite runs is shown failing on a refused page. **Filed 2026-11-13** from `D01 T03 §3`.
- [ ] Prove the log surface row by row against `docs/framework/log-surface.md`'s matrix (`D01 T03 §4`): one behavioural check per row, driving the trigger and reading back the list, the clipboard, the log file and, for the window's place, the settings file across a restart, with fixture logs for each failure and one above 100 MB, and the writer made to stop and recover while the surface is open. Done when: every matrix row names a check here that passes. **Filed 2026-11-13** from `D01 T03 §4`.
- [ ] Prove the update notices row by row against `docs/framework/update-notices.md`'s matrix (`D01 T03 §5`): one behavioural check per row, against a fixture update server, reading back the notice, the settings file and the log. Done when: every matrix row names a check here that passes. **Filed 2026-11-13** from `D01 T03 §5`.
- [ ] Open every link at the user's own level (`D01 T03 §5`): a link the framework opens (the Help menu's, the update notices', About's) starts the browser as the signed-in user, not with the tool's administrator rights, when the tool is elevated. Done when: an elevated fixture tool opens a link and the started process is shown running without elevation, quoted, and a failure to start it that way reports `Link_Open_Failed` and does not fall back to starting it elevated. **Filed 2026-11-13** from `D01 T03 §5`.
- [ ] Build no Donate surface (`docs/framework/string-audit.md`, `D01 T03 §7`): no strip in the window, no Help menu item, no tip in About. Done when: the audit's row naming this section names a check here that passes, a UI Automation walk of the window, both menus and About that invokes every link and pressable element and finds none opening a payment or donation address, and a search of the built executable and its English pack finding no payment address and none of the six cut keys, so a strip kept under other words still fails. **Filed 2026-11-13** from `D01 T03 §7`.
- [ ] Commit: `"framework: standard window, about, and preferences"`

- [ ] Extend `scripts/conformance-check.py` with evaluators for `C11`, `C12`, `C13` when this section ships (or record there why a clause needs none): a shipped-owner clause without an evaluator is a checker error by design (`D07 T01 §3`), so the gate goes red until the evaluator lands. Done when: the matrix cells for `C11`, `C12`, `C13` evaluate to pass or fail from this section's evidence, quoted in the checkpoint.
**Test checkpoint:** Two different tools render correct About dialogs with no tool-side code. Every preferences control persists and survives a restart, proven by readback. The three rendered surfaces are compared against their captures with differences listed. Captures committed under `docs/captures/runs/`.

-> XREF: D06 T01 §17 -- the About dialog specified in full, rendered from the registry (moved from this file's §12 on 2026-09-23)

-> XREF: D01 T02 §8 -- the menu bar and popup menu the standard window's menus are built with
-> XREF: D01 T02 §9 -- the form controls the Preferences dialog is built with
-> XREF: D07 T01 §4 -- the smoke run whose preferences step this section activates
-> XREF: D01 T03 §4 -- the log surface this section builds and proves
-> XREF: D01 T03 §5 -- the update notices this section proves, and whose links it opens
-> XREF: D01 T03 §7 -- the verdict that removes every Donate surface

## 8. Extend the UI Library for the Tools

> **Moved:** 2026-12-07 to docs/plans/2026-11-15-app-split.md (moved to rizonesoft/Resolute-SDK: 05-framework/TODO-02-framework-surfaces.md section 4, commit `3f19613`).


**Surface:** yes

The library has six controls, built for a launcher that browses and launches things. The repair tools need surfaces it does not have: a per-item result list that reconciles, a progress surface, and the standard message and confirmation dialogs every destructive action goes through.

This section is where those are added **to the library**, not to a tool. Getting that wrong is how the AutoIt suite grew fourteen private progress bars.

**Fidelity:** the new controls against the existing library's visual language and `TODO-ux.md`, captured at four scalings and in both appearances.
**Job:** a repair tool can show what it did, how far along it is, and what it is about to destroy, using controls the whole suite shares. Consumer: the rendered surfaces, and the repair contract that drives them.
**Treatment:** every new surface added to the shared library. Cheaper substitute that fails the checkpoint: adding a result list to the first tool that needs one, which is how fourteen private progress bars happen.
**Chrome:** extend `shared/resolute-ui`. No tool defines its own control. Every new control is held to [`DESIGN.md`](../../DESIGN.md).
**Needs:** Windows host (build/test)

- [ ] Add the result list control: one row per item with an outcome, a reason, and reconciling counts. Done when: a fixture set of mixed outcomes renders and the counts add up, captured.
- [ ] Add the progress surface, covering both determinate and indeterminate work. Done when: both render and a long operation remains responsive, captured.
- [ ] Add the message and confirmation dialogs, including the destructive confirmation that names what will be changed. Done when: every dialog the plan calls for exists in the library and no tool defines its own.
- [ ] Verify the new controls at 100, 125, 150, and 200 percent, and in both appearances. Done when: all four scalings and both appearances are captured with nothing clipped.
- [ ] Extend the Lucide icon set as the new controls require, keeping application icons out of it. Done when: every glyph a control needs resolves, and application icons remain per-tool Rizonesoft assets.
- [ ] Hold the new controls to the existing UX standard. Done when: `TODO-ux.md` is named as the standard and each new control's animation and focus behavior is checked against it.
- [ ] Commit: `"framework: extend the ui library for the repair tools"`

**Test checkpoint:** The result list renders a mixed fixture set with reconciling counts. Both progress modes render and stay responsive. Every dialog the plan calls for exists in the library, proven by search showing no tool-side dialog. All new controls captured at four scalings and in both appearances. Captures committed under `docs/captures/runs/`.

## 9. Standalone Proof in an Empty Folder

> **Moved:** 2026-12-07 to docs/plans/2026-11-15-app-split.md (moved to rizonesoft/Resolute-SDK: 05-framework/TODO-01-framework-core.md section 10, commit `3f19613`).


**Surface:** no

Every tool is distributed on its own. This section proves the framework did not quietly introduce a dependency on a suite install, which is the failure that would otherwise surface only after shipping.

**Fidelity:** no surface of its own; this section re-drives the surfaces from §7 in a different environment.
**Needs:** Windows host (build/test)

- [ ] Define the standalone layout: exactly what files a single tool ships with and where it finds each. Done when: the layout is documented and reconciled against the `Doors/` convention used by Complete Windows Repair. Cheaper substitute: assuming the suite layout and discovering the gap at release.
  -> XREF: D07 T01 §1 -- the conformance profile, which states standalone-ness as BEHAVIOUR and deliberately names no paths, waiting on this item for the layout

  **This item owns a decision another section was told to wait for, recorded 2026-09-17 when `D07 T01 §1` shipped.** The brainstorm record says the layout "needs reconciling before the conformance profile is written". The profile was written anyway, by stating the requirement as behaviour: a tool alone in an empty directory starts, localizes, shows About, and checks for updates. That clause is true under the shipped suite's `Language/<Tool>/` plus shared `Logging/` and `Docs/<Tool>/` root **and** under Complete Windows Repair's one-folder `Doors/` convention, so this item is free to choose either without invalidating the profile. What the profile therefore cannot check is whether a tool put its files in the **agreed** place, only that it needs nothing outside its folder. Closing that gap is this item's, and `D07 T01 §3` turns the chosen layout into a check.
- [ ] Place one built tool alone in an empty directory with only its own files and start it. Done when: it starts, localizes, shows About, opens preferences, and checks for updates, all captured.
- [ ] Prove it writes its settings and its log in that directory and nowhere else. Done when: a file-system trace shows no write outside the tool's own folder, quoted.
- [ ] Prove no shared root is required. Done when: the tool runs on a machine with no `Resolute/` directory anywhere.
- [ ] Add the standalone check to the harness so a later change cannot silently break it. Done when: the assertion runs and fails if a framework surface reaches outside the tool folder.
- [ ] Commit: `"framework: prove a tool runs standalone in an empty folder"`

- [ ] Extend `scripts/conformance-check.py` with evaluators for `C14`, `C15` when this section ships (or record there why a clause needs none): a shipped-owner clause without an evaluator is a checker error by design (`D07 T01 §3`), so the gate goes red until the evaluator lands. Done when: the matrix cells for `C14`, `C15` evaluate to pass or fail from this section's evidence, quoted in the checkpoint.
**Test checkpoint:** A built tool alone in an empty directory starts, localizes, shows About, opens preferences, and checks for updates, all captured. A file-system trace shows no write outside its own folder. The machine has no `Resolute/` directory during the run. The harness assertion fails when a surface reaches outside. All quoted.

## 10. Crash Handling and Single Instance

> **Moved:** 2026-12-07 to docs/plans/2026-11-15-app-split.md (moved to rizonesoft/Resolute-SDK: 05-framework/TODO-01-framework-core.md section 7, commit `3f19613`).


**Surface:** yes

Two lifecycle guarantees the plan assumed and never assigned. Both matter more here than in ordinary software, because these tools are running on a machine that is **already broken** and several of them are mid-way through changing a registry or an ACL when something goes wrong.

**Fidelity:** the crash notice, reusing the framework's message dialog. No new dialog.
**Job:** a tool that fails does so visibly and recoverably, and a user cannot accidentally run two copies of a tool that is changing their system. Consumer: the crash report on disk, and the second instance that does not start.
**Treatment:** the restore record flushed before the process dies, so an interrupted repair is still undoable. Cheaper substitute that fails the checkpoint: a crash handler that writes a report and exits, leaving a half-applied repair with no record of what was already done.
**Chrome:** consume the framework's logging, message layer, and the repair contract's restore record.
**Needs:** Windows host (build/test)

- [ ] Install an unhandled-exception and structured-exception handler in the framework startup, so every tool gets one. Done when: a deliberately faulted fixture tool produces a report rather than the Windows crash dialog, and no tool installs its own handler, proven by search.
- [ ] Write a crash report naming the tool, its version, the action in progress, and the fault. Done when: a faulted run writes one to the log directory and its path is shown to the user.
- [ ] **Flush the repair contract's restore record before the process dies.** Done when: a tool faulted mid-repair still leaves a record covering what it had already changed, and `Repair History` can undo it, proven by driving `D05 T04 §2` against the wreckage.
- [ ] Say something useful to the user rather than nothing. Done when: the notice names the tool, states whether the machine was changed, and points at the report, captured.
- [ ] Enforce a single instance per tool, keyed by tool and by installation. Done when: launching a second copy focuses the first rather than starting, proven by driving it twice.
- [ ] Decide and record the portable exception. Done when: this section states whether a portable copy on a USB stick may run alongside an installed copy, dated, with the cost of changing it. Cheaper substitute that fails the checkpoint: a global mutex that silently blocks a technician's portable copy because the machine has the suite installed.
- [ ] Prove the guard holds where it matters. Done when: two copies of a repair tool cannot run a repair simultaneously against the same target, asserted.
- [ ] Build the crash notice's restart offer (groom 2026-09-23 gap scan) : `D01 T03 §6` specifies the restart offer and its buttons, and this section writes the report without it. Done when: after a seeded crash the notice offers restart, restart relaunches the tool with its command line less any argument `§11`'s grammar marks as a one-time action (so a repair started from the command line is not run again), and dismiss exits with one log line, driven, quoted. **Corrected 2026-11-13 (`D01 T03 §6`'s plan review):** "with its command line" would have repeated the action that crashed.
- [ ] Build restart on request (`D01 T03 §3`, the Language page's "Restart now"): the running instance starts the same executable with the same working directory and the same command line, less any argument `§11`'s grammar marks as a one-time action, plus a handoff the new instance recognises, at the level the first is running at; the new instance answers that it has started, is not refused by the single-instance guard, and waits for the first to exit before it reads the settings; the first instance runs the framework's shutdown and exits only after that answer. A start that fails, or is not answered within 10 seconds, leaves the first instance open and running, ends any half-started second instance, and reports why; the wait never blocks the UI thread and can be cancelled, which ends the second instance and leaves the first as it was. Done when: a driven restart ends with one instance running with the same arguments, having read the settings the first one wrote at shutdown; a seeded start failure and a seeded missing answer each leave the first instance open with its message and no second process, quoted. **Filed 2026-11-13** from `D01 T03 §3`.
- [ ] Prove the crash and single-instance notices row by row against `docs/framework/notices.md`'s matrix (`D01 T03 §6`): the three cases of what the computer holds, the report's fields and place, the notice at the next start when none could be shown, and a first instance that cannot be brought forward. Done when: every matrix row naming this section names a check here that passes. **Filed 2026-11-13** from `D01 T03 §6`.
- [ ] Prove the incompatibility and shutdown notices row by row against `docs/framework/notices.md`'s matrix (`D01 T03 §6`): the tool started on a Windows below the one it declares, and a shutdown whose settings cannot be written, including Windows ending the session. Done when: every matrix row naming this section names a check here that passes. **Filed 2026-11-13** from `D01 T03 §6`. **Moved 2026-11-13** from `§1`, which is built before the message dialogs of `§8` exist; `docs/framework/notices.md`'s rows name this section now.
- [ ] Commit: `"framework: crash handling and single instance"`

- [ ] Extend `scripts/conformance-check.py` with evaluators for `C19` when this section ships (or record there why a clause needs none): a shipped-owner clause without an evaluator is a checker error by design (`D07 T01 §3`), so the gate goes red until the evaluator lands. Done when: the matrix cells for `C19` evaluate to pass or fail from this section's evidence, quoted in the checkpoint.
**Test checkpoint:** A deliberately faulted fixture tool produces a report, not the Windows crash dialog, and no tool installs its own handler, proven by search. A tool faulted mid-repair leaves a usable restore record, proven by undoing it from `Repair History`. The notice names the tool and whether the machine changed, captured. A second launch focuses the first. Two copies cannot repair the same target simultaneously, asserted.
-> XREF: D01 T03 §3 -- the Language page whose restart this section builds
-> XREF: D01 T03 §6 -- the crash and single-instance notices this section shows

## 11. Command Line and Exit Codes

> **Moved:** 2026-12-07 to docs/plans/2026-11-15-app-split.md (moved to rizonesoft/Resolute-SDK: 05-framework/TODO-01-framework-core.md section 8, commit `3f19613`).


**Surface:** no

Every tool in this suite is something an IT administrator would want to run across fifty machines from a script, and today the plan gives them no way to. A repair tool that can only be driven by a human is half a product for that audience.

**Fidelity:** no surface of its own; the command line is the surface, and `--help` is its documentation.
**Job:** an administrator can run any tool unattended, capture what it did, and branch on whether it worked. Consumer: the exit code, the log, and the transcript.
**Treatment:** one argument grammar across every tool, defined in the framework, so learning one tool teaches all of them. Cheaper substitute that fails the checkpoint: per-tool argument parsing, which is the settings-path defect in a new place.
**Chrome:** consume the framework's logging and the repair contract's transcript. No tool parses its own arguments.
**Needs:** C++ toolchain (compile)

- [ ] Define the shared grammar in the framework: the verbs every tool understands, and the options every tool accepts. Done when: the grammar is documented, and a tool adds its own verbs without touching the parser.
- [ ] Support unattended operation. Done when: a tool runs its main action with no window and no prompt, writes its transcript to a given path, and returns, proven by driving a fixture repair from a script.
- [ ] **Define the exit codes once**, so a script can branch. Done when: success, nothing-to-do, partial, refused-for-privilege, and failed are distinct documented values, and a fixture run of each returns the expected one.
- [ ] Never perform a destructive action unattended without an explicit flag. Done when: an unattended destructive run without the flag refuses and returns the refusal code, and the flag's name states what it authorises.
- [ ] Implement `--help` and `--version` for every tool, generated from the tool descriptor and the registered verbs. Done when: both work on two different tools with no tool-side code.
- [ ] Honour the elevation contract on the command line. Done when: an unattended run without the required privilege refuses by name, returns the refusal code, and changes nothing.
- [ ] Record what the command line deliberately cannot do. Done when: anything reachable only through the window is listed, so an administrator is not left guessing.
- [ ] Add a shared "open item" verb to the command-line grammar (groom 2026-09-23 gap scan) : `D03 T02` requires that launching from a symptom opens the named repair item, not just the tool (`TODO-02-launcher-surfaces.md:161`), and the grammar has no verb for it. Done when: `--open <item-id>` (or the grammar's chosen spelling) selects the named item or surface on start, an unknown id refuses by name with the documented exit code, and `D03 T01 §6` consumes it, quoted.
- [ ] Give every framework notice its unattended form, and prove it row by row against `docs/framework/notices.md`'s matrix (`D01 T03 §6`): in an unattended run no notice is shown and nothing waits; a refused action, a crash, a second start, too old a Windows and settings that cannot be saved each write their line to the log and the transcript and return the documented code, a failed save at closing leaving the action's own code as it was. Done when: every matrix row naming this section names a check here that passes, and a code exists for a run that could not start because the tool is already running. **Filed 2026-11-13** from `D01 T03 §6`.
- [ ] Commit: `"framework: one command-line grammar and one set of exit codes"`

- [ ] Extend `scripts/conformance-check.py` with evaluators for `C20` when this section ships (or record there why a clause needs none): a shipped-owner clause without an evaluator is a checker error by design (`D07 T01 §3`), so the gate goes red until the evaluator lands. Done when: the matrix cells for `C20` evaluate to pass or fail from this section's evidence, quoted in the checkpoint.
**Test checkpoint:** A fixture repair runs unattended from a script with no window, writes its transcript, and returns. Each of the five exit codes is produced by a fixture run and matches its documented value. An unattended destructive run without the authorising flag refuses with the refusal code. `--help` and `--version` work on two tools with no tool-side code. An unelevated unattended run refuses by name and changes nothing.
-> XREF: D01 T03 §6 -- the notices whose unattended forms this section returns as codes

## 12. About Dialog, From the Registry

> **Moved:** 2026-09-23 to todo/06-distro-release/TODO-01-build-and-release.md (operator instruction); worked there as `D06 T01 §17` by that file's owner.

**Surface:** no

**Why it left** (groom 2026-09-23, operator decision). This section renders rows from the `D06 T01 §10` identity registry, and `D06 T01` gates on the whole of `D04 T01`, which gates on the whole of this file. Sitting here it closed a loop no row could ever break: `D04 T01 §1` waited on this file, this section waited on `D06 T01 §10`, and `D06 T01 §10` waited on `D04 T01 §1`. Every domain that gates on this file (`D01 T02`, `D02 T01`, `D03 T01`, `D04 T01`, `D05 T01`, `D08 T01`) inherited the stall. The same whole-TODO gate moved `D00 T01 §7` to `D06` on 2026-09-17.

**What went with it**, so nothing was lost: every item, the checkpoint, the Fidelity, Job, Treatment, and Chrome lines, and both operator confirmations of 2026-09-19. The framework still owns the dialog's code under `src/framework/ui/` per `AGENTS.md`; `D06 T01 §17` edits it there, and `D01 T01 §7` keeps the descriptor-driven About the tools ship with first.

- [ ] ~~Build the modal shell: centered on the parent, OK button with Enter accepting and Esc cancelling, single instance with re-invoking focusing instead of stacking~~ -> `D06 T01 §17`
- [ ] ~~Render every row from the registry: app logo at 80px from the `resources/logos/` theme pair linked to `https://rizonesoft.com`, app name, version with channel where applicable, the verbatim copyright line, publisher `Rizonetech (Pty) Ltd.`, clickable project/corporate/social links with brand icons, the `GPL-3.0-or-later` line linking the full license text, third-party notices link~~ -> `D06 T01 §17`
- [ ] ~~Render light and dark themes with the theme-correct assets~~ -> `D06 T01 §17`
- [ ] ~~Keep the dialog keyboard navigable with screen-reader names on links and buttons~~ -> `D06 T01 §17`
- [ ] ~~Add Help menu entries everywhere: the launcher shell and every tool window~~ -> `D06 T01 §17`
- [ ] ~~Compare golden captures for both themes~~ -> `D06 T01 §17`
- [ ] ~~Write the user-guide page for the dialog in the same commit as the implementation~~ -> `D06 T01 §17`
- [ ] Commit: ~~`"framework: about dialog from the identity registry"`~~ -> `D06 T01 §17`, which commits as `"release: about dialog from the identity registry"`

**Test checkpoint:** Moved with the section. `D06 T01 §17` carries it.

## 13. F1 Context Help

> **Moved:** 2026-09-23 to todo/06-distro-release/TODO-01-build-and-release.md (operator instruction); worked there as `D06 T01 §18` by that file's owner.

**Surface:** no

**Why it left** (groom 2026-09-23, operator decision). This section renders rows from the `D06 T01 §10` identity registry through the `D06 T01 §14` surface map (the same registry-and-pipeline layer), and `D06 T01` gates on the whole of `D04 T01`, which gates on the whole of this file. Sitting here it closed a loop no row could ever break: `D04 T01 §1` waited on this file, this section waited on `D06 T01 §10`, and `D06 T01 §10` waited on `D04 T01 §1`. Every domain that gates on this file (`D01 T02`, `D02 T01`, `D03 T01`, `D04 T01`, `D05 T01`, `D08 T01`) inherited the stall. The same whole-TODO gate moved `D00 T01 §7` to `D06` on 2026-09-17.

**What went with it**, so nothing was lost: every item, the checkpoint, the Fidelity, Job, Treatment, and Chrome lines, and both operator confirmations of 2026-09-19. The framework still owns the dialog's code under `src/framework/ui/` per `AGENTS.md`; `D06 T01 §18` edits it there, and `D01 T01 §7` keeps the descriptor-driven About the tools ship with first.

- [ ] ~~Route window-level F1 through the surface map~~ -> `D06 T01 §18`
- [ ] ~~Invoke the default browser with local fallback~~ -> `D06 T01 §18`
- [ ] ~~Add the Help menu entry alongside F1~~ -> `D06 T01 §18`
- [ ] ~~Write the guide page documenting the behavior in the same commit as the implementation~~ -> `D06 T01 §18`
- [ ] Commit: ~~`"framework: F1 context help through the surface map"`~~ -> `D06 T01 §18`, which commits as `"release: F1 context help through the surface map"`

**Test checkpoint:** Moved with the section. `D06 T01 §18` carries it.

## 14. Embedded Dataset Loader

> **Moved:** 2026-12-07 to docs/plans/2026-11-15-app-split.md (moved to rizonesoft/Resolute-SDK: 05-framework/TODO-01-framework-core.md section 9, commit `3f19613`).


**Surface:** no

The framework runtime half of the reference-data platform: tools declare datasets through the `D00 T06 §5` contract, and this loader opens them from the embedded store, answers entry queries, and reports versions. No tool reads the embedded bytes directly; a second loader is a defect.

**Fidelity:** no surface of its own; failures render through the framework message layer.
**Job:** a tool asks for versioned reference data and gets it or a named failure. Consumer: the declared datasets, queried by entry ID.
**Treatment:** open by name, query by stable ID, version always readable, missing-or-stale never rendered partial. Cheaper substitute that fails the checkpoint: a loader that returns null on missing data, which pushes the failure presentation into every tool.
**Chrome Needs:** none; failures use the message layer.

- [ ] Implement the loader API: open by dataset name, query entries by stable ID, read dataset version, with the exact failure rules from the §5 contract. Done when: the API matches the contract call for call, quoted against it.
- [ ] Render missing-or-stale through the message layer with the contract's texts, and log one line naming dataset and versions. Done when: both failures render exactly as specified, quoted by drive.
- [ ] Prove isolation: a tool sees exactly its declared datasets; an undeclared open fails naming the dataset. Done when: quoted, with a fixture dataset visible to the tool that declares it and invisible elsewhere.
- [ ] Commit: `"framework: embedded dataset loader"`

**Test checkpoint:** API matches the contract; both failures render with texts and log lines; undeclared opens fail naming the dataset. Cheaper substitute that fails the checkpoint: testing the loader only through one tool, which proves one consumer rather than the contract.

-> XREF: D00 T06 §2 -- the pipeline whose output this loader reads
-> XREF: D00 T06 §5 -- the contract this loader implements

## Verification

- [ ] `pwsh scripts/check-all.ps1` exits 0 with the framework suites reporting
- [ ] All 35 Firemin language packs load through the framework loader
- [ ] Framework surfaces captured at four DPI scalings and in both appearances
- [ ] A tool runs standalone in an empty folder, writing nothing outside it
- [ ] No tool-side code computes a settings path, a log path, a language path, or parses its own arguments
- [ ] A tool faulted mid-repair still leaves a restore record that `Repair History` can undo
- [ ] Every tool runs unattended and returns a documented exit code
- [ ] `python scripts/todo-graph.py validate` clean
