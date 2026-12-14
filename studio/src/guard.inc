// Borgia guards on new Brotherhood maps, with the mouse: posts (soldiers standing round a point, turned one way) and
// patrols (soldiers walking a path). An entry of the project's "guards": {"kind": "post", "at", "facing" (degrees),
// "guards"} or {"kind": "patrol", "points", "guards"}, 1 to 4 soldiers, both with "type" (which soldier, GUARD_TYPES)
// and "respawn" (ac2editor/guards.py). In the game they come when Ezio is within 50 m and go past 60 m, to come back
// new and calm; without "respawn" they stay once they have come. The handles are the civilians' (crowd.inc): a guard entry's "zone" there
// is GUARD0 - its number; "pt" a post's 0, a patrol's point. Included in main.cpp (struct App's members).
// The same list holds the other people's groups - courtesans, thieves, mercenaries, harassers, a herald, an official:
// {"kind": "group", "type" (GROUP_TYPES), "at", "facing"}, built by ac2editor/factions.py; on the map they are a post's
// like (a point, turned), violet. And restricted areas, where guards who see Ezio take him for a trespasser:
// {"kind": "zone", "at", "facing", "size": [width, depth, height]} (ac2editor/alert.py), a box on the ground, red.

json* App::guards() {
    auto it = edits.cur.map.find("guards");
    return it != edits.cur.map.end() && it->is_array() && !it->empty() ? &*it : nullptr;
}

json* App::guard_of(int zone) {                       // a handle's guards
    json* gs = guards();
    int i = GUARD0 - zone;
    return gs && zone <= GUARD0 && i < (int)gs->size() ? &(*gs)[i] : nullptr;
}

static const char* GUARD_TYPES[][3] = {             // name in the project, in the panel, what he is
    {"militia", "Militia", "The ordinary Borgia soldier, with a sword."},
    {"agile", "Agile", "Light and fast, with a short blade."},
    {"brute", "Brute", "Big and slow, with a heavy weapon."},
    {"seeker", "Seeker", "With a spear (the AC2-looking one of the VR room)."},
    {"gunman", "Gunman", "With a gun: shoots from afar."},
    {"leader", "Captain", "A Borgia captain (Rome's), with a sword: tougher than the militia."},
    {"papal", "Papal guard", "The Pope's Swiss guard (Rome's), with a sword."},
    // (Rome's Seeker "seeker_rome" is in ac2editor/guards.py but never comes, even with the captain's look: handoff §28)
    {"crossbowman", "Crossbowman", "Rome's crossbowman: shoots from afar, as on the roofs."},
};
static int guard_type(const json& g) {
    std::string t = g.value("type", std::string("militia"));
    for (int k = 0; k < IM_ARRAYSIZE(GUARD_TYPES); k++)
        if (t == GUARD_TYPES[k][0]) return k;
    return 0;
}

static std::string guard_kind_name(const json& g) { return GUARD_TYPES[guard_type(g)][1]; }
static bool soldier_combo(json& g, const char* label) {     // which soldier ("type"); -> changed (also race.inc's)
    int type = guard_type(g);
    bool changed = false;
    ImGui::SetNextItemWidth(-110);
    if (ImGui::BeginCombo(label, GUARD_TYPES[type][1])) {
        for (int k = 0; k < IM_ARRAYSIZE(GUARD_TYPES); k++) {
            if (ImGui::Selectable(GUARD_TYPES[k][1], k == type) && k != type) {
                if (k) g["type"] = GUARD_TYPES[k][0]; else g.erase("type");
                changed = true;
            }
            if (ImGui::IsItemHovered()) ImGui::SetTooltip("%s", GUARD_TYPES[k][2]);
        }
        ImGui::EndCombo();
    }
    if (ImGui::IsItemHovered()) ImGui::SetTooltip("%s", GUARD_TYPES[type][2]);
    return changed;
}

