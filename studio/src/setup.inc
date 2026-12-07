// The first-run setup (a release tree - forgelib\ beside studio\ - with no config yet; File > Settings... any time):
// where your Assassin's Creed installs are, where the Studio keeps its work, Blender. Writes the config the engine's
// paths read (REFORGED_STUDIO_CONFIG or AC3STUDIO_CONFIG, else %APPDATA%\Reforged Studio\config.json), then restarts
// the engine and refreshes the game list (ingest).
#include <shobjidl.h>

static std::string config_file() {
    char env[1024];
    if (GetEnvironmentVariableA("REFORGED_STUDIO_CONFIG", env, sizeof env)) return env;
    if (GetEnvironmentVariableA("AC3STUDIO_CONFIG", env, sizeof env)) return env;
    char app[MAX_PATH];
    if (!GetEnvironmentVariableA("APPDATA", app, sizeof app)) return "config.json";
    std::string cur = std::string(app) + "\\Reforged Studio\\config.json", old = std::string(app) + "\\AC3 Studio\\config.json";
    return file_exists(old) && !file_exists(cur) ? old : cur;      // (a config under the older name, AC3 Studio, is still read)
}

static std::string folder_dialog(HWND hwnd, const wchar_t* title, const std::string& start) {
    std::string out;
    CoInitializeEx(nullptr, COINIT_APARTMENTTHREADED);
    IFileOpenDialog* d = nullptr;
    if (SUCCEEDED(CoCreateInstance(CLSID_FileOpenDialog, nullptr, CLSCTX_INPROC_SERVER, IID_PPV_ARGS(&d)))) {
        DWORD opts = 0;
        d->GetOptions(&opts);
        d->SetOptions(opts | FOS_PICKFOLDERS | FOS_FORCEFILESYSTEM);
        d->SetTitle(title);
        if (!start.empty()) {
            IShellItem* si = nullptr;
            if (SUCCEEDED(SHCreateItemFromParsingName(widen(start).c_str(), nullptr, IID_PPV_ARGS(&si)))) { d->SetFolder(si); si->Release(); }
        }
        if (SUCCEEDED(d->Show(hwnd))) {
            IShellItem* r = nullptr;
            if (SUCCEEDED(d->GetResult(&r))) {
                PWSTR p = nullptr;
                if (SUCCEEDED(r->GetDisplayName(SIGDN_FILESYSPATH, &p))) { out = narrow(p); CoTaskMemFree(p); }
                r->Release();
            }
        }
        d->Release();
    }
    return out;
}

bool App::is_release_tree() const { return !repo.empty() && file_exists(repo + "\\forgelib\\forge.py"); }

json App::read_config() const {
    std::ifstream f(widen(config_file()));
    if (!f) return json();
    try { return json::parse(f); } catch (...) { return json(); }
}

// a value of the config's AC3 install: installs.AC3.<key> (config version 2), else the first version's key
static std::string config_ac3(const json& c, const char* key, const char* first_name) {
    if (!c.is_object()) return "";
    if (c.contains("installs") && c["installs"].is_object() && c["installs"].contains("AC3") && c["installs"]["AC3"].is_object()) {
        std::string v = c["installs"]["AC3"].value(key, std::string());
        if (!v.empty()) return v;
    }
    return c.value(first_name, std::string());
}

static std::string expand_pf(std::string p) {
    char pf86[MAX_PATH] = "C:\\Program Files (x86)", pf[MAX_PATH] = "C:\\Program Files";
    GetEnvironmentVariableA("ProgramFiles(x86)", pf86, sizeof pf86);
    GetEnvironmentVariableA("ProgramFiles", pf, sizeof pf);
    for (auto [k, v] : {std::pair<std::string, std::string>{"%PF86%", pf86}, {"%PF%", pf}}) {
        size_t i = p.find(k);
        if (i != std::string::npos) p.replace(i, k.size(), v);
    }
    return p;
}

static int setup_game_order(const std::string& g) {
    static const char* ord[] = {"AC1", "AC2", "ACB", "ACR", "AC3", "AC4"};
    for (int i = 0; i < (int)std::size(ord); i++)
        if (g == ord[i]) return i;
    return 99;
}

