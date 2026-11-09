#!/usr/bin/env python3
"""
Re-encode the IPTV libraries' HLS segments with x264's `slow` preset instead of the
`ultrafast` they were made with (Joop 2026-11-08: the disk was 93% full; the libraries
took 110 GB). Same CRF, same resolution, audio copied: a pilot on Bahá'í TV saved 61%
at SSIM 0.981 — no visible difference.

Each segment is encoded next to the original, checked (decodes cleanly, same length within
0.15 s, smaller), then swapped in with one atomic rename, so the channels keep playing.
Resumable: finished segments are listed in the state folder and skipped. Runs at the lowest
CPU and disk priority. Originals of the sources exist elsewhere (Joop), so this is undoable.

    nice -n 19 ionice -c3 python3 scripts/recompress_library.py [--limit N] [--dry-run]
"""
import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path("/var/lib/iptv-live-bridge")
# The importers write each segment here and hard-link it into ROOT; the twin must follow the swap.
PKG = Path.home() / "iptv" / "pkg" / "iptv-live-bridge"
LIBRARIES = {"bahaitv": 22, "esperantotv": 23}  # the CRF each was made with
STATE = Path.home() / ".cache" / "claude-work" / "iptv-recompress"
MIN_SAVING = 0.05  # keep the original unless the new one is at least 5% smaller


def duration(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True)
    try:
        return float(out.stdout.strip())
    except ValueError:
        return None


def decodes(path):
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-f", "null", "-"], capture_output=True, text=True)
    return r.returncode == 0 and not r.stderr.strip()


def encode(src, dst, crf):
    cmd = ["ffmpeg", "-v", "error", "-y", "-i", str(src), "-map", "0",
           "-c:v", "libx264", "-preset", "slow", "-crf", str(crf), "-pix_fmt", "yuv420p",
           "-c:a", "copy", "-copyts", "-muxdelay", "0", "-f", "mpegts", str(dst)]
    return subprocess.run(cmd, capture_output=True, text=True).returncode == 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0, help="stop after N segments (0: all)")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    STATE.mkdir(parents=True, exist_ok=True)
    done_file = STATE / "done.txt"
    done = set(done_file.read_text().split("\n")) if done_file.exists() else set()
    stats_file = STATE / "stats.json"
    stats = json.loads(stats_file.read_text()) if stats_file.exists() else {"segments": 0, "kept": 0, "failed": 0, "before": 0, "after": 0}
    todo = []
    for lib, crf in LIBRARIES.items():
        for f in sorted((ROOT / lib).rglob("*.ts")):
            if str(f) not in done:
                todo.append((f, crf))
    print(f"{len(todo)} segments to go ({len(done)} done before)", flush=True)
    if a.dry_run:
        return
    n = 0
    start = time.time()
    with open(done_file, "a") as log:
        for f, crf in todo:
            if a.limit and n >= a.limit:
                break
            n += 1
            tmp = f.with_name(f.name + ".recompress-tmp")
            st = f.stat()
            before = st.st_size
            twin = PKG / f.relative_to(ROOT)
            ok = encode(f, tmp, crf)
            d0, d1 = duration(f), (duration(tmp) if ok else None)
            if ok and d0 is not None and d1 is not None and abs(d0 - d1) <= 0.15 and decodes(tmp):
                after = tmp.stat().st_size
                if after <= before * (1 - MIN_SAVING):
                    os.chmod(tmp, f.stat().st_mode & 0o777)
                    os.replace(tmp, f)  # atomic: a player reading the old file keeps it
                    # Keep the build copy linked (2026-11-09): replacing f broke the hard link, and the
                    # old encode stayed on disk under pkg/ — nothing was freed and the disk filled up.
                    try:
                        ts = twin.stat()
                        if (ts.st_dev, ts.st_ino) == (st.st_dev, st.st_ino):
                            link_tmp = twin.with_name(twin.name + ".relink-tmp")
                            link_tmp.unlink(missing_ok=True)
                            os.link(f, link_tmp)
                            os.replace(link_tmp, twin)
                    except FileNotFoundError:
                        pass
                    stats["segments"] += 1
                    stats["before"] += before
                    stats["after"] += after
                else:
                    tmp.unlink(missing_ok=True)
                    stats["kept"] += 1
            else:
                tmp.unlink(missing_ok=True)
                stats["failed"] += 1
                print(f"kept the original (encode or check failed): {f}", flush=True)
            log.write(str(f) + "\n")
            log.flush()
            if n % 25 == 0 or n == len(todo):
                stats_file.write_text(json.dumps(stats))
                saved = (stats["before"] - stats["after"]) / 2**30
                rate = n / max(time.time() - start, 1)
                left = (len(todo) - n) / rate / 3600 if rate else 0
                print(f"{n}/{len(todo)}: {saved:.1f} GB saved so far; about {left:.0f} h left", flush=True)
    stats_file.write_text(json.dumps(stats))
    print(f"done: {stats['segments']} re-encoded, {stats['kept']} kept (no gain), {stats['failed']} failed; "
          f"{(stats['before'] - stats['after']) / 2**30:.1f} GB saved", flush=True)


if __name__ == "__main__":
    sys.exit(main())
