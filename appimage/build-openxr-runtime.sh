#!/bin/sh
# Builds libopenxr_monado.so, the OpenXR runtime library VR games load to reach the AppImage's
# Monado. Games load it into their own process, outside the AppImage, so it has to work with an
# old C library: on x86_64 it is built in the Steam Runtime 3 (sniper) SDK, whose 2.31 every
# Steam game has, and on aarch64, which that SDK lacks, in Ubuntu 22.04. The rest of Monado is
# built by build-monado.sh. Writes openxr-runtime/libopenxr_monado.so for make-appimage.sh.
set -eu

MONADO_VERSION=25.1.0
MONADO_SHA256=eabff7c75e69fd5006898afc5bf0110b79dbf3f4a7ca04f995f0cd4eb512e816
EIGEN_VERSION=3.4.0
EIGEN_SHA256=8586084f71f9bde545ee7fa6d00288b264a2b7ac3607b974e54d13e7162c1c72

. /etc/os-release
if [ "$ID" != steamrt ]; then
	export DEBIAN_FRONTEND=noninteractive
	apt-get update
	apt-get install -y --no-install-recommends ca-certificates wget patch build-essential \
		cmake ninja-build pkg-config python3 glslang-tools libvulkan-dev libgl-dev libx11-dev \
		libglx-dev libopengl-dev libudev-dev
fi

ROOT=$(pwd)
BUILD=$(mktemp -d)
cd "$BUILD"
wget -q -O monado.tar.gz \
	"https://gitlab.freedesktop.org/monado/monado/-/archive/v$MONADO_VERSION/monado-v$MONADO_VERSION.tar.gz"
wget -q -O eigen.tar.gz \
	"https://gitlab.com/libeigen/eigen/-/archive/$EIGEN_VERSION/eigen-$EIGEN_VERSION.tar.gz"
sha256sum -c - <<EOF
$MONADO_SHA256  monado.tar.gz
$EIGEN_SHA256  eigen.tar.gz
EOF
tar xzf monado.tar.gz
tar xzf eigen.tar.gz
cmake -S "eigen-$EIGEN_VERSION" -B eigen-build -DCMAKE_INSTALL_PREFIX="$BUILD/eigen" \
	-DBUILD_TESTING=OFF -DEIGEN_BUILD_DOC=OFF >/dev/null
cmake --install eigen-build >/dev/null

cd "monado-v$MONADO_VERSION"
# The same source as the service, so the two speak the same protocol.
for patch in "$ROOT"/patches/*.patch; do
	patch -p1 < "$patch"
done

cmake -S . -B build -G Ninja \
	-DCMAKE_BUILD_TYPE=Release \
	-DCMAKE_PREFIX_PATH="$BUILD/eigen" \
	-DBUILD_TESTING=OFF \
	-DBUILD_DOC=OFF \
	-DXRT_HAVE_SYSTEM_CJSON=OFF \
	-DXRT_HAVE_SDL2=OFF \
	-DXRT_HAVE_GST=OFF \
	-DXRT_HAVE_OPENCV=OFF \
	-DXRT_HAVE_SYSTEMD=OFF \
	-DXRT_HAVE_DBUS=OFF \
	-DXRT_HAVE_LIBBSD=OFF \
	-DXRT_HAVE_LIBUSB=OFF \
	-DXRT_HAVE_HIDAPI=OFF \
	-DXRT_HAVE_WAYLAND=OFF \
	-DXRT_FEATURE_STEAMVR_PLUGIN=OFF \
	-DXRT_MODULE_MONADO_CLI=OFF
cmake --build build --target openxr_monado
install -Dm644 build/src/xrt/targets/openxr/libopenxr_monado.so -t "$ROOT/openxr-runtime"

cd "$ROOT"
rm -rf "$BUILD"
