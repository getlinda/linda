#!/bin/bash
# Builds Linda's Debian packages on Debian 13 (trixie): the reader (linda) and the
# private wxPython 4.3.2 and detect-secrets modules it needs (linda-python).
#
# Run as root inside a container of that distribution: the script installs the
# build dependencies with apt, builds wxPython from its source distribution, builds
# Linda with Meson against the distribution's Python 3.13, and packs both .deb files.
#
#   docker run --rm -v "$PWD:/src" -v "$PWD/dist:/out" debian:trixie \
#       bash /src/packaging/debian/build.sh /out
#
# Output: linda-python_4.3.2-1_<arch>.deb and linda_<version>_<arch>.deb.
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
OUT="${1:-$SRC/dist}"
WORK="${LINDA_DEB_WORK:-/tmp/linda-debian-build}"
# The distribution's Python (Debian 13: 3.13, Ubuntu 26.04: 3.14); LINDA_PYTHON
# picks another one by path.
PY="${LINDA_PYTHON:-$(ls /usr/bin/python3.[0-9]* 2>/dev/null | grep -E '/python3\.[0-9]+$' | sort -V | tail -1 || true)}"
PY="${PY:-/usr/bin/python3}"
WX_SRC="${WX_BUILD:-$WORK/wx}/wxpython-4.3.2"
DS_SRC="$WORK/detect_secrets-1.5.0"
MAINTAINER="Linda contributors <https://github.com/getlinda/linda>"

log() { printf '== %s\n' "$*"; }

mkdir -p "$OUT" "$WORK"
export DEBIAN_FRONTEND=noninteractive
export PATH="$HOME/.cargo/bin:$PATH"

log "instalando as dependências de build (apt)"
apt-get update -qq
apt-get install -y -qq --no-install-recommends \
  ca-certificates curl git gettext pkg-config meson ninja-build xz-utils \
  dpkg-dev file binutils \
  libatspi2.0-dev libicu-dev liblouis-dev liblouis-data libespeak-ng-dev \
  libpipewire-0.3-dev clang libclang-dev \
  python3 python3-dev python3-pip \
  python3-configobj python3-cryptography python3-pyphen \
  python3-regex python3-requests python3-schedule python3-serial \
  python3-xlib python3-gi \
  gir1.2-atspi-2.0 gir1.2-gtk-3.0 python3-louis \
  g++ make libgtk-3-dev libglu1-mesa-dev libgstreamer1.0-dev \
  libgstreamer-plugins-base1.0-dev libsm-dev libxinerama-dev libxtst-dev \
  libxxf86vm-dev libexpat1-dev libgbm-dev libjpeg-dev libnotify-dev \
  libpng-dev libtiff-dev libwebp-dev libpcre2-dev libsdl2-dev \
  libwayland-dev wayland-protocols xvfb libxkbcommon-dev libxkbcommon-x11-dev \
  libx11-dev libcairo2-dev libgdk-pixbuf-2.0-dev libxss-dev \
  python3-numpy python3-pil python3-yaml python3-setuptools python3-six cython3 \
  libgirepository1.0-dev patchelf \
  $(apt-cache show libgirepository-2.0-dev >/dev/null 2>&1 && echo libgirepository-2.0-dev) \
  m4 autoconf automake libtool liblouis-data python3-brlapi

if [ ! -x "$PY" ]; then
  echo "build.sh: error: $PY is not an interpreter; install python3 or name one with LINDA_PYTHON" >&2
  exit 1
fi

