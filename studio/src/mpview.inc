// AC3 multiplayer maps as the game plays them: the shown game mode's spawn points by team (a disc on the ground and
// the facing arrow; match starts bigger than respawns), its objectives with the rules' own radii (Artifact Assault's
// scoring zones and artifacts, Domination's capture areas - engine gameplayview.RADII, from the game's mode settings),
// its territories and Domination zones filled in their side's colour, the people (blend groups' NPCs standing where
// they stand, the crowd routes as dotted lanes with their direction) and a legend of what each colour is, with counts.
// Included in main.cpp (struct App's members).

// a game mode block's label as players know the mode ("CTF_2" -> "Artifact Assault"); "" for a block that isn't one
static std::string mp_mode_name(const std::string& label) {
    static const std::pair<const char*, const char*> k[] = {
        {"CTF_2", "Artifact Assault"}, {"CTF", "Artifact Assault"}, {"Domination", "Domination"},
        {"Manhunt", "Manhunt"}, {"Wanted", "Wanted"}, {"Assassinate", "Assassinate"}, {"Deathmatch", "Deathmatch"},
        {"Easy_Deathmatch", "Deathmatch (easy)"}, {"PVE", "Wolfpack"}, {"Training", "Training"}};
    for (auto& [a, b] : k)
        if (label == a) return b;
    // the ported maps' extra areas: Deathmatch_2, Easy_Deathmatch_03 ...
    for (auto& [base, name] : {std::pair<std::string, std::string>{"Easy_Deathmatch_", "Deathmatch (easy)"}, {"Deathmatch_", "Deathmatch"}})
        if (label.rfind(base, 0) == 0) {
            std::string n = label.substr(base.size());
            while (n.size() > 1 && n[0] == '0') n.erase(0, 1);
            return name + ", area " + n;
        }
    return "";
}

std::string App::mode_title(int rec) const {
    if (!scene || rec < 0 || rec >= (int)scene->records.size()) return "No game mode";
    const std::string& lb = scene->records[rec].label;
    std::string n = mp_mode_name(lb);
    return n.empty() ? lb : n;
}

// the records holding spawn points (the real game modes), counted once per map
const std::vector<int>& App::mp_mode_records() {
    if (!scene) { mp_modes.clear(); return mp_modes; }
    if (mp_modes_of == scene.get()) return mp_modes;
    mp_modes_of = scene.get();
    mp_modes.clear();
    std::vector<int> n(scene->records.size(), 0);
    for (auto& e : scene->entities)
        if ((e.flags & F_SPAWN) && e.record >= 0 && e.record < (int)n.size()) n[e.record]++;
    for (size_t r = 0; r < n.size(); r++)
        if (n[r] > 0 && !scene->records[r].label.empty()) mp_modes.push_back((int)r);
    std::stable_sort(mp_modes.begin(), mp_modes.end(), [&](int a, int b) {
        bool ka = !mp_mode_name(scene->records[a].label).empty(), kb = !mp_mode_name(scene->records[b].label).empty();
        if (ka != kb) return ka;
        return mode_title(a) < mode_title(b);
    });
    return mp_modes;
}

// the game mode combo: the modes with spawn points by their players' names, every other block in a submenu
void App::ui_mode_combo() {
    ImGui::SetNextItemWidth(220);
    std::string cur = mode_record >= 0 ? mode_title(mode_record) : "No game mode";
    if (ImGui::BeginCombo("##mode", cur.c_str())) {
        if (ImGui::Selectable("No game mode", mode_record < 0)) mode_record = -1;
        const auto& modes = mp_mode_records();
        std::vector<char> listed(scene->records.size(), 0);
        for (int r : modes) {
            listed[r] = 1;
            std::string t = mode_title(r);
            if (t != scene->records[r].label) t += "   (" + scene->records[r].label + ")";
            if (ImGui::Selectable((t + "##" + scene->records[r].name).c_str(), mode_record == r)) mode_record = r;
        }
        int others = 0;
        for (size_t r = 0; r < scene->records.size(); r++) others += !scene->records[r].label.empty() && !listed[r];
        if (others > 0 && ImGui::BeginMenu(("Other data blocks (" + std::to_string(others) + ")").c_str())) {
            for (size_t r = 0; r < scene->records.size(); r++)
                if (!scene->records[r].label.empty() && !listed[r] &&
                    ImGui::MenuItem((scene->records[r].label + "##" + scene->records[r].name).c_str(), nullptr, mode_record == (int)r))
                    mode_record = (int)r;
            ImGui::EndMenu();
        }
        ImGui::EndCombo();
    }
    if (ImGui::IsItemHovered())
        ImGui::SetTooltip("Show one game mode: its spawn points, objectives, territories and boundaries.\n"
                          "The game's modes come first; the map's other data blocks (missions, tests) are in the submenu.");
}

