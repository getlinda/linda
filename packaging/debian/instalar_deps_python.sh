#!/bin/bash
# Instala, num único pip, TODOS os módulos Python que o build do Linda precisa
# no interpretador escolhido (o do sistema ou o 3.13 compilado).
#
# Uso: instalar_deps_python.sh <caminho do python>
#
# Por que num pip só: cada `pip install` separado custa ~2 s de resolução e
# deixava o build descobrindo módulo faltando um a um. Aqui vai tudo junto,
# com --ignore-installed (não depende do que a distro já tem) e sem falhar o
# build: o Meson é quem decide o que é obrigatório.
set -u
PY="${1:?informe o interpretador}"
# pip < 23 (Ubuntu 22.04 tem 22.0) nao aceita --break-system-packages
if "$PY" -m pip install --help 2>/dev/null | grep -q -- "--break-system-packages"; then
  PIP_FLAGS="--break-system-packages"
else
  PIP_FLAGS=""
fi
"$PY" -m pip --version >/dev/null 2>&1 || {
  echo "instalar_deps_python.sh: $PY sem pip" >&2
  exit 1
}

# módulos que o Meson verifica (os que não são do sistema) + as ferramentas
# do build (setuptools/packaging/meson) + as dependências do guia do usuário
MODULOS=(
  # o Meson do sistema pode ser anterior ao 1.4 (Ubuntu 24.04 tem 1.3.2); o
  # piso garante que o pip traga um que o projeto aceita
  setuptools packaging "meson>=1.5"
  configobj cryptography detect-secrets pyphen regex requests schedule
  pyserial url-normalize xkbcommon python-xlib numpy pillow pyyaml six cffi nh3
  markdown cython
  lxml l2m4m==1.0.4 markdown-link-attr-modifier mdx-gh-links mdx-truly-sane-lists
  pymdown-extensions
)

# O PyGObject (gi) é binário e não vem no pip como o do sistema: tenta compilar
# (o apt já trouxe libgirepository e cairo). Sem ele o Meson avisa, não quebra
# o nosso script.

echo "== instalando ${#MODULOS[@]} módulos Python em $PY"
# Um módulo que não compila (ex.: xkbcommon sem o libxkbcommon-dev) aborta o pip
# inteiro e os outros se perdem: instala um a um e segue, contando os que falham.
FALHAS=0
for m in "${MODULOS[@]}"; do
  "$PY" -m pip install $PIP_FLAGS --ignore-installed -q "$m" \
    >/dev/null 2>&1 || { echo "== aviso: $m nao instalou"; FALHAS=$((FALHAS + 1)); }
done
# O PyGObject (gi) compila e pode falhar: tenta sozinho para não
# derrubar os outros módulos (o apt traz o do sistema).
# O PyGObject mais novo exige girepository-2.0, que não existe nas releases
# antigas (Ubuntu 22.04, Debian 11/12): nelas fica na 3.50, que usa a 1.0.
if pkg-config --exists girepository-2.0; then
  GI_PKG="pygobject>=3.52"
else
  GI_PKG="pygobject>=3.50,<3.52"
fi
"$PY" -m pip install $PIP_FLAGS --ignore-installed -q "$GI_PKG" >/dev/null 2>&1 || echo "== aviso: PyGObject nao instalou"
echo "== módulos Python instalados"
