#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Build all of KLayout Penguin for Windows with the packages of packages.lock.
#   build.sh <build folder>                 in bash of MSYS2, with PATH=/ucrt64/bin:/usr/bin
#   build.sh <build folder> --objects 1/3   only compiles a third of the files, to fill ccache on several machines
# QMAKE and MSYS2_ROOT let the same options cross-compile elsewhere, see README.md.
set -euo pipefail
src=$(cd "$(dirname "$0")/../../.." && pwd -P)
mkdir -p "$1"
build=$(cd "$1" && pwd -P)
shift
root=${MSYS2_ROOT:-/ucrt64}
if command -v cygpath >/dev/null; then
  # Native programs read these paths, so they need a drive letter.
  src=$(cygpath -m "$src") build=$(cygpath -m "$build") root=$(cygpath -m "$root")
fi
make=$(command -v mingw32-make || command -v make)
# version.sh also asks Git for a revision, but MSYS2 may have no git.
set +e
# shellcheck source=version.sh
. "$src/version.sh"
set -e
: "${KLAYOUT_VERSION:?Missing KLayout version}"
one() {
  [[ $# == 1 && -f $1 ]] || { echo "Expected one file: $*" >&2; exit 1; }
  echo "$1"
}
ruby=$(one "$root"/lib/libx64-ucrt-ruby*.dll.a)
python=$(one "$root"/lib/libpython3.[0-9]*.dll.a)
ruby_h=$(one "$root"/include/ruby-*/ruby.h)
ruby_h=${ruby_h%/*}
ruby_config=$(one "$ruby_h"/*/ruby/config.h)
python_h=$(one "$root"/include/python3.*/Python.h)
python_h=${python_h%/*}
IFS=. read -r major minor teeny <<<"${ruby_h##*/ruby-}"

options=(
  -recursive "CONFIG+=release"
  HAVE_QT=1 HAVE_QTBINDINGS=1 HAVE_QT_XML=1 HAVE_QT_NETWORK=1 HAVE_QT_PRINTSUPPORT=1
  # Not used by Penguin or the PDK. Designer is GPL only, and Multimedia brings FFmpeg.
  HAVE_QT_DESIGNER=0 HAVE_QT_UITOOLS=0 HAVE_QT_MULTIMEDIA=0 HAVE_QT_SQL=0 HAVE_QT_SVG=0
  HAVE_64BIT_COORD=0 HAVE_CURL=0 HAVE_EXPAT=0 HAVE_PNG=0 HAVE_GIT2=1 HAVE_LSTREAM=1 HAVE_CPP20=0
  HAVE_RUBY=1 "RUBYLIBFILE=$ruby" "RUBYVERSIONCODE=$((major * 10000 + minor * 100 + teeny))"
  "RUBYINCLUDE=$ruby_h" "RUBYINCLUDE2=${ruby_config%/ruby/config.h}"
  HAVE_PYTHON=1 PYTHON=python "PYTHONLIBFILE=$python" "PYTHONINCLUDE=$python_h" PYTHONEXTSUFFIX=.pyd
  "PREFIX=$build/out" "RPATH=$build/out"
  # Keep the libraries cacheable across revisions. Stamp only the main executable below.
  "KLAYOUT_VERSION=$KLAYOUT_VERSION" KLAYOUT_VERSION_DATE=package KLAYOUT_VERSION_REV=package
)
if command -v ccache >/dev/null; then options+=("CONFIG+=ccache"); trap "ccache --show-stats" EXIT; fi
# In every folder: neither the tests, nor the command line tools and the Python module that are not shipped.
options+=(-after "SUBDIRS -= unit_tests tests gsi_test buddies pymod fontgen")
if [[ ! -f $build/Makefile ]]; then
  (cd "$build" && ${QMAKE:-qmake6} "$src/src/klayout.pro" "${options[@]}" >qmake.log 2>&1) ||
    { tail -20 "$build/qmake.log" >&2; exit 1; }
  echo "Configured after $SECONDS s"
fi
# The bindings only forward calls to Qt. Optimizing them more doubles the build for nothing.
find "$build/gsiqt" -name Makefile.Release -exec sed -i.bak -E 's/ -O[23]( |$)/ -O1\1/' {} +
# Stop at the first error, and show it without the output of the other jobs.
run() {
  "$make" -j"${JOBS:-3}" "$@" 2>&1 | tee -a "$build/make.log" |
    awk '/ -c / && /\.(cc|cpp)( |$)/ && ++n % 50 == 0 {print n, "files compiled in this target"; fflush()}' || {
      tail -20 "$build/make.log" >&2
      grep -nE -A6 'error:|undefined reference|Error [0-9]|cannot find' "$build/make.log" | head -80 >&2 || true
      exit 1
    }
}
if [[ ${1:-} == --objects ]]; then
  # The folders by size, dealt to the machines from both ends. Code with templates takes longer per byte than the bindings.
  part=${2%/*} parts=${2#*/}
  echo "objects: \$(OBJECTS)" >"$build/objects.mk"
  (cd "$build" && find . -name Makefile.Release | sed 's,^\./,,; s,/Makefile.Release$,,') | while read -r folder; do
      [[ $folder == gsiqt/* ]] && weight=1 || weight=4
      echo "$(($(cat "$src/src/$folder"/*.cc 2>/dev/null | wc -c) * weight)) $folder"
    done | sort -k1,1nr -k2 >"$build/folders"
  awk -v part="$part" -v parts="$parts" '{ least = 1; for (i = 2; i <= parts; i++) if (sum[i] < sum[least]) least = i
    sum[least] += $1; if (least == part) print $2 }' "$build/folders" >"$build/mine"
  while read -r folder; do
    echo "Compiling $folder"
    run -C "$build/$folder" -f Makefile.Release -f "$build/objects.mk" objects
    echo "Compiled $folder after $SECONDS s"
  done <"$build/mine"
  exit
fi
date=${PENGUIN_DATE:-$(date +%Y-%m-%d)} revision=${PENGUIN_REVISION:-$KLAYOUT_VERSION_REV}
sed -i.bak -E "s/KLAYOUT_VERSION_DATE=[^ ]*/KLAYOUT_VERSION_DATE=$date/; s/KLAYOUT_VERSION_REV=[^ ]*/KLAYOUT_VERSION_REV=${revision:0:9}/" \
  "$build"/klayout_main/klayout_main/Makefile.Release
touch "$src/src/klayout_main/klayout_main/klayout.cc"
run -C "$build" sub-klayout_main
echo "Built after $SECONDS s"
