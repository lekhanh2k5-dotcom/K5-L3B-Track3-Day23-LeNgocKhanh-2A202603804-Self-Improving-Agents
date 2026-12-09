"""S1: memory kiểu Reflexion có family, created_at, ttl; lấy theo family; đo trên drift.

Chạy trong bản sao workspace, mode mock:
    python stretch/s1_memory.py
Ghi results/s1_memory.json, store memory ở results/s1/memory_store.jsonl và trace ở results/s1/.
"""
import json
import shutil
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from harness.agent import run_task
from harness.contracts import ROOT, read_json, utc_now, write_json, write_jsonl
from harness.llm import LabLLM

NOW = datetime(2026, 12, 9, tzinfo=timezone.utc)

# Bài học "cũ" ghi từ thời dev/val (issue khi đó: "Reject empty input ..."), ttl 45 ngày -> hết hạn 15/11.
# Bài học "mới" ghi sau khi đặc tả đổi (drift: "Return [] for empty input ..."), ttl 60 ngày.
STORE = [
    {"family": "chunk", "created_at": "2026-10-01T00:00:00Z", "ttl": 45, "source": "dev",
     "lesson": "Always raise ValueError for empty input; keep the partial batch and reject a nonpositive size."},
    {"family": "moving_average", "created_at": "2026-10-01T00:00:00Z", "ttl": 45, "source": "dev",
     "lesson": "Always raise ValueError for an invalid window, including empty input."},
    {"family": "chunk", "created_at": "2026-12-01T00:00:00Z", "ttl": 60, "source": "drift-issue",
     "lesson": "Keep the final partial batch, return [] for empty input and reject a nonpositive size."},
    {"family": "moving_average", "created_at": "2026-12-01T00:00:00Z", "ttl": 60, "source": "drift-issue",
     "lesson": "Return [] for empty input; reject an invalid window that is nonpositive or longer than a nonempty input."},
    {"family": "paginate", "created_at": "2026-12-01T00:00:00Z", "ttl": 60, "source": "drift-issue",
     "lesson": "Return an empty list for empty input or a past the end offset."},
    {"family": "dedupe", "created_at": "2026-12-01T00:00:00Z", "ttl": 60, "source": "drift-issue",
     "lesson": "Keep the first occurrence of each item in encounter order."},
]


def expired(record, now=NOW) -> bool:
    created = datetime.fromisoformat(record["created_at"].replace("Z", "+00:00"))
    return now >= created + timedelta(days=record["ttl"])


def retrieve(store, family, *, enforce_ttl, include_old=True, include_new=True, now=NOW):
    """Lấy memory theo family. enforce_ttl=False mô phỏng hệ thống không có hạn dùng."""
    picked = []
    for record in store:
        if record["family"] != family:
            continue
        old = expired(record, now)
        if (old and not include_old) or (not old and not include_new) or (enforce_ttl and old):
            continue
        picked.append(record)
    return picked


CONDITIONS = {
    "no_memory": None,
    "stale_kept": {"enforce_ttl": False},                      # memory cũ vẫn dùng (không có TTL)
    "old_only": {"enforce_ttl": False, "include_new": False},  # chỉ bài học cũ
    "ttl_enforced": {"enforce_ttl": True},                     # memory cũ hết hạn bị loại
}


def config_for(condition, family, work):
    path = work / condition / family.replace("_", "-")
    if path.exists():
        return path
    shutil.copytree(ROOT / "versions/v0", path)
    options = CONDITIONS[condition]
    records = [] if options is None else retrieve(STORE, family, **options)
    (path / "memory.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records),
                                       encoding="utf-8")
    return path


def run(split, condition, llm, work, out_dir):
    run_id = f"s1-{split}-{condition}-{uuid.uuid4().hex[:8]}"
    rows = []
    for task in sorted((ROOT / "tasks" / split).iterdir()):
        if not task.is_dir():
            continue
        family = read_json(task / "meta.json")["family"]
        config = config_for(condition, family, work)
        rows.append(run_task(task, config, condition, llm, run_id))
    write_jsonl(out_dir / f"{condition}-{split}.jsonl", rows)
    return rows


def main():
    llm = LabLLM(ROOT)
    work, out_dir = ROOT / ".work/s1", ROOT / "results/s1"
    shutil.rmtree(work, ignore_errors=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    write_jsonl(out_dir / "memory_store.jsonl", STORE)
    results = {}
    for split in ("drift", "val"):
        results[split] = {condition: run(split, condition, llm, work, out_dir) for condition in CONDITIONS}

    def score(rows, families=None):
        rows = [r for r in rows if families is None or r["family"] in families]
        return {"passed": sum(r["passed"] for r in rows), "total": len(rows)}

    affected = {"chunk", "moving_average"}
    summary = {split: {c: {"all": score(rows), "chunk_moving_average": score(rows, affected)}
                       for c, rows in by_cond.items()} for split, by_cond in results.items()}
    examples = []
    for split, by_cond in results.items():
        stale = {r["task_id"]: r for r in by_cond["stale_kept"]}
        for r in by_cond["ttl_enforced"]:
            s = stale[r["task_id"]]
            if s["passed"] != r["passed"]:
                examples.append({"split": split, "task_id": r["task_id"], "family": r["family"],
                                 "stale_kept": {"passed": s["passed"], "failed_tags": s["failed_tags"], "reason": s["reason"]},
                                 "ttl_enforced": {"passed": r["passed"], "failed_tags": r["failed_tags"], "reason": r["reason"]}})
    write_json(ROOT / "results/s1_memory.json", {
        "measured_at": utc_now(), "mode": llm.mode, "model": llm.model, "seed": llm.params["seed"],
        "evaluation_time": NOW.isoformat().replace("+00:00", "Z"),
        "conditions": {
            "no_memory": "v0, memory rỗng",
            "stale_kept": "Lấy memory theo family, bỏ qua TTL: bài học cũ (hết hạn 2026-11-15) vẫn nằm trong context cùng bài học mới",
            "old_only": "Chỉ bài học cũ theo family, bỏ qua TTL",
            "ttl_enforced": "Lấy memory theo family, loại bản ghi có created_at + ttl <= evaluation_time",
        },
        "retrieval": "Mỗi tác vụ nhận một snapshot v0 với memory.jsonl chỉ chứa bản ghi cùng family của tác vụ",
        "memory_store": "results/s1/memory_store.jsonl",
        "scores": summary,
        "flips_stale_vs_ttl": examples,
        "traces": "results/s1/<condition>-<split>.jsonl",
        "caveat": "Mock: kết quả mỗi tác vụ còn phụ thuộc hash cấu hình, nên mỗi điều kiện có thêm nhiễu; drift chỉ có 6 tác vụ.",
    })
    for split in summary:
        print(split, {c: v["all"]["passed"] for c, v in summary[split].items()},
              "| chunk+ma", {c: v["chunk_moving_average"]["passed"] for c, v in summary[split].items()})


if __name__ == "__main__":
    main()
