// BlindPilotSapi32: speaks with the 32-bit SAPI 5 voices for BlindPilot, a
// 64-bit program, which cannot load them itself (a 32-bit COM voice loads
// only into a 32-bit process). Keeping a voice that crashes in this process
// also keeps it out of BlindPilot: only this process ends, and BlindPilot
// starts it again when next needed.
//
// BlindPilot starts it hidden and talks to it over standard input and
// output, one command per line, UTF-8, fields separated by tabs, with
// backslash, newline and tab escaped in text fields. It ends when its
// input closes. The wire format matches the one FastChat users know from
// its own 32-bit helper, so a voice list reads the same either way:
//
//   voices                     "voice\t<name>" for each, then "end"
//   voice\t<name>              "ok", or "error\t<why>"
//   rate\t<-10..10>            (no reply)
//   volume\t<0..100>           (no reply)
//   speak\t<0|1>\t<text>       speaks; 1 interrupts what is being said
//   stop                       (no reply)
//   file\t<path>\t<text>       says it into a WAV file: "ok" or "error\t<why>"

#include <windows.h>
#include <mmreg.h>
#include <sapi.h>

#include <cstdio>
#include <iostream>
#include <string>
#include <vector>

namespace {

std::wstring Wide(const std::string& utf8) {
    if (utf8.empty()) return {};
    int need = MultiByteToWideChar(CP_UTF8, 0, utf8.data(), static_cast<int>(utf8.size()), nullptr, 0);
    std::wstring wide(static_cast<size_t>(need), L'\0');
    MultiByteToWideChar(CP_UTF8, 0, utf8.data(), static_cast<int>(utf8.size()), &wide[0], need);
    return wide;
}

std::string Utf8(const std::wstring& wide) {
    if (wide.empty()) return {};
    int need = WideCharToMultiByte(CP_UTF8, 0, wide.data(), static_cast<int>(wide.size()), nullptr, 0, nullptr, nullptr);
    std::string out(static_cast<size_t>(need), '\0');
    WideCharToMultiByte(CP_UTF8, 0, wide.data(), static_cast<int>(wide.size()), &out[0], need, nullptr, nullptr);
    return out;
}

// Text travels inside one tab-separated line: escape the separator, the
// line ending and the escape character itself; carriage returns are dropped.
std::string Escape(const std::string& text) {
    std::string out;
    for (char c : text) {
        if (c == '\\') out += "\\\\";
        else if (c == '\n') out += "\\n";
        else if (c == '\t') out += "\\t";
        else if (c != '\r') out += c;
    }
    return out;
}

std::string Unescape(const std::string& text) {
    std::string out;
    for (size_t i = 0; i < text.size(); i++) {
        if (text[i] == '\\' && i + 1 < text.size()) {
            char next = text[++i];
            out += next == 'n' ? '\n' : next == 't' ? '\t' : next;
        } else {
            out += text[i];
        }
    }
    return out;
}

std::vector<std::string> SplitFields(const std::string& line) {
    std::vector<std::string> fields;
    size_t start = 0;
    for (;;) {
        size_t tab = line.find('\t', start);
        if (tab == std::string::npos) {
            fields.push_back(line.substr(start));
            return fields;
        }
        fields.push_back(line.substr(start, tab - start));
        start = tab + 1;
    }
}

void Reply(const std::string& line) {
    std::fputs(line.c_str(), stdout);
    std::fputc('\n', stdout);
    std::fflush(stdout);
}

// Calls fn(token, name) for every installed voice; returning false stops
// the walk early (a voice was found and selected).
template <typename Fn>
void ForEachVoice(Fn fn) {
    ISpObjectTokenCategory* category = nullptr;
    if (FAILED(CoCreateInstance(CLSID_SpObjectTokenCategory, nullptr, CLSCTX_ALL,
                                IID_ISpObjectTokenCategory,
                                reinterpret_cast<void**>(&category)))) {
        return;
    }
    IEnumSpObjectTokens* tokens = nullptr;
    if (SUCCEEDED(category->SetId(SPCAT_VOICES, FALSE)) &&
        SUCCEEDED(category->EnumTokens(nullptr, nullptr, &tokens))) {
        ULONG count = 0;
        tokens->GetCount(&count);
        for (ULONG i = 0; i < count; i++) {
            ISpObjectToken* token = nullptr;
            if (FAILED(tokens->Item(i, &token)) || !token) continue;
            wchar_t* rawName = nullptr;
            std::string name;
            if (SUCCEEDED(token->GetStringValue(nullptr, &rawName)) && rawName) {
                name = Utf8(rawName);
                CoTaskMemFree(rawName);
            }
            bool keepWalking = fn(token, name);
            token->Release();
            if (!keepWalking) break;
        }
        tokens->Release();
    }
    category->Release();
}

// A misbehaving voice takes this process down with it, quietly: no error
// dialog over the user's screen reader, and BlindPilot just starts a fresh
// helper next time it needs one.
LONG WINAPI OnCrash(EXCEPTION_POINTERS* info) {
    TerminateProcess(GetCurrentProcess(), info->ExceptionRecord->ExceptionCode);
    return EXCEPTION_EXECUTE_HANDLER;
}

}  // namespace

