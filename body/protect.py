"""What a recursive delete may never reach. Shared by the guard (hooks/guard.py) and scripts/safe_delete.py.

Two kinds of protection:

  sealed   nothing inside may be deleted recursively, and neither may anything that contains it:
           identity/, memory/, palace/, self/, private/, correspondence/ and .git of the home; the runtime;
           the old body; Claude Code's transcripts and its own temp; every clone's .git and .lake/packages;
           and Operator's own folders: Music, Documents, Pictures, Videos, Desktop, OneDrive.
  roots    the folder itself (or anything that contains it) may not be deleted, but what is inside may:
           drive roots, the profile and each folder directly in it, Temp, the home and each thing directly
           in it (except index/ and scratch_*), agent-repos and each clone.

So Temp/*, agent-scratch/*, agent-lanes/*, work/**/tmp, work/**/runs and the home's scratch_* folders are
all free to delete; their parents are not. A path is judged twice, as written and as it really resolves
(through junctions), because `rm -rf link/` with a trailing slash empties the junction's target
(without the slash all three shells unlink the junction and leave the target alone).
"""
from __future__ import annotations

import ntpath
import os

SEALED_IN_HOME = ("identity", "memory", "palace", "self", "private", "correspondence", ".git", "CLAUDE.md")
SEALED_IN_PROFILE = ("Music", "Documents", "Pictures", "Videos", "Desktop", "OneDrive")
FREE_IN_HOME = ("index",)          # derived, rebuilt nightly; scratch_* is free too


def norm(p: str) -> str:
    return ntpath.normcase(ntpath.normpath(str(p))).rstrip("\\") or "\\"


def under(p: str, root: str) -> bool:
    """p is root or inside it (both normalised)."""
    return p == root or p.startswith(root.rstrip("\\") + "\\")


def _children(d: str) -> list[str]:
    try:
        return [ntpath.join(d, n) for n in os.listdir(d)]
    except OSError:
        return []


class Protected:
    def __init__(self, home: str, runtime: str, repos: str, archive: str,
                 profile: str | None = None, temp: str | None = None):
        profile = profile or os.environ.get("USERPROFILE", r"C:\Users\user")
        temp = temp or os.environ.get("TEMP") or ntpath.join(profile, r"AppData\Local\Temp")
        if temp.startswith("/"):
            temp = ntpath.join(profile, r"AppData\Local\Temp")
        sealed = [ntpath.join(home, n) for n in SEALED_IN_HOME] + [
            ntpath.join(profile, n) for n in SEALED_IN_PROFILE] + [
            runtime, archive, ntpath.join(profile, ".claude", "projects"), ntpath.join(profile, ".local"),
            ntpath.join(temp, "claude"),
            r"C:\Windows", r"C:\Program Files", r"C:\Program Files (x86)", r"C:\ProgramData"]
        roots = [ntpath.dirname(profile), profile, ntpath.join(profile, "AppData", "Local"),
                 ntpath.join(profile, "AppData", "Roaming"), ntpath.join(profile, "AppData", "LocalLow"),
                 temp, home, repos]
        roots += _children(profile)
        for child in _children(home):
            name = ntpath.basename(child).lower()
            if name not in FREE_IN_HOME and not name.startswith("scratch"):
                roots.append(child)
        for clone in _children(repos):
            roots.append(clone)
            sealed += [ntpath.join(clone, ".git"), ntpath.join(clone, ".lake", "packages")]
        self.sealed = sorted({norm(p) for p in sealed})
        self.roots = sorted({norm(p) for p in roots} - set(self.sealed))

    @classmethod
    def from_env(cls) -> "Protected":
        e = os.environ
        return cls(e.get("AGENT_HOME", r"C:\Users\user\agent"), e.get("AGENT_RUNTIME", r"C:\Users\user\agent-runtime"),
                   e.get("AGENT_REPOS", r"C:\Users\user\agent-repos"), e.get("AGENT_ARCHIVE", r"C:\Users\user\old-runtime"))

    def refusal(self, path: str, glob: bool = False) -> str | None:
        """Why a recursive delete of `path` (or, with glob=True, of whatever a pattern under the directory
        `path` matches) must not run; None when it may."""
        p = norm(path)
        if len(p) <= 3 and p.endswith((":", ":\\")) or p == "\\":
            return f"{path} is a drive root"
        for s in self.sealed:
            if p == s:
                return f"{path} is protected"
            if under(p, s):
                return f"{s} is protected, and {path} is inside it"
            if under(s, p) and s != p:
                return f"{path} contains {s}, which is protected"
        for r in self.roots:
            if p == r and not glob:
                return f"{path} itself is protected (what is inside it is not)"
            if under(r, p) and r != p:
                return f"{path} contains {r}, which is protected"
        return None


def real(path: str, through_last: bool) -> str:
    """Where `path` really is. A path ending in a separator goes through its last component too, as
    `rm -rf link/` does; otherwise a link at the end is the link itself, which deletes remove harmlessly."""
    if through_last:
        return os.path.realpath(path)
    parent, name = ntpath.split(path.rstrip("\\/"))
    if not name:
        return os.path.realpath(path)
    return ntpath.join(os.path.realpath(parent), name)
