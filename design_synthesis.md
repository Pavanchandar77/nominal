# Aureline design synthesis

## Product understanding

The repository contains a local-first Python verification engine and a vanilla JavaScript browser interface. The existing app is already strong in its engineering semantics: plain-text design intent, dimensional analysis, explicit provenance, PASS / FAIL / UNKNOWN resolution, red-team findings, dependency trace, distributions, sweeps, frozen builds, measurements, calibration, and reproducible records. The redesign should preserve these concepts and surface them more clearly rather than replace the core architecture.

## Research references

- PTC Mathcad Prime emphasizes a notebook-like workspace that combines equations, units, text, plots, tables, documentation, and traceability in one professional document. Source: https://www.ptc.com/en/products/mathcad
- Nominal's telemetry article emphasizes fast, low-cognitive-load exploration; time-scale-aware rendering; min/mean/max envelopes that preserve spikes and excursions; and derived calculations performed before presentation bucketing. Source: https://nominal.io/blog/fundamentals-of-nominal-visualizing-telemetry-at-any-scale
- NASA Open MCT frames mission control as a web-based, extensible visualization framework for streaming and historical data, imagery, timelines, procedures, and related views in one place. Sources: https://nasa.github.io/openmct/ and https://software.nasa.gov/software/ARC-15256-1D
- Sift positions engineering telemetry around a governed single source of truth and a single pane of glass, with versioned rules, annotations, lineage, and shareable time-aligned views. Source: https://www.siftstack.com/mission-critical/telemetry-single-source-of-truth

## Design principles to apply

| Principle | Application in the website |
|---|---|
| Instrument, not SaaS | Use a restrained graphite / warm-white palette, sharp geometry, thin rules, compact labels, and dense but legible panels. |
| Mathematical intent is the source | Keep the plain-text sheet and readable equations as the hero's primary object, not a decorative dashboard screenshot. |
| State must be explicit | Make PASS, FAIL, and UNKNOWN visible as first-class states with clear rationale and measured margin. |
| Visuals must explain | Use a deterministic model-to-reality pipeline, uncertainty envelopes, dependency trace, and measurement divergence plot instead of generic decoration. |
| Provenance is part of trust | Show source tags, frozen run hashes, revision metadata, and contributor attribution near the result. |
| Human-scale telemetry | Use min/mean/max envelopes and compact signal traces that preserve spikes and uncertainty without overwhelming the page. |
| Motion is deterministic | Use small trace updates, propagation pulses, and state transitions only when they explain computation; respect reduced motion. |
| Low cognitive load | Keep one clear narrative per section: model, prove, build, measure, learn. Use strong hierarchy, ample whitespace around dense data, and direct CTAs. |

## Brand decision

Use **Aureline** as the working one-word company name. It is a coined, technical-sounding name chosen to evoke measured signal paths and clear evidence while avoiding direct reuse of existing engineering-product names. The existing code/product can remain Nominal internally, but the public experience should present Aureline as the company and “Nominal” as the verification product lineage where useful.

## Implementation direction

The existing static public site is the highest-leverage surface for this request. Keep the local app intact. Refactor the landing page into a more credible engineering-infrastructure narrative with a monochrome editorial shell, a live-looking verification console, an analytical pipeline visual, a divergence chart, and a compact feature architecture. Preserve the existing design-system intent of system fonts, monospace numerics, semantic status colors, and no external assets or font fetches.

## Render verification checkpoint

The redesigned landing page renders correctly in the browser at desktop width. The hero image, dark instrument console, state rail, model-to-reality loop, proof workspace, feature cards, deterministic divergence chart, final CTA, and Aureline footer all load without missing assets. The initial screenshot shows strong hierarchy and the generated bench image provides a technically specific visual anchor. The lower-page scroll confirms the loop and workspace sections hold their intended spacing and contrast. The layout is responsive by CSS, with mobile navigation, stacked proof panels, and compressed grids defined for narrow widths.

## Public Nominal.io reference audit

The public Nominal.io site is a high-contrast black-and-white editorial system with a neon yellow-green accent, oversized condensed-feeling headings, thin technical rules, and sparse uppercase monospace labels. Its hero is not a static image card: it combines a large illustrated hardware object (a stylized race car), telemetry readouts, a route-map panel, and a live operational feel. The site makes motion explicit through visible pause controls for the hero, diagram animation, and ticker ribbons.

The strongest patterns to carry into Aureline are:

| Nominal.io pattern | Aureline translation |
|---|---|
| Black / white + neon signal color | Keep Aureline dark graphite and warm white, but use electric lime as the active signal. |
| Large physical hardware visual | Replace the static hero image with a moving technical scene: calibration rig / board / probe assembly with measured traces and telemetry overlays. |
| Animated system diagram | Use a live model → build → measurement pipeline with pulse packets moving through nodes. |
| Telemetry HUD cards | Add changing speed/temperature/voltage-style readouts tied to a believable verification run. |
| Visible pause affordances | Include a small “pause motion” control and honor reduced-motion preferences. |
| Editorial scroll composition | Use large section transitions, hard rules, full-bleed black panels, and reveal-on-scroll rather than card-heavy SaaS layouts. |
| Product surface close to the narrative | Let the proof workspace and divergence trace feel like the same visual world as the hero, not a separate marketing mockup. |

