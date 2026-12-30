#!/usr/bin/env bash
# Builds the portable Windows app and its two zips from this repository.
#
#   tools/build.sh                 # update zip + full zip (app/ + CHANGELOG.md in the update zip)
#   tools/build.sh --with-readme   # also put README.md in the update zip (when it changed)
#   tools/build.sh --with-bat      # also put the .bat in the update zip (when it changed)
#
# Needs: bash, curl, unzip, zip, and Python 3.13 with pip (the same minor version as the bundle, so the
# precompiled .pyc files match). Runs on Linux or macOS; the result runs on 64-bit Windows.
# Output goes to dist/. Downloads are cached in .build-cache/. Nothing from data/ is ever copied.
set -euo pipefail

PY_VERSION="3.13.17"   # Windows Python from NuGet (package "python"); keep the 3.13 line
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
CACHE="$ROOT/.build-cache"
DIST="$ROOT/dist"
APP="$DIST/Portfolio Manager"
WITH_README=0; WITH_BAT=0
for a in "$@"; do
  case "$a" in
    --with-readme) WITH_README=1 ;;
    --with-bat) WITH_BAT=1 ;;
    *) echo "Unknown option: $a" >&2; exit 1 ;;
  esac
done
PYTHON="${PYTHON:-python3}"
"$PYTHON" -c 'import sys; assert sys.version_info[:2] == (3, 13), "Python 3.13 is needed to precompile the bundle"'

VERSION="$(sed -n 1p "$ROOT/app/VERSION.txt")"
echo "Building Portfolio Manager $VERSION"

