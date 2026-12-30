#!/usr/bin/env python3
"""Local shot review, not a video editor or proof of the source's authenticity."""
from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import html
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

VERSION = 1
KINDS = ("recorded-gameplay", "concept", "animation", "title-card", "other")
EXTS = (".mp4", ".mov", ".m4v", ".webm", ".mkv")
MAX_SHOTS = 150
MAX_MANIFEST = 512 * 1024
MAX_SOURCE_BYTES = 10 * 1024**3


class ReviewError(Exception):
    pass


def read_json(path: Path, max_bytes=MAX_MANIFEST):
    if path.stat().st_size > max_bytes:
        raise ReviewError(f"JSON exceeds {max_bytes} bytes: {path.name}")
    return json.loads(path.read_text(encoding="utf-8"))


def validate_keys(obj, required, optional, context):
    if not isinstance(obj, dict):
        raise ReviewError(f"{context}: expected object")
    missing = set(required) - obj.keys()
    unknown = obj.keys() - set(required) - set(optional)
    if missing or unknown:
        raise ReviewError(f"{context}: missing={sorted(missing)}, unknown={sorted(unknown)}")


def validate_text(value, context, maxlen=500, allow_empty=False):
    if (not isinstance(value, str) or len(value) > maxlen or
        (not value.strip() and not allow_empty) or "\x00" in value):
        raise ReviewError(f"{context}: expected non-empty text up to {maxlen} characters")
    return value


def validate_manifest(path: Path):
    doc = read_json(path)
    validate_keys(doc, ("version", "title", "shots"), (), "manifest")
    if type(doc["version"]) is not int or doc["version"] != VERSION:
        raise ReviewError("manifest.version must be 1")
    validate_text(doc["title"], "manifest.title", 140)
    if not isinstance(doc["shots"], list) or not 1 <= len(doc["shots"]) <= MAX_SHOTS:
        raise ReviewError(f"manifest.shots must contain 1–{MAX_SHOTS} entries")
    root = path.resolve().parent
    ids = set()
    paths = {}
    for i, shot in enumerate(doc["shots"]):
        ctx = f"shots[{i}]"
        validate_keys(shot, ("id", "title", "source", "kind", "in_ms", "out_ms"),
                      ("build", "camera", "audio_note", "transition"), ctx)
        ident = validate_text(shot["id"], ctx+".id", 64)
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", ident) or ident in ids:
            raise ReviewError(f"{ctx}: invalid or duplicate id")
        ids.add(ident)
        validate_text(shot["title"], ctx+".title", 140)
        if shot["kind"] not in KINDS:
            raise ReviewError(f"{ctx}.kind must be one of {', '.join(KINDS)}")
        for key in ("in_ms", "out_ms"):
            if type(shot[key]) is not int or shot[key] < 0:
                raise ReviewError(f"{ctx}.{key}: expected nonnegative integer milliseconds")
        if shot["out_ms"] - shot["in_ms"] < 100:
            raise ReviewError(f"{ctx}: minimum shot duration is 100 ms")
        for key in ("build", "camera", "audio_note", "transition"):
            if key in shot:
                validate_text(shot[key], ctx+"."+key, allow_empty=True)
        if shot["kind"] == "recorded-gameplay" and not shot.get("build", "").strip():
            raise ReviewError(f"{ctx}: declared recorded-gameplay requires build label")
        source = validate_text(shot["source"], ctx+".source", 300)
        rel = Path(source)
        if rel.is_absolute() or ".." in rel.parts or "\\" in source or ":" in source:
            raise ReviewError(f"{ctx}: source must be a relative local path inside manifest folder")
        full = (root / rel).resolve()
        if not full.is_relative_to(root) or full.suffix.lower() not in EXTS or not full.is_file():
            raise ReviewError(f"{ctx}: missing or unsupported source")
        if full.stat().st_size > MAX_SOURCE_BYTES:
            raise ReviewError(f"{ctx}: source exceeds 10 GiB")
        paths[source] = full
    return doc, paths


def run(argv, timeout=90):
    try:
        p = subprocess.run(argv, capture_output=True, check=True, timeout=timeout)
    except FileNotFoundError:
        raise ReviewError(f"Required executable unavailable: {argv[0]}") from None
    except subprocess.TimeoutExpired:
        raise ReviewError(f"{argv[0]} timed out ({timeout}s)") from None
    except subprocess.CalledProcessError as e:
        msg = e.stderr.decode(errors="replace").strip().splitlines()
        raise ReviewError(f"{argv[0]} failed: {msg[-1] if msg else e.returncode}") from None
    return p.stdout


