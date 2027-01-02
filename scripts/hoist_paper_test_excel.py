"""Update the existing Hoist Excel templates from canonical JSON.
Run on GitHub Actions with openpyxl. Save verified formula results in the
XLSX cache as well as formulas, so non-calculating previews can display them.
"""
from copy import copy
from datetime import datetime
import hashlib, json, os, re, math, tempfile, zipfile
from xml.sax.saxutils import escape
from collections import Counter
from openpyxl import load_workbook
from openpyxl.formula.translate import Translator
from openpyxl.formatting.rule import FormulaRule
from openpyxl.utils import get_column_letter
from hoist_paper_test import DEST,CATS,STRATEGIES,parse_time,atomic_json,settlement_values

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


def quotient(a,b): return a/b if b else "n.a."

def status_values(size, statuses, stake, decimal_odds, archive=False):
    hits=statuses.count("hit"); misses=statuses.count("miss")
    if archive:
        # Preserve the independent historical snapshot's original rules.
        remaining=size-hits-misses
        if hits==size: outcome="hit"
        elif remaining==0: outcome="miss"
        elif any(x in ("void","unresolved") for x in statuses): outcome="void/unresolved"
        else: outcome="pending"
        net=stake*(decimal_odds-1) if outcome=="hit" else -stake if outcome=="miss" else None
    else:
        remaining=size-hits-misses-statuses.count("void")
        outcome,net,_=settlement_values(statuses,stake,decimal_odds)
    settled=stake if outcome in ("hit","miss") else 0
    return hits,misses,remaining,outcome,settled,net

def parlay_totals(records):
    count=Counter(r["status"] for r in records)
    hit,miss=count["hit"],count["miss"]
    settled=hit+miss
    net=math.fsum(r["net"] or 0 for r in records)
    stake=math.fsum(r["settled"] for r in records)
    return (len(records),settled,hit,miss,count["pending"],count["void/unresolved"],quotient(hit,settled),
            quotient(math.fsum(r["odds"] for r in records),len(records)),net,quotient(net,stake))

def leg_totals(legs):
    counts=Counter(x["status"] for x in legs)
    hit,miss=counts["hit"],counts["miss"]
    return len(legs),hit,miss,len(legs)-hit-miss,quotient(hit,hit+miss)

