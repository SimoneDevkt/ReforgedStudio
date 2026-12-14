// Civilians on new Brotherhood maps, with the mouse: places where people stand and routes they walk, put down, dragged
// and removed in the viewport (handles over the scene), their number and kind in the Map panel. A group is an entry of
// the project's "crowd": the build's own fields (bounds, density, path...) and the editor's: "kind" ("spot": people round
// a point, "radius"; "route"; none: a zone by hand), "people". crowd_fit works out the first from the second.
// Included in main.cpp (struct App's members).

static const int RACE0 = -100;                        // the races' handles (race.inc)
static const int RACE_NEW = -7, RACE_MORE = -8;       // crowd_pick: the next click starts a race / adds a point
static const int KILL_NEW = -13;                      //   / starts a kill mission (race.inc: one of "races", "kind": "kill")
static const int KILL_WALK = -15;                     //   / adds a point to the chosen target's walk
static const int WALK = 1000;                         // a kill target's walk: handle "pt" target * WALK + its point
static int race_target = 1;                           // the kill target chosen in the Map panel (1...)
static bool race_has(json& r, int pt);
static const int GUARD0 = -1000;                      // the guards' handles (guard.inc)
static const int GUARD_POST = -9, GUARD_PATROL = -10, GUARD_MORE = -11;     // crowd_pick: a post / a patrol / its points
static const int GUARD_GROUP = -12;                                         //   / another group (guard.inc)
static const int GUARD_ZONE = -14;                                          //   / a restricted area (guard.inc)
static bool race_zone(int zone) { return zone <= RACE0 && zone > GUARD0; }
static json& race_place(json& r, int pt);
static json& guard_place(json& g, int pt);
static bool guard_post(const json& g);
static int guard_count(const json& g);

json* App::crowd_zones() {
    auto it = edits.cur.map.find("crowd");
    return it != edits.cur.map.end() && it->is_array() && !it->empty() ? &*it : nullptr;
}

static V3 crowd_pt(const json& p) { return V3(p[0].get<float>(), p[1].get<float>(), p[2].get<float>()); }
static json crowd_json(V3 p) { return json::array({p.x, p.y, p.z}); }
static V3 crowd_mid(const json& z) {
    V3 c(0, 0, 0);
    for (auto& p : z["path"]) c = c + crowd_pt(p);
    return c * (1.0f / z["path"].size());
}
static bool crowd_spot(const json& z) { return z.value("kind", std::string()) == "spot"; }
static float crowd_area(const json& z) {
    const auto& b = z["bounds"];
    return std::max(1.0f, (b[2].get<float>() - b[0].get<float>()) * (b[3].get<float>() - b[1].get<float>()));
}
static int crowd_people(const json& z) {
    return z.contains("people") ? z["people"].get<int>() : (int)std::lround(z["density"].get<float>() * crowd_area(z));
}
static int crowd_most(const json& z) { return std::max(1, (int)(crowd_area(z) * 0.5f)); }      // (density 0.5)

// the ground a group covers and its density, from its points and its number of people
static void crowd_fit(json& z) {
    const float edge = 255;
    std::string kind = z.value("kind", std::string());
    if (kind == "spot") {
        float r = std::clamp(z.value("radius", 3.0f), 2.0f, 15.0f);
        V3 c = crowd_mid(z);
        c.x = std::clamp(c.x, -edge + r, edge - r);
        c.y = std::clamp(c.y, -edge + r, edge - r);
        z["radius"] = r;
        z["path"] = json::array({crowd_json(c - V3(1.1f, 0, 0)), crowd_json(c + V3(1.1f, 0, 0))});
        z["bounds"] = json::array({c.x - r, c.y - r, c.x + r, c.y + r});
        z["closed"] = false;
        z["spawn_only"] = true;
    } else {
        float m = z.value("width", 2.5f) / 2 + 1.5f;
        float x0 = 1e9f, y0 = 1e9f, x1 = -1e9f, y1 = -1e9f;
        for (auto& p : z["path"]) {
            V3 q = crowd_pt(p);
            q.x = std::clamp(q.x, -edge + m, edge - m);
            q.y = std::clamp(q.y, -edge + m, edge - m);
            p = crowd_json(q);
            x0 = std::min(x0, q.x); y0 = std::min(y0, q.y); x1 = std::max(x1, q.x); y1 = std::max(y1, q.y);
        }
        x0 -= m; y0 -= m; x1 += m; y1 += m;
        if (kind != "route") {                        // (a zone by hand only grows, round its points)
            const auto& b = z["bounds"];
            x0 = std::min(x0 + m, b[0].get<float>()); y0 = std::min(y0 + m, b[1].get<float>());
            x1 = std::max(x1 - m, b[2].get<float>()); y1 = std::max(y1 - m, b[3].get<float>());
        }
        z["bounds"] = json::array({x0, y0, x1, y1});
    }
    if (z.contains("people")) z["density"] = std::min(0.5f, z["people"].get<int>() / crowd_area(z));
}

