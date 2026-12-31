"""Builds data/funds-index.json (mutual funds) and data/sif.json (SIFs) from AMFI's official data only.
Run:  python tools/build-fund-index.py      (re-run daily or weekly so NAVs, returns and new schemes stay current)
Mutual funds: every active Regular-plan scheme, its category / sector tags, and 1Y / 3Y / 5Y returns:
  start NAV = last NAV on or before (latest NAV date minus 12/36/60 months), at most 10 days earlier, else left empty;
  1Y = change over the year, 3Y and 5Y = CAGR. Nothing is estimated.
SIFs: every Regular-plan strategy with its full NAV history (AMFI SIF feed)."""
import csv, io, json, os, re, sys, time, urllib.parse, urllib.request
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
sys.stdout.reconfigure(encoding="utf-8")
os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
P = "https://portal.amfiindia.com/"; W = "https://www.amfiindia.com/api/"

def get(url, tries=5):
    for i in range(tries):
        try: return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=100).read().decode("utf-8", "ignore")
        except Exception as e: err = e; time.sleep(60 if '429' in str(e) else 1 + i)
    raise SystemExit(f"Could not download {url} ({err}); files not changed.")
sp = lambda s: re.sub(r"\s+", " ", s or "").strip()

# ---------- 1. AMFI daily NAV file + scheme master (the master has the full plan / option name) ----------
with ThreadPoolExecutor(3) as ex:
    f1, f2 = ex.submit(get, P + "spages/NAVAll.txt"), ex.submit(get, P + "DownloadSchemeData_Po.aspx?mf=0")
    text, master = f1.result(), f2.result()
full = {}
for r in csv.DictReader(io.StringIO(master)):
    r = {(k or "").strip(): v for k, v in r.items()}
    if str(r.get("Code", "")).strip().isdigit(): full[int(r["Code"])] = sp(r.get("Scheme NAV Name"))
rows, cat, house = [], "", ""
for line in text.splitlines():
    line = line.strip(); p = line.split(";")
    if len(p) >= 8 and p[0].isdigit():
        try: nav = float(p[6]); d = datetime.strptime(p[7].strip(), "%d-%b-%Y")
        except ValueError: continue
        rows.append(dict(code=int(p[0]), name=sp(p[3]), plan=sp(p[4]), opt=sp(p[5]), house=house, cat=cat, nav=nav, d=d))
    elif line and ";" not in line:
        if re.search(r"schemes?\s*\(", line, re.I): cat = line
        elif "mutual fund" in line.lower(): house = line
latest = Counter(r["d"] for r in rows).most_common(1)[0][0]

def usable(r):
    allname = " ".join([r["name"], r["plan"], r["opt"], full.get(r["code"], "")])
    if not latest - timedelta(days=15) <= r["d"] <= latest + timedelta(days=4) or r["nav"] <= 0: return False
    if re.search(r"\betf\b|exchange traded|\bbees\b", r["name"], re.I) and not re.search(r"\bfo[fh]\b|fund of fund|feeder", r["name"], re.I):
        r["plan"] = "" if r["plan"] == "Direct Plan" else r["plan"]        # ETFs have no Direct / Regular plans, but AMFI labels some "Direct"
    elif re.search(r"direct", " ".join([r["name"], r["plan"], r["opt"]]) if r["plan"] else allname, re.I): return False   # Regular plans only
    return not re.search(r"unclaimed|defunct|discontinued|\bSG ?\d\b|\(\s*segregated|segregated portfolio \d", allname, re.I)    # not open for investment
