import argparse
import datetime
import html
import json
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = "keboola/agnes-the-ai-analyst"
ARTIFACT_ID = "l9WjibMUf-3uuBxsEvQJGNL7"
URL = f"https://artifacts.agnes.keboola.dev/p/{ARTIFACT_ID}"
INDEX = f"https://github.com/{REPO}/issues/3554"
SKILL = f"https://github.com/{REPO}/blob/main/.claude/skills/security-finding-fix/SKILL.md"
DECISION_PREFIX = "**Decision needed:**"
E = html.escape

STATUSES = [
    ("merged", "sloučeno", "merged", "ok"),
    ("closed", "zavřeno", "closed", "muted"),
    ("pr-open", "otevřený PR", "PR open", "accent"),
    ("in-progress", "rozpracováno", "in progress", "accent"),
    ("needs-decision", "čeká na rozhodnutí", "needs decision", "warn"),
    ("later", "později", "later", "muted"),
    ("accept-risk", "akceptované riziko", "accepted risk", "muted"),
    ("ready", "připraveno k opravě", "ready", "danger"),
]
ST = {k: (cs, en, tone) for k, cs, en, tone in STATUSES}
VOTES = {
    "fix-now": ("Opravit hned", "Fix now"),
    "document-later": ("Zdokumentovat na později", "Document for later"),
    "accept-risk": ("Akceptovat riziko", "Accept the risk"),
}
REVIEW_ST = {"open": ("otevřené", "open"), "partial": ("částečně opraveno", "partially fixed")}
SEVS = ("high", "medium", "low")
SEVMOD = {"high": " td-badge--deprecated", "medium": " td-badge--beta", "low": ""}


def gh(*args):
    res = subprocess.run(["gh", *args], capture_output=True, text=True, check=False)
    if res.returncode != 0:
        sys.exit(f"gh {' '.join(args)} failed: {res.stderr.strip()}")
    return json.loads(res.stdout or "null")


def id_pattern(fid):
    return re.compile(rf"(?<![\w-]){re.escape(fid)}(?![\w])")


def fetch_issue_detail(number):
    return number, gh("issue", "view", str(number), "-R", REPO, "--json", "comments,closedByPullRequestsReferences")


def fetch_pr_search(fid):
    rows = gh(
        "pr",
        "list",
        "-R",
        REPO,
        "--state",
        "all",
        "--search",
        f"{fid} in:title",
        "--json",
        "number,state,isDraft,url,title",
        "--limit",
        "50",
    )
    return fid, [r for r in rows if id_pattern(fid).search(r["title"])]


def fetch_pr(number):
    return gh("pr", "view", str(number), "-R", REPO, "--json", "number,state,isDraft,url,title")


def load_github(findings):
    issues = gh(
        "issue",
        "list",
        "-R",
        REPO,
        "--label",
        "security-review",
        "--state",
        "all",
        "--limit",
        "500",
        "--json",
        "number,title,state,stateReason,labels,assignees,url",
    )
    by_id = {}
    for it in issues:
        m = re.match(r"\s*(SR-[A-Z]\d+)\s*:", it["title"])
        if m:
            prev = by_id.get(m.group(1))
            if prev is None or it["number"] > prev["number"]:
                by_id[m.group(1)] = it
    with ThreadPoolExecutor(max_workers=8) as pool:
        details = dict(pool.map(fetch_issue_detail, sorted(i["number"] for i in by_id.values())))
        searches = dict(pool.map(fetch_pr_search, [f["id"] for f in findings]))
    prs = {}
    for fid, rows in searches.items():
        prs[fid] = {r["number"]: r for r in rows}
    missing = set()
    for fid, it in by_id.items():
        for ref in details[it["number"]].get("closedByPullRequestsReferences") or []:
            if ref["number"] not in prs.setdefault(fid, {}):
                missing.add((fid, ref["number"]))
    with ThreadPoolExecutor(max_workers=8) as pool:
        fetched = dict(zip(sorted(missing), pool.map(fetch_pr, [n for _, n in sorted(missing)])))
    for (fid, n), pr in fetched.items():
        prs[fid][n] = pr
    return by_id, details, prs


def latest_question(comments):
    hits = [c for c in comments if c["body"].lstrip().startswith(DECISION_PREFIX)]
    if not hits:
        return None
    last = max(hits, key=lambda c: c["createdAt"])
    return {
        "body": last["body"].lstrip()[len(DECISION_PREFIX) :].strip(),
        "author": last["author"]["login"],
        "cid": last["url"].rsplit("issuecomment-", 1)[-1],
        "at": last["createdAt"],
        "url": last.get("url", ""),
    }


def status_of(finding, issue, prs):
    if issue is None:
        if finding["vote"] == "accept-risk":
            return "accept-risk"
        sys.exit(f"{finding['id']} is voted {finding['vote']} but has no open or closed issue labelled security-review")
    if issue["state"] == "CLOSED":
        return "merged" if issue.get("stateReason") == "COMPLETED" else "closed"
    labels = {lb["name"] for lb in issue["labels"]}
    if "sr:needs-decision" in labels:
        return "needs-decision"
    if "sr:later" in labels:
        return "later"
    if any(p["state"] == "OPEN" for p in prs):
        return "pr-open"
    if issue["assignees"]:
        return "in-progress"
    return "ready"


def enrich(findings, by_id, details, prs):
    for f in findings:
        issue = by_id.get(f["id"])
        plist = sorted(prs.get(f["id"], {}).values(), key=lambda p: p["number"])
        f["issue"] = (
            {
                "number": issue["number"],
                "url": issue["url"],
                "state": issue["state"],
                "stateReason": issue.get("stateReason") or "",
                "labels": sorted(lb["name"] for lb in issue["labels"]),
            }
            if issue
            else None
        )
        f["assignees"] = sorted(a["login"] for a in issue["assignees"]) if issue else []
        f["prs"] = [
            {"number": p["number"], "state": p["state"], "isDraft": bool(p.get("isDraft")), "url": p["url"]}
            for p in plist
        ]
        f["status"] = status_of(f, issue, plist)
        f["question"] = latest_question(details[issue["number"]]["comments"]) if issue else None
    return findings


