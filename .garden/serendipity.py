#!/usr/bin/env python3
"""Local Galaxy Engine: projects notes into a 2D UMAP semantic galaxy."""

import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
import umap
import yaml
from sentence_transformers import SentenceTransformer
from sklearn.cluster import AgglomerativeClustering

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONTENT = ROOT / "content"
DEFAULT_OUT = ROOT / ".garden" / "semantic_map.json"

START_MARKER = "<!-- AUTO-SERENDIPITY:START -->"
END_MARKER = "<!-- AUTO-SERENDIPITY:END -->"
BLOCK_RE = re.compile(
    rf"\n*{re.escape(START_MARKER)}[\s\S]*?{re.escape(END_MARKER)}\s*",
    re.MULTILINE,
)

# Muted, Open-Syllabus-inspired cartographic palette
PALETTE = [
    "#6b5b95",  # muted purple
    "#d68c27",  # ochre / amber
    "#2a9d8f",  # teal
    "#4c956c",  # sage green
    "#c8553d",  # terracotta
    "#457b9d",  # steel blue
    "#b56576",  # dusty rose
    "#7f9142",  # olive
    "#5c6bc0",  # indigo
    "#8e4a6d",  # plum
    "#3d8b8b",  # seafoam
    "#b07d48",  # warm bronze
]

STOPWORDS = {
    "the", "and", "for", "that", "this", "with", "from", "have", "are", "was",
    "were", "been", "not", "but", "you", "your", "they", "their", "them", "she",
    "his", "her", "its", "our", "out", "about", "just", "like", "what", "when",
    "where", "which", "who", "how", "why", "all", "any", "can", "will", "more",
    "into", "over", "than", "then", "also", "very", "some", "such", "one", "two",
    "new", "post", "thread", "mastodon", "social", "https", "http", "www", "com",
    "org", "social", "via", "really", "think", "things", "much", "there", "here",
}


def parse_note(path: Path, content_dir: Path) -> dict:
    raw = path.read_text("utf-8")
    clean_raw = BLOCK_RE.sub("\n", raw).rstrip()

    meta = {}
    body = clean_raw
    fm_match = re.match(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", clean_raw, re.DOTALL)
    if fm_match:
        try:
            loaded = yaml.safe_load(fm_match.group(1))
            if isinstance(loaded, dict):
                meta = loaded
        except yaml.YAMLError:
            pass
        body = fm_match.group(2)

    title = meta.get("title")
    if not title:
        h1 = re.search(r"^\s*#\s+(.+)$", body, re.MULTILINE)
        title = h1.group(1).strip() if h1 else path.stem.replace("-", " ").replace("_", " ").title()

    tags = meta.get("tags") or []
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.split(",") if t.strip()]

    # Strip code blocks, embeds, URLs, and markdown syntax so embeddings focus on prose meaning
    prose = re.sub(r"```[\s\S]*?```", " ", body)
    prose = re.sub(r"!\[\[[^\]]+\]\]", " ", prose)
    prose = re.sub(r"!\[[^\]]*\]\([^)]+\)", " ", prose)
    prose = re.sub(r"\[\[([^|\]]+\|)?([^\]]+)\]\]", r"\2", prose)
    prose = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", prose)
    prose = re.sub(r"https?://\S+", " ", prose)
    prose = re.sub(r"[#*_`>~-]", " ", prose)
    prose = re.sub(r"\s+", " ", prose).strip()

    embed_input = f"{title}. {' '.join(str(t) for t in tags)}. {prose}".strip()

    return {
        "rel_no_ext": path.relative_to(content_dir).with_suffix("").as_posix(),
        "title": str(title),
        "author": str(meta.get("author", "")).strip(),
        "posted_date": str(meta.get("posted_date") or meta.get("date") or "").strip(),
        "tags": [str(t).strip() for t in tags if str(t).strip()],
        "snippet": prose[:180],
        "embed_input": embed_input,
    }


def extract_words(text: str) -> list[str]:
    return [
        w for w in re.findall(r"[a-zA-Z]{4,}", text.lower())
        if w not in STOPWORDS
    ]


def label_clusters(notes: list[dict], labels: np.ndarray, coords: np.ndarray) -> list[dict]:
    """Name each spatial island using dominant tags or distinctive c-TF-IDF terms."""
    global_word_counts = Counter()
    cluster_indices = defaultdict(list)

    for i, n in enumerate(notes):
        cluster_indices[int(labels[i])].append(i)
        global_word_counts.update(set(extract_words(n["embed_input"])))

    n_docs = len(notes)
    clusters = []

    for cid, idxs in sorted(cluster_indices.items()):
        tag_counts = Counter()
        word_counts = Counter()
        for i in idxs:
            tag_counts.update(t.lower() for t in notes[i]["tags"])
            word_counts.update(extract_words(notes[i]["embed_input"]))

        # Prefer a hashtag shared by >=2 posts in the cluster, else top distinctive term
        cluster_label = ""
        if tag_counts:
            top_tag, top_count = tag_counts.most_common(1)[0]
            if top_count >= 2 or len(idxs) == 1:
                cluster_label = top_tag.replace("-", " ").title()

        if not cluster_label:
            scored = []
            for w, tf in word_counts.items():
                df = global_word_counts[w]
                idf = np.log(1.0 + n_docs / (1.0 + df))
                scored.append((tf * idf, w))
            scored.sort(reverse=True)
            if scored:
                cluster_label = scored[0][1].title()
            elif tag_counts:
                cluster_label = tag_counts.most_common(1)[0][0].title()
            else:
                cluster_label = f"Cluster {cid + 1}"

        # Median centroid stays anchored on the main body of the island
        pts = coords[idxs]
        cx = float(np.median(pts[:, 0]))
        cy = float(np.median(pts[:, 1]))

        clusters.append({
            "id": cid,
            "label": cluster_label,
            "color": PALETTE[cid % len(PALETTE)],
            "x": round(cx, 5),
            "y": round(cy, 5),
            "size": len(idxs),
        })

    return clusters