def expected_results(w, pmap, lmap, data):
    """Derive the current template's exact formula values from its source records.
    This only supports the known Hoist template. Unknown formulas fail closed.
    """
    caches={s.title:{} for s in w if any(c.data_type=="f" for row in s for c in row)}
    # Include expected sheets even if an earlier faulty writer removed formulas.
    for title in ("Parlays","Summary","Dec 28 Archive"):caches.setdefault(title,{})
    ps=w["Parlays"];ls=w["Leg Results"];sm=w["Summary"];archive=w["Dec 28 Archive"]
    p_records=[];leg_records=[];by_id={}
    for (pid,idx),r in lmap.items():
        leg={"strategy":ls.cell(r,3).value,"market":ls.cell(r,10).value,"status":ls.cell(r,15).value}
        leg_records.append(leg);by_id.setdefault(pid,[]).append(leg["status"])
    canonical={p["parlayId"]:p for day in data["days"] for p in day["parlays"]}
    for pid,r in pmap.items():
        size=int(ps.cell(r,5).value);odds=float(ps.cell(r,6).value);stake=float(ps.cell(r,7).value)
        statuses=by_id.get(pid,[])
        if len(statuses)!=size: raise ValueError(f"Parlay {pid} has {len(statuses)} rows; expected {size}")
        vals=status_values(size,statuses,stake,odds)
        original=canonical[pid]
        if vals[3]!=original.get("status"):
            raise ValueError(f"Parlay {pid} workbook/JSON outcome mismatch: {vals[3]} vs {original.get('status')}")
        if vals[5] is not None and not math.isclose(vals[5],float(original["netCAD"]),abs_tol=0.011):
            raise ValueError(f"Parlay {pid} workbook/JSON P/L mismatch")
        p_records.append({"strategy":ps.cell(r,3).value,"size":size,"odds":odds,"status":vals[3],"settled":vals[4],"net":vals[5]})
        for col,val in enumerate(vals,8):caches["Parlays"][ps.cell(r,col).coordinate]=val
    for strategy,start,total in (("Highest Probability",9,14),("Balanced",18,23)):
        if sm.cell(start-2,2).value!=strategy: raise ValueError("Unexpected Summary strategy layout")
        selected=[p for p in p_records if p["strategy"]==strategy]
        for row in range(start,total):
            size=sm.cell(row,2).value
            vals=parlay_totals([p for p in selected if p["size"]==size])
            for col,val in enumerate(vals,3):caches["Summary"][sm.cell(row,col).coordinate]=val
        for col,val in enumerate(parlay_totals(selected),3):caches["Summary"][sm.cell(total,col).coordinate]=val
    for col,val in enumerate(parlay_totals(p_records),3):caches["Summary"][sm.cell(25,col).coordinate]=val
    for strategy,start,total in (("Highest Probability",30,34),("Balanced",38,42)):
        if sm.cell(start-2,2).value!=strategy: raise ValueError("Unexpected leg summary layout")
        selected=[l for l in leg_records if l["strategy"]==strategy]
        for row in range(start,total):
            market=sm.cell(row,2).value
            vals=leg_totals([l for l in selected if l["market"]==market])
            for col,val in enumerate(vals,3):caches["Summary"][sm.cell(row,col).coordinate]=val
        for col,val in enumerate(leg_totals(selected),3):caches["Summary"][sm.cell(total,col).coordinate]=val
    for col,val in enumerate(leg_totals(leg_records),3):caches["Summary"][sm.cell(43,col).coordinate]=val
    # The archive is a separate, non-counting historical snapshot. Keep it readable too.
    archive_statuses={}
    for r in range(22,72):
        pid=archive.cell(r,2).value
        if pid: archive_statuses.setdefault(pid,[]).append(archive.cell(r,14).value)
    for r in range(9,19):
        pid=archive.cell(r,9).value
        if not pid:raise ValueError(f"Missing archive GUID row {r}")
        size=int(archive.cell(r,3).value)
        statuses=archive_statuses.get(pid,[])
        if len(statuses)!=size:raise ValueError(f"Archive {pid} count mismatch")
        vals=status_values(size,statuses,0,1,archive=True)[:4]
        for col,val in enumerate(vals,5):caches["Dec 28 Archive"][archive.cell(r,col).coordinate]=val
    # Compare template formulas to coverage; do not write guesses for unfamiliar formulas.
    for sheet in w:
        actual={c.coordinate for row in sheet for c in row if c.data_type=="f"}
        expected=set(caches.get(sheet.title,{}))
        if actual!=expected:
            raise ValueError(f"{sheet.title}: formula layout changed; missing {sorted(expected-actual)}, unexpected {sorted(actual-expected)}")
    return caches

def cached_matches(path,caches):
    w=load_workbook(path,data_only=True,read_only=True)
    try:
        for title,values in caches.items():
            sheet=w[title]
            # Materialize once; indexing a ReadOnlyWorksheet cell-by-cell reparses XML.
            actual={cell.coordinate:cell.value for row in sheet.iter_rows() for cell in row if hasattr(cell,"coordinate")}
            for addr,expected in values.items():
                observed=actual.get(addr)
                if expected is None:
                    if observed not in (None,""):return False
                elif isinstance(expected,(int,float)):
                    if not isinstance(observed,(int,float)) or not math.isclose(observed,expected,rel_tol=1e-10,abs_tol=1e-9):return False
                elif observed!=expected:return False
        return True
    finally:w.close()