Reference URL: https://nominal.io/

## Animation-pass verification

The upgraded Aureline hero now renders with the generated high-contrast rig illustration, three live telemetry cards, active lime signal paths, a moving scanline, and visible motion control. Browser verification confirms the button transitions from “Pause motion” to “Resume motion” and visually freezes the hero motion state. The hero now has the same kind of kinetic, instrumented composition observed on the public Nominal.io site, while preserving Aureline’s model-verification narrative.

## Reveal bug found

The rebrand and hero animation render correctly, but the first scroll verification exposed a functional issue: content below the hero can remain at opacity zero during the browser scroll, leaving the verification-loop section visually blank. The scroll-reveal system needs a safe fallback so a missing or delayed observer callback cannot hide core content.

## Reveal fix verification

After the fallback change, the verification-loop section remains fully visible during scrolling. The reveal animation itself is working, but animating the entire section opacity temporarily tints the dark proof panel gray while it enters. This is visually acceptable but could be polished by revealing inner content only and keeping section backgrounds at full opacity.

## Continuous journey verification

The persistent rail now responds to scroll position. At the top it reports **01 DESIGN**, and after scrolling into the verification-loop section it advances to **02 MODEL** while the lime signal visibly travels down the wavy track. This creates the intended single animation thread across the page rather than isolated section effects.

## Full journey verification

Programmatic scroll checks confirmed the following state transitions: System → **02 MODEL**, Proof → **03 VERIFY**, Reality → **05 MEASURE**, and Final CTA → **06 LEARN**. The final browser view shows the lime signal line continuing beside the final call to action and ending at Learn, with the footer remaining readable beneath it. Existing tests continue to pass.

## Upgrade direction

The next pass will move Aureline from a mostly light editorial page into a sleek dark-mode instrument. The hero will use a dependency-free Canvas 2D perspective renderer to create an interactive 3D particle / wireframe verification object with mouse parallax and scroll-linked state. This avoids a heavy library while still delivering a real interactive scene.

Each major section will receive its own visual behavior instead of relying on a single global animation: a pulsing verification pipeline for the system loop, a Monte Carlo particle field for the proof workspace, instrument widgets in the feature section, a moving residual marker and trace in the reality section, and a final calibration/orbit field in the closing CTA. The motion will remain deterministic, pauseable, and reduced-motion aware.

## Dark-mode and section-visual verification

The browser preview now renders Aureline as a dark instrument rather than a light marketing page. The hero includes a visible interactive canvas particle / wireframe scene over the rig image; the system section has a moving signal-propagation beam; the proof section exposes a seeded Monte Carlo sample field; the feature cards have animated risk, unknown, and freeze glyphs; and the journey rail continues to report the current stage. The updated page remains readable in the scroll preview and the existing 132-test suite still passes.

## Runtime verification

All four canvas systems initialize with non-zero dimensions in the browser: hero particle / wireframe scene, Monte Carlo field, reality pulse, and final orbit field. The journey state is active and the motion control is not paused by default. Browser console inspection shows no runtime errors, and the existing repository suite remains green.

## Efficiency-pass verification

The streamlined preview removes the persistent journey rail, hero telemetry cards, Monte Carlo widget, section glyphs, reality pulse, final orbit, scanline, and recurring motion timers. The hero now presents one clear hardware image, one verification record, and two actions. The system and proof sections remain readable and focused, with the core engineering states and numerical evidence intact. The existing 132-test suite passes.

## End-to-end page preview

The Aureline documentation page now presents a clear quick-start intro, sticky section index, code examples, tables, and a softer rounded dark surface system. The field-notes index now has a dedicated editorial hero, three linked engineering articles, a clear editorial promise, and shared Aureline navigation/footer. Both pages load with no visible old-brand references.

## Licensing and article preview

The licensing page now has a softer premium hero, three rounded licence cards, clear download and contact actions, a concise commercial-use boundary, and a reduced FAQ. A full article preview confirms the long-form template now carries Aureline branding, a comfortable reading column, strong display hierarchy, and a technical CTA without the old hard-edged page treatment.

## Final consistency check

All explicit old-brand and legacy-domain references are removed from the public pages; remaining lowercase uses of “nominal” are technical engineering terminology describing baseline conditions, not product branding. Sitemap and robots metadata now point to `aureline.systems`. Navigation and footer links resolve to the Aureline landing page, docs, field notes, pricing, and contact paths. The final test suite reports 132 tests OK.
