# NixOS has no /usr/bin/python and a pip venv can't find GTK, so run from source with:
#   nix-shell --run "python -m phonecontrollers"
#   nix-shell --run "python -m pytest"
{ pkgs ? import <nixpkgs> { } }:

let
  # Hands its pictures to the app instead of showing them in a window, and sees further to the
  # sides than the phone shows, so there is picture left when the head turns.
  # The patches, and the remote headset's protocol in phonecontrollers/vr.py, are for 25.1.
  monado = pkgs.lib.warnIf (pkgs.lib.versions.majorMinor pkgs.monado.version != "25.1")
    "Monado ${pkgs.monado.version}: the VR patches were made for 25.1 and may not fit"
    pkgs.monado.overrideAttrs (old: {
      patches = (old.patches or [ ]) ++ [
        ./patches/monado-stream-file.patch
        ./patches/monado-wide-view.patch
      ];
    });

  # Chrome is the one browser here whose websites can use the headset: Firefox can't on Linux, and
  # Nixpkgs builds Chromium without it. It isn't free software, so it has to be allowed by name.
  chrome = (import pkgs.path {
    inherit (pkgs.stdenv.hostPlatform) system;
    config.allowUnfreePredicate = package: pkgs.lib.getName package == "google-chrome";
  }).google-chrome;

  # Chrome's sandbox only lets its VR part read graphics drivers listed in /usr/share, which NixOS
  # doesn't have, so it gets its own view of the system with that folder in it. The driver itself
  # is loaded before the sandbox closes, by name, so the list has to give names without a folder.
  vr-browser = pkgs.writeShellScriptBin "vr-browser" ''
    set -eu
    drivers="''${XDG_RUNTIME_DIR:-/tmp}/phone-controllers-vr-drivers"
    mkdir -p "$drivers"
    files= folders=
    for file in /run/opengl-driver/share/vulkan/icd.d/{intel,radeon}_icd.x86_64.json; do
      [ -e "$file" ] || continue
      library=$(sed -nE 's/.*"library_path": *"([^"]+)".*/\1/p' "$file")
      sed -E 's#("library_path": *")[^"]*/#\1#' "$file" > "$drivers/''${file##*/}"
      files="$files''${files:+:}/usr/share/vulkan/icd.d/''${file##*/}"
      folders="$folders''${library%/*}:"
    done
    export VK_DRIVER_FILES="$files" LD_LIBRARY_PATH="$folders''${LD_LIBRARY_PATH:-}"
    exec ${pkgs.bubblewrap}/bin/bwrap --dev-bind / / --tmpfs /usr --ro-bind /usr/bin /usr/bin \
      --ro-bind "$drivers" /usr/share/vulkan/icd.d -- ${pkgs.lib.getExe chrome} \
      ''${WAYLAND_DISPLAY:+--ozone-platform=wayland} \
      --enable-features=OpenXR --force-webxr-runtime=openxr "$@"
  '';
in
pkgs.mkShell {
  packages = [
    (pkgs.python3.withPackages (python: [
      python.aiohttp
      python.evdev
      python.qrcode
      python.pillow
      python.pygobject3
      python.pytest
      python.gst-python
    ]))
    pkgs.gtk4
    pkgs.libadwaita
    pkgs.gobject-introspection
    pkgs.openssl
    pkgs.luajit
    pkgs.nodejs
    pkgs.wrapGAppsHook4
    # The phone as a VR headset: the runtime games draw for, a demo, and the video.
    monado
    pkgs.xrgears
    vr-browser
    pkgs.gst_all_1.gstreamer
    pkgs.gst_all_1.gst-plugins-base
    pkgs.gst_all_1.gst-plugins-good
    pkgs.gst_all_1.gst-plugins-bad
    pkgs.gst_all_1.gst-plugins-ugly
    pkgs.libnice
  ];
  LIBVA_DRIVERS_PATH = "/run/opengl-driver/lib/dri";
}
