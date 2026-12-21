#!/bin/sh
# Installs what the AppImage bundles, inside the Arch Linux build container.
set -eu

pacman -Syu --noconfirm --needed \
	python \
	python-gobject \
	python-aiohttp \
	python-evdev \
	python-qrcode \
	python-pillow \
	gtk4 \
	libadwaita \
	openssl \
	gstreamer \
	gst-python \
	gst-plugins-base \
	gst-plugins-good \
	gst-plugins-bad \
	gst-plugins-ugly \
	gst-plugin-va \
	libnice

# The phone as a VR headset: Monado with this repository's patches.
/bin/sh ./appimage/build-monado.sh

# Smaller builds of common libraries (mesa, llvm and friends).
get-debloated-pkgs --add-common --prefer-nano