void App::setup_profiles() {
    if (!setup.sources.empty()) return;
    std::string dir = repo + "\\studio\\games\\";
    WIN32_FIND_DATAW fd;
    HANDLE h = FindFirstFileW(widen(dir + "*.json").c_str(), &fd);
    if (h == INVALID_HANDLE_VALUE) return;
    std::vector<std::string> files;
    do files.push_back(narrow(fd.cFileName)); while (FindNextFileW(h, &fd));
    FindClose(h);
    std::sort(files.begin(), files.end());
    for (auto& f : files) {
        std::ifstream in(widen(dir + f));
        json p;
        try { p = json::parse(in); } catch (...) { continue; }
        if (!p.is_object() || !p.contains("game") || !p.contains("install")) continue;
        SetupUI::Source s;
        s.game = p.value("game", std::string());
        s.edition = p.value("edition", std::string("MP"));
        s.title = p.value("title", s.game);
        s.short_name = p.value("short", s.game);
        auto inst = p.value("install", json::object());
        s.exe = inst.value("exe", std::string());
        s.subdir = inst.value("mp_subdir", std::string("multi"));
        for (auto& x : inst.value("markers", json::array()))
            if (x.is_string()) s.markers.push_back(x.get<std::string>());
        if (s.markers.empty()) s.markers.push_back("DataPC.forge");
        for (auto& x : inst.value("guesses", json::array()))
            if (x.is_string()) s.guesses.push_back(expand_pf(x.get<std::string>()));
        auto caps = p.value("capabilities", json::object());
        s.can_open = caps.value("open", false);
        s.can_build = caps.value("build", false);
        s.can_sp_areas = caps.value("sp_areas", false);
        s.can_import_source = caps.value("import_source", false);
        setup.sources.push_back(std::move(s));
    }
    std::sort(setup.sources.begin(), setup.sources.end(), [](const SetupUI::Source& a, const SetupUI::Source& b) {
        int oa = setup_game_order(a.game), ob = setup_game_order(b.game);
        if (oa != ob) return oa < ob;
        if (a.game != b.game) return a.game < b.game;
        return a.edition < b.edition;
    });
}

// a folder the user picked (the game folder or its multiplayer subfolder) -> the archives folder, "" when invalid
std::string App::setup_mp_dir(const SetupUI::Source& s, const std::string& folder) const {
    std::string f = folder;
    while (!f.empty() && (f.back() == '\\' || f.back() == '/')) f.pop_back();
    if (f.empty()) return "";
    auto has_markers = [&](const std::string& dir) {
        for (auto& m : s.markers)
            if (!file_exists(dir + "\\" + m)) return false;
        return true;
    };
    if (s.subdir.empty()) {
        // Singleplayer game (archives live directly in the game folder alongside its exe)
        return has_markers(f) ? f : "";
    }
    // Multiplayer game: check the multiplayer subfolder first (game root may also hold SP archives)
    std::string sub = f + "\\" + s.subdir;
    if (has_markers(sub)) return sub;
    if (has_markers(f)) {
        if (s.exe.empty() || s.game == "AC3") return f;
        size_t cut = f.find_last_of("\\/");
        if (file_exists(f + "\\" + s.exe) || (cut != std::string::npos && file_exists(f.substr(0, cut) + "\\" + s.exe)))
            return f;
    }
    return "";
}

bool App::setup_needed() const {
    if (!is_release_tree()) return false;                 // (a development checkout, without forgelib\, needs no setup)
    json c = read_config();
    if (!c.is_object()) return true;
    std::string ac3_mp = config_ac3(c, "mp_dir", "game_dir");
    if (!ac3_mp.empty() && file_exists(ac3_mp + "\\DataPC.forge")) return false;
    if (c.contains("installs") && c["installs"].is_object()) {
        for (auto& [g, v] : c["installs"].items()) {
            if (!v.is_object() || v.value("disabled", false)) continue;
            std::string mp = v.value("mp_dir", std::string());
            if (mp.empty()) mp = v.value("root", std::string());
            if (!mp.empty() && file_exists(mp + "\\DataPC.forge")) return false;
        }
    }
    return true;
}

