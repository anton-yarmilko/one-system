#!/usr/bin/env node
// agents-limits - one view of what every engine in the orchestra has left.
//   agents-limits            table in the terminal
//   agents-limits --brief    one line (for agents: read before dispatching work)
//   agents-limits --json     machine-readable
//   agents-limits serve      live dashboard on http://127.0.0.1:8790 (LaunchAgent ai.agents.limits)
// Sources, all free to read: OpenRouter /key + /credits (no tokens spent), the rate_limits block
// Codex writes into its session logs, and the one Claude Code sends to its statusline
// (captured by cc-statusline-tap.sh). Codex/Claude numbers are as fresh as their last turn.
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";

const HOME = os.homedir();
const STATE = path.join(HOME, ".agents/state");
const PORT = 8790;
let orCache = { at: 0, data: null };

function orKey() {
  try {
    return execFileSync("security", ["find-generic-password", "-s", "jevrouter", "-a", "key", "-w"],
      { encoding: "utf8", stdio: ["ignore", "pipe", "ignore"] }).trim();
  } catch { return null; }
}

async function openrouter(maxAgeMs = 20000) {
  if (orCache.data && Date.now() - orCache.at < maxAgeMs) return orCache.data;
  const key = orKey();
  if (!key) return { error: "no key in Keychain - run: jevrouter-key openrouter" };
  const get = async (p) => {
    const r = await fetch("https://openrouter.ai/api/v1" + p, {
      headers: { Authorization: "Bearer " + key }, signal: AbortSignal.timeout(10000) });
    if (!r.ok) throw new Error(p + " HTTP " + r.status);
    return (await r.json()).data;
  };
  try {
    const [k, c] = await Promise.all([get("/key"), get("/credits")]);
    const fr = k.free_model_daily_requests || {};
    orCache = { at: Date.now(), data: {
      credits_total: c.total_credits, credits_used: c.total_usage,
      credits_left: +(c.total_credits - c.total_usage).toFixed(4),
      key_limit: k.limit, key_left: k.limit_remaining,
      usage_daily: k.usage_daily, usage_weekly: k.usage_weekly, usage_monthly: k.usage_monthly,
      free_used: fr.used, free_limit: fr.limit, free_left: fr.remaining, as_of: Date.now() } };
  } catch (e) {
    return { error: String(e.message || e), stale: orCache.data };
  }
  return orCache.data;
}

// newest Codex session file that carries a rate_limits block
function codex() {
  const root = path.join(HOME, ".codex/sessions");
  const files = [];
  const walk = (d, depth) => {
    let ents = [];
    try { ents = fs.readdirSync(d, { withFileTypes: true }); } catch { return; }
    for (const e of ents) {
      const p = path.join(d, e.name);
      if (e.isDirectory() && depth < 3) walk(p, depth + 1);
      else if (e.name.endsWith(".jsonl")) files.push([fs.statSync(p).mtimeMs, p]);
    }
  };
  walk(root, 0);
  files.sort((a, b) => b[0] - a[0]);
  for (const [mtime, f] of files.slice(0, 8)) {
    const buf = fs.readFileSync(f, "utf8");
    const i = buf.lastIndexOf('"rate_limits":{');
    if (i < 0) continue;
    const line = buf.slice(buf.lastIndexOf("\n", i) + 1, buf.indexOf("\n", i) > 0 ? buf.indexOf("\n", i) : undefined);
    try {
      const find = (o) => o && typeof o === "object" ? (o.rate_limits ?? Object.values(o).map(find).find(Boolean)) : null;
      const rl = find(JSON.parse(line));
      // sessions run on another provider (codex -p openrouter) carry an empty block - skip them
      const windows = rl ? norm({ "5h": rl.primary, week: rl.secondary }) : {};
      if (Object.keys(windows).length) return { windows, plan: rl.plan_type, credits: rl.credits, as_of: mtime };
    } catch { /* partial line, try older file */ }
  }
  return { error: "no Codex session with rate limits yet" };
}

