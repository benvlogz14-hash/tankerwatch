"""Render buildlog/log.json -> buildlog/index.html (live build-log artifact)."""
import json, html, pathlib, datetime
HERE = pathlib.Path(__file__).parent
log = json.loads((HERE / "log.json").read_text())
log["updated"] = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
PAL = {"turquoise": "#7FD8D0", "yellow": "#FFE9A3", "coral": "#FFB4A2", "lavender": "#CDB4F0", "blue": "#AEDFF7"}
def esc(s): return html.escape(str(s))
status_color = {"done": PAL["turquoise"], "running": PAL["yellow"], "queued": "#E5E7EB", "blocked": PAL["coral"], "review": PAL["lavender"]}
tasks = "".join(
    f'<li class="task"><span class="dot" style="background:{status_color.get(t["status"],"#ddd")}"></span>'
    f'<div><div class="tname">{esc(t["name"])}</div><div class="tdesc">{esc(t.get("detail",""))}</div></div>'
    f'<span class="pill">{esc(t["status"])}</span></li>' for t in log["tasks"])
now = "".join(f'<li><b>{esc(n["who"])}</b> — {esc(n["what"])}</li>' for n in log.get("now", []))
entries = "".join(
    f'<li class="entry"><time>{esc(e["time"])}</time><div class="ebody"><p>{esc(e["text"])}</p>'
    + ("".join(f'<figure><img loading="lazy" src="shots/{esc(s["file"])}" alt="{esc(s.get("caption",""))}"><figcaption>{esc(s.get("caption",""))}</figcaption></figure>' for s in e.get("shots", [])))
    + '</div></li>' for e in reversed(log["entries"]))