def sha256(path: Path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        while block := f.read(1024 * 1024):
            h.update(block)
    return h.hexdigest()


def get_fps(stream):
    try:
        n, d = stream.get("avg_frame_rate", "0/1").split("/")
        fps = float(n) / float(d)
        if math.isfinite(fps) and fps > 0:
            return fps
    except (ValueError, ZeroDivisionError):
        pass
    return None


def probe(path: Path):
    meta = json.loads(run(["ffprobe", "-v", "error", "-protocol_whitelist", "file,pipe",
                           "-show_streams", "-show_format", "-of", "json", str(path)]))
    video = next((s for s in meta.get("streams", []) if s.get("codec_type") == "video"
                  and not s.get("disposition", {}).get("attached_pic")), None)
    if video is None:
        raise ReviewError(f"{path.name}: no usable video stream")
    duration = None
    for value in (video.get("duration"), meta.get("format", {}).get("duration")):
        try:
            seconds = float(value)
        except (ValueError, TypeError):
            continue
        if math.isfinite(seconds) and seconds > 0:
            duration = round(seconds * 1000)
            break
    if duration is None:
        raise ReviewError(f"{path.name}: unknown duration")
    return {"duration_ms": duration,
            "width": video.get("width"), "height": video.get("height"),
            "fps": get_fps(video), "video_stream": video["index"],
            "audio": any(s.get("codec_type") == "audio" for s in meta["streams"])}


def sample_points(shot, fps):
    a, b = shot["in_ms"], shot["out_ms"]
    # Leave one nominal frame of headroom at the end of the interval.
    headroom = max(1, math.ceil(1000 / fps)) if fps else 40
    return [a, (a + b) // 2, max(a, b - headroom)]


def extract_frame(source, t_ms, stream_index, dest):
    run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-n",
         "-protocol_whitelist", "file,pipe", "-ss", f"{t_ms/1000:.3f}",
         "-i", str(source), "-map", f"0:{stream_index}", "-frames:v", "1",
         "-vf", "scale=480:270:force_original_aspect_ratio=decrease,pad=480:270:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1",
         "-threads", "1", "-update", "1", str(dest)])
    if not dest.is_file() or dest.stat().st_size == 0:
        raise ReviewError(f"{source.name}: frame unavailable at {t_ms} ms")


def safe(value):
    return html.escape(str(value), quote=True)


def pretty_ms(ms):
    secs, milli = divmod(ms, 1000)
    minutes, secs = divmod(secs, 60)
    return f"{minutes:02d}:{secs:02d}.{milli:03d}"


def render_html(receipt, output):
    rows = []
    for idx, shot in enumerate(receipt["shots"], 1):
        p = receipt["sources"][shot["source"]]
        meta = " · ".join([f'{p["width"]}×{p["height"]}',
                           f'{p["fps"]:.2f} fps' if p["fps"] else "FPS unknown",
                           "Audio stream" if p["audio"] else "No audio stream"])
        samples = "".join(
            f'<figure><img src="data:image/png;base64,{base64.b64encode((output / frame["file"]).read_bytes()).decode("ascii")}" alt="{label} sample of {safe(shot["title"])}">'
            f'<figcaption><b>{label}</b> {pretty_ms(frame["requested_ms"])}</figcaption></figure>'
            for label, frame in zip(("IN", "MID", "NEAR OUT"), shot["samples"]))
        notes = "".join(f'<div><span>{label}</span>{safe(shot.get(key) or "—")}</div>'
                        for label, key in (("Camera", "camera"), ("Audio intent", "audio_note"), ("Transition", "transition")))
        rows.append(
            f'<section class="shot"><div class="shot-header"><div><small>SHOT {idx:02d} · {safe(shot["id"])}</small>'
            f'<h2>{safe(shot["title"])}</h2></div><div class="badge {safe(shot["kind"])}">{safe(shot["kind"])}</div></div>'
            f'<div class="range">CUT {pretty_ms(shot["in_ms"])} → {pretty_ms(shot["out_ms"])} · '
            f'{(shot["out_ms"]-shot["in_ms"])/1000:.3f}s · BUILD {safe(shot.get("build") or "—")}</div>'
            f'<div class="samples">{samples}</div><div class="notes">{notes}</div>'
            f'<div class="source">{safe(shot["source"])} · {safe(meta)} · SHA-256 {safe(p["sha256"][:16])}…</div></section>')
    total = sum(s["out_ms"]-s["in_ms"] for s in receipt["shots"])
    page = f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><link rel="icon" href="data:,"><title>{safe(receipt['title'])} · Shot review</title>
