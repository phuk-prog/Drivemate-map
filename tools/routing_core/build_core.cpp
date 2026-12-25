// build_core ROADS.sqlite OUT.dmcore
//
// Builds DriveMate's long-distance routing core: a contraction hierarchy over road segments.
//  - The graph is edge-based (a state is one direction of one segment between junctions), so every turn ban and the
//    no-U-turn rule of the road-pack engine hold exactly.
//  - Every arc carries the avoidable features it uses (motorway, toll, ferry, unpaved). A shortcut is only dropped
//    when another path is at least as short AND uses no feature the shortcut does not, so one hierarchy answers any
//    combination of the avoid options.
//  - A move from one segment to the next costs a little more the more awkward it is (see turnCost). This steers the
//    search only; the travel time reported to the driver is the roads' own.
// File layout: see DmCoreEngine.java.
//
// Small updates: --order writes the order the states were contracted in, and --follow OLD.dmcore OLD.order contracts
// the roads that were there before in that same order. The hierarchy then changes only near roads that changed, so the
// phone can be sent the difference (dm_core_delta in drivemate-app) instead of the whole file.
#include <sqlite3.h>
#include <algorithm>
#include <functional>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <queue>
#include <map>
#include <set>
#include <string>
#include <unordered_map>
#include <unordered_set>
#include <vector>
using std::vector;

static double now() { return std::chrono::duration<double>(std::chrono::steady_clock::now().time_since_epoch()).count(); }
static double began;
static void say(const std::string &s) { fprintf(stderr, "[%7.1fs] %s\n", now() - began, s.c_str()); fflush(stderr); }

static sqlite3 *db;
template <class F> static void rows(const char *sql, F f) {
    sqlite3_stmt *q;
    if (sqlite3_prepare_v2(db, sql, -1, &q, 0) != SQLITE_OK) { fprintf(stderr, "%s\n", sqlite3_errmsg(db)); exit(1); }
    int rc;
    while ((rc = sqlite3_step(q)) == SQLITE_ROW) f(q);
    if (rc != SQLITE_DONE) { fprintf(stderr, "%s\n", sqlite3_errmsg(db)); exit(1); }
    sqlite3_finalize(q);
}
static int64_t I(sqlite3_stmt *q, int i) { return sqlite3_column_int64(q, i); }
static double D(sqlite3_stmt *q, int i) { return sqlite3_column_double(q, i); }

struct Info { uint8_t avoid; float slow, factor; };
// dirs: 1 u->v, 2 v->u. mapUV: the way's mapped node order runs u->v (1), v->u (0); 2 if not known.
struct Link { uint32_t u, v, way; float metres, real, cost; uint8_t dirs, mapUV; };
struct Chain { uint32_t geom, n, way; uint32_t cost, real; uint8_t dirs, avoid, against; };   // against: stored order runs against the way's mapped order
struct Rule { uint32_t from, to; uint8_t policy; };
struct Arc { uint32_t to, w; int32_t mid; uint8_t flags; };

static vector<int64_t> nodeId;
static vector<int32_t> nodeLat, nodeLon;

static uint32_t nodeIndex(int64_t id) {
    auto it = std::lower_bound(nodeId.begin(), nodeId.end(), id);
    return it != nodeId.end() && *it == id ? (uint32_t)(it - nodeId.begin()) : UINT32_MAX;
}

// ---------------------------------------------------------------- turn costs, in search ms (UK: drive on the left)
// Across the oncoming traffic is dearer than with it; turning back on yourself dearest; leaving a street for a
// service road (car park, yard, access road) is charged so that it is not used to cut a corner.
static const uint32_t SLIGHT_MS = 1000, LEFT_MS = 2000, RIGHT_MS = 6000, BACK_MS = 150000, SERVICE_MS = 150000;
// A fork back onto a different street is a sharp corner, not a U-turn.
static const uint32_t SHARP_MS = 12000;
// A U-turn made as two turns through a short link already pays for the two turns; this makes it up to a U-turn.
static const uint32_t DOUBLE_BACK_MS = 140000;
// Going round through a few short roads to come straight back along the same street is the same manoeuvre.
static const uint32_t LOOP_LINKS = 4, LOOP_PIECES = 30, SLIP_GAP_METRES = 150;
static const double LOOP_METRES = 300, LOOP_GAP_METRES = 60;
// Waiting to board a ferry: a choosing cost, so a crossing is not taken to save a few minutes of driving.
static const uint32_t BOARD_MS = 600000;

static double heading(uint32_t a, uint32_t b) {
    double x = (nodeLon[b] - nodeLon[a]) * std::cos(nodeLat[a] * 1e-6 * M_PI / 180), y = nodeLat[b] - nodeLat[a];
    return std::atan2(x, y) * 180 / M_PI;   // degrees clockwise from north
}

static double flatMetres(uint32_t a, uint32_t b) {
    double x = (nodeLon[b] - nodeLon[a]) * std::cos(nodeLat[a] * 1e-6 * M_PI / 180), y = nodeLat[b] - nodeLat[a];
    return std::hypot(x, y) * 0.111195;
}

// prev -> at -> next, where "choice" says the driver could have gone another way here.
static uint32_t turnCost(uint32_t prev, uint32_t at, uint32_t next, bool choice, bool intoService, bool sameStreet, double sweep) {
    double turn = std::fmod(heading(at, next) - heading(prev, at) + 540, 360) - 180;   // positive: to the right
    uint32_t ms = intoService ? SERVICE_MS : 0;
    // A kink in the last metre at a flared mouth is not a U-turn: the roads must also point back over 25 m (sweep).
    if (sweep >= 135 && (std::fabs(turn) >= 175 || (std::fabs(turn) >= 145 && sameStreet))) ms += BACK_MS;
    else if (std::fabs(turn) >= 150) ms += SHARP_MS;
    else if (!choice && std::fabs(turn) < 100) return ms;   // a bend; a corner this sharp is slow with or without a choice
    else if (turn >= 60) ms += RIGHT_MS;
    else if (turn <= -60) ms += LEFT_MS;
    else if (std::fabs(turn) >= 30) ms += SLIGHT_MS;
    return ms;
}

// ---------------------------------------------------------------- contraction
static vector<vector<Arc>> out_, in_;     // remaining graph; in_[v] holds arcs x->v with .to = x
static vector<uint32_t> level_, deleted_, rank_;

struct Witness {
    vector<uint32_t> dist; vector<uint32_t> touched;
    typedef std::pair<uint32_t, uint32_t> P;
    vector<P> heap;
    void init(size_t n) { dist.assign(n, UINT32_MAX); }
    void run(uint32_t from, uint32_t skip, uint32_t limit, uint8_t allowed, int settle) {
        for (uint32_t t : touched) dist[t] = UINT32_MAX;
        touched.clear(); heap.clear();
        dist[from] = 0; touched.push_back(from); heap.push_back({0, from});
        while (!heap.empty() && settle > 0) {
            std::pop_heap(heap.begin(), heap.end(), std::greater<P>());
            P p = heap.back(); heap.pop_back();
            if (p.first > dist[p.second]) continue;
            if (p.first > limit) break;
            settle--;
            for (const Arc &a : out_[p.second]) {
                if (a.to == skip || (a.flags & ~allowed)) continue;
                uint64_t d = (uint64_t)p.first + a.w;
                if (d > limit || d >= dist[a.to]) continue;
                if (dist[a.to] == UINT32_MAX) touched.push_back(a.to);
                dist[a.to] = (uint32_t)d;
                heap.push_back({(uint32_t)d, a.to});
                std::push_heap(heap.begin(), heap.end(), std::greater<P>());
            }
        }
    }
} witness;