def normalize_aspect_preserving(xy: np.ndarray, pad: float = 0.06) -> np.ndarray:
    """Scale 2D UMAP coordinates into [pad, 1-pad] while preserving aspect ratio."""
    mins = xy.min(axis=0)
    maxs = xy.max(axis=0)
    spans = maxs - mins
    max_span = float(max(spans[0], spans[1], 1e-6))
    usable = 1.0 - 2.0 * pad

    normed = (xy - mins) / max_span * usable
    # Center the shorter axis
    x_offset = (usable - (spans[0] / max_span * usable)) / 2.0 + pad
    y_offset = (usable - (spans[1] / max_span * usable)) / 2.0 + pad
    normed[:, 0] += x_offset
    normed[:, 1] += y_offset
    return normed


def project_umap(embeddings: np.ndarray, n_neighbors: int | None = None, min_dist: float = 0.15):
    n_samples = len(embeddings)
    if n_neighbors is None:
        # Scales smoothly from small collections (~10 notes) up to large ones
        n_neighbors = max(2, min(15, round(1.5 * np.sqrt(n_samples)), n_samples - 1))

    # PCA init keeps global orientation stable across weekly updates and handles small N safely
    reducer = umap.UMAP(
        n_components=2,
        n_neighbors=n_neighbors,
        min_dist=min_dist,
        metric="cosine",
        init="pca",
        random_state=42,
    )
    raw_xy = reducer.fit_transform(embeddings)
    coords = normalize_aspect_preserving(raw_xy)

    n_clusters = max(2, min(12, round(np.sqrt(n_samples / 2.0)), n_samples))
    clustering = AgglomerativeClustering(n_clusters=n_clusters)
    labels = clustering.fit_predict(coords)
    return coords, labels


def main() -> None:
    parser = argparse.ArgumentParser(description="Build a 2D UMAP galaxy of garden notes.")
    parser.add_argument("--content-dir", type=Path, default=DEFAULT_CONTENT, help="Path to content/ folder")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="Output JSON path")
    parser.add_argument("--model", default="all-MiniLM-L6-v2", help="Local SentenceTransformer model")
    parser.add_argument("--neighbors", type=int, default=None, help="UMAP n_neighbors (auto if omitted)")
    parser.add_argument("--min-dist", type=float, default=0.15, help="UMAP min_dist (0.05-0.4)")
    parser.add_argument("--clean", action="store_true", help="Remove old Auto-Serendipity sections and exit")
    args = parser.parse_args()

    md_files = sorted(args.content_dir.rglob("*.md"))
    if args.clean:
        for p in md_files:
            raw = p.read_text("utf-8")
            cleaned = BLOCK_RE.sub("\n", raw).rstrip() + "\n"
            if cleaned != raw:
                p.write_text(cleaned, encoding="utf-8")
                print(f"Cleaned: {p.relative_to(args.content_dir)}")
        return

    notes = []
    for p in md_files:
        rel = p.relative_to(args.content_dir).as_posix().lower()
        if rel == "index.md":
            continue
        notes.append(parse_note(p, args.content_dir))

    if len(notes) < 4:
        print("Need at least 4 notes in content/ to project a UMAP galaxy.")
        return

    print(f"Loading local embedding model '{args.model}'...")
    model = SentenceTransformer(args.model)
    embeddings = model.encode(
        [n["embed_input"] for n in notes],
        normalize_embeddings=True,
        show_progress_bar=False,
    )

    coords, labels = project_umap(embeddings, n_neighbors=args.neighbors, min_dist=args.min_dist)
    clusters = label_clusters(notes, labels, coords)
    cluster_by_id = {c["id"]: c for c in clusters}

    payload = {
        "method": "umap",
        "model": args.model,
        "clusters": clusters,
        "points": [
            {
                "rel_no_ext": n["rel_no_ext"],
                "x": round(float(coords[i, 0]), 5),
                "y": round(float(coords[i, 1]), 5),
                "cluster_id": int(labels[i]),
                "cluster_label": cluster_by_id[int(labels[i])]["label"],
                "color": cluster_by_id[int(labels[i])]["color"],
                "author": n["author"],
                "posted_date": n["posted_date"],
                "snippet": n["snippet"],
            }
            for i, n in enumerate(notes)
        ],
    }

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"Saved UMAP galaxy ({len(clusters)} clusters, {len(notes)} notes) -> {args.out}")


if __name__ == "__main__":
    main()