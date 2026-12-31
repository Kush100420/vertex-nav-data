"""Regular update. Run:  python tools/update-data.py
Uses AMFI's official data only and refreshes:
  data/funds-index.json (list, latest NAVs, returns), data/sif.json (SIFs), data/nav-new/00..99.json (NAVs since the stored history, by last two digits of the scheme code).
The big history in data/nav is not touched. If anything fails or looks wrong, the old files are put back."""
import json, os, shutil, subprocess, sys, tempfile, time, urllib.request
from datetime import date, datetime, timedelta
os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
BASE = date(2026, 12, 31); START = BASE - timedelta(days=12); N = "data/nav-new"; LISTS = ["data/funds-index.json", "data/sif.json"]
load = lambda p: json.load(open(p, encoding="utf-8"))
os.environ["PYTHONUTF8"] = "1"
def fetch(a, b):
    url = f"https://portal.amfiindia.com/DownloadNAVHistoryReport_Po.aspx?frmdt={a:%d-%b-%Y}&todt={b:%d-%b-%Y}"
    for t in range(5):
        try:
            out = []
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=180) as r:
                if b"Scheme Code" not in r.readline(): raise ValueError("unexpected answer from AMFI")
                for line in r:
                    p = line.split(b";")
                    if len(p) >= 8 and p[0].strip().isdigit():
                        try: v = float(p[6]); d = datetime.strptime(p[7].strip().decode(), "%d-%b-%Y").date()
                        except ValueError: continue
                        if v > 0: out.append((p[0].strip().decode(), d.isoformat(), v))
            return out
        except Exception as e: err = e; time.sleep(5 * (t + 1))
    raise RuntimeError(f"AMFI history {a} to {b}: {err}")
def main():
    before = load(LISTS[0])["asOf"]
    subprocess.run([sys.executable, "tools/build-fund-index.py"], check=True)
    idx = load(LISTS[0]); asof = idx["asOf"]
    if asof < before: raise RuntimeError(f"AMFI's latest date went backwards ({before} to {asof})")
    old = {}
    if os.path.isdir(N):
        for f in os.listdir(N): old.update(load(f"{N}/{f}"))
    a = max(START, date.fromisoformat(before) - timedelta(days=12)) if old else START
    end = max(date.today(), date.fromisoformat(asof)); got = {}
    while a <= end:
        b = min(a + timedelta(days=29), end)
        for c, d, v in fetch(a, b): got.setdefault(c, {})[d] = v
        a = b + timedelta(days=1)
    shards = [{} for _ in range(100)]; bad = []; have = 0
    for r in idx["s"]:
        c = str(r[0]); pts = {**dict(old.get(c, [])), **got.get(c, {})}
        day = (date.fromisoformat(asof) - timedelta(days=r[15])).isoformat()
        if pts.get(day, r[6]) != r[6]: bad.append(c)      # history and daily file must agree
        pts[day] = r[6]; have += c in got
        shards[int(c) % 100][c] = sorted(pts.items())
    if have < 0.95 * len(idx["s"]): raise RuntimeError(f"only {have} of {len(idx['s'])} schemes came back")
    if len(bad) > 20: raise RuntimeError(f"{len(bad)} schemes differ between AMFI's two files, e.g. {bad[:5]}")
    shutil.rmtree(N, ignore_errors=True); os.makedirs(N)
    for i, s in enumerate(shards): json.dump(s, open(f"{N}/{i:02d}.json", "w"), separators=(",", ":"))
    print(f"Updated to {asof}: {len(idx['s'])} plans, {have} with fresh NAVs, differences {bad}")
with tempfile.TemporaryDirectory() as T:
    for f in LISTS: shutil.copy(f, T)
    if os.path.isdir(N): shutil.copytree(N, T + "/new")
    try: main()
    except BaseException as e:
        for f in LISTS: shutil.copy(T + "/" + os.path.basename(f), f)
        if os.path.isdir(T + "/new"): shutil.rmtree(N, ignore_errors=True); shutil.copytree(T + "/new", N)
        print("NOT UPDATED, old data kept:", repr(e), flush=True); sys.exit(1)
