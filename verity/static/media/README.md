# VERITY Media Slots

Drop your own photos and videos into this folder (`verity/static/media/`), then update `manifest.json` — the UI picks them up automatically without rebuilding anything.

Supported formats:
- **Photos**: `.jpg`, `.jpeg`, `.png`, `.webp` (`"type": "image"`)
- **Videos**: `.mp4`, `.webm` (`"type": "video"`, optional `"poster": "/ui/media/..."`) — auto-plays muted in a seamless loop with `playsinline`.

| Slot ID | Placement | Recommended Aspect |
|---|---|---|
| `hero` | Full-bleed dark hero background on Home (rail overlays it) | 16:9 or 21:9 |
| `feature_wide` | Wide editorial showcase frame on Home | 16:9 |
| `carousel_1` | Demo reel slide 1 (`/find` ranking) | 16:9 |
| `carousel_2` | Demo reel slide 2 (`/inspect` → `/open` slicing) | 16:9 |
| `carousel_3` | Demo reel slide 3 (`/claims` & `/research`) | 16:9 |
| `mission` | Full-bleed atmospheric banner on About | 16:9 |
| `research_banner` | Dark editorial header banner on Research / Firewall | 16:9 |
| `footer` | Full-bleed footer background across views | 21:9 or 16:9 |

Example `manifest.json` entry:
```json
"hero": {
  "label": "SLOT 01 · HERO BACKGROUND",
  "recommended": "16:9 or 21:9 · looping MP4/WebM or high-res JPG/WebP",
  "type": "video",
  "src": "/ui/media/my-hero.mp4",
  "poster": "/ui/media/my-hero-poster.jpg",
  "alt": "VERITY hero"
}
```