# O Linda exige Python 3.13+ e algumas releases (Ubuntu 24.04, 22.04, 20.04)
# só têm 3.12 ou menos. Aí o próprio build compila o 3.13 (do python.org).
if ! "$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 13) else 1)'; then
  log "o Python do sistema é antigo ($("$PY" --version 2>&1)); compilando o Python 3.13"
  PY313="$WORK/python313"
  if [ ! -x "$PY313/bin/python3" ]; then
    apt-get install -y -qq --no-install-recommends \
      build-essential zlib1g-dev libssl-dev libbz2-dev libreadline-dev \
      libsqlite3-dev libffi-dev liblzma-dev tk-dev uuid-dev wget >/dev/null
    (mkdir -p "$WORK/py313-src" && cd "$WORK/py313-src" \
      && curl -fsSLO https://www.python.org/ftp/python/3.13.9/Python-3.13.9.tgz \
      && tar xzf Python-3.13.9.tgz \
      && cd Python-3.13.9 \
      && ./configure --prefix="$PY313" --enable-shared --with-ensurepip=install \
           LDFLAGS="-Wl,-rpath,$PY313/lib" >/dev/null \
      && make -j"$(nproc)" >/dev/null 2>&1 \
      && make install >/dev/null)
  fi
  if [ ! -x "$PY313/bin/python3" ]; then
    echo "build.sh: error: não consegui compilar o Python 3.13" >&2
    exit 1
  fi
  PY="$PY313/bin/python3"
  log "usando o Python compilado: $("$PY" --version 2>&1)"
fi

ATSPI_RT="libatspi2.0-0t64"
if ! apt-cache show "$ATSPI_RT" >/dev/null 2>&1 && apt-cache show libatspi2.0-0 >/dev/null 2>&1; then
  ATSPI_RT="libatspi2.0-0"
fi
ARCH="$(dpkg --print-architecture)"
MULTIARCH="$(dpkg-architecture -qDEB_HOST_MULTIARCH)"
PRIVATE="/usr/lib/$MULTIARCH/linda/python"
ESPEAK_DATA="/usr/lib/$MULTIARCH/espeak-ng-data"

# The distribution's liblouis (3.33 on Debian 13 and Fedora) has no
# lou_freeTableInfo, so its Python bindings have no getTableInfo and every
# braille table falls back to the interface language. Build liblouis 3.40 and
# its bindings into the private directory instead.
LOUIS_VERSION="3.40.0"

# Rust 1.89 or newer: Debian 13 ships 1.85, so use rustup where it is older.
need_rust=1
if command -v cargo >/dev/null 2>&1; then
  rust_v="$(cargo --version | cut -d' ' -f2)"
  if [ "$(printf '%s\n%s\n' "$rust_v" 1.89 | sort -V | head -1)" = "1.89" ]; then
    need_rust=0
  fi
fi
if [ "$need_rust" = 1 ]; then
  log "instalando o Rust (rustup) — o cargo do Debian 13 é anterior ao 1.89"
  curl -fsS https://sh.rustup.rs -o "$WORK/rustup-init.sh"
  sh "$WORK/rustup-init.sh" -y --default-toolchain stable --profile minimal >/dev/null
  export PATH="$HOME/.cargo/bin:$PATH"
fi
log "rustc $(rustc --version) / cargo $(cargo --version)"

# The Meson build runs cargo with --offline: fetch the crates engine/Cargo.lock locks first.
log "baixando as crates do Cargo (engine/Cargo.lock)"
cargo fetch --locked --manifest-path "$SRC/engine/Cargo.toml"

# The user guide's builder needs lxml and the Markdown extensions, build-time only.
log "instalando as dependências de build da documentação (pip)"
"$PY" -m pip install --break-system-packages --ignore-installed -q \
  lxml l2m4m==1.0.4 markdown-link-attr-modifier mdx-gh-links mdx-truly-sane-lists pymdown-extensions

# Os módulos que o Meson verifica e que faltam no apt das releases antigas
# (nh3, xkbcommon, url_normalize): pip os instala no interpretador do build,
# então o recurso não se perde. Onde o apt já os tem, o pip não faz nada.
log "instalando os módulos Python opcionais (pip)"
bash "$(dirname "${BASH_SOURCE[0]}")/instalar_deps_python.sh" "$PY"

# ---------------------------------------------------------------- linda-python
log "baixando os fontes do wxPython 4.3.2 e do detect-secrets 1.5.0"
mkdir -p "$WORK" "$(dirname "$WX_SRC")"
if [ ! -d "$WX_SRC" ]; then
  # the wxPython source and its build go where WX_BUILD points (the CI caches it)
  (cd "$(dirname "$WX_SRC")" && curl -fsSLO https://files.pythonhosted.org/packages/source/w/wxpython/wxpython-4.3.2.tar.gz \
    && tar xzf wxpython-4.3.2.tar.gz)