act = [r for r in rows if usable(r)]
for r in act:   # option: AMFI leaves it blank for many schemes, so read it from the scheme master
    src = r["opt"] or full.get(r["code"], "")
    r["idcw"] = bool(re.search(r"(dividend|idcw) option$", r["name"], re.I) or re.search(r"idcw|dividend(?! yield)|income distribution|payout|reinvest|bonus|donation", r["opt"] or re.sub(re.escape(r["name"]), "", src, flags=re.I), re.I))
    r["closed"] = bool(re.match(r"close|interval", r["cat"], re.I) or re.search(r"\bfmp\b|fixed maturity|fixed term plan", r["name"], re.I))
    if not r["opt"]: r["opt"] = "IDCW" if r["idcw"] else ("" if re.search(r"etf|exchange traded", r["name"], re.I) else "Growth")
    if re.fullmatch(r"cumulative", r["opt"], re.I): r["opt"] = "Growth"
# one main row per scheme: its Growth option (or its only option when there is no Growth one)
groups = defaultdict(list)
for r in act: groups[(r["house"], r["name"].lower())].append(r)
for g in groups.values():
    pick = [r for r in g if not r["idcw"]] or g
    if len(pick) > 1: pick = sorted(pick, key=lambda r: (r["plan"] != "Regular Plan", bool(re.search(r"institution|plan [a-d]\b|retail", r["opt"] + full.get(r["code"], ""), re.I)), r["code"]))
    for r in g: r["main"] = r is pick[0]

# ---------- 2. Categories ----------
SECT = [("bank", "Banking & financial", r"\bbank|\bbanks\b|financial|bfsi|insurance"), ("cap", "Capital markets", r"capital market"),
  ("pharma", "Pharma & healthcare", r"pharma|health|hospital|wellness"), ("it", "IT & technology", r"\bit\b|niftyit|technolog|\bteck\b|digital|internet"),
  ("auto", "Auto & EV", r"\bauto\b|automotive|\bev\b"), ("energy", "Energy & power", r"energy|power|oil & gas"),
  ("infra", "Infrastructure", r"infra|build india|t\.i\.g\.e\.r|railway"), ("defence", "Defence", r"defence"),
  ("metal", "Metals & commodities", r"\bmetal|commodit|resources|\bcomma\b"), ("realty", "Realty & housing", r"realty|reit|real estate|housing"),
  ("fmcg", "FMCG", r"fmcg"), ("chem", "Chemicals & cement", r"chemical|cement")]
THEME = [("cons", "Consumption", r"consumption|consumer"), ("mfg", "Manufacturing", r"manufactur"), ("psu", "PSU", r"\bpsu\b|\bpse\b|bharat 22"),
  ("cycle", "Business cycle", r"business cycle|sector rotation"), ("inno", "Innovation", r"innovati"), ("mnc", "MNC", r"\bmnc\b"),
  ("esg", "ESG & clean", r"\besg\b|clean environment"), ("ethical", "Ethical & Shariah", r"ethical|shariah"), ("quant", "Quant & factor", r"\bquant\b|quantamental|momentum|quality|factor|minimum variance"),
  ("special", "Special opportunities", r"special opportunit|india opportunities|pioneer"), ("group", "Business groups", r"conglomerate|business groups"),
  ("transport", "Transport & logistics", r"transport|logistic"), ("rural", "Rural", r"rural"), ("tour", "Tourism", r"tourism"),
  ("serv", "Services & exports", r"(?<!financial )services(?! fund of)(?!.*bank)|export"), ("ipo", "New listings (IPO)", r"\bipo\b"), ("digital", "Digital & internet", r"digital|internet")]
EQ = [("large", "Large cap", r"- large cap"), ("lm", "Large & mid cap", r"large & mid"), ("mid", "Mid cap", r"- mid cap"), ("small", "Small cap", r"- small cap"), ("multi", "Multi cap", r"multi cap"),
  ("flexi", "Flexi cap", r"flexi cap"), ("focus", "Focused", r"focused"), ("value", "Value & contra", r"value|contra"), ("dy", "Dividend yield", r"dividend yield"), ("elss", "ELSS tax saver", r"elss")]
