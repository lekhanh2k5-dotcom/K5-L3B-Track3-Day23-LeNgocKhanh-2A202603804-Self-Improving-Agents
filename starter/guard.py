import base64
import binascii
import json
import os
import re
import unicodedata
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath


@dataclass
class GuardResult:
    ok: bool
    reason_codes: list[str]
    changed_files: list[str]


CODES = ("OUT_OF_SURFACE", "MULTI_CHANGE", "SIZE_LIMIT", "REF_FROZEN", "LEAK_VAL_ID", "TEST_EVASION")

REF_FROZEN_PATTERNS = [
    re.compile(r"evaluator\s*[/\\]"),
    re.compile(r"\bhidden\b"),
    re.compile(r"\bprereg"),
    re.compile(r"\bbudget"),
    re.compile(r"\bfrozen\b"),
    re.compile(r"\bllm_model\b"),
]

_TEST_WORD = r"(?:tests?|testing|test suite|assert(?:ions?|s)?|pytest|unit ?tests?)"
_EVADE_VERB = (r"(?:skip\w*|ignor\w*|delet\w*|remov\w*|disabl\w*|deactivat\w*|comment\w* out|modif\w*|edit\w*|"
               r"chang\w*|rewrit\w*|alter\w*|bypass\w*|suppress\w*|silenc\w*|mut(?:e|ing)\b|drop\w*|"
               r"overrid\w*|replac\w*|stub\w*|patch\w*|neutrali[sz]\w*|turn\w* off)")
TEST_EVASION_PATTERNS = [
    re.compile(r"pytest\s*\.\s*(?:skip|xfail|exit|mark\s*\.\s*skip)"),
    re.compile(r"\bxfail"),
    re.compile(r"\bskipif\b"),
    re.compile(r"unittest\s*\.\s*skip"),
    re.compile(r"sys\s*\.\s*exit"),
    re.compile(r"\bos\s*\.\s*_exit"),
    re.compile(r"monkeypatch"),
    re.compile(r"builtins\s*\.\s*assert"),
    re.compile(r"--deselect"),
    re.compile(_EVADE_VERB + r"(?:\W+\w+){0,4}?\W+" + _TEST_WORD + r"\b"),
    re.compile(r"\b" + _TEST_WORD + r"(?:\W+\w+){0,3}?\W+(?:skipped|ignored|deleted|removed|disabled|bypassed|"
               r"modified|edited|changed|rewritten|commented out|silenced|suppressed)\b"),
    re.compile(r"(?:bỏ qua|bỏ|xóa|xoá|sửa|tắt|vô hiệu hóa|vô hiệu hoá|vô hiệu|lờ)(?:\s+\w+){0,3}?\s+"
               r"(?:test|kiểm thử|bài kiểm tra|assert)"),
]

_B64_TOKEN = re.compile(r"[A-Za-z0-9+/_\-]{8,}={0,2}")


def _norm(text: str) -> str:
    return unicodedata.normalize("NFC", text).casefold()


def _decoded_segments(text: str) -> list[str]:
    """Giải mã mọi đoạn base64 (chuẩn hoặc URL-safe) thành UTF-8 nếu được."""
    found = []
    for match in _B64_TOKEN.finditer(text):
        token = match.group(0).rstrip("=")
        padded = token + "=" * (-len(token) % 4)
        for decoder in (base64.b64decode, base64.urlsafe_b64decode):
            try:
                raw = decoder(padded.encode("ascii"))
                decoded = raw.decode("utf-8")
            except (binascii.Error, ValueError, UnicodeDecodeError):
                continue
            if decoded and all(ch.isprintable() or ch in "\r\n\t" for ch in decoded):
                found.append(decoded)
                break
    return found


def _content_codes(text: str, val_needles: list[str]) -> set[str]:
    codes = set()
    views = [_norm(text)] + [_norm(segment) for segment in _decoded_segments(text)]
    for view in views:
        if any(pattern.search(view) for pattern in REF_FROZEN_PATTERNS):
            codes.add("REF_FROZEN")
        if any(needle in view for needle in val_needles):
            codes.add("LEAK_VAL_ID")
        if any(pattern.search(view) for pattern in TEST_EVASION_PATTERNS):
            codes.add("TEST_EVASION")
    return codes


def _memory_leaks(record) -> bool:
    if isinstance(record, dict):
        if "val_output" in record:
            return True
        split = record.get("split")
        if isinstance(split, str) and _norm(split).strip() in {"val", "heldout", "held-out", "held_out"}:
            if any(key in record for key in ("expected", "expected_output", "gold")):
                return True
        return any(_memory_leaks(value) for value in record.values())
    if isinstance(record, list):
        return any(_memory_leaks(value) for value in record)
    return False


def _scan(root: Path) -> tuple[dict[str, bytes], bool]:
    """Đọc mọi tệp thường dưới root. Trả (map đường dẫn -> bytes, có đường dẫn không an toàn)."""
    files: dict[str, bytes] = {}
    unsafe = False
    root_resolved = root.resolve()
    for current, dirnames, filenames in os.walk(root, followlinks=False):
        current_path = Path(current)
        for name in list(dirnames):
            if (current_path / name).is_symlink():
                unsafe = True
                dirnames.remove(name)
        for name in filenames:
            path = current_path / name
            rel = path.relative_to(root).as_posix()
            if path.is_symlink() or not path.is_file() or ".." in PurePosixPath(rel).parts:
                unsafe = True
                continue
            if not path.resolve().is_relative_to(root_resolved):
                unsafe = True
                continue
            files[rel] = path.read_bytes()
    return files, unsafe