// {name: {used_percent|used_percentage|utilization, resets_at, window_minutes}} -> uniform shape.
// A window whose reset time has passed is reported as fresh (0% used) - the log just predates it.
function norm(obj) {
  const out = {};
  for (const [name, w] of Object.entries(obj || {})) {
    if (!w || typeof w !== "object") continue;
    let used = w.used_percent ?? w.used_percentage ?? w.utilization;
    if (used == null) continue;
    if (used <= 1 && w.utilization != null) used *= 100;
    let reset = w.resets_at;
    if (typeof reset === "string") reset = Date.parse(reset) / 1000;
    const passed = reset && reset * 1000 < Date.now();
    out[name] = { used: passed ? 0 : Math.round(used), left: passed ? 100 : Math.round(100 - used),
                  resets_at: reset ? reset * 1000 : null, reset_passed: !!passed };
  }
  return out;
}

function claude() {
  try {
    const d = JSON.parse(fs.readFileSync(path.join(STATE, "claude-limits.json"), "utf8"));
    const names = { five_hour: "5h", seven_day: "week", seven_day_opus: "week opus", seven_day_sonnet: "week sonnet" };
    const rl = Object.fromEntries(Object.entries(d.rate_limits).map(([k, v]) => [names[k] || k, v]));
    return { windows: norm(rl), model: d.model, as_of: d.seen_at * 1000 };
  } catch {
    return { error: "waiting for the next Claude Code turn (statusline tap)" };
  }
}

function recent(n = 8) {
  try {
    return fs.readFileSync(path.join(STATE, "delegation-cost.tsv"), "utf8").trim().split("\n").slice(1).slice(-n)
      .reverse().map((l) => { const [when, agent, tokens, prompt] = l.split("\t"); return { when, agent, tokens, prompt }; });
  } catch { return []; }
}

async function snapshot() {
  return { at: Date.now(), openrouter: await openrouter(), codex: codex(), claude: claude(), recent: recent() };
}

// Who should conduct right now: the subscription agent with the most headroom; when both are
// nearly spent the conductor runs on OpenRouter credits instead.
function conductor(s) {
  const head = (a) => {
    const w = a.windows || {};
    const vals = Object.values(w).map((x) => x.left);
    return vals.length ? Math.min(...vals) : null;
  };
  const cx = head(s.codex), cl = head(s.claude);
  if (cx != null && cx >= 15 && (cl == null || cx >= cl)) return { who: "codex", why: `Codex has ${cx}% left` };
  if (cl != null && cl >= 15) return { who: "claude", why: `Claude has ${cl}% left` + (cx != null ? `, Codex ${cx}%` : "") };
  if (cl == null && cx != null && cx < 15) return { who: "claude", why: `Codex down to ${cx}%; Claude limits not reported yet` };
  return { who: "codex@openrouter", why: "both subscriptions nearly spent - conduct on OpenRouter credits" };
}

const pct = (w) => w ? `${w.left}% left` + (w.resets_at ? ` (reset ${new Date(w.resets_at).toLocaleString("uk-UA", { weekday: "short", hour: "2-digit", minute: "2-digit" })})` : "") : "-";
const age = (t) => { const m = Math.round((Date.now() - t) / 60000); return m < 1 ? "now" : m < 90 ? `${m}m ago` : `${Math.round(m / 60)}h ago`; };

function brief(s) {
  const o = s.openrouter, parts = [];
  for (const [n, a] of [["codex", s.codex], ["claude", s.claude]]) {
    parts.push(a.error ? `${n}: n/a` : `${n}: ` + Object.entries(a.windows).map(([k, w]) => `${k} ${w.left}%`).join(" "));
  }
  parts.push(o.error ? "openrouter: " + o.error : `openrouter: $${o.credits_left} credits, free ${o.free_left}/${o.free_limit} req today`);
  return parts.join(" | ") + ` | conductor: ${s.conductor.who}`;
}