// "" or what stops a group from building
static std::string crowd_problem(const json& z) {
    const auto& path = z["path"];
    if (crowd_spot(z)) return "";
    bool closed = z.value("closed", true);
    for (size_t i = 0; i + (closed ? 0 : 1) < path.size(); i++) {
        V3 d = crowd_pt(path[(i + 1) % path.size()]) - crowd_pt(path[i]);
        d.z = 0;
        if (length(d) < 2) return "two points of it are under 2 m apart";
    }
    return "";
}

bool App::crowd_screen(V3 p, ImVec2& out) const {
    M4 v = view_m * proj_m;
    float x = p.x * v.m[0] + p.y * v.m[4] + p.z * v.m[8] + v.m[12];
    float y = p.x * v.m[1] + p.y * v.m[5] + p.z * v.m[9] + v.m[13];
    float w = p.x * v.m[3] + p.y * v.m[7] + p.z * v.m[11] + v.m[15];
    if (w <= 0.1f) return false;
    out = ImVec2(vp_pos.x + (x / w * 0.5f + 0.5f) * vp_size.x, vp_pos.y + (0.5f - y / w * 0.5f) * vp_size.y);
    return true;
}

std::vector<App::CrowdHandle> App::crowd_handles() {
    std::vector<CrowdHandle> out;
    if (edits.cur.map.contains("player_start")) out.push_back({-2, -1, crowd_pt(edits.cur.map["player_start"]), false});
    race_handles(out);
    guard_handles(out);
    json* zones = crowd_zones();
    if (!zones) return out;
    for (int i = 0; i < (int)zones->size(); i++) {
        const json& z = (*zones)[i];
        if (crowd_spot(z)) { out.push_back({i, -1, crowd_mid(z), false}); continue; }
        const auto& path = z["path"];
        for (int k = 0; k < (int)path.size(); k++) {
            out.push_back({i, k, crowd_pt(path[k]), false});
            if (i == crowd_zone && !z.value("spawn_only", false) && (z.value("closed", true) || k + 1 < (int)path.size()))
                out.push_back({i, k + 1, (crowd_pt(path[k]) + crowd_pt(path[(k + 1) % path.size()])) * 0.5f, true});
        }
    }
    return out;
}

void App::crowd_tool(int tool) {                      // -5: people standing, -6: a route; again: off
    crowd_pick = crowd_pick == tool ? -1 : tool;
    crowd_draft.clear();
    crowd_drag = false;
    if (crowd_pick == -5) status = "Click the ground where people should stand - one group a click; Esc ends";
    if (crowd_pick == -6) status = "Click the route's points - Enter ends it, a click on the first point closes it into a loop";
}

void App::crowd_finish(bool closed) {
    std::vector<V3> d;
    d.swap(crowd_draft);
    crowd_pick = -1;
    if (d.size() < (closed ? 3u : 2u)) { status = "A route needs at least 2 points (a loop 3)"; return; }
    json path = json::array();
    for (auto& p : d) path.push_back(crowd_json(p));
    json z = {{"kind", "route"}, {"people", 12}, {"density", 0.1}, {"closed", closed}, {"bidirectional", true}, {"width", 2.5f},
              {"rebuild", true}};                     // (the bare floor's own navigation has too few waypoints for a route)
    z["path"] = path;
    z["bounds"] = json::array({0.0f, 0.0f, 0.0f, 0.0f});
    crowd_fit(z);
    z["people"] = std::min(12, crowd_most(z));
    crowd_fit(z);
    auto& zones = edits.cur.map["crowd"];
    zones.push_back(z);
    crowd_zone = (int)zones.size() - 1;
    crowd_sel = true; crowd_sel_zone = crowd_zone; crowd_sel_pt = -1;
    edits.commit();
    status = "Route of " + std::to_string(d.size()) + " points - drag its points to move them; a small point between two adds one";
}

