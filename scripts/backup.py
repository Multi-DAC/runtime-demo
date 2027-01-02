"""One file with all that the agent is: its home, the body's state, the settings and the keys. Locked with a passphrase.

    python scripts/backup.py                            writes one into AGENT_BACKUP_TO, and keeps the newest AGENT_BACKUP_KEEP (14). What the
                                                        programs keep of its sessions goes there too, each once, as sessions-….backup, for good
    python scripts/backup.py --to FOLDER                the first of these into another folder: a second disk, one that is synced elsewhere
    python scripts/backup.py --check FILE               reads it all through, and says what is in it
    python scripts/backup.py --restore FILE --to FOLDER puts it all into a new folder, and says what to do next

The night makes one when AGENT_BACKUP_TO is set. The passphrase is AGENT_BACKUP_PASSPHRASE in the file with the keys. Keep it somewhere else
as well: without it nobody can open the file, and the one on this computer is gone when the computer is. body/backup.py does the work."""
from __future__ import annotations

import argparse
import getpass
import os
import sys
import zipfile
from pathlib import Path

RUNTIME = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RUNTIME))

from body import paths  # noqa: E402
from body.backup import SHORTEST, Trouble, look, nightly, restore, write  # noqa: E402


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--to", type=Path)
    ap.add_argument("--check", type=Path, metavar="FILE")
    ap.add_argument("--restore", type=Path, metavar="FILE")
    a = ap.parse_args()
    if os.environ.get("AGENT_BODY_BREATH"):
        print("This is Operator's to run: the keys are in it.")
        return 2
    paths.load_env()
    src, usual = a.check or a.restore, paths.ruled("AGENT_BACKUP_TO")
    try:
        if src and not src.is_file():
            raise Trouble(f"there is no {src}")
        if a.restore and not a.to:
            raise Trouble("say with --to which new folder it goes into")
        if not (src or a.to or usual):
            raise Trouble("say with --to where it goes, or set AGENT_BACKUP_TO")
        phrase = paths.get("AGENT_BACKUP_PASSPHRASE") or getpass.getpass("The backup's passphrase: ")
        if a.check:
            print(f"{look(a.check, phrase):,} files, all readable.")
        elif a.restore:
            print(restore(a.restore, phrase, a.to))
        else:
            if len(phrase) < SHORTEST:
                raise Trouble(f"a passphrase needs {SHORTEST} characters or more")
            print(write(a.to, phrase)[1] if a.to else nightly(phrase))
    except (Trouble, OSError, EOFError, zipfile.BadZipFile) as e:
        print(f"That did not work: {e or type(e).__name__}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