static void mp_ring(std::vector<LineVert>& l, V3 c, float r, uint32_t col, bool dashed) {
    int n = std::clamp((int)(r * 8), 24, 192);
    for (int k = 0; k < n; k++) {
        if (dashed && (k & 1)) continue;
        float a0 = 6.2831853f * k / n, a1 = 6.2831853f * (k + 1) / n;
        l.push_back({c + V3(std::cos(a0), std::sin(a0), 0) * r, col});
        l.push_back({c + V3(std::cos(a1), std::sin(a1), 0) * r, col});
    }
}

static void mp_disc(std::vector<LineVert>& t, V3 c, float r, uint32_t col, int n = 24) {
    for (int k = 0; k < n; k++) {
        float a0 = 6.2831853f * k / n, a1 = 6.2831853f * (k + 1) / n;
        t.push_back({c, col});
        t.push_back({c + V3(std::cos(a0), std::sin(a0), 0) * r, col});
        t.push_back({c + V3(std::cos(a1), std::sin(a1), 0) * r, col});
    }
}

// the objectives of the shown mode where they stand now (moved ones too): [(things index, position)]
std::vector<std::pair<int, V3>> App::mp_objectives() const {
    std::vector<std::pair<int, V3>> out;
    if (!scene || mode_record < 0 || !msg.things_loaded) return out;
    for (int id = 0; id < edits.count(); id++) {
        if (edits.is_placed(id) || edits.removed(id)) continue;
        const Entity& e = scene->entities[edits.entity_of(id)];
        if (e.record != mode_record) continue;
        auto it = msg.thing_of.find(e.uid);
        if (it == msg.thing_of.end() || msg.things[it->second].uid != e.uid || !msg.things[it->second].move_only) continue;
        out.push_back({it->second, edits.matrix(id).pos()});
    }
    return out;
}

// the height a zone is drawn at: its side's objective in the shown mode (its artifact, its Domination point), else
// the zone's own (Domination zones sit 30 m under the ground)
float App::mp_zone_height(const MsArea& a) const {
    for (auto& [k, p] : mp_objectives()) {
        const MsThing& t = msg.things[k];
        if (a.role == "territory" && t.kind == "artifact" && t.team == a.team) return p.z;
        if (a.role == "domination" && t.kind == "domination_point" && t.hud >= 1 && t.hud <= 3 &&
            a.point == std::string(1, "ABC"[t.hud - 1])) return p.z;
    }
    return a.z;
}

uint32_t App::mp_zone_col(const MsArea& a, float alpha) const {
    if (a.role == "territory") return mp_team_col(a.team, alpha);
    if (a.role == "domination") return mp_col(MP_GOLD, alpha);
    return rgba(0.35f, 0.7f, 1, alpha);
}

