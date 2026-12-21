#!/bin/sh
# Builds Monado, the OpenXR runtime VR games draw for, with this repository's patches (patches/)
# and installs it to /usr, inside the Arch Linux build container. Arch doesn't package Monado,
# and the app needs the patched one anyway. Only the parts the phone headset uses are built:
# the service, the OpenXR runtime library games load, and the remote headset driver.
set -eu

MONADO_VERSION=25.1.0
MONADO_SHA256=eabff7c75e69fd5006898afc5bf0110b79dbf3f4a7ca04f995f0cd4eb512e816

pacman -S --noconfirm --needed cmake ninja eigen glslang vulkan-headers vulkan-icd-loader \
	libglvnd libx11 libxcb wayland wayland-protocols libdrm libbsd python

ROOT=$(pwd)
BUILD=$(mktemp -d)
cd "$BUILD"
wget -q -O monado.tar.gz \
	"https://gitlab.freedesktop.org/monado/monado/-/archive/v$MONADO_VERSION/monado-v$MONADO_VERSION.tar.gz"
echo "$MONADO_SHA256  monado.tar.gz" | sha256sum -c -
tar xzf monado.tar.gz
cd "monado-v$MONADO_VERSION"
for patch in "$ROOT"/patches/*.patch; do
	patch -p1 < "$patch"
done

# Only the service is used from this build: the library games load comes from
# build-openxr-runtime.sh. Drivers for real headsets are left out where that is an option.
# libbsd stays: with it the service clears the socket a killed one left behind.
cmake -S . -B build -G Ninja \
	-DCMAKE_BUILD_TYPE=Release \
	-DCMAKE_INSTALL_PREFIX=/usr \
	-DBUILD_TESTING=OFF \
	-DBUILD_DOC=OFF \
	-DXRT_HAVE_SYSTEM_CJSON=OFF \
	-DXRT_HAVE_SDL2=OFF \
	-DXRT_HAVE_GST=OFF \
	-DXRT_HAVE_OPENCV=OFF \
	-DXRT_HAVE_SYSTEMD=OFF \
	-DXRT_HAVE_DBUS=OFF \
	-DXRT_HAVE_LIBUSB=OFF \
	-DXRT_HAVE_HIDAPI=OFF \
	-DXRT_HAVE_JPEG=OFF \
	-DXRT_HAVE_REALSENSE=OFF \
	-DXRT_HAVE_OPENVR=OFF \
	-DXRT_HAVE_PERCETTO=OFF \
	-DXRT_HAVE_ONNXRUNTIME=OFF \
	-DXRT_FEATURE_STEAMVR_PLUGIN=OFF \
	-DXRT_MODULE_MONADO_CLI=OFF
cmake --build build
cmake --install build

cd "$ROOT"
rm -rf "$BUILD"
