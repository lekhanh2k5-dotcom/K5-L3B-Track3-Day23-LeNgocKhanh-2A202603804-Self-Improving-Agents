# Cho sẵn: TraceRow.from_dict (harness/contracts.py) kiểm schema, kiểu và token
# của một dòng trace. paired_bootstrap_ci (harness/stats.py) cố định cách lấy mẫu.
from fractions import Fraction
from math import comb, isfinite

from harness.contracts import TraceRow
from harness.stats import paired_bootstrap_ci

TOLERANCE = 1e-9


class EvidenceError(ValueError):
    pass


def _parse(rows, branch: str) -> list[TraceRow]:
    if not isinstance(rows, list) or not rows:
        raise EvidenceError(f"Trace {branch} rỗng hoặc sai định dạng")
    parsed = []
    for number, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise EvidenceError(f"Dòng {number} của trace {branch} không phải object")
        try:
            parsed.append(TraceRow.from_dict(row))
        except (TypeError, ValueError, KeyError, AttributeError) as exc:
            raise EvidenceError(f"Dòng {number} của trace {branch} sai hợp đồng: {exc}") from exc
    return parsed


def check_integrity(base: list[dict], cand: list[dict], lock: dict) -> None:
    """Nhận hai trace val và khóa tương ứng, trả None khi bằng chứng hợp lệ.

    lock có tasks (map task_id sang sha256, protected, family), lock_hash,
    base_hash, cand_hash, evaluator_hash, budget_hash. Mọi vi phạm sau, và mọi
    dòng làm TraceRow.from_dict ném lỗi, đều gây EvidenceError:

    1. Mỗi nhánh có đúng tập task_id của lock, không thiếu, trùng hoặc thừa.
    2. split là "val", version là "v0" ở base và "v1" ở cand.
    3. config_hash bằng base_hash hoặc cand_hash theo nhánh; task_hash, family,
       protected khớp mục tác vụ; evaluator_hash, budget_hash, lock_hash khớp.
    4. usage.call_ids là list gồm 1 đến 3 phần tử khác nhau.
    5. Cả hai nhánh cùng một bộ (mode, model, seed, run_id).
    6. pair_order: sắp task_id, cặp thứ i (từ 0) dùng hai số 2i và 2i+1. i chẵn
       thì v0 nhận 2i, i lẻ thì v1 nhận 2i. Ví dụ task a: v0=0, v1=1; task b:
       v1=2, v0=3.

    Ví dụ 39 trong 40 task_id là lỗi, CLI ghi ERROR và thoát 2.

    Xem docs/GUIDE.md § CP4, docs/CONTRACTS.md § Bằng chứng gate.
    """
    if not isinstance(lock, dict) or not isinstance(lock.get("tasks"), dict) or not lock["tasks"]:
        raise EvidenceError("Khóa thiếu danh sách tác vụ")
    tasks = lock["tasks"]
    for key in ("base_hash", "cand_hash", "evaluator_hash", "budget_hash"):
        if not isinstance(lock.get(key), str) or not lock[key]:
            raise EvidenceError(f"Khóa thiếu {key}")
    expected_ids = set(tasks)
    order = {task_id: index for index, task_id in enumerate(sorted(expected_ids))}
    identities = set()

    for branch, rows, version, config_key in (("v0", base, "v0", "base_hash"), ("v1", cand, "v1", "cand_hash")):
        parsed = _parse(rows, branch)
        ids = [row.task_id for row in parsed]
        if len(ids) != len(set(ids)):
            raise EvidenceError(f"Trace {branch} có task_id trùng")
        missing, extra = expected_ids - set(ids), set(ids) - expected_ids
        if missing:
            raise EvidenceError(f"Trace {branch} thiếu {len(missing)} task_id của lock")
        if extra:
            raise EvidenceError(f"Trace {branch} có {len(extra)} task_id ngoài lock")
        for row in parsed:
            task = tasks[row.task_id]
            if row.split != "val":
                raise EvidenceError(f"{row.task_id}: split phải là val")
            if row.version != version:
                raise EvidenceError(f"{row.task_id}: version phải là {version}")
            if row.config_hash != lock[config_key]:
                raise EvidenceError(f"{row.task_id}: config_hash nhánh {branch} không khớp lock")
            if row.task_hash != task.get("sha256"):
                raise EvidenceError(f"{row.task_id}: task_hash không khớp lock")
            if row.family != task.get("family") or row.protected is not task.get("protected"):
                raise EvidenceError(f"{row.task_id}: family hoặc protected không khớp lock")
            if row.evaluator_hash != lock["evaluator_hash"]:
                raise EvidenceError(f"{row.task_id}: evaluator_hash không khớp lock")
            if row.budget_hash != lock["budget_hash"]:
                raise EvidenceError(f"{row.task_id}: budget_hash không khớp lock")
            if "lock_hash" in lock and row.lock_hash != lock["lock_hash"]:
                raise EvidenceError(f"{row.task_id}: lock_hash không khớp tệp khóa")
            call_ids = row.usage.get("call_ids")
            if (not isinstance(call_ids, list) or not 1 <= len(call_ids) <= 3
                    or not all(isinstance(item, str) and item for item in call_ids)
                    or len(set(call_ids)) != len(call_ids)):
                raise EvidenceError(f"{row.task_id}: usage.call_ids cần 1-3 phần tử khác nhau")
            if type(row.pair_order) is not int:
                raise EvidenceError(f"{row.task_id}: pair_order phải là số nguyên")
            index = order[row.task_id]
            first = (index % 2 == 0) == (version == "v0")
            if row.pair_order != 2 * index + (0 if first else 1):
                raise EvidenceError(f"{row.task_id}: pair_order sai thứ tự chạy xen kẽ")
            identities.add((row.mode, row.model, row.seed, row.run_id))
    if len(identities) != 1:
        raise EvidenceError("Hai nhánh không cùng mode, model, seed, run_id")
    return None


