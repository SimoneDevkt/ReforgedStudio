// A Brotherhood singleplayer map's missions, shown and not changed (engine "missions", ac2editor/missionview.py): the
// missions of DataPC.forge that have pieces in this map (Rome its story and guild contracts, the VR room its
// challenges), listed by their group; the one chosen with its steps in order (Scenes, coordinators: kill, go to, talk
// to..., the messages on the way) and its pieces on the map - each where it is, a patrol's path, who comes. A step
// clicked takes the camera to what it runs. Included in main.cpp (struct App's members).

static uint32_t mission_col(const std::string& role, float a = 1) {
    return role == "scene" ? rgba(0.78f, 0.45f, 1, a) : role == "coordinator" ? rgba(1, 0.85f, 0.2f, a)
         : role == "spawner" ? rgba(0.3f, 0.85f, 1, a) : role == "zone" ? rgba(1, 0.55f, 0.2f, a)
         : role == "marker" ? rgba(0.4f, 1, 0.45f, a) : rgba(0.75f, 0.75f, 0.75f, a);
}

static std::string mission_logic(const std::string& logic) {     // GcLKillTarget -> Kill target, GcLMCPlayerGoto -> Player goto
    static const std::pair<const char*, const char*> k[] = {
        {"GcLKillTarget", "Kill the target"}, {"GcLMCPlayerGoto", "Go to"}, {"GcLTalkTo", "Talk to"},
        {"GcLLocateTarget", "Find the target"}, {"GcLMCPlayerFollowNPC", "Follow"}, {"GcLTail", "Tail"},
        {"GcLPlayerChaseNPC", "Chase"}, {"GcLPlayerEscape", "Escape"}, {"GcLPlayerDefend", "Defend"},
        {"GcLActivateObject", "Use an object"}, {"GcLObjectCarrier", "Carry an object"}, {"GcLDeadBody", "Dead body"},
        {"GcLGuardPost", "Guard post"}, {"GcLPatrol", "Patrol"}, {"GcLGuardAmbush", "Ambush"},
        {"GcLBlockingGuards", "Guards blocking the way"}, {"GcLCrowdLife", "Street life"}, {"GcLHorse", "Horse"},
        {"GcLCivilianSocialize", "Chatting"}, {"GcLSocialize", "Chatting"}, {"GcLHarassers", "Harassers"},
        {"GcLGroupManipulation", "For hire"}, {"GcLRace", "Race"}};
    for (auto& [a, b] : k)
        if (logic == a) return b;
    std::string s = logic.rfind("GcL", 0) == 0 ? logic.substr(3) : logic;
    return s.empty() ? std::string("Coordinator") : s;
}

static std::string mission_role(const App::MissionThing& t) {
    if (t.role == "coordinator") return mission_logic(t.logic);
    if (t.role == "scene") return t.stages ? "Scene, " + std::to_string(t.stages) + " stages" : std::string("Scene");
    if (t.role == "spawner") return "Who comes (scene spawner)";
    if (t.role == "zone") return "Zone";
    if (t.role == "marker") return "Map marker";
    return "Object";
}