fi
if [ -f "$WX_SRC/build.py" ] && compgen -G "$WX_SRC/wx/_core*.so" >/dev/null && \
        (cd "$WX_SRC" && PYTHONPATH="$WX_SRC" "$PY" -c "import wx" >/dev/null 2>&1); then
  log "reaproveitando o wxPython já compilado em $WX_SRC"
else
  log "compilando o wxPython 4.3.2 (wxWidgets 3.3.4 embutido, GTK3)"
  (cd "$WX_SRC" && DEFAULT_wxUSE_APPINDICATOR=no "$PY" build.py --jobs="$(nproc)" --gtk3 build)
fi
compgen -G "$WX_SRC/wx/_core*.so" >/dev/null || {
  echo "build.sh: error: wxPython was not built: $WX_SRC/wx has no _core extension" >&2
  exit 1
}
if [ ! -d "$DS_SRC/detect_secrets" ]; then
  (cd "$WORK" && curl -fsSLO https://files.pythonhosted.org/packages/source/d/detect-secrets/detect_secrets-1.5.0.tar.gz \
    && tar xzf detect_secrets-1.5.0.tar.gz)
fi

"$SRC/packaging/liblouis-private.sh" "$WORK" "$PRIVATE" "$PY" "$LOUIS_VERSION"

STAGE_PY="$WORK/linda-python-root"
rm -rf "$STAGE_PY"
mkdir -p "$STAGE_PY$PRIVATE" "$STAGE_PY/usr/share/doc/linda-python"
cp -a "$WX_SRC/wx" "$STAGE_PY$PRIVATE/"
cp -a "$DS_SRC/detect_secrets" "$STAGE_PY$PRIVATE/"
cp -a "$WORK/louis-py/." "$STAGE_PY$PRIVATE/"
# Same pruning the openSUSE recipe does: no development symlinks, headers, tests
# or build leftovers; the Python files are imported, never run as scripts.
rm -f "$STAGE_PY$PRIVATE"/wx/libwx_*.so
rm -rf "$STAGE_PY$PRIVATE"/wx/include "$STAGE_PY$PRIVATE"/wx/py/tests
rm -f "$STAGE_PY$PRIVATE"/wx/lib/pubsub/core/itopicdefnprovider.py
rm -f "$STAGE_PY$PRIVATE"/wx/svg/_nanosvg.*
find "$STAGE_PY" -name '*.py' -exec chmod 0644 {} + -exec sed -i '1{/^#!/d;}' {} +
find "$STAGE_PY" -name __pycache__ -type d -prune -exec rm -r {} +
for f in "$WX_SRC/LICENSE.txt" "$DS_SRC/LICENSE"; do
  [ -f "$f" ] && cp "$f" "$STAGE_PY/usr/share/doc/linda-python/" || true
done

# Shared library dependencies from what ldd reports for the staged files.
lib_depends() {
  local root="$1"
  find "$root" -type f \( -name '*.so' -o -name '*.so.*' -o -perm -u+x \) -print0 \
    | xargs -0 -r ldd 2>/dev/null | awk '/=> \//{print $3}' | sort -u \
    | while read -r lib; do
        pkg="$(dpkg -S "$lib" 2>/dev/null | grep -m1 -E '^[a-z0-9][a-z0-9+.-]*: ' | cut -d: -f1 || true)"
        if [ -z "$pkg" ]; then
          # merged-/usr systems report /lib/... and dpkg records /usr/lib/...
          pkg="$(dpkg -S "/usr$lib" 2>/dev/null | grep -m1 -E '^[a-z0-9][a-z0-9+.-]*: ' | cut -d: -f1 || true)"
        fi
        if [ -n "$pkg" ]; then printf '%s\n' "$pkg"; fi
      done | sort -u | grep -v -E '^(linda|linda-python)$' | paste -sd, - || true
}
mk_control() {
  local stage="$1" pkg="$2" version="$3" depends="$4" recommends="$5" desc="$6"
  mkdir -p "$stage/DEBIAN"
  {
    printf 'Package: %s\n' "$pkg"
    printf 'Version: %s\n' "$version"
    printf 'Architecture: %s\n' "$ARCH"
    printf 'Maintainer: %s\n' "$MAINTAINER"
    printf 'Installed-Size: %s\n' "$(du -sk "$stage" | cut -f1)"
    printf 'Depends: %s\n' "$depends"
    [ -n "$recommends" ] && printf 'Recommends: %s\n' "$recommends"
    printf 'Section: accessibility\nPriority: optional\n'
    printf 'Homepage: https://github.com/getlinda/linda\n'
    printf 'Description: %s\n' "$desc"
  } > "$stage/DEBIAN/control"
  (cd "$stage" && find usr -type f -exec md5sum {} + > DEBIAN/md5sums)
}

