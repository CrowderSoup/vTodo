#!/usr/bin/env bash
# Installs the Blood compiler this app is built with, checked against its published sum. Meant for the build machine (Debian, root).
set -euo pipefail
# Blood compiles with clang. The same version as on the machine where the app was compared with the old one.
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
version=0.0.19; to=${1:-/opt/blood}
case "$(uname -m)" in
  x86_64) arch=x86_64 sum=1ed9c1a22f26a5de04901a0cd2ac4e5dc86fc74dc1151231d30cc01f88a1b9c8 ;;
  aarch64) arch=arm64 sum=248d179c4d42c238a05ab8508b5de2c9ee32782290532274e8056393e46d1e90 ;;
  *) echo "no Blood for $(uname -m)"; exit 1 ;;
esac
file=$(mktemp)
curl -fsSL --retry 3 -o "$file" "https://github.com/anomalyco/blood/releases/download/v$version/blood-$version-linux-$arch.tar.gz"
echo "$sum  $file" | sha256sum -c --quiet
mkdir -p "$to"; tar xzf "$file" -C "$to"; rm -f "$file"
"$to/blood" --version
[ -z "${GITHUB_PATH:-}" ] || echo "$to" >> "$GITHUB_PATH"
