#!/usr/bin/env python3
"""Stage the GitHub Pages site from the papers in this repo, then build it with Zensical.

Usage: python site/build.py [--out DIR] [--no-build]

Only papers that have an ARTICLE.md are published, in paper-number order. Medium links for papers already on
Medium are read from the root README table; everything else comes from site/links.json.
"""
import argparse
import json
import re
import html
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LINKS = json.loads((ROOT / "site" / "links.json").read_text(encoding="utf-8"))
VOLUME_DIR = re.compile(r"^volume-(\d+)([a-z]?)-(.+)$")
PAPER_DIR = re.compile(r"^paper-(\d+)-(.+)$")
MEDIUM_ROW = re.compile(r"^\|\s*\[(\d+)\]\([^)]*\)\s*\|\s*\[[^\]]*\]\((https://medium\.com/[^)\s]+)\)", re.M)
ACRONYMS = {"ai": "AI", "api": "API", "jvm": "JVM", "rpc": "RPC", "saas": "SaaS", "finops": "FinOps", "rag": "RAG"}


SMALL = {"an", "a", "the", "of", "and", "for", "to", "in", "at", "by", "on", "or"}


def pretty(slug):
    words = slug.split("-")
    return " ".join(ACRONYMS.get(w, w if (w in SMALL and i) else w.capitalize()) for i, w in enumerate(words))


def medium_links():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    return {int(n): url for n, url in MEDIUM_ROW.findall(readme)}


PUBLIC_STATUS = {"approved", "scheduled", "published"}


def public_papers():
    """Private by default: a paper is built only if access.json lists it as free and approved or published."""
    manifest = json.loads((ROOT / "site" / "access.json").read_text(encoding="utf-8"))
    return {int(k) for k, v in manifest["papers"].items()
            if v.get("access") == "free" and v.get("status") in PUBLIC_STATUS}


def collect():
    allowed = public_papers()
    papers = []
    for vdir in sorted(ROOT.glob("volume-*")):
        vm = VOLUME_DIR.match(vdir.name)
        if not vm:
            continue
        for pdir in sorted(vdir.glob("paper-*")):
            pm = PAPER_DIR.match(pdir.name)
            article = pdir / "ARTICLE.md"
            if not (pm and article.exists()) or int(pm.group(1)) not in allowed:
                continue
            text = article.read_text(encoding="utf-8")
            title = next((l[2:].strip() for l in text.splitlines() if l.startswith("# ")), pretty(pm.group(2)))
            papers.append({"n": int(pm.group(1)), "vol": vm.group(1) + vm.group(2), "vol_slug": vm.group(3),
                           "dir": pdir, "rel": f"{vdir.name}/{pdir.name}", "title": title, "text": text})
    return sorted(papers, key=lambda p: p["n"])


def vol_key(vol):
    return f"v{int(re.match(r'\d+', vol).group()):02d}{re.sub(r'\d+', '', vol)}"


def to_toml(v):
    if isinstance(v, str):
        return json.dumps(v)
    if isinstance(v, list):
        return "[" + ", ".join(to_toml(x) for x in v) + "]"
    return "{" + ", ".join(f"{json.dumps(k)} = {to_toml(x)}" for k, x in v.items()) + "}"


def page_path(p):
    return f"{vol_key(p['vol'])}/p{p['n']:03d}"


def author_block(medium_url=None, code_rel=None):
    parts = [f"**By {LINKS['author']}**", f"[LinkedIn]({LINKS['linkedin_url']})",
             f"[Medium profile]({LINKS['medium_url']})", f"[Website]({LINKS['site_url']})",
             f"[GitHub repo]({LINKS['repo_url']})"]
    lines = ["", "---", "", " · ".join(parts), ""]
    if code_rel:
        lines.append(f"[Source code and runnable demos for this paper]({LINKS['repo_url']}/tree/main/{code_rel})")
        lines.append("")
    if medium_url:
        lines.insert(3, f"Also on Medium: [read this paper there]({medium_url})")
        lines.insert(4, "")
    return "\n".join(lines)


def nav_block(prev, nxt):
    bits = []
    if prev:
        bits.append(f"[← Paper {prev['n']}: {prev['title']}](../../{page_path(prev)}/)")
    if nxt:
        bits.append(f"[Paper {nxt['n']}: {nxt['title']} →](../../{page_path(nxt)}/)")
    return ("\n" + " | ".join(bits) + "\n") if bits else ""


OLD_FOOTER = re.compile(r"^\*(?:Code samples for this series|All papers and runnable|Previous →|Next →).*\*$")


def strip_old_footer(text):
    """Drop the hand-written series footer and Previous/Next lines the older Medium drafts end with."""
    lines = text.rstrip().splitlines()
    while lines and (not lines[-1].strip() or lines[-1].strip() == "---" or OLD_FOOTER.match(lines[-1].strip())):
        lines.pop()
    return "\n".join(lines).rstrip()


