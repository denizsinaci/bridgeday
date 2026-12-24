#!/bin/sh
# Installs bridgeday together with its own Python and opens the web UI.
# macOS, no administrator rights needed. In Terminal:
#
#   curl -fsSL https://raw.githubusercontent.com/denizsinaci/bridgeday/main/install.sh | sh
#
# Everything goes into ~/Library/Application Support/bridgeday, plus a "bridgeday" file on the desktop
# that opens the UI again. Run this again to update. To uninstall, delete the folder and the file.
#
# For tests: BRIDGEDAY_SOURCE installs from another place, BRIDGEDAY_INSTALL_ONLY=1 does not open it.

set -eu

fail() {
    echo "bridgeday: $1" >&2
    exit 1
}

# In a function, so that nothing runs if the download of this script is cut off.
main() {
    [ "$(uname -s)" = Darwin ] ||
        fail "this script is for macOS. For other systems see https://github.com/denizsinaci/bridgeday#install"

    app="$HOME/Library/Application Support/bridgeday"
    uv="$app/uv/uv"
    python="$app/venv/bin/python"
    source="${BRIDGEDAY_SOURCE:-https://github.com/denizsinaci/bridgeday/archive/refs/heads/main.zip}"

    # Keep uv and Python inside $app: no PATH or shell profile changes.
    export UV_UNMANAGED_INSTALL="$app/uv" UV_PYTHON_INSTALL_DIR="$app/python"
    export UV_PYTHON_INSTALL_BIN=0 UV_NO_CONFIG=1 UV_NO_CACHE=1

    echo "Installing bridgeday. This takes a minute or two the first time."

    if [ ! -x "$uv" ]; then
        curl -fsSL https://astral.sh/uv/install.sh | sh || true
        [ -x "$uv" ] || fail "uv could not be downloaded. Check your internet connection and try again."
    fi
    if [ ! -x "$python" ]; then
        "$uv" venv --clear --managed-python --python 3.13 "$app/venv" ||
            fail "Python could not be installed. The reason is shown above."
    fi
    "$uv" pip install --python "$python" --upgrade --reinstall-package bridgeday "bridgeday @ $source" ||
        fail "the installation failed. The reason is shown above."

    launcher="$HOME/Desktop/bridgeday.command"
    cat >"$launcher" <<'EOF'
#!/bin/sh
exec "$HOME/Library/Application Support/bridgeday/venv/bin/python" -I -m bridgeday.cli ui "$@"
EOF
    chmod +x "$launcher"

    echo
    echo "bridgeday is installed. Next time, double-click \"bridgeday\" on your desktop."
    [ -n "${BRIDGEDAY_INSTALL_ONLY:-}" ] || exec "$python" -I -m bridgeday.cli ui
}

main