// a click in the viewport -> it was for the civilians
bool App::crowd_press() {
    if (!map_has_crowd() || scattering || sculpting || drawing_region || walking) return false;
    ImVec2 mp = ImGui::GetIO().MousePos;
    V3 at;
    auto near_to = [&](V3 p, float px) {
        ImVec2 s;
        return crowd_screen(p, s) && std::hypot(s.x - mp.x, s.y - mp.y) <= px;
    };
    if (crowd_pick == -6) {
        if (ImGui::IsMouseDoubleClicked(ImGuiMouseButton_Left) && crowd_draft.size() >= 2) { crowd_finish(false); return true; }
        if (crowd_draft.size() >= 3 && near_to(crowd_draft[0], 14)) { crowd_finish(true); return true; }
        if (!mouse_hit(at)) { status = "Nothing there to walk on - click on the ground"; return true; }
        if (!crowd_draft.empty()) {
            V3 d = at - crowd_draft.back();
            d.z = 0;
            if (length(d) < 2) { status = "Points have to be at least 2 m apart"; return true; }
        }
        crowd_draft.push_back(at);
        status = std::to_string(crowd_draft.size()) + " point(s) - Enter ends the route, a click on the first closes it, Backspace drops one";
        return true;
    }
    if (crowd_pick == -5) {
        if (!mouse_hit(at)) { status = "Nothing there to stand on - click on the ground"; return true; }
        json z = {{"kind", "spot"}, {"radius", 3.0f}, {"people", 4}, {"density", 0.1}};
        z["path"] = json::array({crowd_json(at)});
        crowd_fit(z);
        auto& zones = edits.cur.map["crowd"];
        zones.push_back(z);
        crowd_zone = (int)zones.size() - 1;
        crowd_sel = true; crowd_sel_zone = crowd_zone; crowd_sel_pt = -1;
        selection.clear();
        edits.commit();
        return true;
    }
    if (crowd_pick == RACE_NEW || crowd_pick == RACE_MORE || crowd_pick == KILL_NEW || crowd_pick == KILL_WALK) { race_press(); return true; }
    if (crowd_pick == GUARD_POST || crowd_pick == GUARD_PATROL || crowd_pick == GUARD_MORE || crowd_pick == GUARD_GROUP ||
        crowd_pick == GUARD_ZONE) { guard_press(); return true; }
    if (crowd_pick != -1) return false;
    const CrowdHandle* hit = nullptr;
    std::vector<CrowdHandle> hs = crowd_handles();
    for (auto& h : hs)
        if (near_to(h.p, h.mid ? 7.0f : 10.0f) && (!hit || hit->mid)) hit = &h;
    crowd_sel = hit != nullptr;
    if (!hit) return false;
    selection.clear();
    if (hit->zone >= 0) crowd_zone = hit->zone;
    crowd_sel_zone = hit->zone;
    crowd_sel_pt = hit->pt;
    crowd_drag = true;
    crowd_moved = false;
    if (race_zone(hit->zone)) race_cur = RACE0 - hit->zone;
    if (race_zone(hit->zone) && hit->pt > 0 && !hit->mid) race_target = hit->pt < WALK ? hit->pt : hit->pt / WALK;
    if (hit->zone <= GUARD0) guard_cur = GUARD0 - hit->zone;
    if (hit->mid && hit->zone <= GUARD0) {
        auto& points = (*guard_of(hit->zone))["points"];
        points.insert(points.begin() + hit->pt, crowd_json(hit->p));
        crowd_moved = true;
    } else if (hit->mid && race_zone(hit->zone)) {
        auto& points = (*race_of(hit->zone))["points"];
        points.insert(points.begin() + (hit->pt - 1), crowd_json(hit->p));
        crowd_moved = true;
    } else if (hit->mid) {
        auto& path = edits.cur.map["crowd"][hit->zone]["path"];
        path.insert(path.begin() + hit->pt, crowd_json(hit->p));
        crowd_moved = true;
    }
    return true;
}

