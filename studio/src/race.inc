// Checkpoint races on new Brotherhood maps, with the mouse: a start, then the points to run through before the time is
// over. An entry of the project's "races": "start", "points", "seconds", "radius", "won" / "lost" (the ids of two of
// the game's own phrases: it writes no others). The handles are the civilians' (crowd.inc): a race's "zone" there is
// RACE0 - its number, its "pt" 0 the start, 1... the points. Included in main.cpp (struct App's members).
// A kill mission ("kind": "kill", ac2editor/kills.py) is one of them too: its points the targets (1 to 8), "targets"
// each one's {"type" (guard.inc's GUARD_TYPES), "path" (the points he walks after his own; none: he stands)} in the
// points' order, "seconds" 0 for no time limit, "notoriety" (true: Ezio notorious while it runs), no "radius". A walk's
// handles are "pt" target * WALK + its point (crowd.inc). A target's "required" false: one of his guards, who comes and
// goes with the mission but needn't die (the kill's list - gold in Eagle Vision - is those who must). Both kinds of
// mission take an "icon": their start's on the map (START_ICONS; none: 1). A kill mission's "native" {"card", "decline"}:
// a mission of the game's own runs it (ac2editor/natives.py) - its briefing shows one of the game's cards (cards.inc),
// Accept / Decline, and its end the game's synchronization; installing the map makes DataPC.forge again.

struct RacePhrase { int id; const char* text; };
static const RacePhrase RACE_WON[] = {{0x4489A, "Race won."}, {0x4BBDE, "MISSION SUCCESSFUL"}, {0x45F44, "TRAINING COMPLETE"}, {0x4E182, "COMPLETE"}};
static const RacePhrase RACE_LOST[] = {{0x45E68, "DESYNCHRONIZED: Time expired."}, {0x45E5D, "DESYNCHRONIZED: Race lost."}, {0x4BBDF, "MISSION FAILED"}};
static const RacePhrase KILL_WON[] = {{0x48709, "STATUS: SUCCESS"}, {0x4BBDE, "MISSION SUCCESSFUL"}, {0x4E182, "COMPLETE"}};
static const RacePhrase KILL_LOST[] = {{0x45E68, "DESYNCHRONIZED: Time expired."}, {0x4BBDF, "MISSION FAILED"}};
static const int KILL_MAX = 8;
struct StartIcon { int id; const char* name; };
static const StartIcon START_ICONS[] = {       // (the game's map icons as Rome's coordinators use them: 71 for the
    {1, "Go there (default)"},                  //  courtesans' contracts' givers, 126 for Leonardo's...)
    {35, "Assassins' contract"}, {71, "Courtesans' mission"}, {84, "Thieves' mission"}, {196, "Mercenaries' mission"},
    {115, "Cristina's memory"}, {195, "Copernicus mission"}, {126, "Leonardo's machine"}, {49, "Fight club"},
    {65, "Borgia tower"}, {64, "Borgia captain"}, {23, "Chest"}, {75, "Borgia flag"}, {89, "Feather"}, {24, "Viewpoint"},
};
static bool kill_required(const json& r, int k) {     // whether target k must die (else he is one of the guards)
    if (!r.contains("targets") || !r["targets"].is_array() || k < 1 || k > (int)r["targets"].size()) return true;
    const json& t = r["targets"][k - 1];
    return !t.is_object() || t.value("required", true);
}
static bool soldier_combo(json& g, const char* label);         // (guard.inc)
static std::string guard_kind_name(const json& g);              // (guard.inc)
static bool race_kill(const json& r) { return r.value("kind", std::string()) == "kill"; }

json* App::races() {
    auto it = edits.cur.map.find("races");
    return it != edits.cur.map.end() && it->is_array() && !it->empty() ? &*it : nullptr;
}

