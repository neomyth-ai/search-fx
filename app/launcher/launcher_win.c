/*
 * Search FX native Windows 10/11 launcher (Search FX.exe).
 *
 * Built as a zero-console Win32 GUI executable (-mwindows) so launching Search FX
 * or spawning background EcoQoS workers ("Search FX.exe" --sfx-run build_index ...)
 * never flashes a black cmd.exe window. When invoked interactively from an existing
 * terminal with CLI arguments (--selftest, --sfx-run, -c, -m, script.py) and unredirected
 * stdio, it attaches cleanly to the parent console so CLI and MCP output work too.
 *
 * Cross-compile from macOS or Linux with Zig:
 *   python3 -m ziglang cc -O2 -target x86_64-windows-gnu -municode -Wl,--subsystem,windows \
 *     app/launcher/launcher_win.c searchfx.res -o "Search FX.exe"
 */
#ifndef UNICODE
#define UNICODE
#endif
#ifndef _UNICODE
#define _UNICODE
#endif
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <shellapi.h>
#include <stdio.h>
#include <stdlib.h>
#include <wchar.h>

typedef int (*py_main_w_fn)(int, wchar_t **);

static void attach_parent_console_if_needed(int argc) {
    if (argc <= 1) return;
    HANDLE hOut = GetStdHandle(STD_OUTPUT_HANDLE);
    /* If stdout is already redirected to a pipe or file (--selftest > out.json or MCP STDIO), keep it untouched! */
    if (hOut != NULL && hOut != INVALID_HANDLE_VALUE) {
        DWORD ftype = GetFileType(hOut);
        if (ftype == FILE_TYPE_PIPE || ftype == FILE_TYPE_DISK) {
            return;
        }
    }
    if (AttachConsole(ATTACH_PARENT_PROCESS)) {
        FILE *fp = NULL;
        _wfreopen_s(&fp, L"CONOUT$", L"w", stdout);
        _wfreopen_s(&fp, L"CONOUT$", L"w", stderr);
        _wfreopen_s(&fp, L"CONIN$", L"r", stdin);
    }
}

static void fail_box(const wchar_t *what, const wchar_t *detail, int cli_mode) {
    wchar_t msg[2048];
    _snwprintf(msg, 2047, L"%ls%ls%ls\n\nPlease re-extract the Search FX Windows download folder so Resources\\ sits beside Search FX.exe.",
               what, detail ? L"\n" : L"", detail ? detail : L"");
    msg[2047] = 0;
    fwprintf(stderr, L"Search FX could not start: %ls %ls\n", what, detail ? detail : L"");
    fflush(stderr);
    if (!cli_mode) {
        MessageBoxW(NULL, msg, L"Search FX could not start", MB_OK | MB_ICONERROR);
    }
    ExitProcess(70);
}

static int is_python_arg(const wchar_t *a) {
    static const wchar_t *flags[] = {L"-c", L"-m", L"-I", L"-s", L"-S", L"-u", L"-B", L"-E", L"-X", L"-W", L"-O", L"-OO", 0};
    if (!a) return 0;
    size_t n = wcslen(a);
    if (n > 3 && _wcsicmp(a + n - 3, L".py") == 0) return 1;
    for (int i = 0; flags[i]; i++) {
        if (wcscmp(a, flags[i]) == 0) return 1;
    }
    return 0;
}

static int file_exists_w(const wchar_t *p) {
    DWORD attr = GetFileAttributesW(p);
    return (attr != INVALID_FILE_ATTRIBUTES && !(attr & FILE_ATTRIBUTE_DIRECTORY));
}

