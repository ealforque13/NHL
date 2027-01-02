"""Repository-owned, read-only Hoist paper test. No sportsbook calls or wagers."""
from __future__ import annotations
import argparse, contextlib, datetime as dt, functools, http.server, json, logging, math, os, pathlib, re, threading, time, unicodedata, urllib.request, uuid
from collections import Counter
from zoneinfo import ZoneInfo

ROOT = pathlib.Path(__file__).resolve().parents[1]
DEST = ROOT / "data" / "paper-test"
ET = ZoneInfo("America/Toronto")
UTC = dt.timezone.utc
CATS = {"10x": (10, 11), "50x": (50, 55), "100x": (100, 110)}
STRATEGIES = {"Highest Probability": "probability", "Balanced": "balanced"}
FINAL = {"OFF", "FINAL"}
KEYS = {(s, n) for s in STRATEGIES for n in range(3, 8)}
METRICS = {"goals": "goals", "assists": "assists", "points": "points", "shots": "sog"}
BASE = "https://api-web.nhle.com/v1"
log = logging.getLogger("paper-test")
WORK_DEADLINE = time.monotonic() + 16*60

def check_deadline():
    if time.monotonic() >= WORK_DEADLINE: raise TimeoutError("Bounded run time exceeded; save and retry")

def now(): return dt.datetime.now(ET)
def parse_time(s): return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(ET)
def timestamp(): return now().isoformat(timespec="seconds")
def path_for(cat): return DEST / f"hoist-{cat}-performance.json"
def guid(category, day, strategy, size):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"https://ealforque13.github.io/NHL/#paper-test/{category}/pregame/{day}/{strategy.lower().replace(' ', '-')}/{size}"))

def atomic_json(path, data):
    raw = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    if path.exists() and path.read_text(encoding="utf-8") == raw: return False
    temp = path.with_suffix(".tmp")
    temp.write_text(raw, encoding="utf-8")
    os.replace(temp, path)
    return True

def load_records():
    records = {cat: json.loads(path_for(cat).read_text(encoding="utf-8")) for cat in CATS}
    ids = set()
    for cat, data in records.items():
        if data.get("schemaVersion") != 2: raise ValueError(f"{cat}: unsupported schema")
        dates = set()
        for day in data["days"]:
            if day["date"] in dates: raise ValueError(f"{cat}: duplicate day")
            dates.add(day["date"]); keys = set()
            for p in day["parlays"]:
                key = p["strategy"], p["legCount"]
                if key in keys or key not in KEYS: raise ValueError(f"{cat}: invalid/duplicate key {key}")
                keys.add(key)
                pid = p["parlayId"]
                uuid.UUID(pid)
                if pid in ids or len(p["legs"]) != p["legCount"] or any(l["parlayId"] != pid for l in p["legs"]):
                    raise ValueError(f"{cat}: invalid GUID/leg linkage {pid}")
                ids.add(pid)
    return records