PY_LIBS="$(lib_depends "$STAGE_PY")"
# Quando o build compila o Python (release sem 3.13), ele vai DENTRO do pacote,
# com todos os módulos que o pip instalou: as dependências python3-* do apt
# (que não existem em releases antigas) não são necessárias.
# Dependências como array: nada de vírgula órfã quando lib_depends está vazio.
DEPS_ARRAY=()
if [ -n "${PY313:-}" ]; then
  mkdir -p "$STAGE_PY$PRIVATE/runtime"
  cp -a "$PY313/." "$STAGE_PY$PRIVATE/runtime/"
  # garante que o rpath relativo funcione após o patchelf/dpkg
  patchelf --set-rpath '$ORIGIN/../lib' "$STAGE_PY$PRIVATE/runtime/bin/python3" 2>/dev/null || true
  [ -n "$PY_LIBS" ] && DEPS_ARRAY+=("$PY_LIBS")
  DEPS_ARRAY+=(libgirepository-2.0-0 gir1.2-glib-2.0 gir1.2-atspi-2.0 gir1.2-gtk-3.0 \
               libsdl2-2.0-0 libxtst6 libnotify4 libpcre2-32-0 libwebpdemux2)
  LAUNCH_PY="$PRIVATE/runtime/bin/python3"
else
  DEPS_ARRAY+=("python3 (>= 3.13)" python3-numpy python3-pil python3-six)
  [ -n "$PY_LIBS" ] && DEPS_ARRAY+=("$PY_LIBS")
  LAUNCH_PY="$PY"
fi
PY_DEPS="$(printf '%s\n' "${DEPS_ARRAY[@]}" | paste -sd, -)"
if [ "${LINDA_SPLIT_PYTHON:-0}" = 1 ]; then
  # Pacotes <100 MB para caber no git do GitHub (sem git-lfs): o pacote unico
  # com CPython + wx tem ~190 MB e o GitHub bloqueia arquivos >100 MB no git.
  # Mesmo conteudo e caminhos de instalacao de linda-python, so dividido em
  # dois .deb; linda passa a depender dos dois.
  STAGE_WX="$WORK/linda-python-wx-root"
  STAGE_RT="$WORK/linda-python-runtime-root"
  rm -rf "$STAGE_WX" "$STAGE_RT"
  mkdir -p "$STAGE_WX$PRIVATE" "$STAGE_RT$PRIVATE" \
           "$STAGE_WX/usr/share/doc/linda-python" "$STAGE_RT/usr/share/doc/linda-python"
  cp -a "$STAGE_PY$PRIVATE/wx" "$STAGE_WX$PRIVATE/"
  cp -a "$STAGE_PY$PRIVATE/detect_secrets" "$STAGE_WX$PRIVATE/"
  cp -a "$STAGE_PY$PRIVATE/louis" "$STAGE_WX$PRIVATE/"
  cp -a "$STAGE_PY$PRIVATE"/liblouis.so* "$STAGE_WX$PRIVATE/" 2>/dev/null || true
  cp -a "$STAGE_PY$PRIVATE/runtime" "$STAGE_RT$PRIVATE/"
  mk_control "$STAGE_WX" linda-python-wx 4.3.2-1 "$PY_DEPS" "" \
    "Private wxPython 4.3.2 modules for the Linda screen reader"
  mk_control "$STAGE_RT" linda-python-runtime 4.3.2-1 "$PY_DEPS" "" \
    "Private Python 3.13 runtime and modules for the Linda screen reader"
  dpkg-deb --root-owner-group --build "$STAGE_WX" \
    "$OUT/linda-python-wx_4.3.2-1_${ARCH}.deb" >/dev/null
  dpkg-deb --root-owner-group --build "$STAGE_RT" \
    "$OUT/linda-python-runtime_4.3.2-1_${ARCH}.deb" >/dev/null
  log "linda-python-wx e linda-python-runtime prontos"
