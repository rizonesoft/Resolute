// Launcher icon manifest audit. D00 T01 §3 (shared scanner from sdk/tests/icon_manifest_audit.h).
//
// Audits Resolute's own launcher sources (src/) in both directions:
//   1. Every positive icon row in tests/icon_manifest.txt resolves to SVG and bitmap
//      in LucideIcons and is quoted by its declared referrer file.
//   2. Every narrow single-token literal in src/ is listed in tests/icon_manifest.txt
//      either as an icon referrer or as a declared `!` non-icon literal.

#include <catch2/catch_test_macros.hpp>

#include "icon_manifest_audit.h"

#include <filesystem>
#include <vector>

TEST_CASE("Every launcher icon reference resolves and every launcher literal is in the manifest",
          "[launcher][icons]") {
    const auto entries = iconaudit::ReadManifest(RESOLUTE_ICON_MANIFEST);
    CAPTURE(RESOLUTE_ICON_MANIFEST);
    REQUIRE_FALSE(entries.empty());

    // Direction 1: any positive launcher icon row must resolve to SVG + bitmap and match its referrer.
    iconaudit::CheckDeclaredIconsResolve(RESOLUTE_SOURCE_ROOT, entries);

    // Direction 2: every narrow single-token literal in src/ must be listed in tests/icon_manifest.txt.
    const std::filesystem::path              root = RESOLUTE_SOURCE_ROOT;
    const std::vector<std::filesystem::path> dirs = {root / "src"};
    const int scanned = iconaudit::CheckSourceLiteralsListed(root, entries, dirs);
    CHECK(scanned >= 6);
}
