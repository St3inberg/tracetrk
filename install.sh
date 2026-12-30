#!/usr/bin/env bash
# Install tracetrk as a user command and make sure ~/.local/bin stays on
# PATH in future terminals. pip --user drops the `tracetrk` script in
# ~/.local/bin; if that directory is not on PATH (or only exported for one
# session), the command vanishes as soon as a new terminal is opened.
set -euo pipefail
cd "$(dirname "$0")"

PYTHON_BIN="${PYTHON_BIN:-python3}"

if ! "$PYTHON_BIN" -m pip install --user .; then
    echo "pip install failed. If your Python is 'externally managed', install" >&2
    echo "with pipx instead (pipx install .) or into a virtualenv." >&2
    exit 1
fi

# Idempotent PATH guard for POSIX-style shells (bash, zsh, sh).
MARKER="# tracetrk installer: user pip installs live in ~/.local/bin"
GUARD='case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) export PATH="$HOME/.local/bin:$PATH" ;; esac'

ensure_in_file() {
    local file="$1"
    mkdir -p "$(dirname "$file")"
    touch "$file"
    if ! grep -qF "$MARKER" "$file"; then
        printf '\n%s\n%s\n' "$MARKER" "$GUARD" >> "$file"
        echo "added ~/.local/bin to PATH in $file"
    fi
}

ensure_in_file "$HOME/.bashrc"
ensure_in_file "$HOME/.zshrc"
ensure_in_file "$HOME/.profile"

if [ -d "$HOME/.config/fish" ]; then
    fish_add_path --global "$HOME/.local/bin" 2>/dev/null || true
    echo "added ~/.local/bin to PATH for fish"
fi

export PATH="$HOME/.local/bin:$PATH"

found=""
for shell in "sh -l" "bash -l"; do
    # shellcheck disable=SC2086
    if found_path="$(env -i HOME="$HOME" USER="${USER:-}" $shell -c 'command -v tracetrk' 2>/dev/null)"; then
        found="$found_path"
        break
    fi
done

if [ -n "$found" ]; then
    echo "tracetrk installed: $found"
    echo "Open a new terminal and just type: tracetrk"
else
    echo "WARNING: tracetrk is in ~/.local/bin but a fresh login shell did not find it." >&2
    echo "Add ~/.local/bin to your PATH (see README) and reopen the terminal." >&2
fi
