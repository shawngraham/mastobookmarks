---
title: "Field Notes"
stage: budding
date: 2026-12-03
tags: [archaeology, spatial]
---

# Field Notes

Notes link together using `[[wikilinks]]`, like [[3d Object|this one holding a 3d model]].

## Images
Upload an image to `content/` and write:
`![Excavation trench sketch](sketch.png)` or `![[sketch.png|Excavation trench sketch]]`.

Here's [figure 3 from 'Excavation in 2014 at Wade Street, Bristol, by Corcos et al'](https://intarch.ac.uk/journal/issue45/3/):

![[assets/figure3.jpg]]

## 3D Objects
Upload a `.glb` or `.gltf` file to `content/` (under 25 MiB for GitHub browser uploads) and write:
`![Interactive 3D artifact](artifact.glb)` or `![[artifact.glb|Interactive 3D artifact]]`.

## Maps
Upload a `.csv` with decimal-degree `lat` and `lon` columns (or a `.geojson` file) and embed it:

![Sample field sites](sites.csv)

## Nb

You can organize your materials with subfolders inside the `content` folder, and then just use the file name in the code: imagine you have organized like so: `content/project-assets/my-image.png`. Both `![[my-image.png]]` and `![[project-assets/my-image.png]]` will work. But if you have files with the same name (eg, `figure1.png` but for two different projects) you should use the subfolders so it's clear which one you want.

<!-- AUTO-SERENDIPITY:START -->
## Auto-Serendipity

### Most Dissimilar
- [[Stela Visit]] *(similarity: 0.08)* <!-- serendipity:dissimilar -->

<!-- AUTO-SERENDIPITY:END -->