void App::load_missions() {
    if (!scene || workspace || !scene_caps.missions || missionv.loaded || missionv.loading) return;
    missionv.loading = true;
    std::string archive = scene->archive;
    status = "Missions: reading them (the first time, up to a minute)...";
    engine.request("missions", {{"archive", archive}, {"language", "Italian"}}, [this, archive](bool ok, const json& r, const std::string& e) {
        missionv.loading = false;
        if (!scene || scene->archive != archive) return;
        if (!ok) { missionv.error = e; status = "Missions: " + e; return; }
        auto v3 = [](const json& p) { return V3(p[0].get<float>(), p[1].get<float>(), p[2].get<float>()); };
        for (auto& j : r["things"]) {
            MissionThing t;
            t.name = j.value("name", std::string());
            t.record = j.value("record", std::string());
            t.role = j.value("role", std::string());
            t.logic = j.value("logic", std::string());
            t.stages = j.value("stages", 0);
            t.at = v3(j["at"]);
            if (j.contains("people"))
                for (auto& [who, k] : j["people"].items())
                    t.who += (t.who.empty() ? "" : ", ") + std::to_string(k.get<int>()) + " " + who;
            if (j.contains("places")) for (auto& p : j["places"]) t.places.push_back(v3(p));
            if (j.contains("path")) for (auto& p : j["path"]) t.path.push_back(v3(p));
            if (j.contains("zone")) {                    // (pairs of ends: the zone's outline, missionview._zones)
                const auto& z = j["zone"];
                for (size_t k = 0; k + 2 < z.size(); k += 3) t.zone.push_back(V3(z[k].get<float>(), z[k + 1].get<float>(), z[k + 2].get<float>()));
            }
            missionv.things.push_back(std::move(t));
        }
        for (auto& j : r["missions"]) {
            MissionInfo m;
            m.name = j.value("name", std::string());
            m.group = j.value("group", std::string());
            m.title = j.value("title", std::string());
            m.about = j.value("about", std::string());
            m.place = j.value("place", std::string());
            m.working = j.value("working", std::string());
            m.reward = j.value("reward", 0);
            for (auto& rec : j["records"]) m.records += (m.records.empty() ? "" : ", ") + rec.get<std::string>();
            for (auto& s : j["steps"]) {
                MissionStep st;
                st.d = s.value("d", 0);
                st.thing = s.value("thing", -1);
                st.kind = s.value("kind", std::string());
                st.label = s.value("label", std::string());
                for (auto& t : s["texts"]) st.texts += (st.texts.empty() ? "" : " | ") + t.get<std::string>();
                m.steps.push_back(std::move(st));
            }
            for (auto& k : j["things"]) m.things.push_back(k.get<int>());
            missionv.list.push_back(std::move(m));
        }
        missionv.loaded = true;
        status = "Missions: " + std::to_string(missionv.list.size()) + " with pieces in this map, " +
                 std::to_string(missionv.things.size()) + " pieces (read only)";
    });
}

void App::mission_frame(const MissionInfo& m) {        // the camera over a mission's pieces
    V3 lo(1e30f, 1e30f, 1e30f), hi(-1e30f, -1e30f, -1e30f);
    for (int k : m.things) {
        if (k < 0 || k >= (int)missionv.things.size()) continue;
        lo = vmin(lo, missionv.things[k].at);
        hi = vmax(hi, missionv.things[k].at);
    }
    if (lo.x <= hi.x) frame_box(lo - V3(10, 10, 5), hi + V3(10, 10, 5));
}

