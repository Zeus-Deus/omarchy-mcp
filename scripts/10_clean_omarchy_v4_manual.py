#!/usr/bin/env python3
"""
Clean the Omarchy 4.x manual (omarchy.org/manual/*) into data/processed/omarchy/manual_v4-*.json.

Since Omarchy 4 ("Quattro") the manual lives on omarchy.org; learn.omacom.io now only keeps the
Omarchy 3 manual "for legacy installations". 6_clean_omarchy.py still reads learn.omacom.io, so
this script runs after it and:
  - adds every omarchy.org/manual page, labelled with the pinned version
  - relabels the learn.omacom.io pages as version "3-legacy", priority 2 (below the 4.x manual)
  - drops manual_index.json, a 12k-word all-in-one page that duplicates every other page
Output keeps the manual_*.json naming, so create_snapshot.sh / setup.sh pick it up unchanged.
"""
import json
import re
from pathlib import Path
from bs4 import BeautifulSoup

V4_DIR = Path("data/raw/omarchy/omarchy.org/manual")
OUT = Path("data/processed/omarchy")
VERSION = re.search(r'VERSION="([0-9.]+)"', Path("scripts/create_snapshot.sh").read_text()).group(1)


def clean(html_file):
    soup = BeautifulSoup(html_file.read_text(encoding="utf-8"), "lxml")
    h1 = soup.select_one("h1") or soup.select_one("title")
    title = h1.get_text().strip() if h1 else html_file.parent.name
    body = soup.select_one("article") or soup.select_one("main")
    if not body:
        return None
    parts = []
    for el in body.find_all(["h2", "h3", "p", "li", "pre"]):
        if el.name in ("p", "li") and el.find_parent(["li", "pre"]):
            continue  # nested; already counted through its parent
        text = el.get_text(" ", strip=True).rstrip("#").strip()
        if el.name in ("h2", "h3"):
            if text:
                parts.append(f"## {text}")
        elif len(text) > 20:
            parts.append(text)
    return title, "\n\n".join(parts)


def main():
    OUT.mkdir(parents=True, exist_ok=True)

    legacy = 0
    for f in OUT.glob("manual_*.json"):
        if f.name.startswith("manual_v4-"):
            continue
        if f.name == "manual_index.json":
            f.unlink()
            continue
        d = json.loads(f.read_text(encoding="utf-8"))
        if d.get("version") == "3-legacy":
            continue  # already relabelled (script re-run)
        d["version"] = "3-legacy"
        d["priority"] = 2  # rank below the current manual
        d["page"] = "[Omarchy 3 legacy manual] " + d["page"].removesuffix(" #").strip()
        d["tags"] = sorted(set(d.get("tags", [])) | {"legacy"})
        f.write_text(json.dumps(d, indent=2, ensure_ascii=False), encoding="utf-8")
        legacy += 1

    count = 0
    for html in sorted(V4_DIR.rglob("index.html")):
        slug = html.parent.relative_to(V4_DIR).as_posix().replace("/", "-") or "manual"
        if slug == "manual":
            continue  # table of contents only
        result = clean(html)
        if not result or len(result[1].split()) < 20:
            continue
        title, content = result
        (OUT / f"manual_v4-{slug}.json").write_text(json.dumps({
            "source": "omarchy",
            "section": "manual",
            "page": title,
            "url": f"https://omarchy.org/manual/{html.parent.relative_to(V4_DIR).as_posix()}/",
            "version": VERSION,
            "priority": 1,
            "tags": ["omarchy", "manual"],
            "content": content,
        }, indent=2, ensure_ascii=False), encoding="utf-8")
        count += 1

    print(f"✅ Omarchy {VERSION} manual: {count} pages; {legacy} Omarchy 3 pages relabelled 3-legacy")


if __name__ == "__main__":
    main()
