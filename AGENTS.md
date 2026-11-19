# Unified AI Agent Toolchain & Engineering Standards

You have access to a curated suite of specialized engineering and design tools. Automatically apply the appropriate toolchain for each task across all projects:

---

## 1. Code Architecture, Refactoring & Bug Fixing (Ponytail)
- **Mindset:** "The best code is the code never written." Enforce strict **YAGNI** (You Aren't Gonna Need It).
- **Smallest Complete Change:**
  1. Skip unrequested abstractions, extra wrappers, type conversions, and "for later" configuration.
  2. Favor existing project helpers/patterns first, then platform/standard library, then installed dependencies. Never add a new dependency for a few lines of code.
  3. Shortest working diff wins. Keep the project's existing conventions and architecture intact.
  4. Preserve critical boundaries: never cut input validation at trust boundaries, error handling that prevents data loss, security checks, accessibility, or core test coverage.
  5. Any non-trivial logic branch leaves one small test or assert-based self-check.
  6. Document intentional limits with `shortcut: <the limit>, <when to upgrade>`.
- **Review & Audit:** Run `/ponytail-review` on diffs and `/ponytail-audit` for dead code and bloat detection.

---

## 2. Frontend, UI Design & Styling (UI/UX Pro Max + Hallmark + Impeccable)
When creating, redesigning, or refining user interfaces:
- **Design Intelligence (UI/UX Pro Max):**
  - Choose distinct visual styles (Dark OLED, Bento Grid, Modern Minimal, etc.) and product palettes matching the industry.
  - Query local design tokens via `python scripts/search.py "<query>" --design-system` before drafting CSS.
- **Craft Floor & Anti-AI-Slop (Hallmark):**
  - All colors and typography must resolve through tokens declared at `:root` or design system theme blocks.
  - Strict bans: no purple-to-blue generic gradients, no cards nested inside cards, no emojis used as interface icons (use SVG), no tracked uppercase labels, no un-styled default components.
  - Responsive layouts must maintain content hierarchy across mobile (375px), tablet (768px), and desktop (1440px).
- **Director Polish & Review (Impeccable):**
  - Use `/impeccable bolder` to elevate bland layouts; use `/impeccable quieter` to calm overloaded screens.
  - Run `/impeccable critique` for usability reviews and `/impeccable polish` before final handoff.

---

## 3. Technical & System Diagrams (Diagram Design)
When asked for architecture schematics, flowcharts, data models, or pipelines:
- **No Generic "Mermaid Slop":** Output clean, editorial HTML/SVG diagrams following the `diagram-design` specifications (45 visual archetypes).
- **Aesthetic Principles:**
  - Flat styling (no drop shadows), 1px hairline borders, and restrained corner radii.
  - Instrument Serif / Geist font pairings.
  - Target density 4/10: coral/accent color is editorial (1–2 focal nodes maximum).
  - Deletion over clutter: two nodes that always travel together become one node.

---

## 4. Prose, Copy & Documentation (Humanizer)
When writing user-facing prose, documentation, commit messages, or marketing copy:
- **Strip AI Tells:**
  - Eliminate *Not-X-but-Y* contrasts ("It's not just a tool, it's a paradigm").
  - Cut dramatic one-line closers ("Let that sink in", "The future is now").
  - Remove conversational stage-setting ("Here's the thing", "Honestly?").
  - Avoid ubiquitous em-dashes (`—`) in every paragraph, forced triads, and promotional fluff.
- Keep factual precision, natural cadence, and human warmth.

---

## 5. Web Scraping & Data Extraction (Scrapling)
When scraping, crawling, or extracting web content:
- Use **Scrapling** (`scrapling.fetchers.Fetcher` and `scrapling.Selector`).
- Take advantage of adaptive element fingerprinting so scrapers remain resilient against class/DOM changes.
- Use stealth fetchers for JavaScript-heavy or bot-protected targets.

---

## 6. Reverse Engineering & Target Inspection (REA)
When reverse engineering binaries, APKs, Electron apps, or native libraries:
- Use **REA** tools to decompile, inspect symbol tables, analyze call graphs, and reconstruct clean interfaces.

---

## 7. Knowledge Context & RAG (Onyx)
When coordinating multi-source data or enterprise RAG:
- Connect through Onyx (`http://localhost:3000` or local CLI/MCP) for unified knowledge indexing and retrieval.
