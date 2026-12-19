#!/bin/bash
# Builds Linda's RPM packages on Fedora 43: the reader (linda) and the private
# wxPython 4.3.2 modules it needs (linda-python), since Fedora's wxPython 4.2
# cannot expose list rows to AT-SPI.
#
# Run as root inside a container of that distribution: the script installs the
# build dependencies with dnf, builds wxPython from its source distribution,
# builds Linda with Meson against Fedora's Python 3.14, and packs both RPMs with
# rpmbuild from generated spec files.
#
#   docker run --rm -v "$PWD:/src" -v "$PWD/dist:/out" fedora:43 \
#       bash /src/packaging/rpm/build.sh /out
#
# Output: linda-python-4.3.2-1.<arch>.rpm and linda-<version>-1.<arch>.rpm.
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
OUT="${1:-$SRC/dist}"
WORK="${LINDA_RPM_WORK:-/tmp/linda-rpm-build}"
PY="/usr/bin/python3"
WX_SRC="${WX_BUILD:-$WORK/wx}/wxpython-4.3.2"
DS_SRC="$WORK/detect_secrets-1.5.0"

log() { printf '== %s\n' "$*"; }

mkdir -p "$OUT" "$WORK"
git config --global --add safe.directory "$SRC" >/dev/null 2>&1 || true

log "instalando as dependências de build (dnf)"
dnf install -y -q \
  meson ninja-build gcc gcc-c++ clang clang-devel pkgconf-pkg-config gettext \
  git curl tar xz which rpm-build \
  python3-devel python3-pip python3-setuptools python3-cython \
  python3-numpy python3-pillow python3-pyyaml python3-six python3-requests \
  python3-configobj python3-cryptography python3-gobject \
  gtk3 at-spi2-core at-spi2-core-devel \
  liblouis liblouis-devel python3-louis espeak-ng-devel pipewire-devel \
  libicu-devel cldr-emoji-annotation rust cargo \
  gtk3-devel webkit2gtk4.1-devel gstreamer1-devel gstreamer1-plugins-base-devel \
  $(dnf -q list --available SDL2-devel >/dev/null 2>&1 && echo SDL2-devel || echo sdl2-compat-devel) mesa-libGLU-devel mesa-libGL-devel libXinerama-devel \
  libXtst-devel libXxf86vm-devel libSM-devel libnotify-devel libjpeg-turbo-devel \
  libpng-devel libtiff-devel libwebp-devel pcre2-devel expat-devel \
  mesa-libgbm-devel wayland-devel wayland-protocols-devel libsecret-devel \
  libXScrnSaver-devel xorg-x11-server-Xvfb \
  python3-lxml python3-pyserial python3-url-normalize python3-xkbcommon \
  python3-xlib python3-regex python3-pyphen python3-markdown python3-nh3 \
  m4 autoconf automake libtool python3-brlapi

LIBDIR="$(rpm --eval '%{_libdir}')"          # /usr/lib64
PRIVATE="$LIBDIR/linda/python"
ARCH="$(rpm --eval '%{_arch}')"              # x86_64

# The Meson build runs cargo with --offline: fetch the crates engine/Cargo.lock locks.
log "baixando as crates do Cargo (engine/Cargo.lock)"
cargo fetch --locked --manifest-path "$SRC/engine/Cargo.toml"

# The user guide's builder needs lxml and the Markdown extensions, build-time only.
log "instalando as dependências de build da documentação (pip)"
# setuptools antigo (Fedora 41/42) rejeita project.license duplo no setup-wxsvg
"$PY" -m pip install --break-system-packages --ignore-installed -q "setuptools>=77" packaging
"$PY" -m pip install --break-system-packages --ignore-installed -q \
  l2m4m==1.0.4 markdown-link-attr-modifier mdx-gh-links mdx-truly-sane-lists \
  pymdown-extensions

# ---------------------------------------------------------------- linda-python
log "baixando os fontes do wxPython 4.3.2 e do detect-secrets 1.5.0"
mkdir -p "$WORK" "$(dirname "$WX_SRC")"
if [ ! -d "$WX_SRC" ]; then
  (cd "$(dirname "$WX_SRC")" && curl -fsSLO https://files.pythonhosted.org/packages/source/w/wxpython/wxpython-4.3.2.tar.gz \
    && tar xzf wxpython-4.3.2.tar.gz)