mock = (HERE/"mockups.html").read_text() if (HERE/"mockups.html").exists() else ""
files = "".join(f'<li><code>{esc(f)}</code></li>' for f in log.get("files", []))
done = sum(1 for t in log["tasks"] if t["status"] == "done"); total = len(log["tasks"])
page = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>TankerWatch build log</title>
<meta name="claude:search" content="Live build log for TankerWatch, a tanker-tracking and oil-signal trading desktop app under construction. Shows the task board, a timeline of progress notes with small screenshots, and the files written so far. Looks like a white pastel status page with a progress bar. Also called a progress tracker or dev journal.">
<style>
:root{{--turquoise:{PAL['turquoise']};--yellow:{PAL['yellow']};--coral:{PAL['coral']};--lavender:{PAL['lavender']};--blue:{PAL['blue']};--ink:#1F2430;--muted:#6B7280;--border:rgba(31,36,48,.08)}}
*{{box-sizing:border-box}} body{{margin:0;font-family:"Segoe UI Variable","Segoe UI",-apple-system,system-ui,sans-serif;color:var(--ink);background:
radial-gradient(1200px 600px at 10% -10%,rgba(127,216,208,.35),transparent 60%),radial-gradient(900px 500px at 100% 0%,rgba(205,180,240,.35),transparent 60%),radial-gradient(800px 500px at 50% 100%,rgba(255,233,163,.35),transparent 60%),#fff;min-height:100vh}}
.wrap{{max-width:1100px;margin:0 auto;padding:28px 20px 60px}}
header{{display:flex;align-items:center;gap:14px;margin-bottom:18px}}
.logo{{width:44px;height:44px;border-radius:8px;background:linear-gradient(135deg,var(--turquoise),var(--blue));display:grid;place-items:center;box-shadow:0 6px 18px rgba(127,216,208,.45)}}
h1{{font-size:22px;margin:0;font-weight:600}} .sub{{color:var(--muted);font-size:13px}}
.glass{{background:rgba(255,255,255,.72);backdrop-filter:blur(18px) saturate(140%);-webkit-backdrop-filter:blur(18px) saturate(140%);border:1px solid var(--border);border-radius:10px;box-shadow:0 10px 30px rgba(31,36,48,.06)}}
.grid{{display:grid;grid-template-columns:340px 1fr;gap:18px}} @media(max-width:860px){{.grid{{grid-template-columns:1fr}}}}
.card{{padding:16px 18px}} h2{{font-size:13px;text-transform:uppercase;letter-spacing:.08em;color:var(--muted);margin:0 0 12px;font-weight:600}}
.bar{{height:10px;border-radius:6px;background:rgba(31,36,48,.06);overflow:hidden;margin:6px 0 4px}} .bar i{{display:block;height:100%;background:linear-gradient(90deg,var(--turquoise),var(--lavender));width:{(100*done/total) if total else 0:.0f}%}}
ul{{list-style:none;margin:0;padding:0}} .task{{display:flex;gap:10px;align-items:flex-start;padding:9px 0;border-top:1px solid var(--border)}} .task:first-child{{border-top:0}}
.dot{{width:10px;height:10px;border-radius:3px;margin-top:5px;flex:none}} .tname{{font-size:13.5px;font-weight:600}} .tdesc{{font-size:12px;color:var(--muted)}}
.pill{{margin-left:auto;font-size:11px;padding:2px 8px;border-radius:6px;background:rgba(31,36,48,.05);color:var(--muted);flex:none}}
.entry{{display:grid;grid-template-columns:80px 1fr;gap:12px;padding:12px 0;border-top:1px solid var(--border)}} .entry:first-child{{border-top:0}}
time{{font-size:12px;color:var(--muted);padding-top:2px}} .ebody p{{margin:0 0 8px;font-size:14px;line-height:1.5}}
figure{{margin:6px 0 2px;display:inline-block;vertical-align:top;margin-right:10px}} figure img{{display:block;max-width:360px;width:100%;border-radius:8px;border:1px solid var(--border);image-rendering:auto}} figcaption{{font-size:11px;color:var(--muted);margin-top:4px}}
.files li{{font-size:12px;padding:3px 0}} code{{background:rgba(31,36,48,.05);padding:1px 6px;border-radius:5px}}
.kpis{{display:grid;grid-template-columns:repeat(3,1fr);gap:10px;margin-bottom:14px}} .kpi{{padding:10px 12px;border-radius:8px;background:rgba(255,255,255,.6);border:1px solid var(--border)}} .kpi b{{display:block;font-size:20px;font-weight:600}} .kpi span{{font-size:11px;color:var(--muted)}}
.note{{font-size:12px;color:var(--muted);margin-top:10px}}
</style></head><body><div class="wrap">
<header><div class="logo"><svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="#1F2430" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><path d="M3 16h18l-2 4H5z"/><path d="M5 16V9h10l4 7"/><path d="M8 9V5h4v4"/><path d="M2 20c2 1.5 4 1.5 6 0 2 1.5 4 1.5 6 0 2 1.5 4 1.5 6 0"/></svg></div>
<div><h1>TankerWatch — live build log</h1><div class="sub">Updated {esc(log['updated'])} · {done}/{total} tasks done · {esc(log.get('phase',''))}</div></div></header>
<div class="kpis"><div class="kpi glass"><b>{done}/{total}</b><span>tasks complete</span></div><div class="kpi glass"><b>{len(log.get('files',[]))}</b><span>files written</span></div><div class="kpi glass"><b>{esc(log.get('agents','0'))}</b><span>agents working now</span></div></div>
<div class="grid">
<aside><div class="glass card" style="margin-bottom:18px;border-left:6px solid #FFB000"><h2>Running right now</h2><ul class="now">{now}</ul><p class="note">This page is republished at every milestone; it reloads by itself when a new version is up.</p></div><div class="glass card"><h2>Task board</h2><div class="bar"><i></i></div><ul>{tasks}</ul></div>
<div class="glass card" style="margin-top:18px"><h2>Files so far</h2><ul class="files">{files}</ul></div></aside>
<main><div class="glass card" style="margin-bottom:18px"><h2>Mock-ups (draft — give notes)</h2>{mock}</div><div class="glass card"><h2>Timeline (newest first)</h2><ul>{entries}</ul><p class="note">Screenshots are intentionally low resolution to keep this page cheap to refresh.</p></div></main>
</div></div></body></html>"""
(HERE / "index.html").write_text(page)
print("rendered", len(page), "bytes")
