"""Side quest: the evidence board.

Draws a timeline of every suspect against the crime window, using only the
case file: where each suspect was confirmed (solid bar), then the walk to the
scene (hatched bar) and their earliest possible arrival.

    python evidence_board.py --start 13:00 --end 13:30
    python evidence_board.py --case tests/case_b.json --start 15:00 --end 15:20

The crime window is passed in (the agent finds it in the clues), so nothing is hard-coded.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")  # draw to a file, no window needed
import matplotlib.pyplot as plt  # noqa: E402

HERE = Path(__file__).resolve().parent


def to_min(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def to_hhmm(minutes: float) -> str:
    return f"{int(minutes) // 60:02d}:{int(minutes) % 60:02d}"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", default=str(HERE / "case_file.json"))
    parser.add_argument("--start", required=True, help="Crime window start, HH:MM")
    parser.add_argument("--end", required=True, help="Crime window end, HH:MM")
    parser.add_argument("--out", default=str(HERE / "evidence" / "evidence_board.png"))
    args = parser.parse_args()

    case = json.loads(Path(args.case).read_text(encoding="utf-8"))
    start, end = to_min(args.start), to_min(args.end)

    fig, ax = plt.subplots(figsize=(10, 0.8 * len(case["suspects"]) + 1.5))
    ax.axvspan(start, end, color="#f4c542", alpha=0.3, label="Crime window")

    for row, name in enumerate(case["suspects"]):
        alibi = case["alibis"][name]
        walk = case["travel_minutes_to_scene"][alibi["place"]]
        seen_from, seen_until = to_min(alibi["confirmed_from"]), to_min(alibi["confirmed_until"])
        arrival = seen_until + walk
        could = arrival <= end
        color = "#c0392b" if could else "#7f8c8d"

        ax.barh(row, seen_until - seen_from, left=seen_from, color=color, alpha=0.85)
        ax.barh(row, walk, left=seen_until, color=color, alpha=0.35, hatch="//")
        ax.text(seen_from + 2, row, alibi["place"], va="center", color="white", fontsize=8)
        verdict = "could reach scene" if could else "too late"
        ax.text(arrival + 2, row, f"arrives {to_hhmm(arrival)} ({verdict})", va="center", fontsize=8)

    ax.set_yticks(range(len(case["suspects"])), case["suspects"])
    ax.invert_yaxis()
    ticks = range((min(to_min(a["confirmed_from"]) for a in case["alibis"].values()) // 15) * 15,
                  end + 60, 15)
    ax.set_xticks(list(ticks), [to_hhmm(t) for t in ticks], fontsize=8)
    ax.set_title(f"Evidence board: {case['case_title']} (scene: {case['scene']})")
    ax.legend(loc="lower left")
    fig.tight_layout()
    Path(args.out).parent.mkdir(exist_ok=True)
    fig.savefig(args.out, dpi=150)
    print(f"Saved {args.out}")


if __name__ == "__main__":
    main()
