---
trigger: always_on
---
# Design Contract Rule

## Contract
- Authoritative UI contract: `DESIGN.md` (every user-facing surface is held to it).

## Tokens and icons
- Shared UI theme tokens and Lucide icons come from the pinned `Resolute-SDK` commit in `sdk.json` (`shared/resolute-ui/include/resolute/theme.h`, `shared/resolute-ui/include/resolute/icons.h`, and `shared/lucide/icons/` in the provider).
- Suite brand icons live in `brand/resolute-icon.svg` and `brand/resolute-icon-256.png`.

## Never
- Never add raw `#RRGGBB` or `0xRRGGBB`, hardcoded `rgb()` or `ColorF`, or literal spacing, radius, or font size where an SDK theme token exists.
- Never add an inline unmanaged SVG, an emoji as an icon, or an unapproved backdrop.
- Never duplicate shared SDK controls in `src/`; update `Resolute-SDK` and bump `sdk.json`.

## Static lint
- Run `python scripts/design-lint.py` (`strict` mode, `.conclave/design-lint.json`, enforced by `tools/githooks/pre-commit`).

## Rendered check
- Run `pwsh scripts/capture-window.ps1` to capture the built window to PNG with its provenance `.txt` sidecar (sends no synthetic input; fails closed if occluded).
