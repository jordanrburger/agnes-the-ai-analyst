#!/bin/zsh
set -euo pipefail

script_dir="$(cd "$(dirname "$0")" && pwd)"
client_dir="$(cd "$script_dir/.." && pwd)"
repo_dir="$(cd "$client_dir/../.." && pwd)"
pin_file="$client_dir/cli-runtime.json"
cache_dir="$client_dir/.build/cli-runtime-cache"

excluded_distributions=(duckdb pyarrow numpy pillow anthropic openai pydantic-ai-slim)
root_distribution="agnes-the-ai-analyst"

out_dir=""
app_version=""
build_id=""
while (( $# > 0 )); do
  case "$1" in
    --out) out_dir="${2:-}"; shift ;;
    --app-version) app_version="${2:-}"; shift ;;
    --build-id) build_id="${2:-}"; shift ;;
    *) echo "usage: build-cli-runtime.sh --out DIR --app-version X.Y.Z --build-id YYYY.MM.RUN_ID" >&2; exit 2 ;;
  esac
  shift
done

if [[ -z "$out_dir" || -z "$app_version" || -z "$build_id" ]]; then
  echo "error: --out, --app-version and --build-id are all required" >&2
  exit 2
fi
if [[ ! "$build_id" =~ '^[0-9]{4}\.[0-9]{2}\.[0-9]+$' ]]; then
  echo "error: build id '$build_id' is not YYYY.MM.RUN_ID" >&2
  exit 2
fi
for tool in uv curl tar lipo file codesign shasum python3; do
  if ! command -v "$tool" >/dev/null; then
    echo "error: $tool is required to build the bundled CLI runtime" >&2
    exit 1
  fi
done

pin() {
  python3 -I -c '
import json, sys
node = json.load(open(sys.argv[1]))
for key in sys.argv[2:]:
    node = node[key]
if isinstance(node, list):
    print(*node)
else:
    print(node)
' "$pin_file" "$@"
}

pinned_uv="$(pin uv_version)"
actual_uv="$(uv --version | cut -d' ' -f2)"
if [[ "$actual_uv" != "$pinned_uv" ]]; then
  echo "error: uv $actual_uv is installed but $pin_file pins uv $pinned_uv" >&2
  exit 1
fi

release="$(pin python_build_standalone_release)"
python_version="$(pin python_version)"
python_minor="${python_version%.*}"

work_dir="$(mktemp -d)"
pyproject_backup="$work_dir/pyproject.toml.orig"
cp -p "$repo_dir/pyproject.toml" "$pyproject_backup"
restore_pyproject() {
  cp -p "$pyproject_backup" "$repo_dir/pyproject.toml"
  rm -rf "$work_dir"
}
trap restore_pyproject EXIT

requirements="$work_dir/requirements.txt"
prune_args=()
for distribution in $excluded_distributions; do
  prune_args+=(--prune "$distribution")
done
(cd "$repo_dir" && uv export --quiet --locked --no-default-groups --no-emit-project --format requirements-txt "${prune_args[@]}" --output-file "$requirements")
if ! grep -q -- '--hash=sha256:' "$requirements"; then
  echo "error: the exported requirements carry no hashes" >&2
  exit 1
fi

