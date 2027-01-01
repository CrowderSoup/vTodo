#!/usr/bin/env bash
# Builds build/vtodo.apk. Needs x86 Linux (Google's tools), and:
#   ANDROID_HOME with an NDK, platform 37.0 and build-tools 37.0.0; JAVA_HOME, 17 or newer; Blood as workspace.blood names it.
# With VTODO_RELEASE_KEYSTORE (a file), VTODO_RELEASE_KEYSTORE_PASSWORD, VTODO_RELEASE_KEY_ALIAS and VTODO_RELEASE_KEY_PASSWORD it is the
# real app, com.crowdersoup.vtodo. Without them it is signed with the public debug key and has another ID, so both can be on one phone.
# VTODO_SENTRY_DSN is where crashes and timings are sent. Without it nothing is.
# VTODO_SERVER is another server than the real one, to try the app with: http://127.0.0.1:8787 after `adb reverse tcp:8787 tcp:8787`.
set -euo pipefail
cd "$(dirname "$0")"
version=$(sed -n 's/.*toolchain: "\(.*\)".*/\1/p' workspace.blood)
blood=${BLOOD:-$HOME/.blood/toolchains/v$version/blood}
tools=$ANDROID_HOME/build-tools/37.0.0
platform=$ANDROID_HOME/platforms/android-37.0/android.jar
number=${BUILD_NUMBER:-1} name=1.0
server=${VTODO_SERVER:-https://todo.crowder.cloud}
id=com.crowdersoup.vtodo; [ -n "${VTODO_RELEASE_KEYSTORE:-}" ] || id=$id.blood
export ANDROID_NDK_HOME=${ANDROID_NDK_HOME:-$(ls -d "$ANDROID_HOME"/ndk/* | sort -V | tail -1)}
export PATH=$JAVA_HOME/bin:$PATH
out=build; rm -rf $out; mkdir -p $out/{classes,apk/lib/arm64-v8a,res/drawable-nodpi,res/values,libs,java}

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

# Sentry, and what it reads Android's crash files with.
library() { # path in Maven Central, its sum
  local kept=${XDG_CACHE_HOME:-$HOME/.cache}/vtodo-android/$2-${1##*/}
  mkdir -p "$(dirname "$kept")"
  [ -f "$kept" ] || curl -fsSL --retry 3 -o "$kept" "https://repo1.maven.org/maven2/$1"
  echo "$2  $kept" | sha256sum -c --quiet
  cp "$kept" "$out/libs/${1##*/}"
}
library io/sentry/sentry/8.64.0/sentry-8.64.0.jar 3fa99cd4218f05f3926398a2721a4a126b83a47182b6096440cc27f3817d34d5
library io/sentry/sentry-android-core/8.64.0/sentry-android-core-8.64.0.aar 6625a6aa6eb4c41030a3cb1b94dba6332e145e43dc17c5cd3d2ff53f0a7cf8cc
library com/abovevacant/epitaph/0.2.0/epitaph-0.2.0.jar 83c73b7b47813eb846ee6396c519f651c1678c5586200b4c09e0d36f55164f81
(cd $out/libs && jar -xf sentry-android-core-8.64.0.aar classes.jar && mv classes.jar sentry-android-core.jar)
libraries=$(echo $out/libs/*.jar | tr ' ' :)

"$blood" build vtodo_android --emit cdylib --target android-arm64 --release -o $out/apk/lib/arm64-v8a/libvtodo.so

cp ../worker/static/logo.png $out/res/drawable-nodpi/logo.png
# Only a server on this machine may be asked without encryption.
echo "<resources><bool name=\"is_local\">$([[ $server == http://127.0.0.1:* ]] && echo true || echo false)</bool></resources>" > $out/res/values/made.xml
cat > $out/java/Made.java <<END
package com.crowdersoup.vtodo;

/** What build.sh was told. */
final class Made {
    static final String SERVER = "$server";
    static final String REPORTS = "${VTODO_SENTRY_DSN:-}";
    static final String VERSION = "$name";
    static final boolean IS_TRIAL = $([[ $id == *.blood ]] && echo true || echo false);
}
END
"$tools"/aapt2 compile --dir android/res -o $out/res.zip
"$tools"/aapt2 compile --dir $out/res -o $out/made.zip
# Letters are read where they lie in the APK, so they can't be packed.
"$tools"/aapt2 link -o $out/plain.apk -I "$platform" --manifest android/AndroidManifest.xml $out/res.zip $out/made.zip -A android/assets -0 ttf \
  --java $out/java --min-sdk-version 28 --target-sdk-version 36 --version-code "$number" --version-name "$name ($number)" --rename-manifest-package $id

find android/java "$host"/java $out/java -name '*.java' > $out/sources
javac --release 17 -Xlint:-options -cp "$platform:$libraries" -d $out/classes @$out/sources
find $out/classes -name '*.class' > $out/compiled
"$tools"/d8 --release --min-api 28 --lib "$platform" --output $out/apk @$out/compiled $out/libs/*.jar 2> $out/d8.log || { cat $out/d8.log; exit 1; }

(cd $out/apk && "$JAVA_HOME"/bin/jar -uf0M ../plain.apk classes*.dex lib)
"$tools"/zipalign -P 16 -f 4 $out/plain.apk $out/aligned.apk
if [ -n "${VTODO_RELEASE_KEYSTORE:-}" ]; then
  "$tools"/apksigner sign --ks "$VTODO_RELEASE_KEYSTORE" --ks-pass env:VTODO_RELEASE_KEYSTORE_PASSWORD \
    --key-pass env:VTODO_RELEASE_KEY_PASSWORD --ks-key-alias "$VTODO_RELEASE_KEY_ALIAS" --out $out/vtodo.apk $out/aligned.apk
else
  "$tools"/apksigner sign --ks android/debug.keystore --ks-pass pass:android --key-pass pass:android \
    --ks-key-alias androiddebugkey --out $out/vtodo.apk $out/aligned.apk
fi
ls -l $out/vtodo.apk
