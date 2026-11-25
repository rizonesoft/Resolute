---
schema_version: 1
id: build-and-release
domain: 06-distro-release
status: draft
title: "TODO-01 -- Build and Release"
depends_on: [tool-ports]
track: R1
---

# TODO-01 -- Build and Release

> **Goal:** A release is produced by a procedure rather than by habit: one command builds the whole set, every tool is signed, every tool ships as an installer and a portable edition, every tool gets its update file, and the four retiring products tell their users where they went.

> [!IMPORTANT]
> **Current state (verified 2026-09-16):** Nothing exists in C++. In the AutoIt tree, thirteen `.sni` descriptors drive `SDK/Distro.exe`, and every one of them hardcodes `R:\Workspace\Resolute\...`, a path that no longer exists, so that tree does not build from a clean checkout. All thirteen carry `Sign = 0`, `Compress = 0`, and `SignInstall = 0`. Signing happens through an existing procedure outside this repository, which this file documents rather than replaces. The update mechanism resolves `<UpdateServer>/<ShortName>.ru`, or `.ruz` on a beta build, but nothing in the tree generates those files. Installers are built with **Inno Setup**, which is being kept: `resolute_au3/Resolute_setup.iss` is the existing suite script, and the per-tool `Setup.iss.txt` files under `Resolute/Docs/` are the per-tool equivalents. Copyright years in the AutoIt sources span 2022 to 2025 because they are typed by hand into fourteen scripts. The tree also carries **two licences with no recorded decision**: the AutoIt tools ship GPL v3, while `RegStudio` is MIT. `shared/lucide` ships **no licence file at all**, and ExoSuite has no root `LICENSE`. **Groomed 2026-09-23:** "Nothing exists in C++" is now "no release tooling exists in C++": the launcher, the two static UI libraries (`ResoluteUI_static`, `Lucide_static`), and `System/RegStudio.exe` build, and nothing packages them. `SignInstall = 0` holds in the twelve `.sni` files that declare it; `Resolute.sni` has no such key. The per-tool installer scripts are two `Setup.iss.txt` files (BiosCodes, Chromin) plus five `Templates/Setup.iss.tpl` files under `SDK/Concrete/{BiosCodes,Chromin,Edgemin,Firemin,Watermin}/`. The repository with no root `LICENSE` is Resolute itself; ExoSuite survives only as a gitignored `samples/` copy.

## Inputs

- `resolute_au3/SDK/Concrete/ComIntRep/ComIntRep.sni` (moved 2026-11-15 to the `rizonesoft/ComIntRep` repository, under `reference/au3/`) -- the shape of a release descriptor, and the record of what a distributed tool ships with
- -> XREF: [`04-tools-port/TODO-01 §1`](../04-tools-port/TODO-01-tool-ports.md) -- the ports this release ships
- -> XREF: [`08-docs-localization/TODO-01 §1`](../08-docs-localization/TODO-01-docs-and-localization.md) -- the documentation set every release includes
- -> XREF: [`05-new-tools/TODO-05 §1`](../05-new-tools/TODO-05-recovery-and-imaging.md) -- the two GPL v3 ports whose attribution obligations §7 records
- -> XREF: [`00-workspace/TODO-01 §7`](../00-workspace/TODO-01-toolchain-and-gates.md) -- where §9 was written before it moved here, and the narrower toolchain claim that stayed there
- -> XREF: D09 T01 §3 -- the maintenance scope whose retirement procedure names this file's announcement and descriptor sections as its owners

## Outcome

- One command produces the whole release set, for both architectures.
- Every shipped executable is signed through the documented procedure.
- Every tool ships as an Inno Setup installer and as a portable edition, install-tested on a clean machine, and the suite ships as one installer with per-tool selection.
- Both install silently for unattended deployment.
- A user upgrading from the AutoIt suite keeps their settings and ends up with one copy, not two.
- Every tool has an update file, generated rather than hand-written.
- The four retiring products announce their successors.
- The version rule is written down, including the build auto-increment convention.
- A repair can be promoted to its own named product for the cost of a descriptor, with no second codebase.
- Every shipped tool carries its licence and its third-party attributions, generated rather than maintained.

**Adjacency:** list=not-applicable (the release process holds no records a user browses); document=applicable @ D06 T01 §6; settings=not-applicable (the release reads the build configuration and owns none of its own); reporting=applicable @ D06 T01 §2; notifications=applicable @ D06 T01 §5; permissions=not-applicable (release runs on a developer machine with no role model); audit=applicable @ D06 T01 §6; exchange=applicable @ D06 T01 §5; reverse=applicable @ D06 T01 §3

**Adjacency rationale:** Reverse anchors on §3 because an installer that cannot cleanly uninstall is the one irreversible thing a release can ship, and it is only provable on a machine that has never had the suite. Exchange and notifications pair on §4 because the update file is both a published interface and the only channel to a user who already installed something, which is exactly what the retiring products need.

## Implementation Order

| Order | Section | Deliverable                                   | Depends On   | Status |
| :---: | :-----: | --------------------------------------------- | ------------ | :----: |
|   1   |   §1    | Release descriptors, portable by construction | D04 T01 §1   |  [ ]   |
|   2   |   §2    | One command builds the release set            | §1           |  [ ]   |
|   3   |   §3    | Installers: per tool and whole suite          | §2, §10, §11, §14 |  [ ]   |
|   4   |   §4    | Migration from the AutoIt suite               | §3, D01 T01 §2 |  [ ]   |
|   5   |   §5    | Update files and consolidation announcements  | §2, §10, §11 |  [ ]   |
|   6   |   §6    | Version rule, changelog, and release checklist | §2          |  [ ]   |
|   7   |   §7    | Focused builds from one codebase              | §1, §5      |  [ ]   |
|   8   |   §8    | Licensing and attribution                     | --          |  [ ]   |
|   9   |   §9    | The bare-machine proof                        | §3          |  [ ]   |
|  10   |   §10   | Identity registry and version agreement       | §1, §6, §8, §11 |  [ ]   |
|  11   |   §11   | Tag-derived version scheme record             | --          |  [ ]   |
|  12   |   §12   | Versioner wiring and string migration         | §11         |  [ ]   |
|  13   |   §13   | Stamped-surface agreement test                | §12         |  [ ]   |
|  14   |   §14   | Help content pipeline: guide to offline HTML  | --          |  [ ]   |
|  15   |   §15   | Web publishing and link switch                | §9, §14     |  [ ]   |
|  16   |   §16   | Final acceptance: the suite as shipped        | §9, §4, §5  |  [ ]   |
|  17   |   §17   | About dialog, from the registry                | §10, D01 T01 §7, D01 T03 §7 |  [ ]   |
|  18   |   §18   | F1 context help through the surface map        | §14, D01 T01 §7 |  [ ]   |

---

## 1. Release Descriptors, Portable by Construction


**Surface:** no

Thirteen descriptors pointing at a directory that no longer exists is the clearest possible argument for making a path impossible to hardcode.

**Needs:** C++ toolchain (compile)