// everything above, in the world (behind what hides it)
void App::mp_world() {
    if (!scene || workspace || scene_caps.edition == "SP" || !map_has_spawns()) return;
    if (mode_record >= 0) { load_boundaries(); load_gameplay(); }   // (read once; before, only the Map panel asked)
    if (show_markers && map_has_nav()) load_nav();                   // (the crowd routes' dots)
    std::vector<LineVert> l, t, over;             // over: the big reference rings, seen through what stands in them
    if (mode_record >= 0 && msg.things_loaded) {
        // objectives: each rule radius as a ring (the main one filled), the same ring drawn once
        std::vector<std::pair<V3, float>> done;
        for (auto& [k, p0] : mp_objectives()) {
            const MsThing& th = msg.things[k];
            bool dom = th.kind == "domination_point";
            for (const MsRadius& rr : th.radii) {
                bool dup = false;
                for (auto& [q, r] : done) dup = dup || (length(q - p0) < 0.5f && std::fabs(r - rr.r) < 0.01f);
                if (dup) continue;
                done.push_back({p0, rr.r});
                V3 p = p0 + V3(0, 0, 0.08f);
                uint32_t c = dom ? mp_col(MP_GOLD, rr.main ? 1.0f : 0.8f) : mp_team_col(th.team, rr.main ? 1.0f : 0.8f);
                mp_ring(rr.main ? l : over, p, rr.r, c, !rr.main);
                if (!rr.main)                                // (lines are a pixel wide: the dashes doubled to read)
                    for (float dr : {-0.06f, 0.06f}) mp_ring(over, p, rr.r + dr, c, true);
                if (rr.main) {
                    mp_ring(l, p + V3(0, 0, 0.03f), rr.r - 0.06f, c, false);
                    mp_disc(t, p, rr.r, dom ? mp_col(MP_GOLD, 0.16f) : mp_team_col(th.team, 0.16f), 48);
                    for (int s = 0; s < 8; s++) {          // posts round the edge: its size reads from the side too
                        float a = 0.785398f * s;
                        V3 q = p + V3(std::cos(a), std::sin(a), 0) * rr.r;
                        l.push_back({q, c});
                        l.push_back({q + V3(0, 0, 1.2f), dom ? mp_col(MP_GOLD, 0.2f) : mp_team_col(th.team, 0.2f)});
                    }
                }
            }
        }
    }
    // the people: blend groups' NPCs standing (a dot each), the crowd routes' lanes (dots, a chevron every 8 m)
    if (show_walkers && navv.loaded) {
        for (size_t k = 0; k < navv.routes.size(); k++) {
            const NavRoute& rt = navv.routes[k];
            bool on = route_active((int)k);
            uint32_t c = on ? mp_col(MP_WALK, 0.85f) : rgba(0.55f, 0.55f, 0.55f, 0.45f);
            float carry = 0;
            for (size_t i = 0; i + 1 < rt.pts.size(); i++) {
                V3 a = rt.pts[i] + V3(0, 0, 0.12f), b = rt.pts[i + 1] + V3(0, 0, 0.12f);
                V3 d = b - a;
                float len = length(d);
                if (len < 1e-3f) continue;
                V3 f = d * (1.0f / len);
                for (float s = carry; s < len; s += 2.0f) mp_disc(t, a + f * s, 0.14f, c, 6);
                carry = std::fmod(carry - len, 2.0f);
                if (carry < 0) carry += 2.0f;
                if (!on) continue;
                V3 fh(f.x, f.y, 0);
                if (length(fh) < 1e-3f) continue;
                fh = normalize(fh);
                V3 side = normalize(cross(fh, V3(0, 0, 1))) * 0.35f;
                for (float s = 4.0f; s < len; s += 8.0f) {
                    V3 m = a + f * s;
                    l.push_back({m + fh * 0.35f, c}); l.push_back({m - fh * 0.15f + side, c});
                    l.push_back({m + fh * 0.35f, c}); l.push_back({m - fh * 0.15f - side, c});
                }
            }
        }
    }
    if (!t.empty()) renderer.draw_tris(t, false);
    if (!l.empty()) renderer.draw_lines(l, false);
    if (!over.empty()) renderer.draw_lines(over, true);
}

