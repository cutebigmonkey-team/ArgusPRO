cmake_minimum_required(VERSION 3.21)
project(ArgusProFrontend CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

if(NOT EMSCRIPTEN)
    message(FATAL_ERROR
        "The ArgusPRO frontend must be configured with the Emscripten toolchain.\n"
        "Use the 'wasm' CMake preset (see CMakePresets.json), which points at "
        "tools/emsdk/upstream/emscripten/cmake/Modules/Platform/Emscripten.cmake.")
endif()

file(GLOB_RECURSE ARGUS_SOURCES CONFIGURE_DEPENDS src/*.cpp)

add_executable(argus_frontend ${ARGUS_SOURCES})

option(ARGUS_PAGES_PREVIEW "Build the read-only GitHub Pages demonstration" OFF)
option(ARGUS_ARCHIVE_SHELL "Build the shell for the authenticated archive API" OFF)
option(ARGUS_CLOUD_APP "Build the full interface backed by private Google Drive" OFF)
if(ARGUS_CLOUD_APP)
    if(ARGUS_PAGES_PREVIEW OR ARGUS_ARCHIVE_SHELL)
        message(FATAL_ERROR "Cloud app must not include preview or archive-only mode")
    endif()
    target_compile_definitions(argus_frontend PRIVATE ARGUS_CLOUD_APP=1)
endif()
if(ARGUS_PAGES_PREVIEW AND ARGUS_ARCHIVE_SHELL)
    message(FATAL_ERROR "Preview fixtures and private archive shell must be separate builds")
endif()
if(ARGUS_ARCHIVE_SHELL)
    target_compile_definitions(argus_frontend PRIVATE ARGUS_ARCHIVE_SHELL=1)
endif()
if(ARGUS_PAGES_PREVIEW)
    target_compile_definitions(argus_frontend PRIVATE ARGUS_PAGES_PREVIEW=1)
endif()

target_include_directories(argus_frontend PRIVATE
    src
    src/third_party
)

# -O3 comes from CMAKE_BUILD_TYPE=Release (both presets set this; CMake's generic
# Clang-family defaults apply to emcc). LTO and emmalloc are opt-in and applied
# explicitly here on both the compile and link steps (LTO needs -flto at both).
# Both CMake presets are Release-only (no Debug preset exists), so this is
# unconditional rather than gated on CMAKE_BUILD_TYPE.
target_compile_options(argus_frontend PRIVATE -flto)

set(ARGUS_LINK_FLAGS
    "--bind"
    "-sMODULARIZE=1"
    "-sEXPORT_NAME=ArgusModule"
    "-sENVIRONMENT=web"
    "-sALLOW_MEMORY_GROWTH=1"
    "-sFETCH=1"
    "-sEXPORTED_RUNTIME_METHODS=[\"ccall\",\"cwrap\"]"
    "-sNO_EXIT_RUNTIME=1"
    "-sMALLOC=emmalloc"
    "-sFILESYSTEM=0"
    "-sDYNAMIC_EXECUTION=0"
    "-flto"
)
list(JOIN ARGUS_LINK_FLAGS " " ARGUS_LINK_FLAGS_STR)
set_target_properties(argus_frontend PROPERTIES LINK_FLAGS "${ARGUS_LINK_FLAGS_STR}")

set(ARGUS_WEB_OUT "${CMAKE_CURRENT_SOURCE_DIR}/web")
set_target_properties(argus_frontend PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${ARGUS_WEB_OUT}"
    OUTPUT_NAME "app"
    SUFFIX ".js"
)
