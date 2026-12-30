#!/bin/sh
# Installs Printglot on macOS or Linux for the current user.  No root and no drivers.
#
#   scripts/install.sh                 install, start, and start again at every login
#   scripts/install.sh --local         the same, but only this computer can print
#   scripts/install.sh --uninstall     remove it (your list of printers is kept)
set -eu

here=$(cd "$(dirname "$0")/.." && pwd)
ready="$here/program"           # only in a download that brings its own Python
share=--share
remove=no
for arg in "$@"; do
    case $arg in
        --local) share= ;;
        --uninstall) remove=yes ;;
        *) echo "Unknown option: $arg" >&2; exit 2 ;;
    esac
done

system=$(uname -s)
case $system in
    Darwin) base="$HOME/Library/Application Support/Printglot"
            unit="$HOME/Library/LaunchAgents/io.github.printglot.plist" ;;
    *)      base="${XDG_DATA_HOME:-$HOME/.local/share}/printglot"
            unit="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user/printglot.service" ;;
esac
app="$base/app"
command_link="$HOME/.local/bin/printglot"

stop_service() {
    if [ "$system" = Darwin ]; then
        launchctl bootout "gui/$(id -u)" "$unit" 2>/dev/null || true
    elif command -v systemctl >/dev/null 2>&1; then
        systemctl --user disable --now printglot.service 2>/dev/null || true
    fi
}

if [ "$remove" = yes ]; then
    stop_service
    rm -f "$unit" "$command_link"
    rm -rf "$app" "$base/spool"
    echo "Printglot is removed. Your printers are still listed in $base/printers.json"
    exit 0
fi

make_folders() {
    mkdir -p "$base" "$(dirname "$command_link")" "$(dirname "$unit")"
}

if [ -x "$ready/printglot" ]; then
    stop_service
    make_folders
    rm -rf "$app"
    cp -R "$ready" "$app"
    if [ "$system" = Darwin ]; then
        # macOS marks what comes from a browser and will not start it unless Apple has checked it.  Whoever runs this
        # has decided to trust the download; only the copy that is installed here loses the mark.
        xattr -dr com.apple.quarantine "$app" 2>/dev/null || true
    fi
    program="$app/printglot"
else
    python=
    for try in python3 python3.14 python3.13 python3.12 python3.11 python3.10 python3.9; do
        if command -v "$try" >/dev/null 2>&1 && "$try" -c 'import sys; sys.exit(sys.version_info < (3, 9))' 2>/dev/null; then
            python=$try
            break
        fi
    done
    if [ -z "$python" ]; then
        echo "Printglot needs Python 3.9 or newer. Install it from https://www.python.org/downloads/ and run this again." >&2
        exit 1
    fi
    stop_service
    make_folders
    if [ -x "$app/printglot" ]; then rm -rf "$app"; fi
    if ! "$python" -m venv "$app"; then
        echo "On Debian and Ubuntu, first run: sudo apt install python3-venv" >&2
        exit 1
    fi
    "$app/bin/python" -m pip install --quiet --disable-pip-version-check --upgrade "$here"
    program="$app/bin/printglot"
fi
ln -sf "$program" "$command_link"

started=no
if [ "$system" = Darwin ]; then
    extra=
    [ -n "$share" ] && extra="<string>$share</string>"
    cat > "$unit" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>Label</key><string>io.github.printglot</string>
<key>ProgramArguments</key><array><string>$program</string><string>serve</string>$extra</array>
<key>RunAtLoad</key><true/>
<key>KeepAlive</key><true/>
</dict></plist>
PLIST
    for try in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15; do     # refused for as long as an earlier one is still stopping
        if launchctl bootstrap "gui/$(id -u)" "$unit" 2>/dev/null; then
            started=yes
            break
        fi
        sleep 1
    done
else
    cat > "$unit" <<UNIT
[Unit]
Description=Printglot print service

[Service]
ExecStart="$program" serve $share
Restart=on-failure
RestartSec=3
KillMode=mixed
NoNewPrivileges=yes

[Install]
WantedBy=default.target
UNIT
    if command -v systemctl >/dev/null 2>&1 && systemctl --user daemon-reload 2>/dev/null \
        && systemctl --user enable --now printglot.service 2>/dev/null; then
        started=yes
    fi
fi

echo
if [ "$started" = yes ]; then
    echo "Printglot is running, and starts again when you log in."
    if [ "$system" = Darwin ]; then
        echo "If the Mac asks whether Printglot or Python may find devices on your local network, allow it."
    fi
else
    echo "Printglot is installed, but this system did not start it. Start it with: $command_link serve $share"
fi
echo "Control page: http://localhost:8631"
echo "Command line: $command_link --help"