// the legend: what each colour of the shown mode is, with counts (bottom left of the viewport)
void App::mp_overlay(ImDrawList* dl) {
    if (!scene || workspace || scene_caps.edition == "SP" || !map_has_spawns() || !mp_legend) return;
    struct Row { uint32_t col; int shape; std::string text; };     // shape: 0 disc, 1 ring, 2 dashed ring, 3 dots, 4 square
    std::vector<Row> rows;
    std::string title = mode_record >= 0 ? mode_title(mode_record) : "No game mode (pick one in the toolbar)";
    if (mode_record >= 0 && show_markers) {
        int n[2][3] = {{0, 0, 0}, {0, 0, 0}};
        for (int id = 0; id < edits.count(); id++) {
            if (edits.is_placed(id) || edits.removed(id)) continue;
            const Entity& e = scene->entities[edits.entity_of(id)];
            if ((e.flags & F_SPAWN) && e.record == mode_record) n[(e.flags & F_START) ? 1 : 0][mp_spawn_team(e)]++;
        }
        const char* who[3] = {"either team", "team 1", "team 2"};
        for (int s = 1; s >= 0; s--)
            for (int team = 0; team < 3; team++)
                if (n[s][team])
                    rows.push_back({mp_team_col(team), 0, std::string(s ? "Match start" : "Respawn") +
                                    (team || s ? std::string(", ") + who[team] : std::string()) + ": " + std::to_string(n[s][team])});
    }
    if (mode_record >= 0 && msg.things_loaded) {
        std::set<std::string> seen;
        for (auto& [k, p] : mp_objectives()) {
            const MsThing& th = msg.things[k];
            for (const MsRadius& rr : th.radii) {
                // one row per rule (both teams' alike: the colour says whose)
                char b[160];
                std::string what = rr.what;
                if (!what.empty()) what[0] = (char)std::toupper((unsigned char)what[0]);
                bool dom = th.kind == "domination_point";
                snprintf(b, sizeof b, "%s: %.0f m radius%s", what.c_str(), rr.r, dom ? " (A, B, C)" : rr.main ? " (team colour)" : "");
                if (!seen.insert(b).second) continue;
                rows.push_back({dom ? mp_col(MP_GOLD) : rgba(0.85f, 0.87f, 0.9f), rr.main ? 1 : 2, b});
            }
        }
    }
    if (mode_record >= 0 && msg.areas_loaded && ms_show_bounds) {
        bool oob = false, terr[3] = {false, false, false}, dom = false, other = false, divider = false;
        for (const MsArea& a : msg.areas) {
            if (!ms_area_in_mode(a)) continue;
            if (a.kind == "oob") oob = true;
            else if (a.kind == "divider") divider = true;
            else if (a.kind == "territory") continue;
            else if (a.role == "territory") terr[a.team == 2 ? 2 : 1] = true;
            else if (a.role == "domination") dom = true;
            else other = true;
        }
        if (oob) rows.push_back({rgba(1, 0.3f, 0.25f), 4, "Out of bounds (players turn back here)"});
        if (terr[1] && terr[2]) rows.push_back({rgba(0.85f, 0.87f, 0.9f), 4, "Territories (team colour)"});
        else for (int team = 1; team <= 2; team++)
            if (terr[team]) rows.push_back({mp_team_col(team), 4, "Territory, team " + std::to_string(team)});
        if (divider) rows.push_back({rgba(1, 1, 1), 4, "Line between the territories (Map panel: move it)"});
        if (dom) rows.push_back({mp_col(MP_GOLD), 4, "Domination zones (around A, B, C)"});
        if (other) rows.push_back({rgba(0.35f, 0.7f, 1), 4, "Other gameplay zones"});
    }
    if (show_blend && blendv.loaded) {
        int n = 0;
        for (int id = 0; id < edits.count(); id++)
            if (visible(id) && !edits.removed(id))
                if (const BlendInfo* b = blend_of(id)) n += (int)b->slots.size();
        if (n) rows.push_back({mp_col(MP_PEOPLE), 0, "People standing (blend groups): " + std::to_string(n)});
    }
    if (show_markers && navv.loaded && map_has_nav() && !show_walkers && !navv.routes.empty())
        rows.push_back({mp_col(MP_WALK), 0, "People walking: where each crowd route starts (" + std::to_string(navv.routes.size()) + ")"});
    if (show_walkers && navv.loaded) {
        int on = 0;
        for (size_t k = 0; k < navv.routes.size(); k++) on += route_active((int)k);
        rows.push_back({mp_col(MP_WALK), 3, "Crowd routes (people walk, arrow = way): " + std::to_string(on) +
                        (on < (int)navv.routes.size() ? " on, " + std::to_string((int)navv.routes.size() - on) + " off" : "")});
    } else if (show_walkers && navv.loading)
        rows.push_back({mp_col(MP_WALK), 3, "Crowd routes: reading..."});
    float lh = ImGui::GetTextLineHeight() + 3, w = ImGui::CalcTextSize(title.c_str()).x;
    for (auto& r : rows) w = std::max(w, ImGui::CalcTextSize(r.text.c_str()).x + 26);
    float h = lh * (rows.size() + 1) + 10;
    ImVec2 o(vp_pos.x + 10, vp_pos.y + vp_size.y - h - 10);
    dl->AddRectFilled(o, ImVec2(o.x + w + 16, o.y + h), IM_COL32(18, 20, 26, 215), 5);
    dl->AddText(ImVec2(o.x + 8, o.y + 5), IM_COL32(255, 255, 255, 255), title.c_str());
    for (size_t i = 0; i < rows.size(); i++) {
        const Row& r = rows[i];
        ImVec2 c(o.x + 16, o.y + 5 + lh * (i + 1) + lh / 2 - 1);
        ImU32 col = mp_im(r.col);
        if (r.shape == 0) dl->AddCircleFilled(c, 5, col);
        else if (r.shape == 1) dl->AddCircle(c, 6, col, 16, 2);
        else if (r.shape == 2) { for (int k = 0; k < 8; k += 2) dl->PathArcTo(c, 6, 0.785f * k, 0.785f * (k + 1)), dl->PathStroke(col, 0, 1.5f); }
        else if (r.shape == 3) { for (int k = -1; k <= 1; k++) dl->AddCircleFilled(ImVec2(c.x + k * 5, c.y), 1.8f, col); }
        else dl->AddRectFilled(ImVec2(c.x - 5, c.y - 5), ImVec2(c.x + 5, c.y + 5), (col & 0x00FFFFFF) | 0x90000000);
        dl->AddText(ImVec2(o.x + 28, o.y + 5 + lh * (i + 1)), IM_COL32(225, 228, 235, 255), r.text.c_str());
    }
}