static const char* GROUP_TYPES[][3] = {             // name in the project, in the panel, what they are
    {"courtesans", "Courtesans", "4 courtesans. Ezio hires them: they follow him and draw the guards away."},
    {"thieves", "Thieves", "4 thieves. Ezio hires them: they follow him and lure the guards."},
    {"mercenaries", "Mercenaries", "4 mercenaries. Ezio hires them: they follow him and fight the guards."},
    {"harassers", "Harassers", "3 minstrels and beggars: they come after Ezio."},
    {"herald", "Herald", "A herald: paid, he lowers Ezio's notoriety."},
    {"official", "Official", "An official walking about: bribed, he lowers Ezio's notoriety."},
    {"horse", "Horse", "A horse Ezio can ride (it comes when he is within 50 m)."},
};
static bool guard_group(const json& g) { return g.value("kind", std::string()) == "group"; }
static int group_type(const json& g) {
    std::string t = g.value("type", std::string());
    for (int k = 0; k < IM_ARRAYSIZE(GROUP_TYPES); k++)
        if (t == GROUP_TYPES[k][0]) return k;
    return 0;
}

static bool guard_post(const json& g) {               // (one point, turned: a post, another group, an area)
    std::string k = g.value("kind", std::string());
    return k == "post" || k == "group" || k == "zone";
}
static bool guard_zone(const json& g) { return g.value("kind", std::string()) == "zone"; }
static V3 zone_size(const json& g) {
    if (g.contains("size") && g["size"].is_array() && g["size"].size() == 3) return crowd_pt(g["size"]);
    return V3(20, 20, 8);
}
static json& guard_place(json& g, int pt) { return guard_post(g) ? g["at"] : g["points"][pt]; }
static int guard_count(const json& g) { return guard_post(g) ? 1 : (int)g["points"].size(); }

// "" or what stops guards from building
static std::string guard_problem(json& g) {
    if (guard_post(g)) return "";
    int n = (int)g["points"].size();
    if (n < 2) return "a patrol needs at least 2 points";
    for (int k = 1; k < n; k++)
        if (length(crowd_pt(g["points"][k]) - crowd_pt(g["points"][k - 1])) < 1)
            return "point " + std::to_string(k + 1) + " is under 1 m from the one before";
    return "";
}

static V3 guard_ahead(float facing) {                 // the way a post's soldiers look (0: +Y)
    float a = facing * 0.0174533f;
    return V3(-std::sin(a), std::cos(a), 0);
}

void App::guard_press() {                             // a click with a guards' tool on
    V3 at;
    if (!mouse_hit(at)) { status = "Nothing there to stand on - click on the ground"; return; }
    auto& gs = edits.cur.map["guards"];
    if (crowd_pick == GUARD_ZONE) {
        gs.push_back({{"kind", "zone"}, {"at", crowd_json(at)}, {"facing", 0}, {"size", json::array({20, 20, 8})}});
        status = "Restricted area there, 20 x 20 m - its panel sizes and turns it";
        guard_cur = (int)gs.size() - 1;
        crowd_pick = -1;
    } else if (crowd_pick == GUARD_POST || crowd_pick == GUARD_GROUP) {
        float facing = 0;                             // (turned to Ezio's start)
        V3 start = edits.cur.map.contains("player_start") ? crowd_pt(edits.cur.map["player_start"]) : V3(0, 0, 0);
        V3 d = start - at;
        if (std::hypot(d.x, d.y) > 0.5f) facing = std::atan2(-d.x, d.y) * 57.29578f;
        if (crowd_pick == GUARD_GROUP) {
            gs.push_back({{"kind", "group"}, {"type", GROUP_TYPES[group_next][0]}, {"at", crowd_json(at)}, {"facing", std::round(facing)}});
            status = std::string(GROUP_TYPES[group_next][1]) + " there, turned to Ezio's start - the panel turns them";
        } else {
            gs.push_back({{"kind", "post"}, {"at", crowd_json(at)}, {"facing", std::round(facing)}, {"guards", 4}});
            status = "Post of 4 guards there, turned to Ezio's start - its panel turns it";
        }
        guard_cur = (int)gs.size() - 1;
        crowd_pick = -1;
    } else if (crowd_pick == GUARD_PATROL) {
        gs.push_back({{"kind", "patrol"}, {"points", json::array({crowd_json(at)})}, {"guards", 2}});
        guard_cur = (int)gs.size() - 1;
        crowd_pick = GUARD_MORE;
        status = "The patrol starts there - now click the points it walks, in order; Enter ends";
    } else {
        json* g = guard_of(GUARD0 - guard_cur);
        if (!g || guard_post(*g)) { crowd_pick = -1; return; }
        auto& points = (*g)["points"];
        if (length(at - crowd_pt(points.back())) < 1) { status = "Points have to be at least 1 m apart"; return; }
        points.push_back(crowd_json(at));
        status = std::to_string(points.size()) + " point(s) - Enter ends, Backspace drops the last one";
    }
    selection.clear();
    crowd_sel = true;
    crowd_sel_zone = GUARD0 - guard_cur;
    crowd_sel_pt = guard_count(gs[guard_cur]) - 1;
    edits.commit();
}