void App::ui_missions() {                             // the window (Show > Missions)
    if (!missionv.open) return;
    if (scene && scene_caps.missions && !missionv.loaded && !missionv.loading && missionv.error.empty()) load_missions();
    ImGui::SetNextWindowSize(ImVec2(520, 640), ImGuiCond_FirstUseEver);
    if (!ImGui::Begin("Missions (read only)", &missionv.open)) { ImGui::End(); return; }
    if (!scene || !scene_caps.missions) {
        ImGui::TextDisabled("Open a Brotherhood singleplayer map: its missions are listed here.");
        ImGui::End();
        return;
    }
    if (missionv.loading) { ImGui::TextDisabled("Reading the missions..."); ImGui::End(); return; }
    if (!missionv.error.empty()) { ImGui::TextColored(ImVec4(1, 0.4f, 0.35f, 1), "Not read: %s", missionv.error.c_str()); ImGui::End(); return; }
    ImGui::SetNextItemWidth(-1);
    ImGui::InputTextWithHint("##mfilter", "Filter: name, title, group...", missionv.filter, sizeof missionv.filter);
    std::string f = missionv.filter;
    std::transform(f.begin(), f.end(), f.begin(), ::tolower);
    auto low = [](std::string s) { std::transform(s.begin(), s.end(), s.begin(), ::tolower); return s; };
    float list_h = missionv.sel >= 0 ? ImGui::GetContentRegionAvail().y * 0.38f : 0;
    ImGui::BeginChild("##mlist", ImVec2(0, list_h), ImGuiChildFlags_Borders);
    std::string group;
    bool open_group = false;
    for (int i = 0; i < (int)missionv.list.size(); i++) {
        auto& m = missionv.list[i];
        if (!f.empty() && low(m.name + " " + m.title + " " + m.group + " " + m.working).find(f) == std::string::npos) continue;
        if (m.group != group) {
            if (open_group) ImGui::TreePop();
            group = m.group;
            open_group = ImGui::TreeNodeEx((group.empty() ? std::string("(no group)") : group).c_str(), f.empty() ? 0 : ImGuiTreeNodeFlags_DefaultOpen);
        }
        if (!open_group) continue;
        std::string label = (m.title.empty() ? m.name + (m.working.empty() || m.working == m.name ? "" : "  - " + m.working)
                                             : m.title + "  (" + m.name + ")") + "##m" + std::to_string(i);
        if (ImGui::Selectable(label.c_str(), missionv.sel == i)) {
            missionv.sel = missionv.sel == i ? -1 : i;
            if (missionv.sel >= 0) mission_frame(m);
        }
    }
    if (open_group) ImGui::TreePop();
    ImGui::EndChild();
    missionv.hover_step = -1;
    if (missionv.sel >= 0 && missionv.sel < (int)missionv.list.size()) {
        auto& m = missionv.list[missionv.sel];
        ImGui::TextColored(ImVec4(1, 0.85f, 0.3f, 1), "%s", m.title.empty() ? m.name.c_str() : m.title.c_str());
        ImGui::SameLine();
        ImGui::TextDisabled("%s, %s", m.name.c_str(), m.group.c_str());
        if (m.title.empty() && !m.working.empty() && m.working != m.name) ImGui::TextDisabled("working name: %s", m.working.c_str());
        if (!m.place.empty() || m.reward) {
            std::string pr = m.place + (!m.place.empty() && m.reward ? ", " : "") + (m.reward ? "reward " + std::to_string(m.reward) + " florins" : "");
            ImGui::TextDisabled("%s", pr.c_str());
        }
        if (!m.about.empty()) ImGui::TextWrapped("%s", m.about.c_str());
        ImGui::TextDisabled("%d pieces in this map; records: %s", (int)m.things.size(), m.records.empty() ? "-" : m.records.c_str());
        if (ImGui::SmallButton("Show it all")) mission_frame(m);
        ImGui::BeginChild("##msteps", ImVec2(0, 0), ImGuiChildFlags_Borders);
        for (int k = 0; k < (int)m.steps.size(); k++) {
            auto& s = m.steps[k];
            ImGui::Indent(s.d * 14.0f + 1);
            std::string t = s.kind + (s.label.empty() ? "" : ": " + s.label);
            const MissionThing* th = s.thing >= 0 && s.thing < (int)missionv.things.size() ? &missionv.things[s.thing] : nullptr;
            if (th) t += "  -> " + th->name;
            ImVec4 col = s.kind.rfind("Action", 0) == 0 ? ImVec4(0.7f, 0.7f, 0.7f, 1) : s.kind == "Group" ? ImVec4(1, 1, 1, 1)
                       : ImGui::ColorConvertU32ToFloat4(mission_col(th ? th->role : "", 1) | 0xFF000000);
            ImGui::PushStyleColor(ImGuiCol_Text, col);
            if (ImGui::Selectable((t + "##s" + std::to_string(k)).c_str(), false) && th) frame_box(th->at - V3(12, 12, 6), th->at + V3(12, 12, 6));
            ImGui::PopStyleColor();
            if (ImGui::IsItemHovered()) {
                missionv.hover_step = k;
                if (th) ImGui::SetTooltip("%s\n%s\n%s\n%.1f, %.1f, %.1f%s", th->name.c_str(), mission_role(*th).c_str(), th->record.c_str(),
                                          th->at.x, th->at.y, th->at.z, th->who.empty() ? "" : ("\n" + th->who).c_str());
            }
            if (!s.texts.empty()) {
                ImGui::Indent(14);
                ImGui::PushStyleColor(ImGuiCol_Text, ImVec4(0.55f, 0.85f, 1, 1));
                ImGui::TextWrapped("\"%s\"", s.texts.c_str());
                ImGui::PopStyleColor();
                ImGui::Unindent(14);
            }
            ImGui::Unindent(s.d * 14.0f + 1);
        }
        ImGui::EndChild();
    }
    ImGui::End();
}