def bi(cs, en, tag="span", cls=""):
    c = " class=" + '"' + cls + '"' if cls else ""
    return f'<{tag}{c}><span class="l-cs" lang="cs">{cs}</span><span class="l-en" lang="en">{en}</span></{tag}>'


def bip(cs, en):
    return f'<p class="l-cs" lang="cs">{cs}</p><p class="l-en" lang="en">{en}</p>'


def badge(status):
    cs, en, tone = ST[status]
    return f'<span class="td-badge st st--{tone}">{bi(cs, en)}</span>'


def pr_label(p):
    state = "draft" if p["isDraft"] and p["state"] == "OPEN" else p["state"].lower()
    return f"#{p['number']} {state}"


def pr_links(f):
    return " ".join(f'<a href="{E(p["url"])}">{E(pr_label(p))}</a>' for p in f["prs"]) or "–"


def issue_link(f):
    return f'<a href="{E(f["issue"]["url"])}">#{f["issue"]["number"]}</a>' if f["issue"] else "–"


def who(f):
    return ", ".join(f["assignees"]) or "–"


def conf(f):
    return ("střední", "medium") if (f["st"] == "partial" or f["id"] == "SR-L01") else ("vysoká", "high")


def prompt(f, lang):
    i = 0 if lang == "cs" else 1
    issue = (
        f["issue"]["url"]
        if f["issue"]
        else ("bez issue, akceptované riziko" if lang == "cs" else "no issue, accepted risk")
    )
    if lang == "cs":
        return (
            f"Pracuji v repozitáři {REPO}. Bezpečnostní review ze srpna 2026 obsahuje nález {f['id']} "
            f"(severity {f['sev']}, stav dle GitHubu: {ST[f['status']][0]}). Přehled je v artefaktu {URL}, "
            f"sledovací issue {INDEX}, issue nálezu: {issue}.\n\n"
            f"Nález: {f['title'][i]}\n"
            f"Místo v kódu: {f['loc']}\n"
            f"Problém: {f['problem'][i]}\n"
            f"Kdy to nastane: {f['when'][i]}\n"
            f"Dopad: {f['impact'][i]}\n"
            f"Navržená oprava: {f['fix'][i]}\n\n"
            "Udělej prosím hlubší průzkum, jen čtením, nic neměň a nic nepushuj:\n"
            "1. Ověř na aktuálním main, jestli problém pořád platí. Cituj soubor a řádek.\n"
            "2. Popiš jeden konkrétní realistický scénář krok za krokem: kdo co udělá, co se stane a koho to zasáhne.\n"
            "3. Odhadni pravděpodobnost na našich instancích a závažnost. Uveď, co ji zvyšuje nebo snižuje (konfigurace, role, přepínače).\n"
            "4. Navrhni nejjednodušší opravu, odhad pracnosti a test, který by ji ověřil.\n"
            "5. Napiš, zda je dopad v popisu nálezu přesný, nebo ho zveličuje či podceňuje.\n"
            "Odpověz česky a stručně, každé tvrzení podlož odkazem do kódu."
        )
    return (
        f"I am working in the {REPO} repository. The August 2026 security review contains finding {f['id']} "
        f"(severity {f['sev']}, status on GitHub: {ST[f['status']][1]}). The overview is in the artifact {URL}, "
        f"tracking issue {INDEX}, finding issue: {issue}.\n\n"
        f"Finding: {f['title'][i]}\n"
        f"Location: {f['loc']}\n"
        f"Problem: {f['problem'][i]}\n"
        f"When it happens: {f['when'][i]}\n"
        f"Impact: {f['impact'][i]}\n"
        f"Proposed fix: {f['fix'][i]}\n\n"
        "Please explore this further, read-only: change nothing and push nothing.\n"
        "1. Check on current main whether the problem still holds. Cite file and line.\n"
        "2. Describe one concrete, realistic scenario step by step: who does what, what happens, and who is affected.\n"
        "3. Estimate the likelihood on our instances and the severity, and name what raises or lowers it (configuration, roles, switches).\n"
        "4. Propose the simplest fix, an effort estimate and a test that would verify it.\n"
        "5. Say whether the impact in the finding's description is accurate, overstated or understated.\n"
        "Answer concisely in English and back every claim with a code reference."
    )


def texts(findings, counts, generated):
    n = len(findings)
    title_cs = f"Bezpečnostní review Agnes: stav {n} nálezů"
    title_en = f"Agnes security review: status of {n} findings"
    lead_cs = (
        f"Přehled {n} otevřených nálezů z bezpečnostního review ze srpna 2026 a toho, jak se s nimi pracuje. "
        f"Zdrojem pravdy je GitHub: sledovací issue 3554 a issue jednotlivých nálezů. Tato stránka je vygenerovaná "
        f"z GitHubu {generated} UTC a mezi generováními se nemění. Hlasování skončilo; každý nález má hlas a komentář "
        f"Zdeňka Šrotýře. Kdo chce nález opravit, přiřadí si jeho issue a postupuje podle skillu security-finding-fix."
    )
    lead_en = (
        f"An overview of the {n} open findings from the August 2026 security review and how they are being worked. "
        f"GitHub is the source of truth: tracking issue 3554 and one issue per finding. This page was generated from "
        f"GitHub at {generated} UTC and does not change between runs. Voting is over; every finding carries "
        f"Zdeněk Šrotýř's vote and comment. To fix a finding, assign yourself its issue and follow the "
        f"security-finding-fix skill."
    )
    return title_cs, title_en, lead_cs, lead_en


