# The Resolute launcher Catch2 suite. D00 T02 §1, split by Resolute-SDK D00 T01 §3.
#
# The UI library suite, disposable fixtures, parity instrument, and shared
# focus-guard harness now live in Resolute-SDK (sdk/tests/). This CMakeLists
# builds Resolute's own launcher and deferred-move cases against that shared
# harness without copying it.

include(FetchContent)

FetchContent_Declare(
    Catch2
    GIT_REPOSITORY https://github.com/catchorg/Catch2.git
    GIT_TAG        317ac1ed4c0bb6e6b91eafc817e05c488feffcb3  # v3.16.0
    GIT_SHALLOW    FALSE
)
FetchContent_MakeAvailable(Catch2)

set(RESOLUTE_SDK_TESTS_DIR "${CMAKE_SOURCE_DIR}/sdk/tests")
if(NOT EXISTS "${RESOLUTE_SDK_TESTS_DIR}/main.cpp")
    message(FATAL_ERROR "sdk/tests/ harness is missing. Run: pwsh scripts/bootstrap.ps1")
endif()

file(GLOB RESOLUTE_TEST_SOURCES CONFIGURE_DEPENDS "*_test.cpp")

add_executable(resolute_tests
    ${RESOLUTE_TEST_SOURCES}
    # Shared focus guard, headful fence, and Catch2 entry point from Resolute-SDK.
    "${RESOLUTE_SDK_TESTS_DIR}/focus_guard.cpp"
    "${RESOLUTE_SDK_TESTS_DIR}/fence.cpp"
    "${RESOLUTE_SDK_TESTS_DIR}/main.cpp"
)

target_compile_definitions(resolute_tests PRIVATE
    RESOLUTE_CONTRACT_PATH="${CMAKE_SOURCE_DIR}/docs/captures/house-style/contract.md"
    RESOLUTE_ICON_MANIFEST="${CMAKE_CURRENT_SOURCE_DIR}/icon_manifest.txt"
    RESOLUTE_SOURCE_ROOT="${CMAKE_SOURCE_DIR}"
    RESOLUTE_CENSUS_DIR="${CMAKE_BINARY_DIR}/focus-census"
    RESOLUTE_CAPTURE_DIR="${CMAKE_BINARY_DIR}/captures"
    RESOLUTE_LAUNCHER="$<TARGET_FILE:Resolute>"
    RESOLUTE_REFDATA_FIXTURE_DIR="${CMAKE_SOURCE_DIR}/data/refdata/fixtures"
)
target_include_directories(resolute_tests PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}
    "${RESOLUTE_SDK_TESTS_DIR}"
)

resolute_set_warnings(resolute_tests)

target_link_libraries(resolute_tests PRIVATE
    Catch2::Catch2
    ResoluteUI_static
    Lucide_static
    windowscodecs
    ole32
    shcore
    cabinet
)
add_dependencies(resolute_tests Resolute)

resolute_embed_refdata(resolute_tests
    SOURCE_DIR "${CMAKE_SOURCE_DIR}/data/refdata/fixtures"
    probe bulk)

# Shared focus-guard in-context hook DLL built from Resolute-SDK beside resolute_tests.exe.
add_library(resolute_focus_hook SHARED "${RESOLUTE_SDK_TESTS_DIR}/focus_hook/focus_hook.cpp")
target_include_directories(resolute_focus_hook PRIVATE "${RESOLUTE_SDK_TESTS_DIR}")
target_compile_definitions(resolute_focus_hook PRIVATE UNICODE _UNICODE WIN32_LEAN_AND_MEAN)
target_link_libraries(resolute_focus_hook PRIVATE shcore user32)
target_link_options(resolute_focus_hook PRIVATE -static)
set_target_properties(resolute_focus_hook PROPERTIES PREFIX "")
resolute_set_warnings(resolute_focus_hook)
add_dependencies(resolute_tests resolute_focus_hook)

target_link_options(resolute_tests PRIVATE -municode)

list(APPEND CMAKE_MODULE_PATH ${catch2_SOURCE_DIR}/extras)
include(Catch)
catch_discover_tests(resolute_tests ADD_TAGS_AS_LABELS PROPERTIES SKIP_RETURN_CODE 4)
