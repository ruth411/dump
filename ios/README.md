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
- Albums come with TASK-37.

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
