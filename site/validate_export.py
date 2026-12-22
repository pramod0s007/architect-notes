"""Fail if a built site contains anything the access manifest does not mark as free and approved.

Usage: python site/validate_export.py <built-site-dir>
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BLOCKED_SUFFIXES = {".map", ".zip", ".pdf", ".java", ".py", ".md"}


def main(site):
    sys.path.insert(0, str(ROOT / "site"))
    import build

    allowed = build.public_papers()
    private = [p for p in _all_papers() if p["n"] not in allowed]
    errors = []

    for f in site.rglob("*"):
        if f.is_file() and f.suffix in BLOCKED_SUFFIXES:
            errors.append(f"blocked file type: {f.relative_to(site)}")

    page_dirs = {f.parent.relative_to(site).as_posix() for f in site.rglob("index.html")}
    for p in private:
        if build.page_path(p) in page_dirs:
            errors.append(f"private paper {p['n']} has a page")

    haystack = [f for f in site.rglob("*") if f.suffix in {".html", ".json", ".xml", ".js", ".txt", ".xml"} and f.is_file()]
    for p in private:
        title = p["title"]
        if len(title) < 12:
            continue
        for f in haystack:
            if title in f.read_text(encoding="utf-8", errors="ignore"):
                errors.append(f"private title '{title}' found in {f.relative_to(site)}")
                break

    for name in ("sitemap.xml", "search.json"):
        for f in site.rglob(name):
            text = f.read_text(encoding="utf-8", errors="ignore")
            for p in private:
                if f"/{build.page_path(p)}/" in text:
                    errors.append(f"private path of paper {p['n']} in {f.relative_to(site)}")
                    break

    if errors:
        print("EXPORT BLOCKED:")
        print("\n".join(f" - {e}" for e in errors[:50]))
        sys.exit(1)
    print(f"export ok: {len(allowed)} approved paper(s), {len(private)} private paper(s) absent")


def _all_papers():
    import build

    out = []
    for vdir in sorted(ROOT.glob("volume-*")):
        vm = build.VOLUME_DIR.match(vdir.name)
        for pdir in sorted(vdir.glob("paper-*")):
            pm = build.PAPER_DIR.match(pdir.name)
            article = pdir / "ARTICLE.md"
            if vm and pm and article.exists():
                text = article.read_text(encoding="utf-8")
                title = next((l[2:].strip() for l in text.splitlines() if l.startswith("# ")), "")
                out.append({"n": int(pm.group(1)), "vol": vm.group(1) + vm.group(2), "vol_slug": vm.group(3),
                            "dir": pdir, "rel": f"{vdir.name}/{pdir.name}", "title": title, "text": text})
    return out


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(Path(sys.argv[1]).resolve())