void App::guard_delete(int zone, int pt) {            // a patrol's point, or the whole post / patrol
    json* g = guard_of(zone);
    if (!g) return;
    if (!guard_post(*g) && pt >= 0 && pt < (int)(*g)["points"].size() && (*g)["points"].size() > 2) {
        (*g)["points"].erase((*g)["points"].begin() + pt);
        status = "Point removed (Ctrl+Z brings it back)";
    } else {
        json& gs = *guards();
        gs.erase(gs.begin() + (GUARD0 - zone));
        if (gs.empty()) edits.cur.map.erase("guards");
        guard_cur = 0;
        status = "Removed (Ctrl+Z brings it back)";
    }
    edits.commit();
}

void App::guard_handles(std::vector<CrowdHandle>& out) {
    json* gs = guards();
    if (!gs) return;
    for (int i = 0; i < (int)gs->size(); i++) {
        json& g = (*gs)[i];
        int n = guard_count(g);
        for (int k = 0; k < n; k++) {
            V3 p = crowd_pt(guard_place(g, k));
            out.push_back({GUARD0 - i, k, p, false});
            if (i == guard_cur && !guard_post(g) && k + 1 < n)
                out.push_back({GUARD0 - i, k + 1, (p + crowd_pt(g["points"][k + 1])) * 0.5f, true});
        }
    }
}

void App::guard_lines(std::vector<LineVert>& rl) {    // posts and the patrols' paths, on the ground
    json* gs = guards();
    if (!gs) return;
    for (int i = 0; i < (int)gs->size(); i++) {
        json& g = (*gs)[i];
        uint32_t col = guard_group(g) ? (i == guard_cur ? rgba(0.8f, 0.45f, 1) : rgba(0.65f, 0.4f, 0.85f, 0.7f))
                                      : i == guard_cur ? rgba(1, 0.25f, 0.2f) : rgba(0.8f, 0.3f, 0.25f, 0.7f);
        V3 up(0, 0, 0.15f);
        auto ring = [&](V3 c, float size) {
            for (int a = 0; a < 24; a++)
                for (int e = a; e < a + 2; e++) rl.push_back({c + up + V3(size * std::cos(e * 0.2618f), size * std::sin(e * 0.2618f), 0), col});
        };
        if (guard_zone(g)) {                          // (a box on the ground)
            V3 c = crowd_pt(g["at"]), ahead = guard_ahead(g.value("facing", 0.0f)), side(ahead.y, -ahead.x, 0), s = zone_size(g);
            uint32_t red = i == guard_cur ? rgba(1, 0.15f, 0.1f) : rgba(0.85f, 0.2f, 0.15f, 0.75f);
            V3 corner[4] = {c + side * (s.x / 2) + ahead * (s.y / 2), c - side * (s.x / 2) + ahead * (s.y / 2),
                            c - side * (s.x / 2) - ahead * (s.y / 2), c + side * (s.x / 2) - ahead * (s.y / 2)};
            for (int k = 0; k < 4; k++) {
                V3 a = corner[k], b = corner[(k + 1) % 4], h(0, 0, s.z);
                for (V3 q : {a + up, b + up, a + h, b + h, a + up, a + h}) rl.push_back({q, red});
            }
            continue;
        }
        if (guard_post(g)) {
            V3 c = crowd_pt(g["at"]), ahead = guard_ahead(g.value("facing", 0.0f)), side(ahead.y, -ahead.x, 0);
            ring(c, 2.2f);
            rl.push_back({c, col});
            rl.push_back({c + V3(0, 0, 4), col});
            V3 tip = c + up + ahead * 4.0f;           // (an arrow: where they look)
            for (V3 q : {c + up, tip, tip, tip - ahead * 1.2f + side * 0.7f, tip, tip - ahead * 1.2f - side * 0.7f}) rl.push_back({q, col});
            continue;
        }
        auto& points = g["points"];
        for (int k = 0; k < (int)points.size(); k++) {
            V3 c = crowd_pt(points[k]);
            ring(c, 0.8f);
            if (k) {
                rl.push_back({crowd_pt(points[k - 1]) + up, col});
                rl.push_back({c + up, col});
            }
        }
    }
}

