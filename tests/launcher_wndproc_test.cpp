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

    const HINSTANCE hInst = GetModuleHandleW(nullptr);
    constexpr auto kTestClass = L"ResoluteMainWndProcAuditTest";

    WNDCLASSEXW wc{};
    wc.cbSize        = sizeof(wc);
    wc.lpfnWndProc   = WndProc;
    wc.hInstance     = hInst;
    wc.lpszClassName = kTestClass;
    RegisterClassExW(&wc);

    AppState app{};
    HWND hwnd = CreateWindowExW(
        0, kTestClass, L"Resolute Audit",
        WS_OVERLAPPEDWINDOW | WS_CLIPCHILDREN,
        0, 0, 1100, 720,
        nullptr, nullptr, hInst, &app);
    REQUIRE(hwnd != nullptr);
    EnableWindow(hwnd, FALSE);

    // Out-of-range category index from the real sidebar HWND must not index kCategories[99].
    LRESULT r1 = SendMessageW(hwnd, WM_COMMAND,
        MAKEWPARAM(IDC_SIDEBAR, 99),
        reinterpret_cast<LPARAM>(app.sidebar.Handle()));
    REQUIRE(r1 == 0);

    // Out-of-range boundary (kCategoryCount) must be rejected.
    LRESULT r2 = SendMessageW(hwnd, WM_COMMAND,
        MAKEWPARAM(IDC_SIDEBAR, rui::kCategoryCount),
        reinterpret_cast<LPARAM>(app.sidebar.Handle()));
    REQUIRE(r2 == 0);

    // Wrong sender HWND with valid index 0 must be rejected.
    LRESULT r3 = SendMessageW(hwnd, WM_COMMAND,
        MAKEWPARAM(IDC_SIDEBAR, 0),
        reinterpret_cast<LPARAM>(hwnd));
    REQUIRE(r3 == 0);

    // Valid sidebar notification succeeds cleanly.
    LRESULT r4 = SendMessageW(hwnd, WM_COMMAND,
        MAKEWPARAM(IDC_SIDEBAR, 0),
        reinterpret_cast<LPARAM>(app.sidebar.Handle()));
    REQUIRE(r4 == 0);

    DestroyWindow(hwnd);
    // Drain WM_QUIT posted by WndProc's WM_DESTROY so later cases are unaffected.
    MSG qm{};
    PeekMessageW(&qm, nullptr, WM_QUIT, WM_QUIT, PM_REMOVE);
    rui::AnimationManager::Instance().CancelAll();
}