int main() {
    SetErrorMode(SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX | SEM_NOOPENFILEERRORBOX);
    SetUnhandledExceptionFilter(OnCrash);
    if (FAILED(CoInitializeEx(nullptr, COINIT_MULTITHREADED))) return 1;
    ISpVoice* voice = nullptr;
    if (FAILED(CoCreateInstance(CLSID_SpVoice, nullptr, CLSCTX_ALL, IID_ISpVoice,
                                reinterpret_cast<void**>(&voice)))) {
        return 1;
    }

    std::ios::sync_with_stdio(false);
    std::string line;
    while (std::getline(std::cin, line)) {
        if (!line.empty() && line.back() == '\r') line.pop_back();
        std::vector<std::string> f = SplitFields(line);
        const std::string& cmd = f[0];

        if (cmd == "voices") {
            ForEachVoice([](ISpObjectToken*, const std::string& name) {
                Reply("voice\t" + Escape(name));
                return true;
            });
            Reply("end");
        } else if (cmd == "voice" && f.size() >= 2) {
            std::string wanted = Unescape(f[1]);
            bool selected = false;
            ForEachVoice([&](ISpObjectToken* token, const std::string& name) {
                if (name != wanted) return true;
                selected = SUCCEEDED(voice->SetVoice(token));
                return false;
            });
            Reply(selected ? "ok"
                           : "error\tThere is no 32-bit voice called " + Escape(wanted) + ".");
        } else if (cmd == "rate" && f.size() >= 2) {
            voice->SetRate(atoi(f[1].c_str()));
        } else if (cmd == "volume" && f.size() >= 2) {
            voice->SetVolume(static_cast<USHORT>(atoi(f[1].c_str())));
        } else if (cmd == "speak" && f.size() >= 3) {
            DWORD flags = SPF_ASYNC | SPF_IS_NOT_XML;
            if (f[1] == "1") flags |= SPF_PURGEBEFORESPEAK;
            voice->Speak(Wide(Unescape(f[2])).c_str(), flags, nullptr);
        } else if (cmd == "stop") {
            voice->Speak(nullptr, SPF_PURGEBEFORESPEAK, nullptr);
        } else if (cmd == "file" && f.size() >= 3) {
            // Said into a WAV file instead of aloud (BlindPilot's tests).
            WAVEFORMATEX format{};
            format.wFormatTag = WAVE_FORMAT_PCM;
            format.nChannels = 1;
            format.nSamplesPerSec = 22050;
            format.wBitsPerSample = 16;
            format.nBlockAlign = 2;
            format.nAvgBytesPerSec = 44100;
            ISpStream* stream = nullptr;
            HRESULT hr = CoCreateInstance(CLSID_SpStream, nullptr, CLSCTX_ALL, IID_ISpStream,
                                          reinterpret_cast<void**>(&stream));
            if (SUCCEEDED(hr)) {
                hr = stream->BindToFile(Wide(Unescape(f[1])).c_str(), SPFM_CREATE_ALWAYS,
                                        &SPDFID_WaveFormatEx, &format, SPFEI_ALL_EVENTS);
                if (FAILED(hr)) {
                    stream->Release();
                    stream = nullptr;
                }
            }
            if (SUCCEEDED(hr)) {
                voice->SetOutput(stream, TRUE);
                hr = voice->Speak(Wide(Unescape(f[2])).c_str(), SPF_IS_NOT_XML, nullptr);
                voice->SetOutput(nullptr, TRUE);
                stream->Close();
                stream->Release();
            }
            Reply(SUCCEEDED(hr) ? std::string("ok")
                                : "error\tSAPI error " + std::to_string(static_cast<long>(hr)));
        } else {
            Reply("error\tUnknown command");
        }
    }

    voice->Speak(nullptr, SPF_PURGEBEFORESPEAK, nullptr);
    voice->Release();
    CoUninitialize();
    return 0;
}
