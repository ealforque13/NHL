"""Fetch permitted FanDuel Ontario data; stop on access errors. Python 3.12."""
import argparse, json, os, re, tempfile, time
from urllib.error import URLError
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen
from urllib.error import HTTPError
from zoneinfo import ZoneInfo
BASE='https://sbapi.on.sportsbook.fanduel.ca/api/'
TEAMS=dict(zip('Anaheim Ducks|Boston Bruins|Buffalo Sabres|Calgary Flames|Carolina Hurricanes|Chicago Blackhawks|Colorado Avalanche|Columbus Blue Jackets|Dallas Stars|Detroit Red Wings|Edmonton Oilers|Florida Panthers|Los Angeles Kings|Minnesota Wild|Montreal Canadiens|Nashville Predators|New Jersey Devils|New York Islanders|New York Rangers|Ottawa Senators|Philadelphia Flyers|Pittsburgh Penguins|San Jose Sharks|Seattle Kraken|St. Louis Blues|Tampa Bay Lightning|Toronto Maple Leafs|Utah Mammoth|Vancouver Canucks|Vegas Golden Knights|Washington Capitals|Winnipeg Jets'.split('|'),'ANA BOS BUF CGY CAR CHI COL CBJ DAL DET EDM FLA LAK MIN MTL NSH NJD NYI NYR OTT PHI PIT SJS SEA STL TBL TOR UTA VAN VGK WSH WPG'.split()))
class TemporaryFailure(Exception): pass

def fetch(endpoint, _retry=True, **params):
    key=os.environ.get('FANDUEL_APP_KEY','')
    if not key or key != key.strip() or not re.fullmatch(r'[A-Za-z0-9_-]+',key):
        raise SystemExit('FANDUEL_APP_KEY missing or malformed; check repository secret.')
    params['_ak']=key
    print(f'Requesting {endpoint}; application key present; parameters: '+', '.join(k for k in params if k!='_ak'),flush=True)
    try:
        with urlopen(BASE+endpoint+'?'+urlencode(params),timeout=30) as r: return json.load(r)
    except HTTPError as exc:
        body=exc.read(8192).decode('utf-8',errors='replace').lower()
        # Report only fixed diagnostic labels, never raw server content or credentials.
        hints=[]
        for label,pattern in [('application key',r'api.?key|application.?key|invalid.?key|_ak'),('geographic restriction',r'geolocation|geo.?block|jurisdiction|region|country'),('access restriction',r'forbidden|access denied|unauthorized|not authorized'),('missing or invalid parameter',r'parameter|required field|missing field|invalid request'),('rate limit',r'rate limit|too many requests')]:
            if re.search(pattern,body): hints.append(label)
        print(f'HTTP {exc.code}; response type: '+str(exc.headers.get_content_type()),flush=True)
        print('Response indicators: '+(', '.join(hints) if hints else 'none recognized'),flush=True)
        if exc.code == 408 and not hints:
            if _retry:
                time.sleep(5)
                params.pop('_ak',None)
                return fetch(endpoint, _retry=False, **params)
            raise TemporaryFailure('HTTP 408 after one retry') from None
        raise SystemExit('FanDuel request failed; existing odds file left unchanged. No automatic retry.') from None
    except (TimeoutError, URLError) as exc:
        if isinstance(exc, TimeoutError) or isinstance(getattr(exc,'reason',None),TimeoutError):
            if _retry:
                time.sleep(5)
                params.pop('_ak',None)
                return fetch(endpoint, _retry=False, **params)
            raise TemporaryFailure('Request timed out') from None
        raise SystemExit('Network request failed; existing odds file left unchanged.') from None
def events(doc):
    out={}
    for e in doc['attachments']['events'].values():
        names=e['name'].split(' @ ')
        if len(names)!=2 or any(n not in TEAMS for n in names) or e.get('inPlay'): continue
        dt=datetime.fromisoformat(e['openDate'].replace('Z','+00:00'))
        out[str(e['eventId'])]={'date':dt.astimezone(ZoneInfo('America/Toronto')).date().isoformat(),'away':TEAMS[names[0]],'home':TEAMS[names[1]],'start':dt.isoformat(),'prices':[]}
    return out