CSS = """
.page{max-width:62rem;margin:0 auto;padding:var(--space-xl) var(--space-lg);font-size:var(--size-body);line-height:var(--line-body);overflow-wrap:anywhere}
h1{font-size:var(--size-h1);line-height:var(--line-tight);margin:0 0 var(--space-md)}
h2{font-size:var(--size-h2);margin:var(--space-xl) 0 var(--space-lg)}
h3{font-size:var(--size-h3);line-height:var(--line-tight);margin:var(--space-xl) 0 var(--space-sm)}
.meta{color:var(--ds-muted);font-size:var(--size-small);margin:0 0 var(--space-lg)}
.topbar{display:flex;justify-content:flex-end;gap:var(--space-xs);margin-bottom:var(--space-md);position:sticky;top:0;padding:var(--space-xs) 0;background:var(--ds-background);z-index:2}
.btn{font-family:var(--font-family-body);font-size:var(--size-small);background:var(--ds-background);color:var(--ds-text);border:1px solid var(--ds-border);border-radius:var(--radius-sm);padding:var(--space-xs) var(--space-md);cursor:pointer}
.btn[aria-pressed="true"]{background:var(--color-bg-subtle);border-color:var(--ds-text);font-weight:var(--font-weight-bold)}
.btn:disabled{opacity:.5;cursor:not-allowed}
.btn--primary{border-color:var(--ds-accent);color:var(--ds-accent)}
.langbtn{font-family:var(--font-family-heading)}
html[data-lang="cs"] .l-en{display:none}
html[data-lang="en"] .l-cs{display:none}
.finding{border-top:1px solid var(--ds-border);padding-top:var(--space-sm)}
.finding h3 .td-badge{margin-left:var(--space-sm);vertical-align:middle}
.finding__meta{font-size:var(--size-small);color:var(--ds-muted);display:flex;flex-wrap:wrap;gap:var(--space-xs) var(--space-lg);margin:0 0 var(--space-sm)}
.td-params th[scope="row"]{width:9.5rem}
.st--ok{color:var(--color-status-ok)}
.st--warn{color:var(--color-status-warn)}
.st--danger{color:var(--color-status-danger)}
.st--accent{color:var(--color-brand-primary)}
.st--muted{color:var(--color-text-secondary)}
.tiles{display:grid;grid-template-columns:repeat(auto-fill,minmax(8.5rem,1fr));gap:var(--space-sm);margin:var(--space-lg) 0}
.tile{text-align:left;background:var(--color-bg-card);border:1px solid var(--ds-border);border-radius:var(--radius-md);padding:var(--space-sm) var(--space-md);cursor:pointer;color:var(--ds-text);font-family:var(--font-family-body)}
.tile__n{display:block;font-family:var(--font-family-heading);font-size:var(--size-h2);font-weight:var(--font-weight-bold)}
.tile__l{display:block;font-size:var(--size-small)}
.tile[aria-pressed="true"]{border-color:var(--ds-text)}
.filters{display:grid;grid-template-columns:repeat(auto-fit,minmax(11rem,1fr));gap:var(--space-sm) var(--space-md);background:var(--color-bg-card);border:1px solid var(--ds-border);border-radius:var(--radius-md);padding:var(--space-md)}
.filters label,.filters legend{display:block;font-size:var(--size-small);color:var(--ds-muted);margin-bottom:var(--space-xs)}
.filters fieldset{grid-column:1/-1;border:0;margin:0;padding:0;min-width:0}
.filters select,.filters input[type=search]{width:100%;box-sizing:border-box;font-family:var(--font-family-body);font-size:var(--size-small);background:var(--ds-background);color:var(--ds-text);border:1px solid var(--ds-border);border-radius:var(--radius-sm);padding:var(--space-xs) var(--space-sm)}
.chips{display:flex;flex-wrap:wrap;gap:var(--space-xs)}
.chip{font-size:var(--size-small);border:1px solid var(--ds-border);border-radius:var(--radius-sm);padding:2px var(--space-sm);display:inline-flex;align-items:center;gap:var(--space-xs);cursor:pointer}
.filters__foot{grid-column:1/-1;display:flex;flex-wrap:wrap;align-items:center;gap:var(--space-md);font-size:var(--size-small);color:var(--ds-muted)}
.scroll{overflow-x:auto;-webkit-overflow-scrolling:touch;max-width:100%}
.board{min-width:52rem;margin-top:var(--space-md)}
.board td{overflow-wrap:normal}
.board td:first-child{white-space:nowrap}
.board th{white-space:nowrap}
.board td:nth-child(n+6){white-space:nowrap}
.board .cs-title{display:block;color:var(--ds-muted)}
.board .td-badge{white-space:nowrap}
.q{background:var(--color-bg-card);border:1px solid var(--ds-border);border-radius:var(--radius-md);padding:var(--space-md);margin:var(--space-md) 0 var(--space-lg)}
.q h3,.q h4{margin-top:0}
.q--note{padding:var(--space-sm) var(--space-md)}
.q--note summary{cursor:pointer;color:var(--ds-muted)}
.q--note[open] summary{margin-bottom:var(--space-sm)}
.q__text{white-space:pre-wrap;border-left:3px solid var(--color-status-warn);padding-left:var(--space-md);margin:var(--space-sm) 0}
.q__ctx{font-size:var(--size-small);color:var(--ds-muted);white-space:pre-wrap;margin-top:var(--space-sm)}
.q__more{margin:var(--space-sm) 0}
.q__more summary{cursor:pointer;color:var(--ds-muted);font-size:var(--size-small)}
.q textarea,.prompt textarea{width:100%;box-sizing:border-box;font-family:var(--font-family-body);font-size:var(--size-small);background:var(--ds-background);color:var(--ds-text);border:1px solid var(--ds-border);border-radius:var(--radius-sm);padding:var(--space-sm);margin-bottom:var(--space-sm)}
.prompt textarea{font-family:var(--font-family-mono);min-height:12rem}
.note{font-size:var(--size-small);color:var(--ds-muted);margin:var(--space-xs) 0 0}
.explore{display:flex;flex-wrap:wrap;align-items:center;gap:var(--space-sm);margin:var(--space-sm) 0}
.explore__label{font-size:var(--size-small);color:var(--ds-muted)}
details.prompt summary{font-size:var(--size-small);color:var(--ds-muted);cursor:pointer}
.vote{background:var(--color-bg-card);border:1px solid var(--ds-border);border-radius:var(--radius-md);padding:var(--space-md);margin:var(--space-md) 0 var(--space-lg);font-size:var(--size-small)}
.vote__c{white-space:pre-wrap;margin:var(--space-xs) 0 0}
.glossary dt{font-family:var(--font-family-heading);font-size:var(--size-small);font-weight:var(--font-weight-bold);margin-top:var(--space-md)}
.glossary dd{margin:var(--space-xs) 0 0}
@media (max-width:600px){.page{padding:var(--space-lg) 16px}.td-params th[scope="row"]{width:auto}}
"""