fi
if compgen -G "$WX_SRC/wx/_core*.so" >/dev/null && \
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
# Fedora does not package schedule: it goes in the private directory too.
"$PY" -m pip install --break-system-packages --ignore-installed -q \
  --target "$WORK/schedule" --upgrade schedule

STAGE_PY="$WORK/linda-python-root"
rm -rf "$STAGE_PY"
mkdir -p "$STAGE_PY$PRIVATE" "$STAGE_PY/usr/share/licenses/linda-python"
cp -a "$WX_SRC/wx" "$STAGE_PY$PRIVATE/"
cp -a "$DS_SRC/detect_secrets" "$STAGE_PY$PRIVATE/"

# liblouis 3.40 and its bindings: the distribution's 3.33 bindings have no
# getTableInfo, so braille would fall back to the interface language.
LOUIS_VERSION="3.40.0"
"$SRC/packaging/liblouis-private.sh" "$WORK" "$PRIVATE" "$PY" "$LOUIS_VERSION"
cp -a "$PRIVATE/louis" "$PRIVATE/liblouis.so.20" "$STAGE_PY$PRIVATE/"
cp -a "$WORK/schedule/schedule" "$STAGE_PY$PRIVATE/"
# Same pruning the openSUSE recipe does: no development symlinks, headers, tests
# or build leftovers; the Python files are imported, never run as scripts.
rm -f "$STAGE_PY$PRIVATE"/wx/libwx_*.so
rm -rf "$STAGE_PY$PRIVATE"/wx/include "$STAGE_PY$PRIVATE"/wx/py/tests
rm -f "$STAGE_PY$PRIVATE"/wx/lib/pubsub/core/itopicdefnprovider.py
rm -f "$STAGE_PY$PRIVATE"/wx/svg/_nanosvg.*
find "$STAGE_PY" -name '*.py' -exec chmod 0644 {} + -exec sed -i '1{/^#!/d;}' {} +
find "$STAGE_PY" -name __pycache__ -type d -prune -exec rm -r {} +
for f in "$WX_SRC/LICENSE.txt" "$DS_SRC/LICENSE"; do
  if [ -f "$f" ]; then
    cp "$f" "$STAGE_PY/usr/share/licenses/linda-python/"
  fi
done

# Shared library dependencies from what ldd reports for the staged files.
lib_depends() {
  local root="$1"
  find "$root" -type f \( -name '*.so' -o -name '*.so.*' -o -perm -u+x \) -print0 \
    | xargs -0 -r ldd 2>/dev/null | awk '/=> \//{print $3}' | sort -u \
    | while read -r lib; do
        pkg="$(rpm -qf "$lib" --qf '%{NAME}\n' 2>/dev/null | head -1 || true)"
        # sem dono (biblioteca do próprio wx em diretório privado), o rpm
        # devolve o caminho em vez de um nome: só nomes de pacote entram
        case "$pkg" in
          "" | file | file\ * | /*) ;;
          *) printf '%s\n' "$pkg" ;;
        esac
      done | sort -u | paste -sd' ' - || true
}
escrever_spec() {
  # escrever_spec <nome> <versão> <release> <resumo> <descrição> <depends>
  #   <stage> <lista-de-arquivos> <recomenda>
  local nome="$1" versao="$2" release="$3" resumo="$4" desc="$5" \
    depends="$6" stage="$7" lista="$8" recomenda="${9:-}"
  {
    printf '%%global __requires_exclude_from ^.*/linda/python/.*$\n'
    printf '%%global __provides_exclude_from ^.*/linda/python/.*$\n'
    printf 'Name:           %s\n' "$nome"
    printf 'Version:        %s\n' "$versao"
    printf 'Release:        %s\n' "$release"
    printf 'Summary:        %s\n' "$resumo"
    printf 'License:        GPL-2.0-or-later\n'
    printf 'URL:            https://github.com/getlinda/linda\n'
    printf 'BuildArch:      %s\n' "$ARCH"
    printf 'AutoReqProv:    no\n'
    printf 'Requires:       %s\n' "$depends"
    if [ -n "$recomenda" ]; then
      printf 'Recommends:     %s\n' "$recomenda"
    fi
    printf '\n%%description\n%s\n' "$desc"
    printf '\n%%install\ncp -a "%s/." %%{buildroot}/\n' "$stage"
    printf '\n%%files -f "%s"\n' "$lista"
  } > "$WORK/$nome.spec"
}

