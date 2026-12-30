# ShotReview Kit

**Review the actual shots, not just the promised trailer.** A small offline shot-review
tool for game developers, animators, and creative agents such as Codex/Astra.
Turn a local JSON shot plan into an annotated, print-friendly contact sheet
(IN / MID / NEAR OUT), editable cut-list CSV, and a receipt with source-file
hashes. Compare receipts to catch stale captures after a game or video changes.

![Contact sheet from the original synthetic demo](preview.png)

## What it does

- Checks each planned shot's local source path, ID, classification, and time
  range; probes actual video dimensions, nominal average FPS, duration and
  presence of audio with FFprobe.
- Extracts three real video-frame samples per shot using FFmpeg; generates a
  responsive static HTML review, with camera and sound-design notes.
- Labels **declared** recorded gameplay, concept, animation, title card, or
  other footage separately. Recorded gameplay entries must name a build.
- Stores SHA-256 for each source, checks it again before finalizing the review,
  and highlights source replacements, trims, labels, notes, and order changes
  when comparing review receipts.
- Does not render an edited trailer, synthesize audio, or prove the declared
  origin of footage. No account, AI subscription, API key or upload.

## Run

Python 3.10+ and FFmpeg/FFprobe (with PNG output support) on your PATH.
The optional demo generator also uses the libx264 encoder. No Python packages
need installing.

```sh
git clone https://github.com/itsdways/shot-review-kit.git
cd shot-review-kit

# Generate two small, entirely synthetic original videos.
python3 examples/make_demo.py

# Check the editable JSON and local paths; duration checks happen during review.
python3 shot_review.py validate examples/shotlist.json

# Create a new review output directory and open its index.html in your browser.
python3 shot_review.py review examples/shotlist.json --out review
```

Use your file manager to open `review/index.html`. Because the output is
static it works offline without a dev server. Existing output directories are
not overwritten. The receipt and cut-list links sit below the title.

To iterate, edit the shot plan (or replace a local clip), then create a fresh
review and compare it:

```sh
python3 shot_review.py review examples/shotlist.json --out review-next
python3 shot_review.py compare review/receipt.json review-next/receipt.json
```

Exit codes: 0 = success or no reported changes; 1 = changes found by compare;
2 = validation, processing or read error. A changed hash doesn't say whether
pixels changed or quality improved; even metadata-only edits can change it.

## Agent workflow

Give Astra, another coding agent, or a human editor the same shot plan and
actual captured files. Example prompt:

> Turn my local gameplay captures into a 20-second shot plan. Label actual
> captures and planned/concept visuals separately; include the build label
> for each gameplay clip, source cut times, camera intention and audio notes.
> Run ShotReview Kit and show me the actual contact sheet. When you recapture
> a shot, compare the new receipt with the approved one.

The tool is model-agnostic. It does not call Astra or need access to the model.

### Example shot entries

```json
{
  "version": 1,
  "title": "First look — review",
  "shots": [
    {
      "id": "shore-walk",
      "title": "Reach the overlook",
      "source": "media/capture.mp4",
      "kind": "recorded-gameplay",
      "build": "local-review-03",
      "in_ms": 1200,
      "out_ms": 5800,
      "camera": "Eye-level reveal, stable horizon",
      "audio_note": "Listen for footsteps before the view opens",
      "transition": "Hard cut"
    }
  ]
}
```

Media paths are relative to the manifest's directory; absolute paths, parent
traversal, URLs, missing files, and escapes via symlinks are rejected. Supported
extensions are MP4, MOV, M4V, WebM and MKV. `id` values are unique, using
letters, digits, underscore, and dash. `kind` is one of
`recorded-gameplay`, `concept`, `animation`, `title-card`, `other`.
Milliseconds are nonnegative integers, with an exclusive nominal out point
and a 100 ms minimum duration. Camera, transition and audio notes are
optional planning text. The manifest is versioned; unknown fields fail
instead of silently disappearing.

### Scope and limitations

- Requested sample times use the nominal average frame rate near the out point.
  FFmpeg seeks to a decodable presentation frame; these are not guaranteed
  frame-accurate timecodes for variable-frame-rate clips, edit lists, or
  unusual timestamps. Review the original playback for final approval.
- The planned sum assumes hard cuts. Transition and sound cues are notes,
  not a timeline mixer or export to a professional NLE.
- No full source videos are embedded in the HTML; the sampled thumbnails are embedded and also saved separately. They contain visual
  excerpts: review them before sharing the report, since they can disclose
  private footage. Receipts include relative source names and user-supplied
  labels. Generated reports are local; they are not signed, and provenance
  statements remain declarations.
- Process only trusted local media and manifests. FFmpeg parses video
  containers; this is not a media sandbox or license auditor. Maximum 150
  shots, 10 GiB per source and 512 KiB manifest; use small review batches
  when many frames would take time. Unknown duration, undecodable frames, or
  changed source data fail the review.
- Tested locally with Python 3.14 and FFmpeg 8.0 on macOS; other operating
  systems have not been verified.

## Why this instead of another video editor?

OpenAI's [Strata](https://developers.openai.com/showcase/strata) showcases a
cinematic journey made in stages. [Afterlight](https://developers.openai.com/blog/building-afterlight-with-astra)
demonstrates iteration on actual interactive graphics. [The Little Door](https://developers.openai.com/showcase/the-little-door)
shows the value of reviewing each cut's motion and timing. ShotReview Kit
applies that principle as an independent, local checkpoint for source footage.

Existing projects such as [vidai](https://github.com/sageships/vidai) and
[video-assembly-kit](https://github.com/edusouzamarques/video-assembly-kit)
already address declarative editing/rendering. [edit-as-data](https://github.com/thejunglefruit/edit-as-data)
also exports professional editing formats. This project concentrates on
reviewing real sampled frames, distinguishing declared media types, and
detecting changed captured files between review passes; it complements those
editors rather than replacing them. The comparison is not a claim that no
other tool has these features.

## Tests

```sh
python3 -m unittest discover -s tests -v
```

The tests generate a real FFmpeg fixture and check positive outputs, unsafe or
missing fields, out-of-range trims, HTML escaping, spreadsheet-safe CSV,
existing output protection and drift detection. Tests require FFmpeg and
FFprobe; if unavailable they explicitly skip.

MIT licensed. The included sample generator is original and downloads no
materials. All sample media is synthetic, not footage from a real game.