void App::crowd_tick() {                              // a handle being dragged
    if (!crowd_drag) return;
    if (crowd_sel_zone <= GUARD0) {
        json* g = guard_of(crowd_sel_zone);
        if (!g || crowd_sel_pt < 0 || crowd_sel_pt >= guard_count(*g)) { crowd_drag = false; return; }
        V3 at;
        if (!ImGui::IsMouseDown(ImGuiMouseButton_Left)) {
            crowd_drag = false;
            if (crowd_moved) edits.commit();
        } else if (ImGui::IsMouseDragging(ImGuiMouseButton_Left, 4) && mouse_hit(at)) {
            crowd_moved = true;
            guard_place(*g, crowd_sel_pt) = crowd_json(at);
        }
        return;
    }
    if (race_zone(crowd_sel_zone)) {
        json* r = race_of(crowd_sel_zone);
        if (!r || !race_has(*r, crowd_sel_pt)) { crowd_drag = false; return; }
        V3 at;
        if (!ImGui::IsMouseDown(ImGuiMouseButton_Left)) {
            crowd_drag = false;
            if (crowd_moved) edits.commit();
        } else if (ImGui::IsMouseDragging(ImGuiMouseButton_Left, 4) && mouse_hit(at)) {
            crowd_moved = true;
            race_place(*r, crowd_sel_pt) = crowd_json(at);
        }
        return;
    }
    json* zones = crowd_zones();
    bool start = crowd_sel_zone == -2, ok = start ? edits.cur.map.contains("player_start")
                                                  : zones && crowd_sel_zone < (int)zones->size();
    if (ok && !start && crowd_sel_pt >= (int)(*zones)[crowd_sel_zone]["path"].size()) ok = false;
    if (!ok) { crowd_drag = false; return; }
    if (ImGui::IsMouseDown(ImGuiMouseButton_Left)) {
        V3 at;
        if (!ImGui::IsMouseDragging(ImGuiMouseButton_Left, 4) || !mouse_hit(at)) return;
        crowd_moved = true;
        if (start) { edits.cur.map["player_start"] = crowd_json(at); return; }
        json& z = (*zones)[crowd_sel_zone];
        if (crowd_sel_pt < 0) z["path"] = json::array({crowd_json(at)});
        else z["path"][crowd_sel_pt] = crowd_json(at);
        crowd_fit(z);
        return;
    }
    crowd_drag = false;
    if (!crowd_moved) return;
    if (!start) crowd_fit((*zones)[crowd_sel_zone]);
    edits.commit();
}

bool App::crowd_keys() {                              // -> the key was for the civilians
    if (!map_has_crowd()) return false;
    if (crowd_pick != -1 && ImGui::IsKeyPressed(ImGuiKey_Escape)) { crowd_pick = -1; crowd_draft.clear(); return true; }
    if (crowd_pick == -6) {
        if (ImGui::IsKeyPressed(ImGuiKey_Enter) || ImGui::IsKeyPressed(ImGuiKey_KeypadEnter)) { crowd_finish(false); return true; }
        if (ImGui::IsKeyPressed(ImGuiKey_Backspace)) { if (!crowd_draft.empty()) crowd_draft.pop_back(); return true; }
    }
    if (crowd_pick == GUARD_MORE) {
        if (ImGui::IsKeyPressed(ImGuiKey_Enter) || ImGui::IsKeyPressed(ImGuiKey_KeypadEnter)) { crowd_pick = -1; return true; }
        if (ImGui::IsKeyPressed(ImGuiKey_Backspace)) {
            json* g = guard_of(GUARD0 - guard_cur);
            if (g && !guard_post(*g) && (*g)["points"].size() > 1) { (*g)["points"].erase((*g)["points"].end() - 1); edits.commit(); }
            crowd_sel = false;
            return true;
        }
    }
    if (crowd_pick == KILL_WALK) {
        if (ImGui::IsKeyPressed(ImGuiKey_Enter) || ImGui::IsKeyPressed(ImGuiKey_KeypadEnter)) { crowd_pick = -1; return true; }
        if (ImGui::IsKeyPressed(ImGuiKey_Backspace)) {
            json* r = race_of(RACE0 - race_cur);
            if (r && r->contains("targets") && race_target <= (int)(*r)["targets"].size()) {
                auto& path = (*r)["targets"][race_target - 1]["path"];
                if (path.is_array() && !path.empty()) { path.erase(path.end() - 1); edits.commit(); }
            }
            crowd_sel = false;
            return true;
        }
    }
    if (crowd_pick == RACE_MORE) {
        if (ImGui::IsKeyPressed(ImGuiKey_Enter) || ImGui::IsKeyPressed(ImGuiKey_KeypadEnter)) { crowd_pick = -1; return true; }
        if (ImGui::IsKeyPressed(ImGuiKey_Backspace)) {
            json* r = race_of(RACE0 - race_cur);
            if (r && !(*r)["points"].empty()) race_delete(RACE0 - race_cur, (int)(*r)["points"].size());
            crowd_sel = false;
            return true;
        }
    }
    if (crowd_sel && selection.empty() && ImGui::IsKeyPressed(ImGuiKey_Delete)) { crowd_delete(); return true; }
    return false;
}

