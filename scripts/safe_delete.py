"""Delete files and folders without ever following a junction or symlink.

    <python> <runtime>/scripts/safe_delete.py [--dry-run] PATH [PATH ...]

A link is unlinked and its target left alone, wherever it sits in the tree; that is what keeps a lane's
`.lake/packages` junction from taking the shared packages with it. Each PATH is refused if the guard protects
it (body/protect.py), judged as written and through any junction above it. Prints what was freed, how
many links were unlinked, and every error; exit 0 when everything asked for is gone, 1 on errors, 2 if
any PATH was refused. Long trees are fine: start it apart from the breath (wake_on says how) and wake on its pid.
"""
from __future__ import annotations

import os
import stat
import sys
from pathlib import Path

RUNTIME = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RUNTIME))

from body.protect import Protected, real  # noqa: E402


def _long(p: str) -> str:
    p = os.path.abspath(p)
    return p if os.name != "nt" or p.startswith("\\\\") else "\\\\?\\" + p


def _is_link(p: str) -> bool:
    return os.path.islink(p) or os.path.isjunction(p)


def _unlink(p: str, dry: bool) -> None:
    if dry:
        return
    if os.name == "nt" and os.path.isdir(p):
        os.rmdir(p)          # removes the link only
    else:
        os.unlink(p)


def _remove_file(p: str, dry: bool) -> None:
    if dry:
        return
    try:
        os.unlink(p)
    except PermissionError:
        os.chmod(p, stat.S_IWRITE)
        os.unlink(p)


def remove(path: str, dry: bool = False) -> dict:
    """Remove one path, links unlinked never followed. Returns {"bytes", "files", "links", "errors"}."""
    out = {"bytes": 0, "files": 0, "links": 0, "errors": []}
    top = _long(path)
    if _is_link(top):
        try:
            _unlink(top, dry)
            out["links"] += 1
        except OSError as e:
            out["errors"].append(f"{path}: {e}")
        return out
    if not os.path.isdir(top):
        try:
            out["bytes"] += os.path.getsize(top)
            _remove_file(top, dry)
            out["files"] += 1
        except OSError as e:
            out["errors"].append(f"{path}: {e}")
        return out
    stack, dirs = [top], []
    while stack:
        d = stack.pop()
        dirs.append(d)
        try:
            entries = list(os.scandir(d))
        except OSError as e:
            out["errors"].append(f"{d}: {e}")
            continue
        for e in entries:
            try:
                if e.is_symlink() or os.path.isjunction(e.path):
                    _unlink(e.path, dry)
                    out["links"] += 1
                elif e.is_dir(follow_symlinks=False):
                    stack.append(e.path)
                else:
                    out["bytes"] += e.stat(follow_symlinks=False).st_size
                    _remove_file(e.path, dry)
                    out["files"] += 1
            except OSError as err:
                out["errors"].append(f"{e.path}: {err}")
    if not dry:
        for d in reversed(dirs):          # deepest first
            try:
                os.rmdir(d)
            except OSError as e:
                out["errors"].append(f"{d}: {e}")
    return out


def main(argv: list[str]) -> int:
    dry = "--dry-run" in argv
    paths = [a for a in argv if a != "--dry-run"]
    if not paths:
        print(__doc__)
        return 2
    protected = Protected.from_env()
    refused = 0
    total = {"bytes": 0, "files": 0, "links": 0, "errors": []}
    for p in paths:
        p = os.path.abspath(p)
        why = protected.refusal(p) or protected.refusal(real(p, False))
        if why:
            print(f"REFUSED {p}: {why}")
            refused += 1
            continue
        if not os.path.lexists(p):
            print(f"absent  {p}")
            continue
        r = remove(p, dry)
        for k in ("bytes", "files", "links"):
            total[k] += r[k]
        total["errors"] += r["errors"]
        print(f"{'would remove' if dry else 'removed'} {p}: {r['bytes'] / 2**20:,.1f} MB in {r['files']:,} files, "
              f"{r['links']} link(s) unlinked, {len(r['errors'])} error(s)")
    for e in total["errors"][:20]:
        print(f"  error: {e}")
    if len(total["errors"]) > 20:
        print(f"  … {len(total['errors']) - 20} more errors")
    print(f"total: {total['bytes'] / 2**30:,.2f} GB, {total['files']:,} files, {total['links']} links, "
          f"{len(total['errors'])} errors, {refused} refused{' (dry run: nothing deleted)' if dry else ''}")
    return 2 if refused else (1 if total["errors"] else 0)


if __name__ == "__main__":
    if sys.argv[1:] in (["-h"], ["--help"]):
        sys.exit(print(__doc__))
    sys.exit(main(sys.argv[1:]))