void App::missions_lines(std::vector<LineVert>& rl) {   // the chosen mission's pieces: a ring and a pole each, paths
    if (!missions_on()) return;
    auto& m = missionv.list[missionv.sel];
    int hot = missionv.hover_step >= 0 ? m.steps[missionv.hover_step].thing : -1;
    V3 up(0, 0, 0.2f);
    for (int k : m.things) {
        if (k < 0 || k >= (int)missionv.things.size()) continue;
        auto& t = missionv.things[k];
        uint32_t col = mission_col(t.role);
        float size = k == hot ? 3.5f : 1.6f;
        for (int a = 0; a < 24; a++)
            for (int e = a; e < a + 2; e++) rl.push_back({t.at + up + V3(size * std::cos(e * 0.2618f), size * std::sin(e * 0.2618f), 0), col});
        rl.push_back({t.at, col});
        rl.push_back({t.at + V3(0, 0, k == hot ? 12.0f : 5.0f), col});
        for (size_t q = 1; q < t.path.size(); q++) { rl.push_back({t.path[q - 1] + up, col}); rl.push_back({t.path[q] + up, col}); }
        for (V3 p : t.places) { rl.push_back({p, col}); rl.push_back({p + V3(0, 0, 2), col}); }
        uint32_t zc = k == hot ? rgba(1, 0.55f, 0.2f, 1) : rgba(1, 0.55f, 0.2f, 0.75f);   // its zones' outline, orange
        for (size_t q = 0; q + 1 < t.zone.size(); q += 2) { rl.push_back({t.zone[q], zc}); rl.push_back({t.zone[q + 1], zc}); }
    }
}

void App::missions_draw(ImDrawList* dl) {             // their handles and labels, and what the one under the mouse is
    if (!missions_on()) return;
    auto& m = missionv.list[missionv.sel];
    int hot = missionv.hover_step >= 0 ? m.steps[missionv.hover_step].thing : -1;
    dl->PushClipRect(vp_pos, ImVec2(vp_pos.x + vp_size.x, vp_pos.y + vp_size.y), true);
    ImVec2 mp = ImGui::GetIO().MousePos, s;
    const MissionThing* hover = nullptr;
    float best = 10;
    for (int k : m.things) {
        if (k < 0 || k >= (int)missionv.things.size()) continue;
        auto& t = missionv.things[k];
        if (!crowd_screen(t.at + V3(0, 0, k == hot ? 12.0f : 5.0f), s)) continue;
        ImU32 col = mission_col(t.role) | 0xFF000000;
        dl->AddCircleFilled(s, k == hot ? 9.0f : 6.0f, col);
        dl->AddCircle(s, k == hot ? 9.0f : 6.0f, IM_COL32(0, 0, 0, 200), 0, 1.5f);
        V3 d = t.at - cam.pos;
        if (k == hot || d.x * d.x + d.y * d.y < 150 * 150) {
            std::string lab = mission_role(t);
            ImVec2 ts = ImGui::CalcTextSize(lab.c_str());
            dl->AddRectFilled(ImVec2(s.x + 10, s.y - ts.y / 2 - 1), ImVec2(s.x + 16 + ts.x, s.y + ts.y / 2 + 1), IM_COL32(0, 0, 0, 170), 3);
            dl->AddText(ImVec2(s.x + 13, s.y - ts.y / 2), col, lab.c_str());
        }
        float dd = std::hypot(s.x - mp.x, s.y - mp.y);
        if (dd < best) { best = dd; hover = &t; }
    }
    dl->PopClipRect();
    if (!hover || !vp_hovered || ImGui::IsAnyItemHovered()) return;
    ImGui::BeginTooltip();
    ImGui::TextColored(ImGui::ColorConvertU32ToFloat4(mission_col(hover->role) | 0xFF000000), "%s", mission_role(*hover).c_str());
    ImGui::TextUnformatted(hover->name.c_str());
    if (!hover->logic.empty()) ImGui::TextDisabled("%s", hover->logic.c_str());
    if (!hover->who.empty()) ImGui::Text("%s", hover->who.c_str());
    ImGui::TextDisabled("%s", hover->record.c_str());
    ImGui::TextDisabled("%.1f, %.1f, %.1f   (read only)", hover->at.x, hover->at.y, hover->at.z);
    ImGui::EndTooltip();
}
