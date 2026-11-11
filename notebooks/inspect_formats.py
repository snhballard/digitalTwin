"""Prints the raw first lines of the Libre and pump files that our parsers could not read.
Run from the repo root:
    python3 notebooks/inspect_formats.py data/raw > data/formats.txt
Nothing is parsed here, so it cannot fail on a strange format.
"""
import sys
from pathlib import Path

RAW = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[1] / "data" / "raw"
if not list(RAW.glob("HUPA*P")):
    sys.exit(f"No HUPA*P folders in {RAW.resolve()}")


def lines(path):
    with open(path, encoding="utf-8-sig", errors="replace") as fh:
        yield from fh


def show_head(path, n, width):
    for i, line in enumerate(lines(path)):
        if i >= n:
            break
        print(f"    L{i}: {line.rstrip()[:width]!r}")


def show_markers(path, limit=12, width=220):
    """Medtronic CareLink exports hold several tables. Print where each one starts."""
    shown = 0
    for i, line in enumerate(lines(path)):
        s = line.strip()
        if s.startswith("-------") or s.startswith("Index") or ";Index;" in s or ",Index," in s:
            print(f"    L{i}: {s[:width]!r}")
            shown += 1
            if shown >= limit:
                print("    ...")
                break


for pdir in sorted(RAW.glob("HUPA*P")):
    print(f"\n=== {pdir.name} ===")
    for f in sorted((pdir / "free_style_sensor").glob("*.csv")):
        print(f"  LIBRE {f.name}")
        show_head(f, 3, 300)
    for sub in sorted(pdir.glob("*_insulin_pump")):
        for f in sorted(sub.glob("*.csv")):
            print(f"  PUMP {f.name}")
            show_head(f, 8 if "medtronic" in sub.name else 3, 200)
            if "medtronic" in sub.name:
                print("  -- table markers:")
                show_markers(f)
    if (pdir / "dexcom").is_dir():
        print("  DEXCOM folder:", sorted(p.name for p in (pdir / "dexcom").iterdir())[:5])