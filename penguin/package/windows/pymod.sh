#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Build the three extension modules imported by the embedded interpreter's "import pya".
set -euo pipefail
src=$(cd "$(dirname "$0")/../../.." && pwd -P)
build=$(cd "$1" && pwd -P)
root=${MSYS2_ROOT:-/ucrt64}
if command -v cygpath >/dev/null; then
  src=$(cygpath -m "$src") root=$(cygpath -m "$root")
fi
# version.sh also queries git, which may not be installed.
# shellcheck source=version.sh
. "$src/version.sh" || true
python=("$root"/lib/libpython3.[0-9]*.dll.a)
headers=("$root"/include/python3.*/Python.h)
[[ ${#python[@]} == 1 && -f ${python[0]} && ${#headers[@]} == 1 && -f ${headers[0]} ]] ||
  { echo "Expected one Python installation in $root" >&2; exit 1; }

# pymod.pri looks two levels up for the KLayout libraries. MinGW ld can link
# directly to the cached DLLs when no import libraries are present.
work=$(mktemp -d "$build/pymod-build.XXXXXXXX")
trap 'rm -rf "$work"' EXIT
out="$build/pymod"
mkdir -p "$out/pya" "$out/klayout"
for module in tl db pya; do
  mkdir "$work/$module"
  # Copy the Python files below instead of relying on qmake's Windows post-link shell.
  (
    cd "$work/$module"
    ${QMAKE:-qmake6} "$src/src/pymod/$module/$module.pro" CONFIG+=release \
      HAVE_QT=1 HAVE_QTBINDINGS=1 HAVE_QT_XML=1 HAVE_QT_NETWORK=1 HAVE_QT_PRINTSUPPORT=1 \
      HAVE_QT_DESIGNER=0 HAVE_QT_UITOOLS=0 HAVE_QT_MULTIMEDIA=0 HAVE_QT_SQL=0 HAVE_QT_SVG=0 \
      HAVE_GIT2=1 HAVE_LSTREAM=1 HAVE_PYTHON=1 "PYTHONLIBFILE=${python[0]}" \
      "PYTHONINCLUDE=${headers[0]%/*}" PYTHONEXTSUFFIX=.pyd \
      "KLAYOUT_VERSION=${KLAYOUT_VERSION:?}" KLAYOUT_VERSION_DATE=package KLAYOUT_VERSION_REV=package \
      -after QMAKE_POST_LINK=
    mingw32-make -f Makefile.Release
  )
  cp "$work/${module}core.dll" "$out/klayout/${module}core.pyd"
  mkdir -p "$out/klayout/$module"
  cp "$src/src/pymod/distutils_src/klayout/$module/"*.py "$out/klayout/$module/"
done
cp "$src/src/pymod/__init__.py.qt5" "$out/klayout/__init__.py"
cp "$src/src/pymod/distutils_src/pya/"*.py "$out/pya/"
