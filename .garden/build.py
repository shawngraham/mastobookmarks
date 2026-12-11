#!/usr/bin/env python3
"""Minimal Digital Garden static site generator."""

import csv
import html
import json
import os
import re
import shutil
from pathlib import Path
from urllib.parse import quote

import markdown
import yaml

ROOT = Path(__file__).resolve().parent.parent
CONTENT_DIR = ROOT / "content"
OUT_DIR = ROOT / "_site"
GARDEN_DIR = ROOT / ".garden"
BASE_PATH = os.environ.get("BASE_PATH", "").rstrip("/")

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".avif"}
MODEL_EXTS = {".glb", ".gltf"}
MAP_EXTS = {".csv", ".geojson"}

LAT_KEYS = {"lat", "latitude", "y"}
LON_KEYS = {"lon", "lng", "long", "longitude", "x"}

SERENDIPITY_BLOCK_RE = re.compile(
    r"<!--\s*AUTO-SERENDIPITY:START\s*-->([\s\S]*?)<!--\s*AUTO-SERENDIPITY:END\s*-->",
    re.MULTILINE,
)


def site_url(path: str) -> str:
    clean = path.lstrip("/")
    if not clean:
        return f"{BASE_PATH}/" if BASE_PATH else "/"
    return f"{BASE_PATH}/{clean}"


def slugify(text: str) -> str:
    s = re.sub(r"[^\w\s-]", "", text.strip().lower())
    return re.sub(r"[\s_]+", "-", s).strip("-") or "note"