else
  mk_control "$STAGE_PY" linda-python 4.3.2-1 "$PY_DEPS" "" \
    "Private Python modules for the Linda screen reader (wxPython 4.3.2, detect-secrets)"
  dpkg-deb --root-owner-group --build "$STAGE_PY" \
    "$OUT/linda-python_4.3.2-1_${ARCH}.deb" >/dev/null
  log "linda-python_4.3.2-1_${ARCH}.deb pronto"
fi

# The private modules at the path the package installs them to, so Meson sees them.
mkdir -p "$PRIVATE"
cp -a "$STAGE_PY$PRIVATE/." "$PRIVATE/"

# ----------------------------------------------------------------------- linda
VERSION="$(cd "$SRC" && "$PY" -I -B -c "
import runpy
f = runpy.run_path('source/buildVersion.py')
print('.'.join(str(f['version_' + k]) for k in ('year', 'major', 'minor')))
")"
if git -C "$SRC" rev-parse --short=7 HEAD >/dev/null 2>&1; then
  SNAP="$(date -u -d "@$(git -C "$SRC" log -1 --format=%ct)" +%Y%m%d%H%M%S).$(git -C "$SRC" rev-parse --short=7 HEAD)"
else
  SNAP="$(date -u +%Y%m%d%H%M%S).0000000"
fi
DEB_VERSION="$VERSION+git$SNAP-1"
log "linda $DEB_VERSION"

log "configurando e compilando o Linda (Meson, Python $("$PY" --version | cut -d' ' -f2))"
cd "$SRC"
# CLDR: as anotações dos símbolos vêm do unicode-cldr-core, que só existe no
# Debian/Ubuntu mais novos. Onde falta, extrai do .deb de uma release que o
# tem (é só dado em /usr/share/unicode/cldr/common) e aponta o Meson para lá.
CLDR_ANOTACOES=""
if [ ! -d /usr/share/unicode/cldr/common/annotations ]; then
  mkdir -p "$WORK/cldr" && cd "$WORK/cldr"
  # o nome do pacote difere: Ubuntu "unicode-cldr-core", Debian "unicode-cldr"
  if ! apt-get download unicode-cldr-core >/dev/null 2>&1; then
    curl -fsSLO "https://archive.ubuntu.com/ubuntu/pool/universe/u/unicode-cldr-core/unicode-cldr-core_44-0.1_all.deb" \
      || curl -fsSLO "https://deb.debian.org/debian/pool/main/u/unicode-cldr/unicode-cldr_46-0.1_all.deb"
  fi
  # apt-get download deixa o .deb aqui, mas nada o extrai: é só dado em
  # /usr/share/unicode/cldr/common, então desempacota no $WORK/cldr
  dpkg-deb -x unicode-cldr*.deb "$WORK/cldr" 2>/dev/null || true
  cd "$SRC"
  if [ -d "$WORK/cldr/usr/share/unicode/cldr/common/annotations" ]; then
    CLDR_ANOTACOES="-Dcldr_annotations=$WORK/cldr/usr/share/unicode/cldr/common"
  else
    log "aviso: anotações do CLDR indisponíveis; seguindo sem elas"
  fi
