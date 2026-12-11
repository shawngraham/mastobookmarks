#!/usr/bin/env python3
"""Local Serendipity Engine: embeds notes and injects similar/dissimilar links."""

import argparse
import re
from collections import Counter
from pathlib import Path

import numpy as np
import yaml
from sentence_transformers import SentenceTransformer

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONTENT = ROOT / "content"

START_MARKER = "<!-- AUTO-SERENDIPITY:START -->"
END_MARKER = "<!-- AUTO-SERENDIPITY:END -->"
BLOCK_RE = re.compile(
    rf"\n*{re.escape(START_MARKER)}[\s\S]*?{re.escape(END_MARKER)}\s*",
    re.MULTILINE,
)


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
    prose = re.sub(r"[#*_`>~-]", " ", prose)
    prose = re.sub(r"\s+", " ", prose).strip()

    embed_input = f"{title}. {' '.join(str(t) for t in tags)}. {prose}".strip()

    return {
        "path": path,
        "rel_no_ext": path.relative_to(content_dir).with_suffix("").as_posix(),
        "title": str(title),
        "clean_raw": clean_raw,
        "embed_input": embed_input,
    }


def format_wikilink(target_note: dict, title_counts: Counter) -> str:
    title = target_note["title"]
    if title_counts[title.lower()] == 1:
        return f"[[{title}]]"
    return f"[[{target_note['rel_no_ext']}|{title}]]"


def build_serendipity_block(
    sim_matches: list[tuple[dict, float]],
    dissim_matches: list[tuple[dict, float]],
    title_counts: Counter,
) -> str:
    if not sim_matches and not dissim_matches:
        return ""

    lines = [START_MARKER, "## Auto-Serendipity", ""]
    if sim_matches:
        lines.append("### Most Similar")
        for note, score in sim_matches:
            link = format_wikilink(note, title_counts)
            lines.append(f"- {link} *(similarity: {score:.2f})* <!-- serendipity:similar -->")
        lines.append("")

    if dissim_matches:
        lines.append("### Most Dissimilar")
        for note, score in dissim_matches:
            link = format_wikilink(note, title_counts)
            lines.append(f"- {link} *(similarity: {score:.2f})* <!-- serendipity:dissimilar -->")
        lines.append("")

    lines.append(END_MARKER)
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Inject semantic serendipity links into garden notes.")
    parser.add_argument("--content-dir", type=Path, default=DEFAULT_CONTENT, help="Path to content/ folder")
    parser.add_argument("--model", default="all-MiniLM-L6-v2", help="Local SentenceTransformer model")
    parser.add_argument("--sim-threshold", type=float, default=0.40, help="Minimum cosine similarity for similar links")
    parser.add_argument("--dissim-threshold", type=float, default=0.15, help="Maximum cosine similarity for dissimilar links")
    parser.add_argument("--top-k", type=int, default=3, help="Max similar links per note")
    parser.add_argument("--bottom-k", type=int, default=2, help="Max dissimilar links per note")
    parser.add_argument("--include-index", action="store_true", help="Also inject links into index.md")
    parser.add_argument("--dry-run", action="store_true", help="Preview matches without editing files")
    parser.add_argument("--clean", action="store_true", help="Remove all Auto-Serendipity sections and exit")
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
        if rel == "index.md" and not args.include_index:
            continue
        notes.append(parse_note(p, args.content_dir))

    if len(notes) < 2:
        print("Need at least 2 notes in content/ to compute similarity.")
        return

    print(f"Loading local embedding model '{args.model}'...")
    model = SentenceTransformer(args.model)
    embeddings = model.encode(
        [n["embed_input"] for n in notes],
        normalize_embeddings=True,
        show_progress_bar=False,
    )
    sim_matrix = np.matmul(embeddings, embeddings.T)

    # Report score distribution so thresholds are easy to tune
    tri_idx = np.triu_indices(len(notes), k=1)
    pair_scores = sim_matrix[tri_idx]
    print(
        f"Pairwise cosine similarity across {len(notes)} notes — "
        f"min: {pair_scores.min():.2f}, median: {np.median(pair_scores):.2f}, max: {pair_scores.max():.2f}"
    )

    title_counts = Counter(n["title"].lower() for n in notes)

    for i, note in enumerate(notes):
        candidates = [(j, float(sim_matrix[i, j])) for j in range(len(notes)) if j != i]

        sim_matches = [
            (notes[j], score)
            for j, score in sorted(candidates, key=lambda x: x[1], reverse=True)
            if score >= args.sim_threshold
        ][: args.top_k]

        used = {notes[j]["rel_no_ext"] for j, _ in [(k, s) for k, s in candidates if notes[k] in [m[0] for m in sim_matches]]}
        dissim_matches = [
            (notes[j], score)
            for j, score in sorted(candidates, key=lambda x: x[1])
            if score <= args.dissim_threshold and notes[j]["rel_no_ext"] not in used
        ][: args.bottom_k]

        block = build_serendipity_block(sim_matches, dissim_matches, title_counts)

        if args.dry_run:
            print(f"\n[{note['title']}]")
            print("  Similar:   ", [(m[0]["title"], round(m[1], 2)) for m in sim_matches])
            print("  Dissimilar:", [(m[0]["title"], round(m[1], 2)) for m in dissim_matches])
            continue

        new_content = f"{note['clean_raw']}\n\n{block}\n" if block else f"{note['clean_raw']}\n"
        note["path"].write_text(new_content, encoding="utf-8")
        print(f"Updated {note['rel_no_ext']}.md (+{len(sim_matches)} similar, +{len(dissim_matches)} dissimilar)")


if __name__ == "__main__":
    main()