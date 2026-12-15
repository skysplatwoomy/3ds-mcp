#!/bin/sh
# Rebuild the POSIX targets with GCC's undefined behavior instrumentation.
set -eu
cd "$(dirname "$0")/.."
targets='sim build/telemetry-test build/installer-test'
if [ -e build/payload.h ]; then targets="$targets build/selector-test"; fi
restore_native_build() {
    make -B $targets
}
trap restore_native_build EXIT
export UBSAN_OPTIONS=halt_on_error=1:print_stacktrace=1
make -B CFLAGS='-O1 -g -fsanitize=undefined,bounds-strict,object-size -fstack-protector-strong -D_FORTIFY_SOURCE=2 -fno-omit-frame-pointer -no-pie' $targets
"${PYTHON:-.venv/bin/python}" -m pytest -q -W error::DeprecationWarning "$@"
