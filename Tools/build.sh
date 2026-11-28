#!/usr/bin/env bash
# End-to-end release build for LeviCreativeTabs.
#
# Required environment:
#   ANDROID_NDK_HOME     Android NDK r28c (or newer r28) root
#   PRELOADER_LIBRARY    libpreloader.so to link against (LeviLaunchroid 1.7.0 runtime), or
#                        set BUILD_PRELOADER=1 to build preloader-android at the pinned commit
# Optional:
#   LCT_VANILLA_UI_DIR   directory with vanilla ui/inventory_screen*.json (composer tests);
#                        FETCH_VANILLA_UI=1 fetches them from Mojang/bedrock-samples v1.26.60.5
#   LCT_GAME_LIBRARY     libminecraftpe.so 1.26.66.1 for the independent signature re-check
#   OUT_DIR              release output directory (default: dist)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
PRELOADER_COMMIT=cc08b40a31471d3e2dedb267f5f17b28da2b0604
BEDROCK_SAMPLES_TAG=v1.26.60.5
OUT_DIR="${OUT_DIR:-$ROOT/dist}"
WORK="$ROOT/build"
mkdir -p "$WORK"

: "${ANDROID_NDK_HOME:?set ANDROID_NDK_HOME to the Android NDK r28c root}"
TOOLCHAIN="$ANDROID_NDK_HOME/build/cmake/android.toolchain.cmake"
LLVM_BIN="$(echo "$ANDROID_NDK_HOME"/toolchains/llvm/prebuilt/*/bin)"
SYSROOT_LIB="$(echo "$ANDROID_NDK_HOME"/toolchains/llvm/prebuilt/*/sysroot/usr/lib/aarch64-linux-android)"
export PATH="$LLVM_BIN:$PATH"

echo "== source gates"
python3 tools/check_source.py

if [[ "${FETCH_VANILLA_UI:-0}" == 1 && -z "${LCT_VANILLA_UI_DIR:-}" ]]; then
    echo "== fetching vanilla UI definitions ($BEDROCK_SAMPLES_TAG)"
    rm -rf "$WORK/bedrock-samples"
    git init -q "$WORK/bedrock-samples"
    git -C "$WORK/bedrock-samples" remote add origin https://github.com/Mojang/bedrock-samples
    git -C "$WORK/bedrock-samples" sparse-checkout set --no-cone \
        resource_pack/ui/inventory_screen.json resource_pack/ui/inventory_screen_pocket.json
    git -C "$WORK/bedrock-samples" fetch -q --depth 1 --filter=blob:none origin tag "$BEDROCK_SAMPLES_TAG"
    git -C "$WORK/bedrock-samples" checkout -q "$BEDROCK_SAMPLES_TAG"
    LCT_VANILLA_UI_DIR="$WORK/bedrock-samples/resource_pack/ui"
fi

echo "== host tests"
cmake -S . -B "$WORK/host" -G Ninja -DCMAKE_BUILD_TYPE=Debug \
    -DCMAKE_C_COMPILER="${HOST_CC:-gcc}" -DCMAKE_CXX_COMPILER="${HOST_CXX:-g++}" \
    -DLCT_VANILLA_UI_DIR="${LCT_VANILLA_UI_DIR:-}" -DLCT_GAME_LIBRARY="${LCT_GAME_LIBRARY:-}"
cmake --build "$WORK/host"
"$WORK/host/lct_tests"
if [[ -n "${LCT_GAME_LIBRARY:-}" ]]; then
    "$WORK/host/lct_sigcheck" "$LCT_GAME_LIBRARY"
fi

if [[ "${BUILD_PRELOADER:-0}" == 1 && -z "${PRELOADER_LIBRARY:-}" ]]; then
    echo "== preloader-android $PRELOADER_COMMIT"
    if [[ ! -d "$WORK/preloader-android/.git" ]]; then
        git clone -q https://github.com/LiteLDev/preloader-android "$WORK/preloader-android"
    fi
    git -C "$WORK/preloader-android" fetch -q origin "$PRELOADER_COMMIT"
    git -C "$WORK/preloader-android" checkout -q "$PRELOADER_COMMIT"
    cmake -S "$WORK/preloader-android" -B "$WORK/preloader-build" -G Ninja \
        -DCMAKE_TOOLCHAIN_FILE="$TOOLCHAIN" -DANDROID_ABI=arm64-v8a -DANDROID_PLATFORM=android-26 \
        -DANDROID_STL=c++_shared -DCMAKE_BUILD_TYPE=Release
    cmake --build "$WORK/preloader-build"
    PRELOADER_LIBRARY="$WORK/preloader-build/libpreloader.so"
fi
: "${PRELOADER_LIBRARY:?set PRELOADER_LIBRARY or BUILD_PRELOADER=1}"

echo "== arm64-v8a build"
cmake -S . -B "$WORK/android-arm64" -G Ninja -DCMAKE_TOOLCHAIN_FILE="$TOOLCHAIN" \
    -DANDROID_ABI=arm64-v8a -DANDROID_PLATFORM=android-26 -DANDROID_STL=c++_shared \
    -DCMAKE_BUILD_TYPE=Release -DPRELOADER_LIBRARY="$PRELOADER_LIBRARY"
cmake --build "$WORK/android-arm64"
LIB="$WORK/android-arm64/libLeviCreativeTabs.so"

echo "== ELF gates"
RUNTIME="$WORK/runtime"
rm -rf "$RUNTIME" && mkdir -p "$RUNTIME"
cp "$PRELOADER_LIBRARY" "$RUNTIME/libpreloader.so"
cp "$SYSROOT_LIB/libc++_shared.so" "$RUNTIME/libc++_shared.so"
python3 tools/check_elf.py --runtime-dir "$RUNTIME" --sysroot "$SYSROOT_LIB/26" "$LIB"
python3 tools/check_elf.py --exports lct_example_register,lct_example_unregister \
    --runtime-dir "$RUNTIME" --sysroot "$SYSROOT_LIB/26" "$WORK/android-arm64/liblct_example_provider.so"

echo "== package"
python3 tools/package.py --lib "$LIB" --out "$OUT_DIR"
