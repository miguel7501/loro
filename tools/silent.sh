#!/usr/bin/env bash
# Run a command with its sound sent to a separate, silent sound server (PipeWire), for example:
#   tools/silent.sh uv run loro --no-mic
#   tools/silent.sh uv run python tools/check_sound.py
# Everything it creates is gone when the command ends.
set -euo pipefail
port=${SILENT_PORT:-47130}
dir=$(mktemp -d)
sed "s|\"unix:native\"|\"tcp:127.0.0.1:$port\"|" /usr/share/pipewire/pipewire-pulse.conf > "$dir/pulse.conf"
grep -q "127.0.0.1:$port" "$dir/pulse.conf" || { echo "unexpected PipeWire config" >&2; exit 1; }
PULSE_RUNTIME_PATH=$dir pipewire-pulse -c "$dir/pulse.conf" > "$dir/log" 2>&1 &
server=$!
trap 'kill $server 2>/dev/null || true; rm -r "$dir"' EXIT
export PULSE_SERVER=tcp:127.0.0.1:$port PULSE_SINK=loro_silent_$$
for _ in $(seq 50); do pactl info > /dev/null 2>&1 && break; sleep 0.1; done
pactl load-module module-null-sink "sink_name=$PULSE_SINK" > /dev/null
"$@"
