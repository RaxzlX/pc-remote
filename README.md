# PC Remote — control Windows from your iPhone

![PC Remote: your iPhone becomes a trackpad, keyboard, media remote, screen viewer and game controller for your PC](docs/screenshots/hero.png)

<p align="center">
  <a href="https://github.com/RaxzlX/pc-remote/releases/latest"><b>Download the latest release</b></a>
</p>

A desktop app that turns your iPhone into a trackpad, keyboard, media remote,
screen viewer and game controller for this PC. Everything runs on your own Wi-Fi — no account,
no cloud service, no App Store purchase.

The connection is encrypted, and your phone has to enter a 6-digit code shown
on the PC before it can control anything. That code changes every launch — but
a phone you tell it to remember never has to type it again.

## Screenshots

**On your iPhone:** pair once, then use the trackpad, keyboard, window
switcher, media controls, live screen view, game controller and power menu.

![The eight phone screens: pairing, trackpad, keyboard, window switcher, media and presenter, live screen, game controller, power and stats](docs/screenshots/phone-screens.png)

**Play games:** turn the phone sideways for a controller that sends keys and
mouse to any game, or shows up in Windows as a real Xbox controller.

![The game controller on a phone held sideways, in keyboard and mouse mode and in Xbox controller mode](docs/screenshots/game-controller.png)

**On your PC:** the pairing code, a QR code to open the link, connected phones,
one-click updates and settings.

![The desktop app with an update available, next to its QR code and Settings windows](docs/screenshots/desktop-app.png)

---

## Start here

**1. Install and open the app**

Download **`PC-Remote-Setup-<version>.exe`** from the repository's
[Releases](https://github.com/RaxzlX/pc-remote/releases) page and run it. It
installs for your user only, so there's no admin prompt, and adds PC Remote to
the Start menu (and the desktop, if you tick that box).

Prefer not to install? Grab **`PC-Remote-<version>-portable.exe`** instead and
run it from any folder. It keeps its settings beside itself.

> **Only download PC Remote from its official page:
> <https://github.com/RaxzlX/pc-remote>.** The app links there too (bottom-right
> of the window, and in Settings). A copy from anywhere else could be modified.

**"Windows protected your PC"?** The installer isn't code-signed (a signing
certificate costs hundreds a year), so SmartScreen may warn the first time.
Click **More info** → **Run anyway**. Each release lists SHA-256 checksums in
`SHA256SUMS.txt` if you want to confirm your download is the official one.
Updates installed from inside the app are verified automatically.

A window opens with the pairing code and a link. It starts listening
straight away. Both start hidden, so they don't show up if you're sharing your
screen: click **Show** (or the hidden code or link) to see them. They hide
again by themselves after 10 seconds, or straight away with **Hide**.

**2. If a firewall warning appears in the app, click "Allow through firewall"**

Windows blocks incoming connections by default, which stops your phone from
reaching the PC. The button asks for admin rights and adds a rule for private
networks only. The app only shows this when the rule is actually missing.

**3. Open the link in Safari on your iPhone**

Something like `https://<your-PC-address>:8787/` (the app shows the exact link). Phone and PC must be on the same
Wi-Fi. To skip typing it, click **QR code** next to the link and scan it with
the phone's camera, then tap the link that appears.