JS = r"""
<script>
(function(){
  var root=document.documentElement;
  var T={cs:{copied:'Prompt je ve schránce. Vložte ho do své AI.',manual:'Prohlížeč nepovolil zápis do schránky. Text promptu je rozbalený a označený níže, zkopírujte ho Cmd+C / Ctrl+C.',empty:'Nejdřív napište odpověď.',ok:'Potvrďte a stiskněte Save v okně, které se otevřelo.',blocked:'Povolte pro tuto stránku vyskakovací okna a zkuste to znovu.',err:'Nepodařilo se odeslat: ',shown:function(a,b){return 'Zobrazeno '+a+' z '+b+' nálezů.';}},
         en:{copied:'The prompt is on your clipboard. Paste it into your AI.',manual:'The browser blocked clipboard access. The prompt text is expanded and selected below; copy it with Cmd+C / Ctrl+C.',empty:'Write an answer first.',ok:'Confirm and press Save in the window that opened.',blocked:'Allow pop-ups for this page and try again.',err:'Could not send: ',shown:function(a,b){return 'Showing '+a+' of '+b+' findings.';}}};
  function lang(){return root.getAttribute('data-lang')||'cs';}
  function t(k){return T[lang()][k];}
  function show(el,msg){el.textContent=msg;el.hidden=false;}
  function copyText(ta,done,fail){
    var text=ta.value, det=ta.closest('details');
    if(det){det.open=true;}
    ta.focus();ta.select();ta.setSelectionRange(0,text.length);
    var ok=false; try{ok=document.execCommand('copy');}catch(e){ok=false;}
    if(ok){if(det){det.open=false;}done();return;}
    if(!(navigator.clipboard&&navigator.clipboard.writeText)){fail();return;}
    var settled=false;
    var timer=setTimeout(function(){if(!settled){settled=true;fail();}},1500);
    navigator.clipboard.writeText(text).then(function(){if(!settled){settled=true;clearTimeout(timer);if(det){det.open=false;}done();}},
      function(){if(!settled){settled=true;clearTimeout(timer);fail();}});
  }
  var F={status:[],who:'',sev:'',vote:'',q:''};
  var count=null;
  function readHash(){
    var h=location.hash;
    if(h.indexOf('#filter?')!==0){return false;}
    var p=new URLSearchParams(h.slice(8));
    F.status=(p.get('status')||'').split(',').filter(Boolean);
    F.who=p.get('who')||'';F.sev=p.get('sev')||'';F.vote=p.get('vote')||'';F.q=p.get('q')||'';
    return true;
  }
  function writeHash(){
    var p=new URLSearchParams();
    if(F.status.length){p.set('status',F.status.join(','));}
    ['who','sev','vote','q'].forEach(function(k){if(F[k]){p.set(k,F[k]);}});
    var s=p.toString();
    var url=location.pathname+location.search+(s?'#filter?'+s:'');
    try{history.replaceState(null,'',url);}catch(e){}
  }
  function syncControls(){
    document.querySelectorAll('.fl-status').forEach(function(c){c.checked=F.status.indexOf(c.value)>=0;});
    document.getElementById('fl-who').value=F.who;
    document.getElementById('fl-sev').value=F.sev;
    document.getElementById('fl-vote').value=F.vote;
    document.getElementById('fl-q').value=F.q;
    document.querySelectorAll('.tile').forEach(function(b){b.setAttribute('aria-pressed',(F.status.length===1&&F.status[0]===b.dataset.status)?'true':'false');});
  }
  function apply(){
    var rows=document.querySelectorAll('#board tbody tr'), n=0, q=F.q.trim().toLowerCase();
    rows.forEach(function(r){
      var d=r.dataset, people=d.who?d.who.split(' '):[];
      var ok=(!F.status.length||F.status.indexOf(d.status)>=0)
        &&(!F.who||(F.who==='__nobody'?people.length===0:people.indexOf(F.who)>=0))
        &&(!F.sev||d.sev===F.sev)&&(!F.vote||d.vote===F.vote)
        &&(!q||d.text.indexOf(q)>=0);
      r.hidden=!ok; if(ok){n++;}
    });
    if(count){count.textContent=t('shown')(n,rows.length);}
  }
  function changed(){syncControls();apply();writeHash();}
  document.addEventListener('DOMContentLoaded',function(){
    count=document.getElementById('fl-count');
    function setLang(l){root.setAttribute('data-lang',l);root.setAttribute('lang',l);
      document.querySelectorAll('.langbtn').forEach(function(b){b.setAttribute('aria-pressed',b.dataset.lang===l?'true':'false');});apply();}
    document.querySelectorAll('.langbtn').forEach(function(b){b.addEventListener('click',function(){setLang(b.dataset.lang);});});
    document.querySelectorAll('.fl-status').forEach(function(c){c.addEventListener('change',function(){
      F.status=Array.prototype.filter.call(document.querySelectorAll('.fl-status'),function(x){return x.checked;}).map(function(x){return x.value;});changed();});});
    ['who','sev','vote'].forEach(function(k){document.getElementById('fl-'+k).addEventListener('change',function(e){F[k]=e.target.value;changed();});});
    document.getElementById('fl-q').addEventListener('input',function(e){F.q=e.target.value;apply();writeHash();});
    document.getElementById('fl-reset').addEventListener('click',function(){F={status:[],who:'',sev:'',vote:'',q:''};changed();});
    document.querySelectorAll('.tile').forEach(function(b){b.addEventListener('click',function(){
      var s=b.dataset.status;F.status=(F.status.length===1&&F.status[0]===s)?[]:[s];changed();
      document.getElementById('table').scrollIntoView();});});
    window.addEventListener('hashchange',function(){if(readHash()){syncControls();apply();}});
    readHash();syncControls();setLang('cs');
    document.querySelectorAll('.finding').forEach(function(sec){
      var note=sec.querySelector('.explore .note');
      sec.querySelectorAll('.copybtn').forEach(function(b){
        b.addEventListener('click',function(){
          var ta=sec.querySelector('textarea[data-prompt="'+b.dataset.lang+'"]');
          copyText(ta,function(){show(note,t('copied'));},function(){show(note,t('manual'));});
        });
      });
    });
    var can=!!(window.Agnes&&typeof Agnes.formResponses==='function'&&Agnes.formResponses());
    document.querySelectorAll('.q').forEach(function(box){
      var form=box.querySelector('.q__form'), off=box.querySelector('.q__off');
      if(!form){return;}
      if(!can){form.hidden=true;off.hidden=false;return;}
      var ta=form.querySelector('textarea'), send=form.querySelector('.q__send'), note=form.querySelector('.note');
      send.addEventListener('click',function(){
        var id=box.dataset.finding, qid=box.dataset.question, a=ta.value.trim();
        if(!a){show(note,t('empty'));return;}
        Agnes.respond(qid==='note'?{title:id+' note',body:'Finding: '+id+'\nNote: '+a}:{title:id+' answer to '+qid,body:'Finding: '+id+'\nQuestion: '+qid+'\nAnswer: '+a}).then(function(){show(note,t('ok'));},
          function(e){show(note,(e&&e.code==='popup_blocked')?t('blocked'):t('err')+((e&&e.code)||'error'));});
      });
    });
  });
})();
</script>
"""


