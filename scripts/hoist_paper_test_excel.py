"""Update the existing Hoist Excel templates from canonical JSON.
Run on GitHub Actions with openpyxl; Excel recalculates formulas on open.
"""
from copy import copy
from datetime import datetime
import hashlib, json, os, re
from openpyxl import load_workbook
from openpyxl.formula.translate import Translator
from openpyxl.formatting.rule import FormulaRule
from openpyxl.utils import get_column_letter
from hoist_paper_test import DEST,CATS,STRATEGIES,parse_time,atomic_json

def dt_value(value):
    if not value: return None
    if len(value)==10: return datetime.fromisoformat(value)
    return parse_time(value).replace(tzinfo=None)

def same(a,b):
    if isinstance(a,datetime) and isinstance(b,datetime): return abs((a-b).total_seconds()) < 0.001
    return a==b

def put(s,row,col,value):
    c=s.cell(row,col)
    if same(c.value,value): return False
    c.value=value;return True

def extend_style(s,row,cols):
    # Copy the matching alternating-band row, avoiding the header.
    source=max(7,row-2) if row>7 else 7
    for col in range(2,cols+1):
        a,b=s.cell(source,col),s.cell(row,col)
        if a.has_style: b._style=copy(a._style)
    if s.row_dimensions[source].height: s.row_dimensions[row].height=s.row_dimensions[source].height

def replace_bound(formula,sheet,ending):
    escaped=re.escape(sheet)
    return re.sub(r"((?:'"+escaped+r"'|"+escaped+r")!\$[A-Z]+\$7:\$[A-Z]+\$)\d+",lambda m:m[1]+str(ending),formula)