def write_cached_values(path,caches,sheetnames):
    """Patch only cached values in XML exported by openpyxl, retaining every formula
    and all workbook styles/rules. No Excel or additional dependency is required.
    """
    dest=path.with_name(path.stem+".cached.xlsx")
    targets={f"xl/worksheets/sheet{sheetnames.index(title)+1}.xml":values for title,values in caches.items()}
    cell_rx=re.compile(rb'<c\b(?P<attrs>[^>]*?)(?<!/)>(?P<body>.*?)</c>',re.S)
    val_rx=re.compile(rb'<v(?:\s[^>]*)?\s*/>|<v(?:\s[^>]*)?>.*?</v>',re.S)
    try:
        with zipfile.ZipFile(path,"r") as src,zipfile.ZipFile(dest,"w") as out:
            absent=set(targets)-set(src.namelist())
            if absent:raise ValueError(f"Missing sheet XML {absent}")
            for item in src.infolist():
                raw=src.read(item.filename)
                if item.filename in targets:
                    vals=targets[item.filename];written=set()
                    def patch(m):
                        attrs,body=m["attrs"],m["body"]
                        found=re.search(rb'\br="([^"]+)"',attrs)
                        addr=found.group(1).decode("ascii") if found else ""
                        if addr not in vals:return m.group(0)
                        if not re.search(rb'<f(?:\s|>)',body): raise ValueError(f"Expected formula at {addr}")
                        value=vals[addr];written.add(addr)
                        attrs=re.sub(rb'\s+t="[^"]*"',b'',attrs)
                        if value is None or isinstance(value,str):
                            attrs+=b' t="str"'
                            payload=escape(str(value or "")).encode("utf-8")
                        elif isinstance(value,(int,float)) and math.isfinite(value):
                            attrs+=b' t="n"';payload=repr(value).encode("ascii")
                        else:raise ValueError(f"Unsupported cached value at {addr}: {value!r}")
                        match=val_rx.search(body)
                        newval=b"<v>"+payload+b"</v>"
                        body=body[:match.start()]+newval+body[match.end():] if match else body+newval
                        return b"<c"+attrs+b">"+body+b"</c>"
                    raw=cell_rx.sub(patch,raw)
                    if written!=set(vals):raise ValueError(f"Missing formula XML cells: {set(vals)-written}")
                out.writestr(item,raw)
        if not cached_matches(dest,caches):raise ValueError("Cached values failed readback verification")
        os.replace(dest,path)
    finally:
        if dest.exists():dest.unlink()

def sync(cat,folder=DEST):
    f=folder/f"Hoist-{cat}-Performance.xlsx"
    data=json.loads((folder/f"hoist-{cat}-performance.json").read_text(encoding="utf-8"))
    w=load_workbook(f);ps=w["Parlays"];ls=w["Leg Results"];ds=w["Daily Captures"];sm=w["Summary"];changed=False
    changed|=put(ps,5,2,"Paper test, CAD. Verified voids excluded; losses settle after all legs are verified.")
    changed|=put(ls,5,2,"Each row is one captured leg. NHL final statistics or confirmed scratches determine status.")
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
        # Keep the actual Excel formulas consistent with the JSON settlement,
        # not just the saved formula caches. Confirmed voids are not open legs.
        prefix = f"'Leg Results'!$B$7:$B${endl},B{r},'Leg Results'!$O$7:$O${endl}"
        voids = f'COUNTIFS({prefix},"void")'
        unresolved = f'COUNTIFS({prefix},"unresolved")'
        changed|=put(ps,r,10,f'=E{r}-H{r}-I{r}-{voids}')
        changed|=put(ps,r,11,f'=IF(H{r}=E{r},"hit",IF(AND(J{r}=0,I{r}>0),"miss",IF({voids}+{unresolved}>0,"void/unresolved","pending")))')
        changed|=put(ps,r,13,f'=IF(K{r}="hit",ROUND(G{r}*(F{r}-1),2),IF(K{r}="miss",-G{r},IF({voids}=E{r},0,"")))')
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
    caches=expected_results(w,pmap,lmap,data)
    # openpyxl drops all cached values when saving. Rebuild them even if the
    # worksheet inputs have not changed, so already-blank files are repaired.
    repair=changed or not cached_matches(f,caches)
    if repair:
        w.calculation.calcMode="autoNoTable";w.calculation.fullCalcOnLoad=True;w.calculation.forceFullCalc=True
        t=f.with_name(f.stem+".tmp.xlsx")
        try:
            w.save(t)
            write_cached_values(t,caches,w.sheetnames)
            # Confirm both the formula cells and the cached results survived.
            check=load_workbook(t,read_only=True)
            try:
                for title,values in caches.items():
                    actual={cell.coordinate for row in check[title].iter_rows() for cell in row if getattr(cell,"data_type",None)=="f"}
                    if actual!=set(values):raise ValueError(f"{title}: formula coverage changed after export")
            finally:check.close()
            os.replace(t,f)
        finally:
            if t.exists():t.unlink()
        changed=True
    w.close()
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