std::string App::guard_label(const CrowdHandle& h, unsigned& col) {
    json* g = guard_of(h.zone);
    col = IM_COL32(255, 70, 55, 255);
    if (!g || h.mid) return "";
    std::string n = std::to_string(GUARD0 - h.zone + 1) + " ";
    if (guard_group(*g)) { col = IM_COL32(205, 115, 255, 255); return n + GROUP_TYPES[group_type(*g)][1]; }
    if (guard_zone(*g)) { col = IM_COL32(255, 45, 35, 255); return n + "Restricted area"; }
    std::string who = std::string(GUARD_TYPES[guard_type(*g)][1]) + " x";
    if (guard_post(*g)) return n + "Post, " + who + std::to_string((*g).value("guards", 4));
    return h.pt ? std::to_string(h.pt + 1) : n + "Patrol, " + who + std::to_string((*g).value("guards", 2));
}

void App::ui_guards() {                               // the Map panel's guards
    ImGui::SeparatorText("Guards and people");
    auto button = [&](const char* label, int tool, const char* tip) {
        bool on = crowd_pick == tool;
        if (on) ImGui::PushStyleColor(ImGuiCol_Button, ImVec4(0.85f, 0.42f, 0.12f, 1));
        if (ImGui::Button(label)) {
            crowd_pick = on ? -1 : tool;
            crowd_draft.clear();
            crowd_drag = false;
            if (!on) status = tool == GUARD_GROUP ? std::string("Click the ground where the ") + GROUP_TYPES[group_next][1] + " stand"
                            : tool == GUARD_POST ? "Click the ground where the guards stand"
                            : tool == GUARD_PATROL ? "Click the ground where the patrol starts"
                            : tool == GUARD_ZONE ? "Click the ground at the middle of the restricted area"
                                                   : "Click the next points of the patrol; Enter ends";
        }
        if (on) ImGui::PopStyleColor();
        if (ImGui::IsItemHovered()) ImGui::SetTooltip("%s", tip);
    };
    button("+ Post", GUARD_POST, "Then click the ground: Borgia soldiers standing there, turned to Ezio's start.\n"
                                 "In the game they come when Ezio is within 50 m. They warn him off, and fight.");
    ImGui::SameLine();
    button("+ Patrol", GUARD_PATROL, "Then click the ground: the points the soldiers walk, in order. Enter ends.\n"
                                     "In the game they come when Ezio is within 50 m.");
    ImGui::SameLine();
    button("+ Restricted area", GUARD_ZONE, "Then click the ground: the middle of an area where guards who see Ezio\n"
                                            "take him for a trespasser and come for him.");
    button("+ Group", GUARD_GROUP, "Then click the ground: the kind of people chosen beside it, turned to Ezio's start.");
    ImGui::SameLine();
    ImGui::SetNextItemWidth(-1);
    if (ImGui::BeginCombo("##groupnext", GROUP_TYPES[group_next][1])) {
        for (int k = 0; k < IM_ARRAYSIZE(GROUP_TYPES); k++) {
            if (ImGui::Selectable(GROUP_TYPES[k][1], k == group_next)) group_next = k;
            if (ImGui::IsItemHovered()) ImGui::SetTooltip("%s", GROUP_TYPES[k][2]);
        }
        ImGui::EndCombo();
    }
    json* gs = guards();
    if (!gs) return;
    if (guard_cur >= (int)gs->size() || guard_cur < 0) guard_cur = 0;
    if (!guard_post((*gs)[guard_cur])) {
        ImGui::SameLine();
        button("+ Points##guard", GUARD_MORE, "Then click the ground: more points after the chosen patrol's last one. Enter ends.");
    }
    ImGui::TextDisabled("In the viewport: drag the points, Delete removes one.");
    for (int i = 0; i < (int)gs->size(); i++) {
        json& g = (*gs)[i];
        std::string bad = guard_problem(g);
        V3 zs = zone_size(g);
        std::string t = guard_zone(g) ? std::to_string(i + 1) + ".  Restricted area, " + std::to_string((int)zs.x) + " x " +
                                            std::to_string((int)zs.y) + " m##guard" + std::to_string(i)
                      : guard_group(g) ? std::to_string(i + 1) + ".  " + GROUP_TYPES[group_type(g)][1] + "##guard" + std::to_string(i)
                      : std::to_string(i + 1) + ".  " + (guard_post(g) ? "Post" : "Patrol, " + std::to_string(g["points"].size()) + " points") +
                        ", " + std::to_string(g.value("guards", 2)) + " " + GUARD_TYPES[guard_type(g)][1] +
                        (g.value("respawn", true) ? "" : ", once") + "##guard" + std::to_string(i);
        if (!bad.empty()) ImGui::PushStyleColor(ImGuiCol_Text, ImVec4(1, 0.4f, 0.35f, 1));
        if (ImGui::Selectable(t.c_str(), i == guard_cur)) guard_cur = i;
        if (!bad.empty()) { ImGui::PopStyleColor(); if (ImGui::IsItemHovered()) ImGui::SetTooltip("It can't be built: %s.", bad.c_str()); }
    }
    ImGui::PushID("guard");
    json& g = (*gs)[guard_cur];
    if (guard_group(g)) {                             // (another group: what they are, and where they look)
        int type = group_type(g);
        ImGui::SetNextItemWidth(-110);
        if (ImGui::BeginCombo("Kind", GROUP_TYPES[type][1])) {
            for (int k = 0; k < IM_ARRAYSIZE(GROUP_TYPES); k++) {
                if (ImGui::Selectable(GROUP_TYPES[k][1], k == type) && k != type) { g["type"] = GROUP_TYPES[k][0]; edits.commit(); }
                if (ImGui::IsItemHovered()) ImGui::SetTooltip("%s", GROUP_TYPES[k][2]);
            }
            ImGui::EndCombo();
        }
        if (ImGui::IsItemHovered()) ImGui::SetTooltip("%s", GROUP_TYPES[type][2]);
    }
    int soldiers = g.value("guards", guard_post(g) ? 4 : 2);
    if (guard_zone(g)) {                              // (its size)
        V3 s = zone_size(g);
        bool changed = false;
        ImGui::SetNextItemWidth(-110);
        changed |= ImGui::SliderFloat("Width", &s.x, 2, 300, "%.0f m");
        if (ImGui::IsItemDeactivatedAfterEdit()) edits.commit();
        ImGui::SetNextItemWidth(-110);
        changed |= ImGui::SliderFloat("Depth", &s.y, 2, 300, "%.0f m");
        if (ImGui::IsItemDeactivatedAfterEdit()) edits.commit();
        ImGui::SetNextItemWidth(-110);
        changed |= ImGui::SliderFloat("Height", &s.z, 2, 100, "%.0f m");
        if (ImGui::IsItemDeactivatedAfterEdit()) edits.commit();
        if (ImGui::IsItemHovered()) ImGui::SetTooltip("From the point you clicked up: roofs above it are inside too.");
        if (changed) g["size"] = json::array({std::round(s.x), std::round(s.y), std::round(s.z)});
    }
    if (!guard_group(g) && !guard_zone(g)) {
    ImGui::SetNextItemWidth(-110);
    if (ImGui::SliderInt("Soldiers", &soldiers, 1, 4)) g["guards"] = soldiers;
    if (ImGui::IsItemDeactivatedAfterEdit()) edits.commit();
    if (soldier_combo(g, "Kind")) edits.commit();
    bool respawn = g.value("respawn", true);
    if (ImGui::Checkbox("Respawn", &respawn)) {
        if (respawn) g.erase("respawn"); else g["respawn"] = false;
        edits.commit();
    }
    if (ImGui::IsItemHovered())
        ImGui::SetTooltip("On: when Ezio goes more than 60 m away they go (even fighting or searching for him),\n"
                          "and new ones, calm, are back at their places when he is within 50 m again.\n"
                          "Off: once they have come they stay, wherever Ezio goes.");
    }
    if (guard_post(g)) {
        float facing = g.value("facing", 0.0f);
        ImGui::SetNextItemWidth(-110);
        if (ImGui::SliderFloat("Turned", &facing, -180, 180, "%.0f deg")) g["facing"] = std::round(facing);
        if (ImGui::IsItemDeactivatedAfterEdit()) edits.commit();
        if (ImGui::IsItemHovered()) ImGui::SetTooltip(guard_zone(g) ? "How the area is turned." : "Where they look: the arrow in the viewport.");
    } else {
        float walk = 0;
        for (int k = 1; k < (int)g["points"].size(); k++) walk += length(crowd_pt(g["points"][k]) - crowd_pt(g["points"][k - 1]));
        ImGui::TextDisabled("%.0f m long - to make a round, put the last point on the first", walk);
    }
    if (ImGui::Button("Show")) {
        V3 a = crowd_pt(guard_place(g, 0)), b = a;
        for (int k = 1; k < guard_count(g); k++) {
            V3 q = crowd_pt(guard_place(g, k));
            a = V3(std::min(a.x, q.x), std::min(a.y, q.y), std::min(a.z, q.z));
            b = V3(std::max(b.x, q.x), std::max(b.y, q.y), std::max(b.z, q.z));
        }
        float r = guard_zone(g) ? std::max(zone_size(g).x, zone_size(g).y) / 2 : 6;
        frame_box(a - V3(r, r, 0), b + V3(r, r, 2));
    }
    ImGui::SameLine();
    bool gone = ImGui::Button("Remove");
    if (!gone && ImGui::CollapsingHeader(guard_post(g) ? "Place (X/Y/Z)" : "Points (X/Y/Z)")) {
        for (int k = 0; k < guard_count(g); k++) {
            V3 p = crowd_pt(guard_place(g, k));
            ImGui::PushID(k);
            ImGui::SetNextItemWidth(-60);
            if (ImGui::InputFloat3("##pt", &p.x, "%.2f")) guard_place(g, k) = crowd_json(p);
            if (ImGui::IsItemDeactivatedAfterEdit()) edits.commit();
            if (!guard_post(g)) { ImGui::SameLine(); ImGui::Text("%d", k + 1); }
            ImGui::PopID();
        }
    }
    ImGui::PopID();
    if (gone) { crowd_sel = crowd_drag = false; guard_delete(GUARD0 - guard_cur, -1); }
}