void App::crowd_delete() {                            // the chosen point, or the whole group
    crowd_sel = crowd_drag = false;
    if (crowd_sel_zone <= GUARD0) { guard_delete(crowd_sel_zone, crowd_sel_pt); return; }
    if (race_zone(crowd_sel_zone)) { race_delete(crowd_sel_zone, crowd_sel_pt); return; }
    if (crowd_sel_zone == -2) { edits.cur.map.erase("player_start"); edits.commit(); return; }
    json* zones = crowd_zones();
    if (!zones || crowd_sel_zone < 0 || crowd_sel_zone >= (int)zones->size()) return;
    json& z = (*zones)[crowd_sel_zone];
    if (crowd_sel_pt >= 0 && crowd_sel_pt < (int)z["path"].size() && z["path"].size() > (z.value("closed", true) ? 3u : 2u)) {
        z["path"].erase(z["path"].begin() + crowd_sel_pt);
        crowd_fit(z);
        status = "Point removed (Ctrl+Z brings it back)";
    } else {
        zones->erase(zones->begin() + crowd_sel_zone);
        if (zones->empty()) edits.cur.map.erase("crowd");
        crowd_zone = 0;
        status = "Civilians removed (Ctrl+Z brings them back)";
    }
    edits.commit();
}

void App::crowd_draw(ImDrawList* dl) {                // the handles, over the scene
    if (!map_has_crowd()) return;
    dl->PushClipRect(vp_pos, ImVec2(vp_pos.x + vp_size.x, vp_pos.y + vp_size.y), true);
    json* zones = crowd_zones();
    ImVec2 s, s2;
    for (auto& h : crowd_handles()) {
        if (!crowd_screen(h.p, s)) continue;
        const json* z = h.zone >= 0 ? &(*zones)[h.zone] : nullptr;
        bool sel = crowd_sel && crowd_sel_zone == h.zone && crowd_sel_pt == h.pt && !h.mid;
        ImU32 col = !z ? IM_COL32(240, 80, 240, 255) : z->value("spawn_only", false) ? IM_COL32(255, 155, 40, 255) : IM_COL32(60, 190, 255, 255);
        std::string t;
        if (race_zone(h.zone)) { unsigned rc = 0; t = race_label(h, rc); col = rc; }
        if (h.zone <= GUARD0) { unsigned gc = 0; t = guard_label(h, gc); col = gc; }
        dl->AddCircleFilled(s, h.mid ? 4.0f : 7.0f, h.mid ? (col & 0x00FFFFFF) | 0x90000000 : col);
        dl->AddCircle(s, h.mid ? 4.0f : 7.0f, sel ? IM_COL32(255, 255, 255, 255) : IM_COL32(0, 0, 0, 200), 0, sel ? 3.0f : 1.5f);
        if (h.zone == -2) t = "Ezio";
        else if (z && !h.mid && h.pt <= 0) t = std::to_string(crowd_people(*z)) + (z->value("spawn_only", false) ? " standing" : " walking");
        if (!t.empty()) {
            ImVec2 ts = ImGui::CalcTextSize(t.c_str());
            dl->AddRectFilled(ImVec2(s.x + 10, s.y - ts.y / 2 - 1), ImVec2(s.x + 16 + ts.x, s.y + ts.y / 2 + 1), IM_COL32(0, 0, 0, 170), 3);
            dl->AddText(ImVec2(s.x + 13, s.y - ts.y / 2), col, t.c_str());
        }
    }
    if (crowd_pick == -6)
        for (size_t i = 0; i < crowd_draft.size(); i++) {
            if (!crowd_screen(crowd_draft[i], s)) continue;
            bool more = i + 1 < crowd_draft.size();
            if (!more) s2 = ImGui::GetIO().MousePos;
            if (!more || crowd_screen(crowd_draft[i + 1], s2)) dl->AddLine(s, s2, IM_COL32(60, 190, 255, more ? 255 : 120), 2);
            dl->AddCircleFilled(s, i ? 5.0f : 8.0f, IM_COL32(60, 190, 255, 255));
        }
    dl->PopClipRect();
}

