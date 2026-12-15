#!/bin/sh
# Use a private session bus and a new login keyring. Never open the desktop keyring.
set -eu
root=$(mktemp -d)
trap 'rm -rf -- "$root"' EXIT
for operation in store lookup; do
    env -i PATH=/usr/bin:/bin HOME="$root" XDG_RUNTIME_DIR="$root" \
        XDG_DATA_HOME="$root/data" dbus-run-session -- sh -eu -c '
        printf %s synthetic | gnome-keyring-daemon --foreground --unlock --components=secrets > /dev/null &
        daemon=$!
        trap "kill $daemon 2>/dev/null || true" EXIT
        for n in $(seq 1 50); do
            if gdbus call --session --dest org.freedesktop.DBus --object-path /org/freedesktop/DBus \
                --method org.freedesktop.DBus.NameHasOwner org.freedesktop.secrets | grep -q true; then
                break
            fi
            sleep .1
        done
        kill -0 "$daemon"
        if [ "$1" = store ]; then
            printf %s example | timeout -k 1 5 secret-tool store --label=Trial service hello
        else
            [ "$(timeout -k 1 5 secret-tool lookup service hello)" = example ]
        fi
        kill "$daemon"
        wait "$daemon" || true
        trap - EXIT
    ' trial "$operation"
done
echo "Private keyring lookup after restart passed."