- [ ] Declare each tool's release content: executables, documentation set, language packs, and any runtime assets. Done when: every shipped tool has a declaration and it is derived from the build rather than maintained separately.
- [ ] Make an absolute path impossible. Done when: a declaration containing one fails the release build with a named message, and this section names the enforcement.
- [ ] Generate the copyright year at build time rather than storing it. Done when: no source file contains a hardcoded year and the built executables all report the same one.
- [ ] Carry the per-tool independence: each declaration produces a self-contained set that needs no other tool. Done when: each set is checked for references outside its own folder.
- [ ] Commit: `"release: declarative, path-portable release descriptors"`

- [ ] Extend `scripts/conformance-check.py` with evaluators for `C16`, `C22` when this section ships (or record there why a clause needs none): a shipped-owner clause without an evaluator is a checker error by design (`D07 T01 §3`), so the gate goes red until the evaluator lands. Done when: the matrix cells for `C16`, `C22` evaluate to pass or fail from this section's evidence, quoted in the checkpoint.
**Test checkpoint:** Every shipped tool has a release declaration derived from the build. A declaration with an absolute path fails with a named message. No source contains a hardcoded copyright year and all built executables report the same one. Each release set is self-contained, proven by check.

-> XREF: D06 T01 §10 -- the identity registry that joins this descriptor family

## 2. One Command Builds the Release Set


**Surface:** no

**Needs:** C++ toolchain (compile)

- [ ] `scripts/release.ps1` builds every shipped tool for both architectures in release configuration. Done when: one invocation produces the whole set and names each artifact.
- [ ] Refuse to produce a release when the gates are not green. Done when: a deliberate warning makes the release command refuse with a named message, and the refusal names which gate failed.
- [ ] Report the set legibly: one line per tool with its version, architectures, and artifact sizes. Done when: a full run's report is quoted.
- [ ] Make the run reproducible. Done when: two runs from the same commit produce identical artifacts, or this section records exactly which bytes differ and why.
- [ ] Run the reference-data check and embedding inside the release build (`D00 T06 §2`): `scripts/release.ps1` runs `scripts/refdata-verify.py` before it builds and refuses to produce a release when a committed export fails it; the datasets each tool names are embedded by the same CMake build, with no separate step. Done when: a release run shows the verify step, and a seeded edit to a committed export stops the run naming the dataset. **Filed 2026-11-13** from `D00 T06 §2`.
- [ ] Commit: `"release: one command builds the whole release set"`

**Test checkpoint:** One invocation produces the whole set for both architectures with a per-tool report, quoted. A deliberate warning makes it refuse and name the failing gate. Two runs from one commit are compared and any difference is explained.
-> XREF: D00 T06 §2 -- the reference-data check and embedding this build runs

## 3. Installers: Per Tool and Whole Suite


**Surface:** yes

**Inno Setup is kept.** `resolute_au3/Resolute_setup.iss` is the existing suite script and the per-tool `Setup.iss.txt` files are the per-tool equivalents, so this section adapts working scripts rather than choosing an installer.

Two shapes are needed, because the suite is distributed both ways: a user who wants one tool should not download thirty-nine, and a user who wants the suite should not run thirty-nine installers.

**Fidelity:** the installer's own pages, which are Inno Setup's. No custom installer UI.
**Job:** a user can install one tool or the whole suite, silently or interactively, and remove either cleanly. Consumer: the installed machine, compared against its pre-install state.
**Treatment:** both installer shapes generated from one declarative source, so a new tool appears in both without either script being hand-edited. Cheaper substitute that fails the checkpoint: thirty-nine hand-maintained `.iss` files, which drift the moment a tool is added.
**Chrome:** consume the release descriptors from §1. The installer scripts are generated, not authored per tool.
**Needs:** Windows host (build/test)


**Build order.** Adapt the working script before generating anything, so the generator has a known-good target to reproduce.

1. **Read `resolute_au3/Resolute_setup.iss` and record what it does.** Done when: its pages, tasks, and registry writes are listed, so nothing working is lost by accident.
2. **Hand-write one per-tool `.iss` for a single tool** and install-test it. Done when: it installs, runs, and uninstalls on a clean virtual machine.
3. **Turn that script into a template** driven by the release descriptor from `S1`. Done when: the same tool's installer is produced by the release command and is byte-comparable to the hand-written one, or the differences are explained.
4. **Generate for every tool.** Done when: adding a fixture tool produces its installer with no script edited.
5. **Build the suite installer** with per-tool selection on top of the same descriptors. Done when: a selection installs exactly those tools.
6. **Add silent and unattended support.** Done when: `/SILENT` and `/VERYSILENT` complete with no interaction and honour a target directory and a selection.
7. **Prove uninstall is a real reverse**, against a pre-install snapshot. Done when: no files, registry keys, services, or scheduled tasks remain.
8. **Prove the two shapes coexist last.** Done when: individual-then-suite neither duplicates nor orphans.

- [ ] Generate a per-tool Inno Setup script from that tool's release descriptor. Done when: a tool's `.iss` is produced by the release command with no hand editing, and adding a tool produces its installer with no script change.
- [ ] Generate the suite installer, with per-tool selection. Done when: a user can choose which tools to install, the default is a sensible set rather than all thirty-nine, and this section records what the default is and why.
- [ ] Produce a portable edition per tool that writes nothing outside its own folder. Done when: a file-system trace of a portable run shows no write outside it, quoted.
- [ ] Produce a portable edition of the whole suite: the launcher plus every tool in one folder that runs from anywhere and writes nothing outside it. Done when: a file-system trace of a suite portable run shows no write outside it, quoted, and the launcher finds every tool with no paths configured.
- [ ] Offer portable extraction from the installer: the generated `.iss` carries a Standard-install versus Portable-extraction choice, and the portable choice lays down the program files plus a starter `<Tool>.ini` with `Portable=1` per the `D01 T01 §2` detection, writing no registry key, no Start menu entry, and no uninstaller. Done when: both choices complete unattended via response file, a trace shows the portable choice writes nothing outside the target folder and no registry key, and the extracted folder runs portable on first launch with no configuration.
- [ ] Support **silent and unattended install**, because administrators deploy this across machines. Done when: `/SILENT` and `/VERYSILENT` both complete with no interaction, honour a target directory and a tool selection, and return a documented exit code.
- [ ] Sign every executable and every installer through the existing external procedure. Done when: the procedure is documented here, every artifact verifies, and no credential appears in any tracked file.
- [ ] Remove the operational certificate password from the tracked `resolute_au3/SDK/Signing/Signing.ini` and rotate it with the operator. Done when: the tracked file no longer carries the password, the replacement credential lives outside tracked files, and the rotation is recorded here with its date. Handed from `D09 T01 §5`, which recorded the exposure on 2026-11-09: the `Signing.ini` password is not the tracked test fixture's password (boolean-tested, no value recorded), and it remains in git history, so removal without rotation does not close it.
- [ ] Install-test on a machine that has never had the suite. Done when: install, run, and uninstall are each proven on a clean virtual machine with a snapshot, and the machine and snapshot are named.
- [ ] Prove the uninstall is a real reverse. Done when: after uninstall the machine has no leftover files, registry keys, services, or scheduled tasks, compared against the pre-install snapshot.
- [ ] Prove the two shapes coexist. Done when: installing a tool individually and then installing the suite does not duplicate it, and removing the suite does not orphan the individually installed copy.
- [ ] Refuse to publish an unsigned artifact, checked after signing (groom 2026-09-23 gap scan) : profile clause C21 needs a verifying signature on each executable and installer (`docs/conformance-profile.md:54`), but the conformance check runs in check-all before this section signs, so C21 either fails every release or is skipped. Done when: a post-signing gate verifies every executable and installer per tool, refuses to publish naming any unsigned artifact, and `D07 T01 §3` records C21 as a post-signing clause, quoted.
- [ ] Commit: `"release: generated inno setup installers, per tool and whole suite"`