fi
# o Meson que o projeto exige (>=1.4) veio do pip, no diretorio do Python do build
# o Meson/setuptools tem que existir no interpretador que o build usa
bash "$(dirname "${BASH_SOURCE[0]}")/instalar_deps_python.sh" "$PY"
# o Meson que o projeto exige (>=1.4): o do pip, se ele responde
# o meson do pip pode nao responder no -m (o console script existe):
# procura o executavel dele antes de desistir
if ! "$PY" -m mesonbuild.mesonmain --version >/dev/null 2>&1; then
  _MESON_BIN="$(dirname "$PY")/meson"
  [ -x "$_MESON_BIN" ] && export PATH="$(dirname "$PY"):$PATH"
fi
if "$PY" -m mesonbuild.mesonmain --version >/dev/null 2>&1; then
  meson_cmd() { "$PY" -m mesonbuild.mesonmain "$@"; }
else
  meson_cmd() { meson "$@"; }
fi
rm -rf build-deb
# Meson setup: o do pip no interpretador do build; o do sistema só se ele responde
meson_cmd setup build-deb --prefix=/usr --libdir="lib/$MULTIARCH" \
  -Dpython="${LAUNCH_PY:-$PY}" \
  -Dprivate_modules="$PRIVATE" \
  -Despeak_data="$ESPEAK_DATA" $CLDR_ANOTACOES
meson_cmd compile -C build-deb

log "rodando as suítes portable e packaging do Meson"
meson_cmd test -C build-deb --print-errorlogs --suite portable --suite packaging

STAGE="$WORK/linda-root"
rm -rf "$STAGE"
DESTDIR="$STAGE" meson_cmd install -C build-deb --no-rebuild
# The installed launcher invokes the interpreter explicitly; the Python files
# are imported, not executed through their shebang.
find "$STAGE/usr/share/linda" -name '*.py' -exec chmod 0644 {} +
sed -i '1{/^#!/d;}' "$STAGE/usr/share/linda/linda.py"

L_LIBS="$(lib_depends "$STAGE")"
# Com a divisão ativa, o leitor depende dos dois pacotes privados em vez do unico.
if [ "${LINDA_SPLIT_PYTHON:-0}" = 1 ]; then
  PY_PKG_DEPS="linda-python-wx (>= 4.3.2), linda-python-runtime (>= 4.3.2)"
else
  PY_PKG_DEPS="linda-python (>= 4.3.2)"
fi
if [ -n "${PY313:-}" ]; then
  # Python e todos os módulos são privados: só as bibliotecas de sistema e
  # linda-python nas dependências (as python3-* do apt não existem na release).
  L_DEPS="$PY_PKG_DEPS, liblouis-data, unicode-cldr-core, libespeak-ng1, espeak-ng-data, libicu$(pkg-config --modversion icu-uc | cut -d. -f1), $ATSI_RT"
else
  L_DEPS="python3 (>= 3.13), python3-configobj, python3-cryptography, python3-cffi, python3-gi, gir1.2-atspi-2.0, gir1.2-gtk-3.0, python3-louis, python3-markdown, python3-nh3, python3-pyphen, python3-regex, python3-requests, python3-schedule, python3-serial, python3-xlib, python3-numpy, python3-pil, python3-yaml, python3-six, $PY_PKG_DEPS, liblouis-data, unicode-cldr-core, libespeak-ng1, espeak-ng-data, libicu$(pkg-config --modversion icu-uc | cut -d. -f1), $ATSI_RT"
fi
[ -n "$L_LIBS" ] && L_DEPS="$L_DEPS, $L_LIBS"
mk_control "$STAGE" linda "$DEB_VERSION" "$L_DEPS" "linda-keyd, python3-brlapi, python3-pywayland" \
  "Linux screen reader based on NVDA. Linda reads the Linux desktop with speech and braille."
dpkg-deb --root-owner-group --build "$STAGE" \
  "$OUT/linda_${DEB_VERSION}_${ARCH}.deb" >/dev/null
log "linda_${DEB_VERSION}_${ARCH}.deb pronto em $OUT"
ls -la "$OUT"/*.deb