// ------------------------------------------------------------------------------------------- dots --
// Spawn points and people groups as the singleplayer people view draws its groups: a dot on the screen, its label
// when near, what it is under the mouse; a click on a dot selects it (W moves, E turns).

static const float MP_DOTS = 300, MP_LABEL_SPAWN = 70, MP_LABEL_PEOPLE = 45;

std::vector<App::MpDot> App::mp_dots() const {
    std::vector<MpDot> out;
    if (!scene || workspace || scene_caps.edition == "SP" || !map_has_spawns()) return out;
    if (mode_record >= 0 && show_markers)
        for (int id = 0; id < edits.count(); id++) {
            if (edits.is_placed(id) || !visible(id) || edits.removed(id)) continue;
            const Entity& e = scene->entities[edits.entity_of(id)];
            if (!(e.flags & F_SPAWN) || e.record != mode_record) continue;
            int team = mp_spawn_team(e);
            bool start = (e.flags & F_START) != 0;
            std::string label = std::string(start ? "Start" : "Respawn") + (team ? " T" + std::to_string(team) : "");
            size_t u = e.note.find(" - used in ");
            std::string tip = std::string(start ? "Match start" : "Respawn") + (team ? ", team " + std::to_string(team) : ", either team") +
                              "\n" + e.name + (u != std::string::npos ? "\nUsed in: " + e.note.substr(u + 11) : "");
            out.push_back({id, edits.matrix(id).pos() + V3(0, 0, 0.25f), mp_team_col(team), show_labels ? label : "", tip, MP_LABEL_SPAWN});
        }
    if (mode_record >= 0 && msg.things_loaded)            // the mode's objectives: drag them where they should be
        for (int id = 0; id < edits.count(); id++) {
            if (edits.is_placed(id) || edits.removed(id)) continue;
            const Entity& e = scene->entities[edits.entity_of(id)];
            if (e.record != mode_record) continue;
            auto it = msg.thing_of.find(e.uid);
            if (it == msg.thing_of.end() || msg.things[it->second].uid != e.uid || !msg.things[it->second].move_only) continue;
            const MsThing& th = msg.things[it->second];
            bool dom = th.kind == "domination_point";
            std::string lb = th.label;
            if (!lb.empty()) lb[0] = (char)std::toupper((unsigned char)lb[0]);
            std::string tip = lb + "\n" + th.name + "\nMove it with W: its zone and rings go with it" +
                              (dom ? " (its Domination zone too)." : " - it must stay in its team's territory.");
            out.push_back({id, edits.matrix(id).pos() + V3(0, 0, 0.6f), dom ? mp_col(MP_GOLD) : mp_team_col(th.team), "", tip, 0});
        }
    // the crowd routes: a dot where each one starts (its CrowdFlow marker), amber - people walk from there
    if (show_markers && navv.loaded && map_has_nav()) {
        std::unordered_map<std::string, int> route_of;
        for (size_t k = 0; k < navv.routes.size(); k++) route_of[navv.routes[k].uid] = (int)k;
        for (auto& e : scene->entities) {
            if (e.mesh >= 0 || e.components.find("CrowdFlow") == std::string::npos) continue;
            char hx[9];
            snprintf(hx, sizeof hx, "%02x%02x%02x%02x", e.uid & 0xFF, (e.uid >> 8) & 0xFF, (e.uid >> 16) & 0xFF, e.uid >> 24);
            auto it = route_of.find(hx);
            if (it == route_of.end()) continue;
            const NavRoute& rt = navv.routes[it->second];
            bool on = route_active(it->second);
            float len = 0;
            for (size_t i = 1; i < rt.pts.size(); i++) len += length(rt.pts[i] - rt.pts[i - 1]);
            char tip[256];
            snprintf(tip, sizeof tip, "People walking: crowd route %s\n%s, %.0f m long, %.1f m wide\n"
                     "Click: switch it on / off or change its width in the Inspector (Show > People walking draws it)",
                     rt.name.c_str(), on ? "on" : "switched off", len, route_width(it->second));
            V3 at = rt.pts.empty() ? e.matrix.pos() : rt.pts[0];
            out.push_back({MP_ROUTE0 - it->second, at + V3(0, 0, 0.3f), on ? mp_col(MP_WALK) : rgba(0.6f, 0.6f, 0.6f),
                           "", tip, 0});                    // (no label: dozens of them; the name is under the mouse)
        }
    }
    if (show_blend && blendv.loaded)
        for (int id = 0; id < edits.count(); id++) {
            if (!visible(id) || edits.removed(id)) continue;
            const BlendInfo* b = blend_of(id);
            if (!b || b->slots.empty()) continue;
            std::string what = b->label.empty() ? std::string("People") : b->label;
            char lb[160];
            snprintf(lb, sizeof lb, "%s x%d", what.c_str(), (int)b->slots.size());
            std::string tip = what + " - " + std::to_string(b->slots.size()) + " people standing\n" + b->name +
                              (b->props.empty() ? "" : "\nHolding: " + b->props);
            out.push_back({id, edits.matrix(id).pos() + V3(0, 0, 0.5f), mp_col(MP_PEOPLE), lb, tip, MP_LABEL_PEOPLE});
        }
    return out;
}

