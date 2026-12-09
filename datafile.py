#!/usr/bin/env python3
"""Read and write the site's data files, in either on-disk format.

The page used to download one 10 MB data.json (2.2 MB gzipped) before it could
draw anything, and ~95% of that was `compare`, the cross-chain history behind
the Activity Trends cards, stored as one {"d": "YYYY-MM-DD", "v": n} object per
day per chain. Format 2 fixes both halves:

* every dated series is columnar: {"s": first date, "v": [one value per day]},
  with null for a day the series skips. Same values, same dates, no per-point
  keys. Only a series that round-trips exactly is packed (sorted unique dates,
  no null values, nothing but d/v on each point); anything else stays a list.
* `compare` moves to its own file, compare.json, which the page fetches after
  the first charts are on screen. data.json says so with "compare_file".

Everything in Python works on the old in-memory shape: `load()` hands back
lists of {"d", "v"} points whichever format it read, and `dump()` writes
format 2. So refresh_data.py's carry-forward and Blockworks reuse logic
(prev_compare, bw_current, bw_reuse) never sees the encoding, and a format-1
file (the live site before this change, an old Pages artifact, a hand-repaired
seed) loads exactly as it always did.

CLI, for the deploy workflow. It prints sizes and counts, never data values:
    python3 datafile.py check FILE           exit 0 if FILE loads and has a price
    python3 datafile.py needs-compare FILE   exit 0 if FILE expects compare.json beside it
    python3 datafile.py write SRC DEST       load SRC (either format), write DEST in format 2
"""

from __future__ import annotations

import json
import sys
from datetime import date, timedelta
from pathlib import Path

FORMAT = 2
COMPARE_FILE = "compare.json"


# ------------------------------------------------------------------ series
def _packable(pts) -> bool:
    if not isinstance(pts, list) or not pts:
        return False
    prev = ""
    for p in pts:
        if not (isinstance(p, dict) and p.keys() == {"d", "v"}):
            return False
        d, v = p["d"], p["v"]
        if not (isinstance(d, str) and len(d) == 10 and d > prev) or v is None:
            return False
        prev = d
    return True


def pack_series(pts):
    """[{d, v}, ...] -> {"s": first date, "v": [...]}, or pts unchanged."""
    if not _packable(pts):
        return pts
    try:
        start = date.fromisoformat(pts[0]["d"])
        offs = [(date.fromisoformat(p["d"]) - start).days for p in pts]
    except ValueError:
        return pts
    vals = [None] * (offs[-1] + 1)
    for i, p in zip(offs, pts):
        vals[i] = p["v"]
    return {"s": pts[0]["d"], "v": vals}


def _is_packed(x) -> bool:
    return isinstance(x, dict) and x.keys() == {"s", "v"} and isinstance(x["s"], str)


def unpack_series(x):
    """Inverse of pack_series. A list (format 1) passes through untouched."""
    if not _is_packed(x):
        return x
    start = date.fromisoformat(x["s"])
    return [{"d": (start + timedelta(days=i)).isoformat(), "v": v}
            for i, v in enumerate(x["v"]) if v is not None]


def _map_series(block: dict, fn) -> dict:
    return {k: fn(v) for k, v in block.items()}


def _map_compare(compare: dict, fn) -> dict:
    return {k: (_map_series(chains, fn) if isinstance(chains, dict) and not _is_packed(chains)
                else chains)
            for k, chains in compare.items()}


# ------------------------------------------------------------------ files
def unpack(doc: dict, compare_doc: dict | None = None) -> dict:
    """Either format -> the old in-memory shape, with compare inline."""
    out = dict(doc)
    out.pop("format", None)
    out.pop("compare_file", None)
    if isinstance(out.get("series"), dict):
        out["series"] = _map_series(out["series"], unpack_series)
    compare = doc.get("compare")
    if compare is None and doc.get("compare_file"):
        if compare_doc is None:
            raise FileNotFoundError(f"data file expects {doc['compare_file']} beside it")
        compare = compare_doc.get("compare")
    if isinstance(compare, dict):
        out["compare"] = _map_compare(compare, unpack_series)
    return out


def pack(data: dict) -> tuple[dict, dict]:
    """In-memory shape -> (data.json document, compare.json document)."""
    main = {k: v for k, v in data.items() if k != "compare"}
    if isinstance(main.get("series"), dict):
        main["series"] = _map_series(main["series"], pack_series)
    main["format"] = FORMAT
    main["compare_file"] = COMPARE_FILE
    side = {
        "format": FORMAT,
        "generated_at": data.get("generated_at"),
        "compare": _map_compare(data.get("compare") or {}, pack_series),
    }
    if "_notice" in data:
        side["_notice"] = data["_notice"]
    return main, side


def needs_compare(path: Path) -> bool:
    doc = json.loads(Path(path).read_text())
    return "compare" not in doc and bool(doc.get("compare_file"))


def load(path: Path) -> dict:
    """Read data.json (and compare.json beside it, when it names one)."""
    path = Path(path)
    doc = json.loads(path.read_text())
    side = None
    if "compare" not in doc and doc.get("compare_file"):
        side = json.loads((path.parent / Path(doc["compare_file"]).name).read_text())
        if side.get("generated_at") != doc.get("generated_at"):
            # Two files from two different builds. Still usable — every series
            # carries its own dates — but worth knowing about.
            print(f"  note: {path.name} and {doc['compare_file']} come from different builds",
                  file=sys.stderr)
    return unpack(doc, side)


def dump(data: dict, path: Path) -> tuple[int, int]:
    """Write data in format 2: path, plus compare.json in the same directory."""
    path = Path(path)
    main, side = pack(data)
    sep = (",", ":")
    # compare.json first: a reader that finds the new data.json must also find
    # the compare.json it points at.
    (path.parent / COMPARE_FILE).write_text(json.dumps(side, separators=sep))
    path.write_text(json.dumps(main, separators=sep))
    return path.stat().st_size, (path.parent / COMPARE_FILE).stat().st_size


# ------------------------------------------------------------------ CLI
def _cli(argv: list[str]) -> int:
    if len(argv) == 2 and argv[0] == "check":
        try:
            d = load(Path(argv[1]))
        except Exception as e:  # noqa: BLE001
            print(f"  {argv[1]}: unreadable ({type(e).__name__})", file=sys.stderr)
            return 1
        ok = bool((d.get("stats") or {}).get("price"))
        print(f"  {argv[1]}: {len(d.get('compare') or {})} compare block(s), "
              f"{len(d.get('series') or {})} series, price {'present' if ok else 'MISSING'}")
        return 0 if ok else 1
    if len(argv) == 2 and argv[0] == "needs-compare":
        return 0 if needs_compare(Path(argv[1])) else 1
    if len(argv) == 3 and argv[0] == "write":
        src, dest = Path(argv[1]), Path(argv[2])
        d = load(src)
        a, b = dump(d, dest)
        print(f"  wrote {dest.name} ({a:,} bytes) + {COMPARE_FILE} ({b:,} bytes) from {src}")
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(_cli(sys.argv[1:]))
