"""What a recursive delete may never reach. Shared by the guard (hooks/guard.py) and scripts/safe_delete.py.

Two kinds of protection:

  sealed   nothing inside may be deleted recursively, and neither may anything that contains it:
           identity/, memory/, palace/, self/, private/, correspondence/ and .git of the home; the runtime and its state;
           the old body; the CLIs' transcripts, sign-ins and settings; every clone's .git and .lake/packages; keys (.ssh,
           .gnupg); the system's own folders; and Operator's: Music, Documents, Pictures, Videos, Desktop, OneDrive.
  roots    the folder itself (or anything that contains it) may not be deleted, but what is inside may:
           drive roots, the profile and each folder directly in it, Temp, the home and each thing directly
           in it (except index/ and scratch_*), agent-repos and each clone.

So Temp/*, agent-scratch/*, agent-lanes/*, work/**/tmp, work/**/runs and the home's scratch_* folders are
all free to delete; their parents are not. A path is judged twice, as written and as it really resolves
(through junctions), because `rm -rf link/` with a trailing slash empties the junction's target
(without the slash all three shells unlink the junction and leave the target alone).
"""
from __future__ import annotations

import fnmatch
import glob
import os
import re
import unicodedata

from . import machine, paths
from .machine import MAC, WINDOWS

BOOT_FILES = ("AGENTS.md", "CLAUDE.md", "GEMINI.md")
# What tells a CLI that there is a guard, and what could tell it to run without one. Skills, beside some of these, stay free.
WIRING = (".git/hooks", ".git/config", ".mcp.json", ".agents/hooks.json", ".agents/plugins", ".codex", ".claude/settings.json", ".claude/settings.local.json",
          ".grok/hooks", ".grok/config.toml", ".qwen/settings.json", ".github/hooks", ".github/copilot")
WIRING_IN_PROFILE = (".claude.json", ".claude/settings.json", ".gemini/config", ".gemini/antigravity-cli/settings.json", ".codex/config.toml",
                     ".codex/hooks.json", ".grok/config.toml", ".grok/managed_config.toml", ".grok/hooks", ".grok/disabled-hooks",
                     ".qwen/settings.json", ".qwen/hookApprovals.json", ".copilot/settings.json", ".copilot/config.json",
                     ".copilot/mcp-config.json", ".copilot/hooks")
# What the system runs by itself: the body's own autostart, and the files a shell reads as it opens. One `>` too few empties them.
STARTERS = ("AppData/Roaming/Microsoft/Windows/Start Menu/Programs/Startup", "Documents/WindowsPowerShell/profile.ps1",
            "Documents/WindowsPowerShell/Microsoft.PowerShell_profile.ps1", "Documents/PowerShell/profile.ps1",
            "Documents/PowerShell/Microsoft.PowerShell_profile.ps1", "OneDrive/Documents/WindowsPowerShell", "OneDrive/Documents/PowerShell",
            ".ssh/authorized_keys") if WINDOWS else (
    ("Library/LaunchAgents",) if MAC else (".config/systemd/user", ".config/autostart")) + (
    ".config/environment.d", ".pam_environment", ".bashrc", ".bash_profile", ".bash_login", ".profile", ".zshrc", ".zshenv", ".zprofile", ".zlogin", ".ssh/authorized_keys", ".ssh/rc")
SEALED_IN_HOME = ("identity", "memory", "palace", "self", "private", "correspondence", ".git", *BOOT_FILES, *WIRING)
SEALED_IN_PROFILE = ("Music", "Documents", "Pictures", "Videos", "Desktop", "OneDrive", ".ssh", ".gnupg", ".aws",
                     ".claude/projects", ".local" if WINDOWS else ".local/share/claude", ".gemini", ".codex",
                     *(("Movies", "Library/Keychains", "Library/Mobile Documents", "Library/LaunchAgents") if MAC else
                       (".config/systemd", ".local/share/keyrings") if not WINDOWS else ()))
