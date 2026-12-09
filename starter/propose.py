import json
import re
import shutil
from pathlib import Path

# Cho sẵn trong harness/proposals.py: schema Proposal, bộ đọc JSON nghiêm ngặt và
# hàm ghi diff cùng metadata. Nên đọc trước khi viết hai hàm bên dưới.
from harness.proposals import Proposal, parse_proposal, write_candidate_record

EVENT_KEYS = ("suite", "passed", "attempt", "failed_tags")

SYSTEM_MESSAGE = (
    "You improve the configuration of a Python bug-repair agent. You receive failure clusters "
    "from the dev split only and the current configuration (system prompt, skills, memory). "
    "Propose exactly one small change that addresses the most common failure cluster. "
    "Reply with exactly one JSON object with the keys change_type (edit_prompt, add_skill or "
    "add_memory), target_file, content, target_cluster, hypothesis, predicted_delta_pp and "
    "predicted_token_change_pct. For edit_prompt, content is the complete new system prompt."
)


def _read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8").replace("\r\n", "\n")


def _event_summary(event) -> dict:
    if not isinstance(event, dict):
        return {}
    return {key: event[key] for key in EVENT_KEYS if key in event}


def build_reflection_prompt(clusters: list[dict], config_dir: Path, max_cards: int = 3) -> list[dict]:
    """Nhận các cụm dev và snapshot v0, trả messages chứa role và content.

    Message cuối có content là chuỗi JSON với 3 khóa split ("dev"), cards và
    config. Card lấy từ các cụm đầu danh sách theo đúng thứ tự nhận vào, tối
    đa min(3, max_cards) và không âm. Mỗi card có key, count (len task_ids) và
    events tóm tắt từ dev (chỉ giữ suite, passed, attempt, failed_tags).
    config ánh xạ đường dẫn tương đối (system_prompt.md, skills/*.md,
    memory.jsonl) sang nội dung của snapshot. Không gửi nội dung test hoặc
    metadata riêng của evaluator. Từ chối cụm ngoài dev
    bằng ValueError. Ví dụ 5 cụm dev với max_cards=9 cho tối đa 3 card.

    Xem docs/GUIDE.md § CP3, docs/CONTRACTS.md § Proposer.
    """
    if isinstance(max_cards, bool) or not isinstance(max_cards, int):
        raise ValueError("max_cards phải là số nguyên")
    if not isinstance(clusters, list):
        raise ValueError("clusters phải là danh sách")
    for cluster in clusters:
        if not isinstance(cluster, dict) or cluster.get("split") != "dev":
            raise ValueError("Chỉ nhận cụm thuộc split dev")
        for item in cluster.get("evidence", []) or []:
            if not isinstance(item, dict) or item.get("split", "dev") != "dev":
                raise ValueError("Bằng chứng ngoài split dev")
    limit = max(0, min(3, max_cards))
    cards = []
    for cluster in clusters[:limit]:
        events = [_event_summary(item.get("event")) for item in cluster.get("evidence", []) or []]
        cards.append({"key": cluster.get("key"), "count": len(cluster.get("task_ids", []) or []),
                      "events": events})
    config_dir = Path(config_dir)
    config = {"system_prompt.md": _read_text(config_dir / "system_prompt.md")}
    for skill in sorted((config_dir / "skills").glob("*.md")):
        if skill.is_file() and not skill.is_symlink():
            config["skills/" + skill.name] = _read_text(skill)
    memory = config_dir / "memory.jsonl"
    config["memory.jsonl"] = _read_text(memory) if memory.is_file() else ""
    payload = {"split": "dev", "cards": cards, "config": config}
    return [
        {"role": "system", "content": SYSTEM_MESSAGE},
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False, sort_keys=True)},
    ]


def _write(path: Path, text: str) -> None:
    with open(path, "w", encoding="utf-8", newline="") as handle:
        handle.write(text)


def make_candidate(proposal: Proposal, base_dir: Path, out_dir: Path) -> Path:
    """Áp Proposal lên bản sao snapshot base_dir và trả đường dẫn out_dir.

    Tạo đúng 1 thay đổi cấu hình, rồi gọi write_candidate_record(out_dir,
    proposal, before, after) với nội dung trước và sau của target_file để ghi
    diff cạnh out_dir và results/candidate.json. edit_prompt và add_skill thay
    hoặc tạo cả tệp, add_memory nối vào cuối memory.jsonl. Không sửa
    state.json: checksum memory do bước release tính lại, sửa ở đây sẽ thành
    tệp đổi thứ hai và bị guard từ chối. Giữ nguyên các tệp khác. Từ chối ghi đè thư mục
    ứng viên, skill trùng và thay đổi rỗng bằng ValueError. Lỗi đọc hoặc ghi
    có thể gây OSError. Ví dụ nối 3 dòng memory chỉ đổi 1 tệp và sinh 1 diff.

    Xem docs/GUIDE.md § CP3, docs/CONTRACTS.md § Proposer.
    """
    base_dir, out_dir = Path(base_dir), Path(out_dir)
    if out_dir.exists() or out_dir.is_symlink():
        raise ValueError("Thư mục ứng viên đã tồn tại")
    kind, target = proposal.change_type, proposal.target_file
    valid = {"edit_prompt": target == "system_prompt.md", "add_memory": target == "memory.jsonl",
             "add_skill": bool(re.fullmatch(r"skills/[\w-]+\.md", target))}
    if not valid.get(kind):
        raise ValueError("Loại thay đổi hoặc tệp đích không hợp lệ")
    if not isinstance(proposal.content, str) or not proposal.content.strip():
        raise ValueError("Thay đổi rỗng")

    base_target = base_dir / target
    if kind == "edit_prompt":
        before = _read_text(base_target)
        after = proposal.content.replace("\r\n", "\n")
        if after == before:
            raise ValueError("Thay đổi rỗng")
    elif kind == "add_skill":
        existing = {path.name.casefold() for path in (base_dir / "skills").glob("*")}
        if base_target.exists() or Path(target).name.casefold() in existing:
            raise ValueError("Skill đã tồn tại")
        before = ""
        after = proposal.content.replace("\r\n", "\n")
        if not after.endswith("\n"):
            after += "\n"
    else:
        lines = [line for line in proposal.content.replace("\r\n", "\n").split("\n") if line.strip()]
        if not 1 <= len(lines) <= 5:
            raise ValueError("Memory cần từ 1 đến 5 đối tượng JSON")
        for line in lines:
            if not isinstance(json.loads(line), dict):
                raise ValueError("Memory cần từ 1 đến 5 đối tượng JSON")
        before = _read_text(base_target) if base_target.is_file() else ""
        prefix = before if not before or before.endswith("\n") else before + "\n"
        after = prefix + "\n".join(lines) + "\n"

    out_dir.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(base_dir, out_dir)
    try:
        _write(out_dir / target, after)
        write_candidate_record(out_dir, proposal, before, after)
    except BaseException:
        shutil.rmtree(out_dir, ignore_errors=True)
        raise
    return out_dir
