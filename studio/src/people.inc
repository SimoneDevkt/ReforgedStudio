// The people of a Brotherhood singleplayer map, shown and not changed (engine "people", ac2editor/npcview.py): its NPC
// groups - guard posts and patrols, blocking guards, ambushes, thieves / courtesans / mercenaries, people living their
// life in the streets - each where it is, with its soldiers' places and a patrol's path, and the civilian areas by their
// outline (name, density, who lives there). Within people_range of the camera; hovering one tells what it is.
// Included in main.cpp (struct App's members).

static const char* people_kind(const std::string& kind) {
    static const std::pair<const char*, const char*> k[] = {
        {"post", "Guard post"}, {"patrol", "Patrol"}, {"blocking", "Guards blocking the way"}, {"ambush", "Ambush"},
        {"chat", "Chatting"}, {"vigilantes", "Vigilantes"}, {"harassers", "Harassers"}, {"hire", "For hire"},
        {"life", "Street life"}};
    for (auto& [a, b] : k)
        if (kind == a) return b;
    return nullptr;
}

static uint32_t people_col(const std::string& side, float a = 1) {   // (the editable guards' and civilians' colours)
    return side == "guards" ? rgba(1, 0.27f, 0.22f, a) : side == "factions" ? rgba(0.8f, 0.45f, 1, a) : rgba(0.24f, 0.75f, 1, a);
}

static std::string people_short(const std::string& who) {      // CR_E_Leader -> Leader, CR_F_Mid_m_A -> Mid_m_A
    if (who.rfind("CR_", 0) != 0) return who;
    size_t k = who.find('_', 3);
    return k == std::string::npos ? who.substr(3) : who.substr(k + 1);
}

bool App::people_shown(const PeopleGroup& g) const {
    return g.side == "guards" ? show_guards : g.side == "factions" ? show_factions : show_civilians;
}

void App::load_people() {
    if (!scene || workspace || !scene_caps.people || peoplev.loaded || peoplev.loading) return;
    peoplev.loading = true;
    std::string archive = scene->archive;
    status = "People: reading the map's guards and civilians (the first time, up to a minute)...";
    engine.request("people", {{"archive", archive}}, [this, archive](bool ok, const json& r, const std::string& e) {
        peoplev.loading = false;
        if (!scene || scene->archive != archive) return;
        if (!ok) { peoplev.error = e; status = "People: " + e; return; }
        auto v3 = [](const json& p) { return V3(p[0].get<float>(), p[1].get<float>(), p[2].get<float>()); };
        int n[3] = {0, 0, 0};
        for (auto& j : r["groups"]) {
            PeopleGroup g;
            g.name = j.value("name", std::string());
            g.logic = j.value("logic", std::string());
            g.kind = j.value("kind", std::string());
            g.side = j.value("side", std::string("civilians"));
            g.at = v3(j["at"]);
            g.facing = j.value("facing", 0.0f);
            g.count = j.value("count", 0);
            for (auto& [who, k] : j["people"].items()) {
                g.who += (g.who.empty() ? "" : ", ") + std::to_string(k.get<int>()) + " " + who;
                g.label += (g.label.empty() ? "" : ", ") + people_short(who) + " x" + std::to_string(k.get<int>());
            }
            const char* kl = people_kind(g.kind);
            g.label = std::string(kl ? kl : g.logic.c_str()) + ", " + g.label;
            for (auto& p : j["places"]) g.places.push_back(v3(p));
            if (j.contains("path")) for (auto& p : j["path"]) g.path.push_back(v3(p));
            n[g.side == "guards" ? 0 : g.side == "factions" ? 1 : 2] += 1;
            peoplev.groups.push_back(std::move(g));
        }
        for (auto& j : r["areas"]) {
            PeopleArea a;
            a.name = j.value("name", std::string());
            a.density = j["density"].is_number() ? j["density"].get<float>() : -1;
            for (auto& w : j["people"]) {
                char b[96];
                snprintf(b, sizeof b, "%s%s %.0f%%", a.who.empty() ? "" : ", ", w[0].get<std::string>().c_str(), w[1].get<float>() * 100);
                a.who += b;
            }
            const auto& l = j["lines"];
            V3 sum(0, 0, 0);
            for (size_t k = 0; k + 2 < l.size(); k += 3) {
                a.lines.push_back(V3(l[k].get<float>(), l[k + 1].get<float>(), l[k + 2].get<float>()));
                sum = sum + a.lines.back();
            }
            if (a.lines.empty()) continue;
            a.mid = sum * (1.0f / a.lines.size());
            peoplev.areas.push_back(std::move(a));
        }
        peoplev.loaded = true;
        status = "People: " + std::to_string(n[0]) + " groups of guards, " + std::to_string(n[1]) + " of thieves, courtesans and the like, " +
                 std::to_string(n[2]) + " of civilians, " + std::to_string(peoplev.areas.size()) + " civilian areas (read only)";
    });
}

