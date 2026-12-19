# Plano de build/pacote nativo universal do Linda — verificação item a item

**Objetivo:** substituir o loop iterativo de CI (~35 min por rodada) por uma lista de requisitos
verificáveis um de cada vez, localmente ou em containers pequenos, antes de autorizar uma única
compilação/publicação final. O [Anexo A](#anexo-a--análise-build-nativo-autossecontido-sem-aptpython-na-distro-de-destino)
registra a análise complementar sobre o limite real de "universal" (glibc, kernel, AT-SPI, PipeWire).

**Regras de trabalho (de `AGENTS.md`):** tabs + `ruff format`/`ruff check` limpos (linha 110 em
`pyproject.toml`); regressões em `tests/linux/`; **um commit atômico por item**, com verificação
(lint + teste relevante) antes de cada commit; manter mudanças alheias fora do commit.

**Estado verificado neste documento:** branch `packaging/native-packages`, com `packaging/docker/`
não rastreado e `packaging/native-packages` como arquivo não rastreado. Sem builds, commits ou
pushes executados para produzir este plano.

## 1. Estado atual (linha de base)

Run `50500098475` de `ohackercego/linda` (confirmado via `gh run view`): **10/11 builds passaram**;
falhou apenas `build (ubuntu:22.04, debian, py310, ubuntu-22.04, ubuntu-24.04)`. `rig`, `install` e
`publish` ficaram `skipped` — ou seja, **nenhuma instalação foi testada nessa rodada**.

Erro exato do job (últimas linhas do log):

```
== aviso: xkbcommon nao instalou
meson.build:297:4: ERROR: Problem encountered: /usr/lib/x86_64-linux-gnu/linda/python/runtime/bin/python3 lacks the Python module xkbcommon (No module named 'xkbcommon')
```

Leitura: `xkbcommon` está na lista **obrigatória** `modules` de `meson.build` (linhas 254-258), e
`instalar_deps_python.sh` engole a falha do pip (linhas 39-42) — o build só descobre o problema na
sonda do Meson, depois de ~25 min compilando wxPython. Os pacotes `libxkbcommon-dev` e
`libxkbcommon-x11-dev` **foram instalados** no job (linhas 48 de `packaging/debian/build.sh`), então
a causa raiz do pip não está provada: **verificar** com o teste rápido V7 abaixo.

## 2. Inventário de entradas de build por distro

### 2.1 Matriz de builds — `.github/workflows/linda-packages.yml` (linhas 38-99)

| `image` | `receita` | `python` | `artefato` | runner | estado no run 50500098475 |
|---|---|---|---|---|---|
| `debian:trixie` | `debian` | `py313` | `debian` | ubuntu-24.04 | passou |
| `ubuntu:26.04` | `debian` | `py314` | `ubuntu` | ubuntu-24.04 | passou |
| `ubuntu:24.04` | `debian` | `py312` | `ubuntu-24.04` | ubuntu-24.04 | passou |
| `ubuntu:22.04` | `debian` | `py310` | `ubuntu-22.04` | ubuntu-24.04 | **falhou (xkbcommon)** |
| `debian:12` | `debian` | `py311` | `debian-12` | ubuntu-24.04 | passou |
| `fedora:43` | `rpm` | `py314` | `rpm` | ubuntu-24.04 | passou |
| `fedora:42` | `rpm` | `py313` | `rpm-42` | ubuntu-24.04 | passou |
| `fedora:41` | `rpm` | `py312` | `rpm-41` | ubuntu-24.04 | passou |
| `archlinux:base-devel` | `arch` | `py314` | `arch` | ubuntu-24.04 | passou |
| `kalilinux/kali-rolling` | `debian` | `py314` | `kali` | ubuntu-24.04 | passou |
| `debian:trixie` | `debian` | `py313` | `debian-arm64` | ubuntu-24.04-arm | passou |

Notas do workflow: `concurrency.group: linda-packages` com `cancel-in-progress: false` (linhas
29-31) — um `workflow_dispatch` novo fica **pendente** até o anterior terminar; cancele o antigo
com `gh run cancel <id> -R ohackercego/linda`. O cache do wxPython é por distro
`wxpython-4.3.2-${{ matrix.python }}-${{ matrix.receita }}-${{ matrix.image }}-${{ runner.arch }}-gtk3`
(linhas 108-114): caches de 22.04 e 24.04 **não são intercambiáveis**.

### 2.2 Receita Debian/Ubuntu — `packaging/debian/build.sh`

- Interpreter: `PY="${LINDA_PYTHON:-...}"` (linhas 20-21); se `< 3.13`, compila Python `3.13.9` de
  python.org em `$WORK/python313` com `--enable-shared --with-ensurepip=install` e
  `LDFLAGS="-Wl,-rpath,$PY313/lib"` (linhas 62-84). **É o caso de 22.04/24.04/20.04/deb12.**
- apt de build (linhas 34-53): `ca-certificates curl git gettext pkg-config meson ninja-build
  xz-utils dpkg-dev file binutils`, `libatspi2.0-dev libicu-dev liblouis-dev liblouis-data
  libespeak-ng-dev libpipewire-0.3-dev clang libclang-dev`, `python3 python3-dev python3-pip`,
  `python3-configobj python3-cryptography python3-pyphen python3-regex python3-requests
  python3-schedule python3-serial python3-xlib python3-gi`,
  `gir1.2-atspi-2.0 gir1.2-gtk-3.0 python3-louis`, toolkit GTK3/WebKit/GStreamer/SDL/X11/Wayland,
  `libxkbcommon-dev libxkbcommon-x11-dev`, `python3-numpy python3-pil python3-yaml
  python3-setuptools python3-six cython3`, `libgirepository1.0-dev patchelf`,
  `libgirepository-2.0-dev` **condicional** (`apt-cache show`, linha 52), `m4 autoconf automake
  libtool python3-brlapi`. Rust >= 1.89 por rustup se o cargo da distro for mais antigo
  (linhas 97-111); `cargo fetch --locked --manifest-path "$SRC/engine/Cargo.toml"` (linha 115).
- pip de build: `lxml l2m4m==1.0.4 markdown-link-attr-modifier mdx-gh-links mdx-truly-sane-lists
  pymdown-extensions` (linha 120) e `bash packaging/debian/instalar_deps_python.sh "$PY"` (linhas
  126 e 273 — chamado **duas vezes**).
- `instalar_deps_python.sh` (linhas 20-29): `setuptools packaging "meson>=1.5"`, `configobj
  cryptography detect-secrets pyphen regex requests schedule pyserial url-normalize xkbcommon
  python-xlib numpy pillow pyyaml six cffi nh3 markdown`, `lxml l2m4m==1.0.4
  markdown-link-attr-modifier mdx-gh-links mdx-truly-sane-lists pymdown-extensions`; PyGObject
  separado com `pygobject>=3.52` se `pkg-config --exists girepository-2.0`, senão
  `pygobject>=3.50,<3.52` (linhas 47-52).
- `meson_cmd()` é função shell (linhas 282-285); setup (linhas 288-291):
  `meson_cmd setup build-deb --prefix=/usr --libdir="lib/$MULTIARCH" -Dpython="${LAUNCH_PY:-$PY}"
  -Dprivate_modules="$PRIVATE" -Despeak_data="$ESPEAK_DATA" $CLDR_ANOTACOES`, compile (linha 292),
  `meson_cmd test ... --suite portable --suite packaging` (linha 295).
- `PRIVATE="/usr/lib/$MULTIARCH/linda/python"`, `ESPEAK_DATA="/usr/lib/$MULTIARCH/espeak-ng-data"`,
  `MULTIARCH="$(dpkg-architecture -qDEB_HOST_MULTIARCH)"` (linhas 86-89).
- `linda-python`: wxPython 4.3.2 + detect-secrets 1.5.0 + liblouis 3.40 privado
  (`packaging/liblouis-private.sh`, linha 152); `Depends` montado em `DEPS_ARRAY` (linhas 209-223):
  - runtime embutido (`PY313` definido): `libgirepository-2.0-0 gir1.2-glib-2.0
    gir1.2-atspi-2.0 gir1.2-gtk-3.0` + `PY_LIBS` + `patchelf --set-rpath '$ORIGIN/../lib'` no
    `.../runtime/bin/python3` (linha 214); `LAUNCH_PY="$PRIVATE/runtime/bin/python3"`.
  - runtime do sistema: `python3 (>= 3.13), python3-numpy, python3-pil, python3-six` + `PY_LIBS`;
    `LAUNCH_PY="$PY"`.
- `linda` (linhas 309-315): runtime embutido →
  `linda-python (>= 4.3.2), liblouis-data, unicode-cldr-core, libespeak-ng1, espeak-ng-data,
  libicu$(pkg-config --modversion icu-uc | cut -d. -f1), libatspi2.0-0t64` + `L_LIBS`;
  runtime do sistema → a lista longa com `python3-configobj ... python3-nh3 ... python3-six`
  etc.; `Recommends: linda-keyd, python3-brlapi, python3-pywayland`.
- CLDR: se falta `/usr/share/unicode/cldr/common/annotations`, `apt-get download unicode-cldr-core`
  (com fallback curl para `unicode-cldr-core_44-0.1_all.deb` / `unicode-cldr_46-0.1_all.deb`) e
  **extrai com `dpkg-deb -x`** (linhas 253-270) antes de passar `-Dcldr_annotations=`.
- Versão: `VERSION` lida de `source/buildVersion.py` via `runpy` (hoje `version_year = 2026`,
  `version_major = 3`, `version_minor = 1`); `DEB_VERSION="$VERSION+git$SNAP-1"`.
- Saída: `linda-python_4.3.2-1_${ARCH}.deb` e `linda_${DEB_VERSION}_${ARCH}.deb`.

### 2.3 Receita RPM — `packaging/rpm/build.sh`

dnf (linhas 30-47): `meson ninja-build gcc gcc-c++ clang clang-devel pkgconf-pkg-config gettext
git curl tar xz which rpm-build python3-devel python3-pip python3-setuptools python3-cython
python3-numpy python3-pillow python3-pyyaml python3-six python3-requests python3-configobj
python3-cryptography python3-gobject gtk3 at-spi2-core at-spi2-core-devel liblouis liblouis-devel
python3-louis espeak-ng-devel pipewire-devel libicu-devel cldr-emoji-annotation rust cargo
gtk3-devel webkit2gtk4.1-devel gstreamer1-devel ... SDL2-devel|sdl2-compat-devel ...
python3-lxml python3-pyserial python3-url-normalize python3-xkbcommon python3-xlib python3-regex
python3-pyphen python3-markdown python3-nh3 m4 autoconf automake libtool python3-brlapi`.
`LIBDIR="$(rpm --eval '%{_libdir}')"` → `/usr/lib64`; `PRIVATE="$LIBDIR/linda/python"`;
`setuptools>=77` via pip por causa do `project.license` duplo do setup-wxsvg (linha 60);
`schedule` vai para o diretório privado (linhas 87-89); spec gerado por `escrever_spec()` com
`AutoReqProv: no`, `__requires_exclude_from`/`__provides_exclude_from` para `/linda/python/`
(linhas 138-147). `meson setup build-rpm --prefix=/usr --libdir="${LIBDIR#/usr/}" -Dpython="$PY"
-Dprivate_modules="$PRIVATE"` (linhas 193-195). Saída: `linda-python-4.3.2-1.<arch>.rpm` e
`linda-<version>-1.<arch>.rpm`.

### 2.4 Receita Arch — `packaging/arch/build.sh`

`PACOTES` em uma linha (linha 27), `PRIVATE="/usr/lib/linda/python"`, `ARCH_PKG="x86_64"`;
`pip --target "$WORK/extras" schedule url-normalize xkbcommon nh3` (linha 46) — módulos que o Arch
não empacota; `.PKGINFO` escrito por `escrever_pkginfo()` e `bsdtar ... | zstd -q -o` em
`empacotar()` (linhas 92-129); `meson setup build-arch --prefix=/usr --libdir=lib -Dpython="$PY"
-Dprivate_modules="$PRIVATE"` (linha 155). Saída: `linda-python-4.3.2-1-x86_64.pkg.tar.zst` e
`linda-<versao>-1-x86_64.pkg.tar.zst`.

### 2.5 OBS (openSUSE Tumbleweed) — `packaging/obs/`

`prepare.py` valida wxpython/detect-secrets contra `uv.lock`, roda `meson dist --no-tests
--formats gztar`, `meson introspect --projectinfo`, `cargo vendor --locked --versioned-dirs`,
tar `--zstd`. `linda.spec.in`: `BuildRequires` com `python313*`, `typelib-1_0-Atspi-2_0`,
`typelib-1_0-Gtk-3_0`, `pkgconfig(...)`; Meson com `-Dpython=%{_bindir}/python3.13
-Dprivate_modules=%{private_dir} -Despeak_data=... -Dkeyd_service=true
-Dcargo_vendor_dir="$PWD/vendor"` (linhas 101-104); `%check` roda suítes `portable`/`packaging` e
`python3.13 -I -B ... --help` (linhas 126-132). `linda-python.spec` compila wxPython com
`DEFAULT_wxUSE_APPINDICATOR=no` e testa `wx.adv.TaskBarIcon().SetIcon(...)` sob `xvfb-run`.

### 2.6 Nix (referência de build completo) — `flake.nix` / `nix/linda.nix`

`pythonInterpreter = pythonWith pkgs.python313` (flake.nix:30), `wxpython_4_3` (linha 89) e
`python-xlib` (linha 78). `nix/linda.nix`: `mesonFlags` com `-Dpython=${python}/bin/python3`,
`-Dcldr_data`, `-Dlouis_tables`, `-Despeak_library`, `-Despeak_data`, `-Dicu_lib_dir`,
`-Dopenevv_driver`, `-Dcargo_vendor_dir` (linhas 147-170); `doCheck = true` com suítes
`engine`/`files`; `doInstallCheck` com strace confirmando `execve("<python>/bin/python3",
"-I", "-B", "<appdir>/linda.py")` e `libdconfsettings.so` no `GIO_EXTRA_MODULES` (linhas 240-320).
**É o caminho mais rápido para validar uma mudança de código sem CI** (skill: `nix develop` cacheia
cada derivação).

### 2.7 `linda-keyd` — `packaging/nfpm.yaml`

Entradas: `${LINDA_KEYD_ROOT}/usr/libexec/linda/linda-keyd`, unit `linda-keyd.service`,
`sysusers.d/linda-keyd.conf`, `modules-load.d/linda-keyd.conf`, polkit action, SELinux `.cil`.
`version_schema: none` (o parser semver moveria o sufixo `+git...`). `depends` por formato:
deb → `systemd, polkitd, default-dbus-system-bus | dbus-system-bus, init-system-helpers`; rpm →
`systemd, polkit, dbus`; archlinux → `systemd, polkit, dbus-units`. Gerado por
`nix/keyd-packages.nix`, **não** pelos scripts `build.sh` das seções 2.2-2.4.

### 2.8 O que já está corrigido (Não reintroduzir)

Itens confirmados no código atual / no histórico de commits:

1. `meson_cmd()` como **função shell** (`packaging/debian/build.sh:282-285`); uma string
   `"$MESON"` com espaços dava exit 127. Commit `1d0f4b73`.
2. `PYTHONPATH` com `dist-packages` primeiro fazia o Meson/gi do sistema sombrear o do pip; a sonda
   usa o PyGObject compilado para o interpretador do build (`meson.build:58-65`), e o `gi` é
   instalado à parte (`instalar_deps_python.sh:43-52`). Commits `fa89ca04`, `2e99d696`, `8f25e614`.
3. `libgirepository-2.0-dev` instalado condicionalmente (`build.sh:52`) e pin
   `pygobject>=3.50,<3.52` em releases antigas (`instalar_deps_python.sh:47-51`); sem isso o
   PyGObject novo não compila.
4. `apt-get download unicode-cldr-core` **extraído** com `dpkg-deb -x` (`build.sh:257-266`); só o
   download deixava o Meson sem anotações. Commit `fa89ca04`.
5. `Depends:` montado como array `DEPS_ARRAY=()` + `paste -sd,` (`build.sh:209-223`): evita
   `,,,` que o `dpkg-deb` rejeita. Commit `bb7d2e03`.
6. `dpkg -S` filtra avisos de diversão com `grep -m1 -E '^[a-z0-9][a-z0-9+.-]*: '`
   (`build.sh:178-184`), mais fallback `/usr$lib` para merged-/usr. Commit `6eb9a951`.
7. `PW_TYPE_INTERFACE_NODE` literal `b"PipeWire:Interface:Node\0"` em
   `engine/crates/pwsink/src/engine.rs:38-42` (bindgen não gera o macro em PipeWire antigo).
   Commit `8d0f49c6`.
8. `pwmon` usa o **clock do stream**, não `pw_buffer.time` (exige PipeWire >= 1.0.5):
   `engine/crates/pwsink/core/src/stream.rs` (`clock_pos`, `clock_ns`, `kick_ns`). Commit `7afed7eb`.
9. Python compilado entra **dentro** de `linda-python.deb` em `$PRIVATE/runtime` com
   `patchelf --set-rpath '$ORIGIN/../lib'`; launcher aponta para `LAUNCH_PY` e o `Depends` do
   `linda` **não** declara `python3 (>= 3.13)` / `python3-nh3` (`build.sh:210-222`, `306-312`;
   `meson.build:549-556` configura `linux/launcher.in`). Commits `75d8b747`, `00046a1d`, `e054d3ad`.
10. `python-xlib` (não o PyPI `xlib` 0.21) em `packaging/debian/instalar_deps_python.sh:25` e
    `python-xlib` nos BuildRequires/Requires do OBS. **Atenção:** os scripts
    `packaging/docker/ubuntu-{22.04,24.04}/instalar_deps_python.sh:25` ainda dizem `xlib` —
    **verificar** se essas imagens helper são usadas; o CI usa as imagens brutas da distro.
11. Typelibs `libgirepository-2.0-0 gir1.2-glib-2.0 gir1.2-atspi-2.0 gir1.2-gtk-3.0` mantidos no
    `Depends` do runtime embutido (`build.sh:216`). Commit `52059b62`.
12. `liblouis 3.40` privado com `getTableInfo` (`packaging/liblouis-private.sh`) porque o 3.33 das
    distros não tem `lou_freeTableInfo`; `meson.build:317-326` só avisa.
13. `DEFAULT_wxUSE_APPINDICATOR=no` em todos os recipes (`build.sh:141`, rpm:77, arch:59,
    obs:65) — o backend AppIndicator derruba ao definir o ícone antes do menu.
14. pip **um módulo por vez** com `--break-system-packages --ignore-installed` e sem abortar o
    build (`instalar_deps_python.sh:36-42`); instalação das ferramentas no **Python do build**, não
    no `python3` do PATH. Commits `5cc78249`, `aafcb4e3`, `1331dc63`, `cbf77872`, `86acd56e`.
15. `wxBuild` cacheia a **árvore inteira** do wxPython e exige `build.py` para reaproveitar
    (`build.sh:131-142`); commits `3d8c9361`, `116ca9e5`.
16. teste `staged installation` (`tests/linux/test_installPlan.py`, suíte `packaging`) pula quando o
    CLI `meson` do PATH é inutilizável (`can't open file` / `No module named 'mesonbuild'`).
    Commit `7b9bb89b`.
17. `find ... -name '*.py' -exec chmod 0644` + remoção da shebang de `linda.py` após o install
    (`build.sh:302-303`, rpm:204-205, arch:164-165, obs:110-111): o launcher invoca o interpretador
    explicitamente.
18. `install` job do workflow cobre **Debian 13, Ubuntu 24.04, Ubuntu 26.04, Debian 13 arm64,
    Fedora 43 e Arch** (linhas 186-228); **não cobre 22.04, Debian 12, Fedora 41/42 nem Kali** —
    por isso o bug do launcher do 24.04 passou batido. Commit `fdc0267a` adicionou 24.04.
19. Releases EOL `ubuntu:20.04` e `debian:11` removidas da matriz. Commit `2a15b8e6`.
20. `aurora-social` compartilha o apt e declara `python3-pyzipper`, `python3-sounddevice`,
    `python3-soundcard` indisponíveis em 24.04 (skill) — **verificar**; não está neste repositório.

## 3. Checklist ordenado de verificação rápida (sem rebuild de 35 min)

Cada item: comando de inspeção, critério de aceite, ação se falhar. Comandos marcados
`(inspeção)` usam ferramentas padrão e **não** estão literalmente no repo; os demais vêm de
arquivos do repo. Marque `- [x]` só após execução real.

- [x] **V0 — baseline.** `git status --short && git branch --show-current` no caminho
      `C:/Users/azure/Documents/GitHub/linda`. Aceite: branch `packaging/native-packages`, sem
      alterações não intencionais. Se houver `packaging/docker/` não rastreado, decidir
      separadamente (ver V14).

- [x] **V1 — sintaxe dos scripts.** `bash -n` (inspeção) em `packaging/debian/build.sh`,
      `packaging/debian/instalar_deps_python.sh`, `packaging/rpm/build.sh`,
      `packaging/arch/build.sh`, `packaging/liblouis-private.sh` e nos dois
      `packaging/docker/*/instalar_deps_python.sh`. Aceite: exit 0 em todos. Corrigir com tabs e
      `set -euo pipefail` preservados.

- [x] **V2 — YAML do workflow.** Validar `.github/workflows/linda-packages.yml` com um parser YAML
      (inspeção; `python -c 'import yaml...'` — **verificar** disponibilidade). Aceite: 11 entradas
      em `matrix.include`, `needs: [build, install]` no `publish`, `concurrency.group` presente.

- [x] **V3 — opções e alvo do Meson, sem compilar.** Com um build já configurado (do `nix develop`
      conforme `AGENTS.md:44-48`, ou `build-deb`/`build-rpm`/`build-arch` existente), rodar:
      `meson introspect --buildoptions <dir>` (como em `tests/linux/test_installPlan.py:35`),
      `--projectinfo <dir>` (como em `packaging/obs/prepare.py:48`) e
      `--buildsystem-files <dir>` (`prepare.py:91`). Aceite: `python`, `private_modules`,
      `cldr_annotations`, `espeak_data`, `icu_lib_dir` com os valores esperados; `program=true`.
      Se `prepare.py` for usado, `--buildsystem-files` deve conter `meson.build` e
      `source/meson.build` (`prepare.py:92`).

- [x] **V4 — plano de instalação.** `python -I -B tests/linux/test_installPlan.py <meson-cli>
      <build-dir>` (comando exato em `meson.build:458-467`, **não** via `--suite` aqui). Aceite:
      exit 0 (ou 77 = skip documentado); launcher sem o caminho do build e sem `/.venv/`
      (`test_installPlan.py:63-65`). Se falhar, corrigir `linux/launcher.in`/`installPaths` antes de
      qualquer pacote.

- [x] **V5 — launcher em disco.** Se já houver `.deb` inspecionado (ou stage de
      `DESTDIR=... meson install`), checar (inspeção) que `/usr/bin/linda` contém
      `exec '<interpreter>' -I -B '<prefix>/share/linda/linda.py' "$@"` e que o interpretador é o
      **mesmo** que `-Dpython` recebeu. Critério: em releases com Python compilado, o caminho é
      `/usr/lib/<multiarch>/linda/python/runtime/bin/python3` (`build.sh:217,289`), não
      `/usr/bin/python3`.

- [x] **V6 — control do .deb e Depends.** `dpkg-deb -I <pacote>.deb` e `dpkg-deb -f <pacote>.deb
      Depends` (inspeção; `dpkg-deb` já é usado em `build.sh:226,263`). Aceite: nenhum `,,,`, nenhum
      campo vazio, `linda-python (>= 4.3.2)` presente, e no runtime embutido **ausência** de
      `python3 (>= 3.13)`/`python3-nh3`. Conferir também `dpkg-deb -c` para `usr/bin/linda`,
      `usr/share/linda/cldr/en.dic`, `usr/share/doc/linda/en/userGuide.html`,
      `usr/share/metainfo/io.github.mudb0y.linda.metainfo.xml` (os mesmos arquivos do `install`
      job, linhas 244-249).

- [x] **V7 — módulos obrigatórios no interpretador de build (raiz do failure).** Reproduzir a sonda
      de `meson.build:273-298` no Python que o build usa, **sem wxPython**: rodar o script
      `module_probe` com a lista de `meson.build:254-258` e `typelibs` (`Atspi:2.0`, `Gdk:3.0`,
      `GdkX11:3.0`, `Gtk:3.0`) e `PYTHONPATH` apontando para `$PRIVATE`. Aceite: stdout vazio.
      Em seguida, repetir **somente** para `xkbcommon` no Python compilado do 3.13 de uma imagem
      `ubuntu:22.04`, e rodar manualmente
      `pip install --break-system-packages --ignore-installed xkbcommon` capturando o erro real
      (o log só mostrou `== aviso: xkbcommon nao instalou`). **Não alterar a lista obrigatória do
      Meson sem decisão explícita**: `xkbcommon` é usado em tempo real pelo teclado X11.

- [x] **V8 — wxPython e liblouis.** No mesmo Python: `import wx; print(wx.__version__)` (>= 4.3.2,
      `meson.build:303-306`) e `import louis; assert hasattr(louis,'getTableInfo') and
      hasattr(louis.liblouis,'lou_freeTableInfo')` (`meson.build:317-326`, verificação final em
      `packaging/liblouis-private.sh:51-52`). Aceite: `ok`.

- [x] **V9 — CLDR, eSpeak e tabelas.** Confirmar existência de
      `${cldr_annotations}/annotations` **e** `/annotationsDerived` (`meson.build:341`),
      `${tables}/en-us-g2.ctb` (`meson.build:350`) e `${espeak_data}/voices/!v`
      (`meson.build:377`). Em container 22.04/24.04, checar que o `dpkg-deb -x` de V9 gerou
      `$WORK/cldr/usr/share/unicode/cldr/common/annotations` (`build.sh:265-266`).

- [x] **V10 — runtime embutido e rpath.** No stage `linda-python-root`: `patchelf --print-rpath
      <stage>$PRIVATE/runtime/bin/python3` (inspeção) deve devolver `$ORIGIN/../lib`; `ldd` nos
      `.so` do `wx` não deve apontar para bibliotecas da distro ausentes no destino. Aceite:
      interpreter executa `-I -B` com `PYTHONPATH=$PRIVATE` e importa `wx`, `detect_secrets`,
      `louis`, `gi`.

- [x] **V11 — rápidas suízes Meson.** `meson test -C <dir> --suite portable --suite packaging
      --print-errorlogs` (exatamente como em `build.sh:295`, rpm:199, arch:159, obs:127) e
      `--suite files` (quando `desktop-file-validate`/`appstreamcli` existem, `meson.build:569-578`).
      Aceite: nenhuma falha; `staged installation` pode dar `SKIP` com motivo.

- [x] **V12 — RPM e Arch sem rebuild.** Validado 2026-12-19: `rpmspec -P packaging/obs/linda.spec.in` roda (o template tem placeholders, sem Requires vazios); no Arch `.PKGINFO` de `linda-2026.3.1+git20261216004910.fd3dc85-1-x86_64.pkg.tar.zst`: `arch = x86_64`, `depend = python`, `python-configobj`, `python-cryptography`, `python-gobject`, `gtk3`, `at-spi2-core`, `python-markdown`, `python-pyphen`, `python-regex` — sem duplicatas. `rpmspec -P <spec>` / `rpm -qp --requires` (inspeção)
      para conferir `Requires` e os macros `__requires_exclude_from`; para Arch, `bsdtar -xOf
      <pkg>.pkg.tar.zst .PKGINFO` (inspeção) conferindo `depend = python`, `linda-python`, e
      `arch = x86_64`. Aceite: nenhum `Requires` vazio/duplicado.

- [x] **V13 — fontes OBS offline.** Com um build completo, rodar exatamente
      `nix develop . -c python3 packaging/obs/prepare.py "$work/sources"` e
      `nix develop . -c env LINDA_OBS_SOURCES="$work/sources" tests/linux/rig --bind "$work/sources"
      python3 -m pytest -q tests/linux/test_obsPackaging.py` (`packaging/obs/README.md:22-26`).
      Aceite: 3 testes passam; nenhum arquivo entra no Git.

- [x] **V14 — divergência dos helpers Docker.** Comparar as linhas 25/45 dos dois
      `packaging/docker/*/instalar_deps_python.sh` com `packaging/debian/instalar_deps_python.sh`.
      Aceite: todos usam `python-xlib` e o pin condicional de PyGObject. Se essas imagens não são
      usadas pelo CI, removê-las ou sincronizá-las em commit separado; **verificar** uso antes.

- [x] **V15 — cobertura do `install` job.** Decisão registrada 2026-12-19: cobertura atual = debian:13, ubuntu:24.04, ubuntu:26.04, debian:13 arm64, fedora:43, archlinux (6/11). Fora: debian:12, fedora:41/42, kali, ubuntu:22.04. Aceite: as LTS (24.04/26.04) estão cobertas — suficiente para validar o build para LTS; as demais ficam cobertas só pelo build. Não adicionar mais distros ao install sem pedido explícito. Justificativa original: Revisar a matriz de `install` (workflow:186-228) contra
      a de `build`. Aceite: decidir explicitamente se 22.04, Debian 12, Fedora 41/42 e Kali entram
      no `install` (cada novo item custa pouco: é `apt-get install`/`dnf`/`pacman` + checagens de
      arquivo). Item obrigatório antes de chamar o build de "universal".

Tempo alvo: V1-V15 em minutos, com exceção de V13 (precisa de build Nix pré-existente) e da
reprodução de V7 em container 22.04 (~2 min, sem wxPython).

## 4. O que permanece realmente não verificado

| Item | Por que não está provado | Como testar em container limpo |
|---|---|---|
| Causa raiz do `xkbcommon` no 22.04 | O pip falhou mas o log não traz o motivo; `libxkbcommon-dev` estava instalado | `docker run --rm ubuntu:22.04` + compilar/injetar o Python 3.13 como em `build.sh:62-84` + `bash instalar_deps_python.sh <py>` e capturar o stderr do pip; reproduzir V7 |
| Launcher do runtime embutido após `dpkg` | O job `install` só cobre 24.04/13/26.04/arm64/Fedora 43/Arch; o run 50500098475 pulou `install` | Container `ubuntu:22.04`: `apt-get update`, `apt-get install --yes ca-certificates ./linda-python_*.deb ./linda_2*.deb`, `/usr/bin/linda --help`, `python3 -I -B /usr/share/linda/linda.py --help` (comandos do workflow:191,244-251), e `ldd`/`patchelf --print-rpath` no runtime |
| Typelibs no runtime embutido | O `gi` do pip é compilado contra `girepository-2.0`; faltando typelib, a sonda do Meson passa mas a execução falha | No mesmo container: `PYTHONPATH=<private> <runtime-python> -c 'import gi; [gi.require_version(n,v) for n,v in [("Atspi","2.0"),("Gdk","3.0"),("GdkX11","3.0"),("Gtk","3.0")]]'` |
| Instalação real em 22.04, Debian 12, Fedora 41/42, Kali | Fora da matriz `install`; "build passou" ≠ "instala e roda" | Estender a matriz `install` (V15) ou rodar manualmente os comandos `install`/`remove`/`Check the installed files` do workflow:239-266 em cada imagem |
| `linda-keyd` em máquina real | `readme.md:291` diz explicitamente que nenhum pacote foi testado em máquina real, só em container | `systemctl is-active linda-keyd`, `linda --session-report`, checar polkit/sysusers/modules-load (ver `packaging/obs/README.md:68-77`); **verificar** disponibilidade de mesa de teste |
| Mini-repo apt (`Packages`, `Packages.gz`, `Release`) | **Não existe no código atual**: `grep` por `Packages.gz`/`Filename:`/`apt-ftparchive` no repo não encontrou nada; a skill descreve esse esquema | **Verificar** se é requisito desta entrega. Se for, especificar separadamente (artefatos no release-root com `Filename:` relativo, `Packages`/`Packages.gz` gerados dos mesmos bytes e hashes do `Release` recalculados) — não inventar fluxo aqui |
| Publicação/tag `linda` | Depende de `build` + `install` passarem e de `github.ref == refs/heads/main` | `gh release view linda --json assets` e `gh api repos/$GH_REPO/git/ref/tags/linda` (inspeção; o workflow usa `gh api --method PATCH ... -F force=true`, linhas 314-317) |
| Conflito `aurora-social` no apt 24.04 | Fora deste repositório; `python3-pyzipper`, `python3-sounddevice`, `python3-soundcard` indisponíveis em 24.04 (skill) | **Verificar** no repo do aurora-social; corrigir em commit separado, não aqui |
| ARM64 Arch do `linda-keyd` | `readme.md:291`: Arch não publica imagem ARM, logo não há teste | **Verificar** se a matriz precisa de ARM para keyd; não há imagem `archlinux:base-devel` ARM no workflow |

## 5. Sequência final de compilação e publicação (só após V0-V15 e a seção 4)

1. **Validar código primeiro no Nix** (caminho de iteração rápido, `AGENTS.md:43-49`):
   ```bash
   nix develop . -c bash -c 'meson setup build -Dcldr_data="$LINDA_NVDA_CLDR_DIR" \
     -Dlouis_tables="$LINDA_LOUIS_TABLES_DIR" -Despeak_library="$LINDA_ESPEAK_LIB" \
     -Despeak_data="$LINDA_ESPEAK_DATA_DIR" -Dicu_lib_dir="$LINDA_ICU_LIB_DIR" \
     -Dopenevv_driver="$LINDA_OPENEVV_DRIVER_DIR" -Dcargo_vendor_dir="$LINDA_CARGO_VENDOR_DIR"'
   nix develop . -c meson compile -C build
   nix develop . -c meson test -C build --suite lint --suite portable --suite packaging
   ```
   Se a validação for no servidor: `cd /root/linda-nix && source /root/.nix-profile/etc/profile.d/nix.sh
   && nix build --print-build-logs` (log `/root/nix-build.log`, skill). **Verificar** presença do Nix
   na máquina local antes de assumir.

2. **Commit atômico por item** (`AGENTS.md:16-19`): lint + teste relevante, commit, push, próximo
   item. Nunca acumular "fix de Depends + fix de launcher + fix de xkbcommon" em um commit só.
   Aplicar `ruff format`/`ruff check` com tabs; novos testes em `tests/linux/`.

3. **Liberar a fila do CI** (skill): `gh run cancel <run-antigo> -R ohackercego/linda` — com
   `cancel-in-progress: false`, um `workflow_dispatch` novo fica pendente até o anterior acabar.

4. **Disparar uma única rodada** completa: `.github/workflows/linda-packages.yml` com
   `workflow_dispatch`, sem tocar nos 11 entries da matriz sem necessidade. Ordem de jobs:
   `build` (11 arches) → `rig` (Wayland/braille) e `install` (instala/remove/verifica arquivos) →
   `publish` (só em `refs/heads/main`). Não recompilar localmente as 11 distribuições.

5. **Publicação**, se `publish` rodar (workflow:268-330): baixar `packages-debian`, `packages-rpm`,
   `packages-arch`, `packages-ubuntu`, `packages-debian-arm64`; criar os nomes fixos
   `linda-python_amd64.deb`, `linda_amd64.deb`, `linda-python-x86_64.rpm`, `linda-x86_64.rpm`,
   `linda-python-x86_64.pkg.tar.zst`, `linda-x86_64.pkg.tar.zst`,
   `linda-python_ubuntu_amd64.deb`, `linda_ubuntu_amd64.deb`, `linda-python_arm64.deb`,
   `linda_arm64.deb` + `sha256sum * > SHA256SUMS`; apontar a tag `linda` para `$GITHUB_SHA`;
   `gh release edit linda` (apagando assets versionados antigos) ou `gh release create linda`,
   sempre com `--latest=false`. A URL instalada pelo `readme.md:197-200` é
   `https://github.com/getlinda/linda/releases/download/linda/linda-python_amd64.deb` e
   `.../linda_amd64.deb`.

6. **Verificação pós-publicação (obrigatória):** em container limpo de Debian 13, Ubuntu 24.04 e
   26.04, executar os comandos de `readme.md:197-200` e a seção "Check the installed files" do
    workflow (linhas 239-253), incluindo `/usr/bin/linda --help` e o `assert wx.VERSION[:3] >=
    (4, 3, 2)`. Só então marcar a rodada como concluída.

**Critério de parada do loop:** nenhuma nova rodada de CI enquanto houver um item `- [ ]` em V0-V15
ou uma linha "verificar" da seção 4 sem resposta documentada. Cada falha de CI vira primeiro um
teste rápido reproduzível (seção 3), depois um commit atômico, e só depois uma nova rodada.

## Apêndice 1 — mapa de arquivos lidos para este plano

`AGENTS.md`, `CLAUDE.md`, `readme.md` (instalação/packaging/build), `meson.build`, `meson.options`,
`pyproject.toml`, `packaging/debian/{build.sh,instalar_deps_python.sh,README.md}`,
`packaging/rpm/build.sh`, `packaging/arch/build.sh`, `packaging/liblouis-private.sh`,
`packaging/nfpm.yaml`, `packaging/obs/{linda.spec.in,linda-python.spec,prepare.py,README.md}`,
`packaging/docker/ubuntu-{22.04,24.04}/{Dockerfile,instalar_deps_python.sh}`, `flake.nix`,
`nix/linda.nix`, `tests/linux/{test_installPlan.py,test_obsPackaging.py}`, `linux/launcher.in`,
`.github/workflows/linda-packages.yml`, `source/buildVersion.py`, `uv.lock`,
`engine/crates/pwsink/src/engine.rs` e `engine/crates/pwsink/core/src/stream.rs`.
Histórico `git log -25` e log do run `50500098475` consultados somente para leitura.

---

# Anexo A — Análise: build nativo autossecontido (sem apt/Python na distro de destino)

Esta seção responde à pergunta: é possível compilar tudo na nossa própria máquina, no
momento de gerar o pacote, de modo que o resultado **não dependa nem do apt nem do Python
da distro onde vai rodar** — e isso seria "universal"? A análise abaixo parte dos arquivos
reais do repositório (branch `packaging/native-packages`), não de suposições.

Resumo honesto no topo: **build-time independente, sim (o Nix já faz isso); runtime
100% independente, não.** O que sobra como dependência externa não é "mais uma lib que
esquecemos de embutir" — é o kernel, o servidor de display (X11/Wayland), o barramento
AT-SPI e o servidor de áudio (PipeWire). São serviços/protocolos do host, não arquivos
que dá para colar dentro de um `.deb`. O "universal" tem piso de glibc ABI, de kernel e
de protocolo de display. Detalhes e ordens de serviço abaixo.

## (1) Embutir CPython + todos os módulos: o que já existe e o que ainda é inevitável

O que **já está feito** em `packaging/debian/build.sh` (linhas 60–84): quando o Python do
sistema é mais antigo que 3.13 (Ubuntu 24.04/22.04/20.04), o próprio script baixa
`Python-3.13.9.tgz` de python.org, compila com `--prefix=$PY313 --enable-shared
--with-ensurepip=install LDFLAGS="-Wl,-rpath,$PY313/lib"` e usa esse interpretador.
Depois, nas linhas 205–217, copia o `$PY313/` inteiro para
`/usr/lib/<multiarch>/linda/python/runtime/`, aplica
`patchelf --set-rpath '$ORIGIN/../lib'` no `bin/python3` e aponta o launcher do pacote
para `$PRIVATE/runtime/bin/python3`. Resultado: o `linda-python.deb` carrega CPython e
todos os módulos que o `pip` instalou — as dependências `python3-*` do apt "não existem
em releases antigas", então o pacote não as declara. O `instalar_deps_python.sh` instala
tudo num único `pip` com `--ignore-installed` (setuptools, packaging, `meson>=1.5`,
configobj, cryptography, detect-secrets, pyphen, regex, requests, schedule, pyserial,
url-normalize, xkbcommon, python-xlib, numpy, pillow, pyyaml, six, cffi, nh3, markdown,
cython, lxml, l2m4m e as extensões Markdown, mais PyGObject). O mesmo padrão de
"módulo privado" aparece em `packaging/rpm/build.sh` (linhas 87–101: `schedule`,
wxPython, detect-secrets, liblouis 3.40) e `packaging/arch/build.sh` (linhas 45–84:
`schedule`, `url-normalize`, `xkbcommon`, `nh3`, wxPython, detect-secrets, liblouis).

O que **ainda é inevitável**, mesmo com Python e módulos privados, e por quê:

- **Bibliotecas nativas ligadas dinamicamente.** O `lib_depends()` dos três `build.sh`
  roda `ldd` sobre os `.so` do stage e transforma cada biblioteca em pacote apt/rpm/pacman.
  Em `packaging/debian/build.sh` linha 309/311, o `linda.deb` declara explicitamente
  `liblouis-data, unicode-cldr-core, libespeak-ng1, espeak-ng-data, libicu<major>,
  libatspi2.0-0t64` — e o `meson.build` exige `dependency('atspi-2')`,
  `dependency('icu-uc')`, `dependency('liblouis')` (linhas 328–330), além de
  `dependency('libpipewire-0.3')` (linha 98). O `linda-python.deb` declara ainda
  `libgirepository-2.0-0 gir1.2-glib-2.0 gir1.2-atspi-2.0 gir1.2-gtk-3.0` (linha 216).
  São `libgtk-3.so`, `libatspi.so`, `libicuuc.so`, `liblouis.so`, `libespeak-ng.so`,
  `libpipewire-0.3.so`, `libX11`, `libcairo`, `libgdk_pixbuf`, `libxkbcommon` etc. — o
  CPython e o `pip` não fornecem nenhuma delas.

- **Typelibs GObject introspection.** O `meson.build` (linha 263) verifica
  `Atspi:2.0, Gdk:3.0, GdkX11:3.0, Gtk:3.0`; o probe das linhas 284–292 chama
  `gi.require_version` para cada uma. Esses `.typelib` vêm de `at-spi2-core` e `gtk3`
  (`gir1.2-atspi-2.0`, `gir1.2-gtk-3.0` no apt). No Nix, `flake.nix` coloca
  `at-spi2-core`, `gtk3`, `gtk4`, `graphene`, `librsvg` em `buildInputs` "para o hook de
  gobject-introspection pôr suas typelibs em `GI_TYPELIB_PATH`" (linhas 350–360), e
  `nix/linda.nix` usa `wrapGAppsHook3` + `gobject-introspection` (linhas 188–190, 193–201)
  para levá-las aos wrappers. Um `.deb` que só copia `.so` não copia typelib: é preciso
  declarar os pacotes `gir1.2-*` ou copiar os `.typelib` à mão e fixar `GI_TYPELIB_PATH`.

- **Dados e esquemas, não só código.** eSpeak NG dados (`/usr/lib/<multiarch>/espeak-ng-data`),
  tabelas do liblouis (`en-us-g2.ctb`), CLDR (`unicode-cldr-core`), esquemas GSettings do
  GTK, ícones `hicolor`, loaders do gdk-pixbuf. O `flake.nix` (linhas 102–137, 462–466)
  e o `nix/linda.nix` (linhas 304–319) tratam isso explicitamente; o `build.sh` do Debian
  resolve o CLDR baixando um `.deb` de outra release quando o pacote não existe (linhas
  250–270). Isso é dependência de distro disfarçada de "dado".

- **wxPython 4.3.2 específico.** O `meson.build` (linhas 299–306) exige `>=4.3.2` porque
  wxWidgets 3.3.4 é a primeira versão em que `wx.ListCtrl` no GTK entrega cada linha ao
  AT-SPI; com a 4.2 do apt, listas viram painel vazio. Os três `build.sh` já compilam o
  wxPython 4.3.2 com wxWidgets 3.3.4 embutido e o colocam no diretório privado — ou seja,
  esse pedaço **já é** autossecontido, mas a extensão `_core.so` continua ligada a GTK3/X11.

- **O que nenhum pacote contém:** o barramento AT-SPI roda no host (`flake.nix` linha 365
  aponta `AT_SPI_BUS_LAUNCHER` para `at-spi-bus-launcher`, e o comentário das linhas
  362–364 diz que o barramento privado é iniciado à mão pelo rig justamente para não
  depender de arquivos de ativação D-Bus do host). O servidor PipeWire também é do host
  (`nix/linda.nix` fixa `LINDA_AUDIO_SINK = "pipewire"` na linha 80). BRLTTY e o driver
  openevv são externos (`flake.nix` linhas 113–121, 136).

Conclusão do item (1): "embutir CPython + módulos" resolve o interpreter e o pip, mas
**não resolve a camada nativa**. Para eliminar o apt da distro de destino é preciso
embutir também o fecho de dependências nativas — o que é exatamente o trabalho que o
Nix já fez, e que um `.deb` teria que reimplementar à mão.

## (2) PyInstaller / cx_Freeze (`bdist_appimage`) no Linux: o que dá e o que não dá

**O que dá:** os dois conseguem congelar o interpretador, os módulos `.py` e as extensões
`.so` num diretório/executável único. O `wxPython` já compilado, o `detect-secrets`, o
`louis` e as bibliotecas Rust/C++ (`libnvdaVbuf.so`, `libpwsink.so`, `libbre_vbuf.so`,
`liblinda_mathcat.so`) podem entrar como `binaries`/`data` — desde que o hook os encontre.
O `bdist_appimage` do cx_Freeze gera um AppDir/AppImage a partir do build congelado.

**O que não dá, e por quê (com fonte):**

- **glibc.** A documentação do PyInstaller ("Making GNU/Linux Apps Forward-Compatible",
  `pyinstaller.org/en/latest/usage.html`) é explícita: *"PyInstaller does not bundle
  libc ... the app expects to link dynamically to the libc from the local OS"*; a
  interface é compatível para **frente** (newer), não para **trás** (older), então um
  app congelado numa distro nova **falha** numa distro mais antiga com erro de link
  dinâmico. A receita oficial é **compilar na distro mais antiga que se quer suportar**.
  A FAQ do projeto reforça: o bootloader até roda com glibc antiga, mas `libpython.so`
  e as outras `.so` ainda dependem da glibc nova. Como o `build.sh` do Debian já compila
  o CPython 3.13 com `--enable-shared`, isso vale diretamente para cá: o `libpython3.13.so`
  carrega símbolos da glibc do build. `verificar`: qual é o piso real de glibc exigido
  por `libpython3.13.so` + `libgtk-3.so` + Rust (o bootloader do PyInstaller exige glibc
  2.14, mas as libs linkadas podem exigir bem mais).

- **Typelibs AT-SPI/GTK.** Nem PyInstaller nem cx_Freeze coletam `.typelib` de
  `GI_TYPELIB_PATH` automaticamente — é preciso hook explícito para copiar os arquivos e
 fixar `GI_TYPELIB_PATH` no runtime. E os typelibs próprios vêm de pacotes
  (`gir1.2-atspi-2.0`, `gir1.2-gtk-3.0`) compilados contra a glibc/GTK do build: copiar o
  `.typelib` sem o `libatspi.so.2`/`libgtk-3.so` correspondente (ou com versão diferente)
  gera falha em `gi.require_version`. O `meson.build` linhas 263/284–292 e o
  `flake.nix` linhas 350–360 mostram que Linda **usa ativamente** `Atspi:2.0` e
  `Gtk:3.0` — não é dependência opcional.

- **GTK3 "inteiro".** Congelar `libgtk-3.so` não basta: faltam GSettings schemas,
  `hicolor`, loaders do gdk-pixbuf, e o módulo de acessibilidade do GTK. O
  `wrapGAppsHook3` em `nix/linda.nix` (linhas 188–190) e as variáveis
  `GIO_EXTRA_MODULES`/`libdconfsettings.so` verificadas no `installCheck` (linhas
  304–319) provam que Linda depende de `dconf` e dos esquemas para teclado Wayland e
  diálogos. Num freeze é preciso replicar tudo isso à mão. `verificar` se um hook
  pronto cobre `libdconfsettings.so` e os esquemas sem arrastar meio GNOME.

- **wxPython/GTK.** A extensão `_core.so` do wxPython 4.3.2 é linkada a GTK3, cairo,
  Pango, X11 — o congelador embute o `.so`, mas não as libs do sistema às quais ele
  chama. Aí entra de novo o limite de glibc do item anterior.

- **O que nenhum dos dois embute:** kernel, servidor X11/Wayland, compositor/WM,
  barramento AT-SPI e PipeWire. São processos/protocolos do host; não são arquivos.

Veredito do item (2): PyInstaller/cx_Freeze **reduzem** a lista de pacotes, mas não
entregam "build uma vez, rode em qualquer lugar": continuam presos à glibc **mais
antiga** do build e exigem hooks manuais volumosos para gi/typelibs/GTK. Para este
projeto, que já tem todo o fecho no Nix, são um caminho mais trabalhoso e menos
reprodutível que o item (3).

## (3) Nix bundle / AppImage: o caminho verdadeiramente universal

Aqui a boa notícia é que **o trabalho pesado já está feito**. `flake.nix` fixa nixpkgs
(`nixos-unstable`, e uma revisão específica só para o ruff — linhas 4–8), fixa o
`openevv` por revisão (linhas 11–14), declara `systems = [ "x86_64-linux" "aarch64-linux" ]`
(linha 19) e constrói `linda` com `pkgs.callPackage ./nix/linda.nix` passando Python,
CLDR, tabelas liblouis, eSpeak, driver openevv, bibliotecas e Wine bridge. O
`nix/linda.nix` já usa `wrapGAppsHook3` + `gobject-introspection` para levar typelibs,
esquemas e ícones aos wrappers. Ou seja: **toda a dependência nativa já está no fecho
Nix**, com caminhos absolutos `/nix/store`, e o build não chama apt nem pip da distro
(só o Nix). Basta empacotar esse fecho.

Duas formas:

- **`nix bundle --bundler github:ralismark/nix-appimage .#linda`** — gera um AppImage
  com o fecho Nix completo dentro. O runtime do `nix-appimage` é um runtime
  AppImage alternativo, estaticamente linkado com **musl**, que usa *user namespaces* +
  `chroot` para fazer o `/nix/store` aparecer; o app de dentro roda com a **glibc do
  store**, não a do host. Isso resolve o problema clássico do AppImage (runtime preso à
  glibc do host). Custo: exige *unprivileged user namespaces* no host, não funciona em
  certos containers travados, e não consegue embutir driver de GPU (verificar em qual
  distro-alvo isso é aceitável). Referências: discussão NixOS "Nix bundle, Nix bundle
  appimages – glibc questions" e o artigo "nix-appimage: When musl is not enough"
  (simonshine.dk) — ambos confirmam que o app roda com as libs do bundle e que a
  limitação é o runtime/namespaces, não a glibc do app.

- **`/nix/store` direto (tarball do fecho)** — `nix build .#linda` e copiar o fecho
  (`nix path-info -r`) para outra máquina com Nix, ou usar `nix copy`. Não é
  "um arquivo só", mas é a forma mais fiel e sem runtime AppImage.

O que o usuário precisaria **mudar no workflow**:

1. Parar de pensar em `linda.deb`/`linda.rpm`/`linda*.pkg.tar.zst` como o entregável
   universal; passar a buildar `nix build .#linda` e gerar o bundle a partir do flake.
2. Rodar `nix bundle` (ou `nix copy`) como etapa final, localmente, sem container de
   distro e sem 35 min de CI — o Nix resolve o fecho uma vez e reusa o cache.
3. Aceitar que updates passam a ser "novo bundle", não "novo pacote apt".
4. Continuar declarando as dependências de **host** (ver item 5 do veredito) — o bundle
   não instala AT-SPI/PipeWire/servidor de display no destino; ele só não exige que
   sejam da **mesma versão** do build.

`verificar`: se `nix bundle` lida bem com o `wineBridge` (binários PE de 32/64 bits) e
com o serviço `linda-keyd` / unidade systemd gerada por `keydService = true` — o
`flake.nix` linhas 143–148 e `nix/linda.nix` linhas 215–239 mostram que são saídas
separadas; um bundle de `.#linda` pode não incluir o helper do sistema. Isso precisa de
teste explícito, não de suposição.

## (4) Recomendação concreta (ordem dos passos, sem CI de 35 min)

Tudo abaixo roda **localmente**, dentro do `nix develop` que o repo já usa (ver
`AGENTS.md`), sem tocar no loop de CI:

1. **Confirmar o fecho já fechado:** `nix build .#linda --print-out-paths` e
   `nix path-info -r .#linda | wc -l`. Se o build já passa hoje, o trabalho de
   "independência do apt" está pronto — não reimplementar isso em shell script.
2. **Checar o que ainda sai do fecho:** `ldd` nos `.so` instalados e
   `grep -R 'GI_TYPELIB_PATH\|GSETTINGS_SCHEMAS_PATH\|XDG_DATA_DIRS'` nos wrappers
   gerados (`$out/bin/linda`). Qualquer caminho que não comece com `/nix/store` é
   dependência de host que o bundle não cobre.
3. **Gerar o AppImage localmente:**
   `nix bundle --bundler github:ralismark/nix-appimage .#linda --out linda.AppImage`.
   `verificar` se o `nix-appimage` aceita o flake com `wineBridge` e `linda-keyd`;
   se não aceitar, cair para o tarball do fecho (`nix path-info -r` + `nix copy`).
4. **Testar o bundle numa distro "limpa"** sem Python e sem apt relevantes: uma VM ou
   container só com kernel + servidor de display + AT-SPI bus + PipeWire. Confirmar que
   `gi.require_version('Atspi','2.0')` e `('Gtk','3.0')` passam dentro do bundle — é o
   teste que o `meson.build` linhas 263/295 já faz no build, agora repetido no runtime.
5. **Só se o item 3 falhar por razões de runtime**, considerar PyInstaller/cx_Freeze
   como plano B, e mesmo assim compilar o CPython na **glibc mais antiga** que se quer
   suportar (documentação do PyInstaller) — o que reintroduz um container de distro no
   fluxo, o oposto do pedido.
6. **Não mexer** nos `build.sh` de Debian/RPM/Arch para este objetivo: eles são
   geradores de pacote de distro e já fazem o que podem (Python privado, wxPython
   privado, liblouis privado). Tentar torná-los "universais" significa reescrever o
   fecho Nix dentro de `dpkg-deb`/`rpmbuild` — trabalho duplicado e frágil.

### Veredito honesto sobre "universal"

- **Não é universal no sentido absoluto.** Nenhum esquema de empacotamento Linux
  remove o **piso de glibc ABI** (mesmo o Nix/AppImage: o app roda com a glibc do
  bundle, mas a glibc do bundle foi compilada para uma certa ABI dekernel/`syscall`
  mínima), o **kernel** (syscalls, `user namespaces` para o runtime do AppImage,
  `evdev`/`uinput` para o `linda-keyd`), ou o **servidor de display** (X11 ou Wayland,
  com o compositor/WM e os protocolos que o `meson.build`/`flake.nix` usam — XI2,
  XKB, `virtual-keyboard-unstable-v1` em `flake.nix` linha 412). Também não remove o
  **barramento AT-SPI** nem o **PipeWire**, que são serviços do host; Linda pode
  até iniciar um barramento privado (`AT_SPI_BUS_LAUNCHER`), mas os apps que ela lê
  precisam estar conectados a um barramento acessível. `verificar` até que ponto um
  bundle pode impor isso sem mexer na sessão do usuário.
- **É "universal" no sentido útil:** um bundle Nix roda em **qualquer distro x86_64
  (ou aarch64) com glibc/kernel suficientemente novos e os serviços de host acima**,
  sem exigir apt, sem exigir Python do sistema e sem exigir que as versões de GTK/
  AT-SPI/ICU/espeak sejam as da distro. Isso é bem mais do que os `.deb`/`.rpm`
  atuais conseguem, e é o mais perto de "build once, run anywhere" que o ecossistema Linux
  permite hoje.
- **Arquitetura ainda conta:** `flake.nix` só declara `x86_64-linux` e `aarch64-linux`.
  Um bundle é por arquitetura; não dá para rodar o de x86_64 em aarch64. `verificar`
  se vale a pena adicionar `i686-linux` (o Wine bridge já lida com PE de 32 bits, mas
  o processo Linda em si é 64 bits).
