// Fenced headful launcher capture and visual-pair cases. D00 T02 §10, D00 T01 §3.
//
// The UI library and adopted-flasher headful cases moved to Resolute-SDK/tests/ui_headful_test.cpp;
// this file retains only the five launcher capture and pair cases and reuses the shared
// headful job-object and stand-down helpers from sdk/tests/headful_helpers.h.

#include <catch2/catch_test_macros.hpp>

#include <resolute/controls/toolbar.h>

#include "fence.h"
#include "focus_guard.h"
#include "headful_helpers.h"
#include "ui_host.h"
#include "visual_pair_util.h"

#include <algorithm>
#include <cstdio>
#include <filesystem>
#include <fstream>
#include <map>
#include <string>
#include <vector>

namespace {

// The launcher's main window in process `pid`, never another instance the
// operator may have open.
HWND MainWindowOf(DWORD pid) {
    static DWORD wanted = 0;
    static HWND  found  = nullptr;
    wanted = pid;
    found  = nullptr;
    EnumWindows(
        [](HWND hwnd, LPARAM) -> BOOL {
            DWORD owner = 0;
            GetWindowThreadProcessId(hwnd, &owner);
            wchar_t cls[32] = {};
            GetClassNameW(hwnd, cls, 32);
            if (owner != wanted || std::wstring(cls) != L"ResoluteMain") return TRUE;
            found = hwnd;
            return FALSE;
        },
        0);
    return found;
}

// The launcher a case started: closed when the case ends, however it ends,
// so a failed assertion never leaves a window on the operator's desktop.
struct Launched {
    PROCESS_INFORMATION pi{};
    ~Launched() {
        if (!pi.hProcess) return;
        if (WaitForSingleObject(pi.hProcess, 0) == WAIT_TIMEOUT) {
            if (HWND w = MainWindowOf(pi.dwProcessId)) PostMessageW(w, WM_CLOSE, 0, 0);
            if (WaitForSingleObject(pi.hProcess, 5000) == WAIT_TIMEOUT) TerminateProcess(pi.hProcess, 1);
            WaitForSingleObject(pi.hProcess, 5000);
        }
        CloseHandle(pi.hThread);
        CloseHandle(pi.hProcess);
    }
    Launched()                           = default;
    Launched(const Launched&)            = delete;
    Launched& operator=(const Launched&) = delete;
};

// Brings `hwnd` to the foreground from a background process: a thread whose
// input is attached to the current foreground thread may pass it on.
bool TakeForeground(HWND hwnd) {
    HWND        current = GetForegroundWindow();
    const DWORD theirs  = current ? GetWindowThreadProcessId(current, nullptr) : 0;
    const DWORD mine    = GetCurrentThreadId();
    const bool  attach  = theirs && theirs != mine && AttachThreadInput(mine, theirs, TRUE);
    SetForegroundWindow(hwnd);
    BringWindowToTop(hwnd);
    if (attach) AttachThreadInput(mine, theirs, FALSE);
    return GetForegroundWindow() == hwnd;
}

// Starts the launcher, puts it on the monitor at `dpi` in the appearance
// asked for, and captures it with scripts/capture-window.ps1 into the
// appearance-by-DPI matrix (D00 T02 §9's convention, first instance).
std::filesystem::path CaptureLauncher(const char* mode, UINT dpi, const char* stem = nullptr,
                                      std::map<std::string, bool>* clippedByRegion = nullptr) {
    HMONITOR monitor = focusguard::MonitorWithDpi(dpi);
    if (!monitor) {
        const std::string why = "hardware absent: no monitor at " + std::to_string(dpi) + " DPI; re-probed each night";
        std::printf("SKIP \"%s\" %s\n", Catch::getResultCapture().getCurrentTestName().c_str(), why.c_str());
        std::fflush(stdout);
        SKIP(why);
    }
    MONITORINFO mi{};
    mi.cbSize = sizeof(mi);
    GetMonitorInfoW(monitor, &mi);
    STARTUPINFOW si{};
    si.cb      = sizeof(si);
    si.dwFlags = STARTF_USEPOSITION;
    si.dwX     = static_cast<DWORD>(mi.rcWork.left + 40);
    si.dwY     = static_cast<DWORD>(mi.rcWork.top + 40);
    Launched             launched;
    PROCESS_INFORMATION& pi  = launched.pi;
    std::wstring         cmd = L"\"" + std::filesystem::path(RESOLUTE_LAUNCHER).wstring() + L"\"";
    REQUIRE(headful::StartInJob(cmd, si, pi));
    REQUIRE(focusguard::AdoptProcess(pi.dwProcessId));
    ResumeThread(pi.hThread);
    HWND       main     = nullptr;
    const bool appeared = headful::WaitOrStandDown([&] { return (main = MainWindowOf(pi.dwProcessId)) != nullptr; }, 10000);
    RESOLUTE_HEADFUL_CHECK_INPUT();
    REQUIRE(appeared);

    const int presses = std::string(mode) == "dark" ? 1 : 2;
    for (int i = 0; i < presses; ++i) {
        SendMessageW(main, WM_COMMAND, MAKEWPARAM(rui::IDC_TB_THEME, 0), 0);
        headful::WaitOrStandDown([] { return false; }, 600);
        RESOLUTE_HEADFUL_CHECK_INPUT();
    }
    RESOLUTE_HEADFUL_CHECK_INPUT();
    if (clippedByRegion) {
        RECT client{};
        GetClientRect(main, &client);
        struct PaneProbe {
            HWND                         main;
            LONG                         right, bottom;
            std::map<std::string, bool>* out;
        } probe{main, client.right, client.bottom, clippedByRegion};
        EnumChildWindows(
            main,
            [](HWND child, LPARAM lp) -> BOOL {
                auto*       probe  = reinterpret_cast<PaneProbe*>(lp);
                const int   id     = GetDlgCtrlID(child);
                const char* region = id == 100 ? "toolbar" : id == 101 ? "sidebar" : id == 102 ? "tool-list"
                                     : id == 103 ? "status-bar"
                                                 : nullptr;
                if (!region) return TRUE;
                RECT pane{};
                GetWindowRect(child, &pane);
                POINT origin{0, 0};
                ClientToScreen(probe->main, &origin);
                const bool clipped = pane.left < origin.x || pane.top < origin.y ||
                                     pane.right > origin.x + probe->right || pane.bottom > origin.y + probe->bottom;
                (*probe->out)[region] = clipped;
                return TRUE;
            },
            reinterpret_cast<LPARAM>(&probe));
    }
    const bool foreground = TakeForeground(main);
    headful::WaitOrStandDown([] { return false; }, 500);
    RESOLUTE_HEADFUL_CHECK_INPUT();
    INFO("capture-window.ps1 fails closed unless the launcher owns the foreground");
    REQUIRE(foreground);
    REQUIRE(GetForegroundWindow() == main);

    SYSTEMTIME st{};
    GetLocalTime(&st);
    char date[16];
    std::snprintf(date, sizeof(date), "%04u-%02u-%02u", st.wYear, st.wMonth, st.wDay);
    const int pct = static_cast<int>(dpi * 100 / 96);
    const std::filesystem::path out =
        stem ? std::filesystem::path(RESOLUTE_CAPTURE_DIR) / (std::string(stem) + ".png")
             : std::filesystem::path(RESOLUTE_CAPTURE_DIR) /
                   (std::string(date) + "-D00-T02-s10-launcher-" + mode + "-" + std::to_string(pct) + ".png");
    std::error_code made;
    std::filesystem::create_directories(out.parent_path(), made);
    const std::filesystem::path script = std::filesystem::path(RESOLUTE_SOURCE_ROOT) / "scripts" / "capture-window.ps1";
    std::wstring fixtureFiles;
    {
        const std::filesystem::path systemDir = std::filesystem::path(RESOLUTE_LAUNCHER).parent_path() / "System";
        std::error_code             ec;
        std::vector<std::wstring>   names;
        for (const auto& entry : std::filesystem::directory_iterator(systemDir, ec))
            if (entry.path().extension() == ".exe") names.push_back(entry.path().filename().wstring());
        std::sort(names.begin(), names.end());
        for (const auto& name : names) {
            if (!fixtureFiles.empty()) fixtureFiles += L"; ";
            fixtureFiles += name;
        }
        if (fixtureFiles.empty()) fixtureFiles = L"none";
    }
    wchar_t            cwdBuf[MAX_PATH];
    const std::wstring launchContext = std::filesystem::path(RESOLUTE_LAUNCHER).wstring() +
                                       L" (no arguments), working directory " +
                                       (GetCurrentDirectoryW(MAX_PATH, cwdBuf) ? std::wstring(cwdBuf) : L"(unknown)");
    const std::wstring fixture = L"launcher at startup; System/*.exe beside the launcher scanned for RESEXT resources; appearance " +
                                 std::filesystem::path(mode).wstring() + L" set by " + std::to_wstring(presses) +
                                 L" theme-command press(es) from System";
    std::wstring ps = L"pwsh -NoProfile -File \"" + script.wstring() + L"\" -ProcessId " +
                      std::to_wstring(pi.dwProcessId) + L" -Appearance " + std::filesystem::path(mode).wstring() +
                      L" -Out \"" + out.wstring() + L"\" -Describes \"the launcher at startup, " +
                      std::filesystem::path(mode).wstring() + L", " + std::to_wstring(pct) +
                      L" percent (D00 T02 section 10)\" -Fixture \"" + fixture + L"\" -LaunchContext \"" + launchContext +
                      L"\" -FixtureFiles \"" + fixtureFiles + L"\"";
    STARTUPINFOW   psi{};
    psi.cb = sizeof(psi);
    headful::Child capture;
    REQUIRE(headful::StartInJob(ps, psi, capture.pi));
    ResumeThread(capture.pi.hThread);
    const bool finished =
        headful::WaitOrStandDown([&] { return WaitForSingleObject(capture.pi.hProcess, 0) == WAIT_OBJECT_0; }, 60000);
    if (!finished && fence::InputResumed()) {
        TerminateProcess(capture.pi.hProcess, 1);
        WaitForSingleObject(capture.pi.hProcess, 5000);
        std::error_code ec;
        std::filesystem::remove(out, ec);
        std::filesystem::remove(std::filesystem::path(out).replace_extension(".txt"), ec);
    }
    RESOLUTE_HEADFUL_CHECK_INPUT();
    REQUIRE(finished);
    DWORD rc = 1;
    GetExitCodeProcess(capture.pi.hProcess, &rc);
    CHECK(rc == 0);
    CHECK(std::filesystem::exists(out));
    return out;
}

}  // namespace

