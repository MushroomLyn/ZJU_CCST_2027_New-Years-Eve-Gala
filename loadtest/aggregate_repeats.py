"""Summarize the three 800-person test cycles from their raw JSON reports."""

import json
import statistics
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent
rows = []
for repetition in range(1, 4):
    for game in (1, 2):
        result = json.loads((ROOT / f"repeat{repetition}-game{game}.json").read_text(encoding="utf-8"))
        sse = json.loads((ROOT / f"repeat{repetition}-game{game}-sse.json").read_text(encoding="utf-8"))
        rows.append({
            "repetition": repetition,
            "game": game,
            "sse_opened": sse["opened"],
            "joined": result["joined"],
            "answer_success": result["answer_success"],
            "join_p95_ms": result["join_latency"]["p95_ms"],
            "answer_p95_ms": result["answer_latency"]["p95_ms"],
            "auto_next_delay_ms": result["auto_next_delay_ms"],
            "next_question_delivered": sse["phases"]["question:1"]["delivered"],
            "next_push_p95_ms": sse["phases"]["question:1"]["lag_p95_ms"],
            "sse_disconnects": sse["disconnects"],
            "sse_frame_errors": sse["frame_errors"],
            "answer_errors": result["answer_errors"],
            "phase_timing": sse["timing"],
        })

aggregates = {}
for game in (1, 2):
    subset = [row for row in rows if row["game"] == game]
    delay = [row["auto_next_delay_ms"] for row in subset]
    errors = Counter()
    for row in subset:
        errors.update(row["answer_errors"])
    aggregates[str(game)] = {
        "joined_total": sum(row["joined"] for row in subset),
        "answer_success_total": sum(row["answer_success"] for row in subset),
        "answer_success_rate_pct": round(sum(row["answer_success"] for row in subset) / 2400 * 100, 2),
        "join_p95_mean_ms": round(statistics.mean(row["join_p95_ms"] for row in subset), 1),
        "answer_p95_mean_ms": round(statistics.mean(row["answer_p95_ms"] for row in subset), 1),
        "answer_p95_median_ms": round(statistics.median(row["answer_p95_ms"] for row in subset), 1),
        "auto_next_delay_mean_ms": round(statistics.mean(delay), 1),
        "auto_next_delay_median_ms": round(statistics.median(delay), 1),
        "auto_next_delay_min_ms": min(delay),
        "auto_next_delay_max_ms": max(delay),
        "next_question_delivered_total": sum(row["next_question_delivered"] for row in subset),
        "sse_disconnects_total": sum(row["sse_disconnects"] for row in subset),
        "answer_errors": dict(errors),
    }
    if game == 1:
        for key in ("question_to_reveal_delay_ms", "reveal_to_next_delay_ms"):
            values = [row["phase_timing"][key] for row in subset]
            aggregates[str(game)][key + "_mean"] = round(statistics.mean(values), 1)
            aggregates[str(game)][key + "_median"] = round(statistics.median(values), 1)

output = {"runs": rows, "aggregate": aggregates}
path = ROOT / "repeat-800-summary.json"
path.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps(aggregates, ensure_ascii=False, indent=2))
print(f"Wrote {path}")