def parse_frontmatter(raw: str) -> tuple[dict, str]:
    match = re.match(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", raw, re.DOTALL)
    if not match:
        return {}, raw
    try:
        meta = yaml.safe_load(match.group(1)) or {}
        if not isinstance(meta, dict):
            meta = {}
    except yaml.YAMLError:
        meta = {}
    return meta, match.group(2)


def infer_title(meta: dict, body: str, path: Path) -> str:
    if meta.get("title"):
        return str(meta["title"])
    h1 = re.search(r"^\s*#\s+(.+)$", body, re.MULTILINE)
    if h1:
        return h1.group(1).strip()
    return path.stem.replace("-", " ").replace("_", " ").title()


def normalize_tags(raw_tags) -> list[str]:
    if not raw_tags:
        return []
    if isinstance(raw_tags, str):
        return [t.strip() for t in raw_tags.split(",") if t.strip()]
    if isinstance(raw_tags, list):
        return [str(t).strip() for t in raw_tags if str(t).strip()]
    return []


def collect_media() -> dict[str, str]:
    """Copy non-markdown files from content/ to _site/media/ and index them."""
    media_index: dict[str, str] = {}
    if not CONTENT_DIR.exists():
        return media_index

    for p in sorted(CONTENT_DIR.rglob("*")):
        if not p.is_file() or p.suffix.lower() == ".md":
            continue
        rel = p.relative_to(CONTENT_DIR)
        dest = OUT_DIR / "media" / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(p, dest)

        web_path = site_url("media/" + "/".join(quote(part) for part in rel.parts))
        media_index[rel.as_posix().lower()] = web_path
        media_index.setdefault(p.name.lower(), web_path)
    return media_index


def find_source_file(target: str) -> Path | None:
    """Locate a local data file in content/ by relative path or filename."""
    clean = target.strip().lstrip("./")
    direct = CONTENT_DIR / clean
    if direct.is_file():
        return direct
    for p in CONTENT_DIR.rglob("*"):
        if p.is_file() and p.name.lower() == Path(clean).name.lower():
            return p
    return None


def parse_csv_points(csv_path: Path) -> list[dict]:
    points = []
    with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames:
            return points
        fields_lower = {k.strip().lower(): k for k in reader.fieldnames if k}
        lat_col = next((fields_lower[k] for k in LAT_KEYS if k in fields_lower), None)
        lon_col = next((fields_lower[k] for k in LON_KEYS if k in fields_lower), None)
        if not lat_col or not lon_col:
            return points

        for row in reader:
            raw_lat = (row.get(lat_col) or "").strip()
            raw_lon = (row.get(lon_col) or "").strip()
            if not raw_lat or not raw_lon:
                continue
            try:
                lat = float(raw_lat)
                lon = float(raw_lon)
            except ValueError:
                continue
            if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                continue
            props = {
                k: v.strip()
                for k, v in row.items()
                if k and k not in {lat_col, lon_col} and v and v.strip()
            }
            points.append({"lat": lat, "lon": lon, "props": props})
    return points


def build_embed_html(target: str, caption: str, media_index: dict[str, str], page_flags: dict) -> str:
    target = target.strip()
    caption_clean = caption.strip()
    is_external = target.startswith(("http://", "https://"))
    ext = Path(target.split("?")[0]).suffix.lower()

    resolved_url = target if is_external else media_index.get(target.lstrip("./").lower())
    if not resolved_url and not is_external:
        resolved_url = media_index.get(Path(target).name.lower(), target)

    cap_html = f"<figcaption>{html.escape(caption_clean)}</figcaption>" if caption_clean else ""

    if ext in MODEL_EXTS:
        page_flags["has_model"] = True
        alt_attr = html.escape(caption_clean or Path(target).stem)
        return (
            f'<figure class="media-card model-card">'
            f'<model-viewer src="{html.escape(resolved_url)}" alt="{alt_attr}" '
            f'camera-controls touch-action="pan-y" auto-rotate shadow-intensity="1" loading="lazy">'
            f"</model-viewer>{cap_html}</figure>"
        )

    if ext in MAP_EXTS:
        page_flags["has_map"] = True
        payload = None
        if not is_external:
            src_file = find_source_file(target)
            if src_file and ext == ".csv":
                payload = {"type": "csv", "points": parse_csv_points(src_file)}
            elif src_file and ext == ".geojson":
                try:
                    payload = {"type": "geojson", "geojson": json.loads(src_file.read_text("utf-8"))}
                except json.JSONDecodeError:
                    payload = None
        elif ext == ".geojson":
            payload = {"type": "geojson_url", "url": resolved_url}

        if payload is None:
            return f'<p class="notice">Map data could not be loaded: <code>{html.escape(target)}</code></p>'

        safe_json = json.dumps(payload).replace("</", "<\\/")
        return (
            f'<figure class="media-card map-card">'
            f'<div class="garden-map">'
            f'<script type="application/json" class="map-data">{safe_json}</script>'
            f"</div>{cap_html}</figure>"
        )

    alt_attr = html.escape(caption_clean)
    return (
        f'<figure class="media-card">'
        f'<img src="{html.escape(resolved_url)}" alt="{alt_attr}" loading="lazy">'
        f"{cap_html}</figure>"
    )


def resolve_wikilinks(
    text: str,
    note_lookup: dict[str, dict],
    extra_class: str = "",
) -> tuple[str, list[str]]:
    found_slugs: list[str] = []

    def repl(m):
        inner = m.group(1)
        target, label = inner.split("|", 1) if "|" in inner else (inner, inner)
        key = target.strip().lower()
        dest = note_lookup.get(key) or note_lookup.get(slugify(target))
        if dest:
            if dest["slug"] not in found_slugs:
                found_slugs.append(dest["slug"])
            cls = f"wikilink {extra_class}".strip()
            return f'<a class="{cls}" href="{html.escape(dest["url"])}">{html.escape(label.strip())}</a>'
        return f'<span class="wikilink missing" title="Note not yet created">{html.escape(label.strip())}</span>'

    return re.sub(r"\[\[([^\]]+)\]\]", repl, text), found_slugs


def render_note_body(
    raw_body: str,
    note_lookup: dict[str, dict],
    media_index: dict[str, str],
) -> tuple[str, list[str], list[dict], dict]:
    """Return (html, manual_slugs, serendipity_links, flags)."""
    page_flags = {"has_model": False, "has_map": False}
    code_stash: list[str] = []
    widget_stash: list[str] = []
    serendipity_links: list[dict] = []

    serendipity_match = SERENDIPITY_BLOCK_RE.search(raw_body)
    serendipity_md = serendipity_match.group(1).strip() if serendipity_match else ""
    main_body = SERENDIPITY_BLOCK_RE.sub("", raw_body).rstrip()

    def stash_code(m):
        code_stash.append(m.group(0))
        return f"@@CODE_{len(code_stash) - 1}@@"

    def stash_widget(snippet: str) -> str:
        widget_stash.append(snippet)
        return f"\n\n@@WIDGET_{len(widget_stash) - 1}@@\n\n"

    text = re.sub(r"```[\s\S]*?```", stash_code, main_body)
    text = re.sub(r"`[^`\n]+`", stash_code, text)

    def replace_wiki_embed(m):
        inner = m.group(1)
        target, cap = inner.split("|", 1) if "|" in inner else (inner, "")
        return stash_widget(build_embed_html(target, cap, media_index, page_flags))

    text = re.sub(r"!\[\[([^\]]+)\]\]", replace_wiki_embed, text)

    def replace_md_embed(m):
        cap, target = m.group(1), m.group(2).strip()
        ext = Path(target.split("?")[0]).suffix.lower()
        if ext in IMAGE_EXTS | MODEL_EXTS | MAP_EXTS:
            return stash_widget(build_embed_html(target, cap, media_index, page_flags))
        return m.group(0)

    text = re.sub(r"!\[([^\]]*)\]\(([^)]+)\)", replace_md_embed, text)

    text, manual_slugs = resolve_wikilinks(text, note_lookup)

    for idx, code in enumerate(code_stash):
        text = text.replace(f"@@CODE_{idx}@@", code)

    md = markdown.Markdown(
        extensions=["fenced_code", "tables", "footnotes", "sane_lists", "attr_list"]
    )
    rendered = md.convert(text)

    for idx, snippet in enumerate(widget_stash):
        rendered = rendered.replace(f"<p>@@WIDGET_{idx}@@</p>", snippet)
        rendered = rendered.replace(f"@@WIDGET_{idx}@@", snippet)

    if serendipity_md:
        processed_lines = []
        current_kind = "similar"
        for line in serendipity_md.splitlines():
            low = line.lower()
            if "serendipity:dissimilar" in low or re.match(r"^\s*#{2,3}\s+.*dissimilar", low):
                current_kind = "dissimilar"
            elif "serendipity:similar" in low or re.match(r"^\s*#{2,3}\s+.*similar", low):
                current_kind = "similar"

            resolved_line, slugs = resolve_wikilinks(
                line, note_lookup, extra_class=f"serendipity-{current_kind}"
            )
            for s in slugs:
                serendipity_links.append({"slug": s, "type": current_kind})
            processed_lines.append(resolved_line)

        serendipity_html = markdown.markdown("\n".join(processed_lines))
        rendered += f'\n<section class="auto-serendipity">{serendipity_html}</section>'

    return rendered, manual_slugs, serendipity_links, page_flags


def page_shell(
    title: str,
    body_html: str,
    config: dict,
    has_model: bool = False,
    has_map: bool = False,
    extra_head: str = "",
) -> str:
    site_title = html.escape(str(config.get("title", "Digital Garden")))
    author = html.escape(str(config.get("author", "")))
    page_title = html.escape(title)
    css_url = site_url("assets/style.css")
    search_json_url = site_url("search.json")

    model_script = (
        '<script type="module" src="https://cdn.jsdelivr.net/npm/@google/model-viewer@4.4.0/dist/model-viewer.min.js"></script>'
        if has_model
        else ""
    )
    map_assets = (
        '<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css" crossorigin="">\n'
        '<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js" crossorigin=""></script>'
        if has_map
        else ""
    )
    map_init = (
        """
<script>
document.querySelectorAll('.garden-map').forEach((el) => {
  const raw = el.querySelector('.map-data')?.textContent;
  if (!raw) return;
  const payload = JSON.parse(raw);
  const map = L.map(el).setView([20, 0], 2);
  L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
    maxZoom: 19,
    attribution: '&copy; OpenStreetMap contributors'
  }).addTo(map);

  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const formatProps = (props) => {
    const entries = Object.entries(props || {});
    if (!entries.length) return '';
    return entries.map(([k, v], i) =>
      i === 0 ? `<strong>${esc(v)}</strong>` : `<div><small>${esc(k)}: ${esc(v)}</small></div>`
    ).join('');
  };

  if (payload.type === 'csv' && payload.points.length) {
    const bounds = [];
    payload.points.forEach((pt) => {
      const marker = L.marker([pt.lat, pt.lon]).addTo(map);
      const htmlStr = formatProps(pt.props);
      if (htmlStr) marker.bindPopup(htmlStr);
      bounds.push([pt.lat, pt.lon]);
    });
    if (bounds.length === 1) map.setView(bounds[0], 13);
    else map.fitBounds(bounds, { padding: [24, 24] });
  } else if (payload.type === 'geojson') {
    const layer = L.geoJSON(payload.geojson, {
      onEachFeature: (f, l) => { const h = formatProps(f.properties); if (h) l.bindPopup(h); }
    }).addTo(map);
    if (layer.getBounds().isValid()) map.fitBounds(layer.getBounds(), { padding: [24, 24] });
  }
});
</script>"""
        if has_map
        else ""
    )

    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{page_title} · {site_title}</title>
  <link rel="stylesheet" href="{css_url}">
  {model_script}
  {map_assets}
  {extra_head}
</head>
<body>
  <header class="site-header">
    <div class="container header-inner">
      <a class="site-brand" href="{site_url('')}">{site_title}</a>
      <nav class="site-nav">
        <a href="{site_url('')}">Notes</a>
        <a href="{site_url('map.html')}">Map</a>
        <a href="{site_url('tags.html')}">Tags</a>
      </nav><div class="search-wrap">
        <input id="garden-search" type="search" placeholder="Search notes..." aria-label="Search notes">
        <div id="search-results" class="search-results" hidden></div>
      </div>
    </div>
  </header>
  <main class="container">
    {body_html}
  </main>
  <footer class="site-footer container">
    <span>{author}</span>
    <span><a href="{site_url('map.html')}">Explore Similarity Map</a></span>
  </footer>
  {map_init}
  <script>
  (() => {{
    const input = document.getElementById('garden-search');
    const box = document.getElementById('search-results');
    let docs = null;
    input.addEventListener('input', async () => {{
      const q = input.value.trim().toLowerCase();
      if (!q) {{ box.hidden = true; box.innerHTML = ''; return; }}
      if (!docs) {{
        const res = await fetch('{search_json_url}');
        docs = await res.json();
      }}
      const hits = docs.filter(d =>
        d.title.toLowerCase().includes(q) ||
        d.text.toLowerCase().includes(q) ||
        d.tags.some(t => t.toLowerCase().includes(q))
      ).slice(0, 8);
      box.innerHTML = hits.length
        ? hits.map(h => `<a href="${{h.url}}">${{h.title}}</a>`).join('')
        : '<span class="no-hits">No matching notes</span>';
      box.hidden = false;
    }});
    document.addEventListener('click', (e) => {{
      if (!e.target.closest('.search-wrap')) box.hidden = true;
    }});
  }})();
  </script>
</body>
</html>"""


def build() -> None:
    if OUT_DIR.exists():
        shutil.rmtree(OUT_DIR)
    OUT_DIR.mkdir(parents=True)
    (OUT_DIR / "assets").mkdir()
    shutil.copy2(GARDEN_DIR / "style.css", OUT_DIR / "assets" / "style.css")

    config = {}
    cfg_path = ROOT / "config.yml"
    if cfg_path.exists():
        config = yaml.safe_load(cfg_path.read_text("utf-8")) or {}

    media_index = collect_media()

    # Pass 1: Collect all markdown notes
    notes: list[dict] = []
    note_lookup: dict[str, dict] = {}
    home_note: dict | None = None

    md_files = sorted(CONTENT_DIR.rglob("*.md")) if CONTENT_DIR.exists() else []
    for p in md_files:
        raw = p.read_text("utf-8")
        meta, body = parse_frontmatter(raw)
        rel = p.relative_to(CONTENT_DIR)
        is_home = rel.as_posix().lower() == "index.md"

        title = infer_title(meta, body, p)
        if is_home:
            slug = "index"
            out_rel = Path("index.html")
        else:
            parts = [slugify(part) for part in rel.with_suffix("").parts]
            slug = "/".join(parts)
            out_rel = Path(*parts).with_suffix(".html")

        note = {
            "path": p,
            "rel_no_ext": rel.with_suffix("").as_posix().lower(),
            "stem": p.stem.lower(),
            "slug": slug,
            "out_rel": out_rel,
            "url": site_url("" if is_home else out_rel.as_posix()),
            "title": title,
            "stage": str(meta.get("stage", "")).strip().lower(),
            "date": str(meta.get("date", "")).strip(),
            "tags": normalize_tags(meta.get("tags")),
            "body": body,
            "is_home": is_home,
            "backlinks": [],
        }

        if is_home:
            home_note = note
        else:
            notes.append(note)

        for key in {
            note["rel_no_ext"],
            note["stem"],
            slug,
            title.lower(),
            slugify(title),
        }:
            note_lookup.setdefault(key, note)

    # Pass 2: Render notes and record manual + serendipity edges
    edges: list[dict] = []
    all_notes = ([home_note] if home_note else []) + notes
    note_by_slug = {n["slug"]: n for n in all_notes}

    for note in all_notes:
        html_body, manual_slugs, serendipity_links, flags = render_note_body(
            note["body"], note_lookup, media_index
        )
        note["html_body"] = html_body
        note["flags"] = flags

        for target_slug in manual_slugs:
            if target_slug != note["slug"] and target_slug in note_by_slug:
                target_note = note_by_slug[target_slug]
                if not any(b["slug"] == note["slug"] for b in target_note["backlinks"]):
                    target_note["backlinks"].append(
                        {"title": note["title"], "url": note["url"], "slug": note["slug"]}
                    )
                edges.append({"source": note["slug"], "target": target_slug, "type": "manual"})

        for link in serendipity_links:
            if link["slug"] != note["slug"] and link["slug"] in note_by_slug:
                edges.append({"source": note["slug"], "target": link["slug"], "type": link["type"]})

    # Write individual note pages
    stage_badges = {"seedling": "🌱 Seedling", "budding": "🌿 Budding", "evergreen": "🌲 Evergreen"}

    for note in notes:
        meta_bits = []
        if note["stage"] in stage_badges:
            meta_bits.append(f'<span class="badge stage-{note["stage"]}">{stage_badges[note["stage"]]}</span>')
        if note["date"]:
            meta_bits.append(f'<span class="note-date">{html.escape(note["date"])}</span>')
        for t in note["tags"]:
            meta_bits.append(f'<a class="tag" href="{site_url("tags.html")}#{slugify(t)}">#{html.escape(t)}</a>')

        meta_html = f'<div class="note-meta">{" ".join(meta_bits)}</div>' if meta_bits else ""
        backlinks_html = ""
        if note["backlinks"]:
            items = "".join(
                f'<li><a href="{html.escape(b["url"])}">{html.escape(b["title"])}</a></li>'
                for b in note["backlinks"]
            )
            backlinks_html = f'<section class="backlinks"><h2>Linked from</h2><ul>{items}</ul></section>'

        article = f'<article class="note-article">{meta_html}{note["html_body"]}{backlinks_html}</article>'
        out_file = OUT_DIR / note["out_rel"]
        out_file.parent.mkdir(parents=True, exist_ok=True)
        out_file.write_text(
            page_shell(note["title"], article, config, note["flags"]["has_model"], note["flags"]["has_map"]),
            encoding="utf-8",
        )

    # Write Home page (index.html)
    note_cards = []
    for n in sorted(notes, key=lambda x: (x["date"], x["title"]), reverse=True):
        stage_pill = f'<span class="badge">{stage_badges[n["stage"]]}</span>' if n["stage"] in stage_badges else ""
        tags_str = " ".join(f'<span class="tag-mini">#{html.escape(t)}</span>' for t in n["tags"])
        note_cards.append(
            f'<li class="note-card">'
            f'<a href="{html.escape(n["url"])}"><strong>{html.escape(n["title"])}</strong></a>'
            f'<div class="card-meta">{stage_pill} {html.escape(n["date"])} {tags_str}</div>'
            f"</li>"
        )
    notes_list_html = (
        f'<section class="garden-index"><h2>Notes in this Garden ({len(notes)})</h2>'
        f'<ul class="note-grid">{"".join(note_cards)}</ul></section>'
        if notes
        else "<p>Add Markdown files to the <code>content/</code> folder to grow your garden.</p>"
    )

    if home_note:
        show_list = config.get("show_recent_on_home", True)
        home_body = f'<article class="note-article">{home_note["html_body"]}</article>' + (notes_list_html if show_list else "")
        home_flags = home_note["flags"]
        home_title = home_note["title"]
    else:
        desc = html.escape(str(config.get("description", "")))
        home_body = f'<section class="hero"><h1>{html.escape(str(config.get("title", "Digital Garden")))}</h1><p>{desc}</p></section>{notes_list_html}'
        home_flags = {"has_model": False, "has_map": False}
        home_title = "Home"

    (OUT_DIR / "index.html").write_text(
        page_shell(home_title, home_body, config, home_flags["has_model"], home_flags["has_map"]),
        encoding="utf-8",
    )

    # Write Tags page
    by_tag: dict[str, list[dict]] = {}
    for n in notes:
        for t in n["tags"]:
            by_tag.setdefault(t, []).append(n)
    tag_sections = []
    for t in sorted(by_tag, key=str.lower):
        links = "".join(f'<li><a href="{html.escape(n["url"])}">{html.escape(n["title"])}</a></li>' for n in by_tag[t])
        tag_sections.append(f'<section id="{slugify(t)}"><h2>#{html.escape(t)}</h2><ul>{links}</ul></section>')
    tags_body = "<h1>Tags</h1>" + ("".join(tag_sections) if tag_sections else "<p>No tags added yet.</p>")
    (OUT_DIR / "tags.html").write_text(page_shell("Tags", tags_body, config), encoding="utf-8")

    # Write search.json
    search_docs = [
        {
            "title": n["title"],
            "url": n["url"],
            "tags": n["tags"],
            "text": re.sub(r"<[^>]+>", " ", n["html_body"])[:800],
        }
        for n in all_notes
    ]
    (OUT_DIR / "search.json").write_text(json.dumps(search_docs), encoding="utf-8")

    # Write graph.json & graph.html
    graph_data = {
        "nodes": [{"id": n["slug"], "label": n["title"], "url": n["url"]} for n in all_notes],
        "links": edges,
    }
    (OUT_DIR / "graph.json").write_text(json.dumps(graph_data), encoding="utf-8")

    graph_body = f"""
    <h1>Garden Graph</h1>
    <div class="graph-controls">
      <label class="graph-toggle">
        <input type="checkbox" id="toggle-serendipity" checked>
        Show Auto-Serendipity links
      </label>
      <div class="graph-legend">
        <span><i class="swatch swatch-manual"></i> Manual</span>
        <span><i class="swatch swatch-similar"></i> Similar</span>
        <span><i class="swatch swatch-dissimilar"></i> Dissimilar</span>
      </div>
    </div>
    <canvas id="graph-canvas" width="880" height="520" class="graph-canvas"></canvas>
    <script>
    fetch('{site_url("graph.json")}').then(r => r.json()).then(data => {{
      const canvas = document.getElementById('graph-canvas');
      const toggle = document.getElementById('toggle-serendipity');
      const ctx = canvas.getContext('2d');
      const W = canvas.width, H = canvas.height;
      const nodes = data.nodes.map((n, i) => ({{
        ...n,
        x: W/2 + Math.cos(i) * 140,
        y: H/2 + Math.sin(i) * 140,
        vx: 0, vy: 0
      }}));
      const byId = Object.fromEntries(nodes.map(n => [n.id, n]));
      const allLinks = data.links
        .map(l => ({{ source: byId[l.source], target: byId[l.target], type: l.type || 'manual' }}))
        .filter(l => l.source && l.target);

      const activeLinks = () =>
        toggle.checked ? allLinks : allLinks.filter(l => l.type === 'manual');

      let dragging = null, moved = false;

      function tick() {{
        const links = activeLinks();
        for (let i = 0; i < nodes.length; i++) {{
          for (let j = i + 1; j < nodes.length; j++) {{
            const a = nodes[i], b = nodes[j];
            let dx = a.x - b.x, dy = a.y - b.y;
            let d2 = dx*dx + dy*dy || 1;
            let f = 1800 / d2;
            a.vx += dx * f * 0.05; a.vy += dy * f * 0.05;
            b.vx -= dx * f * 0.05; b.vy -= dy * f * 0.05;
          }}
        }}
        links.forEach(l => {{
          const dx = l.target.x - l.source.x, dy = l.target.y - l.source.y;
          const dist = Math.hypot(dx, dy) || 1;
          if (l.type === 'dissimilar') {{
            // Repel only: push dissimilar notes toward opposite sides, never pull together
            if (dist < 320) {{
              const push = (320 - dist) * 0.015;
              l.source.vx -= (dx / dist) * push;
              l.source.vy -= (dy / dist) * push;
              l.target.vx += (dx / dist) * push;
              l.target.vy += (dy / dist) * push;
            }}
          }} else {{
            // Spring attraction: pull manual & similar notes closer
            const rest = l.type === 'similar' ? 95 : 115;
            const f = (dist - rest) * 0.02;
            l.source.vx += (dx / dist) * f;
            l.source.vy += (dy / dist) * f;
            l.target.vx -= (dx / dist) * f;
            l.target.vy -= (dy / dist) * f;
          }}
        }});
        nodes.forEach(n => {{
          if (n === dragging) return;
          n.vx += (W/2 - n.x) * 0.004;
          n.vy += (H/2 - n.y) * 0.004;
          n.vx *= 0.85; n.vy *= 0.85;
          n.x = Math.max(40, Math.min(W - 40, n.x + n.vx));
          n.y = Math.max(30, Math.min(H - 30, n.y + n.vy));
        }});

        ctx.clearRect(0, 0, W, H);
        links.forEach(l => {{
          ctx.save();
          if (l.type === 'similar') {{
            ctx.strokeStyle = '#0d9488';
            ctx.setLineDash([6, 4]);
            ctx.lineWidth = 1.4;
          }} else if (l.type === 'dissimilar') {{
            ctx.strokeStyle = '#d97706';
            ctx.setLineDash([2, 4]);
            ctx.lineWidth = 1.4;
          }} else {{
            ctx.strokeStyle = '#94a3b8';
            ctx.setLineDash([]);
            ctx.lineWidth = 1.3;
          }}
          ctx.beginPath(); ctx.moveTo(l.source.x, l.source.y); ctx.lineTo(l.target.x, l.target.y); ctx.stroke();
          ctx.restore();
        }});

        ctx.font = '12px system-ui, sans-serif';
        nodes.forEach(n => {{
          ctx.fillStyle = '#2f6f4e';
          ctx.beginPath(); ctx.arc(n.x, n.y, 7, 0, Math.PI * 2); ctx.fill();
          ctx.fillStyle = getComputedStyle(document.body).color;
          ctx.fillText(n.label, n.x + 10, n.y + 4);
        }});
        requestAnimationFrame(tick);
      }}

      const pos = (e) => {{
        const r = canvas.getBoundingClientRect();
        return [(e.clientX - r.left) * (W / r.width), (e.clientY - r.top) * (H / r.height)];
      }};
      canvas.addEventListener('mousedown', (e) => {{
        const [x, y] = pos(e);
        dragging = nodes.find(n => Math.hypot(n.x - x, n.y - y) < 14) || null;
        moved = false;
      }});
      canvas.addEventListener('mousemove', (e) => {{
        if (!dragging) return;
        const [x, y] = pos(e);
        dragging.x = x; dragging.y = y; moved = true;
      }});
      canvas.addEventListener('mouseup', () => {{
        if (dragging && !moved) window.location.href = dragging.url;
        dragging = null;
      }});
      tick();
    }});
    </script>
    """
    (OUT_DIR / "graph.html").write_text(page_shell("Graph", graph_body, config), encoding="utf-8")

    # Write UMAP Galaxy (map.json & map.html) from .garden/semantic_map.json
    galaxy_path = GARDEN_DIR / "semantic_map.json"
    if galaxy_path.exists():
        galaxy_data = json.loads(galaxy_path.read_text("utf-8"))
        pts_by_rel = {
            pt["rel_no_ext"].lower(): pt
            for pt in galaxy_data.get("points", [])
        }
        map_nodes = []
        for n in notes:
            pt = pts_by_rel.get(n["rel_no_ext"])
            if not pt:
                continue
            map_nodes.append({
                "id": n["slug"],
                "title": n["title"],
                "url": n["url"],
                "tags": n["tags"],
                "date": n["date"],
                "author": pt.get("author", ""),
                "posted_date": pt.get("posted_date", ""),
                "x": pt["x"],
                "y": pt["y"],
                "cluster_id": pt.get("cluster_id", 0),
                "cluster_label": pt.get("cluster_label", ""),
                "color": pt.get("color", "#6b5b95"),
                "snippet": pt.get("snippet", ""),
            })

        map_payload = {
            "clusters": galaxy_data.get("clusters", []),
            "nodes": map_nodes,
        }
        (OUT_DIR / "map.json").write_text(json.dumps(map_payload), encoding="utf-8")

        map_body = f"""
        <h1>Bookmark Galaxy</h1>
        <p style="margin-bottom:0.75rem;color:#64748b;font-size:0.95rem;">
          UMAP semantic projection of your notes. Drag to pan, scroll to zoom, hover to inspect, click any point to open in a new window.
        </p>
        <div class="graph-controls" style="display:flex;gap:0.75rem;align-items:center;flex-wrap:wrap;margin-bottom:0.75rem;">
          <input id="galaxy-filter" type="search" placeholder="Filter by title, author, or #tag..." style="padding:0.4rem 0.65rem;min-width:250px;border:1px solid #cbd5e1;border-radius:6px;">
          <button id="galaxy-reset" type="button" style="padding:0.4rem 0.75rem;cursor:pointer;border:1px solid #cbd5e1;border-radius:6px;background:#fff;">Reset View</button>
          <span id="galaxy-count" style="font-size:0.85rem;color:#64748b;"></span>
        </div>
        <div style="position:relative;">
          <canvas id="galaxy-canvas" width="960" height="640" style="width:100%;height:auto;border:1px solid #e2e8f0;border-radius:10px;background:#ffffff;cursor:grab;display:block;"></canvas>
          <div id="galaxy-tooltip" hidden style="position:absolute;pointer-events:none;max-width:300px;background:#fff;border:1px solid #e2e8f0;border-radius:10px;padding:0.7rem 0.85rem;box-shadow:0 10px 28px rgba(15,23,42,0.14);font-size:0.86rem;line-height:1.35;z-index:10;"></div>
        </div>
        <script>
        fetch('{site_url("map.json")}').then(r => r.json()).then(data => {{
          const canvas = document.getElementById('galaxy-canvas');
          const tooltip = document.getElementById('galaxy-tooltip');
          const filterInput = document.getElementById('galaxy-filter');
          const resetBtn = document.getElementById('galaxy-reset');
          const countEl = document.getElementById('galaxy-count');
          const ctx = canvas.getContext('2d');

          const W = canvas.width, H = canvas.height;
          const nodes = data.nodes || [];
          const clusters = data.clusters || [];

          let scale = 1, panX = 0, panY = 0;
          let dragging = false, moved = false, lastX = 0, lastY = 0;
          let hovered = null;
          let query = '';

          countEl.textContent = `${{nodes.length}} notes · ${{clusters.length}} regions`;

          const worldToScreen = (nx, ny) => [
            (nx * W) * scale + panX,
            (ny * H) * scale + panY,
          ];

          const matchesFilter = (n) => {{
            if (!query) return true;
            const q = query.replace(/^#/, '');
            return n.title.toLowerCase().includes(q) ||
              n.author.toLowerCase().includes(q) ||
              n.cluster_label.toLowerCase().includes(q) ||
              n.tags.some(t => t.toLowerCase().includes(q)) ||
              n.snippet.toLowerCase().includes(q);
          }};

          function draw() {{
            ctx.clearRect(0, 0, W, H);

            // 1. Soft cluster halos behind points for archipelago depth
            clusters.forEach(c => {{
              const [cx, cy] = worldToScreen(c.x, c.y);
              const r = Math.min(W, H) * 0.14 * scale;
              const grad = ctx.createRadialGradient(cx, cy, 0, cx, cy, r);
              grad.addColorStop(0, c.color + '14');
              grad.addColorStop(1, c.color + '00');
              ctx.fillStyle = grad;
              ctx.beginPath();
              ctx.arc(cx, cy, r, 0, Math.PI * 2);
              ctx.fill();
            }});

            // 2. Plot galaxy points
            const rBase = Math.max(3.2, Math.min(7, 3.2 + Math.log2(Math.max(1, scale)) * 1.1));
            const ordered = [...nodes].sort((a, b) => {{
              if (a === hovered) return 1;
              if (b === hovered) return -1;
              return (matchesFilter(a) ? 1 : 0) - (matchesFilter(b) ? 1 : 0);
            }});

            ordered.forEach(n => {{
              const [sx, sy] = worldToScreen(n.x, n.y);
              if (sx < -20 || sx > W + 20 || sy < -20 || sy > H + 20) return;

              const hit = matchesFilter(n);
              const isHover = n === hovered;

              ctx.beginPath();
              ctx.arc(sx, sy, isHover ? rBase + 3.5 : rBase, 0, Math.PI * 2);
              if (isHover) {{
                ctx.fillStyle = n.color;
                ctx.fill();
                ctx.lineWidth = 2.5;
                ctx.strokeStyle = '#111827';
                ctx.stroke();
              }} else {{
                ctx.globalAlpha = hit ? (query ? 0.95 : 0.78) : 0.12;
                ctx.fillStyle = n.color;
                ctx.fill();
                ctx.globalAlpha = 1;
              }}
            }});

            // 3. Individual note labels emerge progressively when zoomed in
            if (scale >= 1.6 || (query && nodes.filter(matchesFilter).length <= 20)) {{
              ctx.font = '11px system-ui, -apple-system, sans-serif';
              const placed = [];
              ordered.forEach(n => {{
                if (!matchesFilter(n) || n === hovered) return;
                const [sx, sy] = worldToScreen(n.x, n.y);
                if (sx < 0 || sx > W || sy < 0 || sy > H) return;
                const label = n.title.length > 26 ? n.title.slice(0, 25) + '…' : n.title;
                const tw = ctx.measureText(label).width;
                const box = {{ x1: sx + rBase + 3, y1: sy - 8, x2: sx + rBase + 7 + tw, y2: sy + 6 }};
                if (!placed.some(b => !(box.x2 < b.x1 || box.x1 > b.x2 || box.y2 < b.y1 || box.y1 > b.y2))) {{
                  placed.push(box);
                  ctx.lineWidth = 3;
                  ctx.strokeStyle = 'rgba(255,255,255,0.9)';
                  ctx.strokeText(label, sx + rBase + 4, sy + 3);
                  ctx.fillStyle = '#334155';
                  ctx.fillText(label, sx + rBase + 4, sy + 3);
                }}
              }});
            }}

            // 4. Floating cluster / region labels (Open Syllabus Galaxy style)
            const clusterAlpha = Math.max(0.25, Math.min(0.95, 1.15 - (scale - 1) * 0.25));
            ctx.font = '600 12px system-ui, -apple-system, sans-serif';
            ctx.textAlign = 'center';
            clusters.forEach(c => {{
              const [cx, cy] = worldToScreen(c.x, c.y);
              if (cx < -60 || cx > W + 60 || cy < -30 || cy > H + 30) return;
              ctx.save();
              ctx.globalAlpha = clusterAlpha;
              ctx.lineWidth = 4;
              ctx.strokeStyle = 'rgba(255,255,255,0.92)';
              ctx.strokeText(c.label, cx, cy - 10);
              ctx.fillStyle = '#1e293b';
              ctx.fillText(c.label, cx, cy - 10);
              ctx.restore();
            }});
            ctx.textAlign = 'left';
          }}

          const getCanvasPos = (e) => {{
            const rect = canvas.getBoundingClientRect();
            return [
              (e.clientX - rect.left) * (W / rect.width),
              (e.clientY - rect.top) * (H / rect.height),
              e.clientX - rect.left,
              e.clientY - rect.top,
            ];
          }};

          const findHit = (mx, my) => {{
            let best = null, bestD = 12;
            for (const n of nodes) {{
              if (query && !matchesFilter(n)) continue;
              const [sx, sy] = worldToScreen(n.x, n.y);
              const d = Math.hypot(sx - mx, sy - my);
              if (d < bestD) {{ bestD = d; best = n; }}
            }}
            return best;
          }};

          canvas.addEventListener('mousedown', (e) => {{
            const [mx, my] = getCanvasPos(e);
            dragging = true;
            moved = false;
            lastX = mx; lastY = my;
            canvas.style.cursor = 'grabbing';
          }});

          window.addEventListener('mousemove', (e) => {{
            const [mx, my, cssX, cssY] = getCanvasPos(e);
            if (dragging) {{
              const dx = mx - lastX, dy = my - lastY;
              if (Math.abs(dx) > 2 || Math.abs(dy) > 2) moved = true;
              panX += dx; panY += dy;
              lastX = mx; lastY = my;
              tooltip.hidden = true;
              draw();
              return;
            }}
            if (e.target !== canvas) {{ tooltip.hidden = true; return; }}
            const hit = findHit(mx, my);
            if (hit !== hovered) {{
              hovered = hit;
              draw();
            }}
            if (hit) {{
              canvas.style.cursor = 'pointer';
              const esc = (s) => String(s).replace(/[&<>"']/g, c => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[c]));
              const badge = `<span style="display:inline-block;background:${{hit.color}};color:#fff;font-size:0.75rem;font-weight:600;padding:2px 8px;border-radius:6px;margin-bottom:5px;">${{esc(hit.cluster_label)}}</span>`;
              const metaLine = [hit.author, hit.posted_date].filter(Boolean).map(esc).join(' · ');
              tooltip.innerHTML = `${{badge}}<div style="font-weight:700;font-size:0.95rem;color:#0f172a;">${{esc(hit.title)}}</div>${{metaLine ? `<div style="color:#475569;margin-top:2px;">${{metaLine}}</div>` : ''}}`;
              tooltip.style.left = Math.min(canvas.clientWidth - 260, cssX + 16) + 'px';
              tooltip.style.top = Math.max(8, cssY - 14) + 'px';
              tooltip.hidden = false;
            }} else {{
              canvas.style.cursor = 'grab';
              tooltip.hidden = true;
            }}
          }});

          window.addEventListener('mouseup', (e) => {{
            if (!dragging) return;
            dragging = false;
            canvas.style.cursor = hovered ? 'pointer' : 'grab';
            if (!moved && e.target === canvas) {{
              const [mx, my] = getCanvasPos(e);
              const hit = findHit(mx, my);
              if (hit) window.open(hit.url, '_blank', 'noopener,noreferrer');
            }}
          }});

          canvas.addEventListener('wheel', (e) => {{
            e.preventDefault();
            const [mx, my] = getCanvasPos(e);
            const factor = e.deltaY < 0 ? 1.15 : 0.87;
            const nextScale = Math.max(0.6, Math.min(12, scale * factor));
            const ratio = nextScale / scale;
            panX = mx - (mx - panX) * ratio;
            panY = my - (my - panY) * ratio;
            scale = nextScale;
            draw();
          }}, {{ passive: false }});

          filterInput.addEventListener('input', () => {{
            query = filterInput.value.trim().toLowerCase();
            const nHits = nodes.filter(matchesFilter).length;
            countEl.textContent = query ? `${{nHits}} / ${{nodes.length}} matching` : `${{nodes.length}} notes · ${{clusters.length}} regions`;
            draw();
          }});

          resetBtn.addEventListener('click', () => {{
            scale = 1; panX = 0; panY = 0;
            draw();
          }});

          draw();
        }});
        </script>
        """
        (OUT_DIR / "map.html").write_text(page_shell("Galaxy", map_body, config), encoding="utf-8")


if __name__ == "__main__":
    build()