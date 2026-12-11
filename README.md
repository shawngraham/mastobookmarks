# Research Notes Template

## A kind of digital garden

No local software installation required—everything works directly in your browser on GitHub.

A 'garden' metaphor is appropriate because your notes are always _growing_. 

## 1. Create & Turn On Your Site
1. Click **Use this template → Create a new repository**.
2. Open **Settings → Pages**.
3. Under **Build and deployment → Source**, choose **GitHub Actions**.

## 2. Personalize `config.yml`
Click `config.yml` → click the pencil icon → update `title`, `description`, and `author` → **Commit changes**.

## 3. Grow Your Garden in `content/`
Upload or create Markdown (`.md`), image (`.png`, `.jpg`), 3D (`.glb`), and map (`.csv` / `.geojson`) files inside `content/`:

- **Link notes:** `[[Other Note]]` or `[[other-note|Custom text]]`
- **Embed image:** `![Caption](photo.png)` or `![[photo.png|Caption]]`
- **Embed 3D model:** `![Caption](model.glb)` or `![[model.glb|Caption]]` *(keep uploads under 25 MiB, or paste an `https://` link to an external `.glb`)*
- **Embed map:** `![Caption](locations.csv)` or `![[locations.csv|Caption]]` *(CSV must include `lat` and `lon` columns in decimal degrees; blank/`NA` rows are skipped)*

You can indicate, if you wish, what stage your notes are at by using these values: 'seedling', budding', or 'evergreen', in a note's metadata, eg:

```yaml
---
title: "A thought about knowledge graphs"
stage: budding
date: 2026-12-03
tags: [archaeology, spatial]
---
```

## Using local serendipity engine

The repository contains `serendipity.py`. This script is not run when deploying to github. Instead, you have to download the repo and then run it. It will inject the results - clearly marked - into your notes. Similarity/dissimilarity is calculated through the use of word embeddings. The script will download an embedding model for first use. The graph view uses 'dissimilarity' to repulse nodes, and 'similarity' to attract; turn that feature off, and the graph view just relies on the existing wikilinks.

Incidentally, the preview command below will also give you a `_site` folder whose contents can then be deployed where you want (eg netlify, etc).

Download this repo. Then:

### One-time local install
`pip install sentence-transformers pyyaml`

### Preview similarity score distribution & proposed links without changing files
`python .garden/serendipity.py --dry-run`

### Inject Auto-Serendipity sections with custom thresholds
`python .garden/serendipity.py --sim-threshold 0.42 --dissim-threshold 0.12`

### Preview the built site locally (optional)
```pip install markdown
python .garden/build.py && python -m http.server -d _site
```
### Remove all Auto-Serendipity sections if you ever want to reset
`python .garden/serendipity.py --clean`


## updates:
Original: SG, Dec 3 2026.
Serendipity engine: SG, Dec 4, 2026
Demo note cards with observations relating to antiquities trade: SG, Dec 4, 2026

