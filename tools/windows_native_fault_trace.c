/* CI-only native fault recorder. No debugger, context edits, recovery or exit
   override. The handler always returns EXCEPTION_CONTINUE_SEARCH. The DLL pins
   itself so its callback remains mapped during interpreter/module teardown. */
#define WIN32_LEAN_AND_MEAN
#define _WIN32_WINNT 0x0601
#include <windows.h>
#include <tlhelp32.h>

static HANDLE trace_file = INVALID_HANDLE_VALUE;
static volatile LONG writing = 0;
static volatile LONG faults = 0;
static char line[16384];
static DWORD used = 0;
static void put(char c) { if (used < sizeof(line) - 1) line[used++] = c; }
static void text(const char* value) { while (*value) put(*value++); }
static void number(ULONGLONG value) {
    char digits[24]; unsigned count = 0;
    do { digits[count++] = (char)('0' + value % 10); value /= 10; } while (value);
    while (count) put(digits[--count]);
}
static void hexadecimal(ULONGLONG value) {
    const char* alphabet = "0123456789abcdef"; char digits[16]; unsigned count = 0;
    text("\"0x");
    do { digits[count++] = alphabet[value & 15]; value >>= 4; } while (value);
    while (count) put(digits[--count]); put('"');
}
static void json_string(const char* value) {
    put('"');
    while (*value) {
        unsigned char c = (unsigned char)*value++;
        if (c == '"' || c == '\\') { put('\\'); put((char)c); }
        else if (c < 32) put(' ');
        else put((char)c);
    }
    put('"');
}
static void begin(const char* event) {
    used = 0; text("{\"event\":"); json_string(event);
    text(",\"pid\":"); number(GetCurrentProcessId());
    text(",\"thread\":"); number(GetCurrentThreadId());
}
static void finish(void) {
    DWORD written; text("}\n"); WriteFile(trace_file, line, used, &written, NULL);
}
static LONG CALLBACK fault_handler(EXCEPTION_POINTERS* exception) {
    DWORD code = exception->ExceptionRecord->ExceptionCode;
    if (code != EXCEPTION_ACCESS_VIOLATION && code != EXCEPTION_IN_PAGE_ERROR && code != 0xc0000374)
        return EXCEPTION_CONTINUE_SEARCH;
    if (InterlockedCompareExchange(&writing, 1, 0) || InterlockedIncrement(&faults) > 16)
        return EXCEPTION_CONTINUE_SEARCH;
    begin("exception"); text(",\"code\":"); hexadecimal(code);
    text(",\"address\":"); hexadecimal((ULONGLONG)exception->ExceptionRecord->ExceptionAddress);
    if (exception->ExceptionRecord->NumberParameters >= 2 &&
        (code == EXCEPTION_ACCESS_VIOLATION || code == EXCEPTION_IN_PAGE_ERROR)) {
        text(",\"operation\":"); number(exception->ExceptionRecord->ExceptionInformation[0]);
        text(",\"referenced_address\":"); hexadecimal(exception->ExceptionRecord->ExceptionInformation[1]);
    }
    text(",\"rip\":"); hexadecimal(exception->ContextRecord->Rip);
    text(",\"rsp\":"); hexadecimal(exception->ContextRecord->Rsp);
    text(",\"rax\":"); hexadecimal(exception->ContextRecord->Rax);
    text(",\"rcx\":"); hexadecimal(exception->ContextRecord->Rcx);
    text(",\"rdx\":"); hexadecimal(exception->ContextRecord->Rdx);
    finish();
    {
        MEMORY_BASIC_INFORMATION memory;
        SIZE_T size = VirtualQuery(exception->ExceptionRecord->ExceptionAddress,
                                  &memory, sizeof(memory));
        begin("fault.memory"); text(",\"query_bytes\":"); number(size);
        if (size) {
            text(",\"base\":"); hexadecimal((ULONGLONG)memory.BaseAddress);
            text(",\"allocation_base\":"); hexadecimal((ULONGLONG)memory.AllocationBase);
            text(",\"region_bytes\":"); number(memory.RegionSize);
            text(",\"state\":"); hexadecimal(memory.State);
            text(",\"protection\":"); hexadecimal(memory.Protect);
            text(",\"type\":"); hexadecimal(memory.Type);
        }
        finish();
    }
    {
        ULONG_PTR words[64]; SIZE_T read = 0, i;
        BOOL success = ReadProcessMemory(GetCurrentProcess(),
            (const void*)exception->ContextRecord->Rsp, words, sizeof(words), &read);
        begin("fault.stack_read"); text(",\"success\":"); text(success ? "true" : "false");
        text(",\"bytes\":"); number(read); finish();
        for (i = 0; i < read / sizeof(words[0]); ++i) {
            begin("fault.stack_word"); text(",\"index\":"); number(i);
            text(",\"address\":"); hexadecimal(words[i]); finish();
        }
    }
    {
        void* frames[64]; USHORT count = CaptureStackBackTrace(0, 64, frames, NULL); USHORT i;
        for (i = 0; i < count; ++i) {
            begin("handler.stack"); text(",\"index\":"); number(i);
            text(",\"address\":"); hexadecimal((ULONGLONG)frames[i]); finish();
        }
    }
    FlushFileBuffers(trace_file);
    InterlockedExchange(&writing, 0);
    return EXCEPTION_CONTINUE_SEARCH;
}

