# Changelog

All notable changes to PC Remote. Versions follow [Semantic Versioning](https://semver.org)
(shown in the app without a trailing `.0`, so 1.0.0 appears as 1.0).
The release workflow publishes the section matching each tag as its release notes.

## [Unreleased]

## [1.1.3] - 2026-12-19

### Changed
- The pairing code and IP addresses are now hidden in the PC window until you
  click **Show**, so they don't leak if the window ends up in a screen share or
  stream. This covers the code, the link, connected and trusted devices, the
  activity log, and the QR code and certificate windows. Clicking the hidden
  code or link shows them too. They hide again by themselves after 10 seconds
  (the **Hide** button counts down), or straight away with **Hide**, and they
  start hidden every time the app opens. **Copy link** and the QR code still work
  while hidden.

## [1.1.2] - 2026-12-19

### Added
- **QR code** button next to the link in the PC window. Scan it with the phone's
  camera to open PC Remote without typing the address.

### Fixed
- Typing with an Android phone's keyboard now works. Android keyboards send each
  word as it is being composed, which the app used to ignore, so nothing was typed.

### Changed
- The installer now downloads and installs the ViGEmBus driver that Xbox controller
  mode needs, when it's missing, instead of leaving you to find it. It asks for admin
  rights once; if you say no, in-app updates won't ask again.

## [1.1.1] - 2026-12-15

### Fixed
- The on-screen keyboard no longer covers the **Send text & clipboard** box on the
  Keys tab. The page now shrinks to fit above it and scrolls the box into view.
- iOS can leave a black strip below the tab bar after the keyboard closes, when the
  app is opened from the Home Screen. The app now notices and makes iOS measure the
  screen again, instead of staying that way until it is force-quit.

## [1.1.0] - 2026-12-10

### Added
- **Game** tab: a full-screen landscape game controller.
  - Keyboard & mouse mode: a movement stick, a look pad and 15 buttons, each
    mappable to any key, mouse button or scroll step.
  - Xbox controller mode: a virtual Xbox 360 controller with analog sticks,
    using the ViGEmBus driver.
- New tab bar icons, all drawn the same size.

## [1.0.0] - 2026-12-07

First public release.

### Features
- Turns an iPhone into a trackpad, keyboard, media remote, window switcher
  and live screen viewer for a Windows PC, served from the PC over your own
  Wi-Fi. No cloud, no account, nothing to install on the phone.
- Encrypted with a certificate generated on the PC; a 6-digit pairing code that
  changes every launch, with optional "remember this iPhone".
- Windows installer (per user, no admin prompt) with Start menu entry,
  optional desktop shortcut and a proper uninstaller, plus a portable exe.
- Built-in updater: checks GitHub Releases (no sign-in needed), verifies each
  download's SHA-256 and upgrades in place. Optional automatic install that
  waits until no phone is connected.
- Link to the official GitHub page in the window and in Settings.