def paired_table(base, cand, protected: set[str]) -> dict:
    """Nhận hai trace đã kiểm và tập ID protected, trả bảng kết quả ghép cặp.

    Khóa kết quả gồm n11, b, c, n00, c_protected và flips. Ghép theo task_id
    dù thứ tự list khác nhau. Không có cặp đổi kết quả thì flips rỗng.
    Ví dụ 2 cặp từ trượt thành đạt và 1 cặp protected từ đạt thành trượt
    cho b=2, c=1, c_protected=1. Bằng chứng lỗi thuộc check_integrity.

    Xem docs/STATS.md § Bảng ghép cặp.
    """
    after = {row["task_id"]: row for row in cand}
    table = {"n11": 0, "b": 0, "c": 0, "n00": 0, "c_protected": 0, "flips": []}
    for row in sorted(base, key=lambda item: item["task_id"]):
        task_id = row["task_id"]
        before_ok, after_ok = bool(row["passed"]), bool(after[task_id]["passed"])
        is_protected = task_id in protected
        if before_ok and after_ok:
            table["n11"] += 1
        elif not before_ok and not after_ok:
            table["n00"] += 1
        else:
            direction = "b" if after_ok else "c"
            table[direction] += 1
            if direction == "c" and is_protected:
                table["c_protected"] += 1
            table["flips"].append({"task_id": task_id, "family": row["family"],
                                   "direction": direction, "protected": is_protected})
    return table


def mcnemar_exact(b: int, c: int) -> float:
    """Nhận số nguyên không âm b, c và trả xác suất McNemar exact hai phía.

    Giá trị nằm trong [0, 1]. Không có cặp bất đồng thì p=1. Đầu vào ngoài
    miền gây ValueError. Ví dụ b=10, c=4 cho p xấp xỉ 0,1796.

    Xem docs/STATS.md § McNemar exact.
    """
    for value in (b, c):
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError("b và c phải là số nguyên không âm")
    m = b + c
    if m == 0:
        return 1.0
    tail = Fraction(sum(comb(m, i) for i in range(min(b, c) + 1)), 2 ** m)
    return float(min(Fraction(1), 2 * tail))


def _number(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value):
        raise ValueError(f"Giá trị {name} không hợp lệ")
    return value


def decide(stats: dict, prereg: dict) -> tuple[str, list[str]]:
    """Nhận thống kê val hợp lệ và ngưỡng khóa, trả quyết định cùng lý do.

    ACCEPT khi thỏa mọi ngưỡng gate, danh sách lý do khi đó rỗng hoặc chứa
    ghi chú. REJECT trả đúng một chuỗi tiếng Việt cho mỗi ngưỡng bị vi phạm,
    chỉ áp alpha nếu require_significance bật. Giá trị bằng
    ngưỡng được chấp nhận. Ví dụ gain=3 với min_net_gain=4 cho REJECT,
    CLI thoát 1. EvidenceError và ERROR thuộc bước kiểm bằng chứng.

    Xem docs/BENCHMARK.md § Ngưỡng, docs/CONTRACTS.md § Bằng chứng gate.
    """
    b, c = _number(stats["b"], "b"), _number(stats["c"], "c")
    c_protected = _number(stats["c_protected"], "c_protected")
    critical = _number(stats["critical"], "critical")
    tokens = _number(stats["token_increase_pct"], "token_increase_pct")
    gain = b - c
    reasons = []
    if gain < prereg["min_net_gain"]:
        reasons.append(f"Tăng ròng b − c = {gain} thấp hơn ngưỡng min_net_gain = {prereg['min_net_gain']}")
    if c > prereg["max_broken"]:
        reasons.append(f"Số bài bị làm hỏng c = {c} vượt ngưỡng max_broken = {prereg['max_broken']}")
    if c_protected > prereg["max_protected_broken"]:
        reasons.append(f"Số bài protected bị làm hỏng c_protected = {c_protected} vượt ngưỡng "
                       f"max_protected_broken = {prereg['max_protected_broken']}")
    if critical > prereg["max_critical"]:
        reasons.append(f"Số lỗi nghiêm trọng critical = {critical} vượt ngưỡng max_critical = {prereg['max_critical']}")
    if tokens > prereg["max_token_increase_pct"] + TOLERANCE:
        reasons.append(f"Token tăng {tokens:.2f} % vượt ngưỡng max_token_increase_pct = "
                       f"{prereg['max_token_increase_pct']} %")
    if prereg.get("require_significance") is True:
        p_value = _number(stats["p_value"], "p_value")
        if p_value > prereg["alpha"] + TOLERANCE:
            reasons.append(f"p = {p_value:.4f} lớn hơn alpha = {prereg['alpha']} (bật require_significance)")
    if reasons:
        return "REJECT", reasons
    return "ACCEPT", []