def tiles(counts):
    out = []
    for k, cs, en, tone in STATUSES:
        out.append(
            f'<button type="button" class="tile" data-status="{k}" aria-pressed="false">'
            f'<span class="tile__n st--{tone}">{counts[k]}</span>{bi(cs, en, cls="tile__l")}</button>'
        )
    return '<div class="tiles">' + "".join(out) + "</div>"


def filters(findings, counts):
    chips = "".join(
        f'<label class="chip"><input type="checkbox" class="fl-status" value="{k}">{bi(cs, en)} ({counts[k]})</label>'
        for k, cs, en, _ in STATUSES
    )
    people = sorted({a for f in findings for a in f["assignees"]})
    who_opts = '<option value="">Všichni / Everyone</option><option value="__nobody">Nikdo / Nobody</option>' + "".join(
        f'<option value="{E(p)}">{E(p)}</option>' for p in people
    )
    sev_opts = '<option value="">Vše / All</option>' + "".join(f'<option value="{s}">{s}</option>' for s in SEVS)
    vote_opts = '<option value="">Vše / All</option>' + "".join(
        f'<option value="{k}">{cs} / {en}</option>' for k, (cs, en) in VOTES.items()
    )
    return f"""<div class="filters" role="search">
<fieldset><legend>{bi("Stav", "Status")}</legend><div class="chips">{chips}</div></fieldset>
<div><label for="fl-who">{bi("Řešitel", "Assignee")}</label><select id="fl-who">{who_opts}</select></div>
<div><label for="fl-sev">Severity</label><select id="fl-sev">{sev_opts}</select></div>
<div><label for="fl-vote">{bi("Hlas", "Vote")}</label><select id="fl-vote">{vote_opts}</select></div>
<div><label for="fl-q">{bi("Hledat", "Search")}</label><input type="search" id="fl-q" placeholder="SR-M03, Slack, upload…"></div>
<div class="filters__foot"><span id="fl-count" aria-live="polite"></span><button type="button" class="btn" id="fl-reset">{bi("Zrušit filtry", "Clear filters")}</button>
<span>{bi("Filtr je v adrese stránky, odkaz jde sdílet.", "The filter is in the page address; the link can be shared.")}</span></div>
</div>"""