- [ ] Extend `scripts/conformance-check.py` with evaluators for `C21` when this section ships (or record there why a clause needs none): a shipped-owner clause without an evaluator is a checker error by design (`D07 T01 §3`), so the gate goes red until the evaluator lands. Done when: the matrix cells for `C21` evaluate to pass or fail from this section's evidence, quoted in the checkpoint.
**Test checkpoint:** A per-tool `.iss` and the suite `.iss` are both generated by the release command with no hand editing, and adding a fixture tool produces its installer with no script change. `/SILENT` and `/VERYSILENT` complete unattended and return documented exit codes. A portable run writes nothing outside its folder, traced. A suite portable run writes nothing outside its folder, traced, with every tool found unconfigured. The installer offers Standard and Portable types; the portable extraction writes nothing outside its folder and no registry key, and runs portable unconfigured. Every artifact verifies as signed. Install, run, and uninstall are proven on a named clean virtual machine, with the post-uninstall comparison quoted. The individual-then-suite case is driven and neither duplicates nor orphans.

## 4. Migration From the AutoIt Suite


**Surface:** yes

Every existing user has AutoIt tools installed. The day a C++ tool ships, that machine has two of something, and nothing in the plan said what happens.

This is the section that decides whether an upgrade feels like an upgrade or like a second product appearing beside the first.

**Fidelity:** the migration notice, reusing the framework's message dialog and the installer's own pages.
**Job:** a user upgrading from the AutoIt version keeps their settings and does not end up with two copies. Consumer: the migrated settings, read back, and the machine after the old version is removed.
**Treatment:** settings migrated and the old version removed by the installer, with the user told what happened. Cheaper substitute that fails the checkpoint: installing beside the old version and leaving the user to work out which is which, which is how a suite acquires a reputation for clutter.
**Chrome:** consume the framework's settings writer and its `.lng` migration from `D01 T01 §2`.
**Needs:** Windows host (build/test)

- [ ] Detect an installed AutoIt version of the same tool. Done when: the installer finds it on a fixture machine and reports the version found.
- [ ] Migrate its settings, including the `.lng` case for the seven tools that stored them wrongly. Done when: a fixture machine with AutoIt settings upgrades and every value survives, proven by readback.
- [ ] Remove the old version as part of the upgrade, or state plainly why not. Done when: the behaviour is one of those two, and a fixture upgrade leaves exactly one copy installed.
- [ ] Handle the consolidations, where the old tool has no direct successor. Done when: upgrading a machine with `Chromin` installed results in `Firemin`, the user is told why, and `Chromin` is removed; the same for `DVDRepair` into Drive Repair.
- [ ] Preserve anything the user would miss. Done when: this section lists what carries over beyond settings, such as logs and restore records, and what deliberately does not.
- [ ] Prove the path end to end on a machine that really has the old version. Done when: the AutoIt suite is installed on a clean virtual machine, upgraded, and the result is recorded with the snapshot named.
- [ ] Commit: `"release: migrate installs from the autoit suite"`

**Test checkpoint:** A fixture machine with an installed AutoIt tool is detected and its version reported. Settings migrate with every value surviving, proven by readback, including the `.lng` case. A fixture upgrade leaves exactly one copy installed. A machine with `Chromin` ends up with `Firemin`, told why, with `Chromin` removed. The full path is proven on a named clean virtual machine carrying the real AutoIt suite.

## 5. Update Files and Consolidation Announcements


**Surface:** no

The channel to every user who already installed something. Four products are retiring into two, and this is the only way those users find out.

**Needs:** C++ toolchain (compile)

- [ ] Generate `<ShortName>.ru` and `.ruz` per tool from the release build. Done when: every shipped tool has both, generated rather than hand-written, and the values match the built artifacts.
- [ ] Generate the announcement files for the four retiring products: `Chromin`, `Edgemin`, `Watermin`, and `DVDRepair`. Done when: each carries a build above any shipped build, a `UpdateURL` pointing at its successor, and a `Successor` naming it.
- [ ] Verify the announcement end to end against a real installed build. Done when: an installed AutoIt `Chromin` polls the generated file, shows its update-available dialog, and its button opens the successor's page, captured; and a C++ fixture tool polling a file that carries `Successor` shows the consolidation announcement (`docs/framework/update-notices.md`), captured. **Corrected 2026-11-13 (`D01 T03 §5`'s plan review):** this asked the installed AutoIt `Chromin` to show the consolidation message, which it cannot: its dialog's text comes from its own language pack and has no such string (`resolute_au3/SDK/Includes/Update.au3:126`, decision 12 of `docs/brainstorm/2026-09-16-completion-brainstorm.md`), so an AutoIt build shows "update available" and is taken to the successor's page, which is where it is told.
- [ ] Say it on the page an AutoIt build is sent to: each retiring product's `UpdateURL` target states, at the top, that the product is now part of its successor and what to download instead, because the AutoIt dialog that led there could not. Done when: the four target pages are named with their URLs, each carries that statement, and the end-to-end check above captures the page an installed `Chromin` lands on. **Filed 2026-11-13** from `D01 T03 §5`.
- [ ] Keep the files backward compatible. Done when: a shipped AutoIt build parses a generated file carrying the new `Successor` key without error, proven by driving one.
- [ ] Record the retirement policy: how long the announcement files stay published. Done when: the policy is dated with its cost of changing.
- [ ] Define the update file's version key and channel mapping for old and new clients (groom 2026-09-23 gap scan) : AutoIt clients compare a whole-number `LatestBuild` (live files already sit high, e.g. `resolute_au3/SDK/www/update/Firemin.ru:2` at 8398) while the C++ client compares tag-derived versions (`§11`). Done when: the schema names the version key, sets a `LatestBuild` rule that stays above every AutoIt build so AutoIt users see the upgrade, maps the `§11` stable and preview channels onto the `.ru` and `.ruz` files, and a generated pair of files passes both parsers, quoted.
- [ ] Commit: `"release: generated update files and consolidation announcements"`