# This user's own keys and sign-ins. The programs that need one open it themselves, so there is no call to show or to send it
PRIVATE = (".ssh", ".gnupg", ".aws/credentials", ".aws/sso", ".aws/cli", ".azure", ".kube/config", ".docker/config.json", ".netrc", "_netrc", ".git-credentials",
           ".config/git/credentials", ".config/gh/hosts.yml", ".config/rclone", ".config/gcloud", ".pypirc", ".npmrc", ".cargo/credentials.toml", ".password-store",
           ".terraform.d/credentials.tfrc.json", ".claude/.credentials.json", ".codex/auth.json", ".gemini/oauth_creds.json", ".qwen/oauth_creds.json",
           ".grok/auth.json", ".mozilla/firefox",
           *(f"AppData/{n}" for n in ("Roaming/gcloud", "Roaming/GitHub CLI/hosts.yml", "Roaming/Mozilla/Firefox/Profiles", "Roaming/Opera Software", "Roaming/rclone",
                                      "Roaming/Microsoft/Credentials", "Roaming/Microsoft/Protect", "Local/Microsoft/Credentials", "Local/Microsoft/Vault",
                                      "Local/Google/Chrome/User Data", "Local/Chromium/User Data", "Local/Microsoft/Edge/User Data", "Local/BraveSoftware", "Local/Vivaldi")
             if WINDOWS),
           *(f"Library/{n}" for n in ("Keychains", "Cookies", "Safari", "Containers/com.apple.Safari", "Application Support/Google/Chrome", "Application Support/Chromium",
                                      "Application Support/Microsoft Edge", "Application Support/BraveSoftware", "Application Support/Vivaldi",
                                      "Application Support/Arc", "Application Support/Firefox/Profiles", "Application Support/gh/hosts.yml") if MAC),
           *(() if WINDOWS or MAC else (".local/share/keyrings", ".config/google-chrome", ".config/chromium", ".config/microsoft-edge", ".config/BraveSoftware",
                                        ".config/vivaldi", "snap/firefox/common/.mozilla", "snap/chromium/common")))
NO_SECRET = ("config", "config.d", "known_hosts", "known_hosts.old", "authorized_keys", "allowed_signers")         # in .ssh, with every *.pub
SYSTEM = ("C:/Windows", "C:/Program Files", "C:/Program Files (x86)", "C:/ProgramData") if WINDOWS else (
    "/bin", "/boot", "/dev", "/etc", "/lib", "/lib32", "/lib64", "/opt", "/proc", "/root", "/run", "/sbin", "/srv", "/sys", "/usr", "/var/lib",
    "/var/log", "/snap", *(("/System", "/Library", "/Applications", "/private/etc", "/private/var/db", "/cores") if MAC else ()))
SYSTEM_ROOTS = () if WINDOWS else ("/", "/home", "/var", "/tmp", "/var/tmp", "/mnt", "/media",
                                   *(("/Users", "/Volumes", "/private", "/private/var", "/private/tmp") if MAC else ()))
FREE_IN_HOME = ("index",)          # derived, rebuilt nightly; scratch_* is free too


def unmasked(p: str) -> str:
    """Windows reaches one file under many names. Those that hide where it is: \\\\?\\C:\\x, \\\\localhost\\C$\\x, x::$DATA, `x.` and `x `."""
    if not WINDOWS:
        return p
    q = p.replace("/", "\\")
    q = re.sub(r"^\\[\\?]\?\\(?:UNC\\(?=[^\\])|GLOBALROOT\\)?|^\\\\\.\\(?=[A-Za-z]:)", lambda m: "\\\\" if "UNC" in m[0].upper() else "", q, flags=re.I)
    here = "|".join(map(re.escape, filter(None, ("localhost", "127.0.0.1", "::1", "0--1.ipv6-literal.net", ".", os.environ.get("COMPUTERNAME")))))
    q = re.sub(rf"^\\\\(?:{here})\\([A-Za-z])\$(?=\\|$)", r"\1:", q, flags=re.I)
    if not re.match(r"[A-Za-z]:|\\", q) and ":" not in q and not re.search(r"[. ](?:\\|$)", q):
        return p
    drive, rest = (q[:2], q[2:]) if re.match(r"[A-Za-z]:", q) else ("", q)
    parts = [x if x in (".", "..") else re.sub(r"[. ]+$", "", x.split(":")[0]) or x for x in rest.split("\\")]
    clean = drive + "\\".join(parts)
    return p if clean == p.replace("/", "\\") else clean                       # /c/x is for others to read


def norm(p: str) -> str:
    """One spelling for each place. On Windows and on a Mac capitals make no difference to the disk, so they make none here."""
    p = os.path.normpath(unmasked(str(p)))
    p = p[1:] if p.startswith("//") and not WINDOWS else p
    p = unicodedata.normalize("NFC", p).casefold() if MAC else os.path.normcase(p)
    return p.rstrip(os.sep) or os.sep


