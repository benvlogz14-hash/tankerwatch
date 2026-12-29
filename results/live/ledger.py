"""Forward test with pretend money, on real prices, without the app: writes down today's wishes of all Race rules BEFORE the next price is known.
Run once after every trading day: python results/live/ledger.py. Old days never change. Git history proves when each day was written. Never trades."""
import asyncio,json,sys; from datetime import datetime,timezone; from pathlib import Path; import numpy as np,pandas as pd
H=Path(__file__).resolve().parent; sys.path.insert(0,str(H.parents[1])); from tankerwatch.trading import race
MIX={"oil":"USO","stocks":"SPY","bonds":"TLT","gold":"GLD"}
async def mix_prices(today):
    from tankerwatch.ingest.prices import PricesConnector
    c=PricesConnector(); o={}
    for n,t in MIX.items(): o[n]=pd.Series({x.ts.date():float(x.close) for x in await c.fetch_history(t,400) if x.ts.date()<today and x.close and x.close>0}).sort_index()
    return pd.DataFrame(o).dropna()
def mix_record(j,p,now):
    """Four equal parts, evened out at the first trading day of a month. Oil only while USO is over its 100-day average. The oil wish is saved before the next price is known."""
    m=j.setdefault("mix",{}); start=min(m) if m else p.index[-1].isoformat(); w=p.oil>p.oil.rolling(100).mean()
    for d in p.index:
        if d.isoformat()>=start and d.isoformat() not in m: m[d.isoformat()]={"saved":now.isoformat(timespec="seconds"),"late":race.is_late(d,now),"oil_wish":bool(w[d]),"prices":{k:round(float(v),4) for k,v in p.loc[d].items()}}
def mix_money(j,p):
    """Bought at the close after the first saved day, like the Race pots; 0.15 % for every dollar traded. Prices leave out dividends and bond interest."""
    m=j["mix"]; D=sorted(m); q=p.reindex([datetime.fromisoformat(d).date() for d in D]); q=q.fillna(pd.DataFrame([m[d]["prices"] for d in D],q.index)); a=q.to_numpy(float); cash=race.POT; own=np.zeros(4); part=0.; line=[race.POT]
    for i in range(1,len(D)):
        value=own*a[i]; total=cash+value.sum(); wish=m[D[i-1]]["oil_wish"]; want=value.copy()
        if i==1 or D[i][:7]!=D[i-1][:7]: part=total/4; want[:]=part; want[0]=part*wish
        elif wish!=(value[0]>0): want[0]=min(part,cash)*wish if wish else 0.
        fee=race.COST*np.abs(want-value).sum(); want*=1-fee/total if want.sum()+fee>total else 1; cash=total-want.sum()-fee; own=want/a[i]; line.append(cash+want.sum())
    return line,own[0]>0
async def main():
    now=datetime.now(timezone.utc); f=H/"journal.json"; j=json.loads(f.read_text()) if f.exists() else {}; p=await race.fetch(now.date()); n=race.record(j,p,now,await race.fetch_curves(now.date())); race.judge(j,p); mp=await mix_prices(now.date()); mix_record(j,mp,now); ml,oil=mix_money(j,mp); f.write_text(json.dumps(j,indent=1)); s=race.standings(j,p); w=race.week_view(j,p); L=s["dates"]
    o=["# Pretend money on live prices","",f"Started {s['start']}, {s['days']} day(s) written down, {s['days_traded']} traded. Last day: {L[-1]}. Every pot began with $1,000, half USO and half BNO.","","| pot | money now | last day | last 5 days | against holding | worst fall | in oil |","|---|---|---|---|---|---|---|"]
    for x in s["pots"]:
        l=x["line"]; d=lambda k:l[-1]-(l[-1-k] if len(l)>k else race.POT); o.append(f"| {x['label']} | ${x['money']:,.2f} | {d(1):+,.2f} | {d(5):+,.2f} | {'-' if x['id']=='hold' else format(x['ahead'],'+,.2f')} | {x['worst_fall']:.0%} | {sum(x['in_oil'].values())/2:.0%} |")
    d=lambda k:ml[-1]-(ml[-1-k] if len(ml)>k else race.POT); fall=1-min(np.array(ml)/np.maximum.accumulate(ml)); o.append(f"| Four-way mix | ${ml[-1]:,.2f} | {d(1):+,.2f} | {d(5):+,.2f} | {ml[-1]-s['pots'][0]['money']:+,.2f} | {fall:.0%} | {'25%' if oil else '0%'} |")
    late=sum(x["late"] for x in j["days"].values()); o+=["",f"Four-way mix: a quarter each in oil (USO, only while it is over its 100-day average), US stocks (SPY), long bonds (TLT) and gold (GLD). Watch only: the founders' rules allow no trades in it. Dividends are left out. Next oil wish: {'in' if j['mix'][max(j['mix'])]['oil_wish'] else 'out'}.","",f"Written down late: {late} day(s)."]
    o+=["",f"Drop calls right so far: {w['calls_right']} of {w['calls_checked']}. Without any call oil was lower a week later in {w['moments_down']} of {w['moments']} checks.","","First two weeks: only a check that everything works. Not advice, no real money."]
    (H/"README.md").write_text("\n".join(o)+"\n"); print(n,"day(s) added"); print("\n".join(o))
asyncio.run(main())
