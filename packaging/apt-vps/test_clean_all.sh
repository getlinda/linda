#!/bin/bash
# uso: test_clean_all.sh <imagem> <suite-apt|rpm> <nome>
IMG="$1"; SUITE="$2"; NOME="$3"
echo "===== $NOME ($IMG) ====="
docker rm -f "$NOME" >/dev/null 2>&1 || true
docker run -d --name "$NOME" "$IMG" sleep inf >/dev/null
if [ "$SUITE" = "rpm" ]; then
  # Fedora: baixar rpm do release e instalar com dnf local
  docker cp /root/final-rpm/linda-python-*.rpm "$NOME":/tmp/py.rpm 2>/dev/null || echo "sem rpm local"
  docker cp /root/final-rpm/linda-2026*.rpm "$NOME":/tmp/l.rpm 2>/dev/null || true
  docker exec "$NOME" bash -c "dnf install -y -q /tmp/py.rpm /tmp/l.rpm 2>&1 | tail -8; echo ===CLI===; linda --help 2>&1 | head -4"
else
  docker exec "$NOME" bash -c "set -e
    apt-get update -qq >/dev/null 2>&1 || true
    apt-get install -y -qq --no-install-recommends ca-certificates >/dev/null 2>&1 || true
    echo \"deb [trusted=yes] http://172.17.0.6/ $SUITE main\" > /etc/apt/sources.list.d/linda.list
    apt-get update -qq >/dev/null 2>&1
    echo ===INSTALAR===
    apt-get install -y -qq --no-install-recommends linda 2>&1 | tail -5
    echo ===VERIFICAR===
    dpkg -l linda linda-python 2>/dev/null | grep ^ii | awk \"{print \\$2, \\$3}\" | head -3
    echo ===CLI===
    timeout 30 linda --help 2>&1 | head -4
  "
fi
echo "===== FIM $NOME ====="