// how far the handles are drawn (dots over the scene, as the editable ones' - crowd.inc) and labelled
static const float PEOPLE_DOTS = 300, PEOPLE_LABELS = 90, PEOPLE_LABELS_CIV = 40;

void App::people_lines(std::vector<LineVert>& rl) {   // as the editable guards and civilians are drawn (guard.inc)
    if (!peoplev.loaded) return;
    float r2 = people_range * people_range, d2 = std::min(people_range, PEOPLE_DOTS) * std::min(people_range, PEOPLE_DOTS);
    auto dist2 = [&](V3 p) { V3 d = p - cam.pos; return d.x * d.x + d.y * d.y; };
    V3 up(0, 0, 0.15f);
    auto ring = [&](V3 c, float size, uint32_t col) {
        for (int a = 0; a < 24; a++)
            for (int e = a; e < a + 2; e++) rl.push_back({c + up + V3(size * std::cos(e * 0.2618f), size * std::sin(e * 0.2618f), 0), col});
    };
    for (auto& g : peoplev.groups) {
        if (!people_shown(g)) continue;
        float far2 = dist2(g.at);
        if (far2 >= r2) continue;
        uint32_t col = people_col(g.side), dim = people_col(g.side, 0.7f);
        if (!g.path.empty()) {                           // a patrol: a ring at each point, the path between
            for (size_t k = 0; k < g.path.size(); k++) {
                ring(g.path[k], 0.8f, col);
                if (k) { rl.push_back({g.path[k - 1] + up, col}); rl.push_back({g.path[k] + up, col}); }
            }
            if (g.path.size() > 2) { rl.push_back({g.path.back() + up, dim}); rl.push_back({g.path.front() + up, dim}); }
            continue;
        }
        if (g.kind == "life") {                          // a civilian's spot: a small ring (near only: they are thousands)
            if (far2 < d2) ring(g.at, 0.6f, col);
            continue;
        }
        V3 c = g.at, ahead = V3(-std::sin(g.facing * 0.0174533f), std::cos(g.facing * 0.0174533f), 0), side(ahead.y, -ahead.x, 0);
        ring(c, 2.2f, col);                              // a post (and the like): its ring, a pole, where they look
        rl.push_back({c, col});
        rl.push_back({c + V3(0, 0, 4), col});
        V3 tip = c + up + ahead * 4.0f;
        for (V3 q : {c + up, tip, tip, tip - ahead * 1.2f + side * 0.7f, tip, tip - ahead * 1.2f - side * 0.7f}) rl.push_back({q, col});
    }
    if (show_areas)
        for (auto& a : peoplev.areas) {
            uint32_t col = a.density > 0 ? rgba(1, 0.6f, 0.15f, std::min(1.0f, 0.5f + a.density * 6)) : rgba(0.6f, 0.6f, 0.6f, 0.45f);
            for (size_t k = 0; k + 1 < a.lines.size(); k += 2) {
                if (dist2(a.lines[k]) >= r2) continue;
                rl.push_back({a.lines[k] + V3(0, 0, 0.3f), col});
                rl.push_back({a.lines[k + 1] + V3(0, 0, 0.3f), col});
            }
        }
}