- [ ] Extend `scripts/conformance-check.py` with evaluators for `C10` when this section ships (or record there why a clause needs none): a shipped-owner clause without an evaluator is a checker error by design (`D07 T01 §3`), so the gate goes red until the evaluator lands. Done when: the matrix cells for `C10` evaluate to pass or fail from this section's evidence, quoted in the checkpoint.
**Test checkpoint:** Every shipped tool has generated `.ru` and `.ruz` matching its artifacts. An installed AutoIt `Chromin` polls the generated file, shows its update-available dialog and is taken to its successor's page, which says the product was consolidated, captured; a C++ fixture shows the consolidation announcement, captured. A shipped AutoIt build parses a file carrying `Successor` without error. The retirement policy is dated.
-> XREF: D01 T03 §5 -- the update notices and the announcement these files drive

## 6. Version Rule, Changelog, and Release Checklist


**Surface:** no

**Needs:** C++ toolchain (compile)

- [ ] Write the version rule, including that the descriptor build number sits one behind the source because of auto-increment. Done when: the rule explains the current spread rather than declaring it wrong, and says what a C++ port does to a tool's version.
- [ ] Decide and record what version a ported tool ships at. Done when: the decision is dated with its cost, and covers both the ports and the new tools.
- [ ] Generate the changelog from commits rather than maintaining it by hand. Done when: a release produces a per-tool changelog and each entry traces to a commit.
- [ ] Write the release checklist as a procedure somebody else could run. Done when: a second person follows it end to end and their result is recorded.
- [ ] Write the bad-release procedure (groom 2026-09-23 gap scan) : clients only notice a higher version (`Update.au3:109`), so restoring an old update file strands everyone who installed the bad build. Done when: the checklist states that a withdrawal is always a re-release at a higher version, that previous installers and update files are retained, and how affected users are told, and a dry run of the procedure on a scratch channel is recorded.
- [ ] Commit: `"release: version rule, changelog, and checklist"`

**Test checkpoint:** The version rule explains the current spread and the auto-increment convention. A release produces a per-tool changelog whose entries trace to commits. A second person runs the checklist end to end and the result is recorded.

-> XREF: D06 T01 §10 -- the version source of record that implements this rule
-> XREF: D06 T01 §11 -- the tag scheme that completes this rule

## 7. Focused Builds From One Codebase


**Surface:** no

A landing page for "fix windows search" earns traffic that a page for a general repair tool does not. This section makes it possible to ship that page a focused product without a second codebase, so the suite gains marketing surface without regaining the duplication this rewrite exists to remove.

It exists before it is needed deliberately: built once, promoting any repair to its own product later costs a descriptor rather than a project.

**Needs:** C++ toolchain (compile)

- [ ] Define a focused build descriptor: the product name, short name, icon, update short name, and the set of repair items it exposes. Done when: the descriptor carries values only, and two descriptors over the same source produce two differently-named executables.
- [ ] Produce a focused build from an existing tool's source with no source change. Done when: a focused build of one Complete Windows Repair item builds, runs, and exposes only that item, proven by driving it.
- [ ] Give each focused build its own update file and documentation set, generated rather than written. Done when: both are produced by the release command and neither is maintained by hand.
- [ ] Make the relationship honest on the surface. Done when: a focused build's About names the suite it belongs to and the full tool it is drawn from, so a user is never misled into thinking they have found six unrelated programs. Cheaper substitute that fails the checkpoint: shipping the same binary under six unrelated identities, which is how a suite acquires a shovelware reputation.
- [ ] Keep the item set the only difference. Done when: a focused build and its parent are compared and differ only in descriptor values and exposed items, with any other difference explained.
- [ ] Record the promotion rule. Done when: this section states that a repair is promoted to a focused build on measured traffic rather than on expectation, and names who decides.
- [ ] Commit: `"release: focused builds from one codebase"`

**Test checkpoint:** Two descriptors over one source produce two differently-named executables. A focused build exposes only its declared item, proven by driving it. Its update file and documentation set are generated by the release command. Its About names the suite and the parent tool, captured. A focused build and its parent differ only in descriptor values and exposed items, with any other difference explained.

## 8. Licensing and Attribution


**Surface:** no

> **Decided 2026-11-15 (operator):** the launcher and every tool are GPL v3 and the shared SDK is MIT. `LICENSE` (the GPL v3 text) is in this repository from that date, each tool carries the same file in its own repository, and Resolute-SDK carries the MIT text and Lucide's ISC text. What this section still owes is the rest: RegStudio's move from MIT, the attribution check, and the contributor licence decision.

The tree currently carries two licences with no recorded decision, and ships third-party code with no licence file at all. Both are distribution defects today, and both get harder to fix with every tool added.

**Needs:** C++ toolchain (compile)

- [ ] Record the licence policy: **the framework is MIT, the tools are GPL v3.** Done when: the policy is written with its reasoning, namely that MIT code may be included in GPL work while the reverse is not true, so a permissive framework can serve tools under either licence and a GPL framework could not.
- [ ] Record **what Rizonesoft owns and can therefore license at will** (**Groomed 2026-09-23:** the ExoSuite UI library is now `shared/resolute-ui`): ExoSuite and its UI library, RegStudio, and the AutoIt suite are all Rizonesoft copyright. Done when: the policy states that the licence on owned code is a choice rather than a constraint, so `RegStudio` sitting at MIT is a decision to make, not an inconsistency to repair.
- [ ] Record what is **genuinely binding**, because after `D05 T05` chose to implement rather than port, very little is. Done when: the list names Lucide as ISC requiring its notice to ship, and the four AutoIt community UDFs below as unclear and avoided. Record that the recovery engine and the drive access layer are implemented from published specifications and the Win32 API, carry no third-party copyright, and are therefore the suite's to license.
- [ ] Deal with the unlicensed AutoIt community UDFs by **not porting them**. Done when: `CompInfo.au3` (Jarvis Stubblefield), `FFLabels.au3` and `GUICtrlFFLabel.au3` (Brian J Christy, G. Sandler), and `SSLG.au3` (an AutoIt forum post) are each confirmed reimplemented from the underlying Win32 or WMI rather than ported line by line, and this section records that. Cheaper substitute that fails the checkpoint: porting them and hoping, given that a forum post with no stated licence is all rights reserved by default.
- [ ] Decide the contributor licence position **before the repository takes its first external contribution**. Done when: the decision is dated with its reasoning. Copyleft on owned code costs the holder nothing, because a sole copyright holder may relicense at will; that freedom ends the moment an outside contribution arrives under GPL v3, since the patch is its author's copyright. A contributor licence agreement preserves it and is effectively impossible to retrofit.
- [ ] Give the repository and the framework their own licence files. Done when: a root `LICENSE` exists and `shared/resolute-ui` carries MIT.
- [ ] Ship every third-party licence the tree depends on. Done when: `shared/lucide` carries the ISC licence and its copyright notice, which it does not today, and any other third-party component is checked the same way.
- [ ] **Add the `LICENSE` file, which does not exist.** Verified 2026-09-17 by `D00 T03 §4`, which tried to point the README at it: `ls LICENSE*` returns nothing. The repository has been public throughout, so every clone so far carries no grant at all. Done when: `LICENSE` exists at the repository root, names the licence the suite ships under, and the README points at it rather than saying the question is open. Cheaper substitute that fails the checkpoint: putting a licence name in the README, which tells a reader what was intended and grants them nothing.
- [ ] Record the attribution obligations that the ports carry. Done when: the list names Kickass Undelete and Kevin Leach for `D05 T05 §1`, and SD Imager and OS IT Consult for `D05 T05 §4`, each with what must appear where.
- [ ] Make every shipped tool carry its licence, its attributions, and the full text. Done when: each release set includes them, generated rather than maintained by hand, and a tool missing one fails the release.
- [ ] Verify rather than assume. Done when: a check lists every tool with its licence and its third-party attributions, and the report is quoted.
- [ ] Commit: `"release: licence policy, attributions, and the missing licence files"`