stamped_version="$(python3 -I "$repo_dir/scripts/ci/stamp_build_version.py" --build-id "$build_id" --pyproject "$repo_dir/pyproject.toml")"
uv build --wheel --out-dir "$work_dir/wheel" "$repo_dir"
wheels=("$work_dir"/wheel/*.whl)
if (( ${#wheels[@]} != 1 )); then
  echo "error: expected exactly one CLI wheel, found ${#wheels[@]}" >&2
  exit 1
fi
wheel="${wheels[1]}"
cp -p "$pyproject_backup" "$repo_dir/pyproject.toml"

mkdir -p "$cache_dir"
case "$(uname -m)" in
  arm64) native_arch="arm64" ;;
  *) native_arch="x86_64" ;;
esac

rm -rf "$out_dir"
mkdir -p "$out_dir/bin"

for arch in arm64 x86_64; do
  triple="$(pin archives "$arch" triple)"
  archive_name="$(pin archives "$arch" file)"
  expected_sha="$(pin archives "$arch" sha256)"
  archive="$cache_dir/$archive_name"

  if [[ -f "$archive" ]] && [[ "$(shasum -a 256 "$archive" | cut -d' ' -f1)" != "$expected_sha" ]]; then
    rm -f "$archive"
  fi
  if [[ ! -f "$archive" ]]; then
    encoded_name="${archive_name//+/%2B}"
    curl -fsSL --proto '=https' --tlsv1.2 --retry 3 \
      -o "$archive.partial" \
      "https://github.com/astral-sh/python-build-standalone/releases/download/$release/$encoded_name"
    actual_sha="$(shasum -a 256 "$archive.partial" | cut -d' ' -f1)"
    if [[ "$actual_sha" != "$expected_sha" ]]; then
      rm -f "$archive.partial"
      echo "error: $archive_name has sha256 $actual_sha, the pin file says $expected_sha" >&2
      exit 1
    fi
    mv "$archive.partial" "$archive"
  fi

  extract_dir="$work_dir/extract-$arch"
  mkdir -p "$extract_dir"
  tar -xzf "$archive" -C "$extract_dir"
  tree="$out_dir/$arch"
  mv "$extract_dir/python" "$tree"

  site="$tree/lib/python$python_minor/site-packages"
  rm -rf "$site/pip" "$site"/pip-*.dist-info "$site/README.txt"
  rm -f "$tree"/bin/pip* "$tree"/bin/idle* "$tree"/bin/pydoc* "$tree"/bin/python*-config
  rm -rf "$tree/include" "$tree/share" "$tree/lib/python$python_minor/test" "$tree/lib/python$python_minor/idlelib"

  arch_requirements="$work_dir/requirements-$arch.txt"
  resolved_here=(${=$(pin resolved_per_platform "$arch")})
  if (( ${#resolved_here[@]} > 0 )); then
    python3 -I "$script_dir/requirements_blocks.py" drop "$requirements" "$arch_requirements" "${resolved_here[@]}"
    printf '%s\n' "${resolved_here[@]}" > "$work_dir/resolve-$arch.in"
    uv pip compile --quiet --no-config "$work_dir/resolve-$arch.in" \
      --python-platform "$triple" \
      --python-version "$python_minor" \
      --only-binary :all: \
      --generate-hashes \
      --constraint "$arch_requirements" \
      --output-file "$work_dir/resolved-$arch.txt"
    python3 -I "$script_dir/requirements_blocks.py" pick "$work_dir/resolved-$arch.txt" "$arch_requirements" "${resolved_here[@]}"
  else
    cp "$requirements" "$arch_requirements"
  fi

  MACOSX_DEPLOYMENT_TARGET=14.0 uv pip install --no-config \
    --target "$site" \
    --python-platform "$triple" \
    --python-version "$python_minor" \
    --only-binary :all: \
    --require-hashes \
    -r "$arch_requirements"
  MACOSX_DEPLOYMENT_TARGET=14.0 uv pip install \
    --target "$site" \
    --python-platform "$triple" \
    --python-version "$python_minor" \
    --no-deps \
    "$wheel"
  rm -rf "$site/bin"

  binaries_list="$work_dir/binaries-$arch.list"
  find "$tree" -type f \( -name '*.so' -o -name '*.dylib' \) -print0 > "$binaries_list"
  while IFS= read -r -d '' candidate; do
    if file -b "$candidate" | grep -q 'Mach-O universal binary'; then
      thin="$candidate.thin"
      lipo -thin "$arch" "$candidate" -output "$thin"
      chmod "$(stat -f %Lp "$candidate")" "$thin"
      mv "$thin" "$candidate"
    fi
  done < "$binaries_list"

  python3 -I - "$tree/agnes-app-bundle.json" "$app_version" "$build_id" "$arch" <<'PY'
import json, sys
path, app_version, build_id, arch = sys.argv[1:]
with open(path, "w", encoding="utf-8") as handle:
    json.dump({"app_version": app_version, "build_id": build_id, "arch": arch, "edition": "app"}, handle, indent=2)
    handle.write("\n")
PY
done

native_python="$out_dir/$native_arch/bin/python3"
for arch in arm64 x86_64; do
  "$native_python" -I -B "$script_dir/check_closure.py" \
    "$out_dir/$arch/lib/python$python_minor/site-packages" "$arch" "$python_version" "$root_distribution" "${excluded_distributions[@]}"
done
for arch in arm64 x86_64; do
  "$native_python" -I -B -m compileall -q -j 0 --invalidation-mode unchecked-hash -s "$out_dir/$arch" "$out_dir/$arch"
done

install -m 0755 "$client_dir/App/agnes-launcher.sh" "$out_dir/bin/agnes"

echo "Bundled CLI runtime: CPython $python_version, CLI $stamped_version, trees: $out_dir/arm64 $out_dir/x86_64"
