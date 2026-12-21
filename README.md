# Phone Controllers

**Your phone is the steering wheel. Another one is the pedals.**

Open a web page on your phone and your Linux PC gets a virtual joystick, the same kind of
device a plugged-in wheel is. No app on the phone, no driver on the PC.

<p align="center">
  <img src="docs/screenshots/phone-landscape.png" width="80%" alt="The phone as a steering wheel with signal and shift levers, buttons and pedals">
</p>

## Features

- **No app on the phone.** Scan a QR code and the phone becomes a wheel, pedals, gear lever
  and turn signals.
- **Force feedback.** When a game sends it, it turns the wheel on screen, and rumble
  vibrates the phone.
- **Several phones.** One as the wheel, one on the floor as pedals.
- **Two ways to steer.** Drag the wheel with your thumb, or hold the phone and turn it like
  a real wheel.
- **Look around.** Turn the phone to the side, in your hand or worn on your head, and the
  camera looks out the side window (Rigs of Rods, Virtual Driving School, and BeamNG.drive with its mod).
- **Three ways to press a pedal.** Slide a finger, tilt the phone, or cover its back camera.
- **Driving details.** A clutch with a bite point, indicators that cancel after the turn,
  and a gear lever.
- **Your layout.** Move, resize and remove any control on the phone.
- **Set up on the PC.** A desktop app shows what the game gets, live, and holds every
  setting.

<p align="center">
  <img src="docs/screenshots/dark-home.png" width="62%" alt="The desktop app: a live cockpit with the wheel, levers and pedals, the connected phones and the game using the wheel">
  <img src="docs/screenshots/phone-portrait.png" width="22%" alt="The phone page in portrait">
</p>

## Which games

Tested with **Rigs of Rods**, which the app sets up in one click. Other games would need the
controls bound in their own settings, and some only accept specific wheel models or gamepads,
so they may not see it at all. None has been tried yet; reports are welcome.

## Install

Linux only. Download the AppImage for your PC (`x86_64` or `aarch64`) from the
[releases](https://github.com/fxdave/PhoneControllers/releases), then:

```sh
chmod +x Phone_Controllers-*.AppImage && ./Phone_Controllers-*.AppImage
```

It isn't on Flathub; to use a Flatpak instead, build it:

```sh
git clone https://github.com/fxdave/PhoneControllers.git && cd PhoneControllers
flatpak-builder --user --install --install-deps-from=flathub --force-clean \
    build-dir flatpak/io.github.fxdave.PhoneControllers.yml
flatpak run io.github.fxdave.PhoneControllers
```

<details>
<summary>Or run it from source</summary>

Needs Python 3, GTK 4, libadwaita 1.7+ and PyGObject (`python-gobject gtk4 libadwaita` on
Arch).

```sh
python -m venv --system-site-packages .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m phonecontrollers
```

`.venv/bin/python server.py` runs it without a window.

On NixOS, use `shell.nix` instead of a venv: `nix-shell --run "python -m phonecontrollers"`.
</details>

## Start driving

1. Open **Phone Controllers** on the PC.
2. Scan the QR code with your phone (same Wi-Fi). Accept the certificate warning once:
   **Advanced → Proceed**.
3. Tap **Fullscreen** and drive.

The app walks you through the rest, including one-click setup for Rigs of Rods.

### Looking around with the phone on your head in BeamNG.drive

1. Close the game, then install the **BeamNG.drive: look around mod** from the home screen of
   the app. It works with the native Linux version of the game.
2. Under **Look around**, turn on **Look by turning the phone**, set **Send to the game by** to
   **BeamNG.drive mod**, and set **Side pointing forward** to match the mount (**Top edge** for
   a phone lying flat with its screen up).
3. For ±270° at ±45° of head turn, set **Camera turn per phone degree** to 6 and **Ignore the
   first** to 0.
4. To look up and down too, turn on **Nod to look up and down**.
   With **Head moves as it turns**, the view swings around your neck like a real head, and
   past 60° it leans to that side (**Lean for a look back**) so you see out the rear window
   instead of the headrest.
5. Face the monitor and press **Set straight ahead** in the app. Turning off **Let straight
   ahead follow slowly** stops small held turns sliding back, but press **Set** when the
   sensors have drifted.

The phone that looks is the one with the steering wheel, or one with all its controls hidden.

In **Virtual Driving School**, set **Send to the game by** to **OpenTrack (Virtual Driving
School)**. It needs no mod and no OpenTrack, and works in the driver's seat view, without VR.

In other games, set **Send to the game by** to **Joystick X/Y axes** and bind the two look
axes yourself in the game's controls: X is the camera turn (full at 180°), Y the nod (full at
85°).

### The phone as a VR headset (experimental)

Put the phone in a Cardboard-style holder with lenses, and VR games that use OpenXR draw for
it: the PC renders the picture, the phone shows it and turns the view with your head.

The AppImage brings everything it needs. The Flatpak doesn't have it yet. Run from source, it
needs:

- **Monado 25.1 with this repository's two patches** (`patches/`): one hands the pictures to
  the app, the other draws a wider view for turning the head. An unpatched Monado won't work,
  and the app says so instead of starting it.
- **GStreamer** with its base, good, bad and ugly plugins, and its Python bindings.
- Optionally `xrgears` for the 3D demo, and on NixOS the `vr-browser` from `shell.nix` for
  websites with an Enter VR button.

On NixOS, `nix-shell` brings all of it. Then:

1. Open **VR headset** in the app's menu and switch it on, before starting the game.
2. On the phone, open the **https** address and tap **VR**. Tap the screen to set straight ahead.
3. For a Steam game, press **Copy launch option** and paste it into the game's **Properties →
   Launch Options**. It only changes anything while the headset is on.
4. Set **Eye distance**, **Lens bend** and **Zoom** with the buttons at the bottom of the
   phone's screen until the grid looks straight and the world stays still as you turn.

One phone at a time can be the headset.

### If the app can't create the wheel

It needs access to `/dev/uinput`, which most desktop distros already give you. If not:

```sh
echo 'KERNEL=="uinput", GROUP="input", MODE="0660", TAG+="uaccess"' | sudo tee /etc/udev/rules.d/99-uinput.rules
sudo usermod -aG input "$USER"
sudo modprobe uinput && sudo udevadm trigger
```

Then log out and back in.

### If the phone can't reach the PC

Allow TCP ports 8765 and 8766 through the firewall.

<details>
<summary>Binding it in other games</summary>

The wheel shows up as a joystick called **Phone Controllers Wheel**: steering on `ABS_X`,
gas `ABS_Y`, brake `ABS_Z`, clutch `ABS_RZ`, look around `ABS_RUDDER` (turning speed) or
`ABS_WHEEL`/`ABS_GAS` (look direction X/Y, with **Joystick X/Y axes**), buttons 1–12 on
`BTN_TRIGGER` … `BTN_BASE6`, the turn signals on `BTN_TRIGGER_HAPPY1`/`2`. It takes force
feedback (constant, spring, damper, periodic, rumble).
</details>

## Contributing

Note: The project is vibecoded without the need for perfection, as phones are not perfect
controllers either. Bug reports and pull requests are welcome.

Run the tests with `.venv/bin/pip install pytest && .venv/bin/python -m pytest`, or
`nix-shell --run "python -m pytest"` on NixOS. Releases are
described in [RELEASING.md](RELEASING.md).

## License

GPL-3.0-or-later. See [LICENSE](LICENSE).
