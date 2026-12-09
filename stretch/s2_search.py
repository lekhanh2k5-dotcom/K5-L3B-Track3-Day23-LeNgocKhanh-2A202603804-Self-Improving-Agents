"""S2: sinh K=5 ứng viên, chọn bản tốt nhất trên val, kiểm lại trên val_b.

Chạy trong bản sao workspace (không phải checkout core), mode mock:
    python stretch/s2_search.py
Ghi results/s2_search.json và trace từng lượt vào results/s2/.
"""
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from harness.agent import run_task
from harness.contracts import ROOT, read_json, tree_hash, utc_now, write_json, write_jsonl
from harness.llm import LabLLM
from harness.proposals import Proposal
from starter.guard import check_candidate
from starter.propose import make_candidate
from tools.lock import val_index
from tools.winners_curse import simulate

# 5 lesson, mỗi câu viết lại từ issue dev của ba cụm (chunk, moving_average, dedupe).
LESSONS = [
    ("chunk:edge_empty",
     "Before computing, reject empty input and a nonpositive size or window with ValueError. "
     "For a rolling window, also reject a window longer than the input. "
     "When splitting into batches, keep the final partial batch."),
    ("chunk:edge_empty",
     "When dividing items into batches, keep the final partial batch and reject empty input "
     "and a nonpositive size with ValueError."),
    ("moving_average:edge_window",
     "For rolling means, reject a nonpositive window and a window longer than the input, "
     "including empty input, with ValueError."),
    ("dedupe:edge_order",
     "When removing duplicates, keep the first occurrence of each item in encounter order, "
     "accept lists as items, support reversing the output and drop the configured sentinel."),
    ("chunk:edge_empty",
     "Raise ValueError for empty input or a nonpositive size only when the issue says to reject it; "
     "otherwise return an empty result. Keep the final partial batch when splitting into batches."),
]


def evaluate(config: Path, split: str, llm: LabLLM, out: Path) -> dict:
    run_id = f"s2-{split}-{config.name}-{uuid.uuid4().hex[:8]}"
    rows = [run_task(path, config, config.name, llm, run_id)
            for path in sorted((ROOT / "tasks" / split).iterdir()) if path.is_dir()]
    write_jsonl(out, rows)
    tokens = sum(r["usage"]["prompt_tokens"] + r["usage"]["completion_tokens"] for r in rows)
    return {"passed": sum(r["passed"] for r in rows), "total": len(rows),
            "rate": round(sum(r["passed"] for r in rows) / len(rows), 4),
            "tokens_per_task": round(tokens / len(rows), 2),
            "protected_failed": sorted(r["task_id"] for r in rows if r["protected"] and not r["passed"]),
            "trace": out.relative_to(ROOT).as_posix()}


def main():
    llm = LabLLM(ROOT)
    out_dir = ROOT / "results/s2"
    out_dir.mkdir(parents=True, exist_ok=True)
    base = ROOT / "versions/v0"
    base_prompt = (base / "system_prompt.md").read_text(encoding="utf-8")
    spec, index = read_json(ROOT / "MUTABLE.json"), val_index()

    candidates = []
    for number, (cluster, lesson) in enumerate(LESSONS, 1):
        name = f"s2_k{number}"
        path = ROOT / "candidates" / name
        if not path.exists():
            make_candidate(Proposal("edit_prompt", "system_prompt.md", base_prompt + lesson + "\n", cluster,
                                    "Lesson viết lại từ issue dev của cụm mục tiêu.", 10, 5), base, path)
        guard = check_candidate(base, path, spec, index)
        candidates.append({"name": name, "target_cluster": cluster, "lesson": lesson,
                           "config_hash": tree_hash(path), "guard_ok": guard.ok,
                           "guard_reasons": guard.reason_codes,
                           "val": evaluate(path, "val", llm, out_dir / f"{name}-val.jsonl")})
        print(name, "val", candidates[-1]["val"]["passed"], "/ 40")

    baseline = {"val": evaluate(base, "val", llm, out_dir / "v0-val.jsonl"),
                "val_b": evaluate(base, "val_b", llm, out_dir / "v0-val_b.jsonl")}
    eligible = [c for c in candidates if c["guard_ok"]]
    best = max(eligible, key=lambda c: (c["val"]["passed"], -c["val"]["tokens_per_task"], -int(c["name"][4:])))
    for c in candidates:   # Đo val_b cho cả 5 SAU khi đã chọn, chỉ để phân tích.
        c["val_b"] = evaluate(ROOT / "candidates" / c["name"], "val_b", llm, out_dir / f"{c['name']}-val_b.jsonl")
        print(c["name"], "val_b", c["val_b"]["passed"], "/ 20")
    sim = simulate()
    result = {
        "measured_at": utc_now(), "mode": llm.mode, "model": llm.model, "seed": llm.params.get("seed"),
        "k": len(candidates),
        "selection_rule": "Chọn ứng viên qua guard có số bài đạt val cao nhất; hòa thì ít token/tác vụ hơn, rồi số thứ tự nhỏ hơn. "
                          "val_b chỉ đo sau khi đã chọn.",
        "baseline_v0": baseline,
        "candidates": candidates,
        "val_scores": {c["name"]: c["val"]["rate"] for c in candidates},
        "selected": best["name"],
        "selected_val_rate": best["val"]["rate"],
        "selected_val_b_rate": best["val_b"]["rate"],
        "selected_val_gain_pp": round(100 * (best["val"]["rate"] - baseline["val"]["rate"]), 2),
        "selected_val_b_gain_pp": round(100 * (best["val_b"]["rate"] - baseline["val_b"]["rate"]), 2),
        "mean_val_rate_of_5": round(sum(c["val"]["rate"] for c in candidates) / len(candidates), 4),
        "simulation": sim,
        "simulation_optimism_pp": round(100 * (sim["mean_best"] - sim["true_rate"]), 2),
    }
    write_json(ROOT / "results/s2_search.json", result)
    print("selected", best["name"], "val", best["val"]["rate"], "val_b", best["val_b"]["rate"])


if __name__ == "__main__":
    main()
