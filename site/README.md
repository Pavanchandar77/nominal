# NOMINAL — marketing site

Static HTML. No build step, no framework, no external requests. Every font is a
system font and every asset is local, so the site loads fast and works forever.

## Structure

```
index.html                    landing page
pricing.html                  pricing, licence terms, purchase FAQ
docs/index.html               full documentation
blog/index.html               blog index
blog/*.html                   three seed articles targeting high-intent searches
assets/site.css               design system (light + dark via prefers-color-scheme)
assets/partials.js            nav + footer, so the brand name lives in one place
assets/shot-*.png             product screenshots
robots.txt, sitemap.xml       SEO
rebrand.py                    rename the product everywhere in one command
```

## Preview locally

```
python3 -m http.server 8000
```

Then open http://localhost:8000

## Deploy (all free)

**Cloudflare Pages** — connect the repo, framework preset "None", output
directory `/`. Free, fast, global.

**Netlify** — drag the folder onto app.netlify.com/drop. Done.

**GitHub Pages** — push to a repo, Settings → Pages → deploy from branch root.

All three give you a free TLS certificate and a custom domain.

## Before you launch

1. **Pick the name.** `python3 rebrand.py YourName yourname.dev`
2. **Buy the domain**, point it at your host.
3. **Wire up checkout.** Replace the two `href="#"` buttons on `pricing.html`
   with your merchant-of-record checkout links. Use a merchant of record
   (Polar, Creem, Paddle) rather than raw Stripe — they become the seller of
   record and handle VAT/GST worldwide, which is the difference between passive
   income and a tax compliance project.
4. **Set the contact address** in `assets/partials.js` (currently
   `hello@example.com`).
5. **Update the download link** on `pricing.html` to your release URL — a
   GitHub Releases asset works well and is free.
6. **Add analytics if you want it.** Plausible or GoatCounter are privacy-
   respecting and won't undercut the "no telemetry" promise the product makes.

## Writing more posts

The three seed articles are the template: a real problem an engineer is
searching for, worked through with actual numbers, with the product appearing
only where it genuinely helps. That ratio is what makes technical content rank
and convert. Copy `blog/i2c-pullup-resistor-sizing.html` as a starting point and
add the new URL to `sitemap.xml` and `blog/index.html`.

Topics with high intent and low competition, in rough priority order:

- Tolerance stack-up analysis for electronics
- Resistor power derating and the temperature curve nobody applies
- LDO thermal design: from dissipation to junction temperature
- Signal chain error budget for current sensing
- Choosing E96 values for a divider ratio
- Why RSS and worst-case disagree, and which to trust
- Crystal load capacitance and the stray you forgot
- Buck converter inductor ripple and saturation margin