def sync(cat,folder=DEST):
    f=folder/f"Hoist-{cat}-Performance.xlsx"
    data=json.loads((folder/f"hoist-{cat}-performance.json").read_text(encoding="utf-8"))
    w=load_workbook(f);ps=w["Parlays"];ls=w["Leg Results"];ds=w["Daily Captures"];sm=w["Summary"];changed=False
    pmap={ps.cell(r,2).value:r for r in range(7,ps.max_row+1) if ps.cell(r,2).value}
    lmap={(ls.cell(r,2).value,ls.cell(r,6).value):r for r in range(7,ls.max_row+1) if ls.cell(r,2).value}
    dmap={(str(ds.cell(r,2).value.date()) if isinstance(ds.cell(r,2).value,datetime) else str(ds.cell(r,2).value),ds.cell(r,3).value):r for r in range(7,ds.max_row+1) if ds.cell(r,2).value}
    if len(pmap)!=sum(bool(ps.cell(r,2).value) for r in range(7,ps.max_row+1)): raise ValueError("Duplicate workbook GUID")
    if len(lmap)!=sum(bool(ls.cell(r,2).value) for r in range(7,ls.max_row+1)): raise ValueError("Duplicate workbook leg GUID/index")
    all_ids={p["parlayId"] for day in data["days"] for p in day["parlays"]}
    all_leg_ids={(p["parlayId"],n) for day in data["days"] for p in day["parlays"] for n,_ in enumerate(p["legs"],1)}
    if set(pmap)-all_ids or set(lmap)-all_leg_ids: raise ValueError("Workbook has history not present in JSON; refusing destructive sync")
    nextp=max(pmap.values(),default=6)+1;nextl=max(lmap.values(),default=6)+1;nextd=max(dmap.values(),default=6)+1
    for day in data["days"]:
        date=dt_value(day["date"])
        for p in sorted(day["parlays"],key=lambda p:(list(STRATEGIES).index(p["strategy"]),p["legCount"])):
            pid=p["parlayId"];r=pmap.get(pid)
            if r is None:
                r=nextp;nextp+=1;pmap[pid]=r;extend_style(ps,r,14);changed=True
                for col in range(8,14):
                    source=ps.cell(7,col)
                    if not isinstance(source.value,str) or not source.value.startswith("="): raise ValueError("Missing template parlay formula")
                    cell=ps.cell(r,col)
                    cell.value=Translator(source.value,origin=source.coordinate).translate_formula(cell.coordinate)
            for col,val in enumerate([pid,p["strategy"],date,p["legCount"],p["decimalOdds"],p["stakeCAD"]],2): changed|=put(ps,r,col,val)
            changed|=put(ps,r,14,dt_value(p["capturedAt"]))
            for i,l in enumerate(p["legs"],1):
                key=(pid,i);r=lmap.get(key)
                if r is None:
                    r=nextl;nextl+=1;lmap[key]=r;extend_style(ls,r,16);changed=True
                vals=[pid,p["strategy"],date,p["legCount"],i,l["player"],l["team"],l["matchup"],l["market"],l["threshold"],l["modelPct"]/100,l["decimalOdds"],l.get("result"),l.get("status"),l.get("evidenceUrl") or l.get("source")]
                for col,val in enumerate(vals,2): changed|=put(ls,r,col,val)
        for strategy,entry in day.get("strategyCaptures",{}).items():
            if strategy not in STRATEGIES: raise ValueError("Unknown strategy")
            r=dmap.get((day["date"],strategy))
            if r is None:
                r=nextd;nextd+=1;dmap[(day["date"],strategy)]=r;extend_style(ds,r,9);changed=True
            vals=[date,strategy,entry.get("status"),day.get("gamesScheduled"),dt_value(entry.get("capturedAt")),dt_value(day.get("earliestGame")),entry.get("reason") or day.get("notes"),dt_value(entry.get("siteDataUpdated"))]
            # Preserve historical note text; for current and retry statuses, update the annotation.
            for col,val in enumerate(vals,2):
                if col==8 and ds.cell(r,col).value and day["date"]!=data["days"][-1]["date"]: continue
                changed|=put(ds,r,col,val)
    endp=max(pmap.values(),default=7);endl=max(lmap.values(),default=7)
    for r in pmap.values():
        for col in (8,9,11):
            cell=ps.cell(r,col)
            if isinstance(cell.value,str) and cell.value.startswith("="):
                changed|=put(ps,r,col,replace_bound(cell.value,"Leg Results",endl))
    for row in sm.iter_rows():
        for cell in row:
            if isinstance(cell.value,str) and cell.value.startswith("="):
                value=replace_bound(replace_bound(cell.value,"Parlays",endp),"Leg Results",endl)
                if value!=cell.value: cell.value=value;changed=True
    # The original templates already have green/red conditional formatting to 1006/5006.
    # If records exceed those bounds, extend it without losing archive or prior rules.
    for s,col,end,initial in [(ps,"K",endp,1006),(ls,"O",endl,5006)]:
        # Add further range only when existing rules do not cover all rows.
        ranges=[str(x.sqref) for x in s.conditional_formatting]
        if end>initial:
            target=f"{col}{initial+1}:{col}{end}"
            if target not in ranges:
                s.conditional_formatting.add(target,FormulaRule(formula=[f'{col}{initial+1}="hit"'],fill=__import__('openpyxl').styles.PatternFill("solid",fgColor="D8F0E3"),font=__import__('openpyxl').styles.Font(color="087443")))
                s.conditional_formatting.add(target,FormulaRule(formula=[f'{col}{initial+1}="miss"'],fill=__import__('openpyxl').styles.PatternFill("solid",fgColor="FCE4E2"),font=__import__('openpyxl').styles.Font(color="C22D30")))
                changed=True
    if changed:
        w.calculation.calcMode="autoNoTable";w.calculation.fullCalcOnLoad=True;w.calculation.forceFullCalc=True
        t=f.with_name(f.stem+".tmp.xlsx");w.save(t);os.replace(t,f)
    print(f"{cat}: {len(pmap)} parlays, {len(lmap)} legs; {'updated' if changed else 'already synced'}")
    return changed

def digest(path): return hashlib.sha256(path.read_bytes()).hexdigest()

def main():
    failed=[]
    stamp_path=DEST/"workbook-sync.json"
    stamps=json.loads(stamp_path.read_text()) if stamp_path.exists() else {}
    for cat in CATS:
        try:
            sync(cat)
            stamps[cat]={"jsonSHA256":digest(DEST/f"hoist-{cat}-performance.json"),"xlsxSHA256":digest(DEST/f"Hoist-{cat}-Performance.xlsx")}
            atomic_json(stamp_path,stamps)
        except Exception as e: failed.append(f"{cat}: {e}")
    if failed: raise SystemExit("\n".join(failed))

if __name__=="__main__": main()
