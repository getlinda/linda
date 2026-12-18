# Building Linda's Debian packages

`build.sh` builds two `.deb` packages on Debian 13 (trixie), from a checkout of this repository:

- `linda-python`: wxPython 4.3.2 (with its bundled wxWidgets 3.3.4) and detect-secrets, installed in a directory of their own, `/usr/lib/x86_64-linux-gnu/linda/python`. Debian's wxPython 4.2 does not expose the rows of a list to AT-SPI, which Linda's settings dialog and the rest of NVDA's dialogs need.
- `linda`: the screen reader, built with Meson against the distribution's Python 3.13, with the native libraries (Rust engine, MathCAT) built from source.

Run it as root in a container of Debian 13:

```sh
docker run --rm -v "$PWD:/src" -v "$PWD/dist:/out" debian:trixie \
  bash /src/packaging/debian/build.sh /out
```

The script installs the build dependencies with apt (from `python3-nh3` and `unicode-cldr-core` to the GTK3, WebKitGTK and GStreamer development headers wxPython is compiled against), Rust 1.89 or newer through rustup where the distribution's cargo is older (Debian 13 has 1.85), builds wxPython and Linda, runs Meson's `portable` and `packaging` test suites, and packs both packages with `dpkg-deb`.

`WX_BUILD` names a directory where the script keeps (and reuses) the wxPython source and its compiled `wx` package, so a second build does not compile wxPython again; `LINDA_DEB_WORK` names the working directory (default `/tmp/linda-debian-build`).

The workflow in `.github/workflows/linda-packages.yml` runs this on Debian 13, installs and removes the packages in a container of Debian 13, and publishes them on the release tagged `linda`. The packages name Debian 13's shared libraries (`liblouis20`, `libicu76`, `libatspi2.0-0t64`), so other distributions need their own build.

The openSUSE Tumbleweed recipes under `packaging/obs` follow the same idea with the distribution's own RPM tools.