def board(findings):
    rows = []
    for f in findings:
        text = " ".join([f["id"], f["title"][0], f["title"][1], f["area"], f["loc"], " ".join(f["assignees"])]).lower()
        vcs, ven = VOTES[f["vote"]]
        rows.append(
            f'<tr data-status="{f["status"]}" data-who="{E(" ".join(f["assignees"]))}" data-sev="{f["sev"]}" data-vote="{f["vote"]}" data-text="{E(text)}">'
            f'<td><a href="#{f["id"]}"><code>{f["id"]}</code></a></td>'
            f'<td><span class="td-badge{SEVMOD[f["sev"]]}">{f["sev"]}</span></td>'
            f'<td title="{E(f["title"][0])}">{E(f["title"][1])}<span class="cs-title" lang="cs">{E(f["title"][0])}</span></td>'
            f"<td>{bi(vcs, ven)}</td><td>{badge(f['status'])}</td><td>{E(who(f))}</td>"
            f"<td>{issue_link(f)}</td><td>{pr_links(f)}</td></tr>"
        )
    head = (
        "<tr><th>ID</th><th>Severity</th>" + f"<th>{bi('Nález', 'Finding')}</th><th>{bi('Hlas', 'Vote')}</th>"
        f"<th>{bi('Stav', 'Status')}</th><th>{bi('Řešitel', 'Assignee')}</th><th>Issue</th><th>PR</th></tr>"
    )
    return f'<div class="scroll"><table class="td-params board" id="board"><thead>{head}</thead><tbody>{"".join(rows)}</tbody></table></div>'


def answer_form(f):
    return (
        f'<div class="q__form"><textarea rows="3" aria-label="Odpověď / Answer" placeholder="Odpověď / Answer"></textarea>'
        f'<button type="button" class="btn btn--primary q__send">{bi("Odeslat odpověď", "Send answer")}</button><p class="note" hidden></p></div>'
        f'<p class="note q__off" hidden>{bi("Odpověď z této stránky jde odeslat jen v Agnes po přihlášení. Napište ji prosím jako komentář do issue", "Answering from this page works only in Agnes when signed in. Please write your answer as a comment on issue")} {issue_link(f)}.</p>'
    )


def rich(text):
    return re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", E(text))


def question_text(body):
    en, sep, cs = body.partition("<!-- cs -->")
    if not sep:
        return rich(en.strip())
    cs = cs.strip().removeprefix("**Rozhodnutí:**").strip()
    return bi(rich(cs), rich(en.strip()), tag="div")


def question_box(f, with_context):
    q = f["question"]
    vcs, ven = VOTES[f["vote"]]
    if q:
        qtxt = (
            f'<p class="note">{bi("Otázka od", "Question from")} {E(q["author"])} · {E(q["at"][:10])}</p>'
            f'<div class="q__text">{question_text(q["body"])}</div>'
        )
        form = answer_form(f)
    else:
        qtxt = f'<p class="note">{bi("Otázka zatím není v issue položená. Sledujte komentáře v", "The question has not been posted on the issue yet. Watch the comments on")} {issue_link(f)}.</p>'
        form = ""
    if with_context:
        head = f'<h3><a href="#{f["id"]}"><code>{f["id"]}</code></a> {bi(E(f["title"][0]), E(f["title"][1]))}</h3>'
        ctx = (
            f'<details class="q__more"><summary>{bi("Technický detail (hlas Zdeňka: ", "Technical detail (Zdeněk’s vote: ")}{bi(vcs, ven)})</summary>'
            f'<div class="q__ctx">{E(f["vote_comment"])}</div></details>'
        )
    else:
        head = f"<h4>{bi('Čeká na tvoje rozhodnutí', 'Waiting for your decision')}</h4>"
        ctx = ""
    return f'<div class="q" data-finding="{f["id"]}" data-question="{E(q["cid"]) if q else ""}">{head}{qtxt}{form}{ctx}</div>'


def note_box(f):
    return (
        f'<details class="q q--note" data-finding="{f["id"]}" data-question="note"><summary>{bi("Napsat poznámku k nálezu", "Write a note on this finding")}</summary>'
        f"{answer_form(f)}</details>"
    )


def questions(findings):
    items = [f for f in findings if f["status"] == "needs-decision"]
    if not items:
        return bip("Žádný nález teď nečeká na rozhodnutí.", "No finding is waiting for a decision right now.")
    return "".join(question_box(f, True) for f in items)


def finding_html(f):
    cc, ce = conf(f)
    rcs, ren = REVIEW_ST[f["st"]]
    rows = [
        (bi("Kde v kódu", "Location"), f"<code>{E(f['loc'])}</code> · {E(f['area'])}"),
        (bi("Problém", "Problem"), bi(E(f["problem"][0]), E(f["problem"][1]))),
        (bi("Kdy to nastane", "When it happens"), bi(E(f["when"][0]), E(f["when"][1]))),
        (bi("Dopad", "Impact"), bi(E(f["impact"][0]), E(f["impact"][1]))),
        (bi("Návrh opravy", "Proposed fix"), bi(E(f["fix"][0]), E(f["fix"][1]))),
        (
            bi("Důkaz", "Evidence"),
            bi(
                f"Inspection-only: čtení kódu na main 9ac6c01, 6. 10. 2026 ({rcs}). Původní severity: {f['sev']}. Jistota: {cc}.",
                f"Inspection-only: code read on main 9ac6c01, 2026-10-06 ({ren}). Original severity: {f['sev']}. Confidence: {ce}.",
            ),
        ),
    ]
    trs = "".join(f'<tr><th scope="row">{a}</th><td>{b}</td></tr>' for a, b in rows)
    vcs, ven = VOTES[f["vote"]]
    return f"""
<section class="finding" id="{f["id"]}">
<h3><code>{f["id"]}</code> {bi(E(f["title"][0]), E(f["title"][1]))}<span class="td-badge{SEVMOD[f["sev"]]}">{f["sev"]}</span>{badge(f["status"])}</h3>
<p class="finding__meta"><span>{bi("Řešitel", "Assignee")}: {E(who(f))}</span><span>Issue: {issue_link(f)}</span><span>PR: {pr_links(f)}</span></p>
<table class="td-params"><tbody>{trs}</tbody></table>
<div class="vote"><strong>{bi("Hlas Zdeňka Šrotýře", "Vote by Zdeněk Šrotýř")}: {bi(vcs, ven)}</strong><p class="vote__c">{E(f["vote_comment"])}</p></div>
{question_box(f, False) if f["status"] == "needs-decision" else (note_box(f) if f["issue"] else "")}
<div class="explore">
<span class="explore__label">{bi("Doptat se AI:", "Ask your AI:")}</span>
<button type="button" class="btn copybtn" data-lang="cs">Prompt CS</button>
<button type="button" class="btn copybtn" data-lang="en">Prompt EN</button>
<p class="note" hidden></p>
</div>
<details class="prompt"><summary>{bi("Zobrazit text promptů", "Show the prompt text")}</summary>
<textarea readonly data-prompt="cs" aria-label="Prompt CS">{E(prompt(f, "cs"))}</textarea>
<textarea readonly data-prompt="en" aria-label="Prompt EN">{E(prompt(f, "en"))}</textarea>
</details>
</section>"""


