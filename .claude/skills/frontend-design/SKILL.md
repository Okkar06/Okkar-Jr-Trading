---
name: frontend-design
description: Use when deciding the visual design of the dashboard, charts or HTML reports - layout, color, typography, chart styling, theming.
---

# Frontend design rules

## Tech
- v1 dashboard uses Streamlit (Python only, no separate frontend build).
  Theme via .streamlit/config.toml plus minimal custom CSS. Moving to a web
  framework later requires a new plan approved by the human.

## Process
1. Before building, write a short design plan in the handoff: 4-6 named
   color tokens with hex values, typefaces and roles, an ASCII wireframe for
   phone and desktop, and 2-3 principles.
2. Check the plan is specific to this product, not a generic dashboard
   template. Revise anything that reads as a default.
3. Build, then critique (use screenshots if available) and remove one
   unnecessary element.

## Direction
- Subject: a calm personal trading cockpit for one person, glanced at on a
  phone during market hours. Legibility and calm over excitement.
- Spend boldness in one place: the memorable element is today's net P&L
  against the daily loss limit. Everything else stays quiet.
- Fixed color semantics: an accessible gain/loss pair; one reserved color
  for LIVE mode and the kill switch only. No decorative gradients. Avoid
  clichés like acid green on black.
- Typography: one or two families with a clear scale; tabular numerals for
  all figures.
- Charts: equity curve net of fees with drawdown shading; fees visible;
  consistent axes; ET timezone; labeled units.
- Responsive down to phone width; respects light and dark mode; respects
  reduced motion.