void App::setup_open() {
    json c = read_config();
    auto put = [](char* buf, size_t n, const std::string& v) { strncpy_s(buf, n, v.c_str(), n - 1); };
    setup_profiles();
    setup.game[0] = 0;
    for (auto& s : setup.sources) {                       // the configured install, else auto-detect from guesses
        std::string have;
        bool explicitly_disabled = false;
        if (c.is_object() && c.contains("installs") && c["installs"].is_object() &&
            c["installs"].contains(s.game) && c["installs"][s.game].is_object()) {
            const json& i = c["installs"][s.game];
            explicitly_disabled = i.value("disabled", false);
            if (!explicitly_disabled) {
                have = i.value("root", std::string());
                if (have.empty()) have = i.value("mp_dir", std::string());
            }
        }
        if (have.empty() && !explicitly_disabled && c.is_object()) {
            if (s.game == "AC3") have = c.value("game_dir", std::string());
            else if (s.game == "ACR") have = c.value("acr_dir", std::string());
        }
        if (have.empty() && !explicitly_disabled) {
            for (auto& g : s.guesses)
                if (!setup_mp_dir(s, g).empty()) { have = g; break; }
        }
        put(s.dir, sizeof s.dir, have);
        if (s.game == "AC3") put(setup.game, sizeof setup.game, have);
    }
    put(setup.sp, sizeof setup.sp, config_ac3(c, "sp_dir", "sp_dir"));
    std::string work = c.is_object() ? c.value("workspace", std::string()) : "";
    if (work.empty()) {
        char up[MAX_PATH];
        if (GetEnvironmentVariableA("USERPROFILE", up, sizeof up)) work = std::string(up) + "\\Documents\\Reforged Studio";
    }
    put(setup.work, sizeof setup.work, work);
    std::string bl = c.is_object() ? c.value("blender", std::string()) : "";
    if (bl.empty()) {
        WIN32_FIND_DATAW fd;
        HANDLE h = FindFirstFileW(L"C:\\Program Files\\Blender Foundation\\Blender *", &fd);
        std::string best;
        if (h != INVALID_HANDLE_VALUE) {
            do {
                std::string p = "C:\\Program Files\\Blender Foundation\\" + narrow(fd.cFileName) + "\\blender.exe";
                if (file_exists(p) && p > best) best = p;
            } while (FindNextFileW(h, &fd));
            FindClose(h);
        }
        bl = best;
    }
    put(setup.blender, sizeof setup.blender, bl);
    setup.error.clear();
    setup.open = true;
}

void App::setup_save() {
    std::vector<std::pair<SetupUI::Source*, std::string>> picked;   // (profile, archives folder or "" = disabled)
    bool any_ok = false;
    for (auto& s : setup.sources) {
        std::string mp = setup_mp_dir(s, s.dir);
        if (s.dir[0] && mp.empty()) {
            if (s.subdir.empty())
                setup.error = "No " + s.title + " there: pick its game folder (with DataPC.forge" +
                              (s.exe.empty() ? "" : " and " + s.exe) + "), or clear the field.";
            else
                setup.error = "No " + s.title + " there: pick its game folder (or " + s.subdir +
                              " folder with DataPC.forge), or clear the field.";
            return;
        }
        if (!mp.empty()) any_ok = true;
        picked.push_back({&s, mp});
    }
    if (!any_ok) {
        setup.error = "Configure at least one Assassin's Creed install folder (with DataPC.forge).";
        return;
    }
    if (!setup.work[0]) {
        setup.error = "Pick a workspace folder where Reforged Studio can store builds, caches and backups.";
        return;
    }

    json c = read_config();
    if (!c.is_object()) c = json::object();
    // config version 2: every game's install under `installs`; v1 keys (`game_dir`, `sp_dir`, `acr_dir`) kept in sync
    c["version"] = 2;
    c["target"] = {{"game", "AC3"}, {"edition", "MP"}};
    if (!c.contains("installs") || !c["installs"].is_object()) c["installs"] = json::object();
    c["workspace"] = std::string(setup.work);

    for (auto& [s, mp] : picked) {
        if (mp.empty()) {
            c["installs"][s->game] = {{"disabled", true}};
            if (s->game == "AC3") { c.erase("game_dir"); c.erase("sp_dir"); }
            if (s->game == "ACR") c.erase("acr_dir");
            continue;
        }
        size_t cut = mp.find_last_of("\\/");
        std::string root = s->subdir.empty() ? mp : (cut != std::string::npos ? mp.substr(0, cut) : mp);
        json entry = {{"root", root}, {"mp_dir", mp}};
        if (s->game == "AC3") {
            for (const char* k : {"release_set", "pristine_dir"}) {
                if (c["installs"].contains("AC3") && c["installs"]["AC3"].is_object() && c["installs"]["AC3"].contains(k))
                    entry[k] = c["installs"]["AC3"][k];
                else if (c.contains(k))
                    entry[k] = c[k];
            }
            c["game_dir"] = mp;
            if (setup.sp[0]) { c["sp_dir"] = std::string(setup.sp); entry["sp_dir"] = std::string(setup.sp); }
            else { c.erase("sp_dir"); }
        }
        if (s->game == "ACR") c["acr_dir"] = mp;
        c["installs"][s->game] = entry;
    }
    if (setup.blender[0]) c["blender"] = std::string(setup.blender); else c.erase("blender");

    std::string path = config_file();
    std::wstring wdir = widen(path.substr(0, path.find_last_of("\\/")));
    CreateDirectoryW(wdir.c_str(), nullptr);
    {
        std::ofstream f(widen(path));
        if (!f) { setup.error = "Can't write " + path; return; }
        f << c.dump(1);
    }
    CreateDirectoryW(widen(setup.work).c_str(), nullptr);
    setup.open = false;
    // the engine reads the config when it starts: (re)start it, then refresh maps/personas
    if (engine.running()) engine.stop();
    start_engine();
    ingest();
}

