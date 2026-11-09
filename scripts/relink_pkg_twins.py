#!/usr/bin/env python3
"""
Re-link the build copies in pkg/iptv-live-bridge/<lib>/ to the re-encoded segments in
/var/lib/iptv-live-bridge/<lib>/ (2026-11-09).

The importers write each segment under pkg/ and HARD-LINK it into /var/lib, so both names share
one file. recompress_library.py swapped the /var/lib names for new, smaller files (os.replace),
which broke those links: the old ultrafast encodes stayed behind under pkg/ (~111 GB), so the
"saved" space was never freed and the disk filled up. This puts the invariant back: the pkg/
name becomes a link to the verified /var/lib file again, and the old copy is released.

A twin is only replaced when it is a different file than the live one, at least as large, and
the same length (ffprobe, within 0.15 s) — i.e. it is the original of that re-encode.

    nice -n 19 ionice -c3 python3 scripts/relink_pkg_twins.py [--dry-run] [--jobs 4]
"""
import argparse
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

LIVE = Path("/var/lib/iptv-live-bridge")
PKG = Path.home() / "iptv" / "pkg" / "iptv-live-bridge"
DONE = Path.home() / ".cache" / "claude-work" / "iptv-recompress" / "done.txt"


def duration(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True)
    try:
        return float(out.stdout.strip())
    except ValueError:
        return None


def check(live):
    """(live, twin, bytes freed) if twin should be relinked, else None (with a reason)."""
    try:
        rel = live.relative_to(LIVE)
    except ValueError:
        return None, "outside live root"
    twin = PKG / rel
    if not twin.exists() or not live.exists():
        return None, "missing"
    ls, ts = live.stat(), twin.stat()
    if (ls.st_dev, ls.st_ino) == (ts.st_dev, ts.st_ino):
        return None, "already linked"
    if ts.st_size < ls.st_size:
        return None, "twin smaller than live (not the original)"
    d0, d1 = duration(twin), duration(live)
    if d0 is None or d1 is None or abs(d0 - d1) > 0.15:
        return None, "durations differ"
    freed = ts.st_size if ts.st_nlink == 1 else 0
    return (live, twin, freed), "ok"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--jobs", type=int, default=4)
    a = ap.parse_args()

    done = [Path(l) for l in DONE.read_text().splitlines() if l.strip()]
    reasons = {}
    plan = []
    with ThreadPoolExecutor(a.jobs) as pool:
        for result, why in pool.map(check, done):
            reasons[why] = reasons.get(why, 0) + 1
            if result:
                plan.append(result)
    freed = sum(f for _, _, f in plan)
    print(f"{len(done)} re-encoded; {reasons}; would free {freed / 2**30:.1f} GB", flush=True)
    if a.dry_run:
        return
    n = 0
    for live, twin, _ in plan:
        tmp = twin.with_name(twin.name + ".relink-tmp")
        tmp.unlink(missing_ok=True)
        os.link(live, tmp)
        os.replace(tmp, twin)  # atomic: the pkg name never disappears
        n += 1
    print(f"relinked {n}; freed about {freed / 2**30:.1f} GB", flush=True)


if __name__ == "__main__":
    main()