**Test checkpoint:** The licence policy is recorded with its reasoning. A root `LICENSE` exists, `shared/resolute-ui` carries MIT, and `shared/lucide` carries ISC with its copyright notice. Every release set includes its licence and attributions, generated. A tool with a missing licence fails the release, proven deliberately. The verification report is quoted.

-> XREF: D06 T01 §10 -- the registry whose license line and brand assets this section's texts cover

## 9. The Bare-Machine Proof


**Surface:** no

> **Arrived 2026-09-17 from `D00 T01 §7`**, by operator decision. It was written as a toolchain concern and it is a **distribution** one: the claim it proves is that a machine with nothing installed can build and run this suite, which is the promise the whole architecture was chosen for. Sitting in Phase 0 it blocked the test backbone and the entire framework, because two files depend on all of `D00 T01`. It belongs here, beside `§3`, which needs the same clean machine for install testing.

The whole argument for a repository-scoped toolchain is that a machine with nothing installed can build this. Until that is run on such a machine, it is a design intention rather than a fact.

**Needs:** Clean Windows machine (no Visual Studio)

A clean VM, a Windows Sandbox instance, or a second physical machine all serve. Windows Sandbox is the cheapest: it needs the `Containers-DisposableClientVM` feature enabled, which requires elevation and a reboot, so it is an operator action rather than something a session can arrange. `§3` needs a clean machine too, and one serves both.

> [!IMPORTANT]
> **Most of what this section feared was measured on 2026-09-17 and did not happen.** The fear is that something silently reaches for Visual Studio because Visual Studio is present. Driven on the development machine, which has five Visual Studio installations:
>
> ```
> compiler include paths        3, all inside reskit/. No SDK, no MSVC
> default target triple         x86_64-w64-windows-gnu, the MinGW target
> INCLUDE, LIB, LIBPATH,
> VCINSTALLDIR, VCToolsInstallDir,
> WindowsSdkDir, WindowsSDKVersion,
> VSINSTALLDIR                  all ALREADY unset during a normal build
> all eight poisoned to a nonexistent drive   build exit 0, byte-identical binary
> ```
>
> **The runtime half.** Every import is an OS DLL present in `System32`, except the thirteen `api-ms-win-crt-*` entries, and **none of those exists as a file on disk at all**: they are API set contracts the loader maps to `ucrtbase.dll`, present, and a Windows component since 1507, well below this suite's 1809 floor. The CRT dependency is satisfied by Windows itself rather than by anything a developer machine happens to carry.
>
> With `D00 T01 §4`'s clean-checkout build at a different absolute path changing **0** tracked files, and `§6`'s bootstrap from a deleted component, the toolchain demonstrably does not consult MSVC.
>
> **What is still genuinely unproven, and is all this section owes:**
>
> 1. **A registry fallback.** Clang can consult the registry to locate MSVC. It should not for the `-gnu` triple, and nothing has watched it not do so. Environment poisoning does not cover the registry.
> 2. **Something on `PATH`.** A redistributable directory on a development machine's `PATH` could satisfy a load that a clean machine would fail.
> 3. **The unknown one.** Which is the entire reason absence-testing exists and cannot be enumerated in advance.
>
> **Absence cannot be simulated on a machine that has the thing.** That is why the items below still run on real hardware, and why a failure there would now be a surprise rather than a coin toss.

- [ ] Record what the machine is before anything is installed on it. Done when: its Windows build number, and the verified absence of Visual Studio, the Windows Kits, `cl.exe` and `msbuild`, are written here, gathered the same way `D00 T01 §1` gathered them for the development machine.
- [ ] Clone and bootstrap with nothing else present. Done when: `git clone` without `--recursive` followed by `pwsh scripts/bootstrap.ps1` populates `reskit/` on that machine, and the elapsed time is recorded.
- [ ] Build the real application, not a sample. Done when: `cmake --preset release && cmake --build --preset release` produces `Bin/Release/Resolute.exe` on that machine, and the binary's size is compared against the figure this repository records, currently **2,744,832 bytes** after `D00 T01 §6`.
- [ ] Run it. Done when: the executable starts on that machine and creates its window, which is the only thing that proves the produced binary has no unmet runtime dependency. Cheaper substitute that fails the checkpoint: a successful link, which says nothing about what the loader will ask for.
- [ ] Watch for the two named residuals. Done when: the run either shows no registry read for MSVC and no dependency satisfied from `PATH`, or names what it found. Cheaper substitute that fails the checkpoint: reporting only that it worked, which loses the one piece of information a clean machine can give that this one cannot.
- [ ] Record what the run needed that the bootstrap did not supply, if anything. Done when: either nothing is named, or each missing piece is named with where it came from, because that list is the real content of this section.
- [ ] Commit: `"release: the bare-machine proof"`

-> XREF: D06 T01 §3 -- the installer testing that needs the same clean machine
-> XREF: D00 T01 §7 -- where this section was written, and the narrower toolchain claim that stayed there

**Test checkpoint:** The machine's Windows build is quoted alongside evidence that Visual Studio, the Windows Kits, `cl.exe` and `msbuild` are all absent. A clone without `--recursive` and one bootstrap produce a working toolchain, timed. `Resolute.exe` builds and its size matches what this repository records, or the difference is explained. The executable **runs** and creates its window on that machine. The two named residuals, a registry fallback and a `PATH` dependency, are each reported present or absent. Anything the run needed beyond the bootstrap is named with its source.

## 10. Identity Registry and Version Agreement


**Surface:** no

Every identity string the suite shows, publisher, license, copyright, version, links, comes from one machine-readable JSON registry, or fourteen tools will drift into fourteen identities the way fourteen About dialogs did. The dialog renders from it, the binary, installer, and feed stamp from it, and a test fails anything pasted. The version it carries is the tag-derived version under the §11 scheme (supersedes the CMake-`VERSION` answer on 2026-09-19: the operator chose tag-as-truth, releasing is tagging).

**Needs:** C++ toolchain (compile)

