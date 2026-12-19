# Imagem de build do Linda para uma release Linux (padrão: Ubuntu 24.04 LTS).
#
# A base é a distro de destino: o .deb gerado aqui instala nela (mesma glibc e
# mesmas sonames). Ela traz TODAS as dependências prontas, uma vez, em camadas:
#   - pacotes do apt que o build.sh usa
#   - Python 3.13 compilado em /opt/python313 (a 24.04 só tem 3.12)
#   - os módulos Python (instalar_deps_python.sh) no 3.13
#
# Uso (o wxPython compilado vem montado, para não recompilar a cada rodada):
#   docker build -t linda-build:24.04 packaging/docker/ubuntu-24.04
#   docker run --rm -v /root/wx-cache:/wx -v /root/linda-src:/src:ro \
#     -e WX_BUILD=/wx -e LINDA_PYTHON=/opt/python313/bin/python3 \
#     linda-build:24.04 bash -lc \
#       "cd /src && cp -r . /tmp/src && cd /tmp/src && bash packaging/debian/build.sh /out"
ARG BASE=ubuntu:24.04
FROM ${BASE}

ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update -qq && apt-get install -y -qq --no-install-recommends \
      ca-certificates curl git gettext pkg-config ninja-build xz-utils \
      dpkg-dev file binutils g++ make gcc \
      libatspi2.0-dev libicu-dev liblouis-dev liblouis-data libespeak-ng-dev \
      libpipewire-0.3-dev clang libclang-dev \
      python3 python3-dev python3-pip python3-gi python3-louis \
      gir1.2-atspi-2.0 gir1.2-gtk-3.0 \
      libgtk-3-dev libglu1-mesa-dev libgstreamer1.0-dev \
      libgstreamer-plugins-base1.0-dev libsm-dev libxinerama-dev libxtst-dev \
      libxxf86vm-dev libexpat1-dev libgbm-dev libjpeg-dev libnotify-dev \
      libpng-dev libtiff-dev libwebp-dev libpcre2-dev libsdl2-dev \
      libwayland-dev wayland-protocols xvfb libxkbcommon-dev libxkbcommon-x11-dev \
      libx11-dev libcairo2-dev libgdk-pixbuf-2.0-dev libxss-dev \
      python3-numpy python3-pil python3-yaml python3-setuptools python3-six \
      cython3 m4 autoconf automake libtool python3-brlapi \
      build-essential zlib1g-dev libssl-dev libbz2-dev libreadline-dev \
      libsqlite3-dev libffi-dev liblzma-dev tk-dev uuid-dev wget \
    && rm -rf /var/lib/apt/lists/*

# Python 3.13 (a release só tem 3.12): compartilhado, com pip e rpath
RUN cd /tmp && curl -fsSLO https://www.python.org/ftp/python/3.13.9/Python-3.13.9.tgz \
    && tar xzf Python-3.13.9.tgz && cd Python-3.13.9 \
    && ./configure --prefix=/opt/python313 --enable-shared --with-ensurepip=install \
         LDFLAGS="-Wl,-rpath,/opt/python313/lib" > /dev/null \
    && make -j"$(nproc)" > /dev/null 2>&1 && make install > /dev/null \
    && cd /tmp && rm -rf Python-3.13.9*

# as ferramentas do build e os módulos Python que o Meson verifica
COPY instalar_deps_python.sh /tmp/instalar_deps_python.sh
RUN bash /tmp/instalar_deps_python.sh /opt/python313/bin/python3 \
    && rm /tmp/instalar_deps_python.sh

ENV PATH=/opt/python313/bin:$PATH \
    LINDA_PYTHON=/opt/python313/bin/python3 \
    LD_LIBRARY_PATH=/opt/python313/lib
