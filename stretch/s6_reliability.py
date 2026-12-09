"""S6: chạy val ba lượt cho v0 và ứng viên đã khóa, tính pass@3 và pass^3, xem cảnh báo drift.

Chạy trong bản sao workspace, mode hiện tại (LLM_MODE). Mỗi lượt xóa .cache/llm của
bản sao để không trả lại câu trả lời cũ.
    python stretch/s6_reliability.py
"""
import shutil
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from harness.agent import run_task
from harness.contracts import ROOT, read_json, tree_hash, utc_now, write_json, write_jsonl
from harness.llm import LabLLM
from tools.drift_series import alerts, reliability

RUNS = 3


def main():
    out_dir = ROOT / "results/s6"
    out_dir.mkdir(parents=True, exist_ok=True)
    candidate = read_json(ROOT / "results/lock.json")["candidate"]
    configs = {"v0": ROOT / "versions/v0", "v1": ROOT / "candidates" / candidate}
    tasks = sorted(p for p in (ROOT / "tasks/val").iterdir() if p.is_dir())
    runs, outcome = [], {name: {} for name in configs}
    for number in range(1, RUNS + 1):
        shutil.rmtree(ROOT / ".cache/llm", ignore_errors=True)
        llm = LabLLM(ROOT)
        run_id = f"s6-run{number}-{uuid.uuid4().hex[:8]}"
        info = {"run": number, "run_id": run_id, "mode": llm.mode, "model": llm.model,
                "temperature": llm.params["temperature"], "seed": llm.params["seed"],
                "cache_cleared": True, "started_at": utc_now()}
        for name, config in configs.items():
            rows = [run_task(task, config, name, llm, run_id) for task in tasks]
            write_jsonl(out_dir / f"{name}-val-run{number}.jsonl", rows)
            info[name] = {"passed": sum(r["passed"] for r in rows), "total": len(rows),
                          "config_hash": tree_hash(config)}
            for r in rows:
                outcome[name].setdefault(r["task_id"], []).append(r["passed"])
        runs.append(info)
        print("run", number, {name: info[name]["passed"] for name in configs})
    rel = {}
    for name in configs:
        matrix = [outcome[name][t] for t in sorted(outcome[name])]
        rel[name] = {**reliability(matrix),
                     "unstable_tasks": sorted(t for t, v in outcome[name].items() if any(v) and not all(v))}
    series = alerts()
    write_json(ROOT / "results/s6_reliability.json", {
        "measured_at": utc_now(), "split": "val", "runs_per_config": RUNS, "runs": runs,
        "candidate": candidate, "reliability": rel,
        "drift_series": {"threshold": 0.85, "weeks": series,
                         "alert_weeks": [row["week"] for row in series if row["alert"]]},
        "note": ("Mode mock trả cùng kết quả cho cùng (task, config, attempt), nên pass@3 = pass^3. "
                 "Muốn thấy chênh lệch phải chạy live, mỗi lượt một workspace mới."
                 if runs[0]["mode"] == "mock" else
                 "Live: mỗi lượt xóa .cache/llm nên model được gọi lại thật; chênh lệch giữa các lượt là độ dao động của model."),
        "traces": "results/s6/<config>-val-run<n>.jsonl",
    })


if __name__ == "__main__":
    main()
