#!/bin/bash
# Builds liblouis and its Python bindings into Linda's private module directory.
#
# Distributions ship liblouis 3.33 (Debian 13, Fedora 43, Arch), whose Python
# bindings have no getTableInfo: every braille table then falls back to the
# interface language. liblouis 3.35 added it, with the lou_freeTable* functions
# the bindings call. This script builds a recent liblouis, its bindings, and
# installs both under the private directory, the bindings loading the private
# library by absolute path.
#
# Usage: liblouis-private.sh WORK_DIR PRIVATE_DIR PYTHON [VERSION]
#
# It runs inside a container of the distribution (the build dependencies are
# installed by the caller's packaging script) and reuses an earlier build in
# WORK_DIR.
set -euo pipefail

WORK="$1"
PRIVATE="$2"
PY="$3"
VERSION="${4:-3.40.0}"
BUILD="$WORK/liblouis-$VERSION"

log() { printf '== %s\n' "$*"; }

if [ ! -f "$BUILD/liblouis/.libs/liblouis.so.20" ]; then
  log "compilando o liblouis $VERSION"
  mkdir -p "$WORK"
  if [ ! -d "$BUILD" ]; then
    (cd "$WORK" && curl -fsSLO "https://github.com/liblouis/liblouis/releases/download/v$VERSION/liblouis-$VERSION.tar.gz" \
      && tar xzf "liblouis-$VERSION.tar.gz")
  fi
  (cd "$BUILD" && ./configure --prefix=/usr --disable-static >/dev/null \
    && make -j"$(nproc)" >/dev/null)
else
  log "reaproveitando o liblouis $VERSION compilado em $BUILD"
fi

rm -rf "$WORK/louis-py" "$WORK/louis-wheel"
mkdir -p "$WORK/louis-py" "$WORK/louis-wheel"
(cd "$BUILD/python" && \
  "$PY" -m pip wheel --no-deps --no-build-isolation -w "$WORK/louis-wheel" . >/dev/null)
"$PY" -m pip install --break-system-packages --ignore-installed -q \
  --target "$WORK/louis-py" "$WORK"/louis-wheel/louis-*.whl
cp "$BUILD"/liblouis/.libs/liblouis.so.20.* "$WORK/louis-py/liblouis.so.20"
# the bindings load the private library, not the system's
sed -i "s|_loader\[\"liblouis.so.20\"\]|_loader[\"$PRIVATE/liblouis.so.20\"]|" \
  "$WORK/louis-py/louis/__init__.py"
mkdir -p "$PRIVATE"
cp -a "$WORK/louis-py/." "$PRIVATE/"
PYTHONPATH="$PRIVATE" "$PY" -c \
  "import louis; assert hasattr(louis, 'getTableInfo'); print('louis', louis.version())"