void App::ingest() {
    setup.ingesting = true;
    setup.ingest_msg = "Reading your games (once): maps, personas and IDs - a few minutes the first time...";
    status = setup.ingest_msg;
    engine.request("ingest", json::object(), [this](bool ok, const json& r, const std::string& e) {
        setup.ingesting = false;
        if (ok) {
            int nm = r.value("maps", 0), np = r.value("personas", 0), ni = r.value("ids", 0);
            std::string msg = "Ready: " + std::to_string(nm) + " maps";
            if (np > 0 || ni > 0) msg += ", " + std::to_string(np) + " personas, " + std::to_string(ni) + " ids";
            std::string g = r.value("game", std::string());
            if (!g.empty()) msg += " (" + g + ")";
            setup.ingest_msg = msg;
        } else {
            setup.ingest_msg = "Reading the game failed: " + e;
        }
        status = setup.ingest_msg;
        for (auto& p : r.value("problems", json::array())) add_log("setup: " + p.get<std::string>());
    });
}

void App::ui_setup() {
    if (!setup.open) return;
    // (opened once: opening it every frame re-opens it, and an auto-sized window is hidden on the frame it opens)
    if (!ImGui::IsPopupOpen("Set up Reforged Studio")) ImGui::OpenPopup("Set up Reforged Studio");
    ImGui::SetNextWindowPos(ImGui::GetMainViewport()->GetCenter(), ImGuiCond_Always, ImVec2(0.5f, 0.5f));
    if (!ImGui::BeginPopupModal("Set up Reforged Studio", nullptr, ImGuiWindowFlags_AlwaysAutoResize)) return;
    ImGui::PushTextWrapPos(750.0f);
    ImGui::TextWrapped("Reforged Studio ships no game files: it reads yours. Point it at any Assassin's Creed install "
                       "you want to open or edit (detected ones are filled in automatically; clear a field to leave a "
                       "game out). It never changes a game file until you press Install, and keeps a backup of the "
                       "original first so Restore always works.");
    ImGui::PopTextWrapPos();
    ImGui::Separator();

    auto row = [&](const char* id, const char* label, char* buf, size_t n, const char* hint, bool folder,
                   const wchar_t* title, float width = 620.0f, const char* badge = nullptr, ImVec4 badge_col = ImVec4(0.5f, 0.85f, 0.5f, 1)) {
        ImGui::PushID(id);
        ImGui::TextUnformatted(label);
        if (badge && badge[0]) {
            ImGui::SameLine();
            ImGui::TextColored(badge_col, "%s", badge);
        }
        ImGui::SetNextItemWidth(width);
        ImGui::InputTextWithHint("##v", hint, buf, n);
        ImGui::SameLine();
        if (ImGui::Button("Browse...")) {
            std::string p = folder ? folder_dialog(hwnd, title, buf)
                                   : file_dialog(hwnd, false, "", L"blender.exe\0blender.exe\0Programs (*.exe)\0*.exe\0", L"exe");
            if (!p.empty()) strncpy_s(buf, n, p.c_str(), n - 1);
        }
        ImGui::PopID();
    };

    bool any_ok = false, any_bad = false;
    ImGui::TextDisabled("Installed games (loaded from studio\\games\\*.json):");
    float list_h = std::min(400.0f, std::max(180.0f, 82.0f * (float)setup.sources.size()));
    ImGui::BeginChild("setup_games", ImVec2(750.0f, list_h), ImGuiChildFlags_Borders);
    for (auto& s : setup.sources) {
        const char* badge = s.can_build ? "[Edit]" : s.can_open ? "[View]" : "[Import source]";
        ImVec4 bcol = s.can_build ? ImVec4(0.45f, 0.9f, 0.5f, 1)
                    : s.can_open  ? ImVec4(0.55f, 0.85f, 1.0f, 1)
                                  : ImVec4(0.65f, 0.65f, 0.68f, 1);
        std::string hint = s.subdir.empty()
            ? "...\\" + s.title + " (with DataPC.forge" + (s.exe.empty() ? "" : " and " + s.exe) + ")"
            : "...\\" + s.title + " (or its " + s.subdir + " folder)";
        std::string id = "game_" + s.game + "_" + s.edition;
        row(id.c_str(), s.title.c_str(), s.dir, sizeof s.dir, hint.c_str(), true,
            widen("Game folder for " + s.title).c_str(), 600.0f, badge, bcol);
        if (s.dir[0]) {
            std::string mp = setup_mp_dir(s, s.dir);
            bool ok = !mp.empty();
            any_ok |= ok;
            any_bad |= !ok;
            if (ok) {
                ImGui::TextColored(ImVec4(0.5f, 0.85f, 0.5f, 1), "%s",
                                   s.subdir.empty() ? "DataPC.forge found" : (s.subdir + "\\DataPC.forge found").c_str());
            } else {
                ImGui::TextColored(ImVec4(1, 0.6f, 0.3f, 1), "%s",
                                   s.subdir.empty() ? ("not found (expected DataPC.forge" + (s.exe.empty() ? "" : " & " + s.exe) + ")").c_str()
                                                    : ("not found (expected " + s.subdir + "\\DataPC.forge)").c_str());
            }
        } else {
            ImGui::TextDisabled("not configured (leave blank to skip)");
        }
        if (s.can_sp_areas) {
            ImGui::Indent(18.0f);
            row("ac3_sp", "Singleplayer install (optional: SP models and areas)", setup.sp, sizeof setup.sp,
                "default: the multiplayer folder's parent", true,
                L"The singleplayer install (with DataPC_DX11.forge)", 582.0f);
            ImGui::Unindent(18.0f);
        }
        ImGui::Spacing();
    }
    ImGui::EndChild();

    ImGui::Spacing();
    row("workspace", "Your workspace (builds, caches, original backups - can grow to tens of GB)", setup.work,
        sizeof setup.work, "Documents\\Reforged Studio", true, L"Where Reforged Studio keeps its work", 640.0f);
    row("blender", "Blender (optional: editing character meshes)", setup.blender, sizeof setup.blender,
        "blender.exe", false, nullptr, 640.0f);
    if (!setup.error.empty()) ImGui::TextColored(ImVec4(1, 0.45f, 0.4f, 1), "%s", setup.error.c_str());
    ImGui::Separator();
    ImGui::BeginDisabled(!any_ok || any_bad || !setup.work[0]);
    if (ImGui::Button("Save and apply", ImVec2(180, 0))) { setup_save(); if (!setup.open) ImGui::CloseCurrentPopup(); }
    ImGui::EndDisabled();
    ImGui::SameLine();
    bool can_cancel = !setup_needed();
    ImGui::BeginDisabled(!can_cancel);
    if (ImGui::Button("Cancel")) { setup.open = false; ImGui::CloseCurrentPopup(); }
    ImGui::EndDisabled();
    ImGui::SameLine();
    ImGui::TextDisabled("Settings: %s", config_file().c_str());
    ImGui::EndPopup();
}