json* App::race_of(int zone) {                        // a handle's race
    json* rs = races();
    int i = RACE0 - zone;
    return rs && race_zone(zone) && i < (int)rs->size() ? &(*rs)[i] : nullptr;
}

static json& kill_target(json& r, int k) {             // a kill target's own settings (made as needed)
    json& ts = r["targets"];
    if (!ts.is_array()) ts = json::array();
    while ((int)ts.size() < k) ts.push_back(json::object());
    if (!ts[k - 1].is_object()) ts[k - 1] = json::object();
    return ts[k - 1];
}
static json kill_path(const json& r, int k) {          // the points target k walks (empty: he stands)
    if (!r.contains("targets") || !r["targets"].is_array() || k < 1 || k > (int)r["targets"].size()) return json::array();
    const json& t = r["targets"][k - 1];
    return t.is_object() && t.contains("path") && t["path"].is_array() ? t["path"] : json::array();
}
static json& race_place(json& r, int pt) {
    if (pt >= WALK) return kill_target(r, pt / WALK)["path"][pt % WALK];
    return pt <= 0 ? r["start"] : r["points"][pt - 1];
}
static bool race_has(json& r, int pt) {
    if (pt >= WALK) return pt / WALK <= (int)r["points"].size() && pt % WALK < (int)kill_path(r, pt / WALK).size();
    return pt <= (int)r["points"].size();
}

// "" or what stops a race from building
static std::string race_problem(json& r) {
    int n = (int)r["points"].size();
    if (race_kill(r)) {
        if (n < 1) return "it needs at least 1 target";
        if (n > KILL_MAX) return "it has more than 8 targets";
        for (int k = 1; k <= n; k++) if (kill_required(r, k)) return "";
        return "at least one target must have to die";
    }
    if (n < 2) return "it needs at least 2 points after the start";
    float apart = 2 * r.value("radius", 3.0f);
    for (int k = 0; k < n; k++)
        if (length(crowd_pt(race_place(r, k + 1)) - crowd_pt(race_place(r, k))) < apart)
            return "point " + std::to_string(k + 1) + " is under " + std::to_string((int)std::ceil(apart)) + " m from the one before";
    return "";
}

void App::race_press() {                              // a click with a race's tool on
    V3 at;
    if (!mouse_hit(at)) { status = "Nothing there to stand on - click on the ground"; return; }
    if (crowd_pick == RACE_NEW) {
        auto& rs = edits.cur.map["races"];
        rs.push_back({{"start", crowd_json(at)}, {"points", json::array()}, {"seconds", 60}, {"radius", 3.0f},
                      {"won", RACE_WON[0].id}, {"lost", RACE_LOST[0].id}});
        race_cur = (int)rs.size() - 1;
        crowd_pick = RACE_MORE;
        status = "The start is there - now click the points to run through, in order; Enter ends";
    } else if (crowd_pick == KILL_NEW) {
        auto& rs = edits.cur.map["races"];
        rs.push_back({{"kind", "kill"}, {"start", crowd_json(at)}, {"points", json::array()}, {"seconds", 120},
                      {"won", KILL_WON[0].id}, {"lost", KILL_LOST[0].id}});
        race_cur = (int)rs.size() - 1;
        crowd_pick = RACE_MORE;
        status = "The start is there - now click where the targets stand (up to 8); Enter ends";
    } else if (crowd_pick == KILL_WALK) {
        json* r = race_of(RACE0 - race_cur);
        if (!r || !race_kill(*r) || race_target < 1 || race_target > (int)(*r)["points"].size()) { crowd_pick = -1; return; }
        json& path = kill_target(*r, race_target)["path"];
        if (!path.is_array()) path = json::array();
        V3 last = path.empty() ? crowd_pt((*r)["points"][race_target - 1]) : crowd_pt(path.back());
        if (length(at - last) < 1) { status = "Points have to be at least 1 m apart"; return; }
        path.push_back(crowd_json(at));
        status = "Target " + std::to_string(race_target) + " walks " + std::to_string(path.size()) +
                 " point(s) - Enter ends, Backspace drops the last one";
        selection.clear();
        crowd_sel = true;
        crowd_sel_zone = RACE0 - race_cur;
        crowd_sel_pt = race_target * WALK + (int)path.size() - 1;
        edits.commit();
        return;
    } else {
        json* r = race_of(RACE0 - race_cur);
        if (!r) { crowd_pick = -1; return; }
        if (race_kill(*r) && (int)(*r)["points"].size() >= KILL_MAX) { crowd_pick = -1; status = "That is 8 targets, the most"; return; }
        (*r)["points"].push_back(crowd_json(at));
        status = std::to_string((*r)["points"].size()) + (race_kill(*r) ? " target(s)" : " point(s)") +
                 " - Enter ends, Backspace drops the last one";
    }
    selection.clear();
    crowd_sel = true;
    crowd_sel_zone = RACE0 - race_cur;
    crowd_sel_pt = (int)(*race_of(crowd_sel_zone))["points"].size();
    edits.commit();
}

