# The Android app in Blood

Written anew from what the app should do, not translated from `android/`. That app stays until this one can do the same.

- `core/` what the app knows and decides: tasks, My work, reminders, syncing, ticking off. It has no access to anything.
  `Phone.on` is told what happened and gives back orders: send this, keep these tasks, sign out.
- `screens/` draws it with Blood's `ui`, in vSuite's colors.
- `desk/` shows the screens on a computer with made-up tasks: `blood run desk.main`, and `desk.dark.main`. On Linux that
  needs wgpu-native v29 (see `ui`'s README). `--headless-render out.png --frames 2` makes a picture instead of a window.

Look at a picture after changing a screen: the tests know where things are, not whether anyone can read them.

    blood check && blood lint && blood test phone screens

## What stays Java

Android starts activities, widgets, receivers and jobs by the name of a Java class, so a thin one is needed for each. HTTPS and
the Keystore stay there too: Blood's own TLS is unaudited. Java adds the token to a request, and Blood never sees it.

The app needs Android 9 and a 64-bit ARM processor, because Blood does.

## To do before it replaces `android/`

- [x] My work, ticking off, reminders (what to remind of, not yet the alarms), syncing
- [ ] The Android app around it: the activity, requests, keeping tasks on the phone
- [ ] Signing in with Antigen or a token, signing out
- [ ] A task's page: notes in Markdown, files, dependencies, fields
- [ ] Making, changing, moving and removing a task
- [ ] All tasks: projects, search, filters
- [ ] The Today widget, alarms, notifications with Done
- [ ] Links to the website that open the app
- [ ] Error reports, the release build and its signing key
