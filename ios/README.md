# Dump for iPhone

SwiftUI app, iOS 17+. Open `Dump.xcodeproj` in Xcode 26 or later (the project uses
folders that Xcode keeps in sync: add a file to `Dump/` or `DumpTests/` and it is
part of the app or the tests).

## What's here (EPIC-1)

- **Sign in with Apple** is the only way in. The app first asks the server for a
  single-use nonce (`POST /api/v1/auth/nonce`), gives Apple its SHA-256, and sends
  Apple's identity token with the raw nonce to `/api/v1/auth/apple`.
- **Face ID for returning people.** The refresh token is kept in the Keychain,
  released only by Face ID or the device passcode. On launch, Face ID unlocks it
  and the app refreshes. If the server refuses it, the app shows Sign in with Apple.
  Without a device passcode the Keychain won't hold it, so the person signs in with
  Apple each launch.
- **Tokens.** The access token lives in memory only. A call that gets 401 refreshes
  once and retries; simultaneous 401s share one refresh, because refreshing twice
  with the same token looks like reuse to the server.
- **Dump ID first.** After the first sign-in, "Pick your Dump ID" comes before
  anything else.
- **Friends.** Add by exact Dump ID, a scanned QR code, or a `dump://user/<id>`
  link (AirDrop, Messages, WhatsApp). Accept, decline, cancel, remove.
- **Profile.** Your @Dump ID as a QR code and a share button, and sign out.
- **Albums (TASK-37).**
  - **Albums tab:** your albums, newest first, and "New album" (a name, the
    trip's days and an optional description). You become its owner.
  - **On an album:**
    - **Dates and people:** its dates, and its people with their @Dump IDs.
    - **Add photos:** the picker below. Uploads keep going while you look
      elsewhere in the app.
    - **Owner:** "Add people" picks from your friends who aren't in the album
      yet. Swipe a member to remove them; their photos stay. The owner can
      delete the album, which deletes everyone's photos in it, after a
      confirmation.
    - **Members:** "Leave album"; their photos stay.
  - **Not yet:** choosing a cover photo, which needs the photo list (TASK-20),
    and editing an album's name or dates.

## Adding photos (EPIC-2)

The album screen opens these.

- **Picker (TASK-9).** `PhotoPickerView` opens on the album's days, counted as
  whole days in the phone's time zone. It lists those photos oldest first, with
  Select all. The dates can be changed.
  - With limited photo access, it shows only the photos the person shared, and
    points to Settings.
  - With no access, it shows a button to Settings.
- **Upload queue (TASK-10).** `UploadQueue` sends one photo per request,
  three at a time, as the original file (HEIC stays HEIC, edited photos send
  their edited version). It reports progress per photo and overall
  (`UploadQueueView`).
  - **Retries:** connection or server trouble is tried three times in all,
    waiting 2 s and then 4 s. A refusal (album gone, not signed in) isn't
    retried. "Try failed again" re-queues the photos that failed.
  - **Not accepted:** a file the server won't take, such as RAW, shows the
    server's reason.
  - **Duplicates:** re-sending a photo the person already uploaded shows
    "Already in the album".
  - **Limits:** uploads only run while the app is open, and the queue isn't
    kept if the app is closed.

## Settings

- **Bundle ID:** `com.example.dump` must match the backend's `APPLE_BUNDLE_ID`.
  Change both to your own, and pick your team under Signing & Capabilities; the
  Sign in with Apple capability is already in `Config/Dump.entitlements`.
- **Backend address:** the `DUMP_API_BASE_URL` build setting (Debug:
  `http://localhost:8000`). Plain HTTP is allowed only for local addresses.
- Sign in with Apple and Face ID need a signed build; on a simulator use
  Features → Face ID → Enrolled.

## Tests

```sh
xcodebuild test -project Dump.xcodeproj -scheme Dump \
  -destination 'platform=iOS Simulator,name=iPhone 17'
```

The tests use a fake server and a fake Keychain (`DumpTests/TestSupport.swift`), so
they need no backend, network or Face ID.