void App::race_delete(int zone, int pt) {             // a point, or (its start) the whole race
    json* r = race_of(zone);
    if (!r) return;
    if (pt >= WALK) {                                 // (a point of a target's walk)
        if (race_has(*r, pt)) {
            json& path = kill_target(*r, pt / WALK)["path"];
            path.erase(path.begin() + pt % WALK);
            status = "Point removed (Ctrl+Z brings it back)";
        }
    } else if (pt > 0 && pt <= (int)(*r)["points"].size()) {
        (*r)["points"].erase((*r)["points"].begin() + (pt - 1));
        if (r->contains("targets") && (*r)["targets"].is_array() && pt <= (int)(*r)["targets"].size())
            (*r)["targets"].erase((*r)["targets"].begin() + (pt - 1));      // (his own settings with him)
        status = "Point removed (Ctrl+Z brings it back)";
    } else {
        json& rs = *races();
        rs.erase(rs.begin() + (RACE0 - zone));
        if (rs.empty()) edits.cur.map.erase("races");
        race_cur = 0;
        status = "Mission removed (Ctrl+Z brings it back)";
    }
    edits.commit();
}

void App::race_handles(std::vector<CrowdHandle>& out) {
    json* rs = races();
    if (!rs) return;
    for (int i = 0; i < (int)rs->size(); i++) {
        json& r = (*rs)[i];
        int n = (int)r["points"].size();
        for (int k = 0; k <= n; k++) {
            V3 p = crowd_pt(race_place(r, k));
            out.push_back({RACE0 - i, k, p, false});
            if (i == race_cur && k < n && !race_kill(r)) out.push_back({RACE0 - i, k + 1, (p + crowd_pt(race_place(r, k + 1))) * 0.5f, true});
            if (k && race_kill(r)) {                  // (where the target walks)
                json path = kill_path(r, k);
                for (int j = 0; j < (int)path.size(); j++) out.push_back({RACE0 - i, k * WALK + j, crowd_pt(path[j]), false});
            }
        }
    }
}

