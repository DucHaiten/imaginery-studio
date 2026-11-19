// Diagnostic-only observer for this repository's native Windows test process.
// The child keeps its environment, code and natural exit status. Exceptions are
// passed to its own handlers and then to Windows; no crash is marked handled.
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <dbghelp.h>
#include <cstdio>
#include <cstdint>
#include <map>
#include <sstream>
#include <string>
#include <vector>

static FILE* output = nullptr;
static std::string quoted(const std::string& value) {
    std::string result = "\"";
    for (unsigned char c : value) {
        if (c == '\\' || c == '"') { result += '\\'; result += c; }
        else if (c < 32) { char part[7]; std::snprintf(part, sizeof(part), "\\u%04x", c); result += part; }
        else result += c;
    }
    return result + '"';
}
static std::string utf8(const std::wstring& value) {
    if (value.empty()) return {};
    int size = WideCharToMultiByte(CP_UTF8, 0, value.data(), (int)value.size(), nullptr, 0, nullptr, nullptr);
    std::string result(size, '\0');
    WideCharToMultiByte(CP_UTF8, 0, value.data(), (int)value.size(), result.data(), size, nullptr, nullptr);
    return result;
}
static std::string hex(uint64_t value) { std::ostringstream s; s << "0x" << std::hex << value; return s.str(); }
static void record(const std::string& fields) { std::fprintf(output, "{%s}\n", fields.c_str()); std::fflush(output); }
static std::wstring path_of(HANDLE file) {
    if (!file || file == INVALID_HANDLE_VALUE) return {};
    std::vector<wchar_t> path(32768);
    DWORD size = GetFinalPathNameByHandleW(file, path.data(), (DWORD)path.size(), FILE_NAME_NORMALIZED);
    return size && size < path.size() ? std::wstring(path.data(), size) : std::wstring();
}
static std::wstring command_argument(const std::wstring& value) {
    std::wstring result = L"\""; size_t slashes = 0;
    for (wchar_t c : value) {
        if (c == L'\\') { ++slashes; continue; }
        if (c == L'"') { result.append(slashes * 2 + 1, L'\\'); result += c; }
        else { result.append(slashes, L'\\'); result += c; }
        slashes = 0;
    }
    result.append(slashes * 2, L'\\'); return result + L'"';
}
struct Module { std::wstring path; uint64_t size; };
static std::map<uint64_t, Module> modules;
static void load_module(HANDLE process, HANDLE file, void* pointer, bool symbols) {
    uint64_t base = (uint64_t)pointer, size = 0;
    IMAGE_DOS_HEADER dos{}; IMAGE_NT_HEADERS64 nt{}; SIZE_T read = 0;
    if (ReadProcessMemory(process, pointer, &dos, sizeof(dos), &read) && dos.e_magic == IMAGE_DOS_SIGNATURE &&
        dos.e_lfanew > 0 && dos.e_lfanew < 1048576 &&
        ReadProcessMemory(process, (void*)(base + dos.e_lfanew), &nt, sizeof(nt), &read) && nt.Signature == IMAGE_NT_SIGNATURE)
        size = nt.OptionalHeader.SizeOfImage;
    auto path = path_of(file); modules[base] = {path, size};
    if (symbols) SymLoadModuleExW(process, file, path.empty() ? nullptr : path.c_str(), nullptr, base, (DWORD)size, nullptr, 0);
    record("\"event\":\"module.load\",\"base\":" + quoted(hex(base)) + ",\"bytes\":" + std::to_string(size) + ",\"path\":" + quoted(utf8(path)));
}
static std::string address_fields(uint64_t address) {
    std::string result = "\"address\":" + quoted(hex(address));
    auto found = modules.upper_bound(address);
    if (found != modules.begin()) {
        --found;
        if (address - found->first < found->second.size)
            result += ",\"module\":" + quoted(utf8(found->second.path)) + ",\"module_offset\":" + quoted(hex(address - found->first));
    }
    return result;
}
static void stack(HANDLE process, HANDLE thread, DWORD tid, bool symbols) {
    CONTEXT context{}; context.ContextFlags = CONTEXT_FULL;
    if (!thread || !GetThreadContext(thread, &context)) {
        record("\"event\":\"context.error\",\"thread\":" + std::to_string(tid) + ",\"win32_error\":" + std::to_string(GetLastError())); return;
    }
    record("\"event\":\"context\",\"thread\":" + std::to_string(tid) + ",\"rip\":" + quoted(hex(context.Rip)) +
           ",\"rsp\":" + quoted(hex(context.Rsp)) + ",\"rbp\":" + quoted(hex(context.Rbp)) +
           ",\"rax\":" + quoted(hex(context.Rax)) + ",\"rcx\":" + quoted(hex(context.Rcx)) +
           ",\"rdx\":" + quoted(hex(context.Rdx)) + ",\"r8\":" + quoted(hex(context.R8)) + ",\"r9\":" + quoted(hex(context.R9)));
    STACKFRAME64 frame{};
    frame.AddrPC.Offset = context.Rip; frame.AddrFrame.Offset = context.Rbp; frame.AddrStack.Offset = context.Rsp;
    frame.AddrPC.Mode = frame.AddrFrame.Mode = frame.AddrStack.Mode = AddrModeFlat;
    for (unsigned index = 0; index < 64 && frame.AddrPC.Offset; ++index) {
        std::string fields = "\"event\":\"stack\",\"thread\":" + std::to_string(tid) + ",\"index\":" + std::to_string(index) + "," + address_fields(frame.AddrPC.Offset);
        alignas(SYMBOL_INFO) char buffer[sizeof(SYMBOL_INFO) + MAX_SYM_NAME]{};
        auto symbol = reinterpret_cast<SYMBOL_INFO*>(buffer); symbol->SizeOfStruct = sizeof(SYMBOL_INFO); symbol->MaxNameLen = MAX_SYM_NAME;
        DWORD64 displacement = 0;
        if (symbols && SymFromAddr(process, frame.AddrPC.Offset, &displacement, symbol))
            fields += ",\"symbol\":" + quoted(symbol->Name) + ",\"symbol_offset\":" + quoted(hex(displacement));
        record(fields);
        auto pc = frame.AddrPC.Offset, sp = frame.AddrStack.Offset;
        if (!symbols || !StackWalk64(IMAGE_FILE_MACHINE_AMD64, process, thread, &frame, &context, nullptr,
                                     SymFunctionTableAccess64, SymGetModuleBase64, nullptr)) break;
        if (pc == frame.AddrPC.Offset && sp == frame.AddrStack.Offset) break;
    }
}
int wmain(int argc, wchar_t** argv) {
    if (argc < 5 || std::wstring(argv[1]) != L"--log" || std::wstring(argv[3]) != L"--") return 125;
    output = _wfopen(argv[2], L"wb"); if (!output) return 125;
    std::wstring command;
    for (int i = 4; i < argc; ++i) { if (i != 4) command += L' '; command += command_argument(argv[i]); }
    STARTUPINFOW startup{}; startup.cb = sizeof(startup); startup.dwFlags = STARTF_USESTDHANDLES;
    startup.hStdInput = GetStdHandle(STD_INPUT_HANDLE); startup.hStdOutput = GetStdHandle(STD_OUTPUT_HANDLE); startup.hStdError = GetStdHandle(STD_ERROR_HANDLE);
    PROCESS_INFORMATION info{};
    if (!CreateProcessW(argv[4], command.data(), nullptr, nullptr, TRUE, DEBUG_ONLY_THIS_PROCESS, nullptr, nullptr, &startup, &info)) {
        record("\"event\":\"create.error\",\"win32_error\":" + std::to_string(GetLastError())); std::fclose(output); return 125;
    }
    record("\"event\":\"observer.begin\",\"pid\":" + std::to_string(info.dwProcessId));
    DebugSetProcessKillOnExit(TRUE);
    std::map<DWORD, HANDLE> threads;
    HANDLE process = nullptr; bool symbols = false, initial_breakpoint = false;
    DWORD child_exit = 125; bool finished = false;
    while (!finished) {
        DEBUG_EVENT event{};
        if (!WaitForDebugEvent(&event, INFINITE)) {
            record("\"event\":\"wait.error\",\"win32_error\":" + std::to_string(GetLastError())); break;
        }
        DWORD continuation = DBG_CONTINUE;
        switch (event.dwDebugEventCode) {
        case CREATE_PROCESS_DEBUG_EVENT:
            process = event.u.CreateProcessInfo.hProcess; threads[event.dwThreadId] = event.u.CreateProcessInfo.hThread;
            SymSetOptions(SYMOPT_DEFERRED_LOADS | SYMOPT_UNDNAME | SYMOPT_FAIL_CRITICAL_ERRORS | SYMOPT_NO_PROMPTS);
            symbols = SymInitializeW(process, L"", FALSE) != FALSE;
            load_module(process, event.u.CreateProcessInfo.hFile, event.u.CreateProcessInfo.lpBaseOfImage, symbols);
            if (event.u.CreateProcessInfo.hFile) CloseHandle(event.u.CreateProcessInfo.hFile);
            break;
        case CREATE_THREAD_DEBUG_EVENT: threads[event.dwThreadId] = event.u.CreateThread.hThread; break;
        case EXIT_THREAD_DEBUG_EVENT: threads.erase(event.dwThreadId); break;
        case LOAD_DLL_DEBUG_EVENT:
            load_module(process, event.u.LoadDll.hFile, event.u.LoadDll.lpBaseOfDll, symbols);
            if (event.u.LoadDll.hFile) CloseHandle(event.u.LoadDll.hFile);
            break;
        case UNLOAD_DLL_DEBUG_EVENT: {
            auto base = (uint64_t)event.u.UnloadDll.lpBaseOfDll;
            record("\"event\":\"module.unload\",\"base\":" + quoted(hex(base)));
            if (symbols) SymUnloadModule64(process, base); modules.erase(base); break;
        }
        case EXCEPTION_DEBUG_EVENT: {
            auto& exception = event.u.Exception;
            auto& fault = exception.ExceptionRecord;
            if (!initial_breakpoint && exception.dwFirstChance && fault.ExceptionCode == EXCEPTION_BREAKPOINT) {
                initial_breakpoint = true; break;
            }
            continuation = DBG_EXCEPTION_NOT_HANDLED;
            if (!exception.dwFirstChance || fault.ExceptionCode == EXCEPTION_ACCESS_VIOLATION) {
                std::string fields = "\"event\":\"exception\",\"pid\":" + std::to_string(event.dwProcessId) +
                    ",\"thread\":" + std::to_string(event.dwThreadId) + ",\"code\":" + quoted(hex(fault.ExceptionCode)) +
                    ",\"first_chance\":" + (exception.dwFirstChance ? "true" : "false") + "," + address_fields((uint64_t)fault.ExceptionAddress);
                if (fault.NumberParameters >= 2 && (fault.ExceptionCode == EXCEPTION_ACCESS_VIOLATION || fault.ExceptionCode == EXCEPTION_IN_PAGE_ERROR))
                    fields += ",\"operation\":" + std::to_string(fault.ExceptionInformation[0]) + ",\"referenced_address\":" + quoted(hex(fault.ExceptionInformation[1]));
                record(fields);
                auto thread = threads.find(event.dwThreadId);
                stack(process, thread == threads.end() ? nullptr : thread->second, event.dwThreadId, symbols);
            }
            break;
        }
        case EXIT_PROCESS_DEBUG_EVENT:
            child_exit = event.u.ExitProcess.dwExitCode;
            record("\"event\":\"process.exit\",\"pid\":" + std::to_string(event.dwProcessId) + ",\"exit_code\":" + std::to_string(child_exit) + ",\"exit_hex\":" + quoted(hex(child_exit)));
            if (symbols) SymCleanup(process); finished = true; break;
        default: break;
        }
        if (!ContinueDebugEvent(event.dwProcessId, event.dwThreadId, continuation)) {
            record("\"event\":\"continue.error\",\"win32_error\":" + std::to_string(GetLastError()));
            if (!finished) child_exit = 125;
            break;
        }
    }
    CloseHandle(info.hThread); CloseHandle(info.hProcess); std::fclose(output);
    return (int)child_exit;
}