- [ ] Declare the registry schema: publisher, license id, copyright template, version slot, link table (home, corporate, GitHub, X, repo, support), asset manifest. Done when: the schema is documented and an empty registry fails validation naming the missing field.
- [ ] Substitute the build year at build time into the verbatim line `© [build-year] Rizonetech (Pty) Ltd. All rights reserved`. Done when: no source contains a hardcoded year and the built registry reports the build year.
- [ ] Stamp the §11 tag-derived version as the single version into the registry, the binary (`Resolute.rc.in`), the installer, and the feed. Done when: tagging `vX.Y.Z` propagates that version to all four, quoted from the built artifacts.
- [ ] Carry the six links, all https: project home `https://rizonesoft.com`, corporate `https://rizonetech.com`, GitHub `https://github.com/rizonesoft/`, X `https://x.com/DerickPayneDev`, plus the repo URL and the support URL, those two confirmed with the operator at build time and recorded. Done when: a test fails any non-https or undeclared link, quoted.
- [ ] Refuse hardcoded identity strings in UI code: publisher, copyright, version, or link literals pasted instead of read from the registry. Done when: a deliberate pasted string fails the test by name, quoted.
- [ ] Assert dialog, binary, installer, and feed agreement on version and identity. Done when: the test reads all four and passes, and a deliberate mismatch in one fails naming it, quoted.
- [ ] Ship GitHub and X brand icons as registry assets with their license noted (official kits or Simple Icons). Done when: the assets are in the tree, §8's attribution records their license, and the dialog renders them.
- [ ] Declare the `resources/logos/` theme pair (`rizonesoft-logo-light.svg`, `rizonesoft-logo-dark.svg`) as registry assets, own work, with the dialog link target `https://rizonesoft.com` recorded beside them. Done when: the manifest names both vectors and the link, and the shipped set carries them.
- [ ] Re-point the README tool gallery at the registry (**Groomed 2026-09-23**, from `D00 T05 §2`): the gallery generator reads names, jobs, versions, and download links from the registry instead of the AutoIt `.sni` files. Done when: the gallery regenerates from the registry clean under its `--check` gate, quoted, with a download link per shipped tool.
- [ ] Commit: `"release: identity registry and version agreement"`

**Test checkpoint:** An empty registry fails naming its missing field. No source holds a year and the build reports one. One tag reaches dialog, binary, installer, and feed. A non-https link and a pasted identity string each fail by name. A mismatched version in one artifact fails naming it. Brand icons ship with their license recorded, and the logo theme pair ships with its link target recorded. Cheaper substitute that fails the checkpoint: hand-maintained About strings per tool, which is how fourteen dialogs drifted apart.

-> XREF: D06 T01 §1 -- the descriptor family this registry joins, and its build-year rule
-> XREF: D06 T01 §6 -- the version rule this source of record implements
-> XREF: D06 T01 §8 -- the license texts and attribution this registry points at
-> XREF: D06 T01 §17 -- the dialog that renders this registry (moved from D01 T01 §12 on 2026-09-23)
-> XREF: D00 T05 §2 -- the README tool gallery this registry feeds
-> XREF: D06 T01 §11 -- the tag scheme this registry's version defers to
-> XREF: D06 T01 §12 -- the wiring that stamps this registry
-> XREF: D06 T01 §13 -- the agreement test that covers this registry

## 11. Tag-Derived Version Scheme Record


**Surface:** no

Releasing is tagging: the git tag is the single source of truth, and no hand-edited version string ships anywhere. Operator-confirmed 2026-09-19: tag shape `vMAJOR.MINOR.PATCH`, channels stable and preview only, agreement across the discovered surfaces (binary, tool-list UI, installer, feed, registry, manifests). This section locks every rule with an example string before anything wires to it.

**Needs:** C++ toolchain (compile)

- [ ] Lock the tag shape `vMAJOR.MINOR.PATCH` with SemVer rules: numeric parts, no leading zeros, prereleases carry height as `v1.2.3-preview.<height>+<sha>`. Done when: each rule carries an example string, quoted.
- [ ] Lock the channel rule: a tag on the default branch reads stable, everything else reads preview. Done when: a stable and a preview example are both recorded with their tag and branch.
- [ ] Lock tagless behavior: local builds without a tag read `0.0.0-preview+<sha>`, never a plausible release number. Done when: the shape is recorded with an example, and the reason (a tagless build must not impersonate a release) is stated beside it.
- [ ] Lock the Windows derivations: four-part file/product versions from SemVer plus channel mapping for the version resource. Done when: `v1.2.3` and a preview each show their four-part form, quoted.
- [ ] Commit: `"release: tag-derived version scheme record"`

**Test checkpoint:** Every rule above carries a quoted example string a later reader can test a versioner against. Cheaper substitute that fails the checkpoint: describing the scheme in prose without example strings, which lets two implementers build two schemes.

-> XREF: D06 T01 §6 -- the version rule this scheme completes
-> XREF: D06 T01 §10 -- the registry that consumes this scheme
-> XREF: D06 T01 §12 -- the wiring that implements this scheme

## 12. Versioner Wiring and String Migration


**Surface:** no

The stack is CMake driving C++ with PowerShell entrypoints, Inno Setup heritage for installers, and Catch2 plus Python gates for tests, so the versioner is CMake GitVersion-style: `git describe --tags` at configure time, parsed into SemVer, stamped into a generated header, the RC template, manifests, and installer/feed inputs. MinVer lost: it is .NET-only and nothing transfers. The hardcoded strings below are the migration scope; the quoted grep goes clean.

**Needs:** C++ toolchain (compile)

- [ ] Pin the versioner: a CMake module running `git describe --tags --long` at configure time and parsing tag, height, and sha. Done when: the module is pinned in the tree and prints its parsed parts for a fixture tag, quoted.
- [ ] Expose exactly one runtime version API and stamp every consumer from it: generated header, `Resolute.rc.in` four-part versions, extension-manifest `version` keys, installer inputs, feed inputs. Done when: each consumer reads the API and a missing or blanked stamp fails loud, quoted.
- [ ] Migrate the hardcoded strings: `CMakeLists.txt:9` (`VERSION 0.1.0`) becomes tag-derived at configure time, and `docs/extensions.md:61` (`"version": "0.1.0"`) becomes a stamped manifest value. Done when: the discovery grep for `VERSION 0|0\.1\.0` reports no tracked source hit.
- [ ] Commit: `"release: versioner wiring and string migration"`

**Test checkpoint:** A fixture tag produces quoted parsed parts, every consumer reads the one API, a blanked stamp fails loud, and the hardcoded-version grep is clean. Cheaper substitute that fails the checkpoint: stamping some surfaces from the tag while `CMakeLists.txt` keeps its own number, which is two sources of truth.

-> XREF: D06 T01 §11 -- the scheme this wiring implements
-> XREF: D06 T01 §10 -- the registry this wiring stamps
-> XREF: D06 T01 §13 -- the agreement test that proves this wiring

## 13. Stamped-Surface Agreement Test


**Surface:** no

One test asserts every stamped surface reports the same version: the binary version resource, the launcher tool-list Version column, the installer `AppVersion`, the update feed, the identity-registry JSON, and the extension-manifest `version` keys. Surfaces landing later are named below as skipped-until-landed with their owner refs, so the test grows instead of rotting.