void App::race_lines(std::vector<LineVert>& rl) {     // the course, on the ground
    json* rs = races();
    if (!rs) return;
    for (int i = 0; i < (int)rs->size(); i++) {
        json& r = (*rs)[i];
        bool kill = race_kill(r);
        float radius = kill ? 1.0f : r.value("radius", 3.0f);
        int n = (int)r["points"].size();
        uint32_t line = kill ? (i == race_cur ? rgba(1, 0.25f, 0.2f) : rgba(0.75f, 0.3f, 0.25f, 0.7f))
                             : i == race_cur ? rgba(1, 0.85f, 0.15f) : rgba(0.75f, 0.65f, 0.3f, 0.7f);
        uint32_t gold = i == race_cur ? rgba(1, 0.8f, 0.1f) : rgba(0.85f, 0.7f, 0.2f, 0.7f);
        for (int k = 0; k <= n; k++) {
            V3 c = crowd_pt(race_place(r, k)), up(0, 0, 0.15f);
            uint32_t col = !k ? rgba(0.3f, 1, 0.35f) : kill && kill_required(r, k) ? gold : line;
            float size = !k ? 1.55f : radius;
            for (int a = 0; a < 24; a++)
                for (int e = a; e < a + 2; e++) rl.push_back({c + up + V3(size * std::cos(e * 0.2618f), size * std::sin(e * 0.2618f), 0), col});
            rl.push_back({c, col});
            rl.push_back({c + V3(0, 0, 6), col});
            if (k && !kill) {
                rl.push_back({crowd_pt(race_place(r, k - 1)) + up, line});
                rl.push_back({c + up, line});
            }
            if (k && kill) {                          // (a target's walk: his place, then its points)
                json path = kill_path(r, k);
                V3 prev = c;
                for (auto& q : path) {
                    V3 p = crowd_pt(q);
                    rl.push_back({prev + up, line});
                    rl.push_back({p + up, line});
                    for (int a = 0; a < 24; a++)
                        for (int e = a; e < a + 2; e++) rl.push_back({p + up + V3(0.5f * std::cos(e * 0.2618f), 0.5f * std::sin(e * 0.2618f), 0), line});
                    prev = p;
                }
            }
        }
    }
}

std::string App::race_label(const CrowdHandle& h, unsigned& col) {
    json* r = race_of(h.zone);
    bool kill = r && race_kill(*r);
    col = !h.pt && r ? IM_COL32(80, 255, 90, 255) : !kill ? IM_COL32(255, 215, 40, 255)
        : h.pt < WALK && kill_required(*r, h.pt) ? IM_COL32(255, 200, 30, 255) : IM_COL32(255, 70, 55, 255);
    if (!r || h.mid) return "";
    std::string race = races()->size() > 1 ? std::string(kill ? "Kill " : "Race ") + std::to_string(RACE0 - h.zone + 1) + " " : "";
    if (kill) return !h.pt ? race + "Start" : h.pt >= WALK ? "" : (kill_required(*r, h.pt) ? "Target " : "Guard ") + std::to_string(h.pt);
    return !h.pt ? race + "Start" : h.pt == (int)(*r)["points"].size() ? "Finish" : std::to_string(h.pt);
}