# 1. Bundled Python (rebuilt only when missing; delete .build-cache/python to force a fresh one)
PYDIR="$CACHE/python"
if [ ! -x "$PYDIR/python.exe" ]; then
  echo "Making the bundled Python $PY_VERSION..."
  rm -rf "$PYDIR" "$CACHE/nupkg"; mkdir -p "$CACHE"
  NUPKG="$CACHE/python.$PY_VERSION.nupkg"
  [ -f "$NUPKG" ] || curl -fsSL -o "$NUPKG" "https://api.nuget.org/v3-flatcontainer/python/$PY_VERSION/python.$PY_VERSION.nupkg"
  unzip -q "$NUPKG" 'tools/*' -d "$CACHE/nupkg"
  mv "$CACHE/nupkg/tools" "$PYDIR"; rm -rf "$CACHE/nupkg"
  rm -rf "$PYDIR/include" "$PYDIR/libs"                     # only needed to compile C extensions
  "$PYTHON" -m pip install --quiet --no-deps --only-binary=:all: \
    --platform win_amd64 --python-version 3.13 --implementation cp \
    --target "$PYDIR/Lib/site-packages" -r "$ROOT/tools/requirements-windows.txt"
  # Trim what the app never uses: pip and its installer (updates come as zips), Jupyter add-ons
  rm -rf "$PYDIR"/Lib/site-packages/pip "$PYDIR"/Lib/site-packages/pip-*.dist-info "$PYDIR/Lib/ensurepip" \
         "$PYDIR/Lib/site-packages/share" "$PYDIR/Lib/site-packages/etc" "$PYDIR/Lib/site-packages/bin" \
         "$PYDIR/Lib/site-packages/pyarrow/include" "$PYDIR/Lib/site-packages/pyarrow/src"   # C++ sources
  # ...and the libraries' own test suites (tens of MB)
  find "$PYDIR/Lib/site-packages/numpy" "$PYDIR/Lib/site-packages/pandas" "$PYDIR/Lib/site-packages/pyarrow" \
       -type d -name tests -prune -exec rm -rf {} +
  # ...pyarrow's network (Flight), cloud storage (S3) and query (Substrait) parts and its own tests: nothing else links
  # to them and pyarrow guards their imports. Pillow's AVIF support goes too (AvifImagePlugin handles it missing).
  ( cd "$PYDIR/Lib/site-packages" && rm -rf pyarrow/arrow_flight.dll pyarrow/arrow_python_flight.dll pyarrow/_flight.*.pyd \
      pyarrow/arrow_substrait.dll pyarrow/_substrait.*.pyd pyarrow/arrow_s3.dll pyarrow/_s3fs.*.pyd \
      pyarrow/_pyarrow_cpp_tests.*.pyd pyarrow/conftest.py pyarrow/includes PIL/_avif.*.pyd )
  # ...pyarrow's Parquet files and the parts for datasets and joins: they're only loaded when they're used, and the app
  # reads CSV files and keeps its data in SQLite
  ( cd "$PYDIR/Lib/site-packages/pyarrow" && rm -f parquet.dll arrow_dataset.dll arrow_acero.dll arrow_python_parquet_encryption.dll \
      _parquet.*.pyd _parquet_encryption.*.pyd _dataset.*.pyd _dataset_*.pyd _acero.*.pyd )
  # ...and Streamlit's scripts for map and chart types the app doesn't have (its charts are Altair ones). To use one, take
  # its name out here. Keep StreamlitSyntaxHighlighter: Copy details in Settings > About uses it.
  ( cd "$PYDIR/Lib/site-packages/streamlit/static/static/js" && rm -f PlotlyChart.*.js DeckGlJsonChart.*.js EChartsChart.*.js GraphVizChart.*.js )
  # ...and files only used to compile or type-check the libraries (license files and dist-info stay)
  find "$PYDIR/Lib/site-packages" -path '*.dist-info' -prune -o -type f \
       \( -name '*.lib' -o -name '*.h' -o -name '*.hpp' -o -name '*.pxi' -o -name '*.pxd' -o -name '*.pyx' -o -name '*.pyi' \) \
       -exec rm -f {} +
  find "$PYDIR" -name __pycache__ -prune -exec rm -rf {} +
  # Precompile once so the app starts fast (the .bat turns off writing .pyc files on the PC)
  # From inside the folder, so that the files only name python/Lib/..., never where they were built (also on Windows)
  ( cd "$CACHE" && "$PYTHON" -m compileall -q -b -j 0 --invalidation-mode unchecked-hash python/Lib > /dev/null || true )
  # Python can run from those compiled files alone (-b puts each one where its source is), so the source goes: 48 MB.
  # An error in a library then shows its file and line, but not the code
  find "$PYDIR/Lib" -name '*.py' -exec sh -c 'for f; do if [ -f "${f}c" ]; then rm -f "$f"; fi; done' _ {} +
fi

# 2. Assemble the app folder
rm -rf "$DIST"; mkdir -p "$APP/data"
cp -R "$PYDIR" "$APP/python"
cp "$ROOT/Portfolio Manager.bat" "$ROOT/README.md" "$ROOT/CHANGELOG.md" "$APP/"
cp -R "$ROOT/app" "$APP/app"
find "$APP/app" \( -name __pycache__ -o -name .pytest_cache \) -prune -exec rm -rf {} +
printf '%s\n%s\n' "$VERSION" "$(date +%Y-%m-%d)" > "$APP/app/VERSION.txt"
touch "$APP/data/.keep"

# 3. Zips
cd "$APP"
EXTRA=()
[ "$WITH_README" = 1 ] && EXTRA+=("README.md")
[ "$WITH_BAT" = 1 ] && EXTRA+=("Portfolio Manager.bat")
zip -qr -9 "$DIST/Portfolio-Manager-App-Update-$VERSION.zip" app CHANGELOG.md "${EXTRA[@]}"
cd "$DIST"
zip -qr -9 "$DIST/Portfolio-Manager-Windows-$VERSION.zip" "Portfolio Manager"

# Safety check: the data folder must hold only the placeholder
if unzip -Z1 "$DIST/Portfolio-Manager-Windows-$VERSION.zip" | grep '^Portfolio Manager/data/.' | grep -qv '/data/\.keep$'; then
  echo "ERROR: something besides data/.keep is in the full zip" >&2; exit 1
fi
ls -lh "$DIST"/*.zip
