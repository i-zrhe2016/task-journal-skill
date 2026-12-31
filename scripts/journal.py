"""Write one final task summary to a project's daily Markdown journal."""
import argparse
from contextlib import contextmanager
from datetime import datetime
import json
import os
from pathlib import Path
import re
import stat
import subprocess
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
PREVIOUS_RULE = LEGACY_RULE.replace("归档一次。", "判断一次，仅归档有证据且可复用的工程问题。")
RULE = PREVIOUS_RULE.replace("不要自动提交或推送日志。",
                             "将日志和根目录 README.md 索引一起提交到本地 Git，不自动推送。")
INDEX_START = "<!-- task-journal:index:begin -->"
INDEX_END = "<!-- task-journal:index:end -->"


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


def appended(old, text):
    nl = b"\r\n" if b"\r\n" in old else b"\n"
    sep = b"" if not old or old.endswith(nl * 2) else (nl if old.endswith(b"\n") else nl * 2)
    return old + sep + text.encode("utf-8")


def replace(path, old, new):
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


def git(root, *args, allowed=(0,)):
    result = subprocess.run(["git", *args], cwd=root, capture_output=True)
    if result.returncode not in allowed:
        raise ValueError(f"git {args[0]} failed; inspect Git status and hooks")
    return result.stdout.strip()


def save(root, changes, commit, message):
    changes = {p: pair for p, pair in changes.items() if pair[0] != pair[1]}
    if not changes:
        return
    paths = [p.relative_to(root).as_posix() for p in changes]
    if commit and (root / ".git").exists():
        overrides = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")
        if any(os.getenv(k) for k in overrides) or git(root, "rev-parse", "--show-prefix"):
            raise ValueError("use the Git worktree root without Git overrides")
        if (git(root, "status", "--porcelain", "--untracked-files=all", "--", *paths)
                or git(root, "check-ignore", "--", *paths, allowed=(0, 1))):
            raise ValueError("archive paths already changed or ignored; review before retry or use --no-commit")
    else:
        commit = False
    for path, (old, new) in changes.items():
        replace(path, old, new)
    if not commit:
        print("local files only; not committed", file=sys.stderr)
        return
    try:
        if any(previous(p) != new for p, (_, new) in changes.items()):
            raise ValueError("concurrent edit")
        git(root, "add", "--intent-to-add", "--", *paths)
        git(root, "commit", "--only", "-m", message, "--", *paths)
    except (ValueError, OSError) as exc:
        raise ValueError(f"files saved, not committed: {exc}; review {', '.join(paths)}") from exc
    print("commit", git(root, "rev-parse", "--short", "HEAD").decode("ascii"), file=sys.stderr)


def enable(root, *, commit=True):
    path = root / "AGENTS.md"
    with lock(root):
        old = previous(path)
        text = old.decode("utf-8")
        newline = "\r\n" if "\r\n" in text else "\n"
        rule = RULE.strip().replace("\n", newline)
        if START in text or END in text or "$task-journal" in text:
            if text.count(START) == text.count(END) == text.count("$task-journal") == 1:
                if rule in text:
                    return "already-enabled", path
                for legacy in (LEGACY_RULE, PREVIOUS_RULE):
                    block = legacy.strip().replace("\n", newline)
                    if block in text:
                        new = text.replace(block, rule).encode("utf-8")
                        save(root, {path: (old, new)}, commit, "docs: update task journal rule")
                        return "updated", path
            raise ValueError("existing task-journal rule; review manually")
        save(root, {path: (old, appended(old, rule + newline))}, commit, "docs: enable task journal")
    return "enabled", path


def indexed(old, logs):
    text = old.decode("utf-8")
    nl = "\r\n" if "\r\n" in text else "\n"
    rows = [INDEX_START, "## 工程日志", ""]
    for path in sorted(logs, reverse=True):
        titles = re.findall(r"^### \d\d:\d\d [+-]\d{4} · (.+?) · (?:已完成|失败|已终止)\r?$",
                            logs[path].decode("utf-8"), re.M)
        row = f"- [{path.stem}](docs/journal/{path.name})"
        if titles:
            row += " · " + "、".join(re.sub(r"([\\`*_{}\[\]<>~|&])", r"\\\1", t) for t in reversed(titles))
        rows.append(row)
    block = nl.join([*rows, INDEX_END])
    if INDEX_START not in text and INDEX_END not in text:
        return appended(old, block + nl)
    if (text.count(INDEX_START) != 1 or text.count(INDEX_END) != 1
            or text.index(INDEX_START) > text.index(INDEX_END)):
        raise ValueError("invalid README index markers; review manually")
    before, _, rest = text.partition(INDEX_START)
    return (before + block + rest.partition(INDEX_END)[2]).encode("utf-8")


def record(root, entry, now, *, case=False, commit=True):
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
        logs = {file: previous(file) for file in folder.glob("????-??-??.md")
                if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}\.md", file.name)}
        changes = {}
        for path, data in logs.items():
            text = data.decode("utf-8").replace("\r\n", "\n")
            if marker in text:
                first = text.split(marker, 1)[1].lstrip("\n")
                if not re.match(r"### \d\d:\d\d [+-]\d{4} · " + re.escape(body) + r"(?=\n|\Z)", first):
                    raise ValueError("task id conflict; inspect existing entry")
                result = "duplicate"
                break
        else:
            day = now.date().isoformat()
            path = folder / (day + ".md")
            old = logs.get(path, b"")
            header = "" if old else f"# 工程日志 · {day}\n\n"
            logs[path] = appended(old, f"{header}{marker}\n### {now:%H:%M %z} · {body}")
            changes[path] = (old, logs[path])
            result = "written"
        readme = root / "README.md"
        if commit and (root / ".git").exists():
            # Never publish titles from private or uncommitted historical files.
            dirty = git(root, "status", "--porcelain", "--untracked-files=all",
                        "--", "docs/journal/????-??-??.md")
            if dirty:
                raise ValueError("journal changes pending; review before committing or use --no-commit")
            tracked = set(git(root, "ls-files", "--", "docs/journal/????-??-??.md").splitlines())
            if result == "duplicate" and path.relative_to(root).as_posix().encode() not in tracked:
                raise ValueError("existing task is not tracked; review ignored journal")
            logs = {p: data for p, data in logs.items()
                    if p in changes or p.relative_to(root).as_posix().encode() in tracked}
        old = previous(readme)
        changes[readme] = (old, indexed(old, logs))
        save(root, changes, commit, f"docs: update task journal for {path.stem}")
    return result, path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, required=True, help="existing project root")
    parser.add_argument("--no-commit", action="store_true", help="write files without committing")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--case", action="store_true", help="require evidence and a reusable lesson")
    mode.add_argument("--enable-project", action="store_true", help="append the opt-in AGENTS.md rule")
    args = parser.parse_args()
    try:
        root = args.project.resolve(strict=True)
        if not root.is_dir() or root == root.parent:
            raise ValueError("invalid project root")
        if args.enable_project:
            result, path = enable(root, commit=not args.no_commit)
        else:
            data = json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))
            result, path = record(root, data, datetime.now().astimezone(), case=args.case, commit=not args.no_commit)
        print(result, path.relative_to(root).as_posix())
    except (OSError, ValueError) as exc:
        print("task-journal:", exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
