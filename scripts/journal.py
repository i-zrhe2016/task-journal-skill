"""Write one final task summary to a project's daily Markdown journal."""
import argparse
from contextlib import contextmanager
from datetime import datetime
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
import time

LABELS = {
    "background": "背景", "changes": "关键操作", "decision": "决策依据",
    "problem": "遇到的问题", "solution": "解决办法", "verification": "验证",
    "evidence": "证据", "lesson": "经验", "remaining": "遗留事项",
}
CASE_FIELDS = {"problem", "evidence", "decision", "lesson"}
CASE_ORDER = ("background", "problem", "evidence", "decision", "changes", "solution",
              "verification", "lesson", "remaining")
STATES = {"completed": "已完成", "failed": "失败", "cancelled": "已终止"}
REQUIRED = {"id", "title", "status", "changes", "verification"}
SENSITIVE = re.compile(
    r"-----BEGIN [^-]*PRIVATE KEY|(?:https?|ssh|postgres(?:ql)?|mysql|redis)://[^/\s]+@"
    r"|\b(?:Bearer|Basic)\s+[A-Za-z0-9._~+/-]{6,}|\b(?:sk-|gh[pousr]_|github_pat_)[\w-]{10,}"
    r"|(?:password|passwd|pwd|token|secret|api[-_ ]?key|cookie|authorization|密码|密钥|口令)"
    r"""["']?\s*(?:[:=：]|\s)\s*\S""", re.I)
START = "<!-- task-journal:begin -->"
END = "<!-- task-journal:end -->"
LEGACY_RULE = f"""{START}
## Task Journal

在主工程任务已完成、明确失败或明确终止时，最终回复前使用 $task-journal 归档一次。
等待确认、等待 CI、暂停、子任务结束、普通问答和日志自身变更均跳过。
遵守只读和文件范围限制。未安装该技能时提示缺失。不要自动提交或推送日志。
{END}
"""
RULE = LEGACY_RULE.replace("归档一次。", "判断一次，仅归档有证据且可复用的工程问题。")


def checked(entry):
    if not isinstance(entry, dict) or not REQUIRED <= entry.keys():
        raise ValueError("require id, title, status, changes and verification")
    if entry.keys() - REQUIRED - LABELS.keys():
        raise ValueError("unknown field")
    for key, value in entry.items():
        if not isinstance(value, str) or not value.strip() or not value.isprintable():
            raise ValueError("use nonempty single-line strings")
        if SENSITIVE.search(value) or "<" in value or "![" in value:
            raise ValueError("remove credentials, embedded HTML or images before writing")
        entry[key] = value.strip()
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,95}", entry["id"]):
        raise ValueError("invalid task id")
    if entry["status"] not in STATES:
        raise ValueError("not a terminal task")
    if entry["status"] != "completed" and "remaining" not in entry:
        raise ValueError("describe unfinished work in remaining")
    return entry


def safe(path):
    if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
        raise ValueError("refusing linked journal paths")
    return path


@contextmanager
def lock(folder):
    token = folder / ".task-journal.lock"
    for _ in range(100):
        try:
            token.mkdir()
            break
        except FileExistsError:
            time.sleep(0.05)
    else:
        raise ValueError("journal busy; check for active writers or stale lock")
    try:
        yield
    finally:
        token.rmdir()


def previous(path):
    safe(path)
    if not path.exists():
        return b""
    if not path.is_file():
        raise ValueError("not a regular file")
    data = path.read_bytes()
    data.decode("utf-8")
    return data


def append(path, old, text):
    sep = b"" if not old or old.endswith(b"\n\n") else (b"\n" if old.endswith(b"\n") else b"\n\n")
    new = old + sep + text.encode("utf-8")
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".journal-")
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(new)
            stream.flush()
            os.fsync(stream.fileno())
        if path.exists():
            os.chmod(tmp, stat.S_IMODE(path.stat().st_mode))
        if previous(path) != old:
            raise ValueError("concurrent edit; retry")
        os.replace(tmp, path)
        if path.read_bytes() != new:
            raise ValueError("readback mismatch")
    finally:
        Path(tmp).unlink(missing_ok=True)


def enable(root):
    path = root / "AGENTS.md"
    with lock(root):
        old = previous(path)
        text = old.decode("utf-8")
        if RULE.strip() in text or LEGACY_RULE.strip() in text:
            return "already-enabled", path
        if START in text or END in text or "$task-journal" in text:
            raise ValueError("existing task-journal rule; review manually")
        append(path, old, RULE)
    return "enabled", path


def record(root, entry, now, *, case=False):
    checked(entry)
    if case and not CASE_FIELDS <= entry.keys():
        raise ValueError("case requires problem, evidence, decision and lesson")
    marker = "<!-- task-journal " + entry["id"] + " -->"
    body = entry["title"] + " · " + STATES[entry["status"]] + "\n\n"
    if case:
        body = "【案例】" + body
    fields = CASE_ORDER if case else LABELS
    body += "".join(f"- **{LABELS[key]}**　{entry[key]}\n" for key in fields if key in entry)
    folder = root
    for part in ("docs", "journal"):
        folder = safe(folder / part)
        folder.mkdir(exist_ok=True)
    with lock(folder):
        for file in sorted(folder.glob("????-??-??.md"), reverse=True):
            text = previous(file).decode("utf-8").replace("\r\n", "\n")
            if marker in text:
                first = text.split(marker, 1)[1].lstrip("\n")
                if re.match(r"### \d\d:\d\d [+-]\d{4} · " + re.escape(body) + r"(?=\n|\Z)", first):
                    return "duplicate", file
                raise ValueError("task id conflict; inspect existing entry")
        day = now.date().isoformat()
        path = folder / (day + ".md")
        old = previous(path)
        header = "" if old else f"# 工程日志 · {day}\n\n"
        append(path, old, f"{header}{marker}\n### {now:%H:%M %z} · {body}")
    return "written", path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, required=True, help="existing project root")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--case", action="store_true", help="require evidence and a reusable lesson")
    mode.add_argument("--enable-project", action="store_true", help="append the opt-in AGENTS.md rule")
    args = parser.parse_args()
    try:
        root = args.project.resolve(strict=True)
        if not root.is_dir() or root == root.parent:
            raise ValueError("invalid project root")
        if args.enable_project:
            result, path = enable(root)
        else:
            data = json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))
            result, path = record(root, data, datetime.now().astimezone(), case=args.case)
        print(result, path.relative_to(root).as_posix())
    except (OSError, ValueError) as exc:
        print("task-journal:", exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