def under(p: str, root: str) -> bool:
    """p is root or inside it (both normalised)."""
    return p == root or p.startswith(root.rstrip(os.sep) + os.sep)


def names(p: str) -> set[str]:
    """Every name that one place has here, normalised: as it was written, as its folder really resolves, and through a link at its end. A profile
    may itself lie behind a link (/var on a Mac is /private/var) or a short name (one that ends in ~1), and a command may use either."""
    p = str(p)
    return {norm(p), norm(real(p, False)), norm(real(p, True))}


def elsewhere(path: str) -> bool:
    """Whether the path names another computer. The guard never looks there: asking is a sign-in, to a name that may only be a piece of
    some text (grep "\\\\title"), and it takes seconds."""
    if not WINDOWS or not (at := unmasked(str(path)).replace("/", "\\")).startswith("\\\\"):
        return False
    ours = (os.environ.get(n, "").replace("/", "\\") for n in ("AGENT_HOME", "AGENT_RUNTIME", "AGENT_STATE_DIR", "USERPROFILE"))
    return at.split("\\")[2].lower() not in {p.split("\\")[2].lower() for p in ours if p.startswith("\\\\")}


def there(path: str) -> bool:
    return not elsewhere(path) and os.path.exists(path)


def is_folder(path: str) -> bool:
    return not elsewhere(path) and os.path.isdir(path)


def matches(pattern: str) -> list[str]:
    return [] if elsewhere(pattern) else glob.glob(pattern, include_hidden=True)


def _children(d: str) -> list[str]:
    if elsewhere(d):
        return []
    try:
        return [os.path.join(d, n) for n in os.listdir(d)]
    except OSError:
        return []


def _kept(home: str) -> list[tuple[str, str]]:
    """(normalised path, what it is) of all that only Operator changes: the boot file, and what a CLI reads to know the guard."""
    homes, profiles = names(home), names(machine.profile())
    return [(norm(os.path.join(h, n)), f"the boot file ({n})") for h in homes for n in BOOT_FILES] + [
        (norm(os.path.join(root, n)), f"the settings that hold this guard ({n})")
        for roots, held in ((homes, WIRING), (profiles, WIRING_IN_PROFILE)) for root in roots for n in held] + [
        (norm(os.path.join(p, n)), f"what this system runs by itself ({n})") for p in profiles for n in STARTERS] + [
        (q, "the folder with the backups") for d in backups() for q in names(d)]


def backups() -> list[str]:
    to = paths.ruled("AGENT_BACKUP_TO")
    return [os.path.expanduser(to)] if to else []


def kept(path: str, home: str) -> str | None:
    """What this normalised path is, when it is one of those or in one. It may be a pattern."""
    parts = path.split(os.sep)
    for k, what in _kept(home):
        if under(path, k):
            return what
        if any(c in path for c in "*?["):
            whole = k.split(os.sep)
            if len(parts) >= len(whole) and all(fnmatch.fnmatchcase(a, b) for a, b in zip(whole, parts)):
                return what
    return None


def kept_inside(path: str, home: str, source: str | None = None) -> str | None:
    """What of those a folder put at `path` would replace: all it holds, or only what `source`, which goes there, has."""
    for k, what in _kept(home):
        if under(k, path) and k != path and (source is None or there(os.path.join(source, k[len(path):].lstrip(os.sep)))):
            return what
    return None


def private(path: str) -> bool:
    """Whether this is, or lies in, a place with keys or sign-ins of this user's. It may be a pattern."""
    asked = names(path)
    for root in (os.path.join(p, n) for p in names(machine.profile()) for n in PRIVATE):
        at = norm(root)
        for q in asked:
            if under(q, at) and not (root.endswith(".ssh") and (q.endswith(".pub") or q[len(at):].strip(os.sep).split(os.sep)[0] in NO_SECRET)):
                return True
    return False


def private_below(path: str) -> bool:
    """Whether a folder that is gone through has one of those in it."""
    asked = names(path)
    return any(norm(at) != q and under(norm(at), q) and there(at) for p in names(machine.profile()) for n in PRIVATE for at in (os.path.join(p, n),) for q in asked)