HY = [("agg", "Aggressive hybrid", r"aggressive hybrid"), ("baf", "Balanced advantage", r"balanced advantage|dynamic asset"), ("multiasset", "Multi asset", r"multi[- ]asset"), ("arb", "Arbitrage", r"arbitrage"),
  ("eqs", "Equity savings", r"equity savings"), ("cons_h", "Conservative hybrid", r"conservative hybrid"), ("bal", "Balanced hybrid", r"balanced hybrid"), ("hidx", "Equity + debt index", r"plus.*g-?sec")]
DE = [("ust", "Ultra short", r"ultra short|low duration"), ("st", "Short term", r"- short (term|duration)"), ("med", "Medium & long term", r"medium|long (term|duration)"), ("corp", "Corporate bond", r"corporate bond"),
  ("psub", "Banking & PSU", r"banking and psu"), ("gilt", "Gilt", r"gilt fund"), ("cr", "Credit risk", r"credit risk"), ("dyn", "Dynamic bond", r"dynamic (term|bond)"), ("float", "Floating rate", r"float")]
LQ = [("liq", "Liquid", r"liquid"), ("ovn", "Overnight", r"overnight|1d rate"), ("mm", "Money market", r"money market")]
IX = [("n50", "Nifty 50 & Sensex", r"(nifty ?50|sensex)( plan)?( etf| exchange traded fund)?( index)?( fund)?-?$|^nifty index fund$|elss tax saver nifty 50"), ("next", "Next 50 & 100", r"next (50|30)|nifty 100 (index|etf)|bse 100 etf"),
  ("broad", "Total market & 500", r"(nifty|bse) ?(200|500|1000)( multicap 50:25:25)? (index|etf|exchange)|total market|msci india etf|multicap 50:25:25"), ("midx", "Mid & large-mid cap", r"mid ?cap ?(50|100|150|400|250)? (index|etf)|large ?mid ?cap ?250 (index|etf)|midsmallcap 400 index|midcap select"),
  ("smidx", "Small & micro cap", r"(small|micro) ?cap ?(50|250) (index|etf)"), ("eqw", "Equal weight", r"equal weight"), ("fac", "Factor & strategy", r"momentum|quality|low[- ]*volatility|\balpha\b|value|dividend|sector leaders|growth sectors|flexicap")]
DEBT = r"\bsdl\b|gilt|g-?sec|\bbonds?\b|\bdebt\b|liquid|1d rate|treasury|crisil"
INTL = r"nasdaq|s&p 500|nyse|hang seng|\bus\b|u\. ?s\.|global|japan|taiwan|asian?\b|china|international|developed (world|market)|europe|asean|emerging market|brazil|overseas|offshore|off-shore|\baqua\b|strategic metal"
BRAND = r"^(quant|bank of india|the wealth company|quantum|mirae asset|bajaj finserv|jioblackrock)\s+"