Safari will warn that the connection isn't private. That's expected — the
certificate was generated on your PC, so no public authority vouches for it.
Tap **Show Details** → **visit this website**. The connection is fully
encrypted either way. To get rid of the warning permanently, see
[Removing the Safari warning](#removing-the-safari-warning).

**4. Enter the pairing code**

Type the 6 digits from the PC window (click **Show** if they're hidden).
You're in.

**5. Add it to your Home Screen**

In Safari: **Share** → **Add to Home Screen**. It then launches fullscreen with
its own icon, and stays paired until you or the PC disconnects.

---

## Where does the web app actually live?

**Your PC serves it.** There is no website, no cloud account, and nothing of
yours on anyone else's computer.

When the app is running it listens on your home Wi-Fi. Opening the link on
your iPhone fetches the page straight off your PC, over your own network.
"Add to Home Screen" saves a shortcut to that address — the icon looks like an
app, but tapping it still loads the page from your PC each time.

So:

- **The PC does not need to run 24/7** — only when you actually want to use
  the remote.
- **If the PC is off, asleep, or the app is closed**, the Home Screen icon will
  fail to load. That is expected, not a bug.
- **Nothing is reachable from the internet.** It only works while your phone
  is on the same Wi-Fi.
- **Your phone uses no data for this** — the traffic never leaves your router.

If you would rather not open the app by hand every time, turn on **Start with
Windows** in Settings. Then it is running whenever the PC is, and the phone
can connect without you touching the keyboard. That is as close to "always
available" as this gets, and it still stops when the PC sleeps.

## Security

**Encryption.** All traffic runs over TLS 1.2+ using a certificate generated on
your PC the first time the app runs. The private key never leaves the machine.

**Pairing.** Nothing can control the PC without a session token. There are
exactly two ways to get one: enter the current 6-digit code, or present a
device key from a phone you previously chose to remember. The code is
regenerated every launch, so restarting drops every active session.

**Trusted devices.** The device key is 256 bits of randomness and only its
hash is stored on the PC. A bad device key counts against the same lockout as
a bad code, so it cannot be guessed at either. See
[Staying paired](#staying-paired) to revoke one.

**Brute force.** Five wrong codes locks that device out for 30 seconds, and the
lockout doubles each time it happens again, up to 15 minutes. Codes are
compared in constant time.

**Scope.** The server listens on your local network only. It is not reachable
from the internet unless you deliberately forward a port — don't.

Anyone who has the code while the app is running gets full control of the PC,
so treat it like a password. If someone's looking over your shoulder, hit
**New code**.

**Screen sharing.** The PC window hides the pairing code and every IP address
(the link, devices, the activity log, the QR code and certificate windows)
until you click **Show**, hides them again 10 seconds later, and starts with
them hidden every time the app opens. So a window that pops up during a
Discord call or a stream shows dots instead.

---

## Staying paired

Ticking **Remember this iPhone** when you enter the code means you will not be
asked for it again. The PC issues your phone a long-lived device key, and from
then on the phone trades that key for a session automatically — even after the
PC app restarts and the pairing code has changed.

The key is stored on the phone. The PC only keeps a **hash** of it, so
`devices.json` is useless to anyone who reads it.

Remembered phones appear under **Trusted devices** in the app, with when each
was last used. **Forget** puts one back to needing the code; **Forget all**
clears the lot. You can switch the whole feature off with *Let devices stay
trusted* in Settings.

Trust is revoked when:

- you tap **Forget** (or **Forget all**) on the PC,
- you tap **Disconnect** on the phone — that is a deliberate full sign-out,
- or you switch the feature off in Settings.

Changing the pairing code does **not** kick trusted devices; that is the point
of them. Use **Forget all** if you want everything locked out.

## Disconnecting

**From the PC** — each device in the app has a **Disconnect** button, plus
**Disconnect all**. The phone drops immediately and returns to the code screen.

**From the phone** — the ⏻ button in the top-right, or **Disconnect from PC**
under the Power tab.

**Everything at once** — **Stop server**, or just close the app.

Disconnecting from the **phone** is a full sign-out: it drops the session and
the trust, so that phone types the code next time. Disconnecting from the
**PC** only ends the session — a trusted phone shows a one-tap **Reconnect**
button instead of the keypad.

---

## Using it

### Pad
The whole dark area is a trackpad.

| Gesture | Does |
|---|---|
| One finger drag | Move the cursor |
| Tap | Left click |
| Two-finger tap | Right click |
| Three-finger tap | Middle click |
| Two-finger drag | Scroll (flick it and it keeps going, then slows down) |
| One finger on the right-edge strip | Scroll |
| Two-finger pinch | Zoom (Ctrl + mouse wheel) |
| Double-tap, then hold and drag | Click and drag (move windows, select text) |
| Three-finger swipe up / down | Task view / show desktop |
| Three-finger swipe left / right | Switch app |
| Four-finger swipe left / right | Switch virtual desktop |

Under the pad: **⌨ Type** opens the keyboard without leaving the trackpad,
**✋ Hold** keeps the left button pressed for long drags, plus ⌫ and ⏎.

The pointer accelerates: slow drags stay precise, fast flicks cross the whole
screen. **Trackpad settings** has pointer speed, scroll speed, the edge strip,
and the scroll style:

- **Classic** (default) sends whole mouse-wheel clicks. Every Windows app
  understands these.
- **Smooth** sends fine steps. Browsers scroll beautifully with it, but some
  older apps ignore steps smaller than a full click.

Arrow keys, ⌫, Del, PgUp/PgDn and the volume buttons repeat when you hold
them. **Keep this phone awake** (Power tab) stops the iPhone dimming while you
use it.

If the page ever ends up zoomed in, pinch out or tap the **Reset zoom** button
that appears.

### Keys
**Open keyboard** brings up the iOS keyboard and sends what you type straight
to Windows, including emoji and accented characters.

Modifier buttons (Ctrl / Alt / Shift / Win) are **sticky** — tap Ctrl and it
stays lit until you tap it off, so Ctrl+C then Ctrl+V works without
re-toggling. Any key pressed while a modifier is lit becomes a combo.

**⊞ Start** presses the Windows key on its own to open the Start menu. That's
separate from the **Win** toggle, which is only for building combos like
Win+E. (If Win happens to be lit when you tap Start, it isn't pressed twice.)

There's also a d-pad, function keys, a number pad, one-tap shortcuts (Copy,
Paste, Alt+Tab, Task Manager, Snip…), a box for sending long text, and
clipboard transfer in both directions.

**My shortcuts** lets you save your own buttons — either a key combo
(`ctrl,shift,n`) or a block of text to type. Handy for an email address, a
sign-off, a licence key, or an awkward combo you can never remember. They're
stored on the phone, not the PC. Press and hold one to delete it.

### Apps
A live list of every open window. Tap one to bring it to the front, or ✕ to
close it. This is the fastest way to drive a single-monitor PC from the phone —
no guessing how many times to press Alt+Tab.

Below that:

- **Arrange the active window** — snap left/right, maximise, minimise, restore,
  show desktop, and pin a window **always on top**.
- **Virtual desktops** — the closest thing to a second monitor. Park windows on
  another desktop and flick between them, or open Task view.

### Media
Real volume control with the level read back live from Windows, transport
buttons, a presenter mode for slides, and app launchers.

### Screen
Live view of your desktop with the PC's pointer drawn on it. It is **off by
default**: nothing is sent from the PC until you tap **▶ Start screen
sharing**, and it keeps going (even if you switch tabs) until you tap
**Stop**. It only pauses while the app is in the background, since iOS cuts
the connection then, and picks up again when you come back.

The first toolbar button switches between three modes:

- **👆 Touch** — tap to click right there, tap twice to double-click, touch
  and hold still to right-click. Slide your finger and a **magnifier** appears
  above it so you can see exactly what you are aiming at; lift to click.
- **🖱 Pointer** — the precise one. Drag anywhere to move the pointer like a
  trackpad, tap to click where it is, two-finger tap to right-click,
  double-tap and hold to drag. When zoomed, the view follows the pointer.
- **👁 View** — look only; nothing reaches the PC.

**Pinch to zoom** up to 8×, or use **−** / **+**. Zooming in asks the PC for
just the part you are looking at, at full resolution, so small text stays
sharp instead of turning to mush. Two fingers drag the view around when
zoomed, and scroll the PC otherwise (always in Pointer mode).

The rest of the toolbar: **Right** makes the next tap a right click, **Drag**
holds the left button (in Touch mode, each slide becomes a drag), **Type**
opens the keyboard, **Full** gives the picture the whole screen (turn the
phone sideways for the biggest view), and in full screen **Hide** tucks the
toolbar into a corner so you can reach the taskbar.

The phone confirms each frame before the PC sends more, so the picture stays
live instead of drifting behind on a slow connection. **Stream settings**
shows the frame rate and size and lets you trade quality for speed.

### Game
Turns the iPhone into a game controller: turn it sideways and tap **Start
controller**. There are two modes:

![Keyboard and mouse mode, and Xbox controller mode](docs/screenshots/game-controller.png)

- **Keyboard & mouse** works with any PC game. The left stick holds W/A/S/D
  (or the arrow keys), dragging on the right half of the screen moves the
  mouse to look around, and every button can be set to any key, mouse button
  or scroll step (tap ✎). Keys are sent the way a physical keyboard sends
  them, so games that ignore ordinary simulated typing still see them.
- **Xbox controller** plugs a virtual Xbox 360 controller into Windows, with
  two analog sticks, triggers and every button, for games with controller
  support. This needs the free
  [ViGEmBus driver](https://github.com/nefarius/ViGEmBus/releases) on the PC.
  The installer downloads and installs it for you when it's missing (it asks
  for admin rights once); with the portable exe, install it yourself.

Anything held down is let go of when you leave the controller, lock the
phone or lose the connection, and the virtual Xbox controller is unplugged.

### Vibration feedback
Clicks, buttons and gestures give a light tap you can feel. This uses the
iPhone's switch haptic, which needs **iOS 18** or newer. Turn it off under
Power → **Vibration feedback**.

### Power
Live **CPU, memory, uptime** and battery readouts — useful for checking whether
a render or download has finished without walking over.

**Keep PC awake** blocks sleep and the screensaver for as long as it's on.
Good for long downloads or a presentation. It turns itself off when you switch
it off, when the app stops, or when the PC app quits.

Then lock, sleep, monitor off/on, sign out, restart, shut down. Restart and
shutdown wait 10 seconds — **Cancel timer** calls it off. You can disable this
whole section in Settings.

---

## Updates

PC Remote checks GitHub for a new release shortly after it starts and every
six hours after that. When there is one, a banner appears at the top of the
window: **Install update** downloads it, checks it, and restarts PC Remote on
the new version. **What's new** opens the release notes.

Under **Settings → Updates**:

- **Check for updates automatically** turns the background check on or off.
- **Install updates automatically** downloads new versions in the background
  and installs them once no phone is connected, so you're never cut off
  mid-use. Off by default.
- **Check now** checks straight away.

Every download is checked against the SHA-256 checksum published with the
release before it is run. If it doesn't match, it is thrown away.

The check talks to GitHub anonymously, so no account or sign-in is needed.

Your settings, certificate and trusted phones are kept across updates.

---

## Screen mirroring quality

With **Pillow** installed the mirror runs as JPEG at full resolution and about
12 fps. Without it there's a built-in fallback that needs no extra packages but
sends much larger frames, so it drops to 640px and 2 fps.

The installer and portable exe already include Pillow. When running from
source, install it with:

```bash
pip install pillow
```

Then restart the app. The Screen tab says which mode it's in.

---

## Removing the Safari warning

Optional, once per iPhone. In the app, click **Set up certificate** and open
the address it shows on your phone. That page hands you a configuration
profile and walks you through it:

1. Download the profile, then **Allow**.
2. **Settings** → **Profile Downloaded** → **Install**.
3. **Settings** → **General** → **About** → **Certificate Trust Settings**.
4. Turn on the switch for **PC Remote Local CA**.

That page is served over plain HTTP on purpose — fetching it over HTTPS would
trip the very warning it exists to remove. It only ever hands out the public
certificate; no pairing code or control endpoint is exposed there.

---

## Troubleshooting

**Phone can't reach the page**
- Confirm both devices are on the same Wi-Fi. Cellular or "guest" networks
  can't see your PC.
- Click **Allow through firewall** in the app.
- Set your Wi-Fi to **Private**: Settings → Network & Internet → Wi-Fi → your
  network → Network profile type → Private.
- If the PC has several addresses, the app shows the most likely one; other
  adapters (VirtualBox, VPNs) may need trying manually.

**"That code is not right"** — the app generates a new code every launch. Check
the current one in the window.

**Locked out** — wait for the timer, or hit **New code** on the PC to clear it
instantly.

**Phone drops when it sleeps** — expected. It reconnects on wake, and only asks
for the code again if the PC actually ended the session.

**Cursor moves but clicks do nothing in a game** — some games use exclusive
raw-input capture, and anti-cheat systems may block synthetic input.

**Keyboard types nothing** — Windows sends input to whichever window is
focused. Click the target window first.

**Black strip below the tab bar** — an iOS bug that can appear after the
keyboard closes. Version 1.1.1 and later corrects it within about a second; if
it ever stays, fully close the app on the iPhone and reopen it.

**Port already in use** — change it in Settings; the app restarts itself.

---

## Files

### Where your data lives

| Copy | Settings, certificate, trusted phones |
|---|---|
| Installed | `%LOCALAPPDATA%\PC Remote` (kept on upgrade; uninstalling asks) |
| Portable exe | Beside the exe |
| Source | The project folder |

| File | Purpose |
|---|---|
| `certs/` | Generated certificates. Safe to delete: they regenerate |
| `devices.json` | Hashes of trusted devices. Delete it to forget them all |
| `config.json` | Port, TLS toggle, pointer speed, update options and other preferences |
| `error.log` | Written only if the app fails to start |

Deleting `certs/` forces a fresh certificate. Any iPhone that installed the old
trust profile would then need the new one.

### Project layout

| Path | Purpose |
|---|---|
| `src/app_main.py` | Entry point the exe is built from |
| `src/gui.py` | Desktop window |
| `src/server.py` | HTTPS + WebSocket server, firewall and startup helpers |
| `src/security.py` | Pairing codes, sessions, lockouts, trusted devices |
| `src/tlscert.py` | Certificate generation (pure stdlib X.509) |
| `src/updater.py` | Checks, downloads, verifies and installs updates |
| `src/version.py` | The app version (one place to change it) |
| `src/paths.py` | Where the app reads its payload and writes its state |
| `src/winput.py` | Windows input, windows, volume, clipboard, stats (ctypes) |
| `src/wscreen.py` | Screen capture and encoding |
| `src/qrgen.py` | QR code for the phone link (no dependencies) |
| `src/xpad.py` | Virtual Xbox 360 controller via the ViGEmBus driver |
| `src/www/` | The phone-side app |
| `PC Remote.pyw` | Run the app from source (double-click) |
| `scripts/build.py` | Builds the exe, and with `--release` the installer |
| `scripts/desktop_screenshots.py` | Retakes the desktop app screenshot with demo data |
| `scripts/make_icon.py` | Regenerates the icons |
| `scripts/release_notes.py` | Pulls a version's notes out of `CHANGELOG.md` |
| `installer/PCRemote.iss` | Inno Setup script for the installer |
| `tests/` | Unit tests (`python -m unittest discover -s tests`) |
| `.github/workflows/` | CI on every push, release build on every version tag |

---

## Development

Running from source needs only Python 3.10+ on Windows: double-click
`PC Remote.pyw`. Pillow is optional and only affects the Screen tab.

```powershell
python -m pip install -r requirements-dev.txt   # PyInstaller + Pillow
python -m unittest discover -s tests             # tests
python scripts/build.py                          # dist\PC Remote.exe
python scripts/build.py --release                # + installer and checksums in dist
elease
```

`--release` also needs [Inno Setup 6](https://jrsoftware.org/isinfo.php)
(`winget install JRSoftware.InnoSetup`). `build/` and `dist/` are scratch
space and can be deleted at any time.

### Releasing a new version

1. Bump `__version__` in `src/version.py`.
2. Move the `[Unreleased]` notes in `CHANGELOG.md` under a new
   `## [x.y.z] - date` heading.
3. Commit, then tag and push:

   ```powershell
   git tag vx.y.z
   git push origin main vx.y.z
   ```

The **Release** workflow checks the tag matches `version.py`, runs the tests,
builds the installer, portable exe and `SHA256SUMS.txt`, and publishes a
GitHub Release with the changelog section as its notes. Installed copies pick
it up on their next check.
