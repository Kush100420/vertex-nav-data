"""Builds data/nfo.json: new fund offers (NFOs) that are open or announced. Official AMFI sources only.
Open NFOs:      AMFI's NFO listing (dates, category, minimum amount).
Upcoming NFOs:  the final scheme information document (SID) filed on AMFI before opening. Name and dates are used only when they
                are completely clear; anything doubtful is left out, never guessed. Once AMFI lists the NFO, its listing replaces this.
tools/nfo-sids.json remembers what was read from each SID, so only new or changed documents are downloaded."""
import html, io, json, logging, os, re, sys, time, unicodedata, urllib.error, urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
import pypdf
logging.disable(logging.CRITICAL); sys.stdout.reconfigure(encoding="utf-8")
os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
P = "https://portal.amfiindia.com/"; STATE = "tools/nfo-sids.json"; OUT = "data/nfo.json"; VERSION = 3
today = (datetime.now(timezone.utc) + timedelta(hours=5, minutes=30)).date()
sp = lambda s: re.sub(r"\s+", " ", html.unescape(s or "")).strip()
def ask(url, method="GET"):
    for t in range(4):
        try:
            r = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}, method=method), timeout=60)
            return r.read(), r.headers.get("Last-Modified", "")
        except urllib.error.HTTPError as e:
            if e.code == 404: return None, ""
            err = e
        except Exception as e: err = e
        time.sleep(3 * (t + 1))
    raise RuntimeError(f"{url}: {err}")

# ---------- 1. Open NFOs: AMFI's listing ----------
def listed():
    feed = json.loads(ask("https://www.amfiindia.com/api/new-fund-offer")[0])
    if "NewFundOffer" not in feed: raise RuntimeError("AMFI's NFO list has changed format")
    return [x for g in feed["NewFundOffer"] for x in g["items"]]
def details(x):
    page = ask(f"{P}nfo.aspx?intId={x['Scheme_Id']}")[0].decode("utf-8", "ignore")
    t = [sp(v) for v in re.sub(r"<[^>]+>", "\n", re.sub(r"(?s)<(script|style).*?</\1>", "", page)).split("\n")]; t = [v for v in t if v]
    labels = {"Mutual Fund", "Scheme Name", "Objective of Scheme", "Scheme Type", "Scheme Category", "New Fund Launch Date", "New Fund Earliest Closure Date",
              "New Fund Offer Closure Date", "Indicate Load Separately", "Offer Price (Rs.)", "Minimum Subscription Amount", "For Further Details Please Visit Website"}
    def val(k):
        i = len(t) - 1 - t[::-1].index(k) if k in t else -1
        return t[i + 1] if 0 <= i < len(t) - 1 and t[i + 1] not in labels else ""
    day = lambda s: datetime.strptime(s, "%d-%b-%Y").date()
    return dict(id=x["Scheme_Id"], name=sp(x["SchemeName"]), house=sp(x["MutualFund"]), cat=val("Scheme Category").split(" - ")[-1],
                open=day(val("New Fund Launch Date")).isoformat(), close=day(val("New Fund Offer Closure Date")).isoformat(), src="amfi")

# ---------- 2. Upcoming NFOs: scheme information documents ----------
D = r"((?:(?:mon|tues|wednes|thurs|fri|satur|sun)day,?\s*)?(?:[a-z]{3,9}\.?\s*\d{1,2}\s*(?:st|nd|rd|th)?\s*,?\s*\d{4}|\d{1,2}\s*(?:st|nd|rd|th)?\s*[a-z]{3,9}\.?\s*,?\s*\d{4}|\d{1,2}[./-]\d{1,2}[./-]\d{4}))"
LEAD = r"(?:new fund offer|nfo)\s*(?:period)?\s*(?:\(nfo\))?\s*"
def to_day(s):
    s = re.sub(r"^\w+day,?\s*", "", s.lower()); s = re.sub(r"(\d)\s*(st|nd|rd|th)\b", r"\1", s); n = [int(v) for v in re.findall(r"\d+", s)]; w = re.search(r"[a-z]{3}", s)
    try:
        if w: return date(n[1], "jan feb mar apr may jun jul aug sep oct nov dec".split().index(w.group()) + 1, n[0])
        return date(n[2], n[1], n[0])       # Indian order: day/month/year
    except (ValueError, IndexError): return None
