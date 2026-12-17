#!/bin/bash
# Builds Linda's Arch Linux packages: the reader (linda) and the private
# wxPython 4.3.2 modules it needs (linda-python), since Arch's wxPython is
# older than the 4.3.2 whose lists GTK can read.
#
# Run as root inside a container of that distribution: the script installs the
# build dependencies with pacman, builds wxPython from its source distribution,
# builds Linda with Meson against Arch's Python, and packs both with the
# .PKGINFO that makepkg would write (no makepkg: no source tarball to fetch,
# no non-root user needed).
#
#   docker run --rm -v "$PWD:/src" -v "$PWD/dist:/out" archlinux:base-devel \
#       bash /src/packaging/arch/build.sh /out
#
# Output: linda-python-4.3.2-1-x86_64.pkg.tar.zst and
# linda-<version>-1-x86_64.pkg.tar.zst.
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
OUT="${1:-$SRC/dist}"
WORK="${LINDA_ARCH_WORK:-/tmp/linda-arch-build}"
PY="/usr/bin/python3"
WX_SRC="${WX_BUILD:-$WORK/wx}/wxpython-4.3.2"
DS_SRC="$WORK/detect_secrets-1.5.0"
PRIVATE="/usr/lib/linda/python"
ARCH_PKG="x86_64"
PACOTES="meson ninja gcc pkgconf gettext git curl tar xz which zstd libarchive python python-pip python-setuptools cython python-numpy python-pillow python-yaml python-six python-requests python-configobj python-cryptography python-gobject gtk3 at-spi2-core liblouis espeak-ng pipewire icu unicode-cldr rust clang webkit2gtk-4.1 gstreamer gst-plugins-base sdl2-compat glu mesa libxinerama libxtst libxxf86vm libsm libnotify libjpeg-turbo libpng libtiff libwebp pcre2 expat wayland wayland-protocols libsecret libxss python-markdown python-pyphen python-regex python-pyserial python-xlib hicolor-icon-theme m4 autoconf automake libtool brltty python-brltty"

log() { printf '== %s\n' "$*"; }

mkdir -p "$OUT" "$WORK"
git config --global --add safe.directory "$SRC" >/dev/null 2>&1 || true

log "instalando as dependências de build (pacman)"
pacman -Sy --noconfirm --needed --quiet $PACOTES 2>&1 | tail -3

# The Meson build runs cargo with --offline: fetch the crates engine/Cargo.lock locks.
log "baixando as crates do Cargo (engine/Cargo.lock)"
cargo fetch --locked --manifest-path "$SRC/engine/Cargo.toml"

# The user guide's builder needs lxml and the Markdown extensions, build-time only.
log "instalando as dependências de build da documentação (pip)"
"$PY" -m pip install --break-system-packages --ignore-installed -q lxml l2m4m==1.0.4 markdown-link-attr-modifier mdx-gh-links mdx-truly-sane-lists pymdown-extensions

# módulos que o Arch não empacota: vão no diretório privado
"$PY" -m pip install --break-system-packages --ignore-installed -q --target "$WORK/extras" schedule url-normalize xkbcommon nh3

