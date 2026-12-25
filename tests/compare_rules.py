"""Check that the Mac app's converted ad-block rules equal adblock.py's: compare_rules.py <lists> <rules>"""
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import adblock

lists, rules = map(Path, sys.argv[1:])
expected = adblock.convert({n: (lists / f"{n}.txt").read_text("utf-8") for n in adblock.LISTS})
bad = 0
for name, want in expected.items():
    got = json.loads((rules / f"{name}.json").read_text("utf-8"))
    differences = [(a, b) for a, b in zip(want, got) if a != b]
    print(name, len(want), "rules expected,", len(got), "made,", len(differences), "different")
    for a, b in differences[:5]:
        print("  want", a, "\n  got ", b)
    bad += len(differences) + abs(len(want) - len(got))
sys.exit(bool(bad))
