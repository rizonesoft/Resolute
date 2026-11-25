#pragma once

#include <windows.h>

namespace resolute_launcher {

// Validates a WM_COMMAND notification from the sidebar before indexing kCategories.
// Returns the validated category index, or -1 if sender does not match or index is out of range.
inline int ResolveSidebarCategory(HWND sender, HWND expectedSidebar, int catIdx, int categoryCount) noexcept {
    if (!expectedSidebar || sender != expectedSidebar) return -1;
    if (catIdx < 0 || catIdx >= categoryCount) return -1;
    return catIdx;
}

}  // namespace resolute_launcher