void App::ui_race() {                                 // the Map panel's races
    ImGui::SeparatorText("Missions");
    auto button = [&](const char* label, int tool, const char* tip) {
        bool on = crowd_pick == tool;
        if (on) ImGui::PushStyleColor(ImGuiCol_Button, ImVec4(0.85f, 0.42f, 0.12f, 1));
        if (ImGui::Button(label)) {
            crowd_pick = on ? -1 : tool;
            crowd_draft.clear();
            crowd_drag = false;
            if (!on) status = tool == RACE_NEW ? "Click the ground where the race starts"
                            : tool == KILL_NEW ? "Click the ground where the mission starts"
                            : tool == KILL_WALK ? "Click the points the target walks, in order; Enter ends" : "Click the next points; Enter ends";
        }
        if (on) ImGui::PopStyleColor();
        if (ImGui::IsItemHovered()) ImGui::SetTooltip("%s", tip);
    };
    button("+ New race", RACE_NEW, "Then click the ground: first the start, then the points to run through, in order.\n"
                                   "Enter ends. In the game: walk into the start, then reach every point in time.");
    ImGui::SameLine();
    button("+ New kill", KILL_NEW, "Then click the ground: first the start, then where the targets stand (1 to 8).\n"
                                   "Enter ends. In the game: walk into the start, then kill every target in time.");
    json* rs = races();
    if (!rs) return;
    if (race_cur >= (int)rs->size() || race_cur < 0) race_cur = 0;
    bool kill = race_kill((*rs)[race_cur]);
    ImGui::SameLine();
    button(kill ? "+ Targets" : "+ Points", RACE_MORE, kill ? "Then click the ground: more targets for the chosen mission. Enter ends."
                                                            : "Then click the ground: more points after the chosen race's last one. Enter ends.");
    ImGui::TextDisabled("In the viewport: drag the points, Delete removes one.");
    for (int i = 0; i < (int)rs->size(); i++) {
        json& r = (*rs)[i];
        std::string bad = race_problem(r);
        int secs = (int)r.value("seconds", 60.0f);
        int must = 0;
        for (int k = 1; k <= (int)r["points"].size(); k++) must += kill_required(r, k);
        int escort = (int)r["points"].size() - must;
        std::string t = race_kill(r) ? std::to_string(i + 1) + ".  Kill " + std::to_string(must) + " target(s)" +
                                           (escort ? " among " + std::to_string(escort) + " guard(s)" : std::string()) + ", " +
                                           (secs ? std::to_string(secs) + " s" : std::string("no time limit")) + "##race" + std::to_string(i)
                                     : std::to_string(i + 1) + ".  Race, " + std::to_string(r["points"].size()) + " points, " +
                                           std::to_string(secs) + " s##race" + std::to_string(i);
        if (!bad.empty()) ImGui::PushStyleColor(ImGuiCol_Text, ImVec4(1, 0.4f, 0.35f, 1));
        if (ImGui::Selectable(t.c_str(), i == race_cur)) race_cur = i;
        if (!bad.empty()) { ImGui::PopStyleColor(); if (ImGui::IsItemHovered()) ImGui::SetTooltip("It can't be built: %s.", bad.c_str()); }
    }
    ImGui::PushID("race");
    json& r = (*rs)[race_cur];
    int n = (int)r["points"].size();
    kill = race_kill(r);
    if (!kill) {
        float course = 0;
        for (int k = 0; k < n; k++) course += length(crowd_pt(race_place(r, k + 1)) - crowd_pt(race_place(r, k)));
        ImGui::TextDisabled("%.0f m long", course);
    }
    int seconds = (int)r.value("seconds", 60.0f);
    ImGui::SetNextItemWidth(-110);
    if (ImGui::InputInt("Seconds", &seconds, 5, 30))
        r["seconds"] = kill ? (seconds <= 0 ? 0 : std::clamp(seconds, 10, 3600)) : std::clamp(seconds, 5, 3600);
    if (ImGui::IsItemDeactivatedAfterEdit()) edits.commit();
    if (kill && ImGui::IsItemHovered()) ImGui::SetTooltip("The time to kill them all; 0: no time limit.");
    if (kill) {
        if (r.contains("type")) {                     // (an older mission's one soldier for all: each target's now)
            for (int k = 1; k <= n; k++)
                if (!kill_target(r, k).contains("type") && r["type"] != "militia") kill_target(r, k)["type"] = r["type"];
            r.erase("type");
        }
        bool game = r.contains("native") && r["native"].is_object();
        if (ImGui::Checkbox("Game mission (popup)", &game)) {
            if (game) r["native"] = {{"card", KILL_CARDS[0].id}, {"decline", true}}; else r.erase("native");
            edits.commit();
        }
        if (ImGui::IsItemHovered()) ImGui::SetTooltip("A mission of the game's own runs it: walking into the start shows the game's\n"
                                                      "briefing (a card's title, text and image) with Accept / Decline, and the end\n"
                                                      "is the game's synchronization. Installing the map makes DataPC.forge again\n"
                                                      "(the game's mission list, one for every map: its original is kept).");
        if (game) {
            json& nat = r["native"];
            unsigned card = nat.value("card", KILL_CARDS[0].id);
            int at = 0;
            for (int k = 0; k < IM_ARRAYSIZE(KILL_CARDS); k++) if (KILL_CARDS[k].id == card) at = k;
            ImGui::SetNextItemWidth(-110);
            if (ImGui::BeginCombo("Popup", KILL_CARDS[at].name)) {
                for (int k = 0; k < IM_ARRAYSIZE(KILL_CARDS); k++) {
                    if (ImGui::Selectable(KILL_CARDS[k].name, k == at)) { nat["card"] = KILL_CARDS[k].id; edits.commit(); }
                    if (ImGui::IsItemHovered()) ImGui::SetTooltip("%s", KILL_CARDS[k].about);
                }
                ImGui::EndCombo();
            }
            if (ImGui::IsItemHovered()) ImGui::SetTooltip("The game's card the briefing shows (in the game's language):\n%s", KILL_CARDS[at].about);
            bool decline = nat.value("decline", true);
            if (ImGui::Checkbox("Can be declined", &decline)) { nat["decline"] = decline; edits.commit(); }
            if (ImGui::IsItemHovered()) ImGui::SetTooltip("Off: the briefing has only Accept.");
        }
        bool most = r.value("notoriety", false);
        if (ImGui::Checkbox("Notoriety at maximum while it runs", &most)) {
            if (most) r["notoriety"] = true; else r.erase("notoriety");
            edits.commit();
        }
        if (ImGui::IsItemHovered()) ImGui::SetTooltip("From the moment Ezio walks into the start until the mission ends,\n"
                                                      "he is notorious: the guards know him on sight.");
        ImGui::TextUnformatted("Targets");
        if (race_target < 1 || race_target > n) race_target = 1;
        for (int k = 1; k <= n; k++) {
            json path = kill_path(r, k);
            json& t = kill_target(r, k);
            bool must = kill_required(r, k);
            std::string row = std::to_string(k) + ".  " + guard_kind_name(t) + (path.empty() ? ", standing" :
                              ", walking " + std::to_string(path.size()) + " point(s)") + (must ? ", must die" : ", guard") +
                              "##target" + std::to_string(k);
            if (must) ImGui::PushStyleColor(ImGuiCol_Text, ImVec4(1, 0.8f, 0.2f, 1));
            if (ImGui::Selectable(row.c_str(), k == race_target)) race_target = k;
            if (must) ImGui::PopStyleColor();
        }
        if (n) {
            ImGui::PushID("target");
            json& t = kill_target(r, race_target);
            if (soldier_combo(t, "Soldier")) edits.commit();
            bool must = kill_required(r, race_target);
            if (ImGui::Checkbox("Must die", &must)) {
                if (must) t.erase("required"); else t["required"] = false;
                edits.commit();
            }
            if (ImGui::IsItemHovered()) ImGui::SetTooltip("On: the mission is won when every target that must die is dead\n"
                                                          "(golden in Eagle Vision). Off: one of their guards, who comes with\n"
                                                          "the mission but needn't be killed.");
            bool walking = crowd_pick == KILL_WALK;
            if (walking) ImGui::PushStyleColor(ImGuiCol_Button, ImVec4(0.85f, 0.42f, 0.12f, 1));
            if (ImGui::Button("+ Walk")) {
                crowd_pick = walking ? -1 : KILL_WALK;
                crowd_drag = false;
                if (!walking) status = "Click the points target " + std::to_string(race_target) + " walks, in order; Enter ends";
            }
            if (walking) ImGui::PopStyleColor();
            if (ImGui::IsItemHovered()) ImGui::SetTooltip("Then click the ground: the points this target walks after his own place,\n"
                                                          "in order (more after the last). To walk a round, put the last on his place.");
            if (!kill_path(r, race_target).empty()) {
                ImGui::SameLine();
                if (ImGui::Button("Stand still")) { t.erase("path"); edits.commit(); }
            }
            ImGui::PopID();
        }
    } else {
        float radius = r.value("radius", 3.0f);
        ImGui::SetNextItemWidth(-110);
        if (ImGui::SliderFloat("Point size", &radius, 1, 10, "%.1f m")) r["radius"] = radius;
        if (ImGui::IsItemDeactivatedAfterEdit()) edits.commit();
        if (ImGui::IsItemHovered()) ImGui::SetTooltip("How near a point Ezio has to come.");
    }
    {                                                 // (the start's icon on the map)
        int icon = r.value("icon", 1), at = 0;
        for (int k = 0; k < IM_ARRAYSIZE(START_ICONS); k++) if (START_ICONS[k].id == icon) at = k;
        ImGui::SetNextItemWidth(-110);
        if (ImGui::BeginCombo("Start's icon", START_ICONS[at].name)) {
            for (int k = 0; k < IM_ARRAYSIZE(START_ICONS); k++)
                if (ImGui::Selectable(START_ICONS[k].name, k == at)) {
                    if (START_ICONS[k].id == 1) r.erase("icon"); else r["icon"] = START_ICONS[k].id;
                    edits.commit();
                }
            ImGui::EndCombo();
        }
        if (ImGui::IsItemHovered()) ImGui::SetTooltip("The mark of the start on the map, one of the game's own\n"
                                                      "(named after what Rome uses it for).");
    }
    auto phrase = [&](const char* label, const char* key, const RacePhrase* list, int count) {
        int id = r.value(key, list[0].id), at = 0;
        for (int k = 0; k < count; k++) if (list[k].id == id) at = k;
        ImGui::SetNextItemWidth(-110);
        if (ImGui::BeginCombo(label, list[at].text)) {
            for (int k = 0; k < count; k++)
                if (ImGui::Selectable(list[k].text, k == at)) { r[key] = list[k].id; edits.commit(); }
            ImGui::EndCombo();
        }
        if (ImGui::IsItemHovered()) ImGui::SetTooltip("One of the game's own phrases, shown in the game's language.");
    };
    if (kill) {
        phrase("When won", "won", KILL_WON, IM_ARRAYSIZE(KILL_WON));
        if (r.value("seconds", 0.0f) > 0) phrase("When lost", "lost", KILL_LOST, IM_ARRAYSIZE(KILL_LOST));
    } else {
        phrase("When won", "won", RACE_WON, IM_ARRAYSIZE(RACE_WON));
        phrase("When lost", "lost", RACE_LOST, IM_ARRAYSIZE(RACE_LOST));
    }
    if (ImGui::Button("Show")) {
        V3 a = crowd_pt(r["start"]), b = a;
        for (auto& p : r["points"]) {
            V3 q = crowd_pt(p);
            a = V3(std::min(a.x, q.x), std::min(a.y, q.y), std::min(a.z, q.z));
            b = V3(std::max(b.x, q.x), std::max(b.y, q.y), std::max(b.z, q.z));
        }
        frame_box(a - V3(4, 4, 0), b + V3(4, 4, 2));
    }
    ImGui::SameLine();
    bool gone = ImGui::Button("Remove");
    if (!gone && ImGui::CollapsingHeader("Points (X/Y/Z)")) {
        for (int k = 0; k <= n; k++) {
            V3 p = crowd_pt(race_place(r, k));
            ImGui::PushID(k);
            ImGui::SetNextItemWidth(-60);
            if (ImGui::InputFloat3("##pt", &p.x, "%.2f")) race_place(r, k) = crowd_json(p);
            if (ImGui::IsItemDeactivatedAfterEdit()) edits.commit();
            ImGui::SameLine();
            if (!k) ImGui::TextUnformatted("start");
            else if (kill) ImGui::Text("target %d", k);
            else ImGui::Text("%d", k);
            ImGui::PopID();
        }
    }
    ImGui::PopID();
    if (gone) { crowd_sel = crowd_drag = false; race_delete(RACE0 - race_cur, 0); }
}