def classify(r):
    n = re.sub(BRAND, "", re.sub(r"\s*\([^)]*\)?", "", r["name"]).lower()).strip()
    n = re.sub(r"^(aditya birla sun life|axis|angel one|bandhan|baroda bnp paribas|canara robeco|choice|dsp|edelweiss|franklin india|groww|hdfc|hsbc|icici prudential|invesco india|kotak|lic mf|mahindra ?manulife|motilal oswal|navi|nippon india|pgim india|sbi|shriram|sundaram|tata|taurus|union|uti|whiteoak capital|360 one)\s*-?\s*", "", n)
    n = re.sub(r"^(index fund - )", "", n)
    n = re.sub(r"^etf (.*)$", r"\1 etf", re.sub(r"\s*\bjunior\b|\s*\bbees\b", " etf" if not re.search(r"\betf\b", n) else "", n)).strip()
    c = re.sub(r"^[^(]*\((.*)\)$", r"\1", r["cat"]).lower(); cn = c + " | " + n
    has = lambda rx, s=n: bool(re.search(rx, s))
    first = lambda T, s: [k for k, _, rx in T if re.search(rx, s)][:1]
    fof = "fof" in c or "fund of fund" in c or "investing overseas" in c and "etf" not in c or has(r"\bfof\b|fund of funds?|fund$") and "fof" in c
    etf = not fof and has(r"\betf\b|exchange traded|\bbees\b")
    kind = "F" if fof else "E" if etf else "I" if "index fund" in c or has(r"index (fund|- )") else "A"
    g, t = [], []
    if has(r"\bgold\b|\bsilver\b") and not has(r"mining|multi"): return kind, ["gold"], (["gold_"] if has("gold") else []) + (["silver_"] if has("silver") else [])
    if re.search(r"solution|children|life cycle", c): return kind, ["retire"], ["child"] if "child" in cn else ["life"] if "life cycle" in c else ["ret"]
    if "overseas" in c or (has(INTL) and not has("world healthcare")): return kind, ["intl"] + (["index"] if kind in "IE" else []), []
    if re.search(r"liquid|overnight|money market", c) or kind == "E" and has(r"liquid|1d rate"): return kind, ["liquid"], first(LQ, c if kind == "A" else n) or first(LQ, cn)
    if "hybrid" in c or (kind == "F" and has(r"hybrid|multi[- ]?asset|asset allocat|arbitrage")) or (kind in "IE" and has(r"plus.*g-?sec") and has(r"momentum|midcap")):
        return kind, ["hybrid"] + (["index"] if kind in "IE" else []), first(HY, n if kind in "FIE" else c)
    if (kind in "IEF" and has(DEBT)) or re.match(r"income|debt", c) or "debt" in c.split(" - ")[0]:
        return kind, ["debt"] + (["index"] if kind in "IE" else []), ["didx"] if kind in "IE" else first(DE, c + (" - " if kind == "A" else "")) or ["od"]
    s = [k for k, _, rx in SECT if has(rx)]; th = [k for k, _, rx in THEME if has(rx) and (k != "quant" or "themat" in c)]
    if "cap" in s and not has("insurance"): s = ["cap"]
    themed = "themat" in c or "sectoral" in c
    if kind == "A" and not themed: s, th = [], []                       # e.g. "… Opportunities" large caps
    if s: g.append("sectoral")
    if th: g.append("thematic")
    if kind == "F" and not s and not th and has(r"\bnifty|\bbse\b|sensex"): return kind, ["index"], first(IX, n) or ["oidx"]
    if themed and not s and not th: g.append("thematic"); th = ["other"]
    t = s + th
    if kind in "IE": g.append("index"); t = t or first(IX, n) or ["oidx"]
    elif not g: g.append("equity"); t = first(EQ, c) or ["oeq"]
    return kind, g, t
for r in act: r["kind"], r["grp"], r["tags"] = classify(r)

# ---------- 3. Returns from AMFI's NAV history ----------
def minus_months(d, n):  # same as JavaScript setMonth(month - n)
    y, m = divmod(d.year * 12 + d.month - 1 - n, 12)
    return datetime(y, m + 1, 1) + timedelta(days=d.day - 1)
want = {r["code"] for r in act}
def piece(job):
    n, hi = job; lo = hi - timedelta(days=6); out = []
    for line in get(f"{P}DownloadNAVHistoryReport_Po.aspx?frmdt={lo:%d-%b-%Y}&todt={hi:%d-%b-%Y}").splitlines():
        p = line.split(";")
        if len(p) >= 8 and p[0].strip().isdigit() and int(p[0]) in want:
            try: out.append((n, int(p[0]), datetime.strptime(p[7].strip(), "%d-%b-%Y"), float(p[6])))
            except ValueError: pass
    if not out: raise SystemExit(f"AMFI history {lo:%d %b %Y} to {hi:%d %b %Y} came back empty; files not changed.")
    return out
