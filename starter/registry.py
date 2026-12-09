import shutil
import tempfile
from pathlib import Path

# Giữ nguyên tên smoke ở mức module: test thay hàm này bằng bản giả.
# Cho sẵn thêm: harness.registry_ops.snapshot(registry_dir, version) kiểm schema
# state, checksum memory và manifest <version>.sha256.json; harness.contracts có
# file_hash, tree_hash, write_json, atomic_text; tools.lock có verify.
from harness.contracts import atomic_text, file_hash, read_json, tree_hash, write_json
from harness.registry_ops import ReleaseBlocked, smoke, smoke_label, snapshot

SMOKE_REQUIRED = 3


def _run_smoke(*args) -> dict:
    try:
        result = smoke(*args)
    except ReleaseBlocked:
        raise
    except Exception as exc:  # noqa: BLE001 - mọi lỗi smoke đều chặn việc đổi ACTIVE
        raise ReleaseBlocked(f"Smoke lỗi: {exc}") from exc
    if (not isinstance(result, dict) or result.get("passed") != SMOKE_REQUIRED
            or result.get("total") != SMOKE_REQUIRED):
        raise ReleaseBlocked(f"Smoke chưa đạt {SMOKE_REQUIRED}/{SMOKE_REQUIRED}: {smoke_label(result)}")
    return result


def _active(registry: Path) -> str | None:
    path = registry / "ACTIVE"
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return None


def release(version: str, gate_report: Path, lock: Path, approve: bool) -> dict:
    """Nhận phiên bản v1, đường dẫn biên bản gate, lock và phê duyệt tường minh.

    lock là <workspace>/results/lock.json, vì vậy workspace = lock.parent.parent
    và registry = workspace/"versions". Trình tự:

    1. Chặn khi approve khác True hoặc version khác "v1".
    2. tools.lock.verify(workspace, lock) xác minh ứng viên và PREREG còn khớp.
    3. Biên bản gate phải ACCEPT, exit_code 0, lock_hash bằng file_hash(lock),
       cand_hash và prereg_hash khớp lock.
    4. Chép candidates/<tên trong lock> sang thư mục tạm, ghi lại
       state.json.memory_sha256 = file_hash(memory.jsonl).
    5. smoke(thư mục tạm, workspace) trả {"passed": 3, "total": 3} mới đi tiếp.
    6. Tạo versions/v1 (đã có mà tree_hash khác thì chặn), ghi
       versions/v1.sha256.json = {"snapshot_hash": ...}, rồi atomic_text ACTIVE.

    Trả {"active": "v1", "smoke": "3/3", "snapshot_hash": ...}; smoke là chuỗi
    do smoke_label tạo. Mọi điều kiện không đạt ném ReleaseBlocked và giữ
    ACTIVE. Ví dụ smoke 2/3 chặn phát hành v1.

    Xem docs/GUIDE.md § CP5, docs/CONTRACTS.md § Registry.
    """
    from tools import lock as candidate_lock

    if approve is not True:
        raise ReleaseBlocked("Cần phê duyệt tường minh (--approve)")
    if version != "v1":
        raise ReleaseBlocked("Chỉ release được v1")
    lock = Path(lock)
    workspace = lock.parent.parent
    registry = workspace / "versions"

    try:
        report = read_json(gate_report)
    except (OSError, ValueError) as exc:
        raise ReleaseBlocked("Không đọc được biên bản gate") from exc
    if not isinstance(report, dict) or report.get("decision") != "ACCEPT" or report.get("exit_code") != 0:
        raise ReleaseBlocked("Gate chưa ACCEPT")
    try:
        locked = candidate_lock.verify(workspace, lock)
        lock_hash = file_hash(lock)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ReleaseBlocked(f"Ứng viên hoặc PREREG khác lúc khóa: {exc}") from exc
    if report.get("lock_hash") != lock_hash:
        raise ReleaseBlocked("lock_hash của gate không khớp tệp khóa")
    if report.get("cand_hash") != locked.get("cand_hash") or report.get("prereg_hash") != locked.get("prereg_hash"):
        raise ReleaseBlocked("cand_hash hoặc prereg_hash của gate không khớp khóa")

    try:
        candidate = candidate_lock.candidate_path(workspace, locked["candidate"])
    except (KeyError, ValueError) as exc:
        raise ReleaseBlocked("Đường dẫn ứng viên không hợp lệ") from exc

    registry.mkdir(parents=True, exist_ok=True)
    staging_root = Path(tempfile.mkdtemp(prefix=".release-", dir=registry))
    try:
        staged = staging_root / version
        shutil.copytree(candidate, staged, symlinks=True)
        state = read_json(staged / "state.json")
        state["memory_sha256"] = file_hash(staged / "memory.jsonl")
        write_json(staged / "state.json", state)
        _run_smoke(staged, workspace)
        snapshot_hash = tree_hash(staged)

        target = registry / version
        if target.exists() or target.is_symlink():
            if target.is_symlink() or not target.is_dir() or tree_hash(target) != snapshot_hash:
                raise ReleaseBlocked("versions/v1 đã tồn tại với nội dung khác")
        else:
            staged.rename(target)
        write_json(registry / f"{version}.sha256.json", {"snapshot_hash": snapshot_hash})
        snapshot(registry, version)
        atomic_text(registry / "ACTIVE", version + "\n")
    except ReleaseBlocked:
        raise
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ReleaseBlocked(f"Release lỗi: {exc}") from exc
    finally:
        shutil.rmtree(staging_root, ignore_errors=True)
    return {"active": version, "smoke": smoke_label({"passed": SMOKE_REQUIRED, "total": SMOKE_REQUIRED}),
            "snapshot_hash": snapshot_hash}


def rollback(to: str, registry_dir: Path) -> dict:
    """Nhận phiên bản đích và thư mục registry, trả biên bản khôi phục.

    snapshot(registry_dir, to) kiểm snapshot và state trước, sau đó
    smoke(đường dẫn snapshot) phải đạt, cuối cùng mới đổi ACTIVE nguyên tử bằng
    atomic_text. registry_dir có thể là bản nháp ngoài versions/, smoke mặc
    định lấy tác vụ từ workspace của lab. Trả active, smoke (chuỗi "3/3"),
    state_restored, state_sha256 (file_hash của state.json), memory_sha256
    (giá trị trong state). Nếu ACTIVE đã đúng đích, không ghi lại con trỏ và
    trả cùng biên bản. Snapshot thiếu, lỗi schema hoặc smoke trượt gây
    ReleaseBlocked. Ví dụ v1 về v0 cho active="v0", state_restored=True.

    Xem docs/GUIDE.md § CP5, docs/CONTRACTS.md § Registry.
    """
    registry = Path(registry_dir)
    path, state = snapshot(registry, to)
    result = _run_smoke(path)
    try:
        state_sha256 = file_hash(path / "state.json")
        if _active(registry) != to:
            atomic_text(registry / "ACTIVE", to + "\n")
    except OSError as exc:
        raise ReleaseBlocked(f"Không đổi được ACTIVE: {exc}") from exc
    restored = _active(registry) == to
    return {"active": to, "smoke": smoke_label(result), "state_restored": restored,
            "state_sha256": state_sha256, "memory_sha256": state["memory_sha256"]}