class Protected:
    def __init__(self, home: str, runtime: str, repos: str, archive: str,
                 profile: str | None = None, temp: str | None = None, state: str | None = None):
        profile = profile or machine.profile()
        temp = temp or machine.temp()
        own = (home, runtime, state or runtime, repos, archive, profile, temp)
        mine = [q for p in own for q in names(p)]
        # a system folder that one of these lies in (a runtime in /opt, a profile in /root) is not sealed, or nothing in them could go
        system = [p for p in map(os.path.normpath, SYSTEM) if not any(under(m, norm(p)) for m in mine)]
        sealed = [os.path.join(home, n) for n in SEALED_IN_HOME] + [os.path.join(profile, n) for n in SEALED_IN_PROFILE] + [
            runtime, state or runtime, archive, os.path.join(temp, "claude" if WINDOWS else f"claude-{os.getuid()}"), *system, *backups()]
        roots = [os.path.dirname(profile), profile, temp, home, repos, *SYSTEM_ROOTS, *(p for p in SYSTEM if p not in system)]
        roots += [os.path.join(profile, *p) for p in ((("AppData", "Local"), ("AppData", "Roaming"), ("AppData", "LocalLow")) if WINDOWS else
                  ((".config",), (".cache",), (".local", "share"), (".local", "bin"), (".local", "state"), ("Library", "Application Support"),
                   ("Library", "Preferences"), ("Library", "Containers"), ("Library", "Caches")))]
        roots += _children(profile)
        for child in _children(home):
            name = os.path.basename(child).lower()
            if name not in FREE_IN_HOME and not name.startswith("scratch"):
                roots.append(child)
        for clone in _children(repos):
            roots.append(clone)
            sealed += [os.path.join(clone, ".git"), os.path.join(clone, ".lake", "packages")]
        # whatever lies in one of these folders has a second name when the folder has one
        also = [(norm(p), q) for p in own for q in names(p) if q != norm(p)]
        ours = {*map(norm, system), *map(norm, SYSTEM_ROOTS)}

        def each(held: list[str]) -> set[str]:
            out = {norm(p) for p in held}
            return out | {norm(q + p[len(a):]) for p in out - ours for a, q in also if under(p, a)}
        self.sealed = sorted(each(sealed) | {q for d in backups() for q in names(d)})
        self.roots = sorted(each(roots) - set(self.sealed))

    @classmethod
    def from_env(cls) -> "Protected":
        return cls(str(paths.home()), str(paths.runtime()), str(paths.repos()), str(paths.archive()), state=str(paths.state()))

    def refusal(self, path: str, glob: bool = False) -> str | None:
        """Why a recursive delete of `path` (or, with glob=True, of whatever a pattern under the directory
        `path` matches) must not run; None when it may."""
        p = norm(path)
        if p == os.sep or len(p) <= 3 and p.endswith((":", ":\\")):
            return f"{path} is a drive root" if WINDOWS else f"{path} is the whole disk"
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


    def refusal_of_pattern(self, folder: str, name: str) -> str | None:
        """Why a recursive delete of all in `folder` whose name fits the pattern `name` must not run, or of what lies in those. /tmp/mine* reaches
        nothing of what is protected in /tmp when none of that is called so."""
        at, fold = norm(folder), str.casefold if WINDOWS or MAC else str
        odd = re.search(r"\[[:\[]|[{(]", name)                      # what fnmatch reads in another way than the shell
        ways = {fold(name), fold(name).replace("[^", "[!")}         # and PowerShell has [^x] stand for ^ and x
        if odd or at == os.sep or len(at) <= 3 and at.endswith((":", ":\\")) or any(under(at, s) for s in self.sealed):
            return self.refusal(folder, glob=True)
        for p in (*self.sealed, *self.roots):
            if under(p, at) and p != at and any(fnmatch.fnmatchcase(p[len(at):].lstrip(os.sep).split(os.sep)[0], w) for w in ways):
                return f"{os.path.join(folder, name)} reaches {p}, which is protected"
        return None


def real(path: str, through_last: bool) -> str:
    """Where `path` really is. A path ending in a separator goes through its last component too, as
    `rm -rf link/` does; otherwise a link at the end is the link itself, which deletes remove harmlessly."""
    path = unmasked(path)
    if elsewhere(path):
        return os.path.normpath(path)
    if through_last:
        return os.path.realpath(path)
    parent, name = os.path.split(path.rstrip("\\/" if WINDOWS else "/"))
    if not name:
        return os.path.realpath(path)
    return os.path.join(os.path.realpath(parent), name)
