"""Scout accuracy test (plan: 'Test the Scout on 20 or more real base screenshots and report how many
buildings it read correctly'). Also the trigger for the fallback: if accuracy is too low, set
SCOUT_PROVIDER=anthropic + SCOUT_MODEL in .env (only the Scout switches; every other agent stays local).

Usage:
  python -m scripts.scout_accuracy path/to/folder
The folder holds screenshots plus a labels.json you write by hand:
  {"base01.png": {"town_hall": 1, "air_defense": 4, "inferno_tower": 2, ...}, ...}
Counts are compared per building type (a building is counted correct up to the labeled count).
"""
import json
import sys
from collections import Counter
from pathlib import Path

from app.agents import scout
from app.budget import RunBudget


def main(folder: str) -> None:
    root = Path(folder)
    labels = json.loads((root / "labels.json").read_text())
    tot_true = tot_found = tot_correct = 0
    per_type: dict[str, list[int]] = {}
    rows = []
    for name, truth in labels.items():
        smap, meta = scout.run(str(root / name), RunBudget(max_seconds=10_000, max_tokens=10**9))
        if not smap.image_quality.ok:
            rows.append((name, "LOW QUALITY: " + smap.image_quality.reason))
            continue
        found = Counter(b.type for b in smap.buildings)
        correct = sum(min(found.get(t, 0), n) for t, n in truth.items())
        n_true, n_found = sum(truth.values()), sum(found.values())
        tot_true += n_true
        tot_found += n_found
        tot_correct += correct
        for t, n in truth.items():
            c = per_type.setdefault(t, [0, 0])
            c[0] += min(found.get(t, 0), n)
            c[1] += n
        rows.append((name, f"{correct}/{n_true} correct, {n_found} reported, {meta['seconds']}s"))
    for r in rows:
        print(f"{r[0]:30} {r[1]}")
    print("\nPer type (correct / labeled):")
    for t, (c, n) in sorted(per_type.items()):
        print(f"  {t:22} {c}/{n}  ({100 * c / n:.0f}%)")
    if tot_true:
        recall = tot_correct / tot_true
        precision = tot_correct / tot_found if tot_found else 0
        print(f"\nBuildings read correctly: {tot_correct}/{tot_true} ({recall:.0%}), precision {precision:.0%} "
              f"over {len(labels)} screenshots")
        if len(labels) < 20:
            print("Note: the plan asks for 20 or more screenshots.")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "scout_test")
