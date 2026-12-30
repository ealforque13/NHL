"""Offline regression tests. Never use live odds or external NHL endpoints."""
import copy, datetime as dt, json, pathlib, shutil, tempfile, unittest
from unittest.mock import patch
from openpyxl import load_workbook
import hoist_paper_test as h
import hoist_paper_test_excel as excel

class TestPaper(unittest.TestCase):
    def test_history(self):
        records=h.load_records()
        for cat,d in records.items():
            seed=next(day for day in d["days"] if day["date"]=="2026-12-30")
            self.assertEqual(len(seed["parlays"]),10)
            self.assertEqual(sum(p["legCount"] for p in seed["parlays"]),50)
            self.assertEqual(h.captured_keys(seed),h.KEYS)
            for p in seed["parlays"]:
                self.assertEqual(p["parlayId"],h.guid(cat,"2026-12-30",p["strategy"],p["legCount"]))
                # Historical results may settle after installation.
    def test_grade(self):
        game={"id":1,"gameState":"OFF","awayTeam":{"abbrev":"WSH"},"homeTeam":{"abbrev":"NYI"}}
        box={**game,"playerByGameStats":{"awayTeam":{"forwards":[{"name":{"default":"R. Leonard"},"goals":1,"assists":0,"points":1,"sog":4,"toi":"15:30"}],"defense":[]}}}
        l={"team":"WSH","player":"Ryan Leonard","matchup":"WSH @ NYI","market":"shots","threshold":2,"status":"pending"}
        with patch.object(h,"boxscore",return_value=box):
            self.assertEqual(h.actual_for_leg(l,game)[0],4)
            self.assertIsNone(h.actual_for_leg({**l,"player":"Unknown Player"},game))
            self.assertIsNone(h.actual_for_leg(l,{**game,"gameState":"LIVE"}))
            zero={**box,"playerByGameStats":{"awayTeam":{"forwards":[{"name":{"default":"R. Leonard"},"toi":"0:00","sog":0}],"defense":[]}}}
            with patch.object(h,"boxscore",return_value=zero):self.assertIsNone(h.actual_for_leg(l,game))
        p={"stakeCAD":10,"decimalOdds":10.5,"legs":[{"status":"hit"},{"status":"pending"}]}
        h.settle(p);self.assertEqual(p["status"],"pending");self.assertIsNone(p["netCAD"])
        p["legs"][1]["status"]="hit";h.settle(p);self.assertEqual(p["netCAD"],95)
        p["legs"][1]["status"]="miss";h.settle(p);self.assertEqual(p["netCAD"],-10)
        p["legs"][1]["status"]="unresolved";h.settle(p);self.assertEqual(p["status"],"void/unresolved")
    def test_pregame_guards(self):
        et=h.ET;day="2026-12-31";early=dt.datetime(2026,12,31,19,tzinfo=et)
        games=[{"awayTeam":{"abbrev":"WSH"},"homeTeam":{"abbrev":"NYI"}}]
        raw=[{"key":json.dumps([day,"WSH","NYI","shots",2,n,"WSH"]),"odds":"2.20","model":"70%"} for n in ("One Player","Two Player","Three Player")]
        with patch.object(h,"now",return_value=early-dt.timedelta(hours=2)):
            p=h.make_parlay("10x",day,"Balanced",3,10.65,raw,early.isoformat(),early,games)
            self.assertEqual(p["parlayId"],h.guid("10x",day,"Balanced",3))
            self.assertNotEqual(p["parlayId"],h.guid("10x",day,"Highest Probability",3))
            with self.assertRaises(ValueError):h.make_parlay("10x",day,"Balanced",3,10.65,raw[:2],early.isoformat(),early,games)
            with self.assertRaises(ValueError):h.make_parlay("10x",day,"Balanced",3,12,raw,early.isoformat(),early,games)
        with patch.object(h,"now",return_value=early):
            with self.assertRaises(ValueError):h.make_parlay("10x",day,"Balanced",3,10.65,raw,early.isoformat(),early,games)
    def test_excel_append_and_idempotence(self):
        for cat in h.CATS:
            with tempfile.TemporaryDirectory() as td:
                folder=pathlib.Path(td)
                j=folder/f"hoist-{cat}-performance.json";x=folder/f"Hoist-{cat}-Performance.xlsx"
                shutil.copy(h.DEST/j.name,j);shutil.copy(h.DEST/x.name,x)
                original=json.loads(j.read_text());data=copy.deepcopy(original)
                day=copy.deepcopy(data["days"][-1]);newday=(dt.date.fromisoformat(day["date"])+dt.timedelta(days=1)).isoformat();day["date"]=newday;day["earliestGame"]=newday+"T19:00:00-05:00"
                for p in day["parlays"]:
                    p["parlayId"]=h.guid(cat,day["date"],p["strategy"],p["legCount"])
                    p["capturedAt"]=newday+"T08:07:00-05:00";p["siteDataUpdated"]=p["capturedAt"]
                    p["status"]="pending";p["netCAD"]=None
                    for l in p["legs"]: l.update(parlayId=p["parlayId"],status="pending",result=None,source=None,evidenceUrl=None)
                h.refresh_day(day);data["days"].append(day);j.write_text(json.dumps(data))
                self.assertTrue(excel.sync(cat,folder))
                w=load_workbook(x);ps=w["Parlays"];ls=w["Leg Results"]
                total=sum(len(d["parlays"]) for d in data["days"])
                legs=sum(p["legCount"] for d in data["days"] for p in d["parlays"])
                self.assertEqual(ps.max_row,total+6);self.assertEqual(ls.max_row,legs+6)
                self.assertIn(f"$C${total+6}",w["Summary"]["C9"].value)
                self.assertIn(f"$O${legs+6}",ps.cell(total+6,8).value)
                self.assertEqual(ls.cell(legs+6,15).value,"pending")
                self.assertTrue(len(ps.conditional_formatting)>0);self.assertTrue(len(ls.conditional_formatting)>0)
                self.assertIn("Dec 28 Archive",w.sheetnames);w.close()
                self.assertFalse(excel.sync(cat,folder))

if __name__=="__main__":unittest.main(verbosity=2)