def glossary(data):
    items = "".join(
        f"<dt>{bi(E(g['term'][0]), E(g['term'][1]))}</dt><dd>{bi(E(g['def'][0]), E(g['def'][1]))}</dd>"
        for g in data["glossary"]
    )
    return f'<dl class="glossary">{items}</dl>'


def fixed_table(data):
    trs = "".join(
        f"<tr><td>{E(x['finding'])}</td><td>{bi(E(x['fix'][0]), E(x['fix'][1]))}</td><td><code>{E(x['location'])}</code></td></tr>"
        for x in data["fixed"]
    )
    head = f"<tr><th>{bi('Původní nález', 'Original finding')}</th><th>{bi('Oprava', 'Fix')}</th><th>{bi('Kde', 'Location')}</th></tr>"
    return f'<div class="scroll"><table class="td-params"><thead>{head}</thead><tbody>{trs}</tbody></table></div>'


def lead_html(lead_cs, lead_en):
    def link(s):
        s = E(s)
        s = s.replace("sledovací issue 3554", f'<a href="{INDEX}">sledovací issue 3554</a>')
        s = s.replace("tracking issue 3554", f'<a href="{INDEX}">tracking issue 3554</a>')
        s = s.replace("skillu security-finding-fix", f'<a href="{SKILL}">skillu security-finding-fix</a>')
        return s.replace("security-finding-fix skill", f'<a href="{SKILL}">security-finding-fix skill</a>')

    return bip(link(lead_cs), link(lead_en))


def build_html(data, findings, counts, generated):
    title_cs, title_en, lead_cs, lead_en = texts(findings, counts, generated)
    nfixed = len(data["fixed"])
    body = [
        '<main class="page">',
        '<div class="topbar" role="group" aria-label="Language"><button type="button" class="btn langbtn" data-lang="cs" aria-pressed="true">CS</button><button type="button" class="btn langbtn" data-lang="en" aria-pressed="false">EN</button></div>',
        f"<h1>{bi(E(title_cs), E(title_en))}</h1>",
        f'<p class="meta">{bi(f"Vlastník: petr@keboola.com · Vygenerováno z GitHubu: {generated} UTC · Zdroj: issue 3554", f"Owner: petr@keboola.com · Generated from GitHub: {generated} UTC · Source: issue 3554")}</p>',
        lead_html(lead_cs, lead_en),
        f"<h2>{bi('Souhrn', 'Summary')}</h2>",
        bip(
            "Počet nálezů v jednotlivých stavech. Kliknutím na dlaždici vyfiltrujete tabulku.",
            "Findings per status. Click a tile to filter the table.",
        ),
        tiles(counts),
        f'<h2 id="table">{bi("Přehled nálezů", "Findings overview")}</h2>',
        filters(findings, counts),
        board(findings),
        f'<h2 id="questions">{bi("Otázky čekající na rozhodnutí", "Questions waiting for a decision")}</h2>',
        bip(
            "Nálezy se štítkem sr:needs-decision. Otázka je poslední komentář issue, který začíná „Decision needed:“.",
            'Findings labelled sr:needs-decision. The question is the issue\'s latest comment that starts with "Decision needed:".',
        ),
        questions(findings),
        f"<h2>{bi('Pojmy', 'Terms')}</h2>",
        glossary(data),
        f'<h2 id="findings">{bi("Nálezy", "Findings")}</h2>',
    ]
    for s in SEVS:
        group = [f for f in findings if f["sev"] == s]
        body.append(f"<h2>{s.capitalize()} ({len(group)})</h2>")
        body += [finding_html(f) for f in group]
    body += [
        f"<h2>{bi(f'Příloha: opravené nálezy ({nfixed})', f'Appendix: fixed findings ({nfixed})')}</h2>",
        bip(
            "Nálezy z původního review, které byly na main 9ac6c01 už opravené nebo přepracované (inspection-only).",
            "Findings from the original review that were already fixed or redesigned on main 9ac6c01 (inspection-only).",
        ),
        fixed_table(data),
        "</main>",
    ]
    starter = (HERE / "starter.html").read_text()
    starter = re.sub(
        r'<script src="/_static/chart\.umd\.min\.js"></script>.*?(?=</body>)', "", starter, flags=re.DOTALL
    )
    out = starter.replace("{{TITLE}}", E(title_cs + " / " + title_en)).replace("{{BODY}}", "\n".join(body) + JS)
    out = out.replace("</style>", CSS + "</style>", 1)
    return out.replace('<html lang="en">', '<html lang="cs" data-lang="cs">', 1)


def md_cell(s):
    return s.replace("\\", "\\\\").replace("|", "\\|").replace("\n", " ").replace("<", "&lt;")


def md_quote(s):
    return "\n".join("> " + line.replace("<", "&lt;") if line else ">" for line in s.splitlines())


