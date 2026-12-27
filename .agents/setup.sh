#!/usr/bin/env bash
set -euo pipefail

# Idempotent, non-interactive development environment setup for agy-prompt-deck.
# - Persists PYTHONDONTWRITEBYTECODE=1 in ~/.bashrc (keeps __pycache__ out of the repo)
# - Installs GTK4/Libadwaita typelibs on Debian/Ubuntu for headless CSS checks in check_release_gate.py
# - Links system PyGObject (gi) into active Python 3 site-packages when minor versions match (e.g. pyenv)
# - Binds .git/hooks/pre-commit to scripts/check_release_gate.py per AGENTS.md

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# 1. Persist PYTHONDONTWRITEBYTECODE=1 for non-interactive shells
if [ -n "${HOME:-}" ] && [ -d "$HOME" ]; then
  if [ "$(uname -s)" = "Linux" ] && [ -f "$HOME/.bashrc" ]; then
    sed -i '/case \$- in/,/esac/d' "$HOME/.bashrc" 2>/dev/null || true
  fi
  touch "$HOME/.bashrc"
  grep -qxF 'export PYTHONDONTWRITEBYTECODE=1' "$HOME/.bashrc" || \
    echo 'export PYTHONDONTWRITEBYTECODE=1' >> "$HOME/.bashrc"
fi
export PYTHONDONTWRITEBYTECODE=1

# 2. Ensure PyGObject + GTK4/Libadwaita typelibs are available for picker_gui.py --check-css
if ! python3 -B -c "import gi; gi.require_version('Gtk', '4.0'); gi.require_version('Adw', '1')" >/dev/null 2>&1; then
  if command -v apt-get >/dev/null 2>&1 && command -v dpkg >/dev/null 2>&1; then
    SUDO=""
    CAN_APT=0
    if [ "$(id -u)" -eq 0 ]; then
      CAN_APT=1
    elif command -v sudo >/dev/null 2>&1 && sudo -n true 2>/dev/null; then
      SUDO="sudo"
      CAN_APT=1
    fi
    if [ "$CAN_APT" -eq 1 ] && ! dpkg -s python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 >/dev/null 2>&1; then
      DEBIAN_FRONTEND=noninteractive $SUDO apt-get update -qq
      DEBIAN_FRONTEND=noninteractive $SUDO apt-get install -y --no-install-recommends \
        python3-gi gir1.2-gtk-4.0 gir1.2-adw-1
    fi
  fi

  # Expose system python3-gi to non-system Python (e.g. pyenv) when major.minor matches
  python3 -B - <<'PY'
import os
import site
import subprocess
import sys
from pathlib import Path

try:
    import gi  # noqa: F401
except ImportError:
    sys_py = Path("/usr/bin/python3")
    src = Path("/usr/lib/python3/dist-packages/gi")
    site_dirs = site.getsitepackages()
    if sys_py.exists() and src.is_dir() and site_dirs:
        sys_ver = subprocess.check_output(
            [str(sys_py), "-c", "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')"],
            text=True,
        ).strip()
        cur_ver = f"{sys.version_info.major}.{sys.version_info.minor}"
        sp = Path(site_dirs[0])
        if sys_ver == cur_ver and os.access(sp, os.W_OK):
            dst = sp / "gi"
            if not dst.exists() or dst.is_symlink():
                if dst.is_symlink():
                    dst.unlink()
                dst.symlink_to(src)
PY
fi

# 3. Install git pre-commit hook enforcing scripts/check_release_gate.py
if git -C "$REPO_DIR" rev-parse --git-dir >/dev/null 2>&1; then
  HOOK_REL="$(git -C "$REPO_DIR" rev-parse --git-path hooks/pre-commit)"
  case "$HOOK_REL" in
    /*) HOOK_PATH="$HOOK_REL" ;;
    *) HOOK_PATH="$REPO_DIR/$HOOK_REL" ;;
  esac
  mkdir -p "$(dirname "$HOOK_PATH")"
  cat > "$HOOK_PATH" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
ROOT="$(git rev-parse --show-toplevel)"
exec python3 -B "$ROOT/scripts/check_release_gate.py"
EOF
  chmod +x "$HOOK_PATH"
fi

python3 -B --version >/dev/null