def fetch_json(url):
    for attempt in range(2):
        try:
            check_deadline()
            req = urllib.request.Request(url, headers={"User-Agent": "HoistOfficial-paper-test/1.0", "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=20) as response:
                return json.load(response)
        except Exception:
            if attempt == 1: raise
            time.sleep(2 ** attempt)

@functools.lru_cache(maxsize=120)
def schedule(day):
    data = fetch_json(f"{BASE}/schedule/{day}")
    matches = [d for d in data.get("gameWeek", []) if d.get("date") == day]
    if len(matches) != 1 or not isinstance(matches[0].get("games"), list):
        raise ValueError(f"NHL schedule did not explicitly verify {day}")
    return matches[0]["games"]

@functools.lru_cache(maxsize=128)
def boxscore(game_id):
    return fetch_json(f"{BASE}/gamecenter/{game_id}/boxscore")

@functools.lru_cache(maxsize=128)
def right_rail(game_id):
    return fetch_json(f"{BASE}/gamecenter/{game_id}/right-rail")

def team_code(game, side): return game[side+"Team"]["abbrev"]
def matchup(game): return f"{team_code(game,'away')} @ {team_code(game,'home')}"
def normal_name(s):
    # Match full names when provided and the NHL box score's initial + surname format.
    return "".join(ch for ch in unicodedata.normalize("NFKD", s).casefold() if ch.isalnum() and not unicodedata.combining(ch))

def name_keys(name):
    parts = name.split()
    return {normal_name(name), normal_name(parts[0][0] + " " + " ".join(parts[1:]))} if len(parts) > 1 else {normal_name(name)}

def localized_text(value):
    return value.get("default", "") if isinstance(value, dict) else str(value or "")

def confirmed_scratch(leg, game_id, side):
    """Only an explicitly named NHL scratch for this game/team confirms a void.
    Absence from a box score or an ambiguous player name alone is not evidence.
    """
    rail = right_rail(game_id)
    info = rail.get("gameInfo", {}).get(side+"Team", {})
    scratches = info.get("scratches", [])
    if not isinstance(scratches, list): return None
    wanted = normal_name(leg["player"])
    matching = []
    for entry in scratches:
        if not isinstance(entry, dict): continue
        full = " ".join(localized_text(entry.get(k)) for k in ("firstName", "lastName")).strip()
        if full and normal_name(full) == wanted:
            matching.append(entry)
    if len(matching) != 1: return None
    return None, f"{BASE}/gamecenter/{game_id}/right-rail"

def actual_for_leg(leg, game):
    if game.get("gameState") not in FINAL: return None
    bid = game["id"]
    box = boxscore(bid)
    if box.get("id") != bid or box.get("gameState") not in FINAL: return None
    if matchup(box) != leg["matchup"]: return None
    sides = [s for s in ("away","home") if team_code(game,s) == leg["team"]]
    if len(sides) != 1: return None
    side = sides[0]
    stats = box.get("playerByGameStats", {}).get(side+"Team", {})
    candidates = []
    for p in stats.get("forwards", []) + stats.get("defense", []):
        raw = p.get("name", {})
        name = raw.get("default", "") if isinstance(raw, dict) else str(raw)
        first, last = p.get("firstName"), p.get("lastName")
        full = " ".join(x.get("default","") if isinstance(x,dict) else str(x or "") for x in [first,last]).strip()
        if normal_name(name) in name_keys(leg["player"]) or (full and normal_name(full) in name_keys(leg["player"])):
            candidates.append(p)
    if len(candidates) > 1: return None
    if not candidates:
        return confirmed_scratch(leg, bid, side)
    player = candidates[0]
    if player.get("toi") in (None,"0:00","00:00","0:00:00"):
        return confirmed_scratch(leg, bid, side)
    metric = METRICS.get(leg["market"])
    value = player.get(metric)
    if metric == "points" and value is None and all(isinstance(player.get(m),int) for m in ("goals","assists")):
        value = player["goals"] + player["assists"]
    if metric == "sog" and value is None: value = player.get("shotsOnGoal")
    if not isinstance(value,int) or isinstance(value,bool) or value < 0: return None
    return value, f"https://api-web.nhle.com/v1/gamecenter/{bid}/boxscore"

def settlement_values(statuses, stake, decimal_odds):
    """Return outcome, net and explanation without inventing adjusted odds."""
    if statuses and all(s == "hit" for s in statuses):
        return "hit", round(stake * (decimal_odds-1), 2), None
    if statuses and all(s in ("hit","miss","void") for s in statuses):
        if "miss" in statuses:
            return "miss", -stake, None
        if all(s == "void" for s in statuses):
            return "void/unresolved", 0, "All legs void; simulated stake returned."
        return "void/unresolved", None, "Remaining legs hit; adjusted combined odds not verified."
    if any(s in ("void","unresolved") for s in statuses):
        return "void/unresolved", None, "At least one leg remains unverified."
    return "pending", None, None

def settle(p):
    statuses = [l.get("status") for l in p["legs"]]
    outcome, net, reason = settlement_values(statuses, p["stakeCAD"], p["decimalOdds"])
    p.update(status=outcome, netCAD=net)
    if reason: p["settlementReason"] = reason
    else: p.pop("settlementReason", None)

def grade(data, today):
    data["voidSettlementPolicy"] = ("Verified NHL scratches are void legs. If every leg has a verified "
        "hit, miss or void status, a miss settles the parlay as a loss. All-void parlays have zero "
        "net and are excluded from settled ROI. All-hit remaining legs with a void are excluded "
        "until adjusted combined odds can be verified. Original captured odds and GUIDs are retained.")
    problems = []
    grade_deadline=min(WORK_DEADLINE,time.monotonic()+120)
    for day in sorted(data["days"],key=lambda d:d["date"],reverse=True):
        if time.monotonic() >= grade_deadline: return problems+["Grading deadline reached; retry next run"]
        if day["date"] >= today: continue
        pending = [p for p in day["parlays"] if p.get("status") not in ("hit","miss")]
        if not pending: continue
        # Final leg statuses need no further network requests (including voids
        # whose adjusted winning payout is intentionally excluded).
        for p in pending:
            if all(l.get("status") in ("hit","miss","void") for l in p["legs"]): settle(p)
        pending = [p for p in pending if any(l.get("status") not in ("hit","miss","void") for l in p["legs"])]
        if not pending: continue
        try: games = {matchup(g):g for g in schedule(day["date"])}
        except Exception as e:
            problems.append(f"{day['date']} schedule: {e}"); continue
        for p in pending:
            for leg in p["legs"]:
                if time.monotonic() >= grade_deadline:
                    settle(p);return problems+["Grading deadline reached; retry next run"]
                if leg.get("status") in ("hit","miss","void"): continue
                game = games.get(leg["matchup"])
                if not game or game.get("gameState") not in FINAL: continue
                try: result = actual_for_leg(leg,game)
                except Exception as e:
                    problems.append(f"{day['date']} {leg['player']}: {e}"); continue
                if result is None:
                    leg["status"] = "unresolved"
                    leg["result"] = None
                    continue
                value, evidence = result
                if value is None:
                    leg.update(result=None,status="void",source=evidence,evidenceUrl=evidence,
                               voidReason="Official NHL game scratch; did not dress.")
                    log.info("Verified void: %s %s (%s)",day["date"],leg["player"],leg["matchup"])
                else:
                    leg.update(result=value,status="hit" if value >= leg["threshold"] else "miss",source=evidence,evidenceUrl=evidence)
                    leg.pop("voidReason",None)
            settle(p)
            if p.get("status") in ("pending","void/unresolved") and any(l.get("status") not in ("hit","miss","void") for l in p["legs"]):
                open_legs = ", ".join(f"{l['player']} ({l['team']}, {l.get('status')})" for l in p["legs"] if l.get("status") not in ("hit","miss","void"))
                problems.append(f"{day['date']} {p['parlayId']}: unresolved or pending legs: {open_legs}")
    return problems

def ensure_day(data, day, games):
    existing = next((x for x in data["days"] if x["date"]==day),None)
    if existing is not None: return existing
    first = min((parse_time(g["startTimeUTC"]) for g in games),default=None)
    new = {"date":day,"capturedAt":None,"siteDataUpdated":None,
           "earliestGame":first.isoformat() if first else None,"gamesScheduled":len(games),
           "status":"pending" if games else "no_games","notes":"Scheduled GitHub paper test; no wagers.",
           "parlays":[],"strategyCaptures":{s:{"status":"pending" if games else "no_games","capturedAt":None,"siteDataUpdated":None} for s in STRATEGIES}}
    data["days"].append(new); data["days"].sort(key=lambda d:d["date"]);return new

def captured_keys(day): return {(p["strategy"],p["legCount"]) for p in day["parlays"]}
def refresh_day(day):
    keys = captured_keys(day)
    for s in STRATEGIES:
        ps = [p for p in day["parlays"] if p["strategy"] == s]
        missing = [n for n in range(3,8) if (s,n) not in keys]
        entry = day["strategyCaptures"].setdefault(s,{})
        entry.update(status="captured" if not missing else ("partial" if ps else "pending"),
                     capturedAt=max((p["capturedAt"] for p in ps),default=None),
                     siteDataUpdated=max((p["siteDataUpdated"] for p in ps),default=None))
        if missing:
            entry["missingLegCounts"] = missing
            if "missingReasons" in entry: entry["missingReasons"]={k:v for k,v in entry["missingReasons"].items() if int(k) in missing}
        else:
            entry.pop("missingLegCounts",None);entry.pop("reason",None);entry.pop("missingReasons",None)
    day["capturedAt"] = max((p["capturedAt"] for p in day["parlays"]),default=None)
    day["siteDataUpdated"] = max((p["siteDataUpdated"] for p in day["parlays"]),default=None)
    day["status"] = "captured" if keys==KEYS else ("partial" if keys else "pending")

def unfilled(day, reason, closed=False):
    refresh_day(day)
    if day["status"]=="captured": return
    for s,entry in day["strategyCaptures"].items():
        if entry["status"] != "captured":
            entry["reason"] = reason
            if closed and not any(p["strategy"]==s for p in day["parlays"]): entry["status"]="missed"
    if closed:
        day["captureWindowClosed"] = True
        if not day["parlays"]: day["status"]="missed"

def validate_feed(day, games):
    feed = json.loads((ROOT/"data"/"odds.json").read_text(encoding="utf-8"))
    updated = parse_time(feed["updatedAt"])
    if feed.get("snapshot") or updated.date().isoformat()!=day or updated > now()+dt.timedelta(minutes=5):
        raise ValueError("Odds cache is not a fresh, current-calendar-day feed")
    if now()-updated > dt.timedelta(hours=2): raise ValueError("Odds cache older than two hours")
    expected={matchup(g) for g in games}
    available={f"{g['away']} @ {g['home']}" for g in feed.get("games",[]) if g.get("date")==day and g.get("prices") and parse_time(g["start"])>now()}
    if not expected <= available: raise ValueError(f"Odds incomplete: {sorted(expected-available)}")
    for g in games:
        for team in (team_code(g,"away"),team_code(g,"home")):
            payload = json.loads((ROOT/"data"/"matchups"/f"{team}.json").read_text(encoding="utf-8"))
            if not payload.get("players"): raise ValueError(f"No cached player histories for {team}")
    return updated.isoformat()

class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self,*args): pass

@contextlib.contextmanager
def serve_repo():
    handler = functools.partial(QuietHandler,directory=str(ROOT))
    server = http.server.ThreadingHTTPServer(("127.0.0.1",0),handler)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    try: yield f"http://127.0.0.1:{server.server_port}/"
    finally: server.shutdown();server.server_close();thread.join()

def make_parlay(category, date, strategy, n, price, raw_legs, site_updated, earliest, games):
    current=now()
    if current>=earliest or current.date().isoformat()!=date: raise ValueError("Pregame capture window closed")
    low,high=CATS[category]
    if not low <= price <= high or len(raw_legs)!=n: raise ValueError("Displayed total/count outside expected range")
    pid=guid(category,date,strategy,n);legs=[];seen=set()
    matchups={matchup(g):g for g in games}
    for item in raw_legs:
        key=json.loads(item["key"])
        if not isinstance(key,list) or len(key)!=7: raise ValueError("Unexpected data-leg key")
        game_date, away, home, market, threshold, name, team=key
        match=away+" @ "+home
        if game_date!=date or match not in matchups or team not in (away,home) or market not in METRICS:
            raise ValueError(f"Wrong date/team/market: {key}")
        if not isinstance(threshold,int) or threshold<1 or not name or tuple(key) in seen: raise ValueError(f"Invalid or repeated leg: {key}")
        seen.add(tuple(key))
        odds=float(item["odds"]);model=int(item["model"].strip().rstrip("%"))
        if not math.isfinite(odds) or odds<=1 or not 0<=model<=100: raise ValueError("Invalid displayed odds/model")
        legs.append({"player":name,"team":team,"matchup":match,"market":market,"threshold":threshold,
                     "modelPct":model,"decimalOdds":odds,"result":None,"status":"pending","parlayId":pid,"source":None,"evidenceUrl":None})
    return {"parlayId":pid,"strategy":strategy,"legCount":n,"decimalOdds":price,"capturedAt":current.isoformat(),
            "siteDataUpdated":site_updated,"stakeCAD":10,"status":"pending","netCAD":None,"legs":legs}

def capture(records, day, games):
    check_deadline()
    from playwright.sync_api import sync_playwright
    first=min(parse_time(g["startTimeUTC"]) for g in games)
    updated=validate_feed(day,games)
    with serve_repo() as url, sync_playwright() as pw:
        browser=pw.chromium.launch(headless=True)
        context=browser.new_context(timezone_id="America/Toronto",locale="en-CA")
        # The user-owned site's cached JSON is served locally. Block all external
        # requests, so no bookmaker calls, sessions or other web access occur.
        page=context.new_page()
        page.route("**/*",lambda route: route.continue_() if route.request.url.startswith(url) else route.abort())
        page.goto(url,wait_until="domcontentloaded",timeout=60000)
        page.locator('[data-tab="parlay"]').click(timeout=60000)
        for cat, data in records.items():
            check_deadline()
            dayrec=ensure_day(data,day,games);missing=KEYS-captured_keys(dayrec)
            if not missing: continue
            try: page.locator(f'[data-parlay-filter="{cat}"]').click(timeout=30000)
            except Exception as e:
                log.warning("Category %s unavailable: %s",cat,e); continue
            for n in range(3,8):
                check_deadline()
                if not any((s,n) in missing for s in STRATEGIES): continue
                try: page.locator(f'#pb-leg-count [data-leg-count="{n}"]').click(timeout=30000)
                except Exception as e:
                    log.warning("Category %s size %s unavailable: %s",cat,n,e); continue
                for strategy, mode in STRATEGIES.items():
                    if (strategy,n) not in missing: continue
                    check_deadline()
                    try:
                        if now()>=first: raise ValueError("Pregame capture window closed")
                        base=page.locator('#parlay-board .pb-tenx')
                        page.wait_for_function("""([cat,n]) => {
                          const b=document.querySelector('#parlay-board .pb-tenx');
                          return document.querySelector('#hoist-parlay-content')?.dataset.filter===cat &&
                            document.querySelector('#pb-leg-count [aria-pressed=true]')?.dataset.legCount===String(n) &&
                            b?.querySelector('.pb-result-heading strong')?.textContent.trim()===n+' LEGS';
                        }""",arg=[cat,n],timeout=50000)
                        base.locator(f'[data-strategy="{mode}"]').click(timeout=30000)
                        # Read only a fully rendered card from the selected strategy and size.
                        page.wait_for_function("""([cat,n,mode]) => {
                          const b=document.querySelector('#parlay-board .pb-tenx');
                          return document.querySelector('#hoist-parlay-content')?.dataset.filter===cat &&
                            document.querySelector('#pb-leg-count [aria-pressed=true]')?.dataset.legCount===String(n) &&
                            b?.querySelector('.pb-result-heading strong')?.textContent.trim()===n+' LEGS' &&
                            b?.querySelector('.pb-strategy [aria-pressed=true]')?.dataset.strategy===mode &&
                            (b.querySelectorAll('.pb-card').length===n || /No .*combination found/.test(b.innerText));
                        }""",arg=[cat,n,mode],timeout=50000)
                        if page.locator('#parlay-date').input_value()!=day: raise ValueError("Website date mismatch")
                        heading=page.locator('#pb-day-heading').inner_text()
                        total=re.search(r" - (\d+) games?$",heading)
                        if not total or int(total[1])!=len(games): raise ValueError("Website schedule count mismatch")
                        if base.locator(".pb-card").count()==0:
                            log.warning("%s %s %s: %s",cat,strategy,n,base.inner_text());
                            dayrec["strategyCaptures"].setdefault(strategy,{}).setdefault("missingReasons",{})[str(n)] = base.locator("p").inner_text()
                            atomic_json(path_for(cat),data);continue
                        price_text=base.locator("header strong.pb-price").inner_text().strip()
                        if not re.fullmatch(r"\d+(?:\.\d+)?x",price_text): raise ValueError("Expected exact displayed combined decimal odds")
                        raw=base.locator(".pb-card").evaluate_all("""cards=>cards.map(c=>({
                          key:c.querySelector('button[data-leg]')?.dataset.leg,
                          odds:c.querySelector('button[data-leg]')?.innerText.trim(),
                          model:c.querySelector('.pb-model')?.innerText.trim()
                        }))""")
                        p=make_parlay(cat,day,strategy,n,float(price_text[:-1]),raw,updated,first,games)
                        dayrec["parlays"].append(p); dayrec["parlays"].sort(key=lambda x:(list(STRATEGIES).index(x["strategy"]),x["legCount"]))
                        refresh_day(dayrec);atomic_json(path_for(cat),data)
                        log.info("Saved %s %s %s-leg: %.2fx",cat,strategy,n,p["decimalOdds"])
                    except Exception as e:
                        log.warning("Capture %s %s %s: %s",cat,strategy,n,e)
                        if now()>=first: break
        browser.close()

def statistics(parlays):
    stats={}
    for strategy in ["All",*STRATEGIES]:
        pp=[p for p in parlays if strategy=="All" or p["strategy"]==strategy]
        counts=Counter(p["status"] for p in pp); ll=Counter(l["status"] for p in pp for l in p["legs"])
        settled=counts["hit"]+counts["miss"]
        stake=sum(p["stakeCAD"] for p in pp if p["status"] in ("hit","miss"))
        net=round(sum(p["netCAD"] or 0 for p in pp),2)
        stats[strategy]={"captured":len(pp),"hit":counts["hit"],"miss":counts["miss"],"pending":counts["pending"],"other":len(pp)-settled-counts["pending"],
          "hitRate":counts["hit"]/settled if settled else None,"legsRecorded":sum(ll.values()),"legsHit":ll["hit"],"legsMiss":ll["miss"],"legsVoid":ll["void"],"legsUnresolved":ll["unresolved"],
          "legHitRate":ll["hit"]/(ll["hit"]+ll["miss"]) if ll["hit"]+ll["miss"] else None,"netCAD":net,"roi":net/stake if stake else None}
    return stats

def report(records, day):
    yesterday=(dt.date.fromisoformat(day)-dt.timedelta(days=1)).isoformat()
    result={"asOf":day,"yesterdayDate":yesterday,"categories":{}}
    for cat,data in records.items():
        allp=[p for d in data["days"] for p in d["parlays"]]
        prior=next((d for d in data["days"] if d["date"]==yesterday),None)
        latest=next((d for d in data["days"] if d["date"]==day),None)
        result["categories"][cat]={"today": {"status":latest["status"],"captured":len(latest["parlays"]),"strategies":latest["strategyCaptures"]} if latest else None,
                                   "yesterday": {"status":prior["status"],"stats":statistics(prior["parlays"])} if prior else None,
                                   "allTime":statistics(allp)}
    atomic_json(DEST/"daily-report.json",result)
    return result

def main():
    parser=argparse.ArgumentParser();parser.add_argument("--grade-only",action="store_true");args=parser.parse_args()
    logging.basicConfig(level=logging.INFO,format="%(levelname)s %(message)s")
    day=now().date().isoformat()
    if now().hour<8 and not args.grade_only:
        log.info("Before 8:00 AM Toronto; waiting for scheduled morning capture.");return 0
    data=load_records();problems=[]
    # Each category has its own save checkpoint; a capture failure cannot undo grading.
    for cat,record in data.items():
        try:
            problems.extend(grade(record,day));atomic_json(path_for(cat),record)
        except Exception as e: problems.append(f"{cat} grade: {e}")
    if not args.grade_only:
        try:
            games=schedule(day)
            for cat,record in data.items(): ensure_day(record,day,games);atomic_json(path_for(cat),record)
            if games:
                first=min(parse_time(g["startTimeUTC"]) for g in games)
                if now()<first and any(captured_keys(ensure_day(r,day,games))!=KEYS for r in data.values()):
                    try: capture(data,day,games)
                    except Exception as e: problems.append(f"Capture: {e}")
                for cat,record in data.items():
                    d=ensure_day(record,day,games)
                    if captured_keys(d)!=KEYS:
                        unfilled(d,"Pregame window closed; no retrospective picks." if now()>=first else "Missing recommendations; retry before first game.",now()>=first)
                        problems.append(f"{cat}: {len(d['parlays'])}/10 captured for {day}")
                    atomic_json(path_for(cat),record)
            else:
                log.info("NHL verified no games today")
        except Exception as e: problems.append(f"Today's schedule/capture: {e}")
    for cat,record in data.items(): atomic_json(path_for(cat),record)
    r=report(data,day)
    print(json.dumps(r,indent=2,ensure_ascii=False))
    if problems:
        for p in problems: log.warning("%s",p)
        return 1
    return 0

if __name__=="__main__": raise SystemExit(main())
