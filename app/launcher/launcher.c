/*
 * Search FX launcher: the app's main executable (Contents/MacOS/Search FX).
 *
 * It loads the Python built into the app (Contents/Resources/python) into this
 * same process, so macOS sees one app called Search FX with its own Dock icon,
 * then runs app/main.py. Given a script or a Python option as its first
 * argument it behaves as that Python instead: that's how the app runs its
 * library updates in the background ("Search FX" .../build_index.py sync).
 *
 *   Search FX                        the app
 *   Search FX --selftest             the app's own check (any non-Python argument goes to main.py)
 *   Search FX script.py args...      run a script with the app's Python
 *   Search FX -c "print(1)"          (also -m, -I, -s, -u, -B, -E, -X, -W)
 *
 * Arguments macOS adds on its own (-psn_...) are dropped. Builds for macOS
 * (arm64, x86_64) and, for tests, Linux:
 *   zig cc -O2 -target aarch64-macos -o "Search FX" launcher.c
 */
#include <dlfcn.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#ifdef __APPLE__
#include <mach-o/dyld.h>
#define PYLIB "lib/libpython3.12.dylib"
#else
#define PYLIB "lib/libpython3.12.so.1.0"
#endif

typedef int (*py_main_fn)(int, char **);

static void fail(const char *what, const char *detail) {
    fprintf(stderr, "Search FX could not start: %s %s\n", what, detail ? detail : "");
#ifdef __APPLE__
    /* a visible message: a Finder-launched app has nowhere else to say it */
    char msg[900], cmd[1400];
    snprintf(msg, sizeof msg, "%s %s", what, detail ? detail : "");
    for (char *c = msg; *c; c++) /* keep the shell and AppleScript quoting intact */
        if (*c == 39 || *c == 34 || *c == 92 || *c == 96 || *c == 36) *c = ' ';
    snprintf(cmd, sizeof cmd,
             "/usr/bin/osascript -e 'display alert \"Search FX could not start\" message \"%s. Please reinstall "
             "Search FX.\" as critical' >/dev/null 2>&1",
             msg);
    if (system(cmd)) { /* nothing more we can do */ }
#endif
    exit(70);
}

static int is_python_arg(const char *a) {
    static const char *flags[] = {"-c", "-m", "-I", "-s", "-S", "-u", "-B", "-E", "-X", "-W", "-O", "-OO", 0};
    size_t n = strlen(a);
    if (n > 3 && strcmp(a + n - 3, ".py") == 0) return 1;
    for (int i = 0; flags[i]; i++)
        if (strcmp(a, flags[i]) == 0) return 1;
    return 0;
}

int main(int argc, char **argv) {
    char exe[PATH_MAX], real[PATH_MAX];
#ifdef __APPLE__
    uint32_t size = sizeof exe;
    if (_NSGetExecutablePath(exe, &size) != 0) fail("the path of the app is too long", NULL);
#else
    ssize_t len = readlink("/proc/self/exe", exe, sizeof exe - 1);
    if (len <= 0) fail("it could not find itself", NULL);
    exe[len] = 0;
#endif
    if (!realpath(exe, real)) fail("it could not find itself:", exe);

    /* .../Search FX.app/Contents/MacOS/Search FX  ->  .../Search FX.app/Contents */
    char contents[PATH_MAX];
    snprintf(contents, sizeof contents, "%s", real);
    for (int up = 0; up < 2; up++) {
        char *slash = strrchr(contents, '/');
        if (!slash) fail("unexpected location:", real);
        *slash = 0;
    }
    char home[PATH_MAX], lib[PATH_MAX], app[PATH_MAX];
    snprintf(home, sizeof home, "%s/Resources/python", contents);
    snprintf(lib, sizeof lib, "%s/%s", home, PYLIB);
    snprintf(app, sizeof app, "%s/Resources/app/main.py", contents);
    if (access(lib, R_OK) != 0) fail("its Python is missing:", lib);
    if (access(app, R_OK) != 0) fail("its code is missing:", app);

    /* this Python only: nothing from the person's own Python set-up */
    setenv("PYTHONHOME", home, 1);
    setenv("PYTHONNOUSERSITE", "1", 1);
    setenv("PYTHONDONTWRITEBYTECODE", "1", 1);
    setenv("SFX_BUNDLED", "1", 1);
    unsetenv("PYTHONPATH");
    unsetenv("PYTHONSTARTUP");
    unsetenv("PYTHONUSERBASE");
    unsetenv("PYTHONEXECUTABLE");
    unsetenv("__PYVENV_LAUNCHER__");

    void *py = dlopen(lib, RTLD_NOW | RTLD_GLOBAL);
    if (!py) fail("its Python did not load:", dlerror());
    py_main_fn py_main = (py_main_fn)dlsym(py, "Py_BytesMain");
    if (!py_main) fail("its Python has no Py_BytesMain", NULL);

    char **pargv = calloc((size_t)argc + 3, sizeof(char *));
    if (!pargv) fail("out of memory", NULL);
    int n = 0;
    pargv[n++] = argv[0];
    if (argc > 1 && is_python_arg(argv[1])) {
        for (int i = 1; i < argc; i++) pargv[n++] = argv[i]; /* worker: a script or Python options */
    } else {
        pargv[n++] = app; /* the app, with its own options */
        for (int i = 1; i < argc; i++)
            if (strncmp(argv[i], "-psn", 4) != 0) pargv[n++] = argv[i];
    }
    pargv[n] = NULL;
    return py_main(n, pargv);
}
