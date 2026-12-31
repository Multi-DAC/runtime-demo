#!/bin/sh
# Finds Python 3.12 or newer, and starts scripts/setup.py with it.   sh setup.sh
cd "$(dirname "$0")" || exit 1
for p in python3.12 python3.13 python3.14 python3 python; do
    if command -v "$p" >/dev/null 2>&1 && "$p" -c 'import sys; sys.exit(sys.version_info < (3, 12))' 2>/dev/null; then
        exec "$p" scripts/setup.py "$@"
    fi
done
echo "Python 3.12 or newer is needed, and it is not here."
case "$(uname -s)" in
    Darwin) echo "  brew install python@3.12        or https://www.python.org/downloads/" ;;
    *)      echo "  Debian, Ubuntu:  sudo apt install python3 python3-venv      Fedora:  sudo dnf install python3" ;;
esac
exit 1