__declspec(dllexport) DWORD WINAPI ImagineryInstallNativeFaultTrace(LPCWSTR path) {
    HMODULE self; HANDLE snapshot; MODULEENTRY32W module; char name[4096]; PVOID handler;
    if (trace_file != INVALID_HANDLE_VALUE) return ERROR_ALREADY_EXISTS;
    if (!GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_PIN,
                           (LPCWSTR)&fault_handler, &self)) return GetLastError();
    trace_file = CreateFileW(path, GENERIC_WRITE, FILE_SHARE_READ, NULL, CREATE_NEW,
                             FILE_ATTRIBUTE_NORMAL | FILE_FLAG_WRITE_THROUGH, NULL);
    if (trace_file == INVALID_HANDLE_VALUE) return GetLastError();
    InterlockedExchange(&writing, 1);
    begin("trace.begin"); text(",\"scope\":\"Diagnostic callback; no exception handling or context mutation\""); finish();
    snapshot = CreateToolhelp32Snapshot(TH32CS_SNAPMODULE, GetCurrentProcessId());
    if (snapshot != INVALID_HANDLE_VALUE) {
        module.dwSize = sizeof(module);
        if (Module32FirstW(snapshot, &module)) do {
            begin("module.snapshot"); text(",\"base\":"); hexadecimal((ULONGLONG)module.modBaseAddr);
            text(",\"bytes\":"); number(module.modBaseSize);
            text(",\"path\":");
            if (WideCharToMultiByte(CP_UTF8, 0, module.szExePath, -1, name, sizeof(name), NULL, NULL)) json_string(name);
            else json_string("");
            finish();
        } while (Module32NextW(snapshot, &module));
        CloseHandle(snapshot);
    } else {
        begin("module.snapshot_error"); text(",\"win32_error\":"); number(GetLastError()); finish();
    }
    {
        const char* names[] = { "RtlProcessFlsData", "LdrShutdownProcess",
            "LdrShutdownThread", "RtlExitUserProcess", "RtlExitUserThread" };
        unsigned i; HMODULE ntdll = GetModuleHandleW(L"ntdll.dll");
        for (i = 0; i < sizeof(names) / sizeof(names[0]); ++i) {
            FARPROC address = ntdll ? GetProcAddress(ntdll, names[i]) : NULL;
            begin("ntdll.export"); text(",\"name\":"); json_string(names[i]);
            text(",\"address\":"); hexadecimal((ULONGLONG)address); finish();
        }
    }
    handler = AddVectoredExceptionHandler(1, fault_handler);
    begin("trace.installed"); text(",\"success\":"); text(handler ? "true" : "false"); finish();
    FlushFileBuffers(trace_file); InterlockedExchange(&writing, 0);
    return handler ? ERROR_SUCCESS : ERROR_INVALID_FUNCTION;
}