const json* App::navp_group(int group) const {
    if (navp.loaded && show_navp)
        for (auto& g : navp.groups)
            if (g.value("group", -1) == group) return &g;
    return nullptr;
}

void App::navp_tick() {                               // the preview made again when the map has changed
    if (!show_navp || !map_has_crowd() || navp.loading || !engine.running() || engine.busy()) return;
    double now = ImGui::GetTime();
    if (navp.moved) { navp.at = placement_point(); navp.moved = false; navp.key.clear(); navp.next = 0; }
    if (now < navp.next || ImGui::IsMouseDown(ImGuiMouseButton_Left)) return;
    navp.next = now + 1.5;
    json req = edits.request(false);
    req.erase("groups");
    std::string key = req.dump();
    if (key == navp.key) return;
    navp.key = key;
    navp.loading = true;
    std::string archive = scene->archive;
    engine.request("nav_preview", {{"archive", archive}, {"request", req}, {"at", {navp.at.x, navp.at.y}}},
                   [this, archive](bool ok, const json& r, const std::string& e) {
        navp.loading = false;
        if (!scene || scene->archive != archive) return;
        navp.error = ok ? "" : e;
        if (!ok) { add_log("navmesh preview: " + e); return; }
        navp.loaded = true;
        navp.tris.clear();
        navp.lines.clear();
        navp.cells = r.value("cells", 0);
        navp.groups = r.value("groups", json::array());
        const V3 up(0, 0, 0.12f);
        for (auto& t : r["tris"])
            for (int k = 0; k < 3; k++) {
                V3 p(t[3 * k], t[3 * k + 1], t[3 * k + 2]), q(t[3 * ((k + 1) % 3)], t[3 * ((k + 1) % 3) + 1], t[3 * ((k + 1) % 3) + 2]);
                navp.tris.push_back({p + up, rgba(0.1f, 0.7f, 1, 0.4f)});
                navp.lines.push_back({p + up, rgba(0.4f, 0.9f, 1, 0.22f)});
                navp.lines.push_back({q + up, rgba(0.3f, 0.85f, 1, 0.18f)});
            }
        for (const char* kind : {"walls", "drops"})
            for (auto& l : r[kind]) {
                uint32_t c = kind[0] == 'w' ? rgba(1, 0.25f, 0.25f, 0.95f) : rgba(1, 0.65f, 0.15f, 0.95f);
                navp.lines.push_back({V3(l[0], l[1], l[2]) + up, c});
                navp.lines.push_back({V3(l[3], l[4], l[5]) + up, c});
            }
        for (auto& g : navp.groups) {                 // a route the build changes: as it will be, in yellow
            auto path = g.value("path", json::array());
            size_t n = path.size();
            for (size_t k = 0; n > 1 && k + (g.value("closed", false) ? 0 : 1) < n; k++) {
                uint32_t c = rgba(1, 0.95f, 0.25f, 1);
                navp.lines.push_back({crowd_pt(path[k]) + V3(0, 0, 0.25f), c});
                navp.lines.push_back({crowd_pt(path[(k + 1) % n]) + V3(0, 0, 0.25f), c});
            }
        }
        status = "Navmesh shown: " + std::to_string(navp.tris.size() / 3) + " triangles in " + std::to_string(navp.cells) + " cell(s) of 32 m";
    });
}

void App::navp_draw() {
    if (!show_navp || !map_has_crowd() || !navp.loaded) return;
    renderer.draw_tris(navp.tris, false);
    renderer.draw_lines(navp.lines, false);
}

