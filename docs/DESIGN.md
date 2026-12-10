# HydroTorrens Interactive Manual — Design System (`DESIGN.md`)

## 1. Visual Direction & Surface Mode
- **Surface Mode:** `Read` (long-form technical manual, `68ch` prose measure, sticky TOC, clean equations & tables) + `Operate` (interactive pipeline explorer, ES/EN instant switch, resolution/regime comparators, searchable troubleshooting filter).
- **Dials:** Variance `5/10` · Motion `3/10` (functional transitions on `transform` & `opacity` only, respecting `prefers-reduced-motion: reduce`) · Density `6/10`.
- **Domain Identity:** Hydrological & geospatial engineering (QGIS 4 / PyQt6 / SAGA / USDA-NRCS / IDEAM / INVIAS / RAS). Zero generic SaaS templates, zero gradients-for-show, zero emoji icons (100% uniform-stroke vector SVGs).

## 2. Semantic Palette (`:root` Tokens Only)
| Token | Hex | Role |
| :--- | :--- | :--- |
| `--bg-canvas` | `#f8fafc` | Page ground (cool topographic mist) |
| `--bg-surface` | `#ffffff` | Editorial cards, tables, code panels |
| `--bg-tinted` | `#f1f5f9` | Secondary panels, table headers, subtle pills |
| `--bg-navy` | `#0e2841` | Institutional header & dark telemetry band |
| `--ink-primary` | `#0f172a` | Body prose & headings (`> 15:1` on `#ffffff`) |
| `--ink-secondary` | `#334155` | Captions, metadata, secondary descriptions (`> 9:1`) |
| `--ink-muted` | `#475569` | Footnotes, TOC muted labels (`> 7:1` WCAG AAA) |
| `--accent-hydro` | `#156082` | Primary institutional petrol blue (links, active tabs, headings) |
| `--accent-stream` | `#0284c7` | Interactive focus ring, active step indicator, chart highlight |
| `--accent-ok` | `#047857` | In-domain / approved QA-QC status badge |
| `--accent-warn` | `#b45309` | Caution / domain-limit alert |
| `--accent-err` | `#b91c1c` | Out-of-domain / rejected station alert |
| `--border-subtle` | `#cbd5e1` | Hairline dividers & table rules |

## 3. Typography & Layout
- **Typefaces (2 families max):** System technical sans (`"Segoe UI", "Inter", system-ui, -apple-system, sans-serif`) + technical monospace (`"Cascadia Code", "Consolas", ui-monospace, monospace`) for CRS codes, file paths, equations, and parameters.
- **Numerals:** `font-variant-numeric: tabular-nums` enforced across all KPI cards, tables, coordinates, and step badges.
- **Grid:** Two-column desktop shell (`268px` sticky navigation rail + `minmax(0, 1fr)` main column) collapsing cleanly to single column at `<= 980px` and compact mobile bar at `<= 640px`.

## 4. Anti-Slop Critique (Pass 2 Verification)
- No uppercase tracked eyebrow spam above every heading (headings speak in sentence case).
- No decorative `border-left: 4px solid` accent bars glued to rounded cards (structural top hairlines or clean full-border callouts only).
- No nested cards inside cards.
- No emojis as UI icons; all icons are crisp inline SVGs (`stroke-width="1.75"`).
- Real Acacías watershed (`350.41 km²`, `DEM_30M.tif`, `EPSG:9377`, 7 IDEAM stations) metrics, maps (`Map 1A`–`Map 4A`), Matplotlib plots, and live PyQt6 GUI captures — zero fabricated numbers.
