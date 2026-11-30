# DESIGN.md — CKEY Console

## Discovery
- Artifact: local ops dashboard / control panel (dashboard-data-tool). One user, long sessions, glance + act.
- Positioning: technical, utilitarian. Primary action: start a batch. Secondary: watch log, copy keys.
- Adjectives: precise, terse, instrument-like, calm.
- Aesthetic essence: **field instrument ledger**.

## Aesthetic commitment
Light cool-grey instrument panel with one black log slab. Flat, border-defined (no shadows, no gradients, no glow). Data is mono + tabular numerals. Layout is a fixed config rail plus a ledger row, not a card grid.

## Signature move
**Tick ruler**: full-width progress rule under the header, one tick per target account, filled in accent as accounts are created. Count printed in mono at the right.

## Tokens
- Fonts: UI `Schibsted Grotesk`, data `Red Hat Mono` (fallback Segoe UI / Consolas). Not Inter.
- Scale (ratio 1.2, base 14px): 11.7 / 14 / 16.8 / 20 / 24 / 29
- Spacing: base 4px; groups 8-12, sections 24-32.
- Radius: 2px (controls), 4px (slab). Nothing larger.
- Elevation: border only (1px). No shadows.
- Palette (OKLCH):
  - bg `oklch(0.97 0.004 250)`, surface `oklch(0.995 0.002 250)`, fg `oklch(0.2 0.01 250)`, muted `oklch(0.48 0.012 250)`, border `oklch(0.88 0.006 250)`
  - accent `oklch(0.66 0.19 45)` (signal orange, run state + progress only)
  - ok `oklch(0.5 0.12 155)`, warn `oklch(0.55 0.13 75)`, bad `oklch(0.5 0.19 25)`
  - log slab `oklch(0.18 0.01 250)`
- Dark scheme: tokens swapped via `prefers-color-scheme`; designed, not inverted. Log slab unchanged.
- Motion: 120ms ease-out, color/opacity/transform only; none under `prefers-reduced-motion`.

## Craft decisions
- Buttons ranked: Start = solid ink, Stop = outline, Create key = text-weight tertiary. Not colored by meaning.
- Stats: ledger row divided by rules. Numerals right-sized, tabular. Errors turn red only when > 0.
- Tables: left-aligned text, mono data, light row rules, actions right.
- Status: text + square marker. No pulsing dot.
- Icons: none decorative. Text labels.
- Focus: 2px accent outline, 2px offset. Targets >= 28px.

## Slop audit
- No Inter/Roboto/system primary face: pass
- No purple/indigo, no teal-on-black default: pass
- No gradients, glow, glass, radial spotlights: pass
- No pulse/hover-lift/animate-everything: pass
- No border + shadow stacked: pass
- Not hero/3-cards/testimonials template: pass (rail + ledger + log)
- Accessibility: labels bound, aria-live on log + stats, reduced-motion honored

## Changelog
- 2026-11-30: full restyle of web/index.html. JS/API behavior unchanged.