void App::people_draw(ImDrawList* dl) {               // the handles and labels, and what the one under the mouse is
    if (!people_on() || !peoplev.loaded) return;
    dl->PushClipRect(vp_pos, ImVec2(vp_pos.x + vp_size.x, vp_pos.y + vp_size.y), true);
    ImVec2 mp = ImGui::GetIO().MousePos, s;
    float dots = std::min(people_range, PEOPLE_DOTS), best = 10;
    auto dist2 = [&](V3 p) { V3 d = p - cam.pos; return d.x * d.x + d.y * d.y; };
    auto handle = [&](ImVec2 at, ImU32 col, const std::string& t) {     // (crowd_draw's)
        dl->AddCircleFilled(at, 7.0f, col);
        dl->AddCircle(at, 7.0f, IM_COL32(0, 0, 0, 200), 0, 1.5f);
        if (t.empty()) return;
        ImVec2 ts = ImGui::CalcTextSize(t.c_str());
        dl->AddRectFilled(ImVec2(at.x + 10, at.y - ts.y / 2 - 1), ImVec2(at.x + 16 + ts.x, at.y + ts.y / 2 + 1), IM_COL32(0, 0, 0, 170), 3);
        dl->AddText(ImVec2(at.x + 13, at.y - ts.y / 2), col, t.c_str());
    };
    const PeopleGroup* hover = nullptr;
    const PeopleArea* hover_area = nullptr;
    for (auto& g : peoplev.groups) {
        if (!people_shown(g)) continue;
        V3 p = g.path.empty() ? g.at : g.path.front();
        float far2 = dist2(p);
        if (far2 >= dots * dots || !crowd_screen(p, s)) continue;
        float lab = g.side == "civilians" ? PEOPLE_LABELS_CIV : PEOPLE_LABELS;
        handle(s, people_col(g.side) | 0xFF000000, far2 < lab * lab ? g.label : std::string());
        float d = std::hypot(s.x - mp.x, s.y - mp.y);
        if (d < best) { best = d; hover = &g; }
    }
    if (show_areas)
        for (auto& a : peoplev.areas) {
            if (dist2(a.mid) >= dots * dots * 4 || !crowd_screen(a.mid + V3(0, 0, 1), s)) continue;
            char t[160];
            if (a.density > 0) snprintf(t, sizeof t, "%s, %.2f per m2", a.name.c_str(), a.density);
            else snprintf(t, sizeof t, "%s, no one", a.name.c_str());
            handle(s, a.density > 0 ? IM_COL32(255, 155, 40, 255) : IM_COL32(160, 160, 160, 255), t);
            if (!hover && std::hypot(s.x - mp.x, s.y - mp.y) < 8) hover_area = &a;
        }
    dl->PopClipRect();
    if (!vp_hovered || ImGui::IsAnyItemHovered()) return;
    if (hover) {
        ImGui::BeginTooltip();
        const char* k = people_kind(hover->kind);
        ImGui::TextColored(ImGui::ColorConvertU32ToFloat4(people_col(hover->side) | 0xFF000000), "%s", k ? k : hover->logic.c_str());
        ImGui::TextUnformatted(hover->name.c_str());
        ImGui::TextDisabled("%s", hover->logic.c_str());
        ImGui::Text("%s", hover->who.c_str());
        if (hover->path.size() > 1) {
            float walk = 0;
            for (size_t i = 1; i < hover->path.size(); i++) walk += length(hover->path[i] - hover->path[i - 1]);
            ImGui::TextDisabled("walks %d points, %.0f m", (int)hover->path.size(), walk);
        }
        ImGui::TextDisabled("%.1f, %.1f, %.1f   (read only)", hover->at.x, hover->at.y, hover->at.z);
        ImGui::EndTooltip();
    } else if (hover_area) {
        ImGui::BeginTooltip();
        ImGui::TextColored(ImVec4(0.5f, 1, 0.45f, 1), "Civilian area: %s", hover_area->name.c_str());
        if (hover_area->density >= 0) ImGui::Text("Density %.2f (people per square metre)", hover_area->density);
        if (!hover_area->who.empty()) {
            ImGui::PushTextWrapPos(ImGui::GetFontSize() * 30);
            ImGui::TextWrapped("%s", hover_area->who.c_str());
            ImGui::PopTextWrapPos();
        }
        ImGui::TextDisabled("(read only)");
        ImGui::EndTooltip();
    }
}

void App::ui_people_menu() {                          // in the viewport's Show menu
    if (!scene_caps.people || !ImGui::BeginMenu("People (read only)")) return;
    bool changed = false;
    changed |= ImGui::MenuItem("Guards (posts, patrols...)", nullptr, &show_guards);
    changed |= ImGui::MenuItem("Thieves, courtesans, mercenaries...", nullptr, &show_factions);
    changed |= ImGui::MenuItem("Civilians at their spots", nullptr, &show_civilians);
    changed |= ImGui::MenuItem("Civilian areas (outline, density)", nullptr, &show_areas);
    ImGui::SetNextItemWidth(160);
    ImGui::SliderFloat("Within", &people_range, 50, 3000, "%.0f m");
    if (ImGui::IsItemHovered()) ImGui::SetTooltip("How far from the camera they are drawn.");
    if (peoplev.loading) ImGui::TextDisabled("Reading the map...");
    else if (!peoplev.error.empty()) ImGui::TextColored(ImVec4(1, 0.4f, 0.35f, 1), "Not read: %s", peoplev.error.c_str());
    else if (peoplev.loaded) {
        int n = 0;
        float r2 = people_range * people_range;
        for (auto& g : peoplev.groups) {
            V3 d = g.at - cam.pos;
            if (people_shown(g) && d.x * d.x + d.y * d.y < r2) n++;
        }
        ImGui::TextDisabled("%d groups, %d areas in the map; %d groups within reach", (int)peoplev.groups.size(), (int)peoplev.areas.size(), n);
    }
    ImGui::EndMenu();
    if (changed && people_on()) load_people();
}