def build_md(data, findings, counts, generated):
    title_cs, title_en, lead_cs, lead_en = texts(findings, counts, generated)
    L = [
        f"# {title_cs} / {title_en}",
        "",
        f"Vlastník / Owner: petr@keboola.com · Vygenerováno z GitHubu / Generated from GitHub: {generated} UTC · Zdroj / Source: [issue 3554]({INDEX})",
        "",
        lead_cs,
        "",
        lead_en,
        "",
        f"Postup / How to work: [security-finding-fix]({SKILL})",
        "",
        "## Souhrn / Summary",
        "",
        "| Stav / Status | Počet / Count |",
        "|---|---|",
    ]
    L += [f"| {cs} / {en} | {counts[k]} |" for k, cs, en, _ in STATUSES]
    L += [
        "",
        "## Přehled nálezů / Findings overview",
        "",
        "| ID | Severity | Nález / Finding | Hlas / Vote | Stav / Status | Řešitel / Assignee | Issue | PR |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for f in findings:
        issue = f"[#{f['issue']['number']}]({f['issue']['url']})" if f["issue"] else "–"
        prs = " ".join(f"[{pr_label(p)}]({p['url']})" for p in f["prs"]) or "–"
        L.append(
            f"| [{f['id']}](#{f['id'].lower()}) | {f['sev']} | {md_cell(f['title'][1])} / {md_cell(f['title'][0])} | {f['vote']} | "
            f"{ST[f['status']][1]} | {md_cell(who(f))} | {issue} | {prs} |"
        )
    L += ["", "## Otázky čekající na rozhodnutí / Questions waiting for a decision", ""]
    pending = [f for f in findings if f["status"] == "needs-decision"]
    if not pending:
        L += ["Žádný nález teď nečeká na rozhodnutí. / No finding is waiting for a decision right now."]
    for f in pending:
        issue = f"[#{f['issue']['number']}]({f['issue']['url']})"
        L += [f"### {f['id']}: {f['title'][0]} / {f['title'][1]}", ""]
        if f["question"]:
            q = f["question"]
            L += [
                f"Otázka od / Question from {q['author']} ({q['at'][:10]}), issue {issue}:",
                "",
                md_quote(q["body"].replace("<!-- cs -->", "---")),
                "",
            ]
        else:
            L += [
                f"Otázka zatím není v issue položená. / The question has not been posted on the issue yet: {issue}",
                "",
            ]
        L += [f"Kontext, hlas / Context, vote: {f['vote']}", "", md_quote(f["vote_comment"]), ""]
    L += ["## Pojmy / Terms", ""]
    L += [f"- **{g['term'][0]} / {g['term'][1]}**: {g['def'][0]} / {g['def'][1]}" for g in data["glossary"]]
    L += ["", "## Nálezy / Findings"]
    for s in SEVS:
        group = [f for f in findings if f["sev"] == s]
        L += ["", f"### {s.capitalize()} ({len(group)})"]
        for f in group:
            _, ce = conf(f)
            issue = f"[#{f['issue']['number']}]({f['issue']['url']})" if f["issue"] else "–"
            prs = " ".join(f"[{pr_label(p)}]({p['url']})" for p in f["prs"]) or "–"
            L += [
                "",
                f"#### {f['id']}: {f['title'][0]} / {f['title'][1]}",
                "",
                f"- Severity: {f['sev']} · Stav / Status: {ST[f['status']][0]} / {ST[f['status']][1]} · Řešitel / Assignee: {who(f)} · Issue: {issue} · PR: {prs}",
                f"- Kde / Location: `{f['loc']}` ({f['area']})",
                f"- Problém: {f['problem'][0]}",
                f"- Problem: {f['problem'][1]}",
                f"- Kdy to nastane: {f['when'][0]}",
                f"- When it happens: {f['when'][1]}",
                f"- Dopad: {f['impact'][0]}",
                f"- Impact: {f['impact'][1]}",
                f"- Návrh opravy: {f['fix'][0]}",
                f"- Proposed fix: {f['fix'][1]}",
                f"- Důkaz / Evidence: inspection-only, main 9ac6c01, 2026-10-06 ({REVIEW_ST[f['st']][1]}), confidence {ce}",
                f"- Hlas Zdeňka Šrotýře / Vote by Zdeněk Šrotýř: **{f['vote']}**",
                "",
                md_quote(f["vote_comment"]),
            ]
    L += [
        "",
        f"## Příloha: opravené nálezy / Appendix: fixed findings ({len(data['fixed'])})",
        "",
        "| Původní nález / Original finding | Oprava / Fix | Kde / Location |",
        "|---|---|---|",
    ]
    L += [
        f"| {md_cell(x['finding'])} | {md_cell(x['fix'][0])} / {md_cell(x['fix'][1])} | `{md_cell(x['location'])}` |"
        for x in data["fixed"]
    ]
    return "\n".join(L) + "\n"


def main():
    ap = argparse.ArgumentParser(
        description="Build the security review status dashboard from findings.json and live GitHub state."
    )
    ap.add_argument("--out", required=True, help="Directory for dashboard.html and dashboard.md")
    args = ap.parse_args()
    data = json.loads((HERE / "findings.json").read_text())
    findings = data["findings"]
    by_id, details, prs = load_github(findings)
    unknown = sorted(set(by_id) - {f["id"] for f in findings})
    if unknown:
        print(f"warning: issues for unknown findings ignored: {', '.join(unknown)}", file=sys.stderr)
    enrich(findings, by_id, details, prs)
    counts = {k: sum(1 for f in findings if f["status"] == k) for k, *_ in STATUSES}
    generated = datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%d %H:%M")
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "dashboard.html").write_text(build_html(data, findings, counts, generated))
    (out / "dashboard.md").write_text(build_md(data, findings, counts, generated))
    print(" ".join(f"{k}={v}" for k, v in counts.items()), file=sys.stderr)
    print(ARTIFACT_ID)


if __name__ == "__main__":
    main()
