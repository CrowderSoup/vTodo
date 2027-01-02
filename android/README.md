# The Android app

vTodo on a phone: your tasks, a widget with what is due today, and reminders. Written in [Blood](https://github.com/anomalyco/blood), with a
little Java where Android asks for it. The website stays the source of truth: the app keeps a copy of the open tasks and asks for news when
it is opened and about every 30 minutes.

- `core/` what the app knows and decides: tasks, My work, reminders, syncing, ticking off. It has no access to anything.
  `Phone.on` is told what happened and gives back orders: send this, keep these tasks, sign out.
- `screens/` draws it with Blood's `ui`, in vSuite's colors.
- `desk/` shows the screens on a computer with made-up tasks: `blood run desk.main`, and `desk.dark.main`. On Linux that
  needs wgpu-native v29 (see `ui`'s README). `--headless-render out.png --frames 2` makes a picture instead of a window.
- `app/` is the app itself: the library that Java loads, the Java classes, the manifest. `wire.blood` has all that the two tell each other,
  and `Orders.java` is the other end of it.

Look at a picture after changing a screen: the tests know where things are, not whether anyone can read them.

    blood check && blood lint && blood test phone screens

## Building

`./build.sh` makes `build/vtodo.apk`, and says what it needs. It has to run on x86 Linux. Without the release key the app is called
`com.crowdersoup.vtodo.blood` and is signed with `app/debug.keystore`, whose password is public: for trying it out, next to the real one,
and not for handing out. To try it with made-up tasks, run the website on this computer and build with
`VTODO_SERVER=http://127.0.0.1:8787`, after `adb reverse tcp:8787 tcp:8787`.

Every push that changes something here builds it on Forgejo (`.forgejo/workflows/android.yml`) with the release key and attaches `vtodo-apk`
to the run. `adb install -r vtodo.apk` updates the app on a phone. A tag like `v0.2.0` also makes a release with
the APK, and the tag's message as its notes: `git tag -a v0.2.0 -F notes.md --cleanup=verbatim`, then push the tag. That needs these secrets in the repository:

- `VTODO_RELEASE_KEYSTORE_BASE64` (`base64 -w0 vtodo-release.jks`), `VTODO_RELEASE_KEYSTORE_PASSWORD`, `VTODO_RELEASE_KEY_ALIAS` and
  `VTODO_RELEASE_KEY_PASSWORD`. Keep a backup of the key: a phone only accepts updates signed with the same one. The website names it in
  `/.well-known/assetlinks.json`, so that its links open the app.
- `VTODO_SENTRY_DSN`, where crashes, failed requests and how long requests take are sent. Never what tasks say, tokens, or who you are.

## What stays Java

Android starts activities, widgets, receivers and jobs by the name of a Java class, so a thin one is needed for each. HTTPS and
the Keystore stay there too: Blood's own TLS is unaudited. Java adds the token to a request, and Blood never sees the one that is kept.

`widget/TodayWidgetReceiver` keeps the full name it had in the Kotlin app before this one, because widgets on home screens belong to that name.
`OldApp` removes what that app left on the phone.

The app needs Android 9 and a 64-bit ARM processor, because Blood does. The widget's list scrolls from Android 12 on.

## Ticking off without a connection

A tick is kept on the phone and sent again later, until the server answers. The server remembers a request's key for
ten minutes, and it may have got a tick that the phone heard nothing back about. So the tick is only sent again when a sync shows the task
still open with the same due date. That way a repeating task isn't finished twice.