TEST_CASE("Launcher capture, light at 100 percent", "[ui][headful][place:dpi96]") {
    RESOLUTE_HEADFUL_GATE();
    CaptureLauncher("light", 96);
}

TEST_CASE("Launcher capture, dark at 100 percent", "[ui][headful][place:dpi96]") {
    RESOLUTE_HEADFUL_GATE();
    CaptureLauncher("dark", 96);
}

TEST_CASE("Launcher capture, light at 150 percent", "[ui][headful][place:dpi144]") {
    RESOLUTE_HEADFUL_GATE();
    CaptureLauncher("light", 144);
}

TEST_CASE("Launcher capture, dark at 150 percent", "[ui][headful][place:dpi144]") {
    RESOLUTE_HEADFUL_GATE();
    CaptureLauncher("dark", 144);
}

TEST_CASE("Launcher pair at 150 percent compares against the composed baseline", "[ui][headful][place:dpi144]") {
    RESOLUTE_HEADFUL_GATE();
    std::map<std::string, bool> clippedByRegion;
    const std::filesystem::path out = CaptureLauncher("light", 144, "pair-launcher-light-150", &clippedByRegion);
    INFO("the four panes must be extractable from the running launcher");
    REQUIRE(clippedByRegion.size() == 4);
    std::filesystem::path sidecar = out;
    sidecar.replace_extension(".txt");
    REQUIRE(std::filesystem::exists(sidecar));
    std::ifstream     sin(sidecar);
    const std::string sidecarText((std::istreambuf_iterator<char>(sin)), std::istreambuf_iterator<char>());
    INFO("the pair capture must be measured at 144 DPI on its declared monitor");
    CHECK(sidecarText.find("monitor dpi   : 144") != std::string::npos);
    INFO("the sidecar fixture must state contents, not placeholders");
    CHECK(sidecarText.find("System/*.exe") != std::string::npos);
    CHECK(sidecarText.find("theme-command") != std::string::npos);
    CHECK(sidecarText.find("none stated") == std::string::npos);
    CHECK(sidecarText.find("fixture") != std::string::npos);
    {
        const std::filesystem::path systemDir = std::filesystem::path(RESOLUTE_LAUNCHER).parent_path() / "System";
        std::wstring                expectedFiles;
        std::error_code             ec;
        std::vector<std::wstring>   names;
        for (const auto& entry : std::filesystem::directory_iterator(systemDir, ec))
            if (entry.path().extension() == ".exe") names.push_back(entry.path().filename().wstring());
        std::sort(names.begin(), names.end());
        for (const auto& name : names) {
            if (!expectedFiles.empty()) expectedFiles += L"; ";
            expectedFiles += name;
        }
        if (expectedFiles.empty()) expectedFiles = L"none";
        const std::string expectedUtf8(expectedFiles.begin(), expectedFiles.end());
        INFO("fixture inventory in the sidecar must match the enumerated System/*.exe set");
        CHECK(sidecarText.find("fixture files : " + expectedUtf8) != std::string::npos);
        CHECK(sidecarText.find("launch context: " + std::filesystem::path(RESOLUTE_LAUNCHER).string() +
                               " (no arguments), working directory ") != std::string::npos);
    }
    CHECK(sidecarText.find("launch args") != std::string::npos);
    CHECK(sidecarText.find("locale") != std::string::npos);
    CHECK(sidecarText.find("exe sha256") != std::string::npos);
    CHECK(sidecarText.find("source revision") != std::string::npos);

    const visualpair::Spec spec = visualpair::LoadSpec();
    REQUIRE(spec.errors.empty());
    visualpair::Image baseline;
    REQUIRE(visualpair::LoadPng(visualpair::Baseline150(), baseline));
    const auto baselineObserved = visualpair::MeasureAll(baseline, spec.regions);
    REQUIRE(visualpair::ComparePair(spec.regions, baseline, baseline, baselineObserved, baselineObserved,
                                    spec.equivalents)
                .empty());

    visualpair::Image fresh;
    REQUIRE(visualpair::LoadPng(out, fresh));
    auto freshObserved = visualpair::MeasureAll(fresh, spec.regions);
    for (auto& o : freshObserved) {
        auto it = clippedByRegion.find(o.name);
        if (it != clippedByRegion.end() && it->second) o.clipped = true;
    }
    const auto failures =
        visualpair::ComparePair(spec.regions, baseline, fresh, baselineObserved, freshObserved, spec.equivalents);
    std::printf("visual pair: %zu regions, %zu divergence(s)\n", spec.regions.size(), failures.size());
    for (const auto& f : failures) std::printf("visual pair divergence: %s\n", f.c_str());
    std::fflush(stdout);
    CHECK(failures.empty());
}