**Needs:** C++ toolchain (compile)

- [ ] Bind the surfaces that exist now: binary resource, tool-list column, and manifests. Done when: the test reads all three from a built tree and passes, quoted.
- [ ] Bind the registry surface when §10 lands: skipped until `D06 T01 §10` ships, then the same test reads the registry JSON. Done when: the skip names its owner, and landing removes the skip.
- [ ] Bind the installer and feed surfaces when they land: skipped until `D06 T01 §3` and `D06 T01 §5` ship. Done when: each skip names its owner, and landing removes it.
- [ ] Prove the probe is red on mismatch: a deliberately mismatched stamp in one surface fails the test naming it. Done when: quoted.
- [ ] Commit: `"release: stamped-surface agreement test"`

**Test checkpoint:** The test passes on a built tree, names its skipped surfaces with owners, and fails naming a deliberately mismatched stamp. Cheaper substitute that fails the checkpoint: eyeballing the About dialog once per release, which is how version drift ships.

-> XREF: D06 T01 §10 -- the registry this test covers
-> XREF: D06 T01 §12 -- the wiring this test proves

## 14. Help Content Pipeline: Guide to Offline HTML


**Surface:** no

The user guide the `D08 T01 §1` contract defines ships as local HTML generated at build time from the Markdown sources: offline-first, no in-app viewer, no CHM. This section builds the pipeline that renders it, the surface map F1 reads, the link check that keeps it honest, and the switchable read base that later flips to the web without regenerating content. There is no guide directory yet and no per-surface doc rule in force beyond the `D08 T01 §1` same-commit item this filing adds, so the pipeline defines the location and naming it renders from.

**Needs:** C++ toolchain (compile)

- [ ] Render the guide to local HTML with stable anchors. Done when: the build produces one HTML page per guide source through the entrypoint that exists at build time, every heading carries an anchor that survives regeneration, and the anchor scheme is recorded. Cheaper substitute that fails the checkpoint: hand-written HTML or per-build anchors, which break every F1 map link on the next build.
- [ ] Map focusable surfaces to guide anchors with a help-home default. Done when: the map covers the surfaces that exist at build time, an unmapped surface or no-focus resolves to help-home, and the map format is recorded. Cheaper substitute that fails the checkpoint: a hardcoded table in the F1 handler, which rots the first time a surface is renamed.
- [ ] Check link integrity in the test runner. Done when: every internal link plus its anchor resolves, external registry and site URLs are well-formed, and a broken link fails the gate naming the page. Cheaper substitute that fails the checkpoint: checking links by hand before release, which is how dead anchors ship.
- [ ] Switch the read base by config without regenerating content. Done when: local package paths serve v1, a config key flips the base to web URLs, unreachable web falls back to local, and the flip changes no generated file, quoted both ways.
- [ ] Commit: `"release: help content pipeline, guide to offline HTML"`

**Test checkpoint:** The build renders every guide source to HTML with stable anchors; the map resolves a mapped surface and defaults to help-home; the link gate passes and fails naming a deliberately broken link; the read base serves local and web from identical content with the offline fallback quoted. Cheaper substitute that fails the checkpoint: rendering the HTML once by hand and shipping it as a static file, which silently divorces help from the guide it claims to show.

-> XREF: D08 T01 §1 -- the content contract this pipeline renders
-> XREF: D06 T01 §15 -- the publishing step this pipeline feeds
-> XREF: D06 T01 §18 -- the F1 behavior that reads this map (moved from D01 T01 §13 on 2026-09-23)

## 15. Web Publishing and Link Switch


**Surface:** no

Publishing the guide to the project website is explicitly deferred past the first release: this row parks on `D06 T01 §9` until a release exists to document. When it runs, it deploys the guide, flips the §14 read base to web, and proves the offline fallback still holds. Operator-confirmed 2026-09-19: the deploy mechanism and the site docs path are decided at build time, not guessed here; support links point at the project homepage.

- [ ] Deploy the guide to the project site with the operator-confirmed mechanism. Done when: the mechanism and the site docs path are recorded, and the deployed pages match the local HTML anchor for anchor.
- [ ] Flip the read base to web. Done when: the config key from §14 points at the site and fresh content serves from the web, quoted.
- [ ] Prove the offline fallback. Done when: with the network cut, help opens the local pages with no error and no blank window, quoted.
- [ ] Commit: `"release: guide web publishing and link switch"`

**Test checkpoint:** The deployed guide matches local HTML anchor for anchor, the read base serves the web, and cut-network help opens local pages cleanly. Cheaper substitute that fails the checkpoint: flipping the base without the fallback proof, which strands offline users on the first outage.

-> XREF: D06 T01 §14 -- the pipeline this section publishes

## 16. Final Acceptance: The Suite As Shipped


**Surface:** no

The last row of the release: one executable pass proving the finished suite is distribution-ready, run fresh on a clean machine. The §9 bare-machine proof shows install works when installers land; this section shows everything works when everything has landed. `process-plan` re-executes this procedure terminally after the last row flips, so the evidence here must be re-runnable from the section alone.

**Needs:** Clean Windows machine (no Visual Studio)

- [ ] Install everything clean: the whole-suite installer plus every standalone tool installer on a clean machine, and confirm each installed tool starts. Done when: every installer reports success and every tool launches, quoted.
- [ ] Prove upgrade and update: a machine carrying the real AutoIt suite upgrades with settings preserved and one copy left, and every installed tool's update check reaches its feed. Done when: both paths are driven and quoted. Cheaper substitute that fails the checkpoint: upgrading from a fixture install, which proves the migrator runs rather than the migration works.
- [ ] Prove the shipped set per tool: docs, language packs, icon, About, F1, and the guide page each resolve for every tool. Done when: the per-tool checklist is confirmed present, quoted, with any gap named rather than skipped.
- [ ] Prove conformance and agreement: the `D07 T01 §3` check passes for every tool and the stamped-surface agreement test passes on the installed set. Done when: both reports are quoted green.
- [ ] Prove clean removal: uninstall every tool and the suite, and confirm nothing remains but user data with its keep-or-remove choice honored. Done when: the machine reads clean, quoted.
- [ ] Commit: `"release: final acceptance of the suite as shipped"`

**Test checkpoint:** Clean install of all installers with every tool launching; real AutoIt upgrade with settings preserved; update checks reaching feeds; per-tool docs, packs, icon, About, F1, and guide confirmed; conformance and agreement green; removal clean. All quoted from one fresh machine. Cheaper substitute that fails the checkpoint: assembling the evidence from earlier sections' stamps, which proves each part worked once rather than the suite working now.

-> XREF: D06 T01 §9 -- the bare-machine harness this acceptance reuses

## 17. About Dialog, From the Registry


**Surface:** yes

> **Arrived 2026-09-23 from `D01 T01 §12`**, by operator decision during the 2026-09-23 groom: in framework-core it closed a whole-TODO gate loop (`D04 T01` waits on all of `D01 T01`, this section waits on `D06 T01 §10`, and this file waits on all of `D04 T01`). It keeps its phase-4 place. The code it touches stays under `src/framework/ui/`, owned by the framework layer per `AGENTS.md`; this section edits it there and adds no framework file of its own.