def stage(out):
    papers, medium = collect(), medium_links()
    if not papers:
        sys.exit("no paper with an ARTICLE.md found")
    docs = out / "docs"
    if docs.exists():
        shutil.rmtree(docs)
    docs.mkdir(parents=True)
    by_vol = {}
    for i, p in enumerate(papers):
        dest = docs / page_path(p)
        (dest / "diagrams").mkdir(parents=True)
        for png in (p["dir"] / "diagrams").glob("*.png"):
            shutil.copyfile(png, dest / "diagrams" / png.name)
        has_explorer = (p["dir"] / "explorer" / "explorer.html").exists()
        if has_explorer:
            shutil.copyfile(p["dir"] / "explorer" / "explorer.html", dest / "explorer.html")
        body = strip_old_footer(p["text"]) + "\n"
        if has_explorer:
            body += "\n[Open the interactive explorer](explorer.html)\n"
        body += author_block(medium.get(p["n"]), p["rel"])
        body += nav_block(papers[i - 1] if i else None, papers[i + 1] if i + 1 < len(papers) else None)
        (dest / "index.md").write_text(body, encoding="utf-8")
        by_vol.setdefault(p["vol"], []).append(p)
    parts = json.loads((ROOT / "site" / "parts.json").read_text(encoding="utf-8"))
    for part in parts:
        part["volumes"] = [v for v in part["volumes"] if v in by_vol]
    parts = [part for part in parts if part["volumes"]]
    placed = [v for part in parts for v in part["volumes"]]
    if sorted(placed) != sorted(by_vol) or len(placed) != len(set(placed)):
        sys.exit(f"parts.json must place every published volume exactly once: {sorted(set(by_vol) ^ set(placed))}")
    roman = ["I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI", "XII"]
    home = [f"# {LINKS['site_name']}", "", f"## {LINKS['subtitle']}", "", f"*{LINKS['tagline']}*", "",
            "Each paper starts from a pressure on a fictional commerce platform, shows the wrong direction, then the "
            "principle applied, with three runnable Java demos, three diagrams and an interactive explorer.", "",
            f"{len(papers)} papers in {len(by_vol)} volumes, grouped into {len(parts)} parts. Pick a part:", ""]
    nav = [{"Home": "index.md"}]
    for i, part in enumerate(parts):
        slug = f"part-{i + 1}"
        label = f"Part {roman[i]}: {part['title']}"
        vols = sorted(part["volumes"], key=vol_key)
        count = sum(len(by_vol[v]) for v in vols)
        lines = [f"# {label}", "", part["blurb"], ""]
        vnav = [{"Overview": f"{slug}/index.md"}]
        for v in vols:
            vt = f"Volume {v}: {pretty(by_vol[v][0]['vol_slug'])}"
            lines += [f"## {vt}", ""] + [f"{p['n']}. [{p['title']}](../{page_path(p)}/)" for p in by_vol[v]] + [""]
            vnav.append({vt: [{f"{p['n']}. {p['title']}": f"{page_path(p)}/index.md"} for p in by_vol[v]]})
        (docs / slug).mkdir()
        (docs / slug / "index.md").write_text("\n".join(lines) + "\n" + author_block(), encoding="utf-8")
        nav.append({label: vnav})
        home += [f"### [{label}]({slug}/)", "", f"{part['blurb']}", "",
                 f"*{len(vols)} volumes, {count} papers:* " + " · ".join(
                     f"[V{v}](" + f"{slug}/#volume-{v}-" + re.sub(r'[^a-z0-9]+', '-', pretty(by_vol[v][0]['vol_slug']).lower()).strip('-') + ")"
                     for v in vols), ""]
    home.append(author_block())
    (docs / "index.md").write_text("\n".join(home), encoding="utf-8")
    config = (f'[project]\nsite_name = "{LINKS["site_name"]}"\nsite_url = "{LINKS["site_url"]}"\n'
              f'site_description = "{LINKS["subtitle"]}: {LINKS["tagline"]}"\n'
              f'copyright = "By {LINKS["author"]}"\n'
              f'nav = {to_toml(nav)}\n')
    (out / "zensical.toml").write_text(config, encoding="utf-8")
    print(f"staged {len(papers)} paper(s) in {len(by_vol)} volume(s) at {out}")


def add_social_tags(site_dir):
    """Zensical emits no Open Graph tags; without them LinkedIn shows a link card with no image."""
    base = LINKS["site_url"].rstrip("/")
    shutil.copyfile(ROOT / "site" / "assets" / "og-image.png", site_dir / "og-image.png")
    desc = html.escape(f"{LINKS['subtitle']}: {LINKS['tagline']}", quote=True)
    count = 0
    for page in site_dir.rglob("index.html"):
        text = page.read_text(encoding="utf-8")
        m = re.search(r"<title>(.*?)</title>", text, re.S)
        if not m or "og:image" in text:
            continue
        rel = page.parent.relative_to(site_dir).as_posix()
        url = f"{base}/" + (rel + "/" if rel != "." else "")
        tags = (f'<meta property="og:type" content="article">'
                f'<meta property="og:site_name" content="{html.escape(LINKS["site_name"], quote=True)}">'
                f'<meta property="og:title" content="{html.escape(html.unescape(m.group(1)).strip(), quote=True)}">'
                f'<meta property="og:description" content="{desc}">'
                f'<meta property="og:url" content="{url}">'
                f'<meta property="og:image" content="{base}/og-image.png">'
                f'<meta name="twitter:card" content="summary_large_image">')
        page.write_text(text.replace("</head>", tags + "</head>", 1), encoding="utf-8")
        count += 1
    print(f"added social tags to {count} page(s)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path)
    ap.add_argument("--no-build", action="store_true")
    a = ap.parse_args()
    out = (a.out or Path(tempfile.mkdtemp(prefix="an-site-"))).resolve()
    out.mkdir(parents=True, exist_ok=True)
    stage(out)
    if not a.no_build:
        subprocess.run([sys.executable, "-m", "zensical", "build", "-f", str(out / "zensical.toml")], check=True, cwd=out)
        add_social_tags(out / "site")
        print(f"site built at {out / 'site'}")


if __name__ == "__main__":
    main()
