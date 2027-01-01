#!/usr/bin/env bash
# Builds build/vtodo-blood.apk, signed with the public debug key. Needs x86 Linux (Google's tools), and:
#   ANDROID_HOME with an NDK, platform 37.0 and build-tools 37.0.0; JAVA_HOME, 17 or newer; Blood as workspace.blood names it.
set -euo pipefail
cd "$(dirname "$0")"
version=$(sed -n 's/.*toolchain: "\(.*\)".*/\1/p' workspace.blood)
blood=${BLOOD:-$HOME/.blood/toolchains/v$version/blood}
tools=$ANDROID_HOME/build-tools/37.0.0
platform=$ANDROID_HOME/platforms/android-37.0/android.jar
export ANDROID_NDK_HOME=${ANDROID_NDK_HOME:-$(ls -d "$ANDROID_HOME"/ndk/* | sort -V | tail -1)}
export PATH=$JAVA_HOME/bin:$PATH
out=build; rm -rf $out; mkdir -p $out/{classes,apk/lib/arm64-v8a,res/drawable-nodpi}

# Blood's Android host is C and Java that an app has to have in its own package. It is the version that package.lock names.
"$blood" pkg fetch >/dev/null
packages=${BLOOD_PKG_CACHE:-$HOME/.cache/blood/v1/pkgs}
package() { echo "$packages/$(grep -A8 "name: \"$1\"" package.lock | sed -n 's/.*blake3:\([0-9a-f]*\).*/\1/p' | head -1)"; }
ui=$(package ui); host=$(package ui.android)
rm -rf android/android android/mac android/ui_*.h; mkdir -p android/android android/mac
cp -r "$host"/host "$host"/AndroidApp.h android/android/
cp "$ui"/{ui_host_abi.h,ui_host_abi_gen.h,ui_clips.h,ui_icons.h,ui_ime.h} android/
cp "$ui"/mac/ui_types.h android/mac/
# The packages are read-only, and the next build has to replace these.
chmod -R u+w android

"$blood" build vtodo_android --emit cdylib --target android-arm64 --release -o $out/apk/lib/arm64-v8a/libvtodo.so

find android/java "$host"/java -name '*.java' > $out/sources
javac --release 17 -Xlint:-options -cp "$platform" -d $out/classes @$out/sources
find $out/classes -name '*.class' > $out/compiled
"$tools"/d8 --release --min-api 28 --lib "$platform" --output $out/apk @$out/compiled

cp ../worker/static/logo.png $out/res/drawable-nodpi/icon.png
"$tools"/aapt2 compile --dir android/res -o $out/res.zip
"$tools"/aapt2 compile $out/res/drawable-nodpi/icon.png -o $out
# Another name than the app in android/, so that both can be on one phone.
"$tools"/aapt2 link -o $out/plain.apk -I "$platform" --manifest android/AndroidManifest.xml $out/res.zip $out/*.flat \
  --min-sdk-version 28 --target-sdk-version 36 --version-code "${BUILD_NUMBER:-1}" --version-name "0.1 (${BUILD_NUMBER:-1})" \
  --rename-manifest-package com.crowdersoup.vtodo.blood
(cd $out/apk && "$JAVA_HOME"/bin/jar -uf0M ../plain.apk classes.dex lib)
"$tools"/zipalign -P 16 -f 4 $out/plain.apk $out/aligned.apk
"$tools"/apksigner sign --ks ../android/app/debug.keystore --ks-pass pass:android --key-pass pass:android \
  --ks-key-alias androiddebugkey --out $out/vtodo-blood.apk $out/aligned.apk
ls -l $out/vtodo-blood.apk
