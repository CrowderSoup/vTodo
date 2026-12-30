#!/usr/bin/env bash
# Installs the Blood compiler this app is built with, checked against its published sum. Meant for the build machine (Debian, root).
set -euo pipefail
# Blood compiles with clang.
clang=23
if ! command -v clang-$clang >/dev/null; then
  export DEBIAN_FRONTEND=noninteractive
  key=$(mktemp); curl -fsSL --retry 3 -o "$key" https://apt.llvm.org/llvm-snapshot.gpg.key
  echo "8b2a587ffd672c4687e7581dad4b2f6c1bb2ad6b480cd9771ba2ff48e0b8c75d  $key" | sha256sum -c --quiet
  install -m 644 "$key" /etc/apt/trusted.gpg.d/llvm.asc
  . /etc/os-release
  echo "deb https://apt.llvm.org/$VERSION_CODENAME/ llvm-toolchain-$VERSION_CODENAME-$clang main" > /etc/apt/sources.list.d/llvm.list
  apt-get update -qq; apt-get install -y -qq --no-install-recommends clang-$clang lld-$clang >/dev/null
  for t in clang wasm-ld; do ln -sf "$(command -v $t-$clang)" /usr/local/bin/$t; done
fi
version=0.0.26; to=${1:-/opt/blood}
case "$(uname -m)" in
  x86_64) arch=x86_64 sum=48d8559540831112ae35d5699db990eec5176566eee8e3ac29505fd34e62c1e6 ;;
  aarch64) arch=arm64 sum=5dfb7513c951b806aa32caf6c2bfedefd07e509571634624f5f27062ad219870 ;;
  *) echo "no Blood for $(uname -m)"; exit 1 ;;
esac
file=$(mktemp)
curl -fsSL --retry 3 -o "$file" "https://github.com/anomalyco/blood/releases/download/v$version/blood-$version-linux-$arch.tar.gz"
echo "$sum  $file" | sha256sum -c --quiet
mkdir -p "$to"; tar xzf "$file" -C "$to"; rm -f "$file"
"$to/blood" --version
[ -z "${GITHUB_PATH:-}" ] || echo "$to" >> "$GITHUB_PATH"
