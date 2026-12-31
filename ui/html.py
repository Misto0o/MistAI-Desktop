"""
ui/html.py — the pywebview frontend (single HTML string, kept separate from
application logic so it's easy to restyle without touching core/).
"""

HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>MistAI</title>
<style>
@import url('https://fonts.googleapis.com/css2?family=Orbitron:wght@500;700&family=DM+Mono:wght@400;500&family=DM+Sans:wght@300;400;500&display=swap');
*{margin:0;padding:0;box-sizing:border-box}
:root{
  --bg:#050709;--surface:#0b1016;--surface2:#101923;--border:rgba(0,217,255,0.12);
  --accent:#00d9ff;--accent2:#5eead4;--green:#34d399;--amber:#fbbf24;--red:#f87171;
  --text:#dff6ff;--muted:#6b8796;--muted2:#7ea3b3;
  /* --muted was #4c6472 (2.9:1 on surface2); #6b8796 is 4.7:1 (WCAG AA). */
  --radius-sm:6px;--radius:8px;--radius-lg:12px;--pill:20px;
  --focus:0 0 0 2px var(--bg),0 0 0 4px var(--accent);
  --ease:.2s;
}
body{
  font-family:'DM Sans',sans-serif;background:var(--bg);color:var(--text);
  height:100vh;display:flex;flex-direction:column;overflow:hidden;
  background-image:
    linear-gradient(rgba(0,217,255,0.035) 1px, transparent 1px),
    linear-gradient(90deg, rgba(0,217,255,0.035) 1px, transparent 1px);
  background-size:28px 28px;
}

header{
  padding:10px 18px;border-bottom:1px solid var(--border);
  display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;flex-shrink:0;
  background:linear-gradient(180deg, rgba(0,217,255,0.05), transparent);
}
.brand{display:flex;align-items:center;gap:8px}
.brand-name{font-family:'Orbitron',sans-serif;font-size:1.05em;font-weight:700;letter-spacing:.12em;color:var(--accent);text-shadow:0 0 8px rgba(0,217,255,0.5)}
.pill{display:flex;align-items:center;gap:5px;font-size:.68em;font-family:'DM Mono',monospace;color:var(--muted2);background:var(--surface2);border:1px solid var(--border);padding:3px 10px;border-radius:20px}
.pill .dot{width:6px;height:6px;border-radius:50%;background:var(--green);box-shadow:0 0 6px var(--green)}
.clock{font-family:'DM Mono',monospace;font-size:.75em;color:var(--muted2);display:flex;gap:8px;align-items:center;background:var(--surface2);border:1px solid var(--border);padding:5px 14px;border-radius:20px}
.clock b{color:var(--text);font-weight:500}
.header-right{display:flex;align-items:center;gap:10px}
.gear-btn{width:30px;height:30px;border-radius:8px;background:var(--surface2);border:1px solid var(--border);color:var(--muted2);cursor:pointer;display:flex;align-items:center;justify-content:center;font-size:.9em;pointer-events:auto;transition:all .2s}
.gear-btn:hover{color:var(--accent);border-color:var(--accent)}