void App::ui_crowd() {                                // the Map panel's civilians
    ImGui::SeparatorText("Civilians");
    auto button = [&](const char* label, int tool, const char* tip) {
        bool on = crowd_pick == tool;
        if (on) ImGui::PushStyleColor(ImGuiCol_Button, ImVec4(0.85f, 0.42f, 0.12f, 1));
        if (ImGui::Button(label)) crowd_tool(tool);
        if (on) ImGui::PopStyleColor();
        if (ImGui::IsItemHovered()) ImGui::SetTooltip("%s", tip);
    };
    button("+ People standing", -5, "Then click the ground: one group of people a click. Esc ends.");
    ImGui::SameLine();
    button("+ People walking", -6, "Then click the points of their route. Enter ends it; a click on the first point closes it into a loop.");
    ImGui::TextDisabled("In the viewport: drag the points, Delete removes one.");
    if (ImGui::Checkbox("Show the navmesh (N)", &show_navp) && show_navp) navp.moved = true;
    if (ImGui::IsItemHovered()) ImGui::SetTooltip("Where people will be able to walk, round the groups and where the camera looks:\n"
                                                  "blue the ground, red its edges, orange drops, yellow a route the build changes.\n"
                                                  "Shift+N: round where the camera looks now.");
    if (show_navp) {
        if (navp.loading) { ImGui::SameLine(); ImGui::TextDisabled("working it out..."); }
        else if (!navp.error.empty()) { ImGui::SameLine(); ImGui::TextColored(ImVec4(1, 0.4f, 0.35f, 1), "failed"); if (ImGui::IsItemHovered()) ImGui::SetTooltip("%s", navp.error.c_str()); }
    }
    json* zs = crowd_zones();
    if (!zs) return;
    json& zones = *zs;
    if (crowd_zone >= (int)zones.size() || crowd_zone < 0) crowd_zone = 0;
    for (int i = 0; i < (int)zones.size(); i++) {
        const json& z = zones[i];
        bool still = z.value("spawn_only", false);
        std::string t = std::to_string(i + 1) + ".  " + std::to_string(crowd_people(z)) + (still ? " standing" : " walking");
        std::string bad = crowd_problem(z), will;
        if (const json* g = navp_group(i)) {
            if (bad.empty() && g->contains("error")) bad = (*g)["error"].get<std::string>();
            will = g->value("said", std::string());
        }
        if (!will.empty()) t += "  *";
        if (!bad.empty()) ImGui::PushStyleColor(ImGuiCol_Text, ImVec4(1, 0.4f, 0.35f, 1));
        if (ImGui::Selectable((t + "##crowd" + std::to_string(i)).c_str(), i == crowd_zone)) crowd_zone = i;
        if (!bad.empty()) { ImGui::PopStyleColor(); if (ImGui::IsItemHovered()) ImGui::SetTooltip("It can't be built: %s", bad.c_str()); }
        else if (!will.empty() && ImGui::IsItemHovered()) ImGui::SetTooltip("In the build, %s (the yellow line).", will.c_str());
    }
    ImGui::Separator();
    json& z = zones[crowd_zone];
    bool spot = crowd_spot(z), still = z.value("spawn_only", false);
    int people = crowd_people(z), most = crowd_most(z);
    bool changed = false;
    ImGui::SetNextItemWidth(-110);
    if (ImGui::SliderInt("People", &people, 0, std::max(most, people))) { z["people"] = std::min(people, most); crowd_fit(z); }
    if (ImGui::IsItemDeactivatedAfterEdit()) edits.commit();
    if (ImGui::IsItemHovered()) ImGui::SetTooltip("About: the game chooses how many appear, from how crowded the ground is.\n"
                                                  "At most one person every 2 square metres.");
    int does = still ? 0 : 1;
    ImGui::SetNextItemWidth(-110);
    if (ImGui::Combo("They", &does, "Stand still\0Walk\0")) {
        if (does == 1 && spot) {                      // a small loop round the spot, to be dragged into shape
            V3 c = crowd_mid(z);
            float r = std::max(3.0f, z.value("radius", 3.0f));
            z["kind"] = "route";
            z["path"] = json::array({crowd_json(c + V3(r, r, 0)), crowd_json(c + V3(-r, r, 0)), crowd_json(c + V3(-r, -r, 0)), crowd_json(c + V3(r, -r, 0))});
            z["closed"] = true;
            z["rebuild"] = true;
        }
        z["spawn_only"] = does == 0;
        changed = true;
    }
    static const char* kinds[][3] = {                 // (ac2editor/crowds.py: CHARACTER_SETS, PRESETS)
        {"mixed", "Pilgrims", "Country folk on the road, men and women (the VR room's own)."},
        {"women", "Pilgrims: women", "Country women on the road."},
        {"men", "Pilgrims: men", "Country men on the road."},
        {"farmers", "Farmers", "Farmers, men and women."},
        {"townsfolk", "Townsfolk", "Townsfolk and farmers, as on a small town's streets."},
        {"poor", "Poor", "The poor: Rome's Tiber district."},
        {"middle", "Middle class", "Shopkeepers and craftsmen: Rome's medieval streets."},
        {"rich", "Rich", "The well-off: Rome's Renaissance avenues."},
        {"city", "City (mixed)", "Rich, middle class and poor together, as on Rome's busy streets."},
        {"monks", "Monks", "Monks."},
        {"cardinals", "Cardinals", "Cardinals (Rome's: copied from Rome's archive)."},
        {"vatican", "Vatican", "Mostly cardinals, some of the rich: Rome's Vatican Avenue."},
    };
    std::string who = z.value("residents", std::string("mixed"));
    int w = 0;
    for (int k = 0; k < IM_ARRAYSIZE(kinds); k++)
        if (who == kinds[k][0]) w = k;
    ImGui::SetNextItemWidth(-110);
    if (ImGui::BeginCombo("Who", kinds[w][1])) {
        for (int k = 0; k < IM_ARRAYSIZE(kinds); k++) {
            if (ImGui::Selectable(kinds[k][1], k == w) && k != w) { z["residents"] = kinds[k][0]; changed = true; }
            if (ImGui::IsItemHovered()) ImGui::SetTooltip("%s", kinds[k][2]);
        }
        ImGui::EndCombo();
    }
    if (ImGui::IsItemHovered()) ImGui::SetTooltip("%s", kinds[w][2]);
    if (spot) {
        float r = z.value("radius", 3.0f);
        ImGui::SetNextItemWidth(-110);
        if (ImGui::SliderFloat("Spread", &r, 2, 15, "%.1f m")) { z["radius"] = r; crowd_fit(z); }
        if (ImGui::IsItemDeactivatedAfterEdit()) edits.commit();
    } else if (!still) {
        bool closed = z.value("closed", true), both = z.value("bidirectional", true);
        if (z["path"].size() >= 3 && ImGui::Checkbox("Loop", &closed)) { z["closed"] = closed; changed = true; }
        if (z["path"].size() >= 3) ImGui::SameLine();
        if (ImGui::Checkbox("Both ways", &both)) { z["bidirectional"] = both; changed = true; }
        float width = z.value("width", 2.5f);
        ImGui::SetNextItemWidth(-110);
        if (ImGui::SliderFloat("Path width", &width, 1, 8, "%.1f m")) { z["width"] = width; crowd_fit(z); }
        if (ImGui::IsItemDeactivatedAfterEdit()) edits.commit();
    }
    if (changed) { crowd_fit(z); edits.commit(); }
    if (ImGui::Button("Show##crowd")) {
        const auto& b = z["bounds"];
        float h = crowd_mid(z).z;
        frame_box(V3(b[0].get<float>(), b[1].get<float>(), h), V3(b[2].get<float>(), b[3].get<float>(), h + 2));
    }
    ImGui::SameLine();
    if (ImGui::Button("Duplicate")) {
        json c = z;
        float dx = c["bounds"][2].get<float>() - c["bounds"][0].get<float>() + 1;
        for (auto& p : c["path"]) p[0] = p[0].get<float>() + dx;
        c["bounds"][0] = c["bounds"][0].get<float>() + dx;
        c["bounds"][2] = c["bounds"][2].get<float>() + dx;
        crowd_fit(c);
        zones.push_back(c);
        crowd_zone = (int)zones.size() - 1;
        edits.commit();
        return;
    }
    ImGui::SameLine();
    if (ImGui::Button("Remove")) { crowd_sel_zone = crowd_zone; crowd_sel_pt = -1; crowd_delete(); return; }
    if (!spot && ImGui::CollapsingHeader("Points (X/Y/Z)")) {
        for (size_t i = 0; i < z["path"].size(); i++) {
            V3 p = crowd_pt(z["path"][i]);
            ImGui::PushID((int)i);
            ImGui::SetNextItemWidth(-40);
            if (ImGui::InputFloat3("##pt", &p.x, "%.2f")) z["path"][i] = crowd_json(p);
            if (ImGui::IsItemDeactivatedAfterEdit()) { crowd_fit(z); edits.commit(); }
            ImGui::SameLine();
            ImGui::Text("%zu", i + 1);
            ImGui::PopID();
        }
    }
}