jobs = [(n, minus_months(latest + timedelta(days=4), n) - timedelta(days=7 * k)) for n in (12, 36, 60) for k in (0, 1, 2)]
hist = defaultdict(list)
with ThreadPoolExecutor(3) as ex:
    for out in ex.map(piece, jobs):
        for n, code, d, v in out:
            if v > 0: hist[code, n].append((d, v))
for r in act:
    r["ret"] = []
    for n in (12, 36, 60):
        t = minus_months(r["d"], n); past = [x for x in hist.get((r["code"], n), []) if t - timedelta(days=10) <= x[0] <= t]
        q = r["nav"] / max(past)[1] if past else None
        r["ret"].append(None if q is None or r["idcw"] else round((q - 1) * 100 if n == 12 else (q ** (12 / n) - 1) * 100, 2))
# Unit splits (e.g. 1 ETF unit became 10): older NAVs are divided by the split factor so the return is real. List made by tools/find-splits.py
splits = json.load(open("tools/nav-splits.json")) if os.path.exists("tools/nav-splits.json") else {}
for r in act:
    for i, n in enumerate((12, 36, 60)):
        v = r["ret"][i]
        if v is None: continue
        t = minus_months(r["d"], n); past = max(x for x in hist[r["code"], n] if t - timedelta(days=10) <= x[0] <= t); q = r["nav"] / past[1]
        for d, f in splits.get(str(r["code"]), []):
            if past[0] < datetime.strptime(d, "%Y-%m-%d") <= r["d"]: q *= f
        v = r["ret"][i] = round((q - 1) * 100 if n == 12 else (q ** (12 / n) - 1) * 100, 2)
        if abs(v) < 0.05 and "liquid" in r["grp"]: r["ret"][i] = None   # daily-payout ETF: NAV stays flat, income is paid out, so NAV change is not the return
        if v < (-45 if n == 12 else -20):   # not a market move: probably a new unit split, so show no figure rather than a wrong one
            r["ret"][i] = None; print(f"WARNING {r['code']} {r['name']}: {n // 12}Y return {v}% left out. Run tools/find-splits.py, then this again.")

houses, cats, plans, opts = (sorted({r[k] for r in act}) for k in ("house", "cat", "plan", "opt"))
act.sort(key=lambda r: (r["name"].lower(), r["code"]))
lab = lambda T: [[k, l] for k, l, _ in T]
idx = {"source": "AMFI NAVAll.txt, scheme master and NAV history", "asOf": latest.strftime("%Y-%m-%d"), "houses": houses, "cats": cats, "plans": plans, "opts": opts,
  "row": "code,name,plan,opt,house,cat,nav,main,closed,kind,groups,tags,1Y,3Y,5Y,daysBeforeAsOf",
  "subs": {"equity": lab(EQ) + [["oeq", "Others"]], "hybrid": lab(HY), "debt": lab(DE) + [["didx", "Debt index"], ["od", "Others"]], "liquid": lab(LQ), "index": lab(IX) + [["didx", "Debt index"], ["oidx", "Others"]],
           "sectoral": lab(SECT), "thematic": lab(THEME) + [["other", "Others"]], "gold": [["gold_", "Gold"], ["silver_", "Silver"]], "retire": [["ret", "Retirement"], ["child", "Children's"], ["life", "Life cycle"]]},
  "s": [[r["code"], r["name"], plans.index(r["plan"]), opts.index(r["opt"]), houses.index(r["house"]), cats.index(r["cat"]), r["nav"], int(r["main"]), int(r["closed"]), r["kind"], r["grp"], r["tags"], *r["ret"], (latest - r["d"]).days] for r in act]}

def save(path, obj):
    with open(path, "w", encoding="utf-8") as f: json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
if len(act) < 3000: raise SystemExit(f"Too few schemes ({len(act)}); files not changed.")
save("data/funds-index.json", idx)
main = [r for r in act if r["main"]]
print(f"{len(act)} rows, {len(main)} schemes, {len(houses)} fund houses, NAV date {latest:%d %b %Y}; returns 1Y/3Y/5Y: {[sum(r['ret'][i] is not None for r in main) for i in range(3)]}", flush=True)

