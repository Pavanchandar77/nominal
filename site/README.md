# Aureline — marketing site

Static HTML. No build step, no framework, no external requests. Every font is a
system font and every asset is local, so the site loads fast and works forever.

`site/` is the canonical source. The repository root is the GitHub Pages publishing copy. After changing any public page or asset, run `python3 scripts/sync_public_site.py`, review the diff, and push the result to `master`.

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

## Deploy permanently

The selected repository is prepared for GitHub Pages. The root publishing copy contains the complete Aureline landing page, docs, blog, pricing page, assets, sitemap, and robots file. In GitHub, open Settings → Pages and choose **Deploy from a branch**, branch **master**, folder **/(root)**. Every push to `master` then updates the public site.

For each future site change:

```bash
python3 scripts/sync_public_site.py
git diff --check
python3 -m tests.run_all
git add site index.html pricing.html docs blog assets robots.txt sitemap.xml scripts
git commit -m "Update Aureline site"
git push origin master
```

GitHub Pages provides the stable default URL `https://pavanchandar77.github.io/nominal/`. A custom domain can be connected later from the same Pages settings screen.

## Before you launch

1. **Connect the domain**, if you own `aureline.systems`, from the GitHub Pages settings screen.
2. **Wire up checkout** by replacing the licensing email links with your merchant-of-record checkout links.
3. **Update the download link** on `pricing.html` to the release URL for the current Aureline build.
4. **Keep source and production synchronized** by running `python3 scripts/sync_public_site.py` before every site commit.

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