def read_sid(pdf, houses):
    pages = pypdf.PdfReader(io.BytesIO(pdf)).pages
    text = sp(unicodedata.normalize("NFKC", "\n".join((p.extract_text() or "") for p in pages[:9])))
    if not re.search(r"scheme information document", text, re.I): return None, "not a scheme document"
    dates = {}
    for k, word in (("open", r"(?:opens?|open date)"), ("close", r"(?:closes?|close date)")):
        found = {to_day(m) for m in re.findall(LEAD + word + r"\s*(?:on)?\s*[:\-–\s]{0,6}" + D, text, re.I)}
        if len(found) != 1 or None in found: return None, f"{k} date not clear"
        dates[k] = found.pop()
    if not timedelta(0) <= dates["close"] - dates["open"] <= timedelta(days=16): return None, "dates do not fit together"
    names = [sp(n).strip(" :-–") for n in re.findall(r"name of (?:the )?scheme\s*(?::|-|–)?\s*(.{6,110}?)\s*(?:\((?:an?|the|scheme|nse|bse)\b|\bII\b|\bB\.|\b2\.|category of|scheme code|scheme type|scheme details|type of)", text, re.I)]
    end = r"(fund|etf|fof|plan|scheme [a-z]|series [a-z0-9]+|\(\d+ days\))$"
    flat = lambda v: re.sub(r"[\s\-–—]+", "", v.lower())
    good = lambda ns: [n for n in ns if re.search(end, n, re.I) and flat(text).count(flat(n)) >= 2]
    names = good(names) or good([sp(n) for n in re.findall(r"scheme information document\s+(?:section\s*[-–]?\s*i\s+)?([a-z].{6,100}?)\s*\(an? (?:open|close)", text, re.I)])
    if not names or len({n.lower() for n in names}) != 1: return None, f"scheme name not clear {names[:3]}"
    name = names[0]; brand = lambda h: re.sub(r"\s*mutual fund$", "", h, flags=re.I).lower()
    same = [h for h in houses if h.lower().split()[0] == name.lower().split()[0]]       # fund house: from the scheme's own name
    if len(same) > 1: same = [h for h in same if name.lower().startswith(brand(h))]
    if len(same) != 1: return None, "fund house not clear"
    said = re.search(r"name of (?:the )?mutual fund\s*:?\s*(.{3,45}?) mutual fund\b", text, re.I)     # and the document must not say otherwise
    if said and any(h.lower().startswith(said.group(1).lower() + " mutual") for h in houses if h != same[0]): return None, "fund house not clear"
    house = same[0]
    return dict(name=name, house=house, open=dates["open"].isoformat(), close=dates["close"].isoformat()), ""

def main():
    houses = json.load(open("data/funds-index.json", encoding="utf-8"))["houses"]
    now = listed(); now = [details(x) for x in now]
    state = json.load(open(STATE, encoding="utf-8")) if os.path.exists(STATE) else {}
    if state.get("version") != VERSION: state = {"version": VERSION, "sids": {}}
    sids = state["sids"]; known = [int(i) for i in sids] + [x["id"] for x in now]
    if not known: raise RuntimeError("no starting point for scheme documents")
    top = max(known)
    def look(i):
        mod = ask(f"{P}spages/{i}.pdf", "HEAD")
        if mod[0] is None: return i, None
        old = sids.get(str(i))
        if old and old["mod"] == mod[1]: return i, old
        pdf = ask(f"{P}spages/{i}.pdf")[0]
        try: got, why = read_sid(pdf, houses) if pdf and pdf[:4] == b"%PDF" else (None, "not a PDF")
        except Exception as e: got, why = None, f"could not be read ({type(e).__name__})"
        return i, dict(mod=mod[1], **({"nfo": got} if got else {"skipped": why}))
    with ThreadPoolExecutor(4) as ex: res = dict(ex.map(look, range(top - 45, top + 25)))
    state["sids"] = {str(i): r for i, r in sorted(res.items()) if r}
    ids = {x["id"] for x in now}; items = list(now)
    for x in items:     # AMFI types some names in capitals; use the document's spelling when it is the same name
        n = (state["sids"].get(str(x["id"]), {}).get("nfo") or {}).get("name", "")
        if n.lower() == x["name"].lower(): x["name"] = n
    for i, r in state["sids"].items():
        x = r.get("nfo")
        if not x or int(i) in ids: continue
        if date.fromisoformat(x["open"]) < today - timedelta(days=1): continue      # should be on AMFI's list by now: postponed or withdrawn
        items.append(dict(id=int(i), **x, cat="", src="sid"))
    items = [x for x in items if x["close"] >= today.isoformat()]
    items.sort(key=lambda x: (x["open"], x["close"], x["name"].lower()))
    for path, obj in ((OUT, {"source": "AMFI NFO list and scheme information documents", "asOf": today.isoformat(), "s": items}), (STATE, state)):
        with open(path + ".part", "w", encoding="utf-8") as f: json.dump(obj, f, ensure_ascii=False, indent=1)
        os.replace(path + ".part", path)
    for i, r in state["sids"].items(): print(i, r.get("nfo") or "- " + r["skipped"])
    print("\nNFO list:"); [print(x) for x in items]
if __name__ == "__main__": main()