int WINAPI wWinMain(HINSTANCE hInst, HINSTANCE hPrev, PWSTR lpCmdLine, int nShowCmd) {
    (void)hInst; (void)hPrev; (void)lpCmdLine; (void)nShowCmd;

    int argc = 0;
    wchar_t **argv = CommandLineToArgvW(GetCommandLineW(), &argc);
    if (!argv || argc < 1) {
        MessageBoxW(NULL, L"Could not parse command line.", L"Search FX", MB_OK | MB_ICONERROR);
        return 70;
    }

    int cli_mode = (argc > 1);
    attach_parent_console_if_needed(argc);

    /* Enable crisp Per-Monitor V2 HiDPI awareness dynamically on Windows 10 1703+ / Windows 11 */
    HMODULE hUser32 = GetModuleHandleW(L"user32.dll");
    if (hUser32) {
        typedef BOOL (WINAPI *set_dpi_ctx_fn)(HANDLE);
        set_dpi_ctx_fn set_dpi = (set_dpi_ctx_fn)(void *)GetProcAddress(hUser32, "SetProcessDpiAwarenessContext");
        if (set_dpi) {
            set_dpi((HANDLE)(LONG_PTR)-4); /* DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 */
        }
    }

    wchar_t exePath[4096];
    DWORD len = GetModuleFileNameW(NULL, exePath, 4095);
    if (len == 0 || len >= 4095) {
        fail_box(L"The installation path is too long.", NULL, cli_mode);
    }
    exePath[len] = 0;

    wchar_t baseDir[4096];
    wcsncpy(baseDir, exePath, 4095);
    baseDir[4095] = 0;
    wchar_t *slash = wcsrchr(baseDir, L'\\');
    wchar_t *fslash = wcsrchr(baseDir, L'/');
    if (fslash && (!slash || fslash > slash)) slash = fslash;
    if (!slash) {
        fail_box(L"Could not locate the Search FX folder.", exePath, cli_mode);
    }
    *slash = 0;

    wchar_t pyHome[4096], pyDll[4096], pyDllsDir[4096], appMain[4096];
    _snwprintf(pyHome, 4095, L"%ls\\Resources\\python", baseDir);
    _snwprintf(pyDll, 4095, L"%ls\\python312.dll", pyHome);
    _snwprintf(pyDllsDir, 4095, L"%ls\\DLLs", pyHome);
    _snwprintf(appMain, 4095, L"%ls\\Resources\\app\\main.py", baseDir);
    pyHome[4095] = pyDll[4095] = pyDllsDir[4095] = appMain[4095] = 0;

    if (!file_exists_w(pyDll)) {
        fail_box(L"Embedded Python runtime is missing:", pyDll, cli_mode);
    }
    if (!file_exists_w(appMain)) {
        fail_box(L"Search FX application script is missing:", appMain, cli_mode);
    }

    /* Isolate from any system Python installs on the user's Windows PC */
    _wputenv_s(L"PYTHONHOME", pyHome);
    _wputenv_s(L"PYTHONNOUSERSITE", L"1");
    _wputenv_s(L"PYTHONDONTWRITEBYTECODE", L"1");
    _wputenv_s(L"PYTHONUTF8", L"1");
    _wputenv_s(L"SFX_BUNDLED", L"1");
    _wputenv_s(L"SFX_BUNDLE_APP", baseDir);
    _wputenv_s(L"PYTHONPATH", L"");
    _wputenv_s(L"PYTHONSTARTUP", L"");
    _wputenv_s(L"PYTHONUSERBASE", L"");
    _wputenv_s(L"PYTHONEXECUTABLE", L"");
    _wputenv_s(L"__PYVENV_LAUNCHER__", L"");

    /* Prepend Resources\python and Resources\python\DLLs to PATH so vcruntime140, onnxruntime & libsndfile load cleanly */
    wchar_t *oldPath = _wgetenv(L"PATH");
    size_t newPathCap = wcslen(pyHome) + wcslen(pyDllsDir) + (oldPath ? wcslen(oldPath) : 0) + 64;
    wchar_t *newPath = (wchar_t *)calloc(newPathCap, sizeof(wchar_t));
    if (newPath) {
        _snwprintf(newPath, newPathCap - 1, L"%ls;%ls;%ls", pyHome, pyDllsDir, oldPath ? oldPath : L"");
        _wputenv_s(L"PATH", newPath);
        free(newPath);
    }
    SetDllDirectoryW(pyHome);

    HMODULE hPy = LoadLibraryExW(pyDll, NULL, LOAD_WITH_ALTERED_SEARCH_PATH);
    if (!hPy) {
        wchar_t errBuf[128];
        _snwprintf(errBuf, 127, L"Windows error %lu loading python312.dll", (unsigned long)GetLastError());
        fail_box(errBuf, pyDll, cli_mode);
    }
    py_main_w_fn py_main = (py_main_w_fn)(void *)GetProcAddress(hPy, "Py_Main");
    if (!py_main) {
        fail_box(L"python312.dll does not export Py_Main.", pyDll, cli_mode);
    }

    wchar_t **pargv = (wchar_t **)calloc((size_t)argc + 3, sizeof(wchar_t *));
    if (!pargv) {
        fail_box(L"Out of memory.", NULL, cli_mode);
    }
    int n = 0;
    pargv[n++] = exePath;
    if (argc > 1 && is_python_arg(argv[1])) {
        for (int i = 1; i < argc; i++) pargv[n++] = argv[i];
    } else {
        pargv[n++] = appMain;
        for (int i = 1; i < argc; i++) pargv[n++] = argv[i];
    }
    pargv[n] = NULL;

    int rc = py_main(n, pargv);
    free(pargv);
    LocalFree(argv);
    return rc;
}
