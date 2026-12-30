"""Cheap preflight: skip completed days unless older results or workbook sync remain."""
import hashlib,json,os
from hoist_paper_test import DEST,CATS,KEYS,now,captured_keys,parse_time
day=now().date().isoformat()
run=False;capture=False
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def read(p,default):
    try:return json.loads(p.read_text(encoding="utf-8"))
    except (OSError,ValueError):return default
if now().hour>=8:
    stamp=read(DEST/"workbook-sync.json",{})
    for cat in CATS:
        f=DEST/f"hoist-{cat}-performance.json"
        if not f.exists(): run=True;capture=True;continue
        d=json.loads(f.read_text(encoding="utf-8"))
        today=next((x for x in d["days"] if x["date"]==day),None)
        if not today or (today["status"] not in {"no_games","missed"} and not today.get("captureWindowClosed") and captured_keys(today)!=KEYS):
            run=True
            earliest=today.get("earliestGame") if today else None
            capture |= not earliest or now()<parse_time(earliest)
        if any(p.get("status") not in ("hit","miss") and any(l.get("status") not in ("hit","miss","void") for l in p["legs"]) for x in d["days"] if x["date"]<day for p in x["parlays"]): run=True
        w=DEST/f"Hoist-{cat}-Performance.xlsx"
        if not w.exists() or stamp.get(cat)!={"jsonSHA256":sha(f),"xlsxSHA256":sha(w)}: run=True
    if read(DEST/"daily-report.json",{}).get("asOf")!=day: run=True
if os.environ.get("HOIST_FORCE_RUN")=="true" and now().hour>=8: run=True
print("run="+str(run).lower())
print("capture="+str(capture).lower())