struct Short { uint32_t from, to, w; uint8_t flags; };

// Shortcuts needed if v is removed.
static void shortcuts(uint32_t v, vector<Short> &need, int settle) {
    need.clear();
    for (const Arc &i : in_[v]) {
        // one witness search per distinct flag set
        uint64_t done = 0;   // bit per flags value of the pair (64 values)
        for (const Arc &o0 : out_[v]) {
            uint8_t f = i.flags | o0.flags;
            if (done & (1ull << f)) continue;
            done |= 1ull << f;
            uint32_t limit = 0;
            for (const Arc &o : out_[v]) if ((uint8_t)(i.flags | o.flags) == f && o.to != i.to) limit = std::max(limit, i.w + o.w);
            if (!limit) continue;
            witness.run(i.to, v, limit, f, settle);
            for (const Arc &o : out_[v]) {
                if ((uint8_t)(i.flags | o.flags) != f || o.to == i.to) continue;
                if (witness.dist[o.to] > i.w + o.w) need.push_back({i.to, o.to, i.w + o.w, f});
            }
        }
    }
}

static int priority(uint32_t v, vector<Short> &buf) {
    shortcuts(v, buf, 40);
    int removed = (int)(out_[v].size() + in_[v].size());
    int degree = std::max(1, removed);
    return 8 * (int)buf.size() / degree * 4 + 2 * ((int)buf.size() - removed) + 2 * (int)deleted_[v] + 6 * (int)level_[v];
}

// Adds arc from->to unless one as good exists; drops the ones the new arc makes useless.
static void add(vector<Arc> &list, const Arc &a) {
    for (const Arc &b : list) if (b.to == a.to && b.w <= a.w && !(b.flags & ~a.flags)) return;
    size_t k = 0;
    for (size_t j = 0; j < list.size(); j++) {
        const Arc &b = list[j];
        if (b.to == a.to && a.w <= b.w && !(a.flags & ~b.flags)) continue;
        list[k++] = b;
    }
    list.resize(k);
    list.push_back(a);
}

// ---------------------------------------------------------------- following the order of an earlier build
// What a state is, whatever number a build gives it: where it starts, where it ends and the road it is on.
struct Name { int64_t from, to, way; };
static uint64_t mix(uint64_t h, uint64_t v) { h ^= v + 0x9e3779b97f4a7c15ull + (h << 6) + (h >> 2); return h * 0xff51afd7ed558ccdull; }
static uint64_t nameKey(const Name &n) { return mix(mix(mix(1, (uint64_t)n.from), (uint64_t)n.to), (uint64_t)n.way); }

struct Followed {
    vector<Name> name;        // per state
    vector<uint64_t> key;     // per state; a copy's key also says which moves it allows
    vector<uint32_t> rank;
};

static vector<uint8_t> whole(const char *path) {
    FILE *f = fopen(path, "rb");
    if (!f) { fprintf(stderr, "cannot read %s\n", path); exit(1); }
    fseek(f, 0, SEEK_END);
    vector<uint8_t> data(ftell(f));
    rewind(f);
    if (fread(data.data(), 1, data.size(), f) != data.size()) { fprintf(stderr, "cannot read %s\n", path); exit(1); }
    fclose(f);
    return data;
}

static uint64_t copyKey(uint64_t base, vector<uint64_t> &targets) {
    std::sort(targets.begin(), targets.end());
    uint64_t h = mix(2, base);
    for (uint64_t t : targets) h = mix(h, t);
    return h;
}

// The states of a published core (format 4) with the order it was built in.
static Followed followed(const char *corePath, const char *orderPath) {
    Followed out;
    FILE *f = fopen(corePath, "rb");
    if (!f) { fprintf(stderr, "cannot read %s\n", corePath); exit(1); }
    auto get = [&](void *to, size_t n) { if (fread(to, 1, n, f) != n) { fprintf(stderr, "old core is incomplete\n"); exit(1); } };
    auto skip = [&](uint64_t n) { fseeko(f, (off_t)n, SEEK_CUR); };
    char magic[8]; get(magic, 8);
    if (memcmp(magic, "DMCORE04", 8)) { fprintf(stderr, "only a format 4 core can be followed\n"); exit(1); }
    uint32_t h[12]; get(h, 48);
    uint64_t nc = h[0], np = h[1], nw = h[2], nf = h[3], nb = h[4], nx = h[8], ns = nc * 2 + nx;
    vector<uint32_t> seg((nc + 1) * 5), base(nx), first(ns + 1);
    get(seg.data(), seg.size() * 4);
    vector<int64_t> pointNode(np), ways(nw);
    for (uint64_t i = 0; i < np; i++) {
        uint8_t p[12]; get(p, 12);
        uint64_t lo; uint32_t hi; memcpy(&lo, p, 8); memcpy(&hi, p + 8, 4);
        pointNode[i] = (int64_t)((lo >> 48) | ((uint64_t)hi << 16));
    }
    get(ways.data(), nw * 8);
    if (nx) get(base.data(), nx * 4);
    skip(ns * 4);
    uint32_t parts; get(&parts, 4); skip((uint64_t)parts * 4);
    skip((ns + 1) * 4 + nf * 12);
    skip((ns + 1) * 4 + nb * 12);
    get(first.data(), (ns + 1) * 4);
    out.name.resize(ns); out.key.resize(ns);
    for (uint64_t c = 0; c < nc; c++) {
        int64_t a = pointNode[seg[c * 5]], b = pointNode[seg[(c + 1) * 5] - 1], w = ways[seg[c * 5 + 1]];
        out.name[c * 2] = {a, b, w}; out.name[c * 2 + 1] = {b, a, w};
        for (int d = 0; d < 2; d++) out.key[c * 2 + d] = nameKey(out.name[c * 2 + d]);
    }
    vector<uint32_t> moves((uint64_t)first[ns] * 2);
    get(moves.data(), moves.size() * 4);
    fclose(f);
    vector<uint64_t> targets;
    for (uint64_t i = 0; i < nx; i++) {
        uint64_t s = nc * 2 + i;
        targets.clear();
        for (uint32_t k = first[s]; k < first[s + 1]; k++) {
            uint32_t t = moves[k * 2];
            targets.push_back(out.key[t < nc * 2 ? t : base[t - nc * 2]] + (t < nc * 2 ? 0 : 1));
        }
        out.name[s] = out.name[base[i]];
        out.key[s] = copyKey(out.key[base[i]], targets);
    }
    vector<uint8_t> order = whole(orderPath);
    if (order.size() != 16 + ns * 4 || memcmp(order.data(), "DMORDER1", 8)) { fprintf(stderr, "the order is not this core's\n"); exit(1); }
    out.rank.resize(ns);
    memcpy(out.rank.data(), order.data() + 16, ns * 4);
    return out;
}