<style>
:root{{color-scheme:dark;--bg:#111923;--card:#1c2836;--text:#eaf0f6;--muted:#a5b7c8;--accent:#9de3d0;}}
*{{box-sizing:border-box}}body{{background:var(--bg);color:var(--text);margin:0;font:16px/1.5 system-ui,sans-serif}}main{{max-width:1320px;padding:32px;margin:auto}}
header{{padding:16px 0 26px;border-bottom:1px solid #3b4856;margin-bottom:24px}}h1{{margin:8px 0;font-size:clamp(28px,4vw,50px);line-height:1.06}}small,.range,.source{{color:var(--muted);font-size:12px;letter-spacing:.055em;overflow-wrap:anywhere}}
header small{{color:var(--accent);letter-spacing:.16em}}.summary{{font-size:19px;color:var(--accent)}}.warning{{color:var(--muted);max-width:780px}}
.shot{{margin:20px 0;padding:24px;background:var(--card);border-radius:14px;border:1px solid #344354;break-inside:avoid}}
.shot-header{{display:flex;align-items:center;justify-content:space-between;gap:16px}}h2{{margin:4px 0 0;font-size:23px}}
.badge{{font-size:12px;font-weight:bold;padding:5px 12px;background:#3e5674;border-radius:30px;text-transform:uppercase;white-space:nowrap}}.badge.concept{{background:#6a4935}}.badge.recorded-gameplay{{background:#28624f}}
.range{{margin:12px 0}}.samples{{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px}}figure{{margin:0}}img{{width:100%;display:block;border-radius:8px;aspect-ratio:16/9;background:#000}}
figcaption{{font-size:12px;color:var(--muted);display:flex;justify-content:space-between;gap:4px;margin:5px 0}}figcaption b{{color:var(--text)}}
.notes{{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:16px;padding:16px 0;overflow-wrap:anywhere}}.notes span{{display:block;color:var(--accent);font-size:11px;text-transform:uppercase;letter-spacing:.1em}}
.source{{border-top:1px solid #3b4856;padding-top:12px}}footer{{color:var(--muted);font-size:12px}}.actions a{{color:var(--accent)}}
@media(max-width:650px){{main{{padding:16px}}.shot{{padding:14px}}.samples,.notes{{grid-template-columns:1fr}}.shot-header{{align-items:flex-start;flex-direction:column}}}}
@media print{{:root{{color-scheme:light;--bg:white;--card:white;--text:#111;--muted:#444;--accent:#1a6052}}body{{background:white}}.shot{{border-color:#bbb}}.badge{{color:white;print-color-adjust:exact}}}}
</style><main><header><small>SHOTREVIEW KIT / LOCAL REVIEW</small><h1>{safe(receipt['title'])}</h1>
<p class="summary">{len(receipt['shots'])} shots · {total/1000:.3f}s planned hard-cut footage</p>
<p class="warning">Media kind and build are declarations, not independently verified provenance. Thumbnails are requested time samples, not frame-exact guarantees for variable-rate footage. Transition and audio notes are editorial intent; this page does not mix audio or create an edit.</p>
<p class="actions"><a href="receipt.json">JSON receipt</a> · <a href="shotlist.csv">CSV cut list</a></p></header>
{''.join(rows)}<footer>Source hashes detect changed files, not video authenticity. All processing stays local.</footer></main></html>"""
    (output / "index.html").write_text(page, encoding="utf-8")


def csv_safe(value):
    s = str(value)
    # Neutralize spreadsheet formulas when the cut list is opened in a spreadsheet.
    if s.lstrip().startswith(("=", "+", "-", "@", "\t", "\r", "\n")):
        return "'" + s
    return s


def write_csv(receipt, output):
    fields = ["id", "title", "kind", "source", "build", "in_ms", "out_ms", "duration_ms",
              "camera", "audio_note", "transition", "source_sha256"]
    with (output / "shotlist.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for s in receipt["shots"]:
            row = dict(s)
            row["duration_ms"] = s["out_ms"] - s["in_ms"]
            row["source_sha256"] = receipt["sources"][s["source"]]["sha256"]
            w.writerow({k: csv_safe(row.get(k, "")) for k in fields})


def review(manifest: Path, output: Path):
    if manifest.stat().st_size > MAX_MANIFEST:
        raise ReviewError("Manifest exceeds 512 KiB")
    manifest_hash = sha256(manifest)
    doc, paths = validate_manifest(manifest)
    if output.exists() or output.is_symlink():
        raise ReviewError("Output directory already exists; choose a new path")
    output.parent.mkdir(parents=True, exist_ok=True)
    sources = {}
    for source, path in paths.items():
        before = sha256(path)
        sources[source] = probe(path) | {"sha256": before, "size_bytes": path.stat().st_size}
    for s in doc["shots"]:
        if s["out_ms"] > sources[s["source"]]["duration_ms"]:
            raise ReviewError(f'{s["id"]}: out_ms exceeds source duration ({sources[s["source"]]["duration_ms"]} ms)')
    tmp = Path(tempfile.mkdtemp(prefix=".shotreview-", dir=output.parent))
    try:
        (tmp / "frames").mkdir()
        rend = []
        for s in doc["shots"]:
            src = sources[s["source"]]
            samples = []
            for pos, t in enumerate(sample_points(s, src["fps"]), 1):
                name = f"frames/{s['id']}-{pos}.png"
                extract_frame(paths[s["source"]], t, src["video_stream"], tmp / name)
                samples.append({"requested_ms": t, "file": name})
            rend.append(dict(s, samples=samples))
        for source, path in paths.items():
            if sha256(path) != sources[source]["sha256"]:
                raise ReviewError(f"{source}: source changed during review; rerun")
        if sha256(manifest) != manifest_hash:
            raise ReviewError("Manifest changed during review; rerun")
        result = {"version": VERSION, "title": doc["title"], "manifest_sha256": manifest_hash,
                  "sources": sources, "shots": rend}
        (tmp / "receipt.json").write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        render_html(result, tmp)
        write_csv(result, tmp)
        if output.exists() or output.is_symlink():
            raise ReviewError("Output appeared during review; refusing overwrite")
        tmp.rename(output)
        return result
    finally:
        if tmp.exists():
            shutil.rmtree(tmp)


def receipt_rows(receipt):
    if not isinstance(receipt, dict) or receipt.get("version") != VERSION:
        raise ReviewError("unsupported receipt format")
    result = {}
    try:
        for s in receipt["shots"]:
            ident = s["id"]
            if ident in result:
                raise ReviewError("duplicate shot ID in receipt")
            result[ident] = {
                "title": s["title"], "source": s["source"], "kind": s["kind"],
                "build": s.get("build"), "in_ms": s["in_ms"], "out_ms": s["out_ms"],
                "camera": s.get("camera"), "audio_note": s.get("audio_note"),
                "transition": s.get("transition"),
                "source_sha256": receipt["sources"][s["source"]]["sha256"],
            }
    except (TypeError, KeyError):
        raise ReviewError("invalid receipt format") from None
    return result


def compare(old, new):
    a, b = receipt_rows(old), receipt_rows(new)
    changes = []
    if list(a) != list(b):
        changes.append({"type": "order", "before": list(a), "after": list(b)})
    for ident in sorted(a.keys() | b.keys()):
        if ident not in a or ident not in b:
            changes.append({"id": ident, "type": "added" if ident in b else "removed"})
            continue
        fields = {k: {"before": a[ident][k], "after": b[ident][k]} for k in a[ident]
                  if a[ident][k] != b[ident][k]}
        if fields:
            changes.append({"id": ident, "type": "changed", "fields": fields})
    return changes


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="action", required=True)
    v = sub.add_parser("validate", help="validate manifest and local paths, without extracting")
    v.add_argument("manifest", type=Path)
    r = sub.add_parser("review", help="write HTML contact sheet, JSON receipt, CSV cut list")
    r.add_argument("manifest", type=Path)
    r.add_argument("--out", type=Path, required=True)
    c = sub.add_parser("compare", help="report changed declared cut data and source hashes")
    c.add_argument("before", type=Path)
    c.add_argument("after", type=Path)
    args = p.parse_args(argv)
    try:
        if args.action == "validate":
            doc, _ = validate_manifest(args.manifest)
            print(f"PASS: {len(doc['shots'])} manifest entries and paths (duration not yet probed)")
        elif args.action == "review":
            result = review(args.manifest, args.out)
            print(f"PASS: {len(result['shots'])} shot(s), {args.out / 'index.html'}")
        else:
            changes = compare(read_json(args.before, 4 * MAX_MANIFEST), read_json(args.after, 4 * MAX_MANIFEST))
            print(json.dumps({"status": "changed" if changes else "same", "changes": changes}, indent=2))
            return int(bool(changes))
    except (ReviewError, OSError, ValueError, TypeError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
