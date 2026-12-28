#!/usr/bin/env bash
set -euo pipefail

usage() {
    printf 'Usage: %s [--winit|--x11|--tty-udev] [Yui arguments...]\n' "${0##*/}"
}

backend=--winit
case ${1:-} in
    --winit|--x11|--tty-udev) backend=$1; shift ;;
    -h|--help) usage; exit 0 ;;
    --) shift ;;
esac

dreemurr_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
yui_main="$dreemurr_dir/../YuiHirasawa/launcher.py"

if [[ -z ${XDG_RUNTIME_DIR:-} || ! -d $XDG_RUNTIME_DIR ]]; then
    printf 'XDG_RUNTIME_DIR must point to your session runtime directory.\n' >&2
    exit 1
fi

if [[ -n ${DREEMURR_BIN:-} ]]; then
    compositor=$DREEMURR_BIN
else
    # Use a known target directory so the binary path matches the build.
    cargo build --release --manifest-path "$dreemurr_dir/Cargo.toml" --target-dir "$dreemurr_dir/target"
    compositor="$dreemurr_dir/target/release/dreemurr"
fi

socket_dir=$(mktemp -d "$XDG_RUNTIME_DIR/dreemurr.XXXXXX")
socket="$socket_dir/wayland"
compositor_pid=
yui_pid=

cleanup() {
    if [[ -n $yui_pid ]]; then kill "$yui_pid" 2>/dev/null || true; fi
    if [[ -n $compositor_pid ]]; then kill "$compositor_pid" 2>/dev/null || true; fi
    if [[ -n $yui_pid ]]; then wait "$yui_pid" 2>/dev/null || true; fi
    if [[ -n $compositor_pid ]]; then wait "$compositor_pid" 2>/dev/null || true; fi
    rm -f -- "$socket" "$socket.lock"
    rmdir -- "$socket_dir"
}

trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

# The host session may force software GL for apps. Let Mesa choose a GPU for Dreemurr.
compositor_env=(env -u LIBGL_ALWAYS_SOFTWARE)
if [[ ${DREEMURR_SOFTWARE_RENDERING:-} == 1 ]]; then
    compositor_env=(env LIBGL_ALWAYS_SOFTWARE=1)
fi
"${compositor_env[@]}" DREEMURR_WAYLAND_SOCKET="$socket" "$compositor" "$backend" &
compositor_pid=$!
for ((attempt = 0; attempt < 300; attempt++)); do
    if [[ -S $socket ]]; then break; fi
    if ! kill -0 "$compositor_pid" 2>/dev/null; then
        printf 'Dreemurr exited before creating its Wayland socket.\n' >&2
        exit 1
    fi
    sleep 0.1
done
if [[ ! -S $socket ]]; then
    printf 'Timed out waiting for the Dreemurr Wayland socket.\n' >&2
    exit 1
fi

env -u WAYLAND_SOCKET -u DISPLAY WAYLAND_DISPLAY="$socket" GDK_BACKEND=wayland \
    python3 "$yui_main" "$@" &
yui_pid=$!
wait -n "$compositor_pid" "$yui_pid"
