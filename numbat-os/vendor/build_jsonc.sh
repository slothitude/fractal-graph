#!/usr/bin/env bash
# build_jsonc.sh — the pinned json-c build for the Windows/MinGW leg.
#
# Rog's MinGW-Builds gcc 15.2.0 toolchain has no package manager and no
# json-c, so the daemon's json-c-dependent files cannot even compile there
# without this. The build is fully pinned and reproducible:
#
#   release:  json-c 0.19, tag json-c-0.19-20260627
#   tarball:  https://github.com/json-c/json-c/releases/download/
#               json-c-0.19-20260627/json-c-0.19.tar.gz
#   sha256:   37ad0249902e301bd9052bf712e511fcc6acff4ecaad4b5900aad9ce564e26de
#
# Products (gitignored — binaries never enter the tree):
#   vendor/jsonc/include/json-c/*.h   the pinned headers
#   vendor/jsonc/lib/libjson-c.a      the static link library
#   vendor/jsonc/src/, vendor/jsonc/build/   the extracted source + build tree
#
# The Linux build keeps using the distro libjson-c-dev; this vendored copy
# exists for Windows only and nothing on Linux links it.
set -eu
cd "$(dirname "$0")/jsonc"

TAG=json-c-0.19-20260627
TARBALL=json-c-0.19.tar.gz
SHA256=37ad0249902e301bd9052bf712e511fcc6acff4ecaad4b5900aad9ce564e26de
URL="https://github.com/json-c/json-c/releases/download/$TAG/$TARBALL"
SRC=src/json-c-0.19

if [ -f lib/libjson-c.a ] && [ -f include/json-c/json.h ]; then
    echo "build_jsonc: vendored json-c already present ($(ls -la lib/libjson-c.a | awk '{print $5}') bytes)"
    exit 0
fi

for tool in gcc cmake ninja; do
    command -v "$tool" >/dev/null 2>&1 || {
        echo "build_jsonc: FATAL: '$tool' not on PATH (Rog needs MinGW gcc, CMake and ninja)" >&2
        exit 1
    }
done

mkdir -p src
if [ ! -f "src/$TARBALL" ]; then
    echo "build_jsonc: fetching $URL"
    curl -sL -o "src/$TARBALL" "$URL"
fi
echo "$SHA256  src/$TARBALL" | sha256sum -c -

if [ ! -d "$SRC" ]; then
    # the tests/ tree ships symlinked files Windows tar cannot create — tar
    # exits non-zero after extracting everything else; the sha256 above
    # already guarantees the tarball, so only the CMakeLists matters here
    tar xzf "src/$TARBALL" -C src || true
fi
[ -f "$SRC/CMakeLists.txt" ] || { echo "build_jsonc: extraction failed" >&2; exit 1; }

PREFIX=$(pwd -W 2>/dev/null || pwd)
echo "build_jsonc: configuring (static, no shared dll, prefix $PREFIX)"
cmake -G Ninja -S "$SRC" -B build \
    -DCMAKE_C_COMPILER=gcc \
    -DBUILD_SHARED_LIBS=OFF \
    -DBUILD_STATIC_LIBS=ON \
    -DDISABLE_WERROR=ON \
    -DDISABLE_EXTRA_LIBS=ON \
    -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_INSTALL_PREFIX="$PREFIX"
cmake --build build
cmake --install build

[ -f lib/libjson-c.a ] && [ -f include/json-c/json.h ] || {
    echo "build_jsonc: install did not produce lib/libjson-c.a + headers" >&2
    exit 1
}
echo "build_jsonc: OK — vendor/jsonc/lib/libjson-c.a + vendor/jsonc/include/json-c/"