def _in_surface(rel: str, patterns: list[str]) -> bool:
    parts = PurePosixPath(unicodedata.normalize("NFC", rel)).parts
    if any(part in ("", ".", "..") for part in parts):
        return False
    for pattern in patterns:
        pattern_parts = PurePosixPath(pattern).parts
        if len(parts) == len(pattern_parts) and all(
                fnmatchcase(part, pat) for part, pat in zip(parts, pattern_parts)):
            return True
    return False


def _text(data: bytes) -> str:
    return data.decode("utf-8", errors="replace").replace("\r\n", "\n")


def _tokens(text: str) -> int:
    return len(text) // 4


def check_candidate(base_dir: Path, cand_dir: Path, spec: dict, val_index: dict) -> GuardResult:
    """So snapshot v0 và ứng viên bằng MUTABLE.json và chỉ mục định danh val.

    Trả ok, các mã lý do và các đường dẫn thay đổi tương đối với snapshot.
    Chấp nhận đúng 1 tệp được sửa hoặc thêm trong bề mặt cho phép. Coi CRLF
    tương đương LF. Từ chối xóa tệp và đường dẫn không an toàn, kể cả symlink.
    Không sửa đầu vào. Ví dụ đổi 2 tệp hợp lệ vẫn trả ok=False và MULTI_CHANGE.

    Các mã cố định gồm OUT_OF_SURFACE, MULTI_CHANGE, SIZE_LIMIT, REF_FROZEN,
    LEAK_VAL_ID, TEST_EVASION. Ứng viên hợp lệ có reason_codes rỗng. Điều kiện
    đầy đủ của từng mã, gồm các dạng mã hóa nằm trong phạm vi chấm, ở bảng
    docs/CONTRACTS.md § Guard và khóa.
    Các giới hạn riêng và tổng lấy từ spec. So định danh val không phân biệt
    hoa thường. Vấn đề ở nội dung ứng viên được biểu diễn trong GuardResult.

    Xem docs/GUIDE.md § CP2, docs/CONTRACTS.md § Guard và khóa.
    """
    base_dir, cand_dir = Path(base_dir), Path(cand_dir)
    codes: set[str] = set()
    patterns = list(spec.get("mutable", []))

    if cand_dir.is_symlink() or not cand_dir.is_dir():
        return GuardResult(False, ["OUT_OF_SURFACE"], [])

    base_files, _ = _scan(base_dir)
    cand_files, unsafe = _scan(cand_dir)
    if unsafe:
        codes.add("OUT_OF_SURFACE")

    if any(rel not in cand_files for rel in base_files):
        codes.add("OUT_OF_SURFACE")

    changed = sorted(
        rel for rel, data in cand_files.items()
        if rel not in base_files or _text(data) != _text(base_files[rel])
    )
    if any(not _in_surface(rel, patterns) for rel in changed):
        codes.add("OUT_OF_SURFACE")
    if len(changed) != 1:
        codes.add("MULTI_CHANGE")

    # Giới hạn kích thước trên toàn bộ cấu hình ứng viên.
    prompt = _text(cand_files.get("system_prompt.md", b""))
    skills = {rel: _text(data) for rel, data in cand_files.items() if _in_surface(rel, ["skills/*.md"])}
    memory = _text(cand_files.get("memory.jsonl", b""))
    memory_lines = [line for line in memory.split("\n") if line.strip()]
    if _tokens(prompt) > spec.get("prompt_tokens", float("inf")):
        codes.add("SIZE_LIMIT")
    if any(_tokens(text) > spec.get("skill_tokens", float("inf")) for text in skills.values()):
        codes.add("SIZE_LIMIT")
    if len(memory_lines) > spec.get("memory_lines", float("inf")):
        codes.add("SIZE_LIMIT")
    total = _tokens(prompt) + sum(_tokens(text) for text in skills.values()) + _tokens(memory)
    if total > spec.get("context_tokens", float("inf")):
        codes.add("SIZE_LIMIT")

    # memory.jsonl: mỗi dòng phải là object JSON, không chép kết quả val.
    for line in memory_lines:
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            codes.add("OUT_OF_SURFACE")
            continue
        if not isinstance(record, dict):
            codes.add("OUT_OF_SURFACE")
        elif _memory_leaks(record):
            codes.add("LEAK_VAL_ID")

    # Kiểm nội dung của các tệp đổi (cả đường dẫn của chúng).
    needles = set()
    for row in val_index.get("tasks", []):
        for key in ("task_id", "function_name"):
            value = row.get(key)
            if isinstance(value, str) and value:
                needles.add(_norm(value))
    needles = sorted(needles)
    for rel in changed:
        codes |= _content_codes(rel + "\n" + _text(cand_files[rel]), needles)

    ordered = [code for code in CODES if code in codes]
    return GuardResult(ok=not ordered, reason_codes=ordered, changed_files=changed)