The suite gets one traditional modal About dialog, Help menu > About, owned by the framework and rendered from the `§10` identity registry: no per-tool copy, no pasted string, no settings sidebar panel. Operator-confirmed 2026-09-19: the logo renders at 80px, and every tool window plus the launcher shell gains a Help menu entry. The tool descriptor selects which registry entry a tool shows; the registry holds every string the dialog draws.

**Fidelity:** the modal dialog, centered with its rows, against `docs/captures/house-style/`. Layout and terminology match the captures; DPI and theme are the approved deviations.
**Job:** a user opens Help > About and learns exactly what they run, who publishes it, and where to go next. Consumer: the dialog rows, each traced to the registry.
**Treatment:** one dialog implementation in the framework, parameterized by registry entry. Cheaper substitute that fails the checkpoint: a settings sidebar panel instead of a modal, or a per-tool About copy, which is how fourteen dialogs drifted apart.
**Chrome:** consume the framework's own controls, theme, and localization loader. No tool draws its own row.
**Needs:** C++ toolchain (compile)

- [ ] Build the modal shell: centered on the parent, OK button with Enter accepting and Esc cancelling, single instance with re-invoking focusing instead of stacking. Done when: a double open shows one dialog focused, and Enter and Esc are each driven and quoted.
- [ ] Render every row from the registry: app logo at 80px from the `resources/logos/` theme pair linked to `https://rizonesoft.com`, app name, version with channel where applicable, the verbatim copyright line, publisher `Rizonetech (Pty) Ltd.`, clickable project/corporate/social links with brand icons, the `GPL-3.0-or-later` line linking the full license text, third-party notices link. Done when: a UI drive proves every row from registry values with launcher URIs matched and the launcher seam mocked.
- [ ] Render light and dark themes with the theme-correct assets. Done when: both themes are driven and the logo and icons match the declared theme assets.
- [ ] Keep the dialog keyboard navigable with screen-reader names on links and buttons. Done when: the tab order runs end to end by drive, and every link and button exposes its asserted name.
- [ ] Add Help menu entries everywhere: the launcher shell and every tool window. Done when: the launcher entry opens the dialog, and the framework harness opens it for two tool descriptors with no tool-side code.
- [ ] Compare golden captures for both themes. Done when: captures are committed and the comparison passes with differences listed.
- [ ] Write the user-guide page for the dialog in the same commit as the implementation. Done when: the page exists, describes every row, and shares the implementation commit.
- [ ] Commit: `"release: about dialog from the identity registry"`

**Test checkpoint:** One dialog focuses on double open; Enter and Esc quoted. Every row traces to the registry with URIs matched. Both themes render their declared assets. Tab order and screen-reader names asserted by drive. Launcher entry plus two harness descriptors open it with no tool-side code. Golden captures pass for both themes. The user-guide page shares the implementation commit. Cheaper substitute that fails the checkpoint: a sidebar panel instead of a modal, which the operator explicitly rejected.

-> XREF: D06 T01 §10 -- the identity registry this dialog renders
-> XREF: D01 T01 §12 -- where this section was written; its Moved marker points here
-> XREF: D01 T01 §7 -- the UI surfaces this dialog builds on
-> XREF: D01 T03 §7 -- the string audit that keeps or cuts each About key and leaves its final text here

## 18. F1 Context Help


**Surface:** no

> **Arrived 2026-09-23 from `D01 T01 §13`**, by operator decision during the 2026-09-23 groom: in framework-core it closed a whole-TODO gate loop (`D04 T01` waits on all of `D01 T01`, this section waits on `D06 T01 §10` through `§14`, and this file waits on all of `D04 T01`). It keeps its phase-4 place. The code it touches stays under `src/framework/ui/`, owned by the framework layer per `AGENTS.md`; this section edits it there and adds no framework file of its own.


F1 opens context help: the guide page for the focused surface through the `D06 T01 §14` map, help-home for unmapped surfaces and no-focus. F1 is unbound today (no `VK_F1` handler and no URL launcher anywhere in `src/` or the UI library), and the AutoIt suite has no F1 help either, so this section is a deliberate addition fenced as new behavior: it changes no cloned surface, it adds a key the originals never had. Operator-confirmed 2026-09-19: a Help menu entry ships alongside F1, matching the §17 About pattern of one framework entry in the launcher shell and every tool window.

**Fidelity:** no surface of its own; the default browser showing the guide page is the surface, rendered from §14 HTML.
**Job:** a user stuck on any surface presses F1 and lands on the page that explains it. Consumer: the focused surface, resolved through the map.
**Treatment:** window-level F1 through the map, opened in the default browser with local fallback, plus a Help menu entry on every window. Cheaper substitute that fails the checkpoint: a Help menu entry alone with no F1 binding, which leaves keyboard users with no path to the page they stand on.
**Chrome Needs:** a Help menu entry per window, following the §17 entries; no other visible control.

- [ ] Route window-level F1 through the surface map. Done when: F1 on a mapped surface opens its guide page, F1 on an unmapped surface or with no focus opens help-home, quoted by drive.
- [ ] Invoke the default browser with local fallback. Done when: the first real URL launcher seam ships here (the §17 drive mocks it), web-unreachable falls back to the local pages, and no tool carries its own launcher. Cheaper substitute that fails the checkpoint: shelling the URL from each window, which is how fourteen launchers drift apart.
- [ ] Add the Help menu entry alongside F1. Done when: the launcher shell and every tool window carry it, and each entry opens help-home, quoted by drive with no tool-side code.
- [ ] Write the guide page documenting the behavior in the same commit as the implementation. Done when: the page exists under the `D08 T01 §1` same-commit rule, documents F1 plus the fallback, and shares the implementation commit.
- [ ] Commit: `"release: F1 context help through the surface map"`

**Test checkpoint:** F1 opens the mapped page and help-home covers unmapped and no-focus; every window's Help entry opens help-home with no tool-side code; the launcher falls back offline; the guide page shares the implementation commit. Cheaper substitute that fails the checkpoint: testing F1 by hand on one window, which proves nothing about the map default.

-> XREF: D06 T01 §14 -- the pipeline and map this behavior reads
-> XREF: D01 T01 §13 -- where this section was written; its Moved marker points here
-> XREF: D01 T03 §1 -- the standard window, which reserves F1 and the Help menu's first position for this section (`docs/framework/standard-window.md`)

## Verification

- [ ] `pwsh scripts/release.ps1` produces the whole set for both architectures
- [ ] The release refuses to build when any gate is not green
- [ ] Every artifact verifies as signed and no credential appears in any tracked file
- [ ] Install, uninstall, and upgrade are proven on a clean machine, silently and interactively
- [ ] A machine carrying the real AutoIt suite upgrades cleanly, with settings preserved and one copy left
- [ ] The consolidation announcement is verified against a real installed build
- [ ] `python scripts/todo-graph.py validate` clean
