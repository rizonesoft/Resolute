// Production WndProc regression test for Resolute C++ safety audit finding #1
// (Conclave-SDK D00 T03 §15): delivers invalid WM_COMMAND notifications directly
// through src/main.cpp's WndProc on a hidden launcher window.

#define RESOLUTE_LAUNCHER_NO_MAIN
#include "../src/main.cpp"

#include "ui_host.h"

#include <catch2/catch_test_macros.hpp>

TEST_CASE("Launcher WndProc ignores out-of-range and wrong-sender IDC_SIDEBAR WM_COMMAND",
          "[sdk-safety-audit][launcher]") {
    REQUIRE(uitest::EnsureUi());

    HINSTANCE hInst = GetModuleHandleW(nullptr);
    constexpr auto kTestClass = L"ResoluteMainWndProcAuditTest";

    WNDCLASSEXW wc{};
    wc.cbSize        = sizeof(wc);
    wc.lpfnWndProc   = WndProc;
    wc.hInstance     = hInst;
    wc.lpszClassName = kTestClass;
    RegisterClassExW(&wc);

    AppState app{};
    struct ScopedLauncherWindow {
        HWND hwnd = nullptr;
        ~ScopedLauncherWindow() {
            if (hwnd && IsWindow(hwnd)) DestroyWindow(hwnd);
            g_allItems.clear();
            g_filteredItems.clear();
            MSG qm{};
            PeekMessageW(&qm, nullptr, WM_QUIT, WM_QUIT, PM_REMOVE);
            rui::AnimationManager::Instance().CancelAll();
        }
        ScopedLauncherWindow(const ScopedLauncherWindow&) = delete;
        ScopedLauncherWindow& operator=(const ScopedLauncherWindow&) = delete;
        explicit ScopedLauncherWindow(HWND h) : hwnd(h) {}
    } scoped(CreateWindowExW(
        0, kTestClass, L"Resolute Audit",
        WS_OVERLAPPEDWINDOW | WS_CLIPCHILDREN,
        0, 0, 1100, 720,
        nullptr, nullptr, hInst, &app));
    HWND hwnd = scoped.hwnd;
    REQUIRE(hwnd != nullptr);
    EnableWindow(hwnd, FALSE);

    // Seed two distinguishable categories so accepted vs rejected commands are observable.
    g_allItems.clear();
    {
        rui::ListItem a;
        a.cells = {L"ItemA", L"1.0", L"1 KB", rui::kCategories[1].label, L"A"};
        a.category = rui::kCategories[1].label;
        g_allItems.push_back(std::move(a));

        rui::ListItem b;
        b.cells = {L"ItemB", L"1.0", L"1 KB", rui::kCategories[2].label, L"B"};
        b.category = rui::kCategories[2].label;
        g_allItems.push_back(std::move(b));
    }
    FilterByCategory(rui::kCategories[0].label);
    REQUIRE(g_filteredItems.size() == 2);

    // Out-of-range category index from the real sidebar HWND must not index kCategories[99].
    LRESULT r1 = SendMessageW(hwnd, WM_COMMAND,
        MAKEWPARAM(IDC_SIDEBAR, 99),
        reinterpret_cast<LPARAM>(app.sidebar.Handle()));
    REQUIRE(r1 == 0);
    REQUIRE(g_filteredItems.size() == 2);

    // Out-of-range boundary (kCategoryCount) must be rejected without mutating state.
    LRESULT r2 = SendMessageW(hwnd, WM_COMMAND,
        MAKEWPARAM(IDC_SIDEBAR, rui::kCategoryCount),
        reinterpret_cast<LPARAM>(app.sidebar.Handle()));
    REQUIRE(r2 == 0);
    REQUIRE(g_filteredItems.size() == 2);

    // Wrong sender HWND with valid index 1 must be rejected and preserve g_filteredItems.
    LRESULT r3 = SendMessageW(hwnd, WM_COMMAND,
        MAKEWPARAM(IDC_SIDEBAR, 1),
        reinterpret_cast<LPARAM>(hwnd));
    REQUIRE(r3 == 0);
    REQUIRE(g_filteredItems.size() == 2);

    // Valid sidebar notification with index 1 must be accepted and narrow g_filteredItems to 1.
    LRESULT r4 = SendMessageW(hwnd, WM_COMMAND,
        MAKEWPARAM(IDC_SIDEBAR, 1),
        reinterpret_cast<LPARAM>(app.sidebar.Handle()));
    REQUIRE(r4 == 0);
    REQUIRE(g_filteredItems.size() == 1);
    REQUIRE(g_filteredItems[0]->category == rui::kCategories[1].label);

    DestroyWindow(hwnd);
    scoped.hwnd = nullptr;
    REQUIRE(g_app == nullptr);
    REQUIRE(g_mainHwnd == nullptr);
}

TEST_CASE("Launcher ResolveSidebarCommandLabel rejects wrong sender and out-of-range indices",
          "[sdk-safety-audit][launcher]") {
    HWND expected = reinterpret_cast<HWND>(static_cast<uintptr_t>(0x1234));
    HWND other    = reinterpret_cast<HWND>(static_cast<uintptr_t>(0x5678));

    REQUIRE(resolute_launcher::ResolveSidebarCommandLabel(expected, expected, MAKEWPARAM(100, 0)) ==
            rui::kCategories[0].label);
    REQUIRE(resolute_launcher::ResolveSidebarCommandLabel(
                expected, expected, MAKEWPARAM(100, rui::kCategoryCount - 1)) ==
            rui::kCategories[rui::kCategoryCount - 1].label);
    REQUIRE(resolute_launcher::ResolveSidebarCommandLabel(expected, expected, MAKEWPARAM(100, rui::kCategoryCount)) ==
            nullptr);
    REQUIRE(resolute_launcher::ResolveSidebarCommandLabel(expected, expected, MAKEWPARAM(100, 999)) == nullptr);
    REQUIRE(resolute_launcher::ResolveSidebarCommandLabel(other, expected, MAKEWPARAM(100, 0)) == nullptr);
    REQUIRE(resolute_launcher::ResolveSidebarCommandLabel(nullptr, expected, MAKEWPARAM(100, 0)) == nullptr);
    REQUIRE(resolute_launcher::ResolveSidebarCommandLabel(expected, nullptr, MAKEWPARAM(100, 0)) == nullptr);
}