# ---------------------------------------------------------------- linda-python
log "baixando os fontes do wxPython 4.3.2 e do detect-secrets 1.5.0"
mkdir -p "$WORK" "$(dirname "$WX_SRC")"
if [ ! -d "$WX_SRC" ]; then
  (cd "$(dirname "$WX_SRC")" && curl -fsSLO https://files.pythonhosted.org/packages/source/w/wxpython/wxpython-4.3.2.tar.gz && tar xzf wxpython-4.3.2.tar.gz)
fi
if compgen -G "$WX_SRC/wx/_core*.so" >/dev/null && \
        (cd "$WX_SRC" && PYTHONPATH="$WX_SRC" "$PY" -c "import wx" >/dev/null 2>&1); then
  log "reaproveitando o wxPython já compilado em $WX_SRC"
else
  log "compilando o wxPython 4.3.2 (wxWidgets 3.3.4 embutido, GTK3)"
  (cd "$WX_SRC" && DEFAULT_wxUSE_APPINDICATOR=no "$PY" build.py --jobs="$(nproc)" --gtk3 build)
fi
if ! compgen -G "$WX_SRC/wx/_core*.so" >/dev/null; then
  echo "build.sh: error: wxPython was not built: $WX_SRC/wx has no _core extension" >&2
  exit 1
fi
if [ ! -d "$DS_SRC/detect_secrets" ]; then
  (cd "$WORK" && curl -fsSLO https://files.pythonhosted.org/packages/source/d/detect-secrets/detect_secrets-1.5.0.tar.gz && tar xzf detect_secrets-1.5.0.tar.gz)
fi

PKG_PY="$WORK/linda-python-pkg"
rm -rf "$PKG_PY"
mkdir -p "$PKG_PY$PRIVATE"
cp -a "$WX_SRC/wx" "$PKG_PY$PRIVATE/"
cp -a "$DS_SRC/detect_secrets" "$PKG_PY$PRIVATE/"

# liblouis 3.40 and its bindings: the distribution's 3.33 bindings have no
# getTableInfo, so braille would fall back to the interface language.
LOUIS_VERSION="3.40.0"
"$SRC/packaging/liblouis-private.sh" "$WORK" "$PRIVATE" "$PY" "$LOUIS_VERSION"
cp -a "$PRIVATE/louis" "$PRIVATE/liblouis.so.20" "$PKG_PY$PRIVATE/"
for d in schedule url_normalize xkbcommon nh3; do
  if [ -d "$WORK/extras/$d" ]; then
    cp -a "$WORK/extras/$d" "$PKG_PY$PRIVATE/"
  fi
done
rm -f "$PKG_PY$PRIVATE"/wx/libwx_*.so
rm -rf "$PKG_PY$PRIVATE"/wx/include "$PKG_PY$PRIVATE"/wx/py/tests
rm -f "$PKG_PY$PRIVATE"/wx/lib/pubsub/core/itopicdefnprovider.py
rm -f "$PKG_PY$PRIVATE"/wx/svg/_nanosvg.*
find "$PKG_PY" -name '*.py' -exec chmod 0644 {} + -exec sed -i '1{/^#!/d;}' {} +
find "$PKG_PY" -name __pycache__ -type d -prune -exec rm -r {} +

escrever_pkginfo() {
  # escrever_pkginfo <raiz> <nome> <versão> <descrição> <deps...>
  local raiz="$1" nome="$2" versao="$3" desc="$4"
  shift 4
  local tamanho d
  tamanho="$(du -sb "$raiz" | cut -f1)"
  {
    printf 'pkgname = %s\n' "$nome"
    printf 'pkgbase = %s\n' "$nome"
    printf 'pkgver = %s\n' "$versao"
    printf 'pkgdesc = %s\n' "$desc"
    printf 'url = https://github.com/getlinda/linda\n'
    printf 'builddate = %s\n' "$(date +%s)"
    printf 'packager = Linda contributors\n'
    printf 'size = %s\n' "$tamanho"
    printf 'arch = %s\n' "$ARCH_PKG"
    printf 'license = GPL-2.0-or-later\n'
    for d in "$@"; do
      if [ -n "$d" ]; then
        printf 'depend = %s\n' "$d"
      fi
    done
  } > "$raiz/.PKGINFO"
}
lib_depends() {
  # as bibliotecas do sistema que os arquivos do stage pedem (ldd -> dono)
  local root="$1"
  find "$root" -type f \( -name '*.so' -o -name '*.so.*' -o -perm -u+x \) -print0 \
    | xargs -0 -r ldd 2>/dev/null | awk '/=> \//{print $3}' | sort -u \
    | while read -r lib; do
        pacman -Qoq "$lib" 2>/dev/null | head -1 || true
      done | sort -u | paste -sd' ' - || true
}
empacotar() {
  # empacotar <raiz> <saída.pkg.tar.zst>
  rm -f "$2"
  (cd "$1" && bsdtar -cf - .PKGINFO usr | zstd -q -o "$2" -)
}

escrever_pkginfo "$PKG_PY" linda-python 4.3.2-1 "Private Python modules for the Linda screen reader (wxPython 4.3.2, detect-secrets)" python python-numpy python-pillow python-yaml python-six $(lib_depends "$PKG_PY")
empacotar "$PKG_PY" "$OUT/linda-python-4.3.2-1-$ARCH_PKG.pkg.tar.zst"
log "linda-python-4.3.2-1-$ARCH_PKG.pkg.tar.zst pronto"

mkdir -p "$PRIVATE"
cp -a "$PKG_PY$PRIVATE/." "$PRIVATE/"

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
PKG_VERSION="$VERSION+git$SNAP"
log "linda $PKG_VERSION-1"

log "configurando e compilando o Linda (Meson, Python $("$PY" --version | cut -d' ' -f2))"
cd "$SRC"
rm -rf build-arch
meson setup build-arch --prefix=/usr --libdir=lib -Dpython="$PY" -Dprivate_modules="$PRIVATE"
meson compile -C build-arch

log "rodando as suítes portable e packaging do Meson"
meson test -C build-arch --print-errorlogs --suite portable --suite packaging

PKG_L="$WORK/linda-pkg"
rm -rf "$PKG_L"
DESTDIR="$PKG_L" meson install -C build-arch --no-rebuild
find "$PKG_L/usr/share/linda" -name '*.py' -exec chmod 0644 {} +
sed -i '1{/^#!/d;}' "$PKG_L/usr/share/linda/linda.py"

L_DEPS="python python-configobj python-cryptography python-cffi python-gobject gtk3 at-spi2-core python-markdown python-pyphen python-regex python-requests python-pyserial python-xlib python-numpy python-pillow python-yaml python-six linda-python espeak-ng liblouis pipewire icu unicode-cldr hicolor-icon-theme $(lib_depends "$PKG_L")"
escrever_pkginfo "$PKG_L" linda "$PKG_VERSION-1" "Linux screen reader based on NVDA" $L_DEPS
empacotar "$PKG_L" "$OUT/linda-$PKG_VERSION-1-$ARCH_PKG.pkg.tar.zst"
log "linda-$PKG_VERSION-1-$ARCH_PKG.pkg.tar.zst pronto em $OUT"
ls -la "$OUT"/*.zst