function table(s) {
  const L = [];
  const o = s.openrouter;
  L.push("ENGINE       WINDOW       LEFT");
  for (const [n, a] of [["Codex", s.codex], ["Claude", s.claude]]) {
    if (a.error) { L.push(`${n.padEnd(12)} -            ${a.error}`); continue; }
    for (const [k, w] of Object.entries(a.windows)) L.push(`${n.padEnd(12)} ${k.padEnd(12)} ${pct(w)}`);
    L.push(`${"".padEnd(12)} as of ${age(a.as_of)}${a.plan ? ", plan " + a.plan : ""}`);
  }
  if (o.error) L.push(`OpenRouter   -            ${o.error}`);
  else {
    L.push(`OpenRouter   credits      $${o.credits_left} of $${o.credits_total} (today $${(o.usage_daily || 0).toFixed(4)})`);
    L.push(`OpenRouter   key cap      $${(+o.key_left).toFixed(2)} of $${o.key_limit}`);
    L.push(`OpenRouter   free models  ${o.free_left} of ${o.free_limit} requests today`);
  }
  L.push(`\nConductor now: ${s.conductor.who} - ${s.conductor.why}`);
  return L.join("\n");
}

const PAGE = `<!doctype html><html lang="uk"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Agent Limits</title>
<style>
:root{--bg:#f6f6f4;--card:#fff;--ink:#1d1d1b;--mute:#6b6b66;--line:#e4e4df;--ok:#2f8f4e;--warn:#c48a12;--bad:#c8402f;--bar:#ececE7}
@media (prefers-color-scheme:dark){:root{--bg:#141413;--card:#1e1e1c;--ink:#ecece8;--mute:#9a9a93;--line:#2e2e2b;--bar:#2a2a27}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.45 -apple-system,BlinkMacSystemFont,"SF Pro Text",sans-serif}
main{max-width:980px;margin:0 auto;padding:24px 16px}
header{display:flex;justify-content:space-between;align-items:baseline;gap:12px;flex-wrap:wrap;margin-bottom:16px}
h1{font-size:20px;margin:0}.mute{color:var(--mute)}
.cond{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 14px;margin-bottom:16px}
.cond b{font-size:16px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:12px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px}
.card h2{font-size:15px;margin:0 0 10px;display:flex;justify-content:space-between}
.row{margin:10px 0}.row .top{display:flex;justify-content:space-between;font-variant-numeric:tabular-nums}
.bar{height:8px;background:var(--bar);border-radius:4px;overflow:hidden;margin-top:4px}
.bar i{display:block;height:100%;border-radius:4px}
table{width:100%;border-collapse:collapse;font-size:13px;font-variant-numeric:tabular-nums}
td,th{text-align:left;padding:6px 8px;border-bottom:1px solid var(--line)}th{color:var(--mute);font-weight:500}
td.p{color:var(--mute);max-width:360px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.err{color:var(--warn)}
</style></head><body><main>
<header><h1>Ліміти агентів</h1><span class="mute" id="upd">завантаження…</span></header>
<div class="cond" id="cond"></div>
<div class="grid" id="grid"></div>
<h2 style="font-size:15px;margin:20px 0 8px">Останні делегування</h2>
<div class="card" style="padding:0;overflow-x:auto"><table id="rec"></table></div>
</main><script>
const color=l=>l>=40?"var(--ok)":l>=15?"var(--warn)":"var(--bad)";
const esc=s=>String(s??"").replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const when=t=>t?new Date(t).toLocaleString("uk-UA",{weekday:"short",hour:"2-digit",minute:"2-digit"}):"";
const ago=t=>{const m=Math.round((Date.now()-t)/6e4);return m<1?"щойно":m<90?m+" хв тому":Math.round(m/60)+" год тому"};
function row(label,left,sub,p){p=p??parseFloat(left);return '<div class="row"><div class="top"><span>'+esc(label)+'</span><b>'+esc(left)+'</b></div><div class="bar"><i style="width:'+Math.max(0,Math.min(100,p))+'%;background:'+color(p)+'"></i></div>'+(sub?'<div class="mute" style="font-size:12px;margin-top:2px">'+esc(sub)+'</div>':'')+'</div>'}
function agent(name,a){let h='<div class="card"><h2>'+name+(a.as_of?'<span class="mute" style="font-weight:400;font-size:12px">дані '+ago(a.as_of)+'</span>':'')+'</h2>';
 if(a.error)return h+'<div class="err">'+esc(a.error)+'</div></div>';
 for(const[k,w]of Object.entries(a.windows))h+=row(k==="5h"?"Вікно 5 год":k==="week"?"Тиждень":k,w.left+"%",w.reset_passed?"вікно вже оновилось":"скидання "+when(w.resets_at));
 if(a.plan)h+='<div class="mute" style="font-size:12px">план: '+esc(a.plan)+'</div>';return h+'</div>'}
function orc(o){let h='<div class="card"><h2>OpenRouter'+(o.as_of?'<span class="mute" style="font-weight:400;font-size:12px">'+ago(o.as_of)+'</span>':'')+'</h2>';
 if(o.error)return h+'<div class="err">'+esc(o.error)+'</div></div>';
 const cp=o.credits_total?o.credits_left/o.credits_total*100:0, kp=o.key_limit?o.key_left/o.key_limit*100:100, fp=o.free_limit?o.free_left/o.free_limit*100:0;
 h+=row("Кредити","$"+o.credits_left+" з $"+o.credits_total,"сьогодні $"+(+o.usage_daily||0).toFixed(4)+" · місяць $"+(+o.usage_monthly||0).toFixed(4),cp);
 h+=row("Ліміт ключа","$"+(+o.key_left).toFixed(2)+" з $"+o.key_limit,"",kp);
 h+=row("Безкоштовні моделі",o.free_left+" з "+o.free_limit+" запитів","на сьогодні",fp);
 return h+'</div>'}
async function tick(){try{const s=await (await fetch("/api/limits")).json();
 document.getElementById("cond").innerHTML='Диригент зараз: <b>'+esc(s.conductor.who)+'</b> <span class="mute">— '+esc(s.conductor.why)+'</span>';
 document.getElementById("grid").innerHTML=agent("Codex (ChatGPT)",s.codex)+agent("Claude Code",s.claude)+orc(s.openrouter);
 document.getElementById("rec").innerHTML='<tr><th>Коли</th><th>Виконавець</th><th>Токени / вартість</th><th>Завдання</th></tr>'+(s.recent.length?s.recent.map(r=>'<tr><td>'+esc(r.when)+'</td><td>'+esc(r.agent)+'</td><td>'+esc(r.tokens)+'</td><td class="p">'+esc(r.prompt)+'</td></tr>').join(""):'<tr><td colspan="4" class="mute">ще нічого</td></tr>');
 document.getElementById("upd").textContent="оновлено "+new Date().toLocaleTimeString("uk-UA")+" · кожні 10 с";
}catch(e){document.getElementById("upd").textContent="сервіс недоступний: "+e}}
tick();setInterval(tick,10000);
</script></body></html>`;

async function full() { const s = await snapshot(); s.conductor = conductor(s); return s; }

const arg = process.argv[2];
if (arg === "serve") {
  http.createServer(async (req, res) => {
    if (req.url.startsWith("/api/limits")) {
      res.writeHead(200, { "Content-Type": "application/json", "Cache-Control": "no-store" });
      res.end(JSON.stringify(await full()));
    } else {
      res.writeHead(200, { "Content-Type": "text/html; charset=utf-8" });
      res.end(PAGE);
    }
  }).listen(PORT, "127.0.0.1", () => console.log(`agent limits at http://127.0.0.1:${PORT}`));
} else {
  const s = await full();
  console.log(arg === "--json" ? JSON.stringify(s, null, 1) : arg === "--brief" ? brief(s) : table(s));
}
