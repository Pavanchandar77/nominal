from pathlib import Path
import shutil

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'site'
PUBLIC_FILES = ('index.html', 'pricing.html', 'robots.txt', 'sitemap.xml')
PUBLIC_DIRS = ('assets', 'docs', 'blog')

for name in PUBLIC_FILES:
    shutil.copy2(SOURCE / name, ROOT / name)

for name in PUBLIC_DIRS:
    destination = ROOT / name
    if destination.exists():
        shutil.rmtree(destination)
    shutil.copytree(SOURCE / name, destination)

print('Synced site/ to the GitHub Pages root.')