def extract(doc, games):
    for m in doc['attachments']['markets'].values():
        g=games.get(str(m['eventId'])); t=m['marketType']
        if not g or m.get('marketStatus')!='OPEN' or m.get('inPlay'): continue
        if t=='MONEY_LINE': kind,line='moneyline',1
        elif t=='ANY_TIME_GOAL_SCORER': kind,line='goals',1
        elif t=='FIRST_GOAL_SCORER': kind,line='firstgoal',1
        else:
            match=re.fullmatch(r'PLAYER_TO_(?:SCORE|RECORD)_(\d+)\+_(GOALS|POINTS|ASSISTS|SHOTS_ON_GOAL)',t)
            if not match: continue
            line=int(match[1]); kind={'GOALS':'goals','POINTS':'points','ASSISTS':'assists','SHOTS_ON_GOAL':'shots'}[match[2]]
        for r in m['runners']:
            odds=r.get('winRunnerOdds',{}).get('americanDisplayOdds',{}).get('americanOddsInt')
            if r.get('runnerStatus')!='ACTIVE' or not isinstance(odds,int) or abs(odds)<100: continue
            name=r['runnerName']; team=TEAMS.get(name) if kind=='moneyline' else None
            if kind=='moneyline' and not team: continue
            row={'market':kind,'line':line,'name':name,'team':team,'odds':odds}
            g['prices']=[p for p in g['prices'] if (p['market'],p['line'],p['name'])!=(kind,line,name)]; g['prices'].append(row)
def main():
    p=argparse.ArgumentParser();p.add_argument('--schedule');p.add_argument('--event',action='append',default=[]);p.add_argument('--output',default='data/odds.json');a=p.parse_args()
    offline=bool(a.schedule)
    doc=json.loads(Path(a.schedule).read_text()) if offline else fetch('content-managed-page',page='CUSTOM',customPageId='nhl',pbHorizontal='false',timezone='America/Toronto')
    games=events(doc);extract(doc,games)
    if offline:
        for f in a.event: extract(json.loads(Path(f).read_text()),games)
    else:
        failed=[]
        for eid,g in games.items():
            try:
                extract(fetch('event-page',eventId=eid,tab='same-game-parlay-',useCombinedTouchdownsVirtualMarket='true',useQuickBets='true'),{eid:g})
            except TemporaryFailure as exc:
                failed.append(eid)
                print(f'Event {eid}: {exc}; retaining only fresh schedule prices, stopping further requests this run.',flush=True)
                break
        # Schedule prices were retrieved this run; never relabel old cached prices as fresh.
        if not any(row['market'] in ('goals','points','assists','shots') for g in games.values() for row in g['prices']):
            raise SystemExit('No fresh player prop prices; existing odds file left unchanged.')
        print(f'Partial refresh: {bool(failed)}',flush=True)
    result={'source':'FanDuel Ontario','snapshot':offline,'updatedAt':None if offline else datetime.now(timezone.utc).isoformat(),'games':list(games.values()),'partial':False if offline else bool(failed)}
    path=Path(a.output);path.parent.mkdir(parents=True,exist_ok=True)
    if not offline:
        try: previous=json.loads(path.read_text())
        except (OSError, ValueError): previous={}
        now=datetime.now(timezone.utc)
        def key(g): return (g['date'],g['away'],g['home'])
        old={key(g):g for g in previous.get('games',[]) if not previous.get('snapshot') and datetime.fromisoformat(g['start'])>now}
        for g in result['games']:
            prior=old.pop(key(g),{})
            fresh={(r['market'],r['line']) for r in g['prices']}
            for r in g['prices']: r['updatedAt']=result['updatedAt']
            for r in prior.get('prices',[]):
                if (r['market'],r['line']) not in fresh and previous.get('updatedAt'):
                    g['prices'].append({**r,'updatedAt':r.get('updatedAt') or previous['updatedAt']})
        # Preserve absent upcoming matchups only during an explicitly partial refresh.
        if result['partial'] and previous.get('updatedAt'):
            for g in old.values():
                g['prices']=[{**r,'updatedAt':r.get('updatedAt') or previous['updatedAt']} for r in g['prices']]
                result['games'].append(g)
    with tempfile.NamedTemporaryFile(mode='w',dir=path.parent,delete=False) as f: json.dump(result,f,ensure_ascii=False); temp=f.name
    os.replace(temp,path);print(len(games),'games;',sum(len(g['prices']) for g in games.values()),'prices')
if __name__=='__main__': main()