PY_LIBS="$(lib_depends "$STAGE_PY")"
PY_DEPS="python3, python3-numpy, python3-pillow, python3-pyyaml, python3-six"
[ -n "$PY_LIBS" ] && PY_DEPS="$PY_DEPS, $PY_LIBS"
(cd "$STAGE_PY" && find usr -type f -o -type l) | sed 's|^|/|' > "$WORK/linda-python.files"
escrever_spec linda-python 4.3.2 1 \
  "Private Python modules for the Linda screen reader" \
  "wxPython 4.3.2, detect-secrets and schedule, imported by Linda alone." \
  "$PY_DEPS" "$STAGE_PY" "$WORK/linda-python.files"
rpmbuild -bb --define "_topdir $WORK/rpmbuild" "$WORK/linda-python.spec" \
  > "$WORK/linda-python.rpmbuild.log" 2>&1 || {
    tail -20 "$WORK/linda-python.rpmbuild.log"; exit 1; }
cp "$WORK"/rpmbuild/RPMS/*/linda-python-4.3.2-1.*.rpm "$OUT/"
log "linda-python-4.3.2-1.$ARCH.rpm pronto"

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
RPM_VERSION="$VERSION+git$SNAP"
log "linda $RPM_VERSION-1"

log "configurando e compilando o Linda (Meson, Python $("$PY" --version | cut -d' ' -f2))"
cd "$SRC"
rm -rf build-rpm
meson setup build-rpm --prefix=/usr --libdir="${LIBDIR#/usr/}" \
  -Dpython="$PY" \
  -Dprivate_modules="$PRIVATE"
meson compile -C build-rpm

log "rodando as suítes portable e packaging do Meson"
meson test -C build-rpm --print-errorlogs --suite portable --suite packaging

STAGE="$WORK/linda-root"
rm -rf "$STAGE"
DESTDIR="$STAGE" meson install -C build-rpm --no-rebuild
find "$STAGE/usr/share/linda" -name '*.py' -exec chmod 0644 {} +
sed -i '1{/^#!/d;}' "$STAGE/usr/share/linda/linda.py"

L_LIBS="$(lib_depends "$STAGE")"
L_DEPS="python3, python3-configobj, python3-cryptography, python3-cffi, python3-gobject, at-spi2-core, gtk3, python3-louis, espeak-ng, libicu, liblouis, python3-markdown, python3-nh3, python3-pyphen, python3-regex, python3-requests, python3-pyserial, python3-url-normalize, python3-xkbcommon, python3-xlib, python3-numpy, python3-pillow, python3-pyyaml, python3-six, linda-python = 4.3.2-1"
[ -n "$L_LIBS" ] && L_DEPS="$L_DEPS, $L_LIBS"
(cd "$STAGE" && find usr -type f -o -type l) | sed 's|^|/|' > "$WORK/linda.files"
# rpmbuild compresses the man pages (brp-compress): the list uses a glob
sed -i -E 's|^(/usr/share/man/.*)$|\1*|' "$WORK/linda.files"
escrever_spec linda "$RPM_VERSION" 1 \
  "Linux screen reader based on NVDA" \
  "Linda reads the Linux desktop with speech and braille, through AT-SPI and PipeWire." \
  "$L_DEPS" "$STAGE" "$WORK/linda.files"
rpmbuild -bb --define "_topdir $WORK/rpmbuild" "$WORK/linda.spec" \
  > "$WORK/linda.rpmbuild.log" 2>&1 || {
    tail -20 "$WORK/linda.rpmbuild.log"; exit 1; }
cp "$WORK"/rpmbuild/RPMS/*/linda-"$RPM_VERSION"-1.*.rpm "$OUT/"
log "linda-$RPM_VERSION-1.$ARCH.rpm pronto em $OUT"
ls -la "$OUT"/*.rpm