.layout{flex:1;display:flex;overflow:hidden;min-height:0}
.sidebar{width:220px;flex-shrink:0;padding:14px;overflow-y:auto;border-right:1px solid var(--border);display:flex;flex-direction:column;gap:12px}
.sidebar::-webkit-scrollbar{width:3px}
.sidebar::-webkit-scrollbar-thumb{background:rgba(0,217,255,0.15);border-radius:3px}
.card{background:var(--surface);border:1px solid var(--border);border-radius:10px;padding:12px}
.card-title{display:flex;align-items:center;justify-content:space-between;font-size:.72em;font-weight:600;color:var(--accent2);text-transform:uppercase;letter-spacing:.06em;margin-bottom:10px;font-family:'DM Mono',monospace}
.stat-row{display:flex;justify-content:space-between;font-size:.72em;color:var(--muted2);margin-bottom:6px;font-family:'DM Mono',monospace}
.stat-row b{color:var(--text)}
.mini-grid{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-top:8px}
.mini{text-align:center;background:var(--surface2);border-radius:6px;padding:6px 4px}
.mini .v{font-family:'DM Mono',monospace;font-size:.85em;color:var(--accent);font-weight:600}
.mini .l{font-size:.6em;color:var(--muted);text-transform:uppercase;letter-spacing:.04em;margin-top:2px}
/* The Facts and Reminders tiles are buttons that open their popups; same look. */
button.mini{display:block;width:100%;border:none;font:inherit;color:inherit;cursor:pointer}
button.mini .v,button.mini .l{display:block}
button.mini:hover{background:var(--surface)}
.sw{width:30px;height:17px;background:rgba(0,217,255,0.08);border:1px solid var(--border);border-radius:9px;cursor:pointer;position:relative;transition:background .25s;flex-shrink:0;pointer-events:auto}
.sw.on{background:var(--accent);box-shadow:0 0 8px rgba(0,217,255,0.6)}
.sw::after{content:'';position:absolute;width:11px;height:11px;background:#fff;border-radius:50%;top:2px;left:2px;transition:left .25s}
.sw.on::after{left:15px}

.res-link{display:flex;align-items:center;gap:8px;font-size:.72em;color:var(--muted2);font-family:'DM Mono',monospace;text-decoration:none;padding:7px 8px;border-radius:6px;transition:all .2s;margin-bottom:6px;background:var(--surface2);border:1px solid var(--border);cursor:pointer;pointer-events:auto}
.res-link:last-child{margin-bottom:0}
.res-link:hover{color:var(--accent);border-color:var(--accent);box-shadow:0 0 8px rgba(0,217,255,0.15)}
.res-link .ic{font-size:1em}

.center{flex:1;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:16px;padding:20px;position:relative;min-width:0}

/* The orb: the shared look (ui/html.py orb_css, the same as the floating
   orb's page) sized for this page; the disc's green rim says the wake word is on. */
.orb-wrap{width:150px;height:150px;position:relative;--s:150px}
.orb-wrap .disc.active{border-color:rgba(140,236,180,.9)}
/*%ORB_CSS%*/

.mist-title{font-family:'Orbitron',sans-serif;font-size:1.6em;font-weight:700;letter-spacing:.15em;color:var(--text);text-shadow:0 0 14px rgba(0,217,255,0.4)}
.mist-status{font-size:.78em;color:var(--muted2);font-family:'DM Mono',monospace;display:flex;align-items:center;gap:6px;background:var(--surface2);border:1px solid var(--border);padding:5px 14px;border-radius:20px}
.mist-status .dot{width:6px;height:6px;border-radius:50%;background:var(--amber);box-shadow:0 0 6px var(--amber)}
.mist-status.ready .dot{background:var(--green);box-shadow:0 0 6px var(--green)}
.mist-status.listening .dot{background:var(--accent);box-shadow:0 0 6px var(--accent)}

.control-bar{display:flex;gap:22px;margin-top:6px}
.control-item{display:flex;flex-direction:column;align-items:center;gap:6px}
.ctrl-btn{width:44px;height:44px;border-radius:12px;background:var(--surface2);border:1px solid var(--border);color:var(--muted2);cursor:pointer;display:flex;align-items:center;justify-content:center;font-size:1em;pointer-events:auto;transition:all .2s}
.ctrl-btn:hover{border-color:var(--accent);color:var(--accent)}
.ctrl-btn.active{background:var(--accent);color:#04141c;box-shadow:0 0 14px rgba(0,217,255,0.5);border-color:var(--accent)}
.ctrl-label{font-size:.62em;font-family:'DM Mono',monospace;color:var(--muted2);text-transform:uppercase;letter-spacing:.04em;text-align:center}

.convo{width:320px;flex-shrink:0;border-left:1px solid var(--border);display:flex;flex-direction:column;min-height:0}
.convo-head{padding:12px 16px;border-bottom:1px solid var(--border);display:flex;align-items:center;justify-content:space-between}
.convo-head h3{font-family:'Orbitron',sans-serif;font-size:.85em;color:var(--accent);letter-spacing:.05em}
.btn-clear{background:var(--surface2);border:1px solid var(--border);color:var(--muted2);border-radius:6px;padding:5px 10px;font-size:.68em;font-family:'DM Mono',monospace;cursor:pointer;pointer-events:auto;transition:all .2s;text-transform:uppercase;letter-spacing:.03em}
.btn-clear:hover{color:var(--red);border-color:var(--red)}

#chat{flex:1;overflow-y:auto;padding:14px 16px;display:flex;flex-direction:column;gap:6px;scroll-behavior:smooth;min-height:0}
#chat::-webkit-scrollbar{width:3px}
#chat::-webkit-scrollbar-thumb{background:rgba(0,217,255,0.15);border-radius:3px}
.msg{max-width:min(560px,92%);box-sizing:border-box;overflow-wrap:anywhere;padding:8px 12px;border-radius:8px;font-size:.82em;line-height:1.5;animation:fadeUp .2s ease}
@keyframes fadeUp{from{opacity:0;transform:translateY(5px)}to{opacity:1;transform:translateY(0)}}
.msg.user{background:linear-gradient(135deg,#0e3a52,#0a2540);border:1px solid rgba(0,217,255,0.25);align-self:flex-end;border-radius:10px 10px 2px 10px}
.msg.assistant{background:var(--surface2);border:1px solid var(--border);align-self:flex-start;border-radius:2px 10px 10px 10px}
.msg.notice{position:relative;white-space:pre-line;background:rgba(0,217,255,.06);border:1px solid rgba(0,217,255,.18);align-self:center;font-size:.78em;padding-right:28px}
.notice-x{position:absolute;top:4px;right:6px;background:none;border:none;color:var(--muted);cursor:pointer;font-size:1.1em;line-height:1}
.msg.system{background:rgba(251,191,36,.08);border:1px solid rgba(251,191,36,.18);align-self:center;color:var(--amber);font-size:.75em;font-family:'DM Mono',monospace}
.msg.step{background:rgba(0,217,255,.06);border:1px solid var(--border);align-self:flex-start;color:var(--accent2);font-size:.73em;font-family:'DM Mono',monospace;max-width:96%}
.msg.user.voice::before{content:'🎤';margin-right:5px;opacity:.8}
.msg.wake{background:rgba(52,211,153,.08);border:1px solid rgba(52,211,153,.18);align-self:center;color:var(--green);font-size:.74em}
.msg.suggestion{background:rgba(0,217,255,.08);border:1px solid var(--border);align-self:flex-end;font-style:italic;font-size:.8em;color:var(--accent2)}
.msg.memory{background:rgba(94,234,212,.06);border:1px solid rgba(94,234,212,.18);align-self:center;font-size:.72em;color:var(--accent2);font-family:'DM Mono',monospace}
.msg.error{background:rgba(248,113,113,.08);border:1px solid rgba(248,113,113,.25);align-self:center;color:var(--red);font-size:.76em}

.empty{flex:1;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:6px;color:var(--muted);text-align:center;padding:0 16px}
.empty p{font-size:.75em;line-height:1.6;color:var(--muted2)}
.empty .hints{margin-top:12px;display:flex;flex-direction:column;gap:4px;width:100%}
.hint-chip{background:var(--surface2);border:1px solid var(--border);padding:6px 10px;border-radius:14px;font-size:.7em;color:var(--muted2);cursor:pointer;transition:all .2s;pointer-events:auto;font-family:'DM Mono',monospace}
.hint-chip:hover{border-color:var(--accent);color:var(--accent);box-shadow:0 0 10px rgba(0,217,255,0.2)}

/* One block per task (.msg.assistant.turn): a live status line while it runs,
   then a "N steps" chip that opens the step list, and the answer. */
.msg.turn{display:flex;flex-direction:column;gap:6px;width:min(560px,92%);box-sizing:border-box}
.turn-status{display:flex;align-items:center;gap:8px;font-size:.9em;color:var(--accent2);font-family:'DM Mono',monospace}
.turn-spin{width:10px;height:10px;flex-shrink:0;border-radius:50%;border:2px solid rgba(0,217,255,.2);border-top-color:var(--accent);animation:turnSpin .9s linear infinite}
@keyframes turnSpin{to{transform:rotate(360deg)}}
.turn-chip{align-self:flex-start;background:rgba(0,217,255,.06);border:1px solid var(--border);color:var(--muted2);border-radius:12px;padding:2px 10px;font-size:.82em;font-family:'DM Mono',monospace;cursor:pointer}
.turn-chip::after{content:' \\25B8'}
.turn-chip.open::after{content:' \\25BE'}
.turn-chip:hover,.turn-chip:focus-visible{border-color:var(--accent);color:var(--accent)}
.turn-steps{margin:0;padding:0 0 0 20px;font-size:.86em;color:var(--muted2);font-family:'DM Mono',monospace}
.turn-answer{white-space:pre-wrap;overflow-wrap:anywhere}
.turn-answer.failed{color:var(--amber)}
.turn-recap{white-space:pre-line;font-size:.9em;color:var(--accent2);border-top:1px solid var(--border);padding-top:6px}

.convo-input{padding:10px 14px;border-top:1px solid var(--border);display:flex;gap:8px;flex-shrink:0}
#inp{flex:1;background:var(--surface2);border:1px solid var(--border);color:var(--text);padding:8px 12px;border-radius:8px;font-size:.82em;font-family:'DM Sans',sans-serif;transition:border-color .2s, box-shadow .2s;pointer-events:auto;min-width:0}
#inp:focus{outline:none;border-color:var(--accent);box-shadow:0 0 10px rgba(0,217,255,0.2)}
#inp::placeholder{color:var(--muted)}
#inp:disabled{opacity:.4}
.btn-send{width:34px;height:34px;background:var(--accent);border:none;border-radius:8px;color:#04141c;font-size:13px;cursor:pointer;display:flex;align-items:center;justify-content:center;transition:all .2s;flex-shrink:0;pointer-events:auto;box-shadow:0 0 10px rgba(0,217,255,0.4)}
.btn-send:hover:not(:disabled){background:var(--accent2);box-shadow:0 0 16px rgba(0,217,255,0.6)}
.btn-send:disabled{opacity:.35;cursor:not-allowed;box-shadow:none}
#btn-stop{background:var(--red);color:#2c0a0a;box-shadow:0 0 10px rgba(248,113,113,0.4)}
#btn-stop:hover{background:#fca5a5;box-shadow:0 0 16px rgba(248,113,113,0.6)}

.modal{display:none;position:fixed;inset:0;background:rgba(0,5,8,0.8);z-index:1000;align-items:center;justify-content:center;backdrop-filter:blur(2px)}
.modal.open{display:flex}
.modal-content{background:var(--surface);border:1px solid var(--border);border-radius:12px;padding:24px;max-width:400px;width:90%;animation:slideUp .3s ease;box-shadow:0 0 30px rgba(0,217,255,0.15)}
@keyframes slideUp{from{opacity:0;transform:translateY(10px)}to{opacity:1;transform:translateY(0)}}
.modal-title{font-family:'Orbitron',sans-serif;font-size:1em;font-weight:700;margin-bottom:14px;color:var(--accent);letter-spacing:.04em}
.modal-input{width:100%;background:var(--surface2);border:1px solid var(--border);color:var(--text);padding:8px 12px;border-radius:8px;font-size:.86em;font-family:inherit;margin-bottom:12px}
.modal-buttons{display:flex;gap:8px}
.btn-save{flex:1;background:var(--accent);color:#04141c;border:none;padding:8px;border-radius:6px;cursor:pointer;font-size:.8em;font-weight:600}
.btn-save:hover{background:var(--accent2)}
.msg.confirm .confirm-buttons{display:flex;gap:8px;margin-top:8px}
.msg.confirm .confirm-q{white-space:pre-line}
/* A confirmation card: warning and folder on their own lines, the command,
   path or message in a box that wraps and scrolls; Yes / No stay below it. */
.msg.confirm.card{width:min(560px,92%)}
.confirm-warning{color:var(--amber);margin-top:6px}
.confirm-folder,.confirm-label{margin-top:6px;color:var(--muted2);font-size:.92em}
.confirm-folder>span{color:var(--text);font-family:'DM Mono',monospace}
.confirm-warning .drive,.confirm-folder .drive,.confirm-detail .drive{white-space:nowrap}
.confirm-detail{margin-top:2px;padding:8px 10px;max-height:min(220px,28vh);overflow:auto;white-space:pre-wrap;overflow-wrap:anywhere;font-family:'DM Mono',Consolas,monospace;background:var(--surface);border:1px solid var(--border);border-radius:6px;user-select:text}
.btn-cancel{flex:1;background:var(--surface2);color:var(--text);border:1px solid var(--border);padding:8px;border-radius:6px;cursor:pointer;font-size:.8em}
.btn-cancel:hover{border-color:var(--accent)}
.card-note{font-size:.66em;color:var(--muted2);font-family:'DM Mono',monospace;margin-top:6px}
.card-note.error{color:var(--red)}
.card-note:empty{display:none}
select:disabled,.set-btn:disabled{opacity:.45;cursor:not-allowed}
select{background:var(--surface2);color:var(--text);border:1px solid var(--border);padding:6px 8px;border-radius:6px;font-size:.78em;cursor:pointer;font-family:'DM Mono',monospace;pointer-events:auto;width:100%;margin-top:6px}
[hidden]{display:none !important}

/* Settings: a full-window modal (rounded, ~90% of the window) with a rail of
   categories and a search box on the left and the selected pane on the right.
   Rows are a short label, a one-line muted hint and the control. */
.settings-modal .settings-panel{width:90vw;max-width:1100px;height:88vh;max-height:88vh;padding:0;
  display:flex;flex-direction:column;overflow:hidden;border-radius:var(--radius-lg)}
.set-head{display:flex;align-items:center;justify-content:space-between;padding:14px 18px;border-bottom:1px solid var(--border)}
.set-head .modal-title{margin:0}
.set-x{width:30px;height:30px;border-radius:8px;background:var(--surface2);border:1px solid var(--border);color:var(--muted2);font-size:1.1em;cursor:pointer;line-height:1}
.set-x:hover{color:var(--accent);border-color:var(--accent)}
.set-body{flex:1;display:flex;min-height:0}
.set-rail{width:210px;flex-shrink:0;border-right:1px solid var(--border);padding:12px;display:flex;flex-direction:column;gap:10px;overflow-y:auto}
.set-search{margin:0}
.set-cats{display:flex;flex-direction:column;gap:2px}
.set-cat{text-align:left;background:none;border:1px solid transparent;color:var(--muted2);font:.8em 'DM Sans',sans-serif;padding:8px 10px;border-radius:var(--radius-sm);cursor:pointer;transition:all var(--ease)}
.set-cat:hover{color:var(--text);background:var(--surface2)}
.set-cat[aria-selected="true"]{color:var(--accent);background:var(--surface2);border-color:var(--border)}
.set-cat.no-match{opacity:.4}
.set-pane{flex:1;overflow-y:auto;padding:6px 22px 18px;min-width:0}
.set-pane::-webkit-scrollbar{width:3px}
.set-pane::-webkit-scrollbar-thumb{background:rgba(0,217,255,0.15);border-radius:3px}
.set-section{display:none}
.set-section.shown{display:block}
/* While searching, each category with matches is titled, so a result says where it lives. */
.set-section-title{display:none;font:600 .82em 'DM Sans',sans-serif;color:var(--text);margin:18px 0 0;padding-bottom:4px;border-bottom:1px solid var(--border)}
.set-pane.searching .set-section-title{display:block}
.set-group{font:600 .68em 'DM Mono',monospace;color:var(--accent2);text-transform:uppercase;letter-spacing:.06em;margin:16px 0 4px}
.set-row{display:flex;align-items:center;justify-content:space-between;gap:16px;padding:10px 0;border-bottom:1px solid rgba(0,217,255,0.06)}
.set-text{display:flex;flex-direction:column;gap:2px;min-width:0}
/* Wide rows (the Voice picker, the API key): the description keeps at least
   200px and grows; the controls take at most 420px and may shrink (min-width
   0, so a long value never pushes the description); when both no longer fit,
   the controls wrap under the description. */
.set-row-wide{flex-wrap:wrap}
.set-row-wide .set-text{flex:1 1 220px;min-width:200px}
.set-row-wide .set-ctrls{flex:1 1 280px;max-width:420px;min-width:0}
.set-name{font-size:.84em;color:var(--text)}
.set-hint{font-size:.7em;color:var(--muted2);line-height:1.4}
.set-beta{font-size:.72em;border:1px solid currentColor;border-radius:4px;padding:0 4px;opacity:.75}
.set-hint:empty,.set-reason:empty{display:none}
.set-disclosure{font-size:.7em;color:var(--amber);line-height:1.4}
.set-reason{font-size:.7em;color:var(--amber)}
.set-ctrls{display:flex;align-items:center;gap:6px;flex-wrap:wrap;justify-content:flex-end}
.set-select{width:auto;min-width:130px;margin-top:0}
.set-range{width:150px;margin:0;accent-color:var(--accent)}.set-val{min-width:46px;font-size:.72em;color:var(--muted);text-align:right}
.set-input{width:240px;margin:0}
.set-btn{flex:none;width:auto;padding:6px 12px;margin:0}
.set-kbd{font:.75em 'DM Mono',monospace;color:var(--accent);background:var(--surface2);border:1px solid var(--border);border-radius:5px;padding:4px 8px}
.set-kbd.capturing{color:var(--amber);border-color:var(--amber)}
.set-row.inactive .set-text,.set-row.inactive .sw,.set-row.inactive select,.set-row.inactive input,.set-row.inactive button{opacity:.45}
.sw.disabled{opacity:.35;cursor:not-allowed}
.set-empty{font-size:.8em;color:var(--muted2);padding:24px 0}
.set-list{list-style:none;margin:0 0 6px;padding:0}.set-list li{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:6px 0;font-size:.78em;border-bottom:1px solid rgba(0,217,255,0.04)}.set-list li span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.set-sub{display:flex;align-items:center;gap:8px;font-size:.66em;color:var(--muted);font-family:'DM Mono',monospace;margin:6px 0}
.set-sub .set-input{width:200px;font-size:1.2em}.set-sub .set-select{max-width:160px}
.set-check{display:inline-flex;align-items:center;gap:4px;font-size:.72em;color:var(--muted);cursor:pointer}.set-check input{margin:0;accent-color:var(--accent)}
.set-list li .set-ctrls{flex:none;gap:10px}
/* The searchable voice list: a text box (closed: the chosen voice, cut with
   an ellipsis) and a list that opens under it, inside the controls column,
   so it is never wider than the box and never covers the description. */
.combo{position:relative;flex-wrap:nowrap}
.combo-input{width:100%;margin:0;padding:7px 30px 7px 11px;font-size:.8em;text-overflow:ellipsis;white-space:nowrap;overflow:hidden}
.combo-input:focus{outline:none;border-color:var(--accent);box-shadow:var(--focus)}
.combo::after{content:'';position:absolute;right:13px;top:50%;width:6px;height:6px;border-right:1.5px solid var(--muted2);border-bottom:1.5px solid var(--muted2);transform:translateY(-70%) rotate(45deg);pointer-events:none;transition:transform var(--ease)}
.combo.open::after{transform:translateY(-25%) rotate(225deg);border-color:var(--accent)}
.combo-pop{position:absolute;left:0;right:0;top:calc(100% + 4px);z-index:5;display:flex;flex-direction:column;background:var(--surface);border:1px solid rgba(0,217,255,0.28);border-radius:var(--radius);box-shadow:0 14px 34px rgba(0,0,0,.6);max-height:300px;overflow:hidden}
.combo-list{list-style:none;margin:0;padding:4px;flex:1 1 auto;min-height:0;overflow-y:auto;overscroll-behavior:contain}
.combo-list::-webkit-scrollbar{width:4px}
.combo-list::-webkit-scrollbar-thumb{background:rgba(0,217,255,0.2);border-radius:3px}
.combo-opt{position:relative;display:flex;flex-direction:column;gap:1px;padding:7px 10px 7px 26px;border-radius:var(--radius-sm);border-left:2px solid transparent;cursor:pointer}
.combo-opt:hover{background:var(--surface2)}
.combo-opt[aria-selected="true"]{background:rgba(0,217,255,0.09);border-left-color:var(--accent)}
.combo-opt.current::before{content:'\\2713';position:absolute;left:9px;top:7px;font-size:.75em;color:var(--accent)}
.combo-opt.sep{margin-top:9px}
.combo-opt.sep::after{content:'';position:absolute;left:8px;right:8px;top:-5px;height:1px;background:var(--border)}
.opt-name{font-size:.8em;color:var(--text);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.opt-meta{font-size:.68em;color:var(--muted2);line-height:1.35}
.combo-opt.unavailable .opt-name{color:var(--muted2)}
.combo-foot{flex:none;font:.64em 'DM Mono',monospace;color:var(--muted);padding:7px 12px 8px;border-top:1px solid var(--border)}
.combo-foot:empty{display:none}
.link-btn{background:none;border:none;padding:0;color:var(--muted2);font:inherit;text-decoration:underline;cursor:pointer}
.link-btn:hover{color:var(--red)}
.listen-chip{cursor:pointer;font-size:.68em}
.listen-chip .dot{background:var(--muted);box-shadow:none}
.listen-chip.live{color:var(--green);border-color:rgba(52,211,153,.4)}
.listen-chip.live .dot{background:var(--green);box-shadow:0 0 6px var(--green)}
.set-help{display:block;font-size:.72em;line-height:1.5;color:var(--muted2);margin:0 0 8px}
.set-help:empty{display:none}
@media (max-width:640px){.set-rail{width:150px}.set-row{flex-wrap:wrap}.set-input{width:100%}}
#factsModal{z-index:1001}
#factsModal .modal-content{max-width:480px}
.facts-input{min-height:180px;resize:vertical;line-height:1.5;margin-bottom:8px}
#neverReadModal{z-index:1001}
#neverReadModal .modal-content{max-width:480px}
#neverReadSitesModal{z-index:1001}
#neverReadSitesModal .modal-content{max-width:480px}
.neverread-add{display:flex;gap:10px;margin:0 0 8px}
/* FACTS and REMINDERS popups: the list scrolls inside the popup, long text
   wraps (never widens it), the add row wraps on narrow windows. */
.list-modal{z-index:1001}
.list-modal .modal-content{max-width:560px;max-height:calc(100vh - 40px);display:flex;flex-direction:column}
.list-modal .modal-content>*{flex:none}
.list-modal .modal-input{margin-bottom:8px}
.pop-list{flex:0 1 auto;min-height:48px;max-height:min(52vh,460px);overflow-y:auto;overscroll-behavior:contain;margin:0 0 10px;padding-right:4px}
.pop-list::-webkit-scrollbar{width:4px}
.pop-list::-webkit-scrollbar-thumb{background:rgba(0,217,255,0.2);border-radius:3px}
.set-list.pop-list li{align-items:flex-start}
.pop-item{flex:1 1 auto;min-width:0}
.pop-text{color:var(--text);line-height:1.45;overflow-wrap:anywhere;white-space:normal}
.pop-meta{font-size:.9em;color:var(--muted2);margin-top:2px}
.pop-tag{color:var(--amber)}
.pop-meta.due{color:var(--amber)}
.pop-acts{display:flex;align-items:center;gap:10px;flex:none;flex-wrap:wrap;justify-content:flex-end;max-width:45%}
.pop-confirm{color:var(--amber)}
.pop-edit{margin:0 0 4px;font-size:1em;resize:vertical}
.set-list li.pop-empty{display:block;color:var(--muted2);line-height:1.5;padding:10px 0}
.pop-add{display:flex;gap:8px;flex-wrap:wrap;margin:0 0 4px}
.pop-add .modal-input{flex:1 1 160px;width:auto;min-width:0;margin:0}
.pop-add .set-btn{align-self:center}

/* Shared states: one keyboard focus ring for everything focusable, the app
   font and the same easing on every text button, a visible pressed state,
   and switches that show their dependency. */
:focus{outline:none}
:focus-visible{outline:none;box-shadow:var(--focus)}
#inp:focus-visible,.modal-input:focus-visible{border-color:var(--accent);box-shadow:var(--focus)}
.btn-save,.btn-cancel{font-family:'DM Mono',monospace;transition:all var(--ease)}
.btn-save:disabled,.btn-cancel:disabled{opacity:.4;cursor:not-allowed}
button:active:not(:disabled),.sw:active,.hint-chip:active,.res-link:active{transform:translateY(1px)}
.modal-input,select{transition:border-color var(--ease)}
.modal-input:hover,select:hover{border-color:rgba(0,217,255,0.3)}
.sw:hover{border-color:rgba(0,217,255,0.35)}
.sr-only{position:absolute;width:1px;height:1px;margin:-1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap;border:0}
@media (prefers-reduced-motion: reduce){
  .msg,.modal-content,.turn-spin{animation:none !important}
  #chat{scroll-behavior:auto}
  *,*::before,*::after{transition:none !important}
  button:active:not(:disabled),.sw:active,.hint-chip:active,.res-link:active{transform:none}
}
</style>
</head>
<body>

<header>
  <div class="brand">
    <span class="brand-name">M.I.S.T.</span>
    <div class="pill"><div class="dot" id="online-dot"></div><span id="online-text">Checking...</span></div>
  </div>
  <div class="clock"><b id="clock-time">--:--:--</b><span id="clock-date">-- -- ----</span></div>
  <div class="header-right">
    <button class="pill listen-chip" id="listen-chip" title="Listen for Welcome home (turns itself off after the greeting)" aria-pressed="false"><span class="dot" aria-hidden="true"></span><span id="listen-chip-text">Listening: off</span></button>
    <button class="gear-btn" id="btn-settings" onclick="openAPIModal()" title="Settings" aria-label="Settings" aria-haspopup="dialog">&#9881;</button>
  </div>
</header>

<div class="layout">
  <div class="sidebar">
    <div class="card">
      <div class="card-title">Session Stats</div>
      <div class="stat-row"><span>Messages</span><b id="stat-msgs">0</b></div>
      <div class="stat-row"><span>Actions Run</span><b id="stat-actions">0</b></div>
      <div class="mini-grid">
        <button class="mini" id="btn-stat-facts" aria-haspopup="dialog" title="See, edit and add your facts"><span class="v" id="stat-facts">0</span><span class="l">Facts</span></button>
        <button class="mini" id="btn-stat-reminders" aria-haspopup="dialog" title="See, edit and add reminders"><span class="v" id="stat-reminders">0</span><span class="l">Reminders</span></button>
      </div>
    </div>

    <div class="card">
      <div class="card-title">Resources</div>
      <div class="res-link" role="link" tabindex="0" onclick="openLink('https://mistai.org/docs')"><span class="ic" aria-hidden="true">&#128214;</span>Docs &amp; Get API Key</div>
      <div class="res-link" role="link" tabindex="0" onclick="openLink('https://github.com/Misto0o/MistAI-Desktop')"><span class="ic" aria-hidden="true">&#9733;</span>GitHub Repo</div>
    </div>

  </div>

  <div class="center">
    <div class="orb-wrap" id="orb-wrap" data-state="idle" data-level="live">
<!--%ORB_LAYERS%-->
    </div>
    <div class="mist-title">M.I.S.T.</div>
    <div class="mist-status ready" id="mist-status" role="status" aria-live="polite"><div class="dot" aria-hidden="true"></div><span id="mist-status-text">Ready</span></div>

    <div class="control-bar">
      <div class="control-item">
        <button class="ctrl-btn" id="btn-ptt" title="Push to talk: say one command">&#127908;</button>
        <div class="ctrl-label" id="ptt-label">Talk</div>
      </div>
      <div class="control-item">
        <button class="ctrl-btn" id="ctrl-caption" title="Subtitles: show what Mist says (needs the floating orb)" aria-label="Subtitles">&#128172;</button>
        <div class="ctrl-label">Subtitles</div>
      </div>
    </div>
  </div>

  <div class="convo">
    <div class="convo-head">
      <h3>CONVERSATION</h3>
      <button class="btn-clear" onclick="clearChat()">Clear chat</button>
    </div>
    <div id="chat" role="log" aria-live="polite" aria-label="Conversation">
      <div class="empty" id="empty">
        <p>Type a request or press Talk. Mist works in your apps, files and its own browser, and asks before anything that can't be undone.</p>
        <div class="hints">
          <div class="hint-chip" role="button" tabindex="0" onclick="fillAndSend(this)">Open Firefox and go to YouTube</div>
          <div class="hint-chip" role="button" tabindex="0" onclick="fillAndSend(this)">List all my open windows</div>
          <div class="hint-chip" role="button" tabindex="0" onclick="fillAndSend(this)">Take a screenshot and save it</div>
          <div class="hint-chip" role="button" tabindex="0" onclick="fillAndSend(this)">What's in my clipboard?</div>
        </div>
      </div>
    </div>
    <div class="convo-input">
      <input id="inp" type="text" placeholder="Tell MistAI what to do..." autocomplete="off" aria-label="Message to Mist"/>
      <button class="btn-send" id="btn-send" title="Send" aria-label="Send">&#9654;</button>
      <button class="btn-send" id="btn-stop" title="Stop the current task" aria-label="Stop">&#9632;</button>
    </div>
  </div>
</div>

<!-- SETTINGS (gear): one full-window modal. A rail of categories (with a
     search box that filters rows by label across all of them) and the
     selected category's pane. Every row is a short label, a one-line hint
     and its control; every control saves at once (the API key has its own
     Save). Esc and the X close it; the backdrop does nothing. Every sentence
     that depends on a setting's state comes from Python. -->
<div class="modal settings-modal" id="apiModal">
  <div class="modal-content settings-panel" role="dialog" aria-modal="true" aria-labelledby="settings-title">
    <div class="set-head">
      <div class="modal-title" id="settings-title">Settings</div>
      <button class="set-x" id="btn-settings-close" title="Close settings (Esc)" aria-label="Close settings">&times;</button>
    </div>
    <div class="set-body">
      <nav class="set-rail" aria-label="Settings categories">
        <input class="modal-input set-search" id="set-search" type="search" placeholder="Search settings" autocomplete="off" aria-label="Search settings"/>
        <div class="set-cats" role="tablist" aria-orientation="vertical">
          <button class="set-cat" role="tab" id="cat-general" data-cat="general" aria-controls="pane-general">General</button>
          <button class="set-cat" role="tab" id="cat-speech" data-cat="speech" aria-controls="pane-speech">Speech</button>
          <button class="set-cat" role="tab" id="cat-screen" data-cat="screen" aria-controls="pane-screen">On screen</button>
          <button class="set-cat" role="tab" id="cat-memory" data-cat="memory" aria-controls="pane-memory">Memory</button>
          <button class="set-cat" role="tab" id="cat-welcome" data-cat="welcome" aria-controls="pane-welcome">Welcome Home</button>
          <button class="set-cat" role="tab" id="cat-browser" data-cat="browser" aria-controls="pane-browser">Browser</button>
          <button class="set-cat" role="tab" id="cat-privacy" data-cat="privacy" aria-controls="pane-privacy">Privacy &amp; Data</button>
          <button class="set-cat" role="tab" id="cat-about" data-cat="about" aria-controls="pane-about">About</button>
        </div>
      </nav>
      <div class="set-pane" id="set-pane">

        <section class="set-section" id="pane-general" data-cat="general" role="tabpanel" aria-labelledby="cat-general">
          <h2 class="set-section-title">General</h2>
          <div class="set-row" data-label="How Mist addresses you sir ma'am gender">
            <div class="set-text"><label class="set-name" for="sel-gender">Addresses you as</label><span class="set-hint">How Mist addresses you in replies.</span></div>
            <select id="sel-gender" class="set-select"><option value="none">Neutral</option><option value="male">Sir</option><option value="female">Ma'am</option></select>
          </div>
          <div class="set-row" data-label="Talk shortcut hotkey keyboard Alt+M voice push to talk">
            <div class="set-text"><span class="set-name">Talk shortcut</span><span class="set-hint" id="talk-hint">A global shortcut takes that key combination from other apps that use it.</span><span class="card-note" id="talk-note" role="status"></span></div>
            <div class="set-ctrls"><kbd class="set-kbd" id="talk-shortcut-label">Alt+M</kbd><button class="btn-cancel set-btn" id="btn-talk-change">Change</button><button class="btn-cancel set-btn" id="btn-talk-reset">Reset to Alt+M</button><button class="btn-cancel set-btn" id="btn-talk-off">Off</button></div>
          </div>
          <div class="set-row" data-label="Daily briefing at first launch summary assistant">
            <div class="set-text"><span class="set-name">Briefing at first launch</span><span class="set-hint">A short summary the first time you open Mist each day.</span><span class="card-note" id="briefing-note" role="status"></span></div>
            <div class="sw" id="sw-briefing"></div>
          </div>
          <div class="set-row" data-label="Ask before sending messages">
            <div class="set-text"><span class="set-name" id="lbl-send">Ask before sending</span><span class="set-hint" id="send-help"></span><span class="card-note" id="send-note"></span></div>
            <div class="sw" id="sw-send"></div>
          </div>
          <div class="set-sub" id="approvals-row" hidden><span id="approvals-note"></span><button class="link-btn" id="btn-forget-approvals" title="Forget every remembered approval">Forget all</button></div>
        </section>

        <section class="set-section" id="pane-speech" data-cat="speech" role="tabpanel" aria-labelledby="cat-speech">
          <h2 class="set-section-title">Speech</h2>
          <h3 class="set-group">Answers</h3>
          <div class="set-row" data-label="How much Mist speaks voice answers quiet brief normal full speech">
            <div class="set-text"><label class="set-name" for="sel-speech">How much Mist speaks</label><span class="set-hint" id="speech-hint">Full answers always appear on screen.</span><span class="card-note" id="speech-note" role="status"></span></div>
            <select id="sel-speech" class="set-select"><option value="quiet">Quiet</option><option value="brief">Brief</option><option value="normal">Normal</option><option value="full">Full</option></select>
          </div>
          <div class="set-row" data-label="Speak answers to typed requests voice typed chat read aloud speech assistant">
            <div class="set-text"><span class="set-name">Speak typed answers</span><span class="set-hint">Off: answers to typed requests show on screen only.</span><span class="card-note" id="typed-speech-note" role="status"></span></div>
            <div class="sw" id="sw-typed-speech"></div>
          </div>
          <h3 class="set-group">Hearing</h3>
          <div class="set-row" data-label="Speech engine hearing recognition on this PC Google microphone voice private offline">
            <div class="set-text"><label class="set-name" for="sel-stt">Speech engine</label><span class="set-hint">On this PC keeps your voice here. Google sends it to Google.</span><span class="card-note" id="stt-note" role="status"></span></div>
            <select id="sel-stt" class="set-select"><option value="local">On this PC</option><option value="google">Google</option></select>
          </div>
          <div class="set-row" data-label="Hey Mist wake word beta hands free microphone listening voice">
            <div class="set-text"><span class="set-name">"Hey Mist" <span class="set-beta">Beta</span></span><span class="set-hint">Say "Hey Mist", then your request. Talk and its shortcut always work too.</span><span class="set-disclosure">Keeps the microphone open. "Hey Mist" is recognized on this PC and nothing is saved; your request then goes to the speech engine above.</span><span class="card-note" id="hey-mist-note" role="status"></span></div>
            <div class="sw" id="sw-hey-mist"></div>
          </div>
          <h3 class="set-group">Voice</h3>
          <div class="set-row set-row-wide" data-label="Voice picker neural edge-tts accent language search speech">
            <div class="set-text"><label class="set-name" for="voice-search">Voice</label><span class="set-hint" id="voice-hint">Default follows "Addresses you as". Applies to the next line.</span><span class="card-note" id="voice-note" role="status"></span></div>
            <div class="set-ctrls combo" id="voice-combo"><input type="text" id="voice-search" class="modal-input combo-input" role="combobox" aria-expanded="false" aria-controls="voice-listbox" aria-autocomplete="list" aria-describedby="voice-hint" autocomplete="off" spellcheck="false" placeholder="Search: name, gender, style, language"/><div class="combo-pop" id="voice-pop" hidden><ul class="combo-list" id="voice-listbox" role="listbox" aria-label="Voices"></ul><div class="combo-foot" id="voice-count" aria-live="polite"></div></div></div>
          </div>
          <div class="set-row" data-label="Speaking rate speed voice speech">
            <div class="set-text"><label class="set-name" for="rng-voice-rate">Speaking rate</label><span class="set-hint">Slower or faster than normal, in percent.</span></div>
            <div class="set-ctrls"><input type="range" class="set-range" id="rng-voice-rate" min="-30" max="20" step="1" value="0"/><output class="set-val" id="val-voice-rate" for="rng-voice-rate">+0%</output></div>
          </div>
          <div class="set-row" data-label="Pitch voice speech">
            <div class="set-text"><label class="set-name" for="rng-voice-pitch">Pitch</label><span class="set-hint">Lower or higher than normal, in Hz.</span></div>
            <div class="set-ctrls"><input type="range" class="set-range" id="rng-voice-pitch" min="-20" max="20" step="1" value="0"/><output class="set-val" id="val-voice-pitch" for="rng-voice-pitch">+0Hz</output></div>
          </div>
          <div class="set-row" data-label="Preview voice reset default speech">
            <div class="set-text"><span class="set-name">Try the voice</span><span class="set-hint">Preview says one sample line the way Mist speaks.</span></div>
            <div class="set-ctrls"><button class="btn-cancel set-btn" id="btn-voice-preview">Preview</button><button class="btn-cancel set-btn" id="btn-voice-reset">Reset to default</button></div>
          </div>
        </section>

        <section class="set-section" id="pane-screen" data-cat="screen" role="tabpanel" aria-labelledby="cat-screen">
          <h2 class="set-section-title">On screen</h2>
          <div class="set-row" data-label="Floating orb">
            <div class="set-text"><span class="set-name">Floating orb</span><span class="set-hint">Always-on-top orb that follows and points at Mist's work.</span></div>
            <div class="sw" id="sw-orb"></div>
          </div>
          <div class="set-row" id="row-orb_panels" data-label="Task panels" data-dep="orb">
            <div class="set-text"><span class="set-name">Task panels</span><span class="set-hint">Steps and answer panels near the orb. Needs the floating orb.</span></div>
            <div class="sw" id="sw-orb_panels"></div>
          </div>
          <div class="set-row" id="row-subtitles" data-label="Subtitles captions what Mist says on screen orb" data-dep="orb">
            <div class="set-text"><span class="set-name">Subtitles</span><span class="set-hint">Shows the words Mist says, near the orb. Needs the floating orb.</span></div>
            <div class="sw" id="sw-cap"></div>
          </div>
        </section>

        <section class="set-section" id="pane-memory" data-cat="memory" role="tabpanel" aria-labelledby="cat-memory">
          <h2 class="set-section-title">Memory</h2>
          <h3 class="set-group">About me</h3>
          <div class="set-row" data-label="Facts about me memory">
            <div class="set-text"><span class="set-name">Facts about me</span><span class="set-hint">Things Mist remembers and uses when they help.</span><span class="card-note" id="facts-note" role="status"></span></div>
            <div class="set-ctrls"><button class="btn-cancel set-btn" id="btn-manage-facts" aria-haspopup="dialog">Manage</button><button class="btn-cancel set-btn" id="btn-add-facts" aria-haspopup="dialog">Add facts</button></div>
          </div>
          <h3 class="set-group">Routines</h3>
          <div class="set-row" data-label="Routines saved routine trigger delete memory assistant">
            <div class="set-text"><span class="set-name">Routines</span><span class="set-hint">Say 'remember this as a routine' after doing something.</span><span class="card-note" id="routines-note" role="status"></span></div>
            <button class="btn-cancel set-btn" id="btn-routines-clear" hidden>Delete all</button>
          </div>
          <ul class="set-list" id="routines-list" aria-label="Saved routines"></ul>
          <h3 class="set-group">Reminders</h3>
          <div class="set-row" data-label="Reminders upcoming reminder cancel delete memory assistant">
            <div class="set-text"><span class="set-name">Upcoming reminders</span><span class="set-hint">Say 'remind me in 10 minutes to stretch'.</span><span class="card-note" id="reminders-note" role="status"></span></div>
            <button class="btn-cancel set-btn" id="btn-manage-reminders" aria-haspopup="dialog">Manage</button>
          </div>
          <ul class="set-list" id="reminders-list" aria-label="Upcoming reminders"></ul>
          <h3 class="set-group">Tasks</h3>
          <div class="set-row" data-label="Unfinished task continue forget memory assistant">
            <div class="set-text"><span class="set-name">Unfinished task</span><span class="set-hint" id="unfinished-hint">Kept for a day so "continue" can pick it up.</span></div>
            <button class="btn-cancel set-btn" id="btn-unfinished-forget" disabled>Forget</button>
          </div>
          <div class="set-row" data-label="Background job running cancel stop memory assistant">
            <div class="set-text"><span class="set-name">Background job</span><span class="set-hint" id="job-hint">Nothing running in the background.</span><span class="card-note" id="job-note" role="status"></span></div>
            <button class="btn-cancel set-btn" id="btn-job-cancel" hidden>Cancel job</button>
          </div>
        </section>

        <section class="set-section" id="pane-welcome" data-cat="welcome" role="tabpanel" aria-labelledby="cat-welcome">
          <h2 class="set-section-title">Welcome Home</h2>
          <h3 class="set-group">Routine</h3>
          <div class="set-row" data-label="Welcome home">
            <div class="set-text"><span class="set-name">Welcome home</span><span class="set-hint">Your phrase: a greeting, your open list and a recap.</span></div>
            <div class="sw" id="sw-wh"></div>
          </div>
          <div class="set-row" data-label="Phrase preset" data-dep="wh">
            <div class="set-text"><label class="set-name" for="sel-wh-preset">Phrase</label><span class="set-hint">Only the phrase chosen here works.</span></div>
            <select id="sel-wh-preset" class="set-select" aria-label="Welcome home phrase"></select>
          </div>
          <div class="set-row" data-label="Custom phrase" data-dep="wh">
            <div class="set-text"><label class="set-name" for="wh-phrase">Custom phrase</label><span class="set-hint">Replaces the preset when set; at least two words.</span></div>
            <input class="modal-input set-input" id="wh-phrase" type="text" maxlength="40" autocomplete="off" placeholder="Optional"/>
          </div>
          <div class="set-row" data-label="What Mist says response" data-dep="wh">
            <div class="set-text"><label class="set-name" for="wh-response">What Mist says</label><span class="set-hint">The greeting line.</span></div>
            <input class="modal-input set-input" id="wh-response" type="text" maxlength="200" autocomplete="off"/>
          </div>
          <h3 class="set-group">Listening</h3>
          <div class="set-row" data-label="Listen for Welcome home microphone listening voice" data-dep="wh">
            <div class="set-text"><span class="set-name">Listen for Welcome home</span><span class="set-hint">Now only; turns itself off after the greeting.</span><span class="set-disclosure" id="wake-note">While listening, loud sounds are turned into text on this PC to detect the phrase.</span><span class="card-note" id="clip-hint" role="status"></span></div>
            <div class="sw" id="sw-wake"></div>
          </div>
          <div class="set-row" data-label="Start listening when MistAI starts launch welcome home" data-dep="wh">
            <div class="set-text"><span class="set-name">Listen at launch</span><span class="set-hint">Starts listening each time MistAI opens.</span></div>
            <div class="sw" id="sw-wh-launch"></div>
          </div>
          <h3 class="set-group">Claps</h3>
          <div class="set-row" data-label="Clap-only mode claps listening welcome home" data-dep="wh">
            <div class="set-text"><span class="set-name">Clap-only mode</span><span class="set-hint">Only a double clap greets you; nothing is sent.</span><span class="set-reason" id="reason-wh-clap"></span></div>
            <div class="sw" id="sw-wh-clap"></div>
          </div>
          <div class="set-row" data-label="Require clap AND phrase claps listening" data-dep="wh">
            <div class="set-text"><span class="set-name">Require clap AND phrase</span><span class="set-hint">Both within about 6 seconds, in either order.</span><span class="set-reason" id="reason-wh-combo"></span></div>
            <div class="sw" id="sw-wh-combo"></div>
          </div>
          <div class="set-row" data-label="Clap sensitivity claps listening" data-dep="wh">
            <div class="set-text"><label class="set-name" for="sel-wh-sens">Clap sensitivity</label><span class="set-hint">Higher hears quieter claps.</span></div>
            <select id="sel-wh-sens" class="set-select" aria-label="Clap sensitivity"><option value="low">Low</option><option value="medium">Medium</option><option value="high">High</option></select>
          </div>
          <h3 class="set-group">Recap</h3>
          <div class="set-row" data-label="Open my list and recap VS Code apps folders websites" data-dep="wh">
            <div class="set-text"><span class="set-name">Open my list and recap</span><span class="set-hint">Opens the items below in order and shows where you left off.</span></div>
            <div class="sw" id="sw-wh-vscode"></div>
          </div>
          <ul class="set-list" id="wh-open-list" aria-label="What Welcome home opens"></ul>
          <div class="set-row" data-label="Add to the open list app folder website VS Code" data-dep="wh">
            <div class="set-text"><span class="set-name">Add to the list</span><span class="set-hint" id="wh-add-hint">Up to 5: an app, a folder or a website.</span></div>
            <div class="set-ctrls"><button class="btn-cancel set-btn" id="btn-wh-add-app">Add app</button><button class="btn-cancel set-btn" id="btn-wh-add-folder">Add folder</button><button class="btn-cancel set-btn" id="btn-wh-add-site">Add website</button><button class="btn-cancel set-btn" id="btn-wh-add-vscode" hidden>Add VS Code project</button></div>
          </div>
          <div class="set-sub" id="wh-add-box" hidden>
            <select id="sel-wh-open-apps" class="set-select" aria-label="Pick an open app"></select>
            <input class="modal-input set-input" id="wh-add-input" type="text" maxlength="2000" autocomplete="off" aria-label="App name or web address"/>
            <button class="btn-cancel set-btn" id="btn-wh-add-ok">Add</button><button class="link-btn" id="btn-wh-add-cancel">Cancel</button>
          </div>
          <div class="set-row" data-label="Recap shows work notes reminders unfinished task" data-dep="wh">
            <div class="set-text"><span class="set-name">Recap shows</span><span class="set-hint">Work notes: project, branch, last commit, uncommitted files.</span></div>
            <div class="set-ctrls"><label class="set-check"><input type="checkbox" id="chk-wh-recap-notes"/>Work notes</label><label class="set-check"><input type="checkbox" id="chk-wh-recap-reminders"/>Reminders</label><label class="set-check"><input type="checkbox" id="chk-wh-recap-unfinished"/>Unfinished task</label></div>
          </div>
          <div class="set-row" data-label="Speak recap details" data-dep="wh">
            <div class="set-text"><span class="set-name">Speak recap details</span><span class="set-hint">Off: details on screen; Mist just names the project.</span></div>
            <div class="sw" id="sw-wh-details"></div>
          </div>
          <div class="card-note" id="wh-note" role="status"></div>
        </section>

        <section class="set-section" id="pane-browser" data-cat="browser" role="tabpanel" aria-labelledby="cat-browser">
          <h2 class="set-section-title">Browser</h2>
          <h3 class="set-group">Sign-ins</h3>
          <div class="set-row" data-label="Use my browser's sign-ins Let Mist use sign-ins from my browser">
            <div class="set-text"><span class="set-name">Use my browser's sign-ins</span><span class="set-hint" id="signins-help"></span><span class="card-note" id="signins-note" role="status"></span></div>
            <div class="sw" id="sw-signins"></div>
          </div>
          <div class="set-row" data-label="Browser to copy from sign-ins">
            <div class="set-text"><label class="set-name" for="sel-signins-browser">Copy from</label><span class="set-hint">Only Firefox can be copied.</span></div>
            <select id="sel-signins-browser" class="set-select" aria-label="Browser to use sign-ins from"></select>
          </div>
          <div class="set-row" data-label="Refresh sign-ins" data-dep="signins">
            <div class="set-text"><span class="set-name">Refresh sign-ins</span><span class="set-hint">Copies your current Firefox sign-ins again.</span></div>
            <button class="btn-cancel set-btn" id="btn-refresh-signins" title="Copy your current Firefox sign-ins into Mist's browser again">Refresh</button>
          </div>
          <div class="set-row" data-label="Sign in inside Mist's browser">
            <div class="set-text"><span class="set-name">Sign in inside Mist's browser</span><span class="set-hint" id="signins-google"></span></div>
            <button class="btn-cancel set-btn" id="btn-signin-browser">Open</button>
          </div>
          <h3 class="set-group">Speed</h3>
          <div class="set-row" data-label="Start Mist's browser early">
            <div class="set-text"><span class="set-name">Start browser early</span><span class="set-hint">For slower PCs; applies from the next launch.</span><span class="card-note" id="prestart-note" role="status"></span></div>
            <div class="sw" id="sw-prestart"></div>
          </div>
        </section>

        <section class="set-section" id="pane-privacy" data-cat="privacy" role="tabpanel" aria-labelledby="cat-privacy">
          <h2 class="set-section-title">Privacy &amp; Data</h2>
          <h3 class="set-group">Never read</h3>
          <div class="set-row" data-label="Never-read apps screenshots privacy">
            <div class="set-text"><span class="set-name">Never-read apps</span><span class="set-hint">Mist never reads or screenshots these apps' windows.</span><span class="card-note" id="neverread-note" role="status"></span></div>
            <button class="btn-cancel set-btn" id="btn-neverread-edit">Edit list</button>
          </div>
          <div class="set-row" data-label="Never-read websites sites domains privacy browser">
            <div class="set-text"><span class="set-name">Never-read websites</span><span class="set-hint">Mist's own browser won't read these sites; your browser can't be checked.</span><span class="card-note" id="neverreadsites-note" role="status"></span></div>
            <button class="btn-cancel set-btn" id="btn-neverreadsites-edit">Edit list</button>
          </div>
          <h3 class="set-group">Logs</h3>
          <div class="set-row" data-label="Save run logs">
            <div class="set-text"><span class="set-name">Save run logs</span><span class="set-hint">Keeps the last 10 runs' console on this PC to share.</span><span class="card-note" id="runlog-note" role="status"></span></div>
            <div class="sw" id="sw-runlog"></div>
          </div>
          <div class="set-row" data-label="Open logs folder">
            <div class="set-text"><span class="set-name">Logs folder</span><span class="set-hint">Opens the folder with the saved logs.</span></div>
            <button class="btn-cancel set-btn" id="btn-open-logs">Open</button>
          </div>
          <h3 class="set-group">Welcome home notes</h3>
          <div class="set-row" data-label="Clear work notes">
            <div class="set-text"><span class="set-name">Work notes</span><span class="set-hint">Your VS Code project and git state only, kept on this PC.</span></div>
            <button class="btn-cancel set-btn" id="btn-wh-clear">Clear</button>
          </div>
        </section>

        <section class="set-section" id="pane-about" data-cat="about" role="tabpanel" aria-labelledby="cat-about">
          <h2 class="set-section-title">About</h2>
          <h3 class="set-group">API key</h3>
          <div class="set-row set-row-wide" data-label="API key MistAI key">
            <div class="set-text"><label class="set-name" for="apiKeyInput">MistAI key</label><span class="set-hint">Kept on this PC; empty keeps the current key.</span></div>
            <div class="set-ctrls"><input type="password" class="modal-input set-input" id="apiKeyInput" placeholder="mistai_..." autocomplete="off" aria-label="MistAI API key"/><button class="btn-save set-btn" id="btn-save-key" onclick="saveAPIKey()">Save key</button></div>
          </div>
          <label id="backend-row" style="font-size:.75em;color:var(--muted);display:none">
            <input type="checkbox" id="useBackend" checked/> Use MistAI backend
          </label>
          <h3 class="set-group">Links</h3>
          <div class="set-row" data-label="Docs and API key links">
            <div class="set-text"><span class="set-name">Docs &amp; API key</span><span class="set-hint">mistai.org/docs</span></div>
            <button class="btn-cancel set-btn" onclick="openLink('https://mistai.org/docs')">Open</button>
          </div>
          <div class="set-row" data-label="GitHub repo links">
            <div class="set-text"><span class="set-name">GitHub repo</span><span class="set-hint">Source and issues.</span></div>
            <button class="btn-cancel set-btn" onclick="openLink('https://github.com/Misto0o/MistAI-Desktop')">Open</button>
          </div>
        </section>

        <div class="set-empty" id="set-no-match" hidden>No settings match.</div>
      </div>
    </div>
  </div>
</div>

<!-- ADD FACTS POPUP (over Settings): Save stores the lines through
     Api.add_my_facts; Esc or Cancel closes without saving; Tab stays inside. -->
<div class="modal" id="factsModal">
  <div class="modal-content" role="dialog" aria-modal="true" aria-labelledby="facts-title">
    <div class="modal-title" id="facts-title">ADD FACTS ABOUT ME</div>
    <label class="set-help" for="factsInput">Type or paste things Mist should know about you, one per line</label>
    <textarea class="modal-input facts-input" id="factsInput" rows="10" maxlength="20000" spellcheck="true"></textarea>
    <div class="card-note" id="facts-popup-note" role="status"></div>
    <div class="modal-buttons">
      <button class="btn-save" id="btn-facts-save">Save</button>
      <button class="btn-cancel" id="btn-facts-cancel">Cancel</button>
    </div>
  </div>
</div>

<!-- FACTS POPUP (the sidebar Facts tile, Settings > Memory > Manage): the
     user's saved facts from Api.get_my_facts (the list the tile counts),
     searchable; Edit in place (Api.edit_my_fact), Delete after an inline
     Yes/No (Api.delete_my_fact), Add (Api.add_my_facts), Import my facts
     (Api.import_my_facts, the my_facts.json file). Every change saves
     at once; Esc or Close closes; Tab stays inside. -->
<div class="modal list-modal" id="factsListModal">
  <div class="modal-content" role="dialog" aria-modal="true" aria-labelledby="factslist-title">
    <div class="modal-title" id="factslist-title">FACTS ABOUT ME</div>
    <span class="set-help">Things Mist remembers about you and uses when they help. Changes save at once.</span>
    <input class="modal-input" id="factslist-search" type="search" maxlength="100" placeholder="Search facts" aria-label="Search facts" autocomplete="off"/>
    <ul class="set-list pop-list" id="factslist-list" aria-label="Facts about me"></ul>
    <div class="pop-add"><input class="modal-input" id="factslist-input" maxlength="500" placeholder="Add a fact, e.g. I park on level 3" aria-label="New fact" autocomplete="off"/><button class="btn-cancel set-btn" id="btn-factslist-add">Add</button><button class="btn-cancel set-btn" id="btn-import-facts" title="Import the facts in my_facts.json in your MistAI folder">Import my facts</button></div>
    <div class="card-note" id="factslist-note" role="status"></div>
    <div class="modal-buttons">
      <button class="btn-cancel" id="btn-factslist-close">Close</button>
    </div>
  </div>
</div>

<!-- REMINDERS POPUP (the sidebar Reminders tile, Settings > Memory > Manage):
     Api.list_reminders (the list the tile counts), soonest first, with how
     long until each is due; Add (Api.add_my_reminder, the remind_me time
     parser), Edit text and/or time (Api.edit_my_reminder), Cancel after an
     inline Yes/No (Api.cancel_reminder). Esc or Close closes; Tab stays inside. -->
<div class="modal list-modal" id="remindersModal">
  <div class="modal-content" role="dialog" aria-modal="true" aria-labelledby="reminderspop-title">
    <div class="modal-title" id="reminderspop-title">REMINDERS</div>
    <span class="set-help">Soonest first. Mist tells you when one is due, even while it works.</span>
    <ul class="set-list pop-list" id="reminderspop-list" aria-label="Reminders"></ul>
    <div class="pop-add"><input class="modal-input" id="reminderspop-text" maxlength="500" placeholder="Remind me to..." aria-label="Reminder text" autocomplete="off"/><input class="modal-input" id="reminderspop-when" maxlength="80" placeholder="When, e.g. in 10 minutes" aria-label="When" autocomplete="off"/><button class="btn-cancel set-btn" id="btn-reminderspop-add">Add</button></div>
    <div class="card-note" id="reminderspop-note" role="status"></div>
    <div class="modal-buttons">
      <button class="btn-cancel" id="btn-reminderspop-close">Close</button>
    </div>
  </div>
</div>

<!-- NEVER-READ APPS POPUP (over Settings): the list (Remove per entry) and
     a name box; Save sends the whole list to Api.set_never_read_apps; Esc or
     Cancel closes without saving. -->
<div class="modal" id="neverReadModal">
  <div class="modal-content" role="dialog" aria-modal="true" aria-labelledby="neverread-title">
    <div class="modal-title" id="neverread-title">NEVER-READ APPS</div>
    <span class="set-help">Mist never reads or screenshots these apps' windows, for questions or tasks. It can still type into them when you ask, but can't check the result. Your own browser's pages can only be kept out by listing the whole browser; Mist's own browser has a separate Never-read websites list.</span>
    <ul class="set-list" id="neverread-list" aria-label="Never-read apps"></ul>
    <div class="neverread-add"><input class="modal-input set-input" id="neverread-input" maxlength="60" placeholder="App name, e.g. signal" aria-label="App name to add" autocomplete="off"/><button class="btn-cancel set-btn" id="btn-neverread-add">Add</button></div>
    <span class="set-help" id="neverread-hint">Blocking an app Mist works in (an editor, File Explorer, a terminal) means Mist can't see it at all.</span>
    <div class="card-note" id="neverread-popup-note" role="status"></div>
    <div class="modal-buttons">
      <button class="btn-save" id="btn-neverread-save">Save</button>
      <button class="btn-cancel" id="btn-neverread-cancel">Cancel</button>
    </div>
  </div>
</div>

<!-- NEVER-READ WEBSITES POPUP (over Settings): the list (Remove per entry)
     and a box for a domain or a pasted link (Api.normalize_never_read_site
     turns it into its host); Save sends the whole list to
     Api.set_never_read_sites; Esc or Cancel closes without saving. -->
<div class="modal" id="neverReadSitesModal">
  <div class="modal-content" role="dialog" aria-modal="true" aria-labelledby="neverreadsites-title">
    <div class="modal-title" id="neverreadsites-title">NEVER-READ WEBSITES</div>
    <span class="set-help">Mist can open these sites in its own browser but never reads, lists or screenshots them, and subdomains count too; you take it from there. Only Mist's own browser is checked by address: your own browser (Firefox, Chrome, Edge) can't be checked by URL, so to keep it out, list the whole browser under Never-read apps.</span>
    <ul class="set-list" id="neverreadsites-list" aria-label="Never-read websites"></ul>
    <div class="neverread-add"><input class="modal-input set-input" id="neverreadsites-input" maxlength="300" placeholder="example.com, or paste a link" aria-label="Website to add" autocomplete="off"/><button class="btn-cancel set-btn" id="btn-neverreadsites-add">Add</button></div>
    <div class="card-note" id="neverreadsites-popup-note" role="status"></div>
    <div class="modal-buttons">
      <button class="btn-save" id="btn-neverreadsites-save">Save</button>
      <button class="btn-cancel" id="btn-neverreadsites-cancel">Cancel</button>
    </div>
  </div>
</div>

<script>
let busy=false,wakeOn=false,heyMist=false,capOn=false,ready=false,clapMode=false;
// sendInFlight: a UI-initiated ask_mistai() promise is pending. While true,
// the periodic agent_busy poll must not flip the UI idle -- the promise's own
// finally() is the authority for UI-initiated tasks. For VOICE-initiated tasks
// (no promise in flight) the poll is the only source of truth.
let sendInFlight=false,stopping=false;
const chat=document.getElementById('chat'),inp=document.getElementById('inp');
const btnSend=document.getElementById('btn-send'),orb=document.getElementById('orb');
const orbWrap=document.getElementById('orb-wrap');
const swWake=document.getElementById('sw-wake');
const swCap=document.getElementById('sw-cap');
const selGender=document.getElementById('sel-gender');
const apiModal=document.getElementById('apiModal');
const mistStatus=document.getElementById('mist-status'),mistStatusText=document.getElementById('mist-status-text');
const btnPtt=document.getElementById('btn-ptt'),ctrlCaption=document.getElementById('ctrl-caption');
const pttLabel=document.getElementById('ptt-label');

// Settings switches are divs styled as switches: give them the switch role,
// keyboard focus and Space/Enter, and keep aria-checked in step with 'on'.
function setSw(sw,on){
  sw.classList.toggle('on',!!on);
  sw.setAttribute('aria-checked',on?'true':'false');
}
function makeSwitch(sw,label){
  sw.setAttribute('role','switch');
  sw.setAttribute('aria-label',label);
  sw.setAttribute('aria-checked','false');
  sw.tabIndex=0;
  sw.onkeydown=e=>{if(e.key===' '||e.key==='Enter'){e.preventDefault();if(sw.onclick)sw.onclick();}};
}
// SETTINGS SWITCH REGISTRY: every switch in the Settings modal, with the
// label it is announced by (tests check each id appears exactly once).
const SETTING_SWITCHES=[['sw-wake','Listen for Welcome home'],['sw-cap','Subtitles'],
  ['sw-orb','Floating orb'],['sw-orb_panels','Task panels'],['sw-send','Ask before sending'],
  ['sw-signins',"Use my browser's sign-ins"],['sw-prestart','Start browser early'],
  ['sw-runlog','Save run logs'],['sw-wh','Welcome home'],
  ['sw-wh-vscode','Open my list and recap'],['sw-wh-details','Speak recap details'],
  ['sw-wh-launch','Listen at launch'],['sw-wh-clap','Clap-only mode'],
  ['sw-wh-combo','Require clap AND phrase'],['sw-briefing','Briefing at first launch'],
  ['sw-typed-speech','Speak answers to typed requests'],['sw-hey-mist','Hey Mist (Beta)']];
for(const [id,label] of SETTING_SWITCHES){
  const sw=document.getElementById(id);if(sw)makeSwitch(sw,label);
}
// Hint chips and resource links are divs too: Enter or Space clicks them.
function keyClick(e){
  const t=e.target;
  if(!(e.key==='Enter'||e.key===' ')||!t||!t.classList||!t.onclick)return;
  if(t.classList.contains('hint-chip')||t.classList.contains('res-link')){e.preventDefault();t.onclick();}
}

function tickClock(){
  const d=new Date();
  document.getElementById('clock-time').textContent=d.toLocaleTimeString([],{hour:'2-digit',minute:'2-digit',second:'2-digit'});
  document.getElementById('clock-date').textContent=d.toLocaleDateString([],{month:'long',day:'numeric',year:'numeric'});
}
tickClock();setInterval(tickClock,1000);

function openLink(url){
  window.open(url, '_blank');
}

// Startup. All state lives in Python (memory.db): pywebview loads this page
// with NavigateToString, an opaque origin where every browser storage API
// throws (tests/test_ui_page.py checks none is used). The intervals start first, and each step runs on its own
// (not awaited one after another), so a step that throws or never answers
// cannot stop the others.
async function runStep(name,step){
  try{await step();}catch(e){console.error('[startup] '+name+' failed:',e);}
}
window.addEventListener('pywebviewready',()=>{
  ready=true;
  setInterval(updateStats,4000);
  setInterval(checkStatus,20000);
  setInterval(syncBusy,1500);
  runStep('flags',loadFlags);
  runStep('gender',loadGender);
  runStep('stats',updateStats);
  runStep('status',checkStatus);
  runStep('orb',loadOrbSetting);
  runStep('subtitles',loadSubtitles);
  runStep('wake',loadWakeState);
  runStep('heymist',loadHeyMist);
  runStep('talk',loadTalkShortcut);
});

// Developer-only controls stay hidden (and unused) unless Python says this is
// a dev run (Api.get_ui_flags); if the flags never load, the page acts as a build.
let devMode=false;
async function loadFlags(){
  const f=await pywebview.api.get_ui_flags();
  devMode=!!(f&&f.is_dev===true);
  document.getElementById('backend-row').style.display=devMode?'block':'none';
}
async function loadGender(){
  selGender.value=await pywebview.api.get_user_gender();
}
selGender.onchange=async e=>{
  if(!ready)return;
  try{
    const r=await pywebview.api.set_user_gender(e.target.value);
    if(!(r&&r.success)){addMsg((r&&r.error)||'Could not save the gender address','error');await loadGender();}
  }catch(err){console.error('[gender] save failed:',err);addMsg('Could not save the gender address: '+err,'error');}
};

function setMistStatus(state,text){
  mistStatus.className='mist-status '+state;
  mistStatusText.textContent=text;
}

// The status line when nothing temporary is showing: a push-to-talk listen,
// then a running task, then the wake word mode.
function restoreStatus(){
  if(pttState==='waiting') setMistStatus('notice','Waiting for mic...');
  else if(pttState==='listening') setMistStatus('listening','Listening...');
  else if(busy) setMistStatus('listening', stopping ? 'Stopping...' : 'Working...');
  else if(!wakeOn) setMistStatus('ready',heyMist?'Ready: say "Hey Mist"':'Ready');
  else setMistStatus('listening',clapMode?'Listening for a double clap...':'Listening for Welcome home...');
}

// LISTENING STATE: "Listen for Welcome home" (Settings), the header chip
// "Listening: on|off" and the orb's green rim all show ONE value: Python's
// runtime flag (Api.wake_word_active), read at startup, after every toggle
// and on every is_agent_busy poll. It is never saved; "Listen at launch"
// (Welcome home settings) only decides how a launch starts.
const listenChip=document.getElementById('listen-chip'),listenChipText=document.getElementById('listen-chip-text');
function setListening(on){
  wakeOn=!!on;
  setSw(swWake,wakeOn);
  orb.classList.toggle('active',wakeOn);
  orbWrap.dataset.wake=wakeOn?'1':'0';
  listenChip.classList.toggle('live',wakeOn);
  listenChip.setAttribute('aria-pressed',wakeOn?'true':'false');
  listenChipText.textContent='Listening: '+(wakeOn?'on':'off');
  restoreStatus();
}
async function toggleWake(){
  const want=!wakeOn;
  setListening(want);
  if(ready)try{
    if(want)await pywebview.api.start_wake_word_detection();
    else await pywebview.api.stop_wake_word_detection();
    addMsg('Listening: '+(want?'on':'off'),'system');
    await loadWakeState();
  }catch(e){console.error('Listen toggle error:',e);addMsg('Listening error: '+e,'error');}
}
swWake.onclick=toggleWake;
listenChip.onclick=toggleWake;
async function loadWakeState(){
  if(typeof pywebview.api.get_wake_word_status!=='function')return;
  const s=(await pywebview.api.get_wake_word_status())||{};
  clapMode=!!s.claps_only;
  document.getElementById('wake-note').textContent=String(s.disclosure||'');
  setListening(!!s.active);
}
// Settings > Voice & Listening: one line while the mic input is clipping
// (Api.get_input_clipping; empty otherwise).
async function loadClipHint(){
  if(typeof pywebview.api.get_input_clipping!=='function')return;
  const c=(await pywebview.api.get_input_clipping())||{};
  document.getElementById('clip-hint').textContent=String(c.hint||'');
}

// Push-to-talk: Python runs the turn (Api.push_to_talk) and reports the mic
// through handleListenState; the page only shows it. A short note (a refusal,
// "Didn't catch that") replaces the status line for a few seconds.
const PTT_NOTE_MS=3000,PTT_SAFETY_MS=45000;
let pttState='idle',pttNoteTimer=null,pttSafetyTimer=null;
// The orb shows one state from what the page knows: the push-to-talk mic
// (handleListenState), Mist's voice (is_agent_busy().speaking, polled) and a
// running task (busy). The mic wins, then the voice, then the task.
let speaking=false;
function orbState(s){
  if(s.ptt==='listening')return 'listening';   // 'waiting': the mic delivers nothing yet
  if(s.speaking)return 'speaking';
  if(s.busy)return 'thinking';
  return 'idle';
}
function setOrb(){
  const state=orbState({ptt:pttState,speaking:speaking,busy:busy});
  orbWrap.dataset.state=state;
  followAudio(state);
  return state;
}

/*%ORB_LEVEL_JS%*/
// While the orb is listening or speaking its core follows the mic or Mist's
// voice: Api.audio_level every AUDIO_POLL_MS, smoothed by orbLevel. In every
// other state nothing is polled and the core rests (level 0).
const AUDIO_POLL_MS=80;
const orbLvl=orbLevel(orbWrap);
let audioPoll=null;
const audioLive=(st)=>st==='listening'||st==='speaking';
function followAudio(state){
  if(!audioLive(state)){
    if(audioPoll!==null){clearTimeout(audioPoll);audioPoll=null;}
    orbLvl.set(0);
    return;
  }
  if(audioPoll!==null||typeof pywebview==='undefined'||!pywebview.api
     ||typeof pywebview.api.audio_level!=='function')return;
  const tick=async()=>{
    try{
      const r=(await pywebview.api.audio_level())||{};
      const st=orbWrap.dataset.state;
      if(st==='listening')orbLvl.set(Number(r.mic)||0);
      else if(st==='speaking')orbLvl.set(r.tts===null?null:(Number(r.tts)||0));
    }catch(e){}
    if(audioPoll===null)return;                  // stopped meanwhile
    audioPoll=audioLive(orbWrap.dataset.state)?setTimeout(tick,AUDIO_POLL_MS):null;
    if(audioPoll===null)orbLvl.set(0);
  };
  audioPoll=setTimeout(tick,0);
}
function showPttNote(text){
  clearTimeout(pttNoteTimer);
  setMistStatus('notice',String(text));
  pttNoteTimer=setTimeout(()=>{pttNoteTimer=null;restoreStatus();},PTT_NOTE_MS);
}
function handleListenState(state,message){
  pttState=(state==='waiting'||state==='listening')?state:'idle';
  kickFastSync(FAST_SYNC_HOLD_MS);
  btnPtt.classList.toggle('active',pttState!=='idle');
  // While listening, a second press ends the listen (Api.push_to_talk).
  pttLabel.textContent=pttState==='listening'?'Done':'Talk';
  clearTimeout(pttSafetyTimer);pttSafetyTimer=null;
  // If Python never reports the end (a lost notification), don't stay
  // "Listening". Every waiting/listening message restarts it, so a follow-up
  // listen gets its own full window (up to 6s wait + 30s phrase + STT).
  if(pttState!=='idle')pttSafetyTimer=setTimeout(()=>handleListenState('idle',''),PTT_SAFETY_MS);
  if(pttState==='idle'&&message)showPttNote(message);
  else{clearTimeout(pttNoteTimer);pttNoteTimer=null;restoreStatus();}
  setOrb();
}
btnPtt.onclick=async()=>{
  if(!ready)return;
  try{
    const r=await pywebview.api.push_to_talk();
    if(!(r&&r.success))showPttNote((r&&r.message)||'Push-to-talk is not available right now');
  }catch(e){
    console.error('[ptt] push_to_talk failed:',e);
    showPttNote('Push-to-talk failed: '+((e&&e.message)||e));
  }
};

// SUBTITLES (Api.get_subtitles / set_subtitles; saved, default off): the
// Settings switch #sw-cap and the left-column button #ctrl-caption show one
// value. They show in the floating orb's subtitle panel, so they need the orb.
function showSubtitles(on){
  capOn=!!on;
  setSw(swCap,capOn);ctrlCaption.classList.toggle('active',capOn);
}
async function loadSubtitles(){
  if(typeof pywebview.api.get_subtitles!=='function')return;
  const r=await pywebview.api.get_subtitles();
  showSubtitles(!!(r&&r.on));
}
async function toggleCaptions(){
  if(!ready)return;
  try{
    const r=await pywebview.api.set_subtitles(!capOn);
    showSubtitles(!!(r&&r.on));
    if(!(r&&r.success)){addMsg((r&&r.error)||'Could not save this setting','error');return;}
    addMsg(capOn?(r.orb?'Subtitles on':'Subtitles on. They show once the floating orb is on.'):'Subtitles off','system');
  }catch(e){console.error('Subtitles toggle error:',(e&&e.name)||'error');addMsg('Could not change subtitles','error');}
}
swCap.onclick=toggleCaptions;
ctrlCaption.onclick=toggleCaptions;

// Floating orb (off by default): Python saves the setting and shows or hides
// a small always-on-top window with only the orb (core/floating_orb.py). The
// one switch also turns on following the task, pointing before clicks and
// idle drift (Api.orb_option); task panels place themselves per task.
const swOrb=document.getElementById('sw-orb');
let orbOn=false;
// "Task panels" only acts while the floating orb is on: dim it then.
const ORB_OPTIONS=['orb_panels'];
function showOrbDependents(){
  for(const name of [...ORB_OPTIONS,'subtitles']){
    const row=document.getElementById('row-'+name);
    if(row)row.classList.toggle('inactive',!orbOn);
  }
}
async function loadOrbSetting(){
  if(typeof pywebview.api.get_floating_orb!=='function')return;
  orbOn=!!(await pywebview.api.get_floating_orb());
  setSw(swOrb,orbOn);
  showOrbDependents();
  if(typeof pywebview.api.get_orb_options!=='function')return;
  const opts=(await pywebview.api.get_orb_options())||{};
  for(const name of ORB_OPTIONS){
    const sw=document.getElementById('sw-'+name);
    setSw(sw,!!opts[name]);
    sw.onclick=async()=>{
      try{
        const r=await pywebview.api.set_orb_option(name,!sw.classList.contains('on'));
        setSw(sw,!!(r&&r.enabled));
        if(r&&r.error)addMsg('Orb: '+r.error,'error');
      }catch(e){console.error('Orb option toggle error:',e);}
    };
  }
}
swOrb.onclick=async()=>{
  if(!ready)return;
  try{
    const r=await pywebview.api.set_floating_orb(!orbOn);
    orbOn=!!(r&&r.enabled);
    setSw(swOrb,orbOn);
    showOrbDependents();
    if(r&&r.error)addMsg('Floating orb: '+r.error,'error');
  }catch(e){console.error('Floating orb toggle error:',e);}
};


function showAskUserPrompt(question){
  addMsg(question, 'assistant');
  unlockForAnswer("Type your answer...");
}
function unlockForAnswer(placeholder){
  inp.placeholder = placeholder;
  inp.focus();
  // Unlock the input so the user can answer, but the agent is still
  // running -- keep the orb/status showing that.
  busy=false;
  btnSend.disabled=inp.disabled=false;
  setMistStatus('listening','Waiting for your answer...');
  inp.dataset.answering = "true";
}

// The pause prompt (Api._pause_for_user) ended, by voice or by typing.
function closeAskPrompt(){
  if(confirmPrompt||inp.dataset.answering!=="true")return;
  inp.dataset.answering="false";
  inp.placeholder="Tell MistAI what to do...";
  setBusy(true);
}

// A confirmation (Api.ask_confirmation): the question as text plus Yes and No
// buttons. A click sends its answer once; the buttons go away after any answer
// (a click, speech or the text box), and Python closes the prompt either way.
// The text box keeps working as for any question.
let confirmPrompt=null;
// setConfirmCard: the display parts of the next prompt (same nonce), sent by
// Python just before showConfirmPrompt when the detail is long.
let confirmCard=null;
function setConfirmCard(card,nonce){confirmCard={card:card,nonce:String(nonce||'')};}
// pathText: text into el, each drive prefix (C: and so on) kept on the line with
// the rest of its path; the text itself is unchanged
function pathText(el,text){
  const parts=String(text||'').split(new RegExp('([A-Za-z]:'+String.fromCharCode(92,92)+')'));
  if(parts.length===1){el.textContent=parts[0];return el;}
  parts.forEach((part,i)=>{
    if(!part)return;
    const s=document.createElement('span');
    if(i%2)s.className='drive';
    s.textContent=part;
    el.appendChild(s);
  });
  return el;
}
// fillConfirmCard: the warning, folder and boxed detail under the question
function fillConfirmCard(box,card){
  const line=(cls,text,parent)=>{
    const d=document.createElement(parent?'span':'div');
    if(cls)d.className=cls;
    pathText(d,text);
    (parent||box).appendChild(d);
    return d;
  };
  if(card.warning)line('confirm-warning',card.warning);
  if(card.folder)line('',card.folder,line('confirm-folder',card.folder_label+': '));
  if(card.detail){
    line('confirm-label',card.label);
    line('confirm-detail',card.detail).tabIndex=0;   // keyboard scroll
  }
}
function showConfirmPrompt(question){
  const offerRemember=arguments[1]===true;   // messages only, from Python
  // This prompt's id from Python: every answer to it carries it, so an old or
  // forged answer is ignored there.
  const nonce=typeof arguments[2]==='string'?arguments[2]:'';
  closeConfirmPrompt();
  const box=addMsg('', 'assistant confirm');
  const q=document.createElement('div');
  q.className='confirm-q';   // a guard warning sits on its own line above the card
  q.textContent=String(question||'');
  box.appendChild(q);
  const card=confirmCard&&confirmCard.nonce===nonce?confirmCard.card:null;
  confirmCard=null;
  if(card){
    box.className+=' card';
    q.textContent=String(card.question||question||'');
    fillConfirmCard(box,card);
  }
  const row=document.createElement('div');
  row.className='confirm-buttons';
  // offerRemember: a third button, a yes that Python also remembers for this person.
  const buttons=[['yes','Yes','btn-save'],['no','No','btn-cancel']];
  if(offerRemember)buttons.push(['remember','Always for this person','btn-cancel']);
  for(const [answer,label,cls] of buttons){
    const b=document.createElement('button');
    b.className=cls;b.textContent=label;
    b.onclick=()=>answerConfirm(answer,label);
    row.appendChild(b);
  }
  box.appendChild(row);
  confirmPrompt={row,nonce};
  unlockForAnswer("Type yes or no, or press a button...");
  if(card&&typeof chat!=='undefined')chat.scrollTop=chat.scrollHeight;   // buttons in view
}
function closeConfirmPrompt(){
  if(!confirmPrompt)return false;
  confirmPrompt.row.remove();
  confirmPrompt=null;
  if(inp.dataset.answering==="true"){
    inp.dataset.answering="false";
    inp.placeholder="Tell MistAI what to do...";
    setBusy(true);
  }
  return true;
}
async function answerConfirm(answer,label){
  const nonce=confirmPrompt?confirmPrompt.nonce:'';
  if(!closeConfirmPrompt())return;     // already answered: never a second submit
  addMsg(label,'user');
  try{await pywebview.api.submit_answer(answer,'button',nonce);}
  catch(e){addMsg('Error: '+e,'error');}
}

// POPUP LAYERS: one stack for Settings, the popups over it and the voice
// list. The layer shown last is on top: Escape closes only it (the voice
// list, then a popup, then Settings), Tab cycles only its controls, and a
// click outside reaches only it (and only if it has an `outside` handler:
// the modals' backdrops do nothing). Each layer: {el, close, items?,
// outside?, inside?, isOpen?}; each close function calls closePopup or
// untrackPopup, so a closed layer leaves the stack.
const popupLayers=[];
// popupOpen: true while the modal el is shown (class "open")
function popupOpen(el){return !!el&&!!el.classList&&el.classList.contains('open');}
// layerOpen: a layer's own open test (default: its modal is shown)
function layerOpen(l){return l.isOpen?l.isOpen():popupOpen(l.el);}
// untrackPopup: take el's layer off the stack (nothing else changes)
function untrackPopup(el){const i=popupLayers.findIndex(l=>l.el===el);if(i>=0)popupLayers.splice(i,1);}
// trackPopup: put el's layer on top of the stack (once)
function trackPopup(el,opts){untrackPopup(el);popupLayers.push(Object.assign({},opts||{},{el:el}));}
// topPopup: the top layer still open (layers closed some other way drop off)
function topPopup(){
  while(popupLayers.length&&!layerOpen(popupLayers[popupLayers.length-1]))popupLayers.pop();
  return popupLayers.length?popupLayers[popupLayers.length-1]:null;
}
// openPopup: show the modal el on top and focus opts.first
function openPopup(el,opts){
  el.classList.add('open');
  trackPopup(el,opts);
  if(opts&&opts.first&&opts.first.focus)opts.first.focus();
}
// closePopup: hide the modal el; false when it was not open
function closePopup(el){
  untrackPopup(el);
  if(!popupOpen(el))return false;
  el.classList.remove('open');
  return true;
}
// closePopupsAbove: close every layer shown after el, top first
function closePopupsAbove(el){
  const i=popupLayers.findIndex(l=>l.el===el);
  if(i<0)return;
  for(const l of popupLayers.slice(i+1).reverse())l.close();
}
// escapeTopPopup: Escape closes the top layer only; false when none is open
function escapeTopPopup(){const t=topPopup();if(!t)return false;t.close();return true;}
// trapPopupTab: Tab and Shift+Tab cycle through the top layer's controls
function trapPopupTab(e){
  const t=topPopup();
  const items=t&&t.items?t.items():[];
  if(!items.length)return;
  const i=items.indexOf(document.activeElement);
  e.preventDefault();
  const next=e.shiftKey?(i<=0?items.length-1:i-1):(i<0||i>=items.length-1?0:i+1);
  items[next].focus();
}
// visibleControls: a popup's enabled, shown buttons and inputs, in page order
function visibleControls(el){
  return el&&el.querySelectorAll?Array.from(el.querySelectorAll('button,input,select,textarea')).filter(c=>!c.disabled&&c.offsetParent!==null):[];
}
// A press outside the top layer goes to its outside handler (the voice list closes).
window.addEventListener('pointerdown',e=>{
  const t=topPopup(),box=t&&(t.inside||t.el);
  if(t&&t.outside&&box&&box.contains&&!box.contains(e.target))t.outside();
});

// SETTINGS MODAL: open (focus goes to the search box), close (Esc, the X;
// focus returns to the gear), the category rail and the search. Clicking the
// dim backdrop does nothing (nothing is discarded: every control saved already).
const setSearch=document.getElementById('set-search'),setNoMatch=document.getElementById('set-no-match');
let settingsOpener=null,settingsCat='general';
const SET_CATS=['general','speech','screen','memory','welcome','browser','privacy','about'];
function catTab(cat){return document.getElementById('cat-'+cat);}
function catPane(cat){return document.getElementById('pane-'+cat);}
function showCategory(cat,focusTab){
  if(!SET_CATS.includes(cat))cat='general';
  settingsCat=cat;
  for(const c of SET_CATS){
    const on=c===cat,tab=catTab(c),pane=catPane(c);
    tab.setAttribute('aria-selected',on?'true':'false');
    tab.tabIndex=on?0:-1;
    if(!setSearch.value.trim())pane.classList.toggle('shown',on);
  }
  if(focusTab)catTab(cat).focus();
}
for(const c of SET_CATS){
  const tab=catTab(c);
  tab.onclick=()=>{if(setSearch.value){setSearch.value='';filterSettings();}showCategory(c);};
  // Up/Down (and Home/End) move between categories, like a vertical tab list.
  tab.onkeydown=e=>{
    const i=SET_CATS.indexOf(c);
    const to={ArrowDown:i+1,ArrowUp:i-1,Home:0,End:SET_CATS.length-1}[e.key];
    if(to===undefined)return;
    e.preventDefault();
    showCategory(SET_CATS[(to+SET_CATS.length)%SET_CATS.length],true);
  };
}
// Search: rows whose label (data-label + the visible name) holds every typed
// word stay; other rows, empty groups and empty categories hide. Matches from
// every category show at once, each under its category's title; clearing it
// returns to the selected category.
function rowsOf(pane){return pane.querySelectorAll?Array.from(pane.querySelectorAll('.set-row')):[];}
function filterSettings(){
  const words=setSearch.value.toLowerCase().split(/\\s+/).filter(Boolean);
  let any=false;
  for(const c of SET_CATS){
    const pane=catPane(c);
    let hits=0;
    for(const row of rowsOf(pane)){
      const name=row.querySelector?(row.querySelector('.set-name')||{}).textContent||'':'';
      const text=((row.dataset.label||'')+' '+name).toLowerCase();
      const hit=!words.length||words.every(w=>text.includes(w));
      row.hidden=!hit;
      if(hit)hits++;
    }
    // A group heading shows when a row after it (before the next heading) does.
    if(pane.querySelectorAll)for(const h of pane.querySelectorAll('.set-group')){
      let el=h.nextElementSibling,show=false;
      while(el&&!el.classList.contains('set-group')){
        if(el.classList.contains('set-row')&&!el.hidden)show=true;
        el=el.nextElementSibling;
      }
      h.hidden=words.length>0&&!show;
    }
    catTab(c).classList.toggle('no-match',words.length>0&&!hits);
    pane.classList.toggle('shown',words.length?hits>0:c===settingsCat);
    if(hits)any=true;
  }
  setNoMatch.hidden=!words.length||any;
  // The category titles show only during a search (results name their category).
  const paneBox=document.getElementById('set-pane');
  if(paneBox&&paneBox.classList)paneBox.classList.toggle('searching',words.length>0);
}
setSearch.oninput=filterSettings;
function openAPIModal(){
  settingsOpener=document.activeElement&&document.activeElement.focus?document.activeElement:null;
  openPopup(apiModal,{close:closeAPIModal,items:settingsFocusables});
  showCategory(settingsCat);
  setSearch.focus();
  if(ready){runStep('sending',loadSendSetting);runStep('signins',loadSignins);runStep('prestart',loadPrestart);runStep('runlog',loadRunLog);runStep('welcome',loadWelcome);runStep('speech',loadSpeechLevel);runStep('sttengine',loadSpeechEngine);runStep('heymist',loadHeyMist);runStep('voice',loadVoice);runStep('talk',loadTalkShortcut);runStep('wake',loadWakeState);runStep('clip',loadClipHint);runStep('routines',loadRoutines);runStep('reminders',loadReminders);runStep('job',loadJob);runStep('briefing',loadBriefing);runStep('typedspeech',loadTypedSpeech);runStep('unfinished',loadUnfinished);runStep('neverread',loadNeverRead);}
}
function closeAPIModal(){
  if(!popupOpen(apiModal))return;
  closePopupsAbove(apiModal);   // the voice list and any popup over Settings, top first
  endTalkCapture(true);
  closePopup(apiModal);
  if(setSearch.value){setSearch.value='';filterSettings();}
  document.getElementById('btn-settings').focus();
}
document.getElementById('btn-settings-close').onclick=closeAPIModal;
// The focus trap: Tab and Shift+Tab stay inside the open modal (its visible,
// enabled controls, in page order).
function settingsFocusables(){
  const panel=apiModal.querySelector?apiModal.querySelector('.settings-panel'):null;
  if(!panel||!panel.querySelectorAll)return [];
  return Array.from(panel.querySelectorAll('button,input,select,textarea,[tabindex]'))
    .filter(el=>!el.disabled&&el.tabIndex>=0&&el.offsetParent!==null);
}
// Escape closes the top popup layer (the voice list, a popup, then Settings)
// and Tab stays inside it (a key capture for the Talk shortcut takes every
// key first); Enter in the key field saves it.
window.addEventListener('keydown',e=>{
  if(talkCapturing){captureTalkKey(e);return;}
  if(e.key==='Escape')escapeTopPopup();
  else if(e.key==='Tab'&&topPopup())trapPopupTab(e);
  else if(e.key==='Enter'&&e.target&&e.target.id==='apiKeyInput')saveAPIKey();
  else keyClick(e);
});

// MESSAGES: one switch, "Ask me before sending a message for you". Python
// maps it onto the ask-before-sending modes (on = always ask, off = ask when
// unsure; it never turns asking fully off) and returns every sentence the page shows, plus the
// remembered approvals count. Loaded when Settings opens.
const swSend=document.getElementById('sw-send'),sendNote=document.getElementById('send-note');
const sendHelpEl=document.getElementById('send-help');
function showSendNote(text,isError){
  sendNote.textContent=text;
  sendNote.className='card-note'+(isError?' error':'');
}
function showSend(s){
  setSw(swSend,!!s.on);
  sendHelpEl.textContent=String(s.help||'');
  showSendNote(s.on?'':String(s.note||s.off_help||''),false);
  showApprovals(Number(s.approvals)||0);
}
async function loadSendSetting(){
  try{
    const s=await pywebview.api.get_send_confirmation();
    if(!s||typeof s.on!=='boolean')throw new Error('no setting was returned');
    showSend(s);
  }catch(e){
    console.error('[send] could not load the setting:',e);
    showSendNote('Could not load this setting: '+((e&&e.message)||e),true);
  }
}
swSend.onclick=async()=>{
  if(!ready)return;
  try{
    const r=await pywebview.api.set_send_confirmation(!swSend.classList.contains('on'));
    if(r&&typeof r.on==='boolean')showSend(r);
    if(!(r&&r.success))showSendNote((r&&r.error)||'Could not save this setting',true);
  }catch(err){
    console.error('[send] save failed:',err);
    await loadSendSetting();
  }
};
// Remembered "Always for this person" approvals: a count and Forget all, as
// small text, shown only while there is at least one.
const approvalsNote=document.getElementById('approvals-note'),approvalsRow=document.getElementById('approvals-row');
function showApprovals(n){
  approvalsRow.hidden=!(n>0);
  approvalsNote.textContent=n>0?'Remembered approvals: '+n:'';
}
async function loadApprovals(){
  try{
    showApprovals(Number(await pywebview.api.get_remembered_approvals_count())||0);
  }catch(e){
    console.error('[approvals] could not load the count:',e);
    showApprovals(0);
  }
}
// Forget all asks first, in the page: the first click arms it, a second
// click within 5 s forgets; otherwise it disarms.
const btnForget=document.getElementById('btn-forget-approvals');
let forgetArmed=null;
function disarmForget(){
  if(forgetArmed)clearTimeout(forgetArmed);
  forgetArmed=null;btnForget.textContent='Forget all';
}
btnForget.onclick=async()=>{
  if(!ready)return;
  if(!forgetArmed){
    btnForget.textContent='Click again to forget all';
    forgetArmed=setTimeout(disarmForget,5000);
    return;
  }
  disarmForget();
  try{
    const r=await pywebview.api.forget_remembered_approvals();
    if(!(r&&r.success))addMsg((r&&r.error)||'Could not forget the approvals','error');
  }catch(err){console.error('[approvals] forget failed:',err);}
  await loadApprovals();
};

// WELCOME HOME (Api.get_welcome_home / set_welcome_home / clear_work_notes):
// every switch, the phrase picker, the custom phrase and the spoken response
// save at once; Python validates and returns the whole state.
const swWh=document.getElementById('sw-wh'),selWhPreset=document.getElementById('sel-wh-preset');
const whPhrase=document.getElementById('wh-phrase'),whResponse=document.getElementById('wh-response');
const selWhSens=document.getElementById('sel-wh-sens'),whNote=document.getElementById('wh-note');
const WH_SWITCHES={'sw-wh':'enabled','sw-wh-vscode':'open_vscode','sw-wh-details':'speak_details',
  'sw-wh-launch':'listen_at_launch','sw-wh-clap':'clap_only','sw-wh-combo':'clap_and_phrase'};
function showWhNote(text,isError){whNote.textContent=String(text||'');whNote.className='card-note'+(isError?' error':'');}
function showWelcome(s){
  for(const [id,key] of Object.entries(WH_SWITCHES))setSw(document.getElementById(id),!!s[key]);
  selWhPreset.innerHTML='';
  for(const p of (Array.isArray(s.presets)?s.presets:[])){
    const o=document.createElement('option');o.value=String(p.id);o.textContent=String(p.label);selWhPreset.appendChild(o);
  }
  selWhPreset.value=String(s.preset||'home');
  if(document.activeElement!==whPhrase)whPhrase.value=String(s.custom_phrase||'');
  if(document.activeElement!==whResponse)whResponse.value=String(s.response||'');
  whResponse.placeholder=String(s.default_response||'');
  selWhSens.value=String(s.clap_sensitivity||'medium');
  const n=s.notes||{};
  document.getElementById('btn-wh-clear').disabled=!n.has;
  showOpenList(s);
  const parts=s.recap||{};
  for(const [id,key] of Object.entries(WH_RECAP))document.getElementById(id).checked=parts[key]!==false;
  showWelcomeDeps(s);
}
// WELCOME HOME OPEN LIST: one row per item (label, move up/down, Remove);
// moving and removing send the whole reordered list (set_welcome_home), adding
// goes through add_welcome_item / pick_welcome_folder (Python checks the app
// resolves and the folder exists). Adding stops at open_max items.
const whOpenList=document.getElementById('wh-open-list'),whAddBox=document.getElementById('wh-add-box');
const whAddInput=document.getElementById('wh-add-input'),selWhApps=document.getElementById('sel-wh-open-apps');
const WH_RECAP={'chk-wh-recap-notes':'notes','chk-wh-recap-reminders':'reminders','chk-wh-recap-unfinished':'unfinished'};
let whItems=[],whAddKind='';
function whItemRef(it){return it.kind==='vscode'?{kind:'vscode'}:{kind:String(it.kind),value:String(it.value)};}
function whListButton(text,title,fn,disabled){
  const b=document.createElement('button');b.className='link-btn';b.textContent=text;b.title=title;
  b.disabled=!!disabled;b.onclick=fn;return b;
}
function showOpenList(s){
  const items=Array.isArray(s.open_list)?s.open_list:[],max=Number(s.open_max)||5;
  whItems=items.map(whItemRef);
  whOpenList.textContent='';
  items.forEach((it,i)=>{
    const li=document.createElement('li'),label=document.createElement('span');
    label.textContent=(i+1)+'. '+String(it.label||'');
    if(it.value)label.title=String(it.value);
    const ctrls=document.createElement('span');ctrls.className='set-ctrls';
    ctrls.appendChild(whListButton('Up','Move up',()=>moveOpenItem(i,-1),i===0));
    ctrls.appendChild(whListButton('Down','Move down',()=>moveOpenItem(i,1),i===items.length-1));
    ctrls.appendChild(whListButton('Remove','Remove from the list',()=>moveOpenItem(i,0)));
    li.appendChild(label);li.appendChild(ctrls);whOpenList.appendChild(li);
  });
  if(!items.length){const li=document.createElement('li');li.textContent='Nothing opens.';whOpenList.appendChild(li);}
  const full=items.length>=max;
  for(const id of ['btn-wh-add-app','btn-wh-add-folder','btn-wh-add-site','btn-wh-add-vscode'])
    document.getElementById(id).disabled=full;
  document.getElementById('btn-wh-add-vscode').hidden=items.some(it=>it.kind==='vscode');
  document.getElementById('wh-add-hint').textContent=full?('The list is full ('+max+' items).'):('Up to '+max+': an app, a folder or a website.');
  if(full)closeAddBox();
}
function moveOpenItem(i,step){
  const list=whItems.slice(),[it]=list.splice(i,1);
  if(step)list.splice(i+step,0,it);
  saveWelcome({open_items:list});
}
async function addOpenItem(call){
  if(!ready)return;
  try{
    const r=await call();
    if(r&&r.presets)showWelcome(r);
    const ok=!!(r&&r.success);
    if(ok)closeAddBox();
    showWhNote(ok?'':((r&&r.error)||'Could not add this item'),!ok);
  }catch(e){console.error('[welcome] add failed:',e);await loadWelcome();}
}
function closeAddBox(){whAddBox.hidden=true;whAddKind='';whAddInput.value='';}
async function openAddBox(kind){
  whAddKind=kind;whAddInput.value='';whAddBox.hidden=false;
  whAddInput.placeholder=kind==='app'?'App name':'https://...';
  selWhApps.hidden=kind!=='app';selWhApps.innerHTML='';
  if(kind==='app'){
    const first=document.createElement('option');first.value='';first.textContent='Open apps...';selWhApps.appendChild(first);
    try{
      const r=await pywebview.api.get_welcome_open_apps();
      for(const a of ((r&&Array.isArray(r.apps))?r.apps:[])){
        const o=document.createElement('option');o.value=String(a);o.textContent=String(a);selWhApps.appendChild(o);
      }
    }catch(e){console.error('[welcome] open apps failed:',e);}
  }
  whAddInput.focus();
}
selWhApps.onchange=()=>{if(selWhApps.value)whAddInput.value=selWhApps.value;};
document.getElementById('btn-wh-add-app').onclick=()=>openAddBox('app');
document.getElementById('btn-wh-add-site').onclick=()=>openAddBox('url');
document.getElementById('btn-wh-add-folder').onclick=()=>{closeAddBox();addOpenItem(()=>pywebview.api.pick_welcome_folder());};
document.getElementById('btn-wh-add-vscode').onclick=()=>addOpenItem(()=>pywebview.api.add_welcome_item('vscode',''));
document.getElementById('btn-wh-add-ok').onclick=()=>{
  const kind=whAddKind,value=whAddInput.value.trim();
  if(kind)addOpenItem(()=>pywebview.api.add_welcome_item(kind,value));
};
whAddInput.onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();document.getElementById('btn-wh-add-ok').onclick();}};
document.getElementById('btn-wh-add-cancel').onclick=()=>{closeAddBox();showWhNote('',false);};
for(const [id,key] of Object.entries(WH_RECAP)){
  const box=document.getElementById(id);
  box.onchange=()=>saveWelcome({recap:{[key]:box.checked}});
}
// Dependent rows dim while Welcome home is off (still usable, nothing hides).
// Clap-only and "Require clap AND phrase" exclude each other: the one that
// cannot be turned on now is disabled with a one-line reason.
const WH_CONFLICTS={'sw-wh-clap':['clap_and_phrase','Off while Require clap AND phrase is on.'],
  'sw-wh-combo':['clap_only','Off while Clap-only mode is on (the phrase needs speech recognition).']};
function showWelcomeDeps(s){
  const on=!!s.enabled;
  if(apiModal.querySelectorAll)for(const row of apiModal.querySelectorAll('.set-row[data-dep="wh"]'))
    row.classList.toggle('inactive',!on);
  for(const [id,[other,why]] of Object.entries(WH_CONFLICTS)){
    const sw=document.getElementById(id),blocked=!!s[other];
    sw.classList.toggle('disabled',blocked);
    sw.setAttribute('aria-disabled',blocked?'true':'false');
    document.getElementById('reason-'+id.slice(3)).textContent=blocked?why:'';
  }
}
async function loadWelcome(){
  try{const s=await pywebview.api.get_welcome_home();if(s)showWelcome(s);showWhNote('',false);}
  catch(e){console.error('[welcome] could not load the setting:',e);showWhNote('Could not load this setting',true);}
}
async function saveWelcome(changes){
  if(!ready)return;
  try{
    const r=await pywebview.api.set_welcome_home(changes);
    if(r&&r.presets)showWelcome(r);
    runStep('wake',loadWakeState);
    showWhNote((r&&!r.success)?(r.error||'Could not save this setting'):'',!!(r&&!r.success));
  }catch(e){console.error('[welcome] save failed:',e);await loadWelcome();}
}
for(const [id,key] of Object.entries(WH_SWITCHES)){
  const sw=document.getElementById(id);
  sw.onclick=()=>{if(!sw.classList.contains('disabled'))saveWelcome({[key]:!sw.classList.contains('on')});};
}
selWhPreset.onchange=()=>saveWelcome({preset:selWhPreset.value});
selWhSens.onchange=()=>saveWelcome({clap_sensitivity:selWhSens.value});
whPhrase.onchange=()=>saveWelcome({custom_phrase:whPhrase.value});
whResponse.onchange=()=>saveWelcome({response:whResponse.value});
document.getElementById('btn-wh-clear').onclick=async()=>{
  if(!ready)return;
  try{
    const r=await pywebview.api.clear_work_notes();
    showWhNote((r&&r.success)?'Work notes cleared.':((r&&r.error)||'Could not clear the notes'),!(r&&r.success));
  }catch(e){console.error('[welcome] clear failed:',e);}
  await loadWelcome();
};

// ASSISTANT > ROUTINES: the saved routines (Api.get_routines), each with its
// first trigger and a Delete; "Delete all" asks again in the page first.
const routinesList=document.getElementById('routines-list'),routinesNote=document.getElementById('routines-note');
const btnRoutinesClear=document.getElementById('btn-routines-clear');
let routinesArmed=null;
function showRoutines(r){
  const items=(r&&Array.isArray(r.routines))?r.routines:[];
  routinesList.textContent='';
  for(const it of items){
    const li=document.createElement('li');
    const label=document.createElement('span');
    label.textContent=String(it.name)+' — say "'+String(it.trigger)+'" ('+Number(it.steps)+(Number(it.steps)===1?' step)':' steps)');
    const del=document.createElement('button');
    del.className='link-btn';del.textContent='Delete';del.title='Delete this routine';
    del.onclick=async()=>{if(!ready)return;try{showRoutines(await pywebview.api.delete_routine(it.name));}catch(e){console.error('[routines] delete failed:',e);}};
    li.appendChild(label);li.appendChild(del);routinesList.appendChild(li);
  }
  btnRoutinesClear.hidden=!items.length;
  routinesNote.textContent=items.length?'':'No routines yet.';
}
async function loadRoutines(){
  try{showRoutines(await pywebview.api.get_routines());}
  catch(e){console.error('[routines] could not load:',e);showRoutines(null);}
}
function disarmRoutines(){if(routinesArmed)clearTimeout(routinesArmed);routinesArmed=null;btnRoutinesClear.textContent='Delete all';}
btnRoutinesClear.onclick=async()=>{
  if(!ready)return;
  if(!routinesArmed){btnRoutinesClear.textContent='Click again to delete all';routinesArmed=setTimeout(disarmRoutines,5000);return;}
  disarmRoutines();
  try{showRoutines(await pywebview.api.delete_all_routines());}catch(e){console.error('[routines] delete all failed:',e);}
};
// MEMORY > REMINDERS: every pending reminder (Api.get_upcoming_reminders =
// list_reminders, the list the sidebar tile counts; a due one not fired yet
// says "due now"), soonest first, each with a Cancel (Api.cancel_reminder).
// Manage opens the Reminders popup.
const remindersList=document.getElementById('reminders-list'),remindersNote=document.getElementById('reminders-note');
function showReminders(r){
  const items=(r&&Array.isArray(r.reminders))?r.reminders:[];
  remindersList.textContent='';
  for(const it of items){
    const li=document.createElement('li');
    const label=document.createElement('span');
    label.textContent=String(it.text)+(it.state==='due'?' (due now)':it.when?' ('+String(it.when)+')':' (note)');
    const del=document.createElement('button');
    del.className='link-btn';del.textContent='Cancel';del.title='Cancel this reminder';
    del.onclick=async()=>{if(!ready)return;try{showReminders(await pywebview.api.cancel_reminder(it.id));}catch(e){console.error('[reminders] cancel failed:',e);}};
    li.appendChild(label);li.appendChild(del);remindersList.appendChild(li);
  }
  remindersNote.textContent=items.length?'':'No upcoming reminders.';
}
async function loadReminders(){
  try{showReminders(await pywebview.api.get_upcoming_reminders());}
  catch(e){console.error('[reminders] could not load:',e);showReminders(null);}
}
// ASSISTANT > BACKGROUND JOB: the running job (Api.get_current_job) and its
// Cancel job button (Api.cancel_job). Stop with no task running cancels it too.
const jobHint=document.getElementById('job-hint'),jobNote=document.getElementById('job-note'),btnJobCancel=document.getElementById('btn-job-cancel');
function showJob(r){
  const job=(r&&r.job)?r.job:null;
  jobHint.textContent=job?('Running: '+String(job.title)):'Nothing running in the background.';
  btnJobCancel.hidden=!job;
}
async function loadJob(){
  try{showJob(await pywebview.api.get_current_job());jobNote.textContent='';}
  catch(e){console.error('[job] could not load:',e);showJob(null);}
}
btnJobCancel.onclick=async()=>{
  if(!ready)return;
  try{const r=await pywebview.api.cancel_job();jobNote.textContent=(r&&r.success)?'Cancelling...':'';showJob(r&&r.success?null:r);}
  catch(e){console.error('[job] cancel failed:',e);}
};
// ASSISTANT > DAILY BRIEFING (Api.get_briefing_setting / set_briefing_setting).
const swBriefing=document.getElementById('sw-briefing'),briefingNote=document.getElementById('briefing-note');
async function loadBriefing(){
  try{const r=await pywebview.api.get_briefing_setting();setSw(swBriefing,!!(r&&r.on));briefingNote.textContent='';}
  catch(e){console.error('[briefing] could not load:',e);briefingNote.textContent='Could not load this setting';}
}
swBriefing.onclick=async()=>{
  if(!ready)return;
  try{
    const r=await pywebview.api.set_briefing_setting(!swBriefing.classList.contains('on'));
    setSw(swBriefing,!!(r&&r.on));briefingNote.textContent=(r&&!r.success)?(r.error||'Could not save this setting'):'';
  }catch(e){console.error('[briefing] save failed:',e);await loadBriefing();}
};
// SPEECH > HEARING (Api.get_speech_engine / set_speech_engine).
const selStt=document.getElementById('sel-stt'),sttNote=document.getElementById('stt-note');
// Title: show the engine in use and any load problem
function showSpeechEngine(r){
  if(!r)return;
  if(r.engine)selStt.value=r.engine;
  const msg=(r.success===false)?String(r.error||'Could not save this setting'):String(r.message||'');
  sttNote.textContent=msg;sttNote.className='card-note'+(msg?' error':'');
}
// Title: read the engine choice when Settings opens
async function loadSpeechEngine(){
  if(typeof pywebview.api.get_speech_engine!=='function')return;
  try{showSpeechEngine(await pywebview.api.get_speech_engine());}
  catch(e){console.error('[speech engine] could not load:',e);sttNote.textContent='Could not load this setting';}
}
selStt.onchange=async()=>{
  if(!ready)return;
  try{showSpeechEngine(await pywebview.api.set_speech_engine(selStt.value));await loadWakeState();}
  catch(e){console.error('[speech engine] save failed:',e);await loadSpeechEngine();}
};
// SPEECH > HEARING "Hey Mist" (Api.get_hey_mist / set_hey_mist).
const swHeyMist=document.getElementById('sw-hey-mist'),heyMistNote=document.getElementById('hey-mist-note');
function showHeyMist(on){heyMist=!!on;setSw(swHeyMist,heyMist);if(pttNoteTimer===null)restoreStatus();}
async function loadHeyMist(){
  if(typeof pywebview.api.get_hey_mist!=='function')return;
  try{const r=await pywebview.api.get_hey_mist();showHeyMist(r&&r.on);heyMistNote.textContent='';}
  catch(e){console.error('[hey mist] could not load:',e);heyMistNote.textContent='Could not load this setting';}
}
swHeyMist.onclick=async()=>{
  if(!ready)return;
  try{
    const r=await pywebview.api.set_hey_mist(!swHeyMist.classList.contains('on'));
    showHeyMist(r&&r.on);heyMistNote.textContent=(r&&!r.success)?String(r.error||'Could not save this setting'):'';
  }catch(e){console.error('[hey mist] save failed:',e);await loadHeyMist();}
};
// ASSISTANT > ANSWERS (Api.get_speak_typed_answers / set_speak_typed_answers).
const swTypedSpeech=document.getElementById('sw-typed-speech'),typedSpeechNote=document.getElementById('typed-speech-note');
async function loadTypedSpeech(){
  try{const r=await pywebview.api.get_speak_typed_answers();setSw(swTypedSpeech,!!(r&&r.on));typedSpeechNote.textContent='';}
  catch(e){console.error('[typed speech] could not load:',e);typedSpeechNote.textContent='Could not load this setting';}
}
swTypedSpeech.onclick=async()=>{
  if(!ready)return;
  try{
    const r=await pywebview.api.set_speak_typed_answers(!swTypedSpeech.classList.contains('on'));
    setSw(swTypedSpeech,!!(r&&r.on));typedSpeechNote.textContent=(r&&!r.success)?(r.error||'Could not save this setting'):'';
  }catch(e){console.error('[typed speech] save failed:',e);await loadTypedSpeech();}
};
// ASSISTANT > CONTINUE: the unfinished task kept for "continue" (age only).
const btnUnfinished=document.getElementById('btn-unfinished-forget'),unfinishedHint=document.getElementById('unfinished-hint');
async function loadUnfinished(){
  try{
    const u=await pywebview.api.get_unfinished_task();
    btnUnfinished.disabled=!(u&&u.kept);
    unfinishedHint.textContent=(u&&u.kept)?('One unfinished task is kept ('+(u.hours<1?'under an hour':u.hours+' h')+' old).'):'Kept for a day so "continue" can pick it up.';
  }catch(e){console.error('[unfinished] could not load:',e);}
}
btnUnfinished.onclick=async()=>{
  if(!ready)return;
  try{await pywebview.api.forget_unfinished_task();}catch(e){console.error('[unfinished] forget failed:',e);}
  await loadUnfinished();
};

// RUN LOGS: "Save run logs" (Api.get_run_log_setting / set_run_log; the note
// says when MISTAI_RUN_LOG overrides it) and "Open logs folder".
const swRunLog=document.getElementById('sw-runlog'),runLogNote=document.getElementById('runlog-note');
function showRunLog(s,err){
  if(s&&typeof s.on==='boolean')setSw(swRunLog,s.on);
  runLogNote.textContent=String(err||(s&&s.note)||'');
  runLogNote.className='card-note'+(err?' error':'');
}
async function loadRunLog(){
  try{showRunLog(await pywebview.api.get_run_log_setting());}
  catch(e){console.error('[runlog] could not load the setting:',e);showRunLog(null,'Could not load this setting');}
}
swRunLog.onclick=async()=>{
  if(!ready)return;
  try{
    const r=await pywebview.api.set_run_log(!swRunLog.classList.contains('on'));
    showRunLog(r,(r&&!r.success)?(r.error||'Could not save this setting'):'');
  }catch(err){console.error('[runlog] save failed:',err);await loadRunLog();}
};
document.getElementById('btn-open-logs').onclick=async()=>{
  if(!ready)return;
  try{
    const r=await pywebview.api.open_logs_folder();
    if(!(r&&r.success))showRunLog(null,(r&&r.error)||'Could not open the logs folder');
  }catch(err){console.error('[runlog] open folder failed:',err);}
};

// BROWSER SIGN-INS: the switch, the browser dropdown (browsers found on this
// PC, from Python; an unsupported one says so) and "Sign in inside Mist's
// browser". Every sentence comes from Python (Api.get_browser_signins).
const swSignins=document.getElementById('sw-signins'),selBrowser=document.getElementById('sel-signins-browser');
const signinsNote=document.getElementById('signins-note'),signinsHelp=document.getElementById('signins-help');
const btnSigninBrowser=document.getElementById('btn-signin-browser');
const btnRefreshSignins=document.getElementById('btn-refresh-signins');
function showSigninsNote(text,isError){
  signinsNote.textContent=String(text||'');
  signinsNote.className='card-note'+(isError?' error':'');
}
function showSignins(s){
  setSw(swSignins,!!s.enabled);
  const browsers=Array.isArray(s.browsers)?s.browsers:[];
  selBrowser.innerHTML='';
  for(const b of browsers){
    const opt=document.createElement('option');
    opt.value=String(b.id);
    opt.textContent=String(b.label||b.id)+(b.supported?'':' - '+String(b.note||'Not supported'));
    selBrowser.appendChild(opt);
  }
  if(s.source)selBrowser.value=String(s.source);
  btnRefreshSignins.disabled=!(s.enabled&&s.supported);   // only the Firefox copy can refresh
  const refreshRow=btnRefreshSignins.closest?btnRefreshSignins.closest('.set-row'):null;
  if(refreshRow)refreshRow.classList.toggle('inactive',btnRefreshSignins.disabled);
  showSigninsNote(s.supported===false?s.note:'',false);
  signinsHelp.textContent=String(s.explanation||'');
  document.getElementById('signins-google').textContent=String(s.google_note||'');
}
async function loadSignins(){
  try{
    const s=await pywebview.api.get_browser_signins();
    if(!s||!Array.isArray(s.browsers))throw new Error('no setting was returned');
    showSignins(s);
  }catch(e){
    console.error('[signins] could not load the setting:',e);
    showSigninsNote('Could not load this setting: '+((e&&e.message)||e),true);
  }
}
async function saveSignins(enabled,source){
  if(!ready)return;
  try{
    const r=await pywebview.api.set_browser_signins(enabled,source);
    if(r&&Array.isArray(r.browsers))showSignins(r);
    if(!(r&&r.success))showSigninsNote((r&&r.error)||'Could not save this setting',true);
    else if(enabled!==null)addMsg('Browser sign-ins '+(r.enabled?'on':'off')
      +': applies the next time the Mist browser starts','system');
  }catch(err){
    console.error('[signins] save failed:',err);
    await loadSignins();
  }
}
swSignins.onclick=()=>saveSignins(!swSignins.classList.contains('on'),selBrowser.value||null);
selBrowser.onchange=()=>saveSignins(null,selBrowser.value);
btnSigninBrowser.onclick=async()=>{
  if(!ready)return;
  btnSigninBrowser.disabled=true;
  try{
    const r=await pywebview.api.open_signin_browser();
    showSigninsNote((r&&r.message)||'',!(r&&r.success));
  }catch(e){
    console.error('[signins] could not open the browser:',e);
    showSigninsNote("Could not open Mist's browser",true);
  }finally{btnSigninBrowser.disabled=false;}
};
// "Start Mist's browser early" (Api.get/set_browser_prestart).
const swPrestart=document.getElementById('sw-prestart'),prestartNote=document.getElementById('prestart-note');
async function loadPrestart(){
  try{const s=await pywebview.api.get_browser_prestart();setSw(swPrestart,!!(s&&s.enabled));prestartNote.textContent='';}
  catch(e){console.error('[prestart] could not load the setting:',e);prestartNote.textContent='Could not load this setting';}
}
swPrestart.onclick=async()=>{
  if(!ready)return;
  try{
    const r=await pywebview.api.set_browser_prestart(!swPrestart.classList.contains('on'));
    setSw(swPrestart,!!(r&&r.enabled));
    prestartNote.textContent=(r&&r.success)?'':((r&&r.error)||'Could not save this setting');
  }catch(e){console.error('[prestart] save failed:',e);await loadPrestart();}
};
btnRefreshSignins.onclick=async()=>{
  if(!ready)return;
  btnRefreshSignins.disabled=true;
  try{
    const r=await pywebview.api.refresh_browser_signins();
    showSigninsNote((r&&r.message)||'',!(r&&r.success));
  }catch(e){
    console.error('[signins] refresh failed:',e);
    showSigninsNote('Could not refresh the sign-ins',true);
  }finally{await loadSignins();}
};
// HOW MUCH MIST SPEAKS (Api.get_speech_level / set_speech_level): Quiet,
// Brief (default), Normal or Full. Full answers always stay on screen.
const selSpeech=document.getElementById('sel-speech'),speechNote=document.getElementById('speech-note');
function showSpeech(s,err){
  if(s&&s.level)selSpeech.value=String(s.level);
  if(s&&s.hint)document.getElementById('speech-hint').textContent=String(s.hint);
  speechNote.textContent=String(err||'');
  speechNote.className='card-note'+(err?' error':'');
}
async function loadSpeechLevel(){
  try{showSpeech(await pywebview.api.get_speech_level());}
  catch(e){console.error('[speech] could not load the setting:',e);showSpeech(null,'Could not load this setting');}
}
selSpeech.onchange=async()=>{
  if(!ready)return;
  try{
    const r=await pywebview.api.set_speech_level(selSpeech.value);
    showSpeech(r,(r&&!r.success)?(r.error||'Could not save this setting'):'');
  }catch(e){console.error('[speech] save failed:',e);await loadSpeechLevel();}
};

// VOICE PICKER (Api.get_voice_settings / set_voice_settings /
// reset_voice_settings / preview_voice): the edge-tts voice ("" = Default,
// from "Addresses you as"), rate and pitch sliders (saved on release), a
// Preview through the normal speech path and Reset. The voice is a searchable
// list (#voice-search + #voice-listbox): every language is loaded, English
// first. Python validates and clamps.
const voiceNote=document.getElementById('voice-note');
const voiceSearch=document.getElementById('voice-search'),voiceCombo=document.getElementById('voice-combo');
const voicePop=document.getElementById('voice-pop'),voiceList=document.getElementById('voice-listbox');
const voiceCount=document.getElementById('voice-count');
const rngVoiceRate=document.getElementById('rng-voice-rate'),rngVoicePitch=document.getElementById('rng-voice-pitch');
function voiceSigned(n,unit){n=Number(n)||0;return (n>=0?'+':'')+n+unit;}
function showVoiceValues(){
  document.getElementById('val-voice-rate').textContent=voiceSigned(rngVoiceRate.value,'%');
  document.getElementById('val-voice-pitch').textContent=voiceSigned(rngVoicePitch.value,'Hz');
}

// VOICE FILTER (pure; tests run this block in node, from here to END VOICE FILTER)
// voiceWords: the lower-case words of a text, names split at capitals
// ("AndrewMultilingual" = andrew, multilingual)
function voiceWords(text){
  return String(text||'').replace(/([a-z])([A-Z])/g,'$1 $2').toLowerCase()
    .split(/[^\\p{L}\\p{N}]+/u).filter(Boolean);
}
// voiceSearchWords: every word a voice is found by: name, gender, style tags,
// locale and the language names names(locale) returns
function voiceSearchWords(v,names){
  const extra=names?(names(String(v.locale||''))||[]):[];
  return voiceWords([v.name,v.gender,(v.tags||[]).join(' '),v.locale].concat(extra).join(' '));
}
// voiceWordHit: a typed word matches a voice word it starts ("brit" =
// british), or a 4+ letter voice word it starts with ("indian" = india);
// "male" never matches "female"
function voiceWordHit(q,words){
  return words.some(w=>w.startsWith(q)||(w.length>=4&&q.startsWith(w)));
}
// voiceIsEnglish: an en / en-XX locale
function voiceIsEnglish(v){return /^en(-|$)/i.test(String(v.locale||''));}
// filterVoices: the voices matching every typed word, English first, each
// group in the given order; an empty query keeps them all
function filterVoices(voices,query,names){
  const q=voiceWords(query);
  const hits=(voices||[]).filter(v=>{const w=voiceSearchWords(v,names);return q.every(x=>voiceWordHit(x,w));});
  return hits.filter(voiceIsEnglish).concat(hits.filter(v=>!voiceIsEnglish(v)));
}
// END VOICE FILTER

const VOICE_SHOW_MAX=80;
const VOICE_DEFAULT_LABEL='Default (follows "Addresses you as")';
let voiceAll=[],voiceCurrent='',voiceQuery='',voiceShown=[],voiceActive=-1;
const voiceLangCache={};
// voiceLangNames: the locale's language names (English, and the PC's own
// language when that differs) from Intl.DisplayNames; [] when unknown
function voiceLangNames(locale){
  if(voiceLangCache[locale])return voiceLangCache[locale];
  const out=[];
  const ui=(typeof navigator!=='undefined'&&navigator.language)||'en';
  for(const lang of (ui.toLowerCase().startsWith('en')?['en']:['en',ui])){
    for(const display of ['dialect','standard']){
      try{const n=new Intl.DisplayNames([lang],{type:'language',languageDisplay:display}).of(locale);if(n&&n!==locale&&!out.includes(n))out.push(n);}
      catch(e){}
    }
  }
  return voiceLangCache[locale]=out;
}
// voiceShortName: "en-US-AndrewMultilingualNeural" = "Andrew Multilingual"
function voiceShortName(v){
  const name=String(v.name||''),loc=String(v.locale||'');
  const s=(loc&&name.startsWith(loc+'-')?name.slice(loc.length+1):name).replace(/Neural$/,'');
  return s.replace(/([a-z])([A-Z])/g,'$1 $2')||name;
}
// voiceMeta: the list's second line: language, gender, style, availability
function voiceMeta(v){
  const tags=(v.tags||[]).map(String).join(', ');
  return [voiceLangNames(String(v.locale||''))[0]||v.locale,v.gender,tags,v.unavailable?'not available':'']
    .filter(Boolean).map(String).join(' \u00b7 ');
}
// voiceLabel: the closed box's text for one voice
function voiceLabel(v){
  return [voiceShortName(v),voiceLangNames(String(v.locale||''))[0]||v.locale,v.gender,v.unavailable?'not available':'']
    .filter(Boolean).map(String).join(' \u00b7 ');
}
// voiceLabelFor: the closed text for a saved name ("" = Default)
function voiceLabelFor(name){
  if(!name)return VOICE_DEFAULT_LABEL;
  const v=voiceAll.find(x=>String(x.name)===name);
  return v?voiceLabel(v):name;
}
// showVoiceLabel: the closed box shows the chosen voice
function showVoiceLabel(){voiceSearch.value=voiceLabelFor(voiceCurrent);voiceSearch.title=voiceSearch.value;}
// voiceListOpen: true while the list is shown
function voiceListOpen(){return voicePop.hidden===false;}
// setVoiceActive: highlight option i (aria-activedescendant), scrolled into view
function setVoiceActive(i){
  voiceActive=voiceShown.length?Math.max(0,Math.min(i,voiceShown.length-1)):-1;
  for(const li of voiceList.children)li.setAttribute('aria-selected',li.id==='voice-opt-'+voiceActive?'true':'false');
  voiceSearch.setAttribute('aria-activedescendant',voiceActive>=0?'voice-opt-'+voiceActive:'');
  const li=voiceList.children[voiceActive];
  if(li&&li.scrollIntoView)li.scrollIntoView({block:'nearest'});
}
// renderVoiceList: the options for the typed text (Default first when it
// matches), at most VOICE_SHOW_MAX, and the count line; text only
function renderVoiceList(){
  const hits=filterVoices(voiceAll,voiceQuery,voiceLangNames);
  const q=voiceWords(voiceQuery),dw=voiceWords(VOICE_DEFAULT_LABEL);
  const showDefault=q.every(x=>voiceWordHit(x,dw));
  voiceShown=(showDefault?[null]:[]).concat(hits.slice(0,VOICE_SHOW_MAX));
  voiceList.textContent='';
  voiceShown.forEach((v,i)=>{
    const li=document.createElement('li');
    li.id='voice-opt-'+i;li.className='combo-opt';li.setAttribute('role','option');
    const name=v?String(v.name||''):'';
    li.dataset.name=name;
    if(name===voiceCurrent)li.classList.add('current');
    if(v&&v.unavailable)li.classList.add('unavailable');
    const prev=voiceShown[i-1];
    if(v&&prev&&voiceIsEnglish(prev)&&!voiceIsEnglish(v))li.classList.add('sep');
    const top=document.createElement('span');top.className='opt-name';
    top.textContent=v?voiceShortName(v):VOICE_DEFAULT_LABEL;li.appendChild(top);
    if(v){const meta=document.createElement('span');meta.className='opt-meta';meta.textContent=voiceMeta(v);li.appendChild(meta);}
    li.addEventListener('click',()=>pickVoice(i));
    voiceList.appendChild(li);
  });
  voiceCount.textContent=!voiceShown.length?'No voices match.':!hits.length?'':
    hits.length>VOICE_SHOW_MAX?'Showing '+VOICE_SHOW_MAX+' of '+hits.length+' voices. Type to narrow.':
    !q.length?hits.length+' voices, English first.':hits.length===1?'1 voice matches.':hits.length+' voices match.';
  const cur=voiceShown.findIndex(v=>(v?String(v.name||''):'')===voiceCurrent);
  setVoiceActive(q.length||cur<0?0:cur);
}
// openVoiceList: show every voice (the box's text selected, so typing
// replaces it) with the chosen one highlighted
function openVoiceList(){
  if(voiceListOpen())return;
  voiceQuery='';
  voicePop.hidden=false;voiceCombo.classList.add('open');voiceSearch.setAttribute('aria-expanded','true');
  trackPopup(voicePop,{close:closeVoiceList,outside:closeVoiceList,inside:voiceCombo,isOpen:voiceListOpen});
  renderVoiceList();
  if(voiceSearch.select)voiceSearch.select();
  if(voicePop.scrollIntoView)voicePop.scrollIntoView({block:'nearest'});
}
// closeVoiceList: hide the list and show the chosen voice again
function closeVoiceList(){
  untrackPopup(voicePop);
  voicePop.hidden=true;voiceCombo.classList.remove('open');
  voiceSearch.setAttribute('aria-expanded','false');voiceSearch.setAttribute('aria-activedescendant','');
  voiceQuery='';voiceActive=-1;
  showVoiceLabel();
}
// pickVoice: choose option i; a different voice is saved and applied
function pickVoice(i){
  const v=voiceShown[i];
  if(v===undefined)return;
  const name=v?String(v.name||''):'';
  closeVoiceList();
  if(name===voiceCurrent)return;
  voiceCurrent=name;showVoiceLabel();
  saveVoice({voice:name,rate:null,pitch:null});
}
voicePop.hidden=true;
voicePop.addEventListener('mousedown',e=>e.preventDefault());   // focus stays in the box
voiceSearch.addEventListener('click',openVoiceList);
voiceSearch.addEventListener('blur',()=>{if(voiceListOpen())closeVoiceList();});
voiceSearch.addEventListener('input',()=>{
  if(!voiceListOpen())openVoiceList();
  voiceQuery=voiceSearch.value;
  renderVoiceList();
});
voiceSearch.addEventListener('keydown',e=>{
  const open=voiceListOpen();
  if(e.key==='ArrowDown'||e.key==='ArrowUp'){
    e.preventDefault();
    if(!open)openVoiceList();else setVoiceActive(voiceActive+(e.key==='ArrowDown'?1:-1));
  }else if(e.key==='Enter'){
    e.preventDefault();
    if(open&&voiceActive>=0)pickVoice(voiceActive);else if(!open)openVoiceList();
  }else if(e.key==='Escape'){
    // Escape closes the list (or drops typed text) before it may close Settings
    if(open||voiceSearch.value!==voiceLabelFor(voiceCurrent)){e.preventDefault();e.stopPropagation();closeVoiceList();}
  }else if(e.key==='Tab'&&open)closeVoiceList();
});
function showVoice(s,err){
  if(s&&Array.isArray(s.voices)){
    if(s.all_languages||!voiceAll.length)voiceAll=s.voices;
    voiceCurrent=String(s.voice||'');
    if(voiceListOpen())renderVoiceList();else showVoiceLabel();
    if(s.limits){rngVoiceRate.min=s.limits.rate[0];rngVoiceRate.max=s.limits.rate[1];rngVoicePitch.min=s.limits.pitch[0];rngVoicePitch.max=s.limits.pitch[1];}
    rngVoiceRate.value=String(s.rate||0);rngVoicePitch.value=String(s.pitch||0);
    showVoiceValues();
  }
  const offline=s&&s.source==='offline'?'Offline: showing a short built-in list.':'';
  voiceNote.textContent=String(err||offline);
  voiceNote.className='card-note'+(err?' error':'');
}
async function loadVoice(){
  try{showVoice(await pywebview.api.get_voice_settings(true));}
  catch(e){console.error('[voice] could not load the setting:',e);showVoice(null,'Could not load this setting');}
}
async function saveVoice(fields){
  if(!ready)return;
  try{
    const r=await pywebview.api.set_voice_settings(fields.voice,fields.rate,fields.pitch);
    if(r&&!r.success){showVoice(r,r.error||'Could not save this setting');return;}
    showVoice(r,'');
  }catch(e){console.error('[voice] save failed:',e);await loadVoice();}
}
rngVoiceRate.oninput=showVoiceValues;rngVoicePitch.oninput=showVoiceValues;
rngVoiceRate.onchange=()=>saveVoice({voice:null,rate:Number(rngVoiceRate.value),pitch:null});
rngVoicePitch.onchange=()=>saveVoice({voice:null,rate:null,pitch:Number(rngVoicePitch.value)});
document.getElementById('btn-voice-reset').onclick=async()=>{
  try{const r=await pywebview.api.reset_voice_settings();showVoice(r,(r&&!r.success)?(r.error||'Could not save this setting'):'');}
  catch(e){console.error('[voice] reset failed:',e);await loadVoice();}
};
document.getElementById('btn-voice-preview').onclick=async()=>{
  try{const r=await pywebview.api.preview_voice();voiceNote.textContent=(r&&!r.success)?String(r.error||'Could not preview'):'';voiceNote.className='card-note'+((r&&!r.success)?' error':'');}
  catch(e){console.error('[voice] preview failed:',e);}
};

// TALK SHORTCUT (Api.get/set_talk_shortcut, capture_talk_shortcut): the
// active combination, "Change" (the next combination pressed here; Esc
// cancels), "Reset to Alt+M" and "Off". Python validates and registers; the
// Talk button's tooltip names the active shortcut.
const talkLabel=document.getElementById('talk-shortcut-label'),talkNote=document.getElementById('talk-note');
const btnTalkChange=document.getElementById('btn-talk-change');
let talkCapturing=false;
function showTalkShortcut(s,err){
  if(s&&s.label!==undefined){
    talkLabel.textContent=String(s.label||'Off');
    const tip=s.shortcut==='off'?'Talk':'Talk ('+String(s.label)+')';
    btnPtt.title='Push to talk: say one command'+(s.shortcut==='off'?'':' ('+String(s.label)+')');
    btnPtt.setAttribute('aria-label',tip);
    if(s.default_label)document.getElementById('btn-talk-reset').textContent='Reset to '+String(s.default_label);
    document.getElementById('btn-talk-off').disabled=s.shortcut==='off';
  }
  const msg=String(err||(s&&s.error)||'');
  talkNote.textContent=msg;
  talkNote.className='card-note'+(msg?' error':'');
}
async function loadTalkShortcut(){
  if(typeof pywebview.api.get_talk_shortcut!=='function')return;
  try{showTalkShortcut(await pywebview.api.get_talk_shortcut());}
  catch(e){console.error('[talk] could not load the shortcut:',e);}
}
async function saveTalkShortcut(value){
  if(!ready)return;
  try{
    const r=await pywebview.api.set_talk_shortcut(value);
    showTalkShortcut(r,(r&&!r.success)?(r.error||'Could not save this setting'):'');
    return !!(r&&r.success);
  }catch(e){console.error('[talk] save failed:',e);await loadTalkShortcut();return false;}
}
function endTalkCapture(cancelled){
  if(!talkCapturing)return;
  talkCapturing=false;
  talkLabel.classList.remove('capturing');
  btnTalkChange.textContent='Change';
  if(cancelled&&ready)runStep('talk-capture',()=>pywebview.api.capture_talk_shortcut(false).then(loadTalkShortcut));
}
btnTalkChange.onclick=async()=>{
  if(!ready)return;
  if(talkCapturing){endTalkCapture(true);return;}
  try{await pywebview.api.capture_talk_shortcut(true);}catch(e){}
  talkCapturing=true;
  talkLabel.classList.add('capturing');
  talkLabel.textContent='Press keys...';
  btnTalkChange.textContent='Cancel';
  showTalkShortcut(null,'');
};
// A key while capturing: modifiers alone wait; Esc cancels; anything else is
// the combination (e.code names the key, so the keyboard layout and Shift
// never change which key it is).
const TALK_CODE_KEYS={Space:'space',Enter:'enter',Tab:'tab',Delete:'delete',Insert:'insert',
  Home:'home',End:'end',PageUp:'pageup',PageDown:'pagedown'};
function talkKeyName(code){
  if(/^Key[A-Z]$/.test(code))return code.slice(3).toLowerCase();
  if(/^Digit[0-9]$/.test(code))return code.slice(5);
  if(/^F([1-9]|1[0-9]|2[0-4])$/.test(code))return code.toLowerCase();
  return TALK_CODE_KEYS[code]||null;
}
async function captureTalkKey(e){
  e.preventDefault();
  if(e.stopPropagation)e.stopPropagation();
  if(e.repeat||['Control','Alt','Shift','Meta','AltGraph'].includes(e.key))return;
  if(e.key==='Escape'&&!(e.ctrlKey||e.altKey||e.shiftKey||e.metaKey)){endTalkCapture(true);return;}
  const key=talkKeyName(e.code||'');
  const combo=[e.ctrlKey&&'ctrl',e.altKey&&'alt',e.shiftKey&&'shift',e.metaKey&&'win',key||String(e.key||'').toLowerCase()]
    .filter(Boolean).join('+');
  endTalkCapture(false);
  const ok=await saveTalkShortcut(combo);
  if(!ok){
    const reason=talkNote.textContent;
    try{await pywebview.api.capture_talk_shortcut(false);}catch(err){}
    await loadTalkShortcut();
    showTalkShortcut(null,reason);
  }
}
document.getElementById('btn-talk-reset').onclick=()=>saveTalkShortcut('reset');
document.getElementById('btn-talk-off').onclick=()=>saveTalkShortcut('off');

async function saveAPIKey(){
  if(!ready)return;
  const key=document.getElementById('apiKeyInput').value.trim();
  const useBackend=document.getElementById('useBackend').checked;
  if(key){
    try{
      await pywebview.api.set_api_key(key);
      document.getElementById('apiKeyInput').value='';
      addMsg('API key configured','system');
    }catch(e){addMsg('Error: '+e,'error');}
  }
  // Dev runs only: a saved API key plus an unchecked box means direct
  // authenticated API mode. In a build the route stays what
  // MISTAI_USE_BACKEND chose; Save only sets the key.
  if(devMode && (key || useBackend)){
    try{
      const r=await pywebview.api.set_api_mode(useBackend);
      if(r&&r.success===false)addMsg(r.error||'Could not change the API route','error');
      else addMsg(useBackend?'Using MistAI backend':'Using direct API mode (agent-compatible endpoint required)','system');
    }catch(e){addMsg('Error: '+e,'error');}
  }
  closeAPIModal();
}

// ABOUT ME > "Add facts about me": a popup over Settings with one text box.
// Save sends the text to Python (Api.add_my_facts: one fact per line,
// trimmed, deduped, capped) and shows how many were saved; the text itself
// is never logged. Esc or Cancel closes without saving. Tab stays inside the
// popup, and focus goes back to the button that opened it.
const factsModal=document.getElementById('factsModal'),factsInput=document.getElementById('factsInput');
const factsPopupNote=document.getElementById('facts-popup-note'),btnAddFacts=document.getElementById('btn-add-facts');
const btnFactsSave=document.getElementById('btn-facts-save'),btnFactsCancel=document.getElementById('btn-facts-cancel');
let factsOpener=null,factsSaving=false;
function factsOpen(){return popupOpen(factsModal);}
function openFactsModal(){
  factsOpener=document.activeElement||btnAddFacts;
  factsInput.value='';
  factsPopupNote.textContent='';factsPopupNote.className='card-note';
  openPopup(factsModal,{close:closeFactsModal,first:factsInput,
    items:()=>[factsInput,btnFactsSave,btnFactsCancel].filter(el=>!el.disabled)});
}
function closeFactsModal(){
  if(!closePopup(factsModal))return;
  factsInput.value='';
  const back=factsOpener&&typeof factsOpener.focus==='function'?factsOpener:btnAddFacts;
  factsOpener=null;
  back.focus();
}
btnAddFacts.onclick=()=>{if(ready)openFactsModal();};
btnFactsCancel.onclick=closeFactsModal;
btnFactsSave.onclick=async()=>{
  if(!ready||factsSaving)return;
  factsSaving=true;btnFactsSave.disabled=true;
  try{
    const r=await pywebview.api.add_my_facts(factsInput.value);
    if(r&&r.success){
      const note=document.getElementById('facts-note');
      note.textContent=String(r.message||'Saved');note.className='card-note';
      closeFactsModal();
      updateStats();
    }else{
      factsPopupNote.textContent=String((r&&r.message)||'Could not save the facts');
      factsPopupNote.className='card-note error';
    }
  }catch(e){
    console.error('[facts] save failed:',(e&&e.name)||'error');
    factsPopupNote.textContent='Could not save the facts';
    factsPopupNote.className='card-note error';
  }finally{factsSaving=false;btnFactsSave.disabled=false;}
};

// LIST POPUP HELPERS (the Facts and Reminders popups). All text goes in
// through textContent; ids stay numbers in closures, never in markup.
// popupMessage: a popup's status line (the error look when error)
function popupMessage(el,text,error){el.textContent=text||'';el.className=error?'card-note error':'card-note';}
// setTileCount: a sidebar tile shows the count its popup's list just returned
function setTileCount(id,n){const el=document.getElementById(id);if(el&&typeof n==='number')el.textContent=String(n);}
// matchesWords: every typed word is in the text (case ignored)
function matchesWords(text,words){const t=String(text||'').toLowerCase();return words.every(w=>t.includes(w));}
// listButton: a small text button for a list row
function listButton(label,title,fn){
  const b=document.createElement('button');
  b.className='link-btn';b.type='button';b.textContent=label;
  if(title)b.title=title;
  b.onclick=fn;
  return b;
}
// emptyRow: the one-line hint a list shows when it has nothing to show
function emptyRow(list,text){const li=document.createElement('li');li.className='pop-empty';li.textContent=text;list.appendChild(li);}
// confirmInline: a row's buttons become "question Yes No" (No has focus)
function confirmInline(acts,question,onYes,onNo){
  acts.textContent='';
  const q=document.createElement('div');q.className='pop-confirm';q.textContent=question;
  const no=listButton('No','',onNo);
  acts.appendChild(q);acts.appendChild(listButton('Yes','',onYes));acts.appendChild(no);
  no.focus();
}
// editKeys: Enter saves (Shift+Enter in a text box is a new line), Escape
// discards the edit only (the popup stays open)
function editKeys(el,save,discard){
  el.addEventListener('keydown',e=>{
    if(e.key==='Escape'){e.stopPropagation();discard();}
    else if(e.key==='Enter'&&!e.shiftKey){e.preventDefault();save();}
  });
}
// enterKey: Enter in an add box runs fn (Escape still closes the popup)
function enterKey(el,fn){el.addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();fn();}});}
// listOpener: the element focus returns to when a list popup closes
function listOpener(fallback){const a=document.activeElement;return a&&typeof a.focus==='function'?a:fallback;}

// FACTS POPUP: the user's saved facts (Api.get_my_facts, the same list the
// sidebar tile counts), filtered by the search box; Edit in place
// (Api.edit_my_fact), Delete after Yes (Api.delete_my_fact), Add
// (Api.add_my_facts). Opened from the sidebar Facts tile and Settings >
// Memory > Manage (one implementation). Logs carry no fact text.
const factsListModal=document.getElementById('factsListModal'),factsListEl=document.getElementById('factslist-list');
const factsSearch=document.getElementById('factslist-search'),factsAddInput=document.getElementById('factslist-input');
const factsListNote=document.getElementById('factslist-note'),btnFactsListAdd=document.getElementById('btn-factslist-add');
const btnFactsListClose=document.getElementById('btn-factslist-close'),btnManageFacts=document.getElementById('btn-manage-facts');
const btnStatFacts=document.getElementById('btn-stat-facts'),btnImportFacts=document.getElementById('btn-import-facts');
let factsItems=[],factsListBack=null,factsBusy=false;
// applyFacts: keep the list Python returned, update the tile, draw it
function applyFacts(r){
  if(r&&Array.isArray(r.facts))factsItems=r.facts.map(f=>({id:Number(f.id),text:String(f.text||''),saved:String(f.saved||'')}));
  if(r)setTileCount('stat-facts',r.count);
  renderFacts();
}
// loadFacts: fetch the list again
async function loadFacts(){
  try{applyFacts(await pywebview.api.get_my_facts());}
  catch(e){console.error('[facts] list failed:',(e&&e.name)||'error');popupMessage(factsListNote,'Could not load the facts.',true);}
}
// renderFacts: the rows that match the search, or a short hint
function renderFacts(){
  const words=factsSearch.value.toLowerCase().split(/\\s+/).filter(Boolean);
  const shown=factsItems.filter(f=>matchesWords(f.text,words));
  factsListEl.textContent='';
  for(const f of shown)factsListEl.appendChild(factRow(f));
  if(!factsItems.length)emptyRow(factsListEl,"No facts yet. Add one below, or tell Mist 'remember that I park on level 3'.");
  else if(!shown.length)emptyRow(factsListEl,'No facts match the search.');
}
// factRow: one fact, its saved date, Edit and Delete
function factRow(f){
  const li=document.createElement('li');
  const box=document.createElement('div');box.className='pop-item';
  const acts=document.createElement('div');acts.className='pop-acts';
  const text=document.createElement('div');text.className='pop-text';text.textContent=f.text;
  box.appendChild(text);
  if(f.saved){const meta=document.createElement('div');meta.className='pop-meta';meta.textContent='Saved '+f.saved;box.appendChild(meta);}
  if(f.outside){const tag=document.createElement('div');tag.className='pop-meta pop-tag';tag.textContent='saved from outside text';tag.title='Saved while Mist was reading a web page or another app. Delete it if you did not mean to keep it.';box.appendChild(tag);}
  const plain=()=>{
    acts.textContent='';
    const edit=listButton('Edit','Edit this fact',()=>editFact(box,acts,f));
    const del=listButton('Delete','Delete this fact',()=>confirmInline(acts,'Delete this fact?',()=>deleteFact(f.id),()=>{plain();del.focus();}));
    acts.appendChild(edit);acts.appendChild(del);
  };
  plain();
  li.appendChild(box);li.appendChild(acts);
  return li;
}
// editFact: the row becomes a text box with Save and Discard
function editFact(box,acts,f){
  box.textContent='';acts.textContent='';
  const ta=document.createElement('textarea');
  ta.className='modal-input pop-edit';ta.rows=3;ta.maxLength=500;ta.value=f.text;
  ta.setAttribute('aria-label','Edit this fact');
  const discard=()=>{renderFacts();factsSearch.focus();};
  const save=()=>saveFactEdit(f.id,ta.value);
  editKeys(ta,save,discard);
  box.appendChild(ta);
  acts.appendChild(listButton('Save','Save the change',save));
  acts.appendChild(listButton('Discard','Keep the fact as it was',discard));
  ta.focus();
}
// saveFactEdit: Python checks it like a save; a refusal keeps the box open
async function saveFactEdit(id,text){
  if(!ready||factsBusy)return;
  factsBusy=true;
  try{
    const r=await pywebview.api.edit_my_fact(id,text);
    const ok=!!(r&&r.success);
    popupMessage(factsListNote,String((r&&r.message)||(ok?'Saved.':'Could not save the change.')),!ok);
    if(ok||(r&&Array.isArray(r.facts)&&!r.facts.some(x=>Number(x.id)===id))){applyFacts(r);factsSearch.focus();}
  }catch(e){
    console.error('[facts] edit failed:',(e&&e.name)||'error');
    popupMessage(factsListNote,'Could not save the change.',true);
  }finally{factsBusy=false;}
}
// deleteFact: after the inline Yes
async function deleteFact(id){
  if(!ready||factsBusy)return;
  factsBusy=true;
  try{
    const r=await pywebview.api.delete_my_fact(id);
    popupMessage(factsListNote,String((r&&r.message)||''),!(r&&r.success));
    applyFacts(r);
  }catch(e){
    console.error('[facts] delete failed:',(e&&e.name)||'error');
    popupMessage(factsListNote,'Could not delete the fact.',true);
  }finally{factsBusy=false;factsSearch.focus();}
}
// addFactFromList: the add box, through the same Api.add_my_facts as the Add facts popup
async function addFactFromList(){
  const text=factsAddInput.value.trim();
  if(!text||!ready||factsBusy)return;
  factsBusy=true;
  try{
    const r=await pywebview.api.add_my_facts(text);
    const ok=!!(r&&r.success);
    popupMessage(factsListNote,String((r&&r.message)||(ok?'Saved.':'Could not save the fact.')),!ok);
    if(ok){factsAddInput.value='';factsSearch.value='';await loadFacts();}
  }catch(e){
    console.error('[facts] add failed:',(e&&e.name)||'error');
    popupMessage(factsListNote,'Could not save the fact.',true);
  }finally{factsBusy=false;factsAddInput.focus();}
}
// importFactsFile: Import my facts (Api.import_my_facts, the my_facts.json
// file); a one-line result, or a short hint naming the file when it does not
// exist; the list and the tile refresh from Api.get_my_facts (loadFacts)
async function importFactsFile(){
  if(!ready||factsBusy)return;
  factsBusy=true;btnImportFacts.disabled=true;
  try{
    const r=await pywebview.api.import_my_facts();
    if(r&&r.missing){
      popupMessage(factsListNote,'No '+String(r.file||'my_facts.json')+' in your '+String(r.folder||'MistAI')+' folder yet (a JSON list of facts).',false);
    }else{
      const ok=!!(r&&r.success);
      popupMessage(factsListNote,String((r&&r.message)||(ok?'Imported.':'Could not import the facts.')),!ok);
      if(ok){factsSearch.value='';await loadFacts();}
    }
  }catch(e){
    console.error('[facts] import failed:',(e&&e.name)||'error');
    popupMessage(factsListNote,'Could not import the facts.',true);
  }finally{factsBusy=false;btnImportFacts.disabled=false;btnImportFacts.focus();}
}
// openFactsList: show the popup on top and load the list
async function openFactsList(){
  if(!ready||popupOpen(factsListModal))return;
  factsListBack=listOpener(btnStatFacts);
  factsSearch.value='';factsAddInput.value='';factsItems=[];
  factsListEl.textContent='';popupMessage(factsListNote,'',false);
  openPopup(factsListModal,{close:closeFactsList,first:factsSearch,items:()=>visibleControls(factsListModal)});
  await loadFacts();
}
// closeFactsList: hide it, drop the texts from the page, focus the opener
function closeFactsList(){
  if(!closePopup(factsListModal))return;
  factsItems=[];factsListEl.textContent='';factsAddInput.value='';factsSearch.value='';
  const back=factsListBack;factsListBack=null;
  if(back&&back.focus)back.focus();
  updateStats();
}
factsSearch.oninput=renderFacts;
enterKey(factsAddInput,addFactFromList);
btnFactsListAdd.onclick=addFactFromList;
btnImportFacts.onclick=importFactsFile;
btnFactsListClose.onclick=closeFactsList;
btnManageFacts.onclick=openFactsList;
btnStatFacts.onclick=openFactsList;

// REMINDERS POPUP: every pending reminder (Api.list_reminders, the same list
// the sidebar tile and Settings > Memory count), soonest first, then notes,
// each with how long until it is due; Add (Api.add_my_reminder: the
// remind_me time parser), Edit text and/or time (Api.edit_my_reminder; a
// blank time keeps it), Cancel after Yes (Api.cancel_reminder). The times
// refresh every 30 s while it is open. Logs carry no reminder text.
const remindersModal=document.getElementById('remindersModal'),remPopList=document.getElementById('reminderspop-list');
const remText=document.getElementById('reminderspop-text'),remWhen=document.getElementById('reminderspop-when');
const remPopNote=document.getElementById('reminderspop-note'),btnRemAdd=document.getElementById('btn-reminderspop-add');
const btnRemClose=document.getElementById('btn-reminderspop-close'),btnManageReminders=document.getElementById('btn-manage-reminders');
const btnStatReminders=document.getElementById('btn-stat-reminders');
let remItems=[],remLoadedAt=0,remTicker=null,remRows=[],remEditing=false,remBusy=false,remBack=null;
// untilText: "in 5 min", "in 2 h 10 min", "in 3 days 4 h"
function untilText(s){
  if(s<60)return 'in under a minute';
  const m=Math.round(s/60);
  if(m<60)return 'in '+m+' min';
  const h=Math.floor(m/60),mm=m%60;
  if(h<24)return 'in '+h+' h'+(mm?' '+mm+' min':'');
  const d=Math.floor(h/24),hh=h%24;
  return 'in '+d+(d===1?' day':' days')+(hh?' '+hh+' h':'');
}
// reminderMeta: [the time line, due?] for one reminder, counted from the load
function reminderMeta(it){
  if(it.state==='note'||typeof it.in_s!=='number')return [it.when?String(it.when):'Note, no time',false];
  const left=it.in_s-(Date.now()-remLoadedAt)/1000;
  const when=it.when?String(it.when):'';
  if(left<=0)return ['Due now'+(when?' \\u00b7 '+when:''),true];
  return [(when?when+' \\u00b7 ':'')+untilText(left),false];
}
// applyReminders: keep the list Python returned, update the tile, draw it
function applyReminders(r){
  if(r&&Array.isArray(r.reminders)){
    remItems=r.reminders.map(it=>({id:Number(it.id),text:String(it.text||''),when:String(it.when||''),
      state:String(it.state||''),in_s:typeof it.in_s==='number'?it.in_s:null}));
    remLoadedAt=Date.now();
  }
  if(r)setTileCount('stat-reminders',r.count);
  renderReminders();
}
// loadRemindersPopup: fetch the list again
async function loadRemindersPopup(){
  try{applyReminders(await pywebview.api.list_reminders());}
  catch(e){console.error('[reminders] list failed:',(e&&e.name)||'error');popupMessage(remPopNote,'Could not load the reminders.',true);}
}
// renderReminders: one row per reminder, or a short hint
function renderReminders(){
  remEditing=false;remRows=[];
  remPopList.textContent='';
  for(const it of remItems)remPopList.appendChild(reminderRow(it));
  if(!remItems.length)emptyRow(remPopList,"No reminders. Add one below, or tell Mist 'remind me in 10 minutes to stretch'.");
}
// reminderRow: the text, when it is due, Edit and Cancel
function reminderRow(it){
  const li=document.createElement('li');
  const box=document.createElement('div');box.className='pop-item';
  const acts=document.createElement('div');acts.className='pop-acts';
  const text=document.createElement('div');text.className='pop-text';text.textContent=it.text;
  const meta=document.createElement('div');
  const [line,due]=reminderMeta(it);
  meta.className=due?'pop-meta due':'pop-meta';meta.textContent=line;
  box.appendChild(text);box.appendChild(meta);
  remRows.push({it:it,meta:meta});
  const plain=()=>{
    remEditing=false;acts.textContent='';
    const edit=listButton('Edit','Change the text or the time',()=>editReminder(box,acts,it));
    const cancel=listButton('Cancel','Cancel this reminder',()=>{remEditing=true;confirmInline(acts,'Cancel this reminder?',()=>cancelReminderFromList(it.id),()=>{plain();cancel.focus();});});
    acts.appendChild(edit);acts.appendChild(cancel);
  };
  plain();
  li.appendChild(box);li.appendChild(acts);
  return li;
}
// editReminder: the row becomes a text box and a time box (blank = keep)
function editReminder(box,acts,it){
  remEditing=true;
  box.textContent='';acts.textContent='';
  const t=document.createElement('input');
  t.className='modal-input';t.maxLength=500;t.value=it.text;t.setAttribute('aria-label','Reminder text');
  const w=document.createElement('input');
  w.className='modal-input';w.maxLength=80;w.value='';w.setAttribute('aria-label','New time');
  w.placeholder=it.state==='note'?'Add a time, or leave blank':'New time, or blank to keep '+(it.when||'it');
  const discard=()=>{renderReminders();remText.focus();};
  const save=()=>saveReminderEdit(it.id,t.value,w.value);
  editKeys(t,save,discard);editKeys(w,save,discard);
  box.appendChild(t);box.appendChild(w);
  acts.appendChild(listButton('Save','Save the change',save));
  acts.appendChild(listButton('Discard','Keep the reminder as it was',discard));
  t.focus();
}
// saveReminderEdit: Python re-parses the time; a refusal keeps the boxes
async function saveReminderEdit(id,text,when){
  if(!ready||remBusy)return;
  remBusy=true;
  try{
    const r=await pywebview.api.edit_my_reminder(id,text,when);
    const ok=!!(r&&r.success);
    popupMessage(remPopNote,String((r&&r.message)||(ok?'Saved.':'Could not save the change.')),!ok);
    if(ok||(r&&Array.isArray(r.reminders)&&!r.reminders.some(x=>Number(x.id)===id))){applyReminders(r);remText.focus();}
  }catch(e){
    console.error('[reminders] edit failed:',(e&&e.name)||'error');
    popupMessage(remPopNote,'Could not save the change.',true);
  }finally{remBusy=false;}
}
// cancelReminderFromList: after the inline Yes
async function cancelReminderFromList(id){
  if(!ready||remBusy)return;
  remBusy=true;
  try{
    const r=await pywebview.api.cancel_reminder(id);
    popupMessage(remPopNote,r&&r.success?'Cancelled.':'That reminder is no longer saved.',!(r&&r.success));
    applyReminders(r);
  }catch(e){
    console.error('[reminders] cancel failed:',(e&&e.name)||'error');
    popupMessage(remPopNote,'Could not cancel the reminder.',true);
  }finally{remBusy=false;remText.focus();}
}
// addReminderFromList: the add row (a blank time saves a note)
async function addReminderFromList(){
  if(!ready||remBusy||!remText.value.trim())return;
  remBusy=true;
  try{
    const r=await pywebview.api.add_my_reminder(remText.value,remWhen.value);
    const ok=!!(r&&r.success);
    popupMessage(remPopNote,String((r&&r.message)||(ok?'Saved.':'Could not save the reminder.')),!ok);
    if(ok){remText.value='';remWhen.value='';}
    if(r)applyReminders(r);
  }catch(e){
    console.error('[reminders] add failed:',(e&&e.name)||'error');
    popupMessage(remPopNote,'Could not save the reminder.',true);
  }finally{remBusy=false;(remText.value?remWhen:remText).focus();}
}
// tickReminders: refresh the "in N min" lines; reload once one falls due
// (it may have fired), unless a row is being edited or confirmed
function tickReminders(){
  if(!popupOpen(remindersModal))return;
  let due=false;
  for(const row of remRows){
    const [line,isDue]=reminderMeta(row.it);
    row.meta.textContent=line;row.meta.className=isDue?'pop-meta due':'pop-meta';
    if(isDue)due=true;
  }
  if(due&&!remEditing&&!remBusy)loadRemindersPopup();
}
// openRemindersPopup: show the popup on top, load the list, start the clock
async function openRemindersPopup(){
  if(!ready||popupOpen(remindersModal))return;
  remBack=listOpener(btnStatReminders);
  remText.value='';remWhen.value='';remItems=[];remRows=[];
  remPopList.textContent='';popupMessage(remPopNote,'',false);
  openPopup(remindersModal,{close:closeRemindersPopup,first:remText,items:()=>visibleControls(remindersModal)});
  if(remTicker)clearInterval(remTicker);
  remTicker=setInterval(tickReminders,30000);
  await loadRemindersPopup();
}
// closeRemindersPopup: hide it, stop the clock, drop the texts, focus the opener
function closeRemindersPopup(){
  if(!closePopup(remindersModal))return;
  if(remTicker){clearInterval(remTicker);remTicker=null;}
  remItems=[];remRows=[];remPopList.textContent='';remText.value='';remWhen.value='';
  const back=remBack;remBack=null;
  if(back&&back.focus)back.focus();
  updateStats();
  if(popupOpen(apiModal))loadReminders();     // the Settings list shows the same list
}
enterKey(remText,addReminderFromList);
enterKey(remWhen,addReminderFromList);
btnRemAdd.onclick=addReminderFromList;
btnRemClose.onclick=closeRemindersPopup;
btnManageReminders.onclick=openRemindersPopup;
btnStatReminders.onclick=openRemindersPopup;

// PRIVACY & DATA > NEVER-READ APPS (config NEVER-READ APPS): a popup over
// Settings. It edits a draft of the list (Remove per entry, a name box); Save sends the whole draft to
// Api.set_never_read_apps, which validates it (process names, 30 at most)
// and saves it; a refusal keeps the popup open with the reason. Esc or Cancel
// closes without saving; Tab stays inside; focus returns to "Edit list".
const neverReadModal=document.getElementById('neverReadModal'),neverReadList=document.getElementById('neverread-list');
const neverReadInput=document.getElementById('neverread-input');
const neverReadNote=document.getElementById('neverread-note'),neverReadPopupNote=document.getElementById('neverread-popup-note');
const btnNeverReadEdit=document.getElementById('btn-neverread-edit'),btnNeverReadAdd=document.getElementById('btn-neverread-add');
const btnNeverReadSave=document.getElementById('btn-neverread-save'),btnNeverReadCancel=document.getElementById('btn-neverread-cancel');
let neverReadDraft=[],neverReadMax=30,neverReadSaving=false;
function neverReadOpen(){return popupOpen(neverReadModal);}
function neverReadKey(name){return String(name||'').toLowerCase().replace(/\\.exe$/,'').replace(/[^a-z0-9+]/g,'');}
function neverReadHas(name){const k=neverReadKey(name);return neverReadDraft.some(a=>neverReadKey(a)===k);}
function showNeverReadCount(apps){
  const n=Array.isArray(apps)?apps.length:0;
  neverReadNote.textContent=n?(n+(n===1?' app is':' apps are')+' on the list.'):'The list is empty.';
  neverReadNote.className='card-note';
}
async function loadNeverRead(){
  try{const r=await pywebview.api.get_never_read_apps();showNeverReadCount(r&&r.apps);}
  catch(e){console.error('[neverread] could not load:',(e&&e.name)||'error');}
  try{const r=await pywebview.api.get_never_read_sites();showNeverReadSitesCount(r&&r.sites);}
  catch(e){console.error('[neverreadsites] could not load:',(e&&e.name)||'error');}
}
function renderNeverRead(){
  neverReadList.textContent='';
  for(const name of neverReadDraft){
    const li=document.createElement('li');
    const label=document.createElement('span');label.textContent=String(name);
    const del=document.createElement('button');
    del.className='link-btn';del.textContent='Remove';del.title='Take this app off the list';
    del.onclick=()=>{neverReadDraft=neverReadDraft.filter(a=>a!==name);renderNeverRead();};
    li.appendChild(label);li.appendChild(del);neverReadList.appendChild(li);
  }
  if(!neverReadDraft.length){const li=document.createElement('li');li.textContent='No apps yet.';neverReadList.appendChild(li);}
}
function neverReadMessage(text,error){neverReadPopupNote.textContent=text||'';neverReadPopupNote.className=error?'card-note error':'card-note';}
async function openNeverRead(){
  if(!ready)return;
  let r=null;
  try{r=await pywebview.api.get_never_read_apps();}
  catch(e){console.error('[neverread] could not load:',(e&&e.name)||'error');}
  neverReadDraft=(r&&Array.isArray(r.apps))?r.apps.map(String):[];
  neverReadMax=(r&&Number(r.max))||30;
  neverReadInput.value='';neverReadMessage('',false);
  renderNeverRead();
  openPopup(neverReadModal,{close:closeNeverRead,first:neverReadInput,items:()=>visibleControls(neverReadModal)});
}
function closeNeverRead(){
  if(!closePopup(neverReadModal))return;
  neverReadDraft=[];neverReadInput.value='';
  btnNeverReadEdit.focus();
}
function addNeverReadName(){
  const name=neverReadInput.value.trim();
  if(!name)return;
  if(neverReadHas(name)){neverReadMessage('That app is already on the list.',false);}
  else if(neverReadDraft.length>=neverReadMax){neverReadMessage('Up to '+neverReadMax+' apps can be on the list.',true);return;}
  else{neverReadDraft.push(name);neverReadMessage('',false);}
  neverReadInput.value='';renderNeverRead();neverReadInput.focus();
}
neverReadModal.addEventListener('keydown',e=>{
  if(e.key==='Enter'&&e.target===neverReadInput){e.preventDefault();addNeverReadName();}
});
btnNeverReadEdit.onclick=openNeverRead;
btnNeverReadAdd.onclick=addNeverReadName;
btnNeverReadCancel.onclick=closeNeverRead;
btnNeverReadSave.onclick=async()=>{
  if(!ready||neverReadSaving)return;
  neverReadSaving=true;btnNeverReadSave.disabled=true;
  try{
    const r=await pywebview.api.set_never_read_apps(neverReadDraft);
    if(r&&r.success){showNeverReadCount(r.apps);closeNeverRead();}
    else neverReadMessage(String((r&&r.error)||'Could not save the list.'),true);
  }catch(e){
    console.error('[neverread] save failed:',(e&&e.name)||'error');
    neverReadMessage('Could not save the list.',true);
  }finally{neverReadSaving=false;btnNeverReadSave.disabled=false;}
};
// NEVER-READ WEBSITES POPUP: the same shape as the apps popup. Add turns a
// typed domain or a pasted link into its host (Api.normalize_never_read_site,
// nothing saved); Save sends the whole draft to Api.set_never_read_sites
// (validated, 30 at most); a refusal keeps the popup open with the reason.
const neverReadSitesModal=document.getElementById('neverReadSitesModal'),neverReadSitesList=document.getElementById('neverreadsites-list');
const neverReadSitesInput=document.getElementById('neverreadsites-input'),neverReadSitesNote=document.getElementById('neverreadsites-note');
const neverReadSitesPopupNote=document.getElementById('neverreadsites-popup-note');
const btnNeverReadSitesEdit=document.getElementById('btn-neverreadsites-edit'),btnNeverReadSitesAdd=document.getElementById('btn-neverreadsites-add');
const btnNeverReadSitesSave=document.getElementById('btn-neverreadsites-save'),btnNeverReadSitesCancel=document.getElementById('btn-neverreadsites-cancel');
let neverReadSitesDraft=[],neverReadSitesMax=30,neverReadSitesSaving=false;
function neverReadSitesOpen(){return popupOpen(neverReadSitesModal);}
function showNeverReadSitesCount(sites){
  const n=Array.isArray(sites)?sites.length:0;
  neverReadSitesNote.textContent=n?(n+(n===1?' site is':' sites are')+' on the list.'):'The list is empty.';
  neverReadSitesNote.className='card-note';
}
function neverReadSitesMessage(text,error){neverReadSitesPopupNote.textContent=text||'';neverReadSitesPopupNote.className=error?'card-note error':'card-note';}
function renderNeverReadSites(){
  neverReadSitesList.textContent='';
  for(const host of neverReadSitesDraft){
    const li=document.createElement('li');
    const label=document.createElement('span');label.textContent=String(host);
    const del=document.createElement('button');
    del.className='link-btn';del.textContent='Remove';del.title='Take this website off the list';
    del.onclick=()=>{neverReadSitesDraft=neverReadSitesDraft.filter(h=>h!==host);renderNeverReadSites();};
    li.appendChild(label);li.appendChild(del);neverReadSitesList.appendChild(li);
  }
  if(!neverReadSitesDraft.length){const li=document.createElement('li');li.textContent='No websites yet.';neverReadSitesList.appendChild(li);}
}
async function openNeverReadSites(){
  if(!ready)return;
  let r=null;
  try{r=await pywebview.api.get_never_read_sites();}
  catch(e){console.error('[neverreadsites] could not load:',(e&&e.name)||'error');}
  neverReadSitesDraft=(r&&Array.isArray(r.sites))?r.sites.map(String):[];
  neverReadSitesMax=(r&&Number(r.max))||30;
  neverReadSitesInput.value='';neverReadSitesMessage('',false);
  renderNeverReadSites();
  openPopup(neverReadSitesModal,{close:closeNeverReadSites,first:neverReadSitesInput,items:()=>visibleControls(neverReadSitesModal)});
}
function closeNeverReadSites(){
  if(!closePopup(neverReadSitesModal))return;
  neverReadSitesDraft=[];neverReadSitesInput.value='';
  btnNeverReadSitesEdit.focus();
}
async function addNeverReadSite(){
  const text=neverReadSitesInput.value.trim();
  if(!text)return;
  let r=null;
  try{r=await pywebview.api.normalize_never_read_site(text);}
  catch(e){console.error('[neverreadsites] could not check:',(e&&e.name)||'error');}
  const host=r&&r.site?String(r.site):'';
  if(!host){neverReadSitesMessage(String((r&&r.error)||'Use a website address, like example.com.'),true);return;}
  if(neverReadSitesDraft.includes(host)){neverReadSitesMessage('That website is already on the list.',false);}
  else if(neverReadSitesDraft.length>=neverReadSitesMax){neverReadSitesMessage('Up to '+neverReadSitesMax+' websites can be on the list.',true);return;}
  else{neverReadSitesDraft.push(host);neverReadSitesMessage('',false);}
  neverReadSitesInput.value='';renderNeverReadSites();neverReadSitesInput.focus();
}
neverReadSitesModal.addEventListener('keydown',e=>{
  if(e.key==='Enter'&&e.target===neverReadSitesInput){e.preventDefault();addNeverReadSite();}
});
btnNeverReadSitesEdit.onclick=openNeverReadSites;
btnNeverReadSitesAdd.onclick=addNeverReadSite;
btnNeverReadSitesCancel.onclick=closeNeverReadSites;
btnNeverReadSitesSave.onclick=async()=>{
  if(!ready||neverReadSitesSaving)return;
  neverReadSitesSaving=true;btnNeverReadSitesSave.disabled=true;
  try{
    const r=await pywebview.api.set_never_read_sites(neverReadSitesDraft);
    if(r&&r.success){showNeverReadSitesCount(r.sites);closeNeverReadSites();}
    else neverReadSitesMessage(String((r&&r.error)||'Could not save the list.'),true);
  }catch(e){
    console.error('[neverreadsites] save failed:',(e&&e.name)||'error');
    neverReadSitesMessage('Could not save the list.',true);
  }finally{neverReadSitesSaving=false;btnNeverReadSitesSave.disabled=false;}
};

btnSend.onclick=send;
inp.onkeypress=e=>{if(e.key==='Enter'&&!busy)send()};

function fillAndSend(el){
  inp.value=el.textContent;send();
}

function clearChat(){
  turn=null;
  chat.innerHTML='';
  const e=document.createElement('div');
  e.className='empty';e.id='empty';
  e.innerHTML='<p>Conversation cleared.</p>';
  chat.appendChild(e);
}

async function send() {
  if (!ready || !window.pywebview) return;

  const msg = inp.value.trim();
  if (!msg || busy) return;
  kickFastSync(FAST_SYNC_HOLD_MS);

  if (typeof pywebview.api.ask_mistai !== 'function') {
    addMsg('System not fully ready yet — try again in a second.', 'error');
    return;
  }

  if (inp.dataset.answering === "true") {
    // A confirmation's typed answer carries its prompt's id; ask_user's none.
    const nonce = confirmPrompt ? confirmPrompt.nonce : null;
    if (confirmPrompt) { confirmPrompt.row.remove(); confirmPrompt = null; }
    inp.dataset.answering = "false";
    inp.placeholder = "Tell MistAI what to do...";
    addMsg(msg, 'user');
    inp.value = '';

    // Hand the answer to the (still running) agent. Do NOT go idle after:
    // the original send()'s promise is still pending and its finally()
    // will clear busy when the task really ends.
    setBusy(true);
    try {
      if (nonce === null) await pywebview.api.submit_answer(msg);
      else await pywebview.api.submit_answer(msg, null, nonce);
    } catch(e) {
      addMsg('Error: ' + e, 'error');
    }
    return;
  }

  inp.value = '';
  setBusy(true);
  sendInFlight = true;
  addMsg(msg, 'user');

  try {
    // No client-side timeout: the backend now waits for the agent to REALLY
    // finish (or reports still_running / busy honestly). A UI timer that
    // gave up after 130s used to unlock the input while the loop was still
    // driving the mouse -- which is how two agents ended up running at once.
    // model + gender are resolved on the Python side (Api.current_model()
    // and the saved profile) -- the UI passes null.
    const res = await pywebview.api.ask_mistai(msg, null, null);
    showResult(res);
  } catch(e) {
    showResult({success: false, error: String(e)});
  } finally {
    sendInFlight = false;
    // Only go idle if the backend agrees nothing is running.
    syncBusy();
    inp.focus();
  }
}

// The end of a turn in the chat, typed (send) or voice (handleVoiceReply):
// the task's block gets its "N steps" chip and its answer (ONE BLOCK PER TASK).
function showResult(res) {
  const t = (turn && !turn.done) ? turn : null;
  const speech = res.command ? String(res.command.speech || '') : '';
  if (res.success) {
    if (speech.trim() || res.recap || res.steps || t)
      finishTurn(t || newTurn(), {steps: res.steps, answer: speech,
                                  recap: res.recap ? String(res.recap) : ''});
    updateStats();
  } else if (res.error === 'busy') {
    addMsg(speech ? speech : 'Mist is still working on a previous task.', 'system');
    return;                       // the running task keeps its own block
  } else if (res.error === 'still_running') {
    // Its block keeps its live line and is closed when the task ends (syncBusy).
    if (t) t.background = true;
    addMsg('Still working on this in the background — the status will update when it finishes.', 'system');
    return;
  } else if (speech.trim()) {
    // What Mist said (e.g. "I couldn't read the answer.", or an API error,
    // whose speech is the error text): shown once, in the task's block.
    finishTurn(t || newTurn(), {steps: res.steps, answer: speech, failed: true});
  } else if (t) {
    finishTurn(t, {steps: res.steps, answer: 'Error: ' + (res.error || 'Unknown'), failed: true});
  } else {
    addMsg('Error: ' + (res.error || 'Unknown'), 'error');
  }
  turn = null;
}

function setBusy(b){
  busy=b;
  btnSend.disabled=inp.disabled=b;
  restoreStatus();
  setOrb();
}

// Reconcile the UI with the runtime's actual agent state. Voice-initiated
// tasks have no promise in flight, so this is the only way the UI learns
// about them; for UI-initiated tasks it also confirms a Stop has completed.
// The 1.5 s check above is the idle baseline. While something is happening
// (a task, Mist's voice, a push-to-talk turn, or FAST_SYNC_HOLD_MS after a
// send / a listen ending, which is when a chat reply starts speaking) this
// faster check runs too, so the speaking look starts with the speech; it
// stops by itself when all of that is over (no loop runs when idle).
const FAST_SYNC_MS=250,FAST_SYNC_HOLD_MS=20000;
let fastSyncTimer=null,fastUntil=0;
function wantFastSync(){return busy||speaking||pttState!=='idle'||Date.now()<fastUntil;}
function kickFastSync(holdMs){
  if(holdMs)fastUntil=Math.max(fastUntil,Date.now()+holdMs);
  if(fastSyncTimer===null)fastSyncTimer=setTimeout(fastSyncTick,0);
}
async function fastSyncTick(){
  fastSyncTimer=null;
  await syncBusy();
  if(wantFastSync()&&fastSyncTimer===null)fastSyncTimer=setTimeout(fastSyncTick,FAST_SYNC_MS);
}
async function syncBusy(){
  if(!ready)return;
  try{
    const s=await pywebview.api.is_agent_busy();
    speaking=!!s.speaking;
    if(typeof s.listening==='boolean'&&s.listening!==wakeOn)setListening(s.listening);
    if(typeof s.hey_mist==='boolean'&&s.hey_mist!==heyMist)showHeyMist(s.hey_mist);
    setOrb();
    if(s.busy||s.speaking)kickFastSync(0);
    if(s.busy){
      if(!busy && inp.dataset.answering!=="true") setBusy(true);
    }else{
      stopping=false;
      if(turn&&turn.background&&!turn.done){finishTurn(turn,{steps:stepCount(turn)});turn=null;}
      if(busy && !sendInFlight) setBusy(false);
      if(inp.dataset.answering==="true"){inp.dataset.answering="false";inp.placeholder="Tell MistAI what to do...";}
    }
  }catch(e){}
}

function addMsg(text,type){
  const e=document.getElementById('empty');
  if(e)e.remove();
  const d=document.createElement('div');
  d.className='msg '+type;d.textContent=text;
  chat.appendChild(d);chat.scrollTop=chat.scrollHeight;
  return d;
}

// ONE BLOCK PER TASK. A task's steps, live status and answer are one Mist
// message (.msg.assistant.turn). While it runs: a status line with the step's
// friendly label (handleAgentStep's fifth argument, from Python's
// chat_step_label: the orb's step names; never the parameter or speech) and
// its number. When it ends (showResult): a "N steps" chip that opens the
// step list, and the answer. A question shows on its own, in its question
// bubble (showConfirmPrompt / showAskUserPrompt); the block then moves below
// it, so the live line stays last. All text is textContent.
let turn=null;
function newTurn(){
  const e=document.getElementById('empty');if(e)e.remove();
  const block=document.createElement('div');
  block.className='msg assistant turn';
  chat.appendChild(block);
  turn={block,status:null,statusText:null,steps:[],done:false,background:false,recap:''};
  return turn;
}
function turnLast(t){
  const kids=chat.children;
  if(kids[kids.length-1]!==t.block){t.block.remove();chat.appendChild(t.block);}
}
function stepCount(t){
  let n=0;for(const s of t.steps)n+=s.count;return n;
}
function handleAgentStep(n,action,param,speech,label){
  if(String(action||'')==='done')return;            // the answer ends the turn
  const t=(turn&&!turn.done)?turn:newTurn();
  const text=String(label||'').trim()||'Working';
  const last=t.steps[t.steps.length-1];
  if(last&&last.label===text)last.count++;else t.steps.push({label:text,count:1});
  if(!t.status){
    t.status=document.createElement('div');t.status.className='turn-status';
    t.status.setAttribute('aria-live','off');
    const spin=document.createElement('span');spin.className='turn-spin';spin.setAttribute('aria-hidden','true');
    t.statusText=document.createElement('span');t.statusText.className='turn-status-text';
    t.status.appendChild(spin);t.status.appendChild(t.statusText);
    t.block.appendChild(t.status);
  }
  const k=Math.max(0,Number.parseInt(n,10)||0);
  t.statusText.textContent=text+(k?' \u00b7 step '+k:'');
  turnLast(t);
  chat.scrollTop=chat.scrollHeight;
}
function finishTurn(t,res){
  t.done=true;
  if(t.status){t.status.remove();t.status=null;}
  const n=Math.max(0,Number(res.steps)||0);
  if(n>0){
    const chip=document.createElement('button');
    chip.className='turn-chip';chip.type='button';
    chip.textContent=n+' step'+(n!==1?'s':'');
    chip.setAttribute('aria-expanded','false');
    const list=document.createElement('ol');list.className='turn-steps';list.hidden=true;
    for(const s of t.steps){
      const li=document.createElement('li');
      li.textContent=s.label+(s.count>1?' \u00d7'+s.count:'');
      list.appendChild(li);
    }
    if(!t.steps.length){const li=document.createElement('li');li.textContent='No step details.';list.appendChild(li);}
    chip.onclick=()=>{
      list.hidden=!list.hidden;
      chip.classList.toggle('open',!list.hidden);
      chip.setAttribute('aria-expanded',list.hidden?'false':'true');
    };
    t.block.appendChild(chip);t.block.appendChild(list);
  }
  if(String(res.answer||'').trim()){
    const a=document.createElement('div');
    a.className='turn-answer'+(res.failed?' failed':'');a.textContent=String(res.answer);
    t.block.appendChild(a);
  }
  const recap=res.recap||t.recap;
  if(recap){
    const r=document.createElement('div');r.className='turn-recap';r.textContent=String(recap);
    t.block.appendChild(r);
  }
  turnLast(t);
  chat.scrollTop=chat.scrollHeight;
}

// A voice turn (push-to-talk), sent by Api._voice_ask. The
// bubble shows exactly what Mist HEARD (textContent; the mic is CSS); the
// task's steps then open its own block.
function handleVoiceTurn(text){
  addMsg(String(text||''),'user').classList.add('voice');
}
function handleVoiceReply(success,speech,steps,error){
  showResult({success:!!success,command:{speech:String(speech||'')},
              steps:Number(steps)||0,error:String(error||'')});
}
// Welcome home from the wake loop or a double clap (Mist's line and the
// recap, one block), or the recap alone during a push-to-talk turn: kept for
// that turn's block, under its reply (handleVoiceReply follows).
function handleGreeting(speech,recap){
  if(speech){
    finishTurn(newTurn(),{answer:String(speech),recap:recap?String(recap):''});
    turn=null;
  }else if(recap){
    const t=(turn&&!turn.done)?turn:newTurn();
    t.recap=String(recap);
  }
}
function handleVoiceResult(text){
  inp.value=String(text||'');
  send();
}
function handleVoiceError(message){addMsg('Voice: '+String(message||'Could not listen'),'error');}
function handleVoiceEnd(){}
function handleTtsError(message){addMsg('Speech: '+String(message||'Voice output unavailable'),'error');}
function handleSystemNote(text){if(text)addMsg(String(text),'system');}
// A notice Mist shows on its own (Api.notify_user: the daily briefing): a
// chat card with its lines as text and a close button.
function handleNotice(kind,text){
  if(!text)return;
  const d=addMsg(String(text),'notice');
  d.dataset.kind=String(kind||'');
  const x=document.createElement('button');
  x.className='notice-x';x.textContent='×';x.title='Close';x.setAttribute('aria-label','Close this notice');
  x.onclick=()=>d.remove();
  d.appendChild(x);
}

async function checkStatus(){
  if(!ready)return;
  try{
    const r=await pywebview.api.check_api_status();
    document.getElementById('online-text').textContent=r.online?'Online':'Offline';
    document.getElementById('online-dot').style.background=r.online?'var(--green)':'var(--red)';
    document.getElementById('online-dot').style.boxShadow=r.online?'0 0 6px var(--green)':'0 0 6px var(--red)';
  }catch(e){
    console.error('[status] check failed:',e);
    document.getElementById('online-text').textContent='Unknown';
    document.getElementById('online-dot').style.background='var(--amber)';
  }
}

async function updateStats(){
  if(!ready)return;
  try{
    const s=await pywebview.api.get_memory_stats();
    document.getElementById('stat-msgs').textContent=s.conversation_length;
    document.getElementById('stat-actions').textContent=s.actions_performed;
    document.getElementById('stat-facts').textContent=s.facts_remembered;
    document.getElementById('stat-reminders').textContent=s.pending_reminders;
  }catch(e){console.error('[stats] update failed:',e);}
}

const btnStop = document.getElementById('btn-stop');
btnStop.onclick = async () => {
  const r = await pywebview.api.stop_current_task();
  if (r && r.was_running) {
    // The loop halts at its next step boundary; it may be mid LLM call.
    // Stay busy (showing "Stopping...") until is_agent_busy() confirms.
    stopping = true;
    setBusy(true);
    addMsg('Stopping after the current step...', 'system');
  } else if (r && (r.job_cancelled || r.watch_cancelled)) {
    if (r.job_cancelled) addMsg('Cancelling the background job...', 'system');
    if (r.watch_cancelled) addMsg('Stopped watching.', 'system');
    setBusy(false);
  } else {
    addMsg('Nothing running.', 'system');
    setBusy(false);
  }
};

</script>
</body>
</html>"""


# The orb's look, shared by the main window (HTML) and the floating orb window
# (ORB_HTML, core/floating_orb.py): a flat frosted-glass disc (config.ORB_TINT)
# whose layers are sized from --s, the orb's side (each page sets it), so one
# block serves the 150 px main orb and the 100vmin floating one. Ten looks, one
# per data-state (core/floating_orb.py orb_state): idle breathes; listening,
# two outward rings; thinking, a rotating half arc; planning, three nodes
# lighting in turn; executing, a slow quarter arc (small, docked); reading, a
# scan line inside the disc; waiting, amber, a slow pause ring and a pause
# glyph; speaking, two ripples and three moving bars; completed, green, a check
# and one ring burst; error, soft red, an exclamation mark and one short shake.
# Shape tells them apart, not colour alone. Every layer stays inside the disc:
# nothing is drawn outside the orb's circle (no outer rings, glows or shadows).
# While listening or speaking the inner core (.heart) follows the audio level:
# --lvl (0..1, smoothed by orbLevel) scales and brightens it; with no level
# (data-level="none": the fallback voice) it breathes instead. Motion stops
# under prefers-reduced-motion and when Windows animation effects are off
# (the bridge's "still": data-motion="still"); glyphs and tints stay.

# ============================================================
# ORB PAGE STATE COLOURS
# ============================================================

ORB_STATE_TINTS = {
    "waiting": ("rgba(255,206,112,.62)", "rgba(214,150,40,.30)", "rgba(255,214,140,.95)"),
    "completed": ("rgba(140,236,180,.60)", "rgba(52,168,108,.28)", "rgba(190,255,215,.95)"),
    "error": ("rgba(255,150,140,.58)", "rgba(196,72,72,.28)", "rgba(255,200,196,.95)"),
}   # (tint centre, tint edge, glyph/ring colour)

ORB_STATES = ("idle", "listening", "thinking", "planning", "executing", "reading", "waiting",
              "speaking", "completed", "error")   # = core/floating_orb.py STATES


# ============================================================
# ORB PAGE STILL RULES
# ============================================================

def _orb_still_rules(w):
    """The static looks for wrapper selector ``w``: no motion, but every state
    keeps its shape, glyph and tint (reduced motion, Windows animations off)."""
    return (
        f"{w},{w} .disc,{w} .disc::after,{w} .ring,{w} .arc,{w} .ripple,{w} .halo,{w} .burst,{w} .scan,"
        f"{w} .heart,{w} .nodes i,{w} .bars i{{animation:none !important}}"
        f'{w}[data-state="listening"] .ring{{opacity:.8;transform:scale(.95)}}'
        f'{w}[data-state="listening"] .ring.r2{{opacity:.45;transform:scale(.8)}}'
        f'{w}[data-state="thinking"] .arc{{opacity:1}}'
        f'{w}[data-state="executing"] .arc{{opacity:.9}}'
        f'{w}[data-state="planning"] .nodes i{{opacity:.4}}'
        f'{w}[data-state="planning"] .nodes i:nth-child(2){{opacity:1}}'
        f'{w}[data-state="reading"] .scan{{opacity:.9;transform:translateY(310%)}}'
        f'{w}[data-state="waiting"] .halo{{opacity:.8;transform:none}}'
        f'{w}[data-state="speaking"] .ripple{{opacity:.5;transform:scale(.9)}}'
        f'{w}[data-state="speaking"] .ripple.r2{{opacity:0}}'
        f'{w}[data-state="speaking"] .bars i{{transform:scaleY(.55)}}'
        f'{w}[data-state="speaking"] .bars i:nth-child(2){{transform:none}}'
        f'{w}[data-state="completed"] .burst{{opacity:0}}'
        f"{w} .heart{{transform:scale(.9)}}{w} .heart::before{{opacity:.75}}"
    )


# ============================================================
# SHARED ORB CSS
# ============================================================

def orb_css():
    """The orb's whole look as one CSS string (built from config.ORB_TINT):
    the layers, the ten state looks, the level-driven core, and the still
    rules (one prefers-reduced-motion block plus data-motion="still"). The
    page sets the wrapper's size and --s."""
    from core.config import ORB_TINT as t

    tint = ""
    for state, (centre, edge, _ink) in ORB_STATE_TINTS.items():
        tint += (f'.orb-wrap[data-state="{state}"] .tint{{opacity:1;'
                 f"background:radial-gradient(circle,{centre} 0%,{edge} 100%)}}")
    w_ink, c_ink, e_ink = (ORB_STATE_TINTS[k][2] for k in ("waiting", "completed", "error"))

    def u(k):                                   # a length: k x the orb's side
        return f"calc(var(--s) * {k})"

    return (
        ".disc,.tint,.heart,.inner,.ring,.arc,.ripple,.halo,.burst{position:absolute;inset:0;"
        "border-radius:50%;pointer-events:none}"
        f".disc{{background:radial-gradient(circle,{t['center']} 0%,{t['mid']} 58%,{t['edge']} 100%);"
        f"border:1px solid {t['border']};box-sizing:border-box;"
        "}"
        # The idle breath: a white film over the disc whose opacity moves
        # (compositor-only). It replaces a filter:brightness animation, which
        # repainted the disc on every frame.
        ".disc::after{content:'';position:absolute;inset:0;border-radius:50%;"
        "background:rgba(255,255,255,.07);opacity:0;will-change:opacity;"
        "animation:breathe 3.2s ease-in-out infinite}"
        ".tint{opacity:0;transition:opacity .35s ease}"
        # The audio-driven core: 52% of the disc at rest, at most 62% (scale 1.2).
        # --lvl moves only transform and opacity (compositor-only, no repaint):
        # the size on .heart, the brightness as its glow layer's opacity.
        ".heart{inset:24%;opacity:0;transition:opacity .25s ease;will-change:transform;"
        "transform:scale(calc(.82 + var(--lvl, 0) * .38))}"
        ".heart::before{content:'';position:absolute;inset:0;border-radius:50%;"
        f"background:radial-gradient(circle,{t['center']} 0%,{t['mid']} 60%,rgba(255,255,255,0) 100%);"
        "will-change:opacity;opacity:calc(.5 + var(--lvl, 0) * .5)}"
        '.orb-wrap[data-state="listening"] .heart,.orb-wrap[data-state="speaking"] .heart{opacity:1}'
        '.orb-wrap[data-state="speaking"][data-level="none"] .heart{'
        "animation:heart 1.2s ease-in-out infinite}"
        ".inner{inset:6%;overflow:hidden}"
        f".scan{{position:absolute;left:0;right:0;top:0;height:14%;opacity:0;"
        f"background:linear-gradient(to bottom,transparent,{t['border']},transparent)}}"
        f".ring,.ripple{{inset:8%;border:2px solid {t['glow']};opacity:0}}"
        f".arc{{inset:12%;border:2px solid transparent;border-top-color:{t['border']};"
        f"border-right-color:{t['mid']};opacity:0}}"
        f".halo{{inset:10%;border:2px solid {w_ink};opacity:0}}"
        f".burst{{inset:10%;border:2px solid {c_ink};opacity:0}}"
        ".core{position:absolute;inset:0;display:flex;align-items:center;"
        "justify-content:center;pointer-events:none}"
        ".core>span{position:absolute;display:none;align-items:center;justify-content:center}"
        f".nodes{{gap:{u('.07')}}}.nodes i{{display:block;width:{u('.10')};height:{u('.10')};"
        f"border-radius:50%;background:{t['center']};opacity:.25;"
        "animation:node 1.2s ease-in-out infinite}"
        ".nodes i:nth-child(2){animation-delay:.4s}.nodes i:nth-child(3){animation-delay:.8s}"
        f".bars{{gap:{u('.05')}}}.bars i{{display:block;width:{u('.07')};height:{u('.30')};"
        f"border-radius:{u('.04')};background:{t['center']};transform:scaleY(.4);"
        "animation:bar .9s ease-in-out infinite}"
        ".bars i:nth-child(2){animation-delay:-.3s}.bars i:nth-child(3){animation-delay:-.6s}"
        f".g-pause{{gap:{u('.07')}}}.g-pause i{{display:block;width:{u('.08')};height:{u('.28')};"
        f"border-radius:{u('.02')};background:{w_ink}}}"
        f".g-check{{width:{u('.15')};height:{u('.30')};box-sizing:border-box;"
        f"border-right:{u('.06')} solid {c_ink};border-bottom:{u('.06')} solid {c_ink};"
        f"border-radius:{u('.01')};transform:translateY({u('-.04')}) rotate(45deg)}}"
        f".g-excl{{flex-direction:column;gap:{u('.04')}}}"
        f".g-excl i{{display:block;width:{u('.08')};border-radius:{u('.04')};background:{e_ink}}}"
        f".g-excl i:first-child{{height:{u('.26')}}}.g-excl i:last-child{{height:{u('.08')}}}"
        "@keyframes breathe{0%,100%{opacity:0}50%{opacity:1}}"
        "@keyframes heart{0%,100%{transform:scale(.84)}50%{transform:scale(1.02)}}"
        "@keyframes pulse{0%{transform:scale(.7);opacity:.9}100%{transform:scale(1.05);opacity:0}}"
        "@keyframes spin{to{transform:rotate(360deg)}}"
        "@keyframes ripple{0%{transform:scale(.5);opacity:.7}100%{transform:scale(1.05);opacity:0}}"
        "@keyframes node{0%,100%{opacity:.25;transform:scale(.85)}33%{opacity:1;transform:scale(1.1)}}"
        "@keyframes scan{from{transform:translateY(-100%)}to{transform:translateY(714%)}}"
        "@keyframes halo{0%,100%{opacity:.35;transform:scale(.92)}50%{opacity:.9;transform:scale(1)}}"
        "@keyframes bar{0%,100%{transform:scaleY(.35)}50%{transform:scaleY(1)}}"
        "@keyframes burst{0%{transform:scale(.6);opacity:.95}100%{transform:scale(1.1);opacity:0}}"
        "@keyframes shake{0%,100%{transform:none}20%{transform:translateX(-4%)}"
        "40%{transform:translateX(4%)}60%{transform:translateX(-3%)}80%{transform:translateX(2%)}}"
        '.orb-wrap[data-state="listening"] .ring{animation:pulse 1.4s ease-out infinite}'
        '.orb-wrap[data-state="listening"] .ring.r2{animation-delay:.7s}'
        '.orb-wrap[data-state="thinking"] .arc{opacity:1;animation:spin 1.2s linear infinite}'
        '.orb-wrap[data-state="executing"] .arc{opacity:.9;border-right-color:transparent;'
        "animation:spin 3.2s linear infinite}"
        '.orb-wrap[data-state="planning"] .nodes{display:flex}'
        '.orb-wrap[data-state="reading"] .scan{opacity:.9;'
        "animation:scan 1.6s ease-in-out infinite alternate}"
        '.orb-wrap[data-state="waiting"] .halo{animation:halo 2.4s ease-in-out infinite}'
        '.orb-wrap[data-state="waiting"] .g-pause{display:flex}'
        '.orb-wrap[data-state="speaking"] .ripple{animation:ripple 1.6s ease-out infinite}'
        '.orb-wrap[data-state="speaking"] .ripple.r2{animation-delay:.8s}'
        '.orb-wrap[data-state="speaking"] .bars{display:flex}'
        '.orb-wrap[data-state="completed"] .burst{animation:burst .9s ease-out 1 both}'
        '.orb-wrap[data-state="completed"] .g-check{display:block}'
        '.orb-wrap[data-state="error"]{animation:shake .45s ease-in-out 1}'
        '.orb-wrap[data-state="error"] .g-excl{display:flex}'
        # The pointer's one pulse on landing beside a click target: the inner
        # ring once (inside the disc; transform/opacity only).
        '.orb-wrap[data-pulse="1"] .ring{animation:pulse .6s ease-out 1}'
        # The wake loop is listening (the wake word, or a double clap): a
        # brighter, thicker green rim ON the disc's own edge (border-box), so
        # nothing is drawn outside the circle. Static: it shows in every state.
        '.orb-wrap[data-wake="1"] .disc{border:2px solid rgba(140,236,180,.95)}'
        + tint
        # A hidden or minimized page (the orb pages set data-hidden) pauses
        # every animation: nothing is composited for a window nobody sees.
        + '.orb-wrap[data-hidden="1"],.orb-wrap[data-hidden="1"] *,'
        '.orb-wrap[data-hidden="1"] .disc::after{animation-play-state:paused !important}'
        + "@media (prefers-reduced-motion: reduce){" + _orb_still_rules(".orb-wrap") + "}"
        + _orb_still_rules('.orb-wrap[data-motion="still"]')
    )


# ============================================================
# SHARED ORB LAYERS
# ============================================================

def orb_layers(disc_id=""):
    """The orb's layers (inside an .orb-wrap): back to front, the ripples,
    the disc (``disc_id`` names it for the main page's wake-word rim), the
    state tint, the audio core, the scan line, the rings and arcs, and the
    glyphs."""
    disc = f'<div class="disc" id="{disc_id}"></div>' if disc_id else '<div class="disc"></div>'
    return (
        '  <span class="ripple"></span><span class="ripple r2"></span>\n'
        f'  {disc}<div class="tint"></div><span class="heart"></span>\n'
        '  <div class="inner"><span class="scan"></span></div>\n'
        '  <span class="ring"></span><span class="ring r2"></span><span class="arc"></span>\n'
        '  <span class="halo"></span><span class="burst"></span>\n'
        '  <div class="core">\n'
        '    <span class="nodes"><i></i><i></i><i></i></span>\n'
        '    <span class="bars"><i></i><i></i><i></i></span>\n'
        '    <span class="glyph g-pause"><i></i><i></i></span>\n'
        '    <span class="glyph g-check"></span>\n'
        '    <span class="glyph g-excl"><i></i><i></i></span>\n'
        '  </div>'
    )


# ============================================================
# SHARED ORB LEVEL SMOOTHING
# ============================================================

# orbLevel(wrap): the polled audio level (0..1, or null when the voice has no
# level) becomes --lvl on the wrapper, smoothed on animation frames: fast
# attack (ATTACK_S), slower decay (DECAY_S); frames stop once it has settled.
# null sets data-level="none" (the core breathes instead). Under reduced
# motion or data-motion="still" the core rests at 0. Both pages use it.
ORB_LEVEL_JS = r"""function orbLevel(wrap){
  const ATTACK_S=0.05,DECAY_S=0.25;
  let target=0,cur=0,last=0,raf=0;
  const reduced=()=>typeof matchMedia==='function'
    &&matchMedia('(prefers-reduced-motion: reduce)').matches;
  const still=()=>wrap.dataset.motion==='still'||reduced();
  const write=(v)=>{
    if(wrap.style&&typeof wrap.style.setProperty==='function')
      wrap.style.setProperty('--lvl',v.toFixed(3));
  };
  function frame(t){
    const dt=last?Math.min(0.1,(t-last)/1000):1/60;
    last=t;
    const tau=target>cur?ATTACK_S:DECAY_S;
    cur+=(target-cur)*(1-Math.exp(-dt/tau));
    if(Math.abs(target-cur)<0.002)cur=target;
    write(cur);
    if(cur===target){raf=0;last=0;}
    else raf=requestAnimationFrame(frame);
  }
  return {set(level){
    wrap.dataset.level=level===null?'none':'live';
    target=(typeof level==='number'&&isFinite(level))?Math.max(0,Math.min(1,level)):0;
    if(still()||typeof requestAnimationFrame!=='function'){
      cur=still()?0:target;
      write(cur);
      return;
    }
    if(!raf)raf=requestAnimationFrame(frame);
  },
  get value(){return cur;}};
}
"""


# ============================================================
# ORB PAGE
# ============================================================

ORB_POLL_MS = 500        # the floating orb page's state poll
ORB_FAST_POLL_MS = 80    # ...while listening or speaking (the audio-driven core)


def _orb_page():
    from core.config import orb_background

    # The disc fills the window (the round region is the disc's edge) and the
    # page and window background is the rim colour (config.orb_background),
    # so a frame the page has not painted yet never shows black.
    bg = orb_background()
    css = (
        f"html,body{{margin:0;width:100%;height:100%;overflow:hidden;background:{bg}}}"
        "body{display:flex;align-items:center;justify-content:center;user-select:none;"
        "-webkit-user-select:none;cursor:default}"
        ".orb-wrap{position:relative;width:100vmin;height:100vmin;--s:100vmin}"
        + orb_css()
    )
    states = ",".join(f"'{s}'" for s in ORB_STATES)
    return """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title></title>
<style>
""" + css + """
</style>
</head>
<body>
<div class="orb-wrap" id="orb-wrap" data-state="idle" data-motion="on" data-level="live">
""" + orb_layers() + """
</div>
<script>
""" + ORB_LEVEL_JS + """
window.addEventListener('pywebviewready',()=>{
  const wrap=document.getElementById('orb-wrap');
  const STATES=[""" + states + """];
  // The state from the bridge every POLL_MS; every FAST_POLL_MS while the
  // core follows the mic or the voice (listening, speaking), when the reply
  // also carries "level". Each poll schedules the next one, so a slow reply
  // never stacks calls.
  const POLL_MS=""" + str(ORB_POLL_MS) + """,FAST_POLL_MS=""" + str(ORB_FAST_POLL_MS) + """;
  const LIVE=['listening','speaking'];
  const lvl=orbLevel(wrap);
  const HIDDEN_POLL_MS=2000;
  let timer=null,fast=false,lastPulse=0;
  const hidden=()=>document.visibilityState==='hidden';
  async function poll(){
    timer=null;
    try{
      const s=await pywebview.api.orb_state();
      const st=String(s&&s.state||'idle');
      wrap.dataset.state=STATES.includes(st)?st:'idle';
      wrap.dataset.motion=(s&&s.still)?'still':'on';
      wrap.dataset.wake=(s&&s.wake)?'1':'0';
      lvl.set(LIVE.includes(wrap.dataset.state)&&s&&'level' in s?s.level:0);
      // The pointer landed beside a click target: one pulse (restarted by
      // clearing the attribute for a frame). "fast" while it points.
      fast=!!(s&&s.fast);
      if(s&&s.pulse&&s.pulse!==lastPulse){
        lastPulse=s.pulse;wrap.dataset.pulse='0';
        requestAnimationFrame(()=>{wrap.dataset.pulse='1';});
      }
    }catch(e){}
    if(timer===null)timer=setTimeout(poll,hidden()?HIDDEN_POLL_MS
      :(fast||LIVE.includes(wrap.dataset.state))?FAST_POLL_MS:POLL_MS);
  }
  // Hidden / minimized: animations pause and the poll slows; coming back
  // shows the current state at once. One pending timer at any time.
  document.addEventListener('visibilitychange',()=>{
    wrap.dataset.hidden=hidden()?'1':'0';
    if(!hidden()){clearTimeout(timer);timer=null;poll();}
  });
  wrap.dataset.hidden=hidden()?'1':'0';
  poll();
  // Hold to talk: a press held HOLD_MS without moving starts push-to-talk and
  // the release sends it; a quick tap toggles (start, then a second tap
  // sends). Moving more than DRAG_PX is a drag (pywebview easy_drag), never talk.
  const HOLD_MS=280,DRAG_PX=6;
  let down=null,moved=false,holding=false,holdTimer=null;
  const talk=(kind)=>{try{pywebview.api.talk(kind);}catch(e){}};
  // A press holds the orb: Python stops its own motion (flight, drift)
  // until the release, then a drag's new spot becomes home.
  const grab=(on)=>{try{pywebview.api.grab(on);}catch(e){}};
  window.addEventListener('blur',()=>{if(down){grab(false);}});
  document.addEventListener('pointercancel',()=>{if(down){grab(false);down=null;holding=false;}});
  document.addEventListener('pointerdown',(e)=>{
    if(e.button!==0)return;
    grab(true);
    down={x:e.screenX,y:e.screenY};moved=false;holding=false;
    clearTimeout(holdTimer);
    holdTimer=setTimeout(()=>{if(down&&!moved){holding=true;talk('start');}},HOLD_MS);
  });
  document.addEventListener('pointermove',(e)=>{
    if(down&&!moved&&Math.hypot(e.screenX-down.x,e.screenY-down.y)>DRAG_PX){
      moved=true;clearTimeout(holdTimer);
    }
  });
  document.addEventListener('pointerup',()=>{
    if(!down)return;
    grab(false);
    clearTimeout(holdTimer);
    if(holding)talk('stop');
    else if(!moved)talk('toggle');
    down=null;holding=false;
  });
});
</script>
</body>
</html>"""


ORB_HTML = _orb_page()


# ============================================================
# MAIN PAGE ORB
# ============================================================

# The main window's orb is the same look (orb_css, orb_layers, orbLevel),
# placed where HTML has its markers; its disc keeps id="orb" (the wake-word rim).
HTML = (HTML.replace("/*%ORB_CSS%*/", orb_css())
        .replace("<!--%ORB_LAYERS%-->", orb_layers("orb"))
        .replace("/*%ORB_LEVEL_JS%*/", ORB_LEVEL_JS))


# A task panel window (core/floating_orb.py TASK PANELS): dark translucent glass, rounded,
# a close button, a short drop in from above. Its js_api is
# PanelBridge (panel_state, dismiss). Text goes in through textContent only.
# The status kinds (waiting: the open question and a hint, amber, a pause
# glyph; error: the plain reason, soft red, "!") are display-only: their page
# removes the close button, so they hold no control at all.
PANEL_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title></title>
<style>
html,body{margin:0;width:100%;height:100%;overflow:hidden;background:#161c26}
body{font:12.5px/1.4 'Segoe UI',system-ui,sans-serif;color:#e6f4f8;user-select:none;-webkit-user-select:none;cursor:default}
.panel{box-sizing:border-box;position:absolute;inset:0;padding:10px 30px 10px 12px;border-radius:12px;
  background:#161c26;border:1px solid rgba(235,252,255,.14);overflow:hidden;
  animation:drop .22s ease-out both}
@keyframes drop{from{transform:translateY(-28px);opacity:0}to{transform:none;opacity:1}}
@keyframes rise{from{transform:translateY(28px);opacity:0}to{transform:none;opacity:1}}
.panel.from-below{animation-name:rise}
/* The top strip is the drag handle (pywebview drag region): the panel moves
   with the pointer and Python remembers where it was dropped. */
.grip{position:absolute;left:0;right:28px;top:0;height:10px;cursor:move;z-index:1}
.grip::after{content:'';position:absolute;left:50%;top:3px;width:28px;height:3px;margin-left:-14px;
  border-radius:2px;background:rgba(235,252,255,.16)}
.close{position:absolute;top:6px;right:6px;width:18px;height:18px;border:0;border-radius:50%;
  background:rgba(255,255,255,.08);color:#cfe7ee;font-size:12px;line-height:18px;padding:0;cursor:pointer}
.close:hover{background:rgba(255,255,255,.18)}
/* The answer panel's "Stop talking": shown only while Mist speaks. */
.stop{position:absolute;right:8px;bottom:8px;border:0;border-radius:10px;padding:2px 10px;
  background:rgba(255,255,255,.12);color:#e6f4f8;font:11.5px 'Segoe UI',system-ui,sans-serif;cursor:pointer}
.stop:hover{background:rgba(255,255,255,.22)}
.stop[hidden]{display:none}
ul{list-style:none;margin:0;padding:0}
li{display:flex;gap:8px;padding:2px 0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
li .t{width:14px;flex:none;color:rgba(168,222,238,.9)}
li.fail .t{color:#f8a3a3}
li.run{opacity:.75}
.answer{overflow:auto;height:100%}
.panel.status{padding:10px 12px 10px 40px}
.panel.waiting{border-color:rgba(255,206,112,.55)}
.panel.error{border-color:rgba(255,150,140,.55)}
.panel.note{border-color:rgba(140,236,180,.45)}
/* Subtitles: the words Mist is saying; display-only, large and centred. */
.panel.subtitle{padding:10px 14px;display:flex;align-items:center;justify-content:center}
.subtitle #body{font-size:15px;line-height:1.35;text-align:center;max-height:100%;overflow:hidden}
.status .glyph{position:absolute;left:12px;top:10px;width:18px;height:18px;border-radius:50%;
  font-size:11px;font-weight:700;line-height:18px;text-align:center;color:#161c26}
.waiting .glyph{background:rgba(255,214,140,.95)}
.error .glyph{background:rgba(255,200,196,.95)}
.status .q{max-height:56px;overflow:hidden}
.status .hint{margin-top:4px;font-size:11.5px;color:rgba(255,214,140,.95)}
/* A confirmation card in the waiting panel: the detail wraps and scrolls. */
.status #body.card{display:flex;flex-direction:column;height:100%;overflow:auto}
.status #body.card .q{max-height:none;overflow:visible;flex:none;overflow-wrap:anywhere}
.card .warn,.card .folder,.card .label{flex:none;margin-top:4px;overflow-wrap:anywhere}
.card .warn{color:rgba(255,214,140,.95)}
.card .folder,.card .label{font-size:11.5px;color:rgba(168,222,238,.9)}
.card .box{flex:1 1 auto;min-height:48px;overflow:auto;margin-top:2px;padding:6px 8px;border-radius:6px;background:rgba(0,0,0,.28);font:11.5px/1.45 Consolas,monospace;white-space:pre-wrap;overflow-wrap:anywhere}
.card .hint{flex:none}
.card .drive{white-space:nowrap}
@media (prefers-reduced-motion: reduce){.panel{animation:none !important}}
</style>
</head>
<body>
<div class="panel" id="panel"><div class="grip pywebview-drag-region" title="Drag to move"></div><div id="body"></div><button class="close" id="close" title="Close">&times;</button><button class="stop" id="stop" hidden title="Stop Mist's voice">Stop talking</button></div>
<script>
window.addEventListener('pywebviewready',()=>{
  const body=document.getElementById('body'),panel=document.getElementById('panel');
  const MARK={ok:'\u2713',fail:'\u2717',run:'\u2022'};
  const GLYPH={waiting:'\u275a\u275a',error:'!'};
  const close=document.getElementById('close');
  let last='';
  close.onclick=()=>{pywebview.api.dismiss();};
  const stop=document.getElementById('stop');
  if(stop)stop.onclick=()=>{stop.hidden=true;try{pywebview.api.stop_talking();}catch(e){}};
  // pathText: text into el, each drive prefix (C: and so on) kept on the line with
  // the rest of its path; the text itself is unchanged
  function pathText(el,text){
    const parts=String(text||'').split(new RegExp('([A-Za-z]:'+String.fromCharCode(92,92)+')'));
    if(parts.length===1){el.textContent=parts[0];return el;}
    parts.forEach((part,i)=>{
      if(!part)return;
      const s=document.createElement('span');
      if(i%2)s.className='drive';
      s.textContent=part;
      el.appendChild(s);
    });
    return el;
  }
  function render(s){
    const key=JSON.stringify(s);
    if(key===last)return;
    last=key;
    const below=String(s.side||'').indexOf('bottom')===0;
    body.textContent='';
    if(s.kind==='waiting'||s.kind==='error'){
      // Display-only: no close button, nothing to click or focus.
      if(close.parentNode)close.parentNode.removeChild(close);
      if(stop&&stop.parentNode)stop.parentNode.removeChild(stop);
      panel.className='panel status '+s.kind;
      const g=document.createElement('span');g.className='glyph';g.textContent=GLYPH[s.kind];
      const c=s.kind==='waiting'?s.card:null;
      body.className=c?'card':'';
      const q=document.createElement('div');q.className='q';
      q.textContent=String((c?c.question:s.text)||'');
      body.appendChild(g);body.appendChild(q);
      if(c){
        const add=(cls,text)=>{
          const d=document.createElement('div');d.className=cls;pathText(d,text);
          body.appendChild(d);
        };
        if(c.warning)add('warn',c.warning);
        if(c.folder)add('folder',c.folder_label+': '+c.folder);
        if(c.detail){add('label',c.label);add('box',c.detail);}
      }
      if(s.hint){
        const h=document.createElement('div');h.className='hint';h.textContent=String(s.hint);
        body.appendChild(h);
      }
    }else if(s.kind==='subtitle'){
      // Display-only like the status panels: the spoken line as text.
      if(close.parentNode)close.parentNode.removeChild(close);
      if(stop&&stop.parentNode)stop.parentNode.removeChild(stop);
      panel.className='panel subtitle';
      body.textContent=String(s.text||'');
    }else if(s.kind==='steps'){
      const ul=document.createElement('ul');
      for(const st of (s.steps||[])){
        const li=document.createElement('li');
        const state=['ok','fail','run'].includes(st.state)?st.state:'run';
        li.className=state;
        const t=document.createElement('span');t.className='t';t.textContent=MARK[state];
        const l=document.createElement('span');l.textContent=String(st.label||'');
        li.appendChild(t);li.appendChild(l);ul.appendChild(li);
      }
      body.appendChild(ul);
    }else{
      // The answer, or a note (Welcome home's recap): text only, closable.
      panel.className='panel'+(s.kind==='note'?' note':'');
      body.className='answer';
      body.textContent=String(s.text||'');
    }
    if(stop)stop.hidden=!(s.kind==='answer'&&s.speaking);
    if(panel.classList.contains('from-below')!==below)panel.classList.toggle('from-below',below);
  }
  async function poll(){
    try{render(await pywebview.api.panel_state());}catch(e){}
  }
  poll();
  setInterval(poll,300);
});
</script>
</body>
</html>"""