if "--funds" in sys.argv: sys.exit()

# ---------- 4. SIFs (AMFI allows only a few history requests a minute, so history already fetched is kept and topped up) ----------
CACHE = "tools/sif-history.json"
cache = json.load(open(CACHE, encoding="utf-8")) if os.path.exists(CACHE) else {}
feed = json.loads(get(W + "sif-latest-nav")); mf = {str(x["mfId"]): sp(x["mfName"]) for x in json.loads(get(W + "populate-mf"))}
flat = [s for t in feed["data"] for c in t["categories"] for g in c["groups"] for s in g["schemes"]]
sifs = []
for s in flat:
    nm = sp(s["NavName"])
    if re.search(r"direct", nm, re.I): continue
    idcw = bool(re.search(r"idcw|income distribution|dividend", nm + " " + (s["Option"] or ""), re.I))
    if idcw: continue
    base = re.sub(r"\s*-?\s*(regular ?plan|regular|growth option|growth)\b", "", nm, flags=re.I).strip(" -")
    base = base.replace("Actice", "Active")
    sifs.append(dict(id=s["Sd_Id"], name=base, brand=re.sub(r"(sif) SIF$", r"\1", sp(s["SIFName"]), flags=re.I), house=mf.get(str(s["sifId"]), ""), cat=s["category"].split(" - ")[-1], group=s["category"].split(" Investment")[0].replace(" Oriented", ""), type=s["type"], isin=s["ISINPO"], nav=s["NetAssetValue"], date=datetime.strptime(s["Date"], "%d-%b-%Y").strftime("%Y-%m-%d")))
def sif_hist(s):
    old = cache.get(s["id"], [])
    if old and old[-1][0] >= s["date"]: return old
    if old and (datetime.strptime(s["date"], "%Y-%m-%d") - datetime.strptime(old[-1][0], "%Y-%m-%d")).days == 1: new = {s["date"]: s["nav"]}   # today's NAV is in the daily feed
    else:
        q = urllib.parse.urlencode(dict(query_type="historical_period", from_date=old[-1][0] if old else "2025-04-01", to_date=latest.strftime("%Y-%m-%d"), sd_id=s["id"]))
        j = json.loads(get(W + "sif-nav-history?" + q)); time.sleep(4)
        new = {x["date"]: float(x["nav"]) for g in j["data"]["nav_groups"] for x in g["historical_records"] if float(x["nav"] or 0) > 0}
    cache[s["id"]] = sorted({**dict(old), **new}.items())
    save(CACHE, cache); print("SIF history", s["id"], len(cache[s["id"]]), flush=True)
    return cache[s["id"]]
hs = [list(sif_hist(s)) for s in sifs]
for s, h in zip(sifs, hs):
    if not h or h[-1][0] < s["date"]: h.append((s["date"], s["nav"]))
    s["h"] = h; pts = [(datetime.strptime(d, "%Y-%m-%d"), v) for d, v in h]; end, v1 = pts[-1]
    for k, n in (("r6m", 6), ("r1y", 12)):
        t = minus_months(end, n); past = [x for x in pts if t - timedelta(days=10) <= x[0] <= t]
        s[k] = round((v1 / past[-1][1] - 1) * 100, 2) if past else None
    s["since"], s["rs"] = h[0][0], round((v1 / h[0][1] - 1) * 100, 2) or 0.0
sifs.sort(key=lambda s: s["name"].lower())
if len(sifs) < 20: raise SystemExit(f"Too few SIFs ({len(sifs)}); data/sif.json not changed.")
save("data/sif.json", {"source": "AMFI SIF NAV", "asOf": max(s["date"] for s in sifs), "s": sifs})
print(f"{len(sifs)} SIFs; {os.path.getsize('data/funds-index.json')//1024} + {os.path.getsize('data/sif.json')//1024} KB")