int main(int argc, char **argv) {
    bool format3 = false, usage = argc < 3;
    const char *orderOut = nullptr, *followCore = nullptr, *followOrder = nullptr;
    for (int i = 3; i < argc; i++) {
        std::string a = argv[i];
        if (a == "--format3") format3 = true;
        else if (a == "--order" && i + 1 < argc) orderOut = argv[++i];
        else if (a == "--follow" && i + 2 < argc) { followCore = argv[i + 1]; followOrder = argv[i + 2]; i += 2; }
        else usage = true;
    }
    if (usage) {
        fprintf(stderr, "usage: build_core ROADS.sqlite OUT.dmcore [--format3] [--order OUT.order] [--follow OLD.dmcore OLD.order]\n");
        return 2;
    }
    began = now();
    if (sqlite3_open_v2(argv[1], &db, SQLITE_OPEN_READONLY, 0) != SQLITE_OK) return 1;

    // ---------------- read the graph
    std::unordered_set<int64_t> blockedNode, blockedWay;
    rows("SELECT id FROM blocked", [&](sqlite3_stmt *q) { blockedNode.insert(I(q, 0)); });
    rows("SELECT id FROM blocked_ways", [&](sqlite3_stmt *q) { blockedWay.insert(I(q, 0)); });
    rows("SELECT id,lat,lon FROM nodes ORDER BY id", [&](sqlite3_stmt *q) {
        int64_t id = I(q, 0);
        nodeId.push_back(id);
        nodeLat.push_back((int32_t)llround(D(q, 1) * 1e6));
        nodeLon.push_back((int32_t)llround(D(q, 2) * 1e6));
    });
    std::unordered_set<int64_t> gatedNode;
    rows("SELECT id FROM gated", [&](sqlite3_stmt *q) { gatedNode.insert(I(q, 0)); });
    say("vertices " + std::to_string(nodeId.size()));
    vector<int64_t> wayId;
    vector<Info> wayInfo;
    std::unordered_map<int64_t, uint32_t> wayIndex;
    rows("SELECT way,avoid,slow_kmh,factor FROM wayinfo ORDER BY way", [&](sqlite3_stmt *q) {
        if (blockedWay.count(I(q, 0))) return;
        wayIndex[I(q, 0)] = wayId.size();
        wayId.push_back(I(q, 0));
        wayInfo.push_back({(uint8_t)I(q, 1), (float)D(q, 2), (float)D(q, 3)});
    });
    vector<char> ring(wayId.size(), 0);         // a roundabout
    rows("SELECT way,kind FROM rings", [&](sqlite3_stmt *q) {
        auto w = wayIndex.find(I(q, 0));
        if (w != wayIndex.end()) ring[w->second] = (char)I(q, 1);       // 1 roundabout, 2 slip road
    });
    // A road's name with the small differences mapping leaves in it ("St Mary's" and "St Marys") taken out.
    auto roadKey = [](const unsigned char *text) {
        std::string s;
        for (const char *c = (const char *)text; *c; c++)
            if (*c != '\'' && *c != '.' && *c != ' ' && !(c[0] == '\xE2' && c[1] == '\x80' && c[2])) s += (char)std::tolower((unsigned char)*c);
            else if (c[0] == '\xE2') c += 2;
        return std::hash<std::string>()(s);
    };
    vector<size_t> wayRef(wayId.size(), 0);     // the road number, 0: none
    rows("SELECT way,ref FROM refs", [&](sqlite3_stmt *q) {
        auto w = wayIndex.find(I(q, 0));
        if (w != wayIndex.end()) wayRef[w->second] = roadKey(sqlite3_column_text(q, 1));
    });
    vector<Link> links;
    links.reserve(53000000);
    vector<size_t> wayName(wayId.size(), 0);   // hash of the street name, 0: no name
    auto sameRoad = [&](uint32_t a, uint32_t b) {
        return (wayName[a] && wayName[a] == wayName[b]) || (wayRef[a] && wayRef[a] == wayRef[b]);
    };
    // Which way a link runs on the map. The map builder writes a two-way piece as the mapped-order edge then its
    // reverse (consecutive ids), and a one-way piece as one edge: in mapped order, unless the way is oneway=-1
    // (listed in reverse_ways by export.py). Without that table the order is not known.
    std::unordered_set<int64_t> reverseWay;
    bool mapOrderKnown = false;
    {
        sqlite3_stmt *t = nullptr;
        if (sqlite3_prepare_v2(db, "SELECT way FROM reverse_ways", -1, &t, nullptr) == SQLITE_OK) {
            mapOrderKnown = true;
            while (sqlite3_step(t) == SQLITE_ROW) reverseWay.insert(sqlite3_column_int64(t, 0));
        }
        sqlite3_finalize(t);
    }
    say(std::string("mapped road order ") + (mapOrderKnown ? "known" : "not known (no reverse_ways table)"));
    int64_t prevId = -2, prevSrc = -1, prevDst = -1, prevWay = -1;
    rows("SELECT src,dst,way,metres,seconds,name,id FROM edges ORDER BY id", [&](sqlite3_stmt *q) {
        int64_t id = I(q, 6), osmSrc = I(q, 0), osmDst = I(q, 1), osmWay = I(q, 2);
        // The second of a mirrored pair runs against the map; a lone edge runs with it unless its way is reversed.
        bool mirror = id == prevId + 1 && osmSrc == prevDst && osmDst == prevSrc && osmWay == prevWay;
        bool withMap = mirror ? false : !reverseWay.count(osmWay);
        prevId = id; prevSrc = osmSrc; prevDst = osmDst; prevWay = osmWay;
        auto w = wayIndex.find(I(q, 2));
        if (w == wayIndex.end()) return;
        uint32_t s = nodeIndex(I(q, 0)), d = nodeIndex(I(q, 1));
        if (s == UINT32_MAX || d == UINT32_MAX) return;
        const Info &in = wayInfo[w->second];
        const unsigned char *name = sqlite3_column_text(q, 5);
        if (name && *name) wayName[w->second] = roadKey(name);
        double m = D(q, 3), sec = D(q, 4);
        double cost = sec;
        if (in.slow > 0) cost = std::max(cost, m * 3.6 / in.slow);
        cost *= in.factor;
        // The map runs src->dst for a with-map edge, dst->src otherwise; in (u, v) terms that is u->v when...
        bool mapSrcToDst = withMap;
        uint8_t mapUV = !mapOrderKnown ? 2 : (uint8_t)((s < d) == mapSrcToDst ? 1 : 0);
        links.push_back({std::min(s, d), std::max(s, d), w->second, (float)m, (float)sec, (float)cost, (uint8_t)(s < d ? 1 : 2), mapUV});
    });
    std::sort(links.begin(), links.end(), [](const Link &a, const Link &b) {
        return a.u != b.u ? a.u < b.u : a.v != b.v ? a.v < b.v : a.way < b.way; });
    {
        size_t k = 0;
        for (size_t j = 0; j < links.size(); j++) {
            if (k && links[k - 1].u == links[j].u && links[k - 1].v == links[j].v && links[k - 1].way == links[j].way) {
                links[k - 1].dirs |= links[j].dirs;
                if (links[k - 1].mapUV == 2) links[k - 1].mapUV = links[j].mapUV;
            }
            else links[k++] = links[j];
        }
        links.resize(k);
    }
    say("road pieces " + std::to_string(links.size()));
    std::unordered_map<uint64_t, vector<Rule>> rules;    // by via vertex
    size_t ruleCount = 0;
    rows("SELECT via,from_way,to_way,policy FROM restrictions", [&](sqlite3_stmt *q) {
        uint32_t via = nodeIndex(I(q, 0));
        auto f = wayIndex.find(I(q, 1));
        if (via == UINT32_MAX || f == wayIndex.end()) return;
        auto t = wayIndex.find(I(q, 2));
        rules[via].push_back({f->second, t == wayIndex.end() ? UINT32_MAX : t->second, (uint8_t)I(q, 3)});
        ruleCount++;
    });
    // turn rules that run through connecting roads: from, the via roads, to
    struct Path { bool only; uint32_t to; vector<uint32_t> vias; uint32_t extra; double out; uint32_t back = UINT32_MAX; };   // out: heading it starts on; back: the exact way out that returns (extra only)
    auto apart = [](double a, double b) { return std::fabs(std::fmod(a - b + 540, 360) - 180); };   // extra: allowed, but dearer
    vector<Path> paths;
    std::unordered_map<uint32_t, vector<uint32_t>> pathsFrom;
    rows("SELECT only_to,from_way,vias,to_way FROM viaway", [&](sqlite3_stmt *q) {
        auto f = wayIndex.find(I(q, 1));
        if (f == wayIndex.end()) return;
        auto t = wayIndex.find(I(q, 3));
        Path path = {I(q, 0) != 0, t == wayIndex.end() ? UINT32_MAX : t->second, {}, 0};
        for (const char *c = (const char *)sqlite3_column_text(q, 2); c && *c;) {
            char *end;
            auto v = wayIndex.find(strtoll(c, &end, 10));
            if (v != wayIndex.end()) path.vias.push_back(v->second);
            c = *end ? end + 1 : end;
        }
        if (path.vias.empty()) return;   // no car can drive the connector
        pathsFrom[f->second].push_back(paths.size());
        paths.push_back(path);
    });
    sqlite3_close(db);
    say("turn rules through connectors " + std::to_string(paths.size()));
    say("turn rules " + std::to_string(ruleCount));

    // ---------------- segments between junctions
    size_t nv = nodeId.size();
    vector<uint32_t> first(nv + 1, 0), adj(links.size() * 2);
    for (const Link &l : links) { first[l.u + 1]++; first[l.v + 1]++; }
    for (size_t i = 0; i < nv; i++) first[i + 1] += first[i];
    {
        vector<uint32_t> at(first.begin(), first.end() - 1);
        for (size_t j = 0; j < links.size(); j++) { adj[at[links[j].u]++] = j; adj[at[links[j].v]++] = j; }
    }
    auto other = [&](uint32_t link, uint32_t v) { return links[link].u == v ? links[link].v : links[link].u; };
    auto forwardFrom = [&](uint32_t link, uint32_t v) -> uint8_t {   // bit 1: travel away from v allowed, bit 2: towards v
        uint8_t d = links[link].dirs;
        if (links[link].u == v) return d;
        return (uint8_t)(((d & 1) << 1) | ((d & 2) >> 1));
    };
    auto junction = [&](uint32_t v) {
        if (first[v + 1] - first[v] != 2 || rules.count(v) || blockedNode.count(nodeId[v])) return true;
        uint32_t a = adj[first[v]], b = adj[first[v] + 1];
        if (links[a].way != links[b].way || other(a, v) == other(b, v)) return true;
        uint8_t da = forwardFrom(a, v), db_ = forwardFrom(b, v);
        uint8_t through = (uint8_t)(((da & 1) << 1) | ((da & 2) >> 1));   // what b must offer to continue
        return through != db_;
    };
    vector<Chain> chains;
    vector<uint32_t> geom;
    vector<float> geomFrac;
    vector<char> used(links.size(), 0);
    auto walk = [&](uint32_t start, uint32_t link) {
        Chain c;
        c.geom = geom.size(); c.way = links[link].way; c.dirs = forwardFrom(link, start);
        // Stored from start: against the map when the first link's mapped order runs towards start.
        c.against = links[link].mapUV == 2 ? 0 : (uint8_t)((links[link].u == start) != (links[link].mapUV == 1));
        c.avoid = wayInfo[c.way].avoid;
        double cost = 0, real = 0;
        uint32_t v = start;
        geom.push_back(v);
        for (;;) {
            used[link] = 1;
            cost += links[link].cost; real += links[link].real;
            v = other(link, v);
            geom.push_back(v);
            if (v == start || junction(v)) break;
            uint32_t next = adj[first[v]] == link ? adj[first[v] + 1] : adj[first[v]];
            if (used[next]) break;
            link = next;
        }
        c.n = geom.size() - c.geom;
        for (uint32_t k = c.geom; k < geom.size(); k++) if (gatedNode.count(nodeId[geom[k]])) c.avoid |= 16;
        c.cost = (uint32_t)std::max(1.0, std::round(cost * 1000));
        c.real = (uint32_t)std::max(1.0, std::round(real * 1000));
        chains.push_back(c);
    };
    for (uint32_t v = 0; v < nv; v++) {
        if (!junction(v)) continue;
        for (uint32_t k = first[v]; k < first[v + 1]; k++) if (!used[adj[k]]) walk(v, adj[k]);
    }
    for (size_t j = 0; j < links.size(); j++) if (!used[j]) walk(links[j].u, j);   // rings with no junction
    size_t nc = chains.size(), ns = nc * 2;
    say("segments " + std::to_string(nc) + ", geometry points " + std::to_string(geom.size()));
    links.clear(); links.shrink_to_fit(); adj.clear(); adj.shrink_to_fit(); used.clear(); used.shrink_to_fit();

    // ---------------- which segment may follow which
    auto allowedDir = [&](uint32_t s) { return (chains[s >> 1].dirs >> (s & 1)) & 1; };
    auto vertex = [&](uint32_t s, uint32_t k) {   // k-th vertex in travel order
        const Chain &c = chains[s >> 1];
        return geom[c.geom + ((s & 1) ? c.n - 1 - k : k)];
    };
    std::fill(first.begin(), first.end(), 0);
    for (uint32_t s = 0; s < ns; s++) if (allowedDir(s)) first[vertex(s, 0) + 1]++;
    for (size_t i = 0; i < nv; i++) first[i + 1] += first[i];
    vector<uint32_t> leaving(first[nv]);
    {
        vector<uint32_t> at(first.begin(), first.end() - 1);
        for (uint32_t s = 0; s < ns; s++) if (allowedDir(s)) leaving[at[vertex(s, 0)]++] = s;
    }
    // Which way a road is going, judged over its first or last 25 m: one short kink at a mouth says nothing.
    auto goingOut = [&](uint32_t s) {
        const Chain &c = chains[s >> 1];
        uint32_t k = 1; double run = flatMetres(vertex(s, 0), vertex(s, 1));
        while (run < 25 && k + 1 < c.n) { run += flatMetres(vertex(s, k), vertex(s, k + 1)); k++; }
        return heading(vertex(s, 0), vertex(s, k));
    };
    auto comingIn = [&](uint32_t s) {
        const Chain &c = chains[s >> 1];
        uint32_t k = c.n - 2; double run = flatMetres(vertex(s, k), vertex(s, c.n - 1));
        while (run < 25 && k > 0) { run += flatMetres(vertex(s, k - 1), vertex(s, k)); k--; }
        return heading(vertex(s, k), vertex(s, c.n - 1));
    };
    out_.resize(ns); in_.resize(ns);
    size_t arcs = 0, banned = 0;
    for (uint32_t a = 0; a < ns; a++) {
        if (!allowedDir(a)) continue;
        const Chain &ca = chains[a >> 1];
        uint32_t x = vertex(a, ca.n - 1), prev = vertex(a, ca.n - 2);
        auto r = rules.find(x);
        // A barrier: a journey may start or end there, but nothing drives through it.
        if (blockedNode.count(nodeId[x])) continue;
        for (uint32_t k = first[x]; k < first[x + 1]; k++) {
            uint32_t b = leaving[k];
            const Chain &cb = chains[b >> 1];
            uint32_t next = vertex(b, 1);
            // LocalRoutingPilot.allowed, unchanged
            bool only = false, matched = false, explicitU = false, no = false;
            if (r != rules.end()) for (const Rule &rule : r->second) {
                if (rule.from != ca.way) continue;
                if (rule.policy == 1 && rule.to == cb.way) no = true;
                if (rule.policy == 3 && rule.to == cb.way && next == prev) no = true;
                if (rule.policy == 2 || rule.policy == 4) {
                    only = true;
                    if (rule.to == cb.way && (rule.policy == 2 || next == prev)) { matched = true; if (rule.policy == 4) explicitU = true; }
                }
            }
            if (no || (only && !matched) || (next == prev && !explicitU)) { banned++; continue; }
            if (a == b) continue;
            // A private turning is not a choice for traffic on a public road.
            int ahead = 0;
            for (uint32_t j = first[x]; j < first[x + 1]; j++) ahead += (ca.avoid & 32) || !(chains[leaving[j] >> 1].avoid & 32);
            bool choice = ahead > 2;
            bool intoService = wayInfo[cb.way].slow == 15 && wayInfo[ca.way].slow != 15;
            uint32_t boarding = (cb.avoid & 4) && !(ca.avoid & 4) ? BOARD_MS : 0;
            Arc f = {b, cb.cost + turnCost(prev, x, next, choice, intoService, sameRoad(ca.way, cb.way), apart(comingIn(a), goingOut(b))) + boarding, -1, (uint8_t)(cb.avoid & 63)};   // 64 (a private road proper) stays on the segment
            add(out_[a], f);
        }
    }
    // A search that is part way along a banned path is in a copy of the segment, which offers only the legal moves.
    vector<uint32_t> baseOf;                      // for the copies: state ns + i stands on segment direction baseOf[i]
    {
        auto wayOf = [&](uint32_t s) { return chains[s >> 1].way; };
        auto entries = [&](uint32_t a, uint32_t b, vector<uint32_t> &active) {   // rules that start with a -> b
            auto it = pathsFrom.find(wayOf(a));
            if (it == pathsFrom.end()) return;
            for (uint32_t p : it->second)
                if (std::count(paths[p].vias.begin(), paths[p].vias.end(), wayOf(b)) && wayOf(a) != wayOf(b)) {
                    // A dearer path is one particular way round: the same roads driven another way are not it.
                    if (paths[p].extra && apart(comingIn(a), paths[p].out) > 20) continue;
                    active.push_back(p);
                }
        };
        std::map<std::pair<uint32_t, vector<uint32_t>>, uint32_t> copies;
        vector<std::pair<uint32_t, vector<uint32_t>>> keys;
        auto copy = [&](uint32_t base, vector<uint32_t> &active) {
            std::sort(active.begin(), active.end());
            active.erase(std::unique(active.begin(), active.end()), active.end());
            auto made = copies.insert({{base, active}, (uint32_t)(ns + keys.size())});
            if (made.second) keys.push_back(made.first->first);
            return made.first->second;
        };
        struct Redirect { uint32_t from, was, now; };
        vector<Redirect> redirects;
        vector<uint32_t> active;
        auto oneway = [&](uint32_t s) { return (chains[s >> 1].dirs & 3) != 3; };
        // Doubling back through a gap in the central reservation is two ordinary turns, but the driver feels one
        // U-turn: one one-way road, a short link, and straight back down the other side costs the same as a U-turn.
        {
            size_t made = 0;
            std::set<std::pair<std::pair<uint32_t, uint32_t>, std::pair<uint32_t, int>>> seen;
            for (uint32_t a = 0; a < ns; a++) {
                if (!allowedDir(a) || !oneway(a) || ring[chains[a >> 1].way] == 1) continue;
                const Chain &ca = chains[a >> 1];
                for (const Arc &m : out_[a]) {
                    const Chain &link = chains[m.to >> 1];
                    if (link.way == ca.way) continue;
                    double metres = 0;
                    for (uint32_t k = 1; k < link.n && metres <= 40; k++) metres += flatMetres(vertex(m.to, k - 1), vertex(m.to, k));
                    if (metres > 40) continue;
                    for (const Arc &n : out_[m.to]) {
                        const Chain &cb = chains[n.to >> 1];
                        if (!oneway(n.to) || cb.way == link.way || cb.way == ca.way || ring[cb.way] == 1 || !sameRoad(ca.way, cb.way)) continue;
                        double out = comingIn(a), turn = std::fmod(goingOut(n.to) - out + 540, 360) - 180;
                        if (std::fabs(turn) < 145 || !seen.insert({{ca.way, link.way}, {cb.way, (int)std::lround(out / 20)}}).second) continue;
                        pathsFrom[ca.way].push_back(paths.size());
                        paths.push_back({false, cb.way, {link.way}, DOUBLE_BACK_MS, out});
                        made++;
                    }
                }
            }
            say("double-backs through a gap " + std::to_string(made));
            made = 0;
            vector<uint32_t> via;
            for (uint32_t a = 0; a < ns; a++) {
                if (!allowedDir(a)) continue;
                const Chain &ca = chains[a >> 1];
                // A roundabout often carries the through road's number: leaving it by that road is not turning round.
                if (ring[ca.way] == 1 || (!wayName[ca.way] && !wayRef[ca.way])) continue;
                uint32_t corner = vertex(a, ca.n - 1);
                double out = comingIn(a);
                std::function<void(uint32_t, double)> on = [&](uint32_t s, double sofar) {
                    for (const Arc &n : out_[s]) {
                        const Chain &cb = chains[n.to >> 1];
                        double turn = std::fmod(goingOut(n.to) - out + 540, 360) - 180;
                        bool slips = false;
                        for (uint32_t w : via) slips = slips || ring[w] == 2;
                        // Coming out where the approach began is turning round, whatever the angles at a flared mouth say.
                        const Chain &first = chains[a >> 1];
                        bool returns = nodeId[vertex(n.to, cb.n - 1)] == nodeId[vertex(a, 0)] && first.n > 1;
                        if (!via.empty() && !ring[cb.way] && sameRoad(ca.way, cb.way) && (std::fabs(turn) >= 145 || returns)
                                && flatMetres(corner, vertex(n.to, 0)) <= (slips ? SLIP_GAP_METRES : LOOP_GAP_METRES)
                                && !std::count(via.begin(), via.end(), cb.way)) {
                            vector<uint32_t> ways = via;
                            std::sort(ways.begin(), ways.end());
                            ways.erase(std::unique(ways.begin(), ways.end()), ways.end());
                            bool known = false;
                            for (uint32_t p : pathsFrom[ca.way]) known = known || (paths[p].to == cb.way && paths[p].extra && apart(paths[p].out, out) <= 20);
                            if (!known) {
                                pathsFrom[ca.way].push_back(paths.size());
                                paths.push_back({false, cb.way, ways, DOUBLE_BACK_MS, out, returns ? n.to : UINT32_MAX});
                                made++;
                            }
                        }
                        // A way round runs on a roundabout or on one-way pieces of other streets. A big
                        // roundabout is cut into many pieces, so the limit is on roads, not pieces.
                        // Turning at a roundabout is the normal, lawful way to come back, so it is never charged.
                        if (!oneway(n.to) || via.size() >= LOOP_PIECES || cb.way == ca.way || ring[cb.way] == 1
                                || sameRoad(ca.way, cb.way)) continue;
                        if (!std::count(via.begin(), via.end(), cb.way)) {
                            std::set<uint32_t> roads;
                            roads.insert(via.begin(), via.end());
                            if (roads.size() >= LOOP_LINKS) continue;
                        }
                        double length = sofar;
                        for (uint32_t k = 1; k < cb.n && length <= LOOP_METRES; k++)
                            length += flatMetres(vertex(n.to, k - 1), vertex(n.to, k));
                        if (length > LOOP_METRES) continue;
                        via.push_back(cb.way);
                        on(n.to, length);
                        via.pop_back();
                    }
                };
                on(a, 0);
            }
            say("double-backs round a short loop " + std::to_string(made));
        }
        for (uint32_t a = 0; a < ns; a++) {
            if (!pathsFrom.count(chains[a >> 1].way)) continue;
            for (const Arc &m : out_[a]) {
                active.clear();
                entries(a, m.to, active);
                if (!active.empty()) redirects.push_back({a, m.to, copy(m.to, active)});
            }
        }
        vector<vector<Arc>> moves;
        for (size_t i = 0; i < keys.size(); i++) {
            uint32_t base = keys[i].first;
            vector<uint32_t> here = keys[i].second;
            moves.emplace_back();
            for (const Arc &m : out_[base]) {
                uint32_t way = chains[m.to >> 1].way;
                bool legal = true;
                uint32_t extra = 0;
                active.clear();
                for (uint32_t p : here) {
                    const Path &path = paths[p];
                    if (std::count(path.vias.begin(), path.vias.end(), way)) active.push_back(p);
                    else if (path.extra) { if (way == path.to && (apart(goingOut(m.to), path.out) >= 145 || m.to == path.back)) extra = path.extra; }
                    else if (path.only ? way != path.to : way == path.to) legal = false;
                }
                if (!legal) continue;
                entries(base, m.to, active);
                Arc a = m;
                a.w += extra;
                if (!active.empty()) a.to = copy(m.to, active);
                moves[i].push_back(a);
            }
        }
        for (const Redirect &r : redirects) for (Arc &m : out_[r.from]) if (m.to == r.was) m.to = r.now;
        for (auto &k : keys) baseOf.push_back(k.first);
        out_.insert(out_.end(), moves.begin(), moves.end());
    }
    size_t nx = baseOf.size(), ns0 = ns;
    ns += nx;
    in_.resize(ns);
    for (uint32_t a = 0; a < ns; a++) for (const Arc &m : out_[a]) {
        Arc g = {a, m.w, -1, m.flags};
        add(in_[m.to], g);
        arcs++;
    }
    say("copies of segments for those rules " + std::to_string(nx));
    say("moves between segments " + std::to_string(arcs) + " (refused " + std::to_string(banned) + ")");
    rules.clear(); leaving.clear(); leaving.shrink_to_fit(); first.clear(); first.shrink_to_fit();

    // ---------------- strongly connected parts (a route exists between two segments of one part)
    vector<uint32_t> comp(ns, UINT32_MAX), compSize;
    auto privately = [&](uint32_t s) { return (chains[(s < ns0 ? s : baseOf[s - ns0]) >> 1].avoid & 32) != 0; };
    {
        vector<uint32_t> index(ns, UINT32_MAX), low(ns, 0), stack;
        vector<std::pair<uint32_t, uint32_t>> call;
        uint32_t counter = 0;
        for (uint32_t s = 0; s < ns; s++) {
            if (index[s] != UINT32_MAX) continue;
            call.push_back({s, 0});
            index[s] = low[s] = counter++; stack.push_back(s);
            while (!call.empty()) {
                uint32_t v = call.back().first, k = call.back().second;
                if (k < out_[v].size()) {
                    call.back().second++;
                    uint32_t w = out_[v][k].to;
                    // Parts are what can be driven about on: private roads do not join public ones together.
                    if (privately(v) != privately(w)) continue;
                    if (index[w] == UINT32_MAX) { index[w] = low[w] = counter++; stack.push_back(w); call.push_back({w, 0}); }
                    else if (comp[w] == UINT32_MAX) low[v] = std::min(low[v], index[w]);
                } else {
                    call.pop_back();
                    if (!call.empty()) low[call.back().first] = std::min(low[call.back().first], low[v]);
                    if (low[v] == index[v]) {
                        uint32_t c = compSize.size(), size = 0, w;
                        do { w = stack.back(); stack.pop_back(); comp[w] = c; size++; } while (w != v);
                        compSize.push_back(size);
                    }
                }
            }
        }
    }
    uint32_t biggest = 0;
    for (uint32_t s : compSize) biggest = std::max(biggest, s);
    say("connected parts " + std::to_string(compSize.size()) + ", largest " + std::to_string(biggest) + " of " + std::to_string(ns));

    // the moves themselves, before shortcuts are added
    vector<uint32_t> moveFirst(ns + 1, 0);
    vector<std::pair<uint32_t, uint32_t>> moveTo;   // target, weight
    moveTo.reserve(arcs);
    for (uint32_t s = 0; s < ns; s++) {
        for (const Arc &a : out_[s]) moveTo.push_back({a.to, a.w});
        moveFirst[s + 1] = moveTo.size();
    }

    // ---------------- contraction
    witness.init(ns);
    level_.assign(ns, 0); deleted_.assign(ns, 0); rank_.assign(ns, UINT32_MAX);
    vector<vector<Arc>> upF(ns), upB(ns);
    typedef std::pair<int, uint32_t> P;
    std::priority_queue<P, vector<P>, std::greater<P>> order;
    vector<Short> buf;
    vector<uint32_t> fixed;      // states in the order of the earlier build, contracted after the ones it did not have
    vector<char> isFixed(ns, 0);
    if (followCore) {
        Followed old = followed(followCore, followOrder);
        auto nameOf = [&](uint32_t s) {
            if (s >= ns0) s = baseOf[s - ns0];
            return Name{nodeId[vertex(s, 0)], nodeId[vertex(s, chains[s >> 1].n - 1)], wayId[chains[s >> 1].way]};
        };
        vector<uint64_t> key(ns);
        for (uint32_t s = 0; s < ns0; s++) key[s] = nameKey(nameOf(s));
        vector<uint64_t> targets;
        for (uint32_t s = ns0; s < ns; s++) {
            targets.clear();
            for (uint32_t k = moveFirst[s]; k < moveFirst[s + 1]; k++) {
                uint32_t t = moveTo[k].first;
                targets.push_back(key[t < ns0 ? t : baseOf[t - ns0]] + (t < ns0 ? 0 : 1));
            }
            key[s] = copyKey(key[baseOf[s - ns0]], targets);
        }
        vector<uint32_t> rankOf(ns, UINT32_MAX);
        vector<char> taken(old.key.size(), 0);
        // Pairs new states with old ones of the same key, in file order where a key repeats.
        auto pair = [&](const std::function<uint64_t(uint32_t)> &ofNew, const std::function<uint64_t(uint32_t)> &ofOld, bool share) {
            vector<std::pair<uint64_t, uint32_t>> a, b;
            for (uint32_t s = 0; s < ns; s++) if (rankOf[s] == UINT32_MAX) a.push_back({ofNew(s), s});
            for (uint32_t s = 0; s < old.key.size(); s++) if (!taken[s]) b.push_back({ofOld(s), s});
            std::sort(a.begin(), a.end()); std::sort(b.begin(), b.end());
            size_t j = 0, made = 0;
            for (size_t i = 0; i < a.size(); i++) {
                while (j < b.size() && b[j].first < a[i].first) j++;
                if (j == b.size()) break;
                if (b[j].first != a[i].first) continue;
                rankOf[a[i].second] = old.rank[b[j].second];
                taken[b[j].second] = 1;
                made++;
                if (!share) j++;
            }
            return made;
        };
        size_t same = pair([&](uint32_t s) { return key[s]; }, [&](uint32_t s) { return old.key[s]; }, false);
        // A road that was cut in two, or whose id changed, keeps the importance of the piece it came from.
        auto part = [&](int what) {
            auto k = [what](const Name &n) {
                return what == 0 ? mix(mix(3, n.from), n.to) : what == 1 ? mix(mix(4, n.from), n.way) : mix(mix(5, n.to), n.way);
            };
            return pair([&, k](uint32_t s) { return k(nameOf(s)); }, [&, k](uint32_t s) { return k(old.name[s]); }, true);
        };
        size_t near = part(0); near += part(1); near += part(2);
        for (uint32_t s = 0; s < ns; s++) if (rankOf[s] != UINT32_MAX) { fixed.push_back(s); isFixed[s] = 1; }
        std::sort(fixed.begin(), fixed.end(), [&](uint32_t a, uint32_t b) { return rankOf[a] != rankOf[b] ? rankOf[a] < rankOf[b] : a < b; });
        say("following the earlier order: same " + std::to_string(same) + ", pieces " + std::to_string(near) +
            ", new " + std::to_string(ns - fixed.size()));
    }
    size_t nextFixed = 0;
    for (uint32_t v = 0; v < ns; v++) {
        if (isFixed[v]) continue;
        order.push({priority(v, buf), v});
        if (v % 2000000 == 0) say("ordering " + std::to_string(v));
    }
    say("contracting");
    uint32_t done = 0;
    size_t added = 0;
    while (!order.empty() || nextFixed < fixed.size()) {
        uint32_t v;
        if (!order.empty()) {
            v = order.top().second;
            order.pop();
            if (rank_[v] != UINT32_MAX) continue;
            int p = priority(v, buf);
            if (!order.empty() && p > order.top().first) { order.push({p, v}); continue; }
        } else {
            v = fixed[nextFixed++];
        }
        size_t left = ns - done;
        shortcuts(v, buf, left < 20000 ? 2000 : left < 200000 ? 600 : 150);
        rank_[v] = done++;
        upF[v] = out_[v];
        upB[v] = in_[v];
        for (const Arc &a : out_[v]) {
            vector<Arc> &l = in_[a.to];
            l.erase(std::remove_if(l.begin(), l.end(), [&](const Arc &b) { return b.to == v; }), l.end());
            deleted_[a.to]++; level_[a.to] = std::max(level_[a.to], level_[v] + 1);
        }
        for (const Arc &a : in_[v]) {
            vector<Arc> &l = out_[a.to];
            l.erase(std::remove_if(l.begin(), l.end(), [&](const Arc &b) { return b.to == v; }), l.end());
            deleted_[a.to]++; level_[a.to] = std::max(level_[a.to], level_[v] + 1);
        }
        vector<Arc>().swap(out_[v]); vector<Arc>().swap(in_[v]);
        for (const Short &s : buf) {
            Arc f = {s.to, s.w, (int32_t)v, s.flags}, g = {s.from, s.w, (int32_t)v, s.flags};
            add(out_[s.from], f);
            add(in_[s.to], g);
        }
        added += buf.size();
        if (done % 500000 == 0 || (ns - done < 200000 && done % 20000 == 0))
            say("contracted " + std::to_string(done) + " of " + std::to_string(ns) + ", shortcuts " + std::to_string(added));
    }
    say("contracted all, shortcuts " + std::to_string(added));

    // ---------------- write
    // Segments are stored north to south in small squares, so that a search reads neighbouring file pages together.
    vector<uint32_t> place(nc), sorted(nc);
    {
        vector<uint64_t> key(nc);
        for (size_t c = 0; c < nc; c++) {
            uint32_t v = geom[chains[c].geom];
            key[c] = ((uint64_t)((nodeLat[v] + 90000000) / 20000) << 32) | (uint32_t)((nodeLon[v] + 180000000) / 20000);
            sorted[c] = c;
        }
        std::sort(sorted.begin(), sorted.end(), [&](uint32_t a, uint32_t b) { return key[a] != key[b] ? key[a] < key[b] : a < b; });
        for (size_t i = 0; i < nc; i++) place[sorted[i]] = i;
    }
    auto renum = [&](uint32_t s) { return s < ns0 ? place[s >> 1] * 2 + (s & 1) : s; };
    vector<uint32_t> seq;   // the states in the order they are written
    seq.reserve(ns);
    for (size_t i = 0; i < nc; i++) for (int d = 0; d < 2; d++) seq.push_back(sorted[i] * 2 + d);
    for (size_t i = 0; i < nx; i++) seq.push_back(ns0 + i);

    const int CELL = 5000;   // grid for finding the segments near a position, millionths of a degree
    vector<std::pair<uint64_t, uint32_t>> grid;
    for (size_t i = 0; i < nc; i++) {
        const Chain &c = chains[sorted[i]];
        uint64_t last = UINT64_MAX;
        for (uint32_t k = 0; k < c.n; k++) {
            uint32_t v = geom[c.geom + k];
            uint64_t cell = ((uint64_t)((nodeLat[v] + 90000000) / CELL) << 32) | (uint32_t)((nodeLon[v] + 180000000) / CELL);
            if (cell != last) grid.push_back({cell, (uint32_t)i});
            last = cell;
        }
    }
    std::sort(grid.begin(), grid.end());
    grid.erase(std::unique(grid.begin(), grid.end()), grid.end());
    vector<uint64_t> cellKey;
    vector<uint32_t> cellFirst, cellSeg;
    for (auto &g : grid) {
        if (cellKey.empty() || cellKey.back() != g.first) { cellKey.push_back(g.first); cellFirst.push_back(cellSeg.size()); }
        cellSeg.push_back(g.second);
    }
    cellFirst.push_back(cellSeg.size());

    size_t nf = 0, nb = 0;
    for (size_t s = 0; s < ns; s++) { nf += upF[s].size(); nb += upB[s].size(); }
    FILE *o = fopen(argv[2], "wb");
    if (!o) return 1;
    vector<char> iobuf(1 << 22);
    setvbuf(o, iobuf.data(), _IOFBF, iobuf.size());
    auto u32 = [&](uint32_t v) { fwrite(&v, 4, 1, o); };
    auto u64 = [&](uint64_t v) { fwrite(&v, 8, 1, o); };
    // Format 4 is format 3 made smaller:
    //  - an arc is 12 bytes: target, weight, then (middle state + 1) in the low 25 bits and the avoid flags in the top 7;
    //  - a point is 12 bytes: latitude and longitude as 24-bit offsets (micro-degrees) from a base stored after the
    //    counts, then the node id in 48 bits.
    // It is written only when every state, flag, coordinate and node id fits; otherwise format 3 is written.
    bool packed = ns + 1 < (1u << 25) && !format3;
    for (int side = 0; side < 2 && packed; side++)
        for (const auto &list : side ? upB : upF) for (const Arc &a : list) if (a.flags >= 128) { packed = false; break; }
    int32_t baseLat = INT32_MAX, baseLon = INT32_MAX, topLat = INT32_MIN, topLon = INT32_MIN;
    for (size_t i = 0; i < nc && packed; i++) {
        const Chain &c = chains[sorted[i]];
        for (uint32_t k = 0; k < c.n; k++) {
            uint32_t v = geom[c.geom + k];
            baseLat = std::min(baseLat, (int32_t)nodeLat[v]); topLat = std::max(topLat, (int32_t)nodeLat[v]);
            baseLon = std::min(baseLon, (int32_t)nodeLon[v]); topLon = std::max(topLon, (int32_t)nodeLon[v]);
            if (nodeId[v] < 0 || (uint64_t)nodeId[v] >= (1ull << 48)) packed = false;
        }
    }
    if (packed && ((int64_t)topLat - baseLat >= (1 << 24) || (int64_t)topLon - baseLon >= (1 << 24))) packed = false;
    say(std::string("format ") + (packed ? "DMCORE04 (12-byte arcs and points)" : "DMCORE03 (16-byte arcs and points)"));
    fwrite(packed ? "DMCORE04" : "DMCORE03", 1, 8, o);
    u32(nc); u32(geom.size()); u32(wayId.size()); u32(nf); u32(nb); u32(cellKey.size()); u32(cellSeg.size()); u32(CELL); u32(nx);
    // Format 4 header extras: base latitude/longitude, then flags (bit 0: segment bit 2 marks stored order against
    // the way's mapped order).
    if (packed) { u32((uint32_t)baseLat); u32((uint32_t)baseLon); u32(mapOrderKnown ? 1u : 0u); }
    // segment table, 20 bytes each
    uint32_t at = 0;
    for (size_t i = 0; i < nc; i++) {
        const Chain &c = chains[sorted[i]];
        u32(at); u32(c.way); u32(c.cost); u32(c.real);
        u32((uint32_t)c.dirs | (packed && c.against ? 4u : 0u) | ((uint32_t)c.avoid << 8));
        at += c.n;
    }
    u32(at); u32(0); u32(0); u32(0); u32(0);
    for (size_t i = 0; i < nc; i++) {   // geometry, 16 bytes a point (12 in format 4)
        const Chain &c = chains[sorted[i]];
        for (uint32_t k = 0; k < c.n; k++) {
            uint32_t v = geom[c.geom + k];
            if (packed) {
                uint64_t id = (uint64_t)nodeId[v];
                u64((uint64_t)(uint32_t)(nodeLat[v] - baseLat) | ((uint64_t)(uint32_t)(nodeLon[v] - baseLon) << 24) | (id << 48));
                u32((uint32_t)(id >> 16));
            } else {
                u32((uint32_t)nodeLat[v]); u32((uint32_t)nodeLon[v]); u64((uint64_t)nodeId[v]);
            }
        }
    }
    for (int64_t w : wayId) u64((uint64_t)w);
    for (uint32_t b : baseOf) u32(renum(b));
    for (uint32_t st : seq) u32(comp[st]);
    u32(compSize.size());
    for (uint32_t s : compSize) u32(s);
    for (int side = 0; side < 2; side++) {
        vector<vector<Arc>> &up = side ? upB : upF;
        uint32_t n = 0;
        for (uint32_t st : seq) { u32(n); n += up[st].size(); }
        u32(n);
        for (uint32_t st : seq) for (const Arc &a : up[st]) {
            u32(renum(a.to)); u32(a.w);
            if (packed) {
                uint32_t mid1 = a.mid < 0 ? 0u : renum((uint32_t)a.mid) + 1u;
                if (mid1 >= (1u << 25)) { fprintf(stderr, "state too large to pack\n"); exit(1); }
                u32(mid1 | ((uint32_t)a.flags << 25));
            } else {
                u32(a.mid < 0 ? 0xffffffffu : renum((uint32_t)a.mid));
                u32(a.flags);
            }
        }
    }
    {
        uint32_t n = 0;
        for (uint32_t st : seq) { u32(n); n += moveFirst[st + 1] - moveFirst[st]; }
        u32(n);
        for (uint32_t s : seq) {
            for (uint32_t k = moveFirst[s]; k < moveFirst[s + 1]; k++) { u32(renum(moveTo[k].first)); u32(moveTo[k].second); }
        }
    }
    for (uint64_t k : cellKey) u64(k);
    for (uint32_t k : cellFirst) u32(k);
    for (uint32_t k : cellSeg) u32(k);
    long bytes = ftell(o);
    if (fclose(o)) return 1;
    if (orderOut) {
        FILE *f = fopen(orderOut, "wb");
        if (!f) return 1;
        uint64_t n = ns;
        fwrite("DMORDER1", 1, 8, f); fwrite(&n, 8, 1, f);
        for (uint32_t st : seq) fwrite(&rank_[st], 4, 1, f);
        if (fclose(f)) return 1;
    }
    say("written " + std::to_string(bytes / 1000000) + " MB, arcs up " + std::to_string(nf) + " down " + std::to_string(nb));
    return 0;
}
