#!/usr/bin/env sh
# Linux and macOS. This script writes only the checkout's private environment
# unless the operator asks to configure a particular MCP client file.
set -eu
cd "$(dirname "$0")"
root=$(pwd -P)
python=${PYTHON:-python3}
venv=${M3_VENV:-"$root/.venv"}
case "$venv" in /*) ;; *) venv="$root/$venv" ;; esac
install_target="$root"
editable=0
upgrade=0
client=""
workspace="$root"
while [ "$#" -gt 0 ]; do
    case "$1" in
        --update) upgrade=1; shift ;;
        --dev) editable=1; shift ;;
        --arm-tests) editable=2; shift ;;
        --client) client=${2:?Specify a client configuration path}; shift 2 ;;
        --workspace) workspace=${2:?Specify a workspace path}; shift 2 ;;
        *) echo "Usage: ./install.sh [--dev|--arm-tests] [--update] [--client PATH] [--workspace PATH]" >&2; exit 2 ;;
    esac
done
command -v "$python" >/dev/null 2>&1 || { echo "Install Python 3.10 or newer first." >&2; exit 1; }
"$python" -c 'import sys; sys.exit("Python 3.10+ required") if sys.version_info < (3,10) else None'
if [ -e "$venv" ] && [ ! -f "$venv/pyvenv.cfg" ]; then
    echo "Refusing to replace a non-venv directory at $venv" >&2
    exit 1
fi
set --
case "$editable" in
    1) install_target="$root[test]"; set -- --editable ;;
    2) install_target="$root[test,arm]"; set -- --editable ;;
esac
if [ "$upgrade" -eq 1 ]; then set -- --upgrade "$@"; fi
if command -v uv >/dev/null 2>&1; then
    if [ ! -x "$venv/bin/python" ]; then uv venv --python "$python" "$venv"; fi
    uv pip install --python "$venv/bin/python" "$@" "$install_target"
else
    if [ ! -x "$venv/bin/python" ]; then
        "$python" -m venv "$venv" || { echo "Install Python venv support or uv." >&2; exit 1; }
    fi
    "$venv/bin/python" -m pip install "$@" "$install_target"
fi
cli="$venv/bin/3ds-mcp"
"$cli" doctor --offline --workspace "$workspace"
if [ -n "$client" ]; then "$cli" configure "$client" --workspace "$workspace"; fi
if [ "$editable" -gt 0 ]; then
    printf 'To run the simulator, use make sim, then "%s" simulate --config build/sim.json\n' "$cli"
fi
printf '\nNext, run  "%s" pair --ip YOUR_CONSOLE_IP\n' "$cli"
printf 'For the stdio client entry, run  "%s" entry --workspace "%s"\n' "$cli" "$workspace"
