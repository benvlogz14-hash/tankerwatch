"""Forward test with pretend money, on real prices, without the app: writes down today's wishes of all Race rules BEFORE the next price is known.
Run once after every trading day: python results/live/ledger.py. Old days never change. Git history proves when each day was written. Never trades."""
import asyncio,json,sys; from datetime import datetime,timezone; from pathlib import Path
H=Path(__file__).resolve().parent; sys.path.insert(0,str(H.parents[1])); from tankerwatch.trading import race
async def main():
    now=datetime.now(timezone.utc); f=H/"journal.json"; j=json.loads(f.read_text()) if f.exists() else {}; p=await race.fetch(now.date()); n=race.record(j,p,now,await race.fetch_curves(now.date())); race.judge(j,p); f.write_text(json.dumps(j,indent=1)); s=race.standings(j,p); w=race.week_view(j,p); L=s["dates"]
    o=["# Pretend money on live prices","",f"Started {s['start']}, {s['days']} day(s) written down, {s['days_traded']} traded. Last day: {L[-1]}. Every pot began with $1,000, half USO and half BNO.","","| pot | money now | last day | last 5 days | against holding | worst fall | in oil |","|---|---|---|---|---|---|---|"]
    for x in s["pots"]:
        l=x["line"]; d=lambda k:l[-1]-(l[-1-k] if len(l)>k else race.POT); o.append(f"| {x['label']} | ${x['money']:,.2f} | {d(1):+,.2f} | {d(5):+,.2f} | {'-' if x['id']=='hold' else format(x['ahead'],'+,.2f')} | {x['worst_fall']:.0%} | {sum(x['in_oil'].values())/2:.0%} |")
    o+=["",f"Drop calls right so far: {w['calls_right']} of {w['calls_checked']}. Without any call oil was lower a week later in {w['moments_down']} of {w['moments']} checks.","","First two weeks: only a check that everything works. Not advice, no real money."]
    (H/"README.md").write_text("\n".join(o)+"\n"); print(n,"day(s) added"); print("\n".join(o))
asyncio.run(main())
