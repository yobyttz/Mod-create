cmake_minimum_required(VERSION 3.22)

# Single version source: the packaged native manifest.
file(READ "${CMAKE_CURRENT_SOURCE_DIR}/LeviCreativeTabs/manifest.json" LCT_MANIFEST)
string(JSON LCT_VERSION GET "${LCT_MANIFEST}" version)
string(JSON LCT_ENTRY GET "${LCT_MANIFEST}" entry)
project(LeviCreativeTabs VERSION ${LCT_VERSION} LANGUAGES C CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)
set(CMAKE_POSITION_INDEPENDENT_CODE ON)

# Reproducible output: no build-machine paths reach the object files (and thereby the
# GNU build-id, which the linker computes before the release library is stripped).
add_compile_options(
    -ffile-prefix-map=${CMAKE_CURRENT_SOURCE_DIR}=.
    -ffile-prefix-map=${CMAKE_CURRENT_BINARY_DIR}=build)
if(ANDROID AND DEFINED ANDROID_NDK)
    add_compile_options(-ffile-prefix-map=${ANDROID_NDK}=ndk)
endif()

configure_file(src/Version.hpp.in ${CMAKE_CURRENT_BINARY_DIR}/generated/Version.hpp @ONLY)

set(LCT_CORE_SOURCES
    src/core/TabModel.cpp
    src/core/Validation.cpp
    src/core/Registry.cpp
    src/config/Config.cpp
    src/ui/JsonUiComposer.cpp
    src/api/Api.cpp
    src/engine/Sessions.cpp
    src/core/ItemCatalog.cpp)

set(LCT_WARNINGS -Wall -Wextra -Wpedantic -Wshadow -Wno-gnu-zero-variadic-macro-arguments)

add_library(lct_core STATIC ${LCT_CORE_SOURCES})
target_include_directories(lct_core PUBLIC
    ${CMAKE_CURRENT_SOURCE_DIR}/include
    ${CMAKE_CURRENT_SOURCE_DIR}/src
    ${CMAKE_CURRENT_SOURCE_DIR}/third_party)
target_compile_options(lct_core PRIVATE ${LCT_WARNINGS} -Werror -fvisibility=hidden -fvisibility-inlines-hidden)

if(ANDROID)
    if(NOT CMAKE_ANDROID_ARCH_ABI STREQUAL "arm64-v8a")
        message(FATAL_ERROR "LeviCreativeTabs targets arm64-v8a only")
    endif()
    set(PRELOADER_LIBRARY "" CACHE FILEPATH "libpreloader.so matching LeviLaunchroid 1.7.0")
    if(NOT EXISTS "${PRELOADER_LIBRARY}")
        message(FATAL_ERROR "Set -DPRELOADER_LIBRARY=<path to libpreloader.so> (LeviLaunchroid 1.7.0 runtime or a build of preloader-android)")
    endif()
    add_library(preloader SHARED IMPORTED)
    set_target_properties(preloader PROPERTIES IMPORTED_LOCATION "${PRELOADER_LIBRARY}"
        IMPORTED_NO_SONAME FALSE)

    add_library(LeviCreativeTabs SHARED
        src/Main.cpp
        src/engine/GameProfile.cpp
        src/engine/EngineBridge.cpp)
    target_include_directories(LeviCreativeTabs PRIVATE
        ${CMAKE_CURRENT_BINARY_DIR}/generated
        ${CMAKE_CURRENT_SOURCE_DIR}/third_party/preloader/include
        ${CMAKE_CURRENT_SOURCE_DIR}/third_party/fmt/include)
    target_compile_definitions(LeviCreativeTabs PRIVATE FMT_HEADER_ONLY=1)
    target_compile_definitions(lct_core PRIVATE FMT_HEADER_ONLY=1)
    target_compile_options(LeviCreativeTabs PRIVATE ${LCT_WARNINGS} -Werror -fvisibility=hidden -fvisibility-inlines-hidden)
    target_link_libraries(LeviCreativeTabs PRIVATE lct_core preloader log dl)
    target_link_options(LeviCreativeTabs PRIVATE
        -Wl,--build-id=sha1
        -Wl,-z,max-page-size=16384
        -Wl,-z,noexecstack
        -Wl,-z,relro -Wl,-z,now
        -Wl,--gc-sections
        -Wl,--no-undefined)
    set_target_properties(LeviCreativeTabs PROPERTIES OUTPUT_NAME LeviCreativeTabs)
    if(NOT LCT_ENTRY STREQUAL "libLeviCreativeTabs.so")
        message(FATAL_ERROR "manifest entry ${LCT_ENTRY} does not match the built library name")
    endif()
    add_custom_command(TARGET LeviCreativeTabs POST_BUILD
        COMMAND ${CMAKE_STRIP} --strip-unneeded $<TARGET_FILE:LeviCreativeTabs>
        COMMENT "Stripping release library (dynamic symbols preserved)")

    # ABI consumer check: an independent provider library built only from the public header.
    add_library(lct_example_provider SHARED examples/provider/ExampleProvider.c)
    target_include_directories(lct_example_provider PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/include)
    target_compile_options(lct_example_provider PRIVATE -Wall -Wextra -Werror -std=c11)
    target_link_libraries(lct_example_provider PRIVATE dl)
else()
    enable_testing()
    add_executable(lct_tests
        tests/TestMain.cpp
        tests/RegistryTests.cpp
        tests/MatcherTests.cpp
        tests/ComposerTests.cpp
        tests/ConfigTests.cpp
        tests/ApiTests.cpp
        tests/SessionTests.cpp
        tests/AssetPathTests.cpp
        tests/ItemCatalogTests.cpp)
    target_link_libraries(lct_tests PRIVATE lct_core dl)
    target_include_directories(lct_tests PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/tests)
    target_compile_options(lct_tests PRIVATE ${LCT_WARNINGS} -fsanitize=address,undefined -fno-omit-frame-pointer)
    target_compile_options(lct_core PRIVATE -fsanitize=address,undefined -fno-omit-frame-pointer)
    target_link_options(lct_tests PRIVATE -fsanitize=address,undefined)
    set(LCT_VANILLA_UI_DIR "" CACHE PATH "Directory containing vanilla ui/inventory_screen*.json for composer tests")
    target_compile_definitions(lct_tests PRIVATE LCT_VANILLA_UI_DIR="${LCT_VANILLA_UI_DIR}"
        LCT_SOURCE_DIR="${CMAKE_CURRENT_SOURCE_DIR}")
    add_test(NAME lct_tests COMMAND lct_tests)
    add_executable(lct_sigcheck tests/SignatureCheck.cpp)
    target_include_directories(lct_sigcheck PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/src)
    target_compile_options(lct_sigcheck PRIVATE -O2)
    set(LCT_GAME_LIBRARY "" CACHE FILEPATH "libminecraftpe.so 1.26.66.1 used to re-verify signatures")
    if(LCT_GAME_LIBRARY)
        add_test(NAME lct_sigcheck COMMAND lct_sigcheck ${LCT_GAME_LIBRARY})
    endif()
endif()