void App::mp_handles(ImDrawList* dl) {
    auto dots = mp_dots();
    if (dots.empty()) return;
    dl->PushClipRect(vp_pos, ImVec2(vp_pos.x + vp_size.x, vp_pos.y + vp_size.y), true);
    ImVec2 mp = ImGui::GetIO().MousePos, s;
    const MpDot* hover = nullptr;
    float best = 9;
    for (auto& d : dots) {
        V3 v = d.at - cam.pos;
        float far2 = v.x * v.x + v.y * v.y + v.z * v.z;
        if (far2 >= MP_DOTS * MP_DOTS || !crowd_screen(d.at, s)) continue;
        bool sel = d.id <= MP_ROUTE0 ? MP_ROUTE0 - d.id == sel_route && selection.empty() : selected(d.id);
        float r = sel ? 8.5f : 6.5f;
        dl->AddCircleFilled(s, r, sel ? IM_COL32(255, 160, 40, 255) : (d.col | 0xFF000000));
        dl->AddCircle(s, r, IM_COL32(0, 0, 0, 210), 0, 1.5f);
        if (!d.label.empty() && far2 < d.label_within * d.label_within) {
            ImVec2 ts = ImGui::CalcTextSize(d.label.c_str());
            dl->AddRectFilled(ImVec2(s.x + 10, s.y - ts.y / 2 - 1), ImVec2(s.x + 16 + ts.x, s.y + ts.y / 2 + 1), IM_COL32(0, 0, 0, 170), 3);
            dl->AddText(ImVec2(s.x + 13, s.y - ts.y / 2), d.col | 0xFF000000, d.label.c_str());
        }
        float dd = std::hypot(s.x - mp.x, s.y - mp.y);
        if (dd < best) { best = dd; hover = &d; }
    }
    dl->PopClipRect();
    if (hover && vp_hovered && !ImGui::IsAnyItemHovered()) {
        ImGui::BeginTooltip();
        size_t nl = hover->tip.find('\n');
        ImGui::TextColored(ImGui::ColorConvertU32ToFloat4(hover->col | 0xFF000000), "%s", hover->tip.substr(0, nl).c_str());
        if (nl != std::string::npos) ImGui::TextDisabled("%s", hover->tip.substr(nl + 1).c_str());
        if (hover->id > MP_ROUTE0) ImGui::TextDisabled("Click to select it: W moves, E turns it.");
        ImGui::EndTooltip();
    }
}

int App::mp_handle_at(ImVec2 m) const {
    int best = -1;
    float bd = 9;
    ImVec2 s;
    for (auto& d : mp_dots()) {
        V3 v = d.at - cam.pos;
        if (v.x * v.x + v.y * v.y + v.z * v.z >= MP_DOTS * MP_DOTS || !crowd_screen(d.at, s)) continue;
        float dd = std::hypot(s.x - m.x, s.y - m.y);
        if (dd < bd) { bd = dd; best = d.id; }
    }
    return best;
}
