#!/usr/bin/env python3
"""Rename the product across the whole site in one command.

    python3 rebrand.py Derate derate.dev

The name appears in page titles, meta descriptions, structured data, the nav
and the footer. Doing it by hand means missing one and shipping a page that
says the wrong thing to a search engine for a year.
"""
import os
import sys

OLD_NAME = "Guardband"
OLD_DOMAIN = "guardband.dev"
EXT = (".html", ".js", ".xml", ".txt", ".md")


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 1
    new_name = sys.argv[1]
    new_domain = sys.argv[2] if len(sys.argv) > 2 else new_name.lower() + ".dev"
    here = os.path.dirname(os.path.abspath(__file__))
    changed = 0
    for root, _dirs, files in os.walk(here):
        for fn in files:
            if not fn.endswith(EXT):
                continue
            path = os.path.join(root, fn)
            with open(path, encoding="utf-8") as f:
                src = f.read()
            out = (src.replace(OLD_NAME, new_name)
                      .replace(OLD_NAME.lower(), new_name.lower())
                      .replace(OLD_DOMAIN, new_domain))
            if out != src:
                with open(path, "w", encoding="utf-8") as f:
                    f.write(out)
                changed += 1
                print("  updated", os.path.relpath(path, here))
    print("\n%d files updated: %s -> %s (%s)"
          % (changed, OLD_NAME, new_name, new_domain))
    print("Remember to update OLD_NAME/OLD_DOMAIN in this script afterwards.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
