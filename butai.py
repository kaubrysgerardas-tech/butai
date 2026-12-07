#!/usr/bin/env python3
"""Butų paieška Vilniuje – veikia GitHub Actions (arba Mac'e).

Renka skelbimus iš skelbiu, domoplius, alio, kampas ir capital,
parsisiunčia nuotraukas, atnaujina GitHub Pages puslapį ir siunčia
santrauką Aistei per Messenger.

Paleidimas:
  python3 butai.py            – įprastas paleidimas (paleidžia launchd kas 2 val.)
  python3 butai.py --login    – atidaro naršyklę prisijungti prie Messenger (vieną kartą)
  python3 butai.py --no-send  – viskas, tik be Messenger žinutės
  python3 butai.py --test-send – tik išsiunčia žinutę (patikrinti Messenger)
"""
import io, json, math, os, re, subprocess, sys, time, traceback
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CI = bool(os.environ.get("BUTAI_CI"))          # GitHub Actions: repozitorija = svetainė
SITE = ROOT if CI else ROOT / "site"
PH = SITE / "ph"
DATA = (ROOT if CI else ROOT) / "data" / "listings.json"
LOG = ROOT / "logs"
PROFILE = Path("/tmp/butai-profile") if CI else ROOT / "profile"
CFG = json.loads((ROOT / "config.json").read_text())

for p in (SITE, PH, DATA.parent, LOG):
    p.mkdir(parents=True, exist_ok=True)

try:
    from zoneinfo import ZoneInfo
    NOW = datetime.now(ZoneInfo("Europe/Vilnius")).replace(tzinfo=None)
except Exception:
    NOW = datetime.now()
T = NOW.strftime("%Y-%m-%dT%H:%M")
TODAY = NOW.strftime("%Y-%m-%d")

def log(*a):
    s = " ".join(str(x) for x in a)
    print(s, flush=True)
    with open(LOG / f"{TODAY}.log", "a") as f:
        f.write(f"{NOW:%H:%M} {s}\n")

# ---------------------------------------------------------------- parsing helpers
DISTRICTS = ["Antakalnis","Antavilis","Aukštieji Paneriai","Bajorai","Baltupiai","Buivydiškės","Burbiškės","Fabijoniškės","Filaretai","Gariūnai","Grigiškės","Jeruzalė","Justiniškės","Karoliniškės","Kirtimai","Lazdynai","Lazdynėliai","Markučiai","Naujamiestis","Naujininkai","Naujoji Vilnia","Paneriai","Pašilaičiai","Pavilnys","Pilaitė","Rasos","Santariškės","Senamiestis","Šeškinė","Šiaurės miestelis","Šnipiškės","Tarandė","Užupis","Verkiai","Vilkpėdė","Viršuliškės","Visoriai","Žemieji Paneriai","Žirmūnai","Žvėrynas","Valakampiai","Trakų Vokė","Bajorai","Pagiriai","Avižieniai","Didieji Gulbinai"]
DLOC = {"seskineje":"Šeškinė","zirmunuose":"Žirmūnai","pilaiteje":"Pilaitė","antakalnyje":"Antakalnis","baltupiuose":"Baltupiai","fabijoniskese":"Fabijoniškės","karoliniskese":"Karoliniškės","virsuliskese":"Viršuliškės","naujininkuose":"Naujininkai","pasilaiciuose":"Pašilaičiai","justiniskese":"Justiniškės","lazdynuose":"Lazdynai","jeruzaleje":"Jeruzalė","snipiskese":"Šnipiškės","santariskese":"Santariškės","naujamiestyje":"Naujamiestis","senamiestyje":"Senamiestis","siaures-miestelyje":"Šiaurės miestelis","zveryne":"Žvėrynas","uzupyje":"Užupis","vilkpedeje":"Vilkpėdė","naujojoje-vilnioje":"Naujoji Vilnia"}

def fnum(s):
    if s is None: return None
    s = str(s).replace("\xa0", " ").replace(" ", "").replace(",", ".")
    m = re.search(r"\d+(?:\.\d+)?", s)
    return float(m.group()) if m else None

def parse_card(t):
    """Iš kortelės teksto ištraukia kainą, plotą, kambarius, aukštą, metus, adresą."""
    t = t.replace("\xa0", " ")
    t = re.sub(r"(\d)\s*m2\b", r"\1 m²", t).replace("€/m2", "€/m²")
    o = {}
    m = re.search(r"(\d[\d ]{3,})\s*€(?!\s*/)", t)
    if m: o["price"] = int(m.group(1).replace(" ", ""))
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*m²(?!\))", re.sub(r"\d[\d ,.]*\s*€/m²", "", t))
    if m: o["area"] = float(m.group(1).replace(",", "."))
    m = re.search(r"(\d)\s*(?:kamb|kmb|k\.)", t)
    if m: o["rooms"] = int(m.group(1))
    m = re.search(r"(\d{1,2})\s*/\s*(\d{1,2})\s*a", t)
    if m: o["floor"], o["floors"] = int(m.group(1)), int(m.group(2))
    else:
        m = re.search(r"(\d{1,2})\s*aukštas", t)
        if m: o["floor"] = int(m.group(1))
    m = re.search(r"\b(1[89]\d\d|20[0-3]\d)\s*(?:m\.|metai)", t)
    if m: o["year"] = int(m.group(1))
    for d in sorted(DISTRICTS, key=len, reverse=True):
        if re.search(r"\b" + d + r"\b", t):
            o["district"] = d; break
    m = re.search(r"((?:[A-ZĄČĘĖĮŠŲŪŽ]\.\s*)?[A-ZĄČĘĖĮŠŲŪŽ][\wąčęėįšųūž.\- ]{1,40}?\s(?:g\.|pr\.|al\.|skg\.|tak\.|pl\.))", t)
    if m:
        st = m.group(1).strip()
        if o.get("district") and st.startswith(o["district"] + " "): st = st[len(o["district"]) + 1:]
        o["street"] = st
    return o

def ago_to_dt(s):
    if not s: return None
    s = s.lower()
    m = re.search(r"prieš\s*(\d+)\s*(min|val|d|sav|mėn|m\.)", s)
    if m:
        n, u = int(m.group(1)), m.group(2)
        delta = {"min": timedelta(minutes=n), "val": timedelta(hours=n), "d": timedelta(days=n),
                 "sav": timedelta(weeks=n), "mėn": timedelta(days=30*n), "m.": timedelta(days=365*n)}[u]
        return (NOW - delta).strftime("%Y-%m-%dT%H:%M")
    m = re.search(r"(20\d\d-\d\d-\d\d)(?:[ t](\d\d:\d\d))?", s)
    if m: return m.group(1) + "T" + (m.group(2) or "12:00")
    if "šiandien" in s: return NOW.strftime("%Y-%m-%dT%H:%M")
    return None

LABELS = {
    "year": ["Statybos metai", "Statybų metai", "Metai"],
    "type": ["Namo tipas", "Pastato tipas", "Konstrukcija", "Statinio tipas", "Tipas"],
    "heat": ["Šildymas"],
    "state": ["Įrengimas", "Būsto būklė", "Įrengimo lygis", "Būklė"],
    "energy": ["Pastato energijos suvartojimo klasė", "Energinė klasė", "Energinio naudingumo klasė"],
    "floor_s": ["Aukštas / aukštų sk.", "Aukštas"],
    "floors": ["Aukštų skaičius", "Aukštų sk."],
}

def labels_from_text(text):
    lines = [l.strip() for l in text.replace("\xa0", " ").split("\n") if l.strip()]
    out = {}
    for i, l in enumerate(lines):
        for key, names in LABELS.items():
            if key in out: continue
            for nm in names:
                if l == nm or l == nm + ":" or l.startswith(nm + ":"):
                    v = l[len(nm):].lstrip(":").strip()
                    if not v and i + 1 < len(lines): v = lines[i + 1]
                    if v and len(v) < 60: out[key] = v
                    break
    if out.get("type") in ("Butas", "Butai"): out.pop("type")
    if "year" in out:
        y = re.search(r"(1[89]\d\d|20[0-3]\d)", out["year"]); out["year"] = int(y.group()) if y else None
    if "floors" in out: out["floors"] = int(fnum(out["floors"]) or 0) or None
    if "floor_s" in out:
        m = re.match(r"(\d+)\s*(?:/\s*(\d+))?", out.pop("floor_s"))
        if m:
            out["floor"] = int(m.group(1))
            if m.group(2): out["floors"] = int(m.group(2))
    else:
        out.pop("floor_s", None)
    return {k: v for k, v in out.items() if v not in (None, "")}

def renovation(text):
    t = text.lower()
    if re.search(r"nerenovuot", t): return False
    if re.search(r"renovuot\w*\s+(nam|daugiabut|pastat)|(nam\w*|pastat\w*)\s+(yra\s+)?renovuot|renovacija\s*[–:-]?\s*(20\d\d|baigta|atlikta)|po renovacijos|apšiltint\w* nam|atlikta renovacija", t):
        return True
    return None

def near_filter(urls, keyfn, anchor=None, span=5000):
    ks = [(u, keyfn(u)) for u in urls]
    ks = [(u, k) for u, k in ks if k is not None]
    if not ks: return []
    a = keyfn(anchor) if anchor else None
    if a is None: a = ks[0][1]
    out, seen = [], set()
    for u, k in ks:
        if abs(k - a) <= span and k not in seen:
            seen.add(k); out.append(u)
    return out

# ---------------------------------------------------------------- portals
JS_CARDS = r"""(re) => { const rx=new RegExp(re); const out={};
  document.querySelectorAll('a[href]').forEach(a=>{ const h=a.href; const m=h.match(rx); if(!m) return;
    let c=a; for(let i=0;i<8&&c.parentElement;i++){ if(/€/.test(c.innerText)&&/m[²2]/.test(c.innerText)) break; c=c.parentElement }
    const id=m[1]; if(!out[id]) out[id]={sid:id,url:h.split('#')[0],text:(c.innerText||'').replace(/\s+/g,' ').trim().slice(0,400),
      reserved:/rezervuot/i.test(c.innerText||'')} });
  return Object.values(out) }"""

JS_DETAIL = r"""() => { const og=document.querySelector('meta[property="og:image"]')?.content||'';
  return {text:document.body.innerText||'', html:document.documentElement.outerHTML, og} }"""

SK = "cities=465&category_id=41&search=1&cost_max=175000&space_min=45&space_max=70&rooms_min=2&rooms_max=3&orderBy=1"
PORTALS = [
    dict(src="skelbiu", pre="sk", urls=[f"https://m.skelbiu.lt/skelbimai/?{SK}"] + [f"https://m.skelbiu.lt/skelbimai/{n}?{SK}" for n in range(2, 5)],
        rx=r"skelbiu\.lt/skelbimai/[^?#]*-(\d{7,})\.html"),
    dict(src="domoplius", pre="dp", urls=[f"https://domoplius.lt/skelbimai/butai/vilnius?propertyType=flats&sort_order=newest&page={n}" for n in range(1, 7)],
        rx=r"domoplius\.lt/skelbimai/parduodam[^?#]*-(\d{6,})\.html"),
    dict(src="alio", pre="al", urls=["https://www.alio.lt/nekilnojamas-turtas/butai/parduoda/vilniuje.html"] + [f"https://www.alio.lt/nekilnojamas-turtas/butai/parduoda/vilniuje.html?page={n}" for n in range(2, 6)],
        rx=r"alio\.lt/skelbimai/[^?#]*/ID(\d{7,})\.html"),
    dict(src="kampas", pre="kp", urls=["https://www.kampas.lt/butai-vilniuje"] + [f"https://www.kampas.lt/butai-vilniuje?page={n}" for n in range(2, 6)],
        rx=r"kampas\.lt/skelbimai/butas-[^?#]*-(\d{5,})$"),
    dict(src="capital", pre="cap", urls=["https://www.capital.lt/lt/nekilnojamas-turtas/pirkti/vilniaus-m-sav/vilnius/butai",
                                         "https://www.capital.lt/lt/nekilnojamas-turtas/pirkti/vilniaus-m-sav/vilnius/butai?page=2"],
        rx=r"capital\.lt/lt/parduodamas-butas-[^?#]*-p(\d{5,})$"),
]

def photos_for(src, sid, html, og):
    h = html.replace("\\u002F", "/").replace("\\/", "/")
    if src == "skelbiu":
        for cut in ("Panašūs skelbimai", "Panašūs", "Kiti šio pardavėjo", "similar-ads"):
            i = h.find(cut)
            if i > 0: h = h[:i]; break
        ar = re.findall(r"https://aruodas-img\.dgn\.lt/object_6\d_(\d+)(x[0-9a-f]+)?/([^\"'\s)]+?\.jpg)", h)
        if ar:
            urls = [f"https://aruodas-img.dgn.lt/object_62_{i}{x}/{n}" for i, x, n in ar]
            return near_filter(urls, lambda u: int(re.search(r"object_62_(\d+)", u).group(1)) if u and "object_62_" in u else None,
                               anchor=re.sub(r"object_6\d_", "object_62_", og) if "aruodas-img" in og else None, span=3000)
        sk = re.findall(r"https://skelbiu-img\.dgn\.lt/1_\d+_(\d+)/([^\"'\s)]+?\.jpe?g)", h)
        urls = [f"https://skelbiu-img.dgn.lt/1_18_{i}/{n}" for i, n in sk]
        return list(dict.fromkeys(urls))
    if src == "alio":
        ps = re.findall(r"https://s\.alio\.lt/photos/[^\"'\s)]*?/" + sid + r"-[^\"'\s)]*?-(\d+)_(?:popup|medium|small|large)\.jpg", h)
        full = re.findall(r"(https://s\.alio\.lt/photos/[^\"'\s)]*?/" + sid + r"-[^\"'\s)]*?-\d+)_(?:popup|medium|small|large)\.jpg", h)
        d = {}
        for base in full:
            n = int(re.search(r"-(\d+)$", base).group(1)); d.setdefault(n, base + "_popup.jpg")
        return [d[k] for k in sorted(d)]
    if src == "kampas":
        us = [u for u in re.findall(r"https://i\.kampas\.lt/images/\d{4}/\d\d/\d\d/\d+\.jpg", h)]
        return near_filter(list(dict.fromkeys(us)), lambda u: int(re.search(r"/(\d+)\.jpg$", u).group(1)) if u and re.search(r"/(\d+)\.jpg$", u) else None,
                           anchor=re.sub(r"_\d+x\d+", "", og) if "kampas" in og else None, span=300)
    if src == "capital":
        ids = re.findall(r"https://static\.capital\.lt/files/39/photos/(\d{3})/(\d{3})/(\d{3})/files/", h)
        urls = list(dict.fromkeys(f"https://static.capital.lt/files/39/photos/{a}/{b}/{c}/files/info_page.jpg" for a, b, c in ids))
        return near_filter(urls, lambda u: int("".join(re.search(r"photos/(\d{3})/(\d{3})/(\d{3})", u).groups())) if u and "photos/" in u else None,
                           anchor=None, span=300)
    return []

def detail(page, src, sid, url):
    """Atidaro skelbimą ir grąžina papildomus laukus + nuotraukų URL."""
    page.goto(url, wait_until="domcontentloaded", timeout=45000)
    page.wait_for_timeout(1500)
    o = {}
    if src == "domoplius":
        j = page.evaluate("""() => { const e=document.querySelector('[data-page]'); if(!e) return null; const p=JSON.parse(e.getAttribute('data-page')).props;
            return {L:p.property, G:p.galleryImageSources} }""")
        if j and j.get("L"):
            L = j["L"]; ov = L.get("overview") or {}; de = L.get("details") or {}; loc = L.get("location") or {}; st = L.get("stats") or {}
            o.update(price=int(float(L["price"]["total"])), area=ov.get("size"), rooms=ov.get("rooms"), floor=ov.get("floor"),
                     floors=ov.get("floorsTotal") or None, year=int(ov["yearBuilt"]) if str(ov.get("yearBuilt") or "").isdigit() else None,
                     district=loc.get("microdistrict"), street=loc.get("street"), type=de.get("constructionType"),
                     heat=de.get("heatingType"), energy=de.get("energyCertificate"), reserved=bool(L.get("isReserved")),
                     gone=(L.get("status") != "active"))
            if st.get("addTime"): o["postedAt"] = st["addTime"] + "T12:00"
            rv = renovation(L.get("description") or "")
            if rv is not None: o["renovated"] = rv
            if de.get("reconstructionDate"): o["renovated"] = True
            ph = []
            for g in j.get("G") or []:
                ss = g.get("srcset") or ""
                c = [x.strip().split(" ")[0] for x in ss.split(",") if "-1280-" in x]
                ph.append(c[0] if c else g.get("src"))
            o["photo_urls"] = [p for p in ph if p]
            return {k: v for k, v in o.items() if v not in (None, "")}
    d = page.evaluate(JS_DETAIL)
    text, html, og = d["text"], d["html"], d["og"]
    o.update(labels_from_text(text))
    rv = renovation(text)
    if rv is not None: o["renovated"] = rv
    if re.search(r"skelbimas (pašalintas|nebegalioja|neaktyvus|nerastas)", text, re.I): o["gone"] = True
    m = re.search(r"(Įdėtas|Publikuota|Įkeltas)[:\s]+([^\n]{3,30})", text)
    if m: o["postedAt"] = ago_to_dt(m.group(2))
    if src == "alio":
        m = re.search(r"\n(prieš \d+ (?:min|val|d|sav|mėn)[^\n]*)\n", text)
        if m: o["postedAt"] = ago_to_dt(m.group(1))
    o["photo_urls"] = photos_for(src, sid, html, og)
    return {k: v for k, v in o.items() if v not in (None, "")}

# ---------------------------------------------------------------- money
def calc(o):
    rate = 0.15 if ((o.get("year") or 0) >= 2000 or o.get("renovated") is True) else 0.20
    price = o.get("price") or 0
    pmax = min((CFG["max_cash"] - CFG["fees"]) / rate, CFG["loan_max"] / (1 - rate))
    pref = o.get("district") in CFG["districts"]
    size = CFG["rooms"][0] <= (o.get("rooms") or 0) <= CFG["rooms"][1] and CFG["area"][0] <= (o.get("area") or 0) <= CFG["area"][1]
    fit = pref and size and o.get("status") != "gone" and price <= CFG["price_max"] and price <= pmax * (1 + CFG["negotiation"])
    return dict(rate=rate, pmax=pmax, fit=fit, need=price * rate + CFG["fees"], deal=max(0, price - pmax))

def gkey(o):
    if o.get("district") and o.get("area") and o.get("floor"):
        return (o["district"], round(float(o["area"])), o["floor"], o.get("rooms"))
    return o["id"]

# ---------------------------------------------------------------- photos
def download_photos(ctx, o, urls, budget):
    from PIL import Image
    saved = []
    for i, u in enumerate(urls[:60]):
        if budget[0] <= 0: break
        fn = f"{o['id']}_{i+1:02d}.jpg"
        fp = PH / fn
        if not fp.exists():
            try:
                r = ctx.request.get(u, headers={"Referer": o.get("url") or ""}, timeout=30000)
                if not r.ok: continue
                im = Image.open(io.BytesIO(r.body())).convert("RGB")
                im.thumbnail((1280, 1280))
                if im.width < 200 or im.height < 150: continue
                im.save(fp, "JPEG", quality=80, optimize=True)
                budget[0] -= 1
            except Exception as e:
                log("  foto klaida", u[:80], e); continue
        saved.append("ph/" + fn)
    return saved

# ---------------------------------------------------------------- messenger
def send_messenger(ctx, text):
    page = ctx.new_page()
    try:
        page.goto(CFG["messenger_thread"], wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(6000)
        for label in ["Don't restore messages", "Neatkurti pranešimų", "Close", "Uždaryti"]:
            b = page.get_by_role("button", name=label)
            if b.count():
                try: b.first.click(timeout=2000); page.wait_for_timeout(1500)
                except Exception: pass
        box = page.locator('[role="textbox"][aria-label*="' + CFG["messenger_name"] + '"]')
        if not box.count():
            box = page.locator('div[role="textbox"][contenteditable="true"]')
        if not box.count():
            log("Messenger: nerastas žinutės laukas (gal reikia prisijungti: python3 butai.py --login)")
            page.screenshot(path=str(LOG / "messenger_error.png"))
            return False
        box.first.click()
        for k, ln in enumerate(text.split("\n")):
            if k: page.keyboard.press("Shift+Enter")
            page.keyboard.type(ln, delay=6)
        page.keyboard.press("Enter")
        page.wait_for_timeout(4000)
        log("Messenger: žinutė išsiųsta")
        return True
    finally:
        page.close()

# ---------------------------------------------------------------- telegram
def tg(method, **params):
    import urllib.request, urllib.parse
    url = f"https://api.telegram.org/bot{os.environ['TELEGRAM_TOKEN']}/{method}"
    data = urllib.parse.urlencode(params).encode() if params else None
    with urllib.request.urlopen(url, data=data, timeout=30) as r:
        return json.loads(r.read().decode())

def send_telegram(text):
    """Siunčia visiems, kurie botui paspaudė Start (ir TELEGRAM_CHAT_IDS, jei nurodyta)."""
    f = ROOT / "data" / "tg_chats.json"
    ids = set(json.loads(f.read_text())) if f.exists() else set()
    ids |= {x.strip() for x in os.environ.get("TELEGRAM_CHAT_IDS", "").split(",") if x.strip()}
    try:
        for u in tg("getUpdates").get("result", []):
            m = u.get("message") or u.get("my_chat_member") or {}
            c = (m.get("chat") or {}).get("id")
            if c: ids.add(str(c))
    except Exception as e:
        log("Telegram getUpdates klaida:", e)
    f.write_text(json.dumps(sorted(ids)))
    if not ids:
        log("Telegram: niekas dar nepaspaudė Start botui"); return False
    for c in ids:
        try:
            tg("sendMessage", chat_id=c, text=text, disable_web_page_preview="false")
            log("Telegram: išsiųsta", c)
        except Exception as e:
            log("Telegram klaida", c, e)
    return True

# ---------------------------------------------------------------- site
def git_push():
    def run(*a):
        return subprocess.run(a, cwd=SITE, capture_output=True, text=True)
    if not (SITE / ".git").exists():
        log("Git: site/ dar ne repozitorija – paleisk setup.sh"); return
    run("git", "add", "-A")
    c = run("git", "commit", "-m", f"Atnaujinta {T}")
    p = run("git", "push", "-q", "origin", "HEAD")
    log("Git push:", "ok" if p.returncode == 0 else p.stderr.strip()[:200])

def eur(n): return f"{round(n):,}".replace(",", " ") + " €"

# ---------------------------------------------------------------- main
def butai(n):
    if n % 10 == 1 and n % 100 != 11: return "butas"
    if 2 <= n % 10 <= 9 and not 12 <= n % 100 <= 19: return "butai"
    return "butų"

def build_message(db, new_ids, stars):
    groups = {}
    for o in db.values(): groups.setdefault(gkey(o), []).append(o)
    fit_groups, new_fit, drops, gone_star = [], [], [], []
    for k, g in groups.items():
        best = dict(min(g, key=lambda x: x.get("price") or 9e9))
        if any(x.get("renovated") is True for x in g): best["renovated"] = True
        c = calc(best)
        if c["fit"]:
            fit_groups.append((best, c))
            if any(x["id"] in new_ids for x in g): new_fit.append((best, c))
            for x in g:
                pr = x.get("prices") or []
                if len(pr) >= 2 and pr[-1]["d"] == TODAY and pr[-1]["p"] < pr[-2]["p"]:
                    drops.append((best, pr[-2]["p"], pr[-1]["p"]))
        if any(x["id"] in stars for x in g) and all(x.get("status") == "gone" for x in g):
            gone_star.append(best)
    star_n = len({gkey(o) for o in db.values() if o["id"] in stars and o.get("status") != "gone"})
    spare = sum(1 for o, c in fit_groups if c["need"] <= CFG["cash"])
    R = CFG["rate_year"] / 12; N = CFG["years"] * 12
    def line(o, c):
        pay = (o["price"] * (1 - c["rate"])) * R / (1 - (1 + R) ** -N)
        fl = f"{o.get('floor')}/{o.get('floors')} a." if o.get("floors") else (f"{o.get('floor')} a." if o.get("floor") else "")
        yr = f"{o.get('year')} m." if o.get("year") else ""
        ren = ", renovuotas" if o.get("renovated") is True else ""
        s = f"• {o.get('district')}, {o.get('street') or ''} – {eur(o['price'])} · {o.get('rooms')} kamb. {round(o.get('area') or 0)} m² · {fl} · {yr}{ren}"
        s += f" · įnašas {int(c['rate']*100)} % – reikia {eur(c['need'])} · ~{eur(pay)}/mėn."
        if c["deal"] > 0: s += f" Reikėtų nuderėti ~{eur(math.ceil(c['deal']/100)*100)}."
        when = o.get("postedAt")
        if when:
            try:
                h = (NOW - datetime.fromisoformat(when)).total_seconds() / 3600
                s += f" Įdėtas prieš {round(h)} val." if h < 48 else ""
            except Exception: pass
        return s
    nauji = str(len(new_fit))
    msg = f"🏠 Butų paieška (atnaujinta {T[-5:]}). Mums tinka {len(fit_groups)} {butai(len(fit_groups))}. Nauji: {nauji}."
    if drops:
        msg += " Atpigo: " + "; ".join(f"{o.get('street') or o.get('district')} {eur(a)} → {eur(b)}" for o, a, b in drops[:3]) + "."
    if gone_star:
        msg += " Dingo iš ★: " + ", ".join(o.get("street") or o.get("district") for o in gone_star) + "."
    msg += f" ★ Patinka: {star_n}. {CFG.get('site_url') or ''}"
    return msg.strip()

def main():
    args = set(sys.argv[1:])
    from playwright.sync_api import sync_playwright
    db = {}
    if DATA.exists():
        for o in json.loads(DATA.read_text()): db[o["id"]] = o
    else:
        if (SITE / "data.json").exists():
            for o in json.loads((SITE / "data.json").read_text()).get("listings", []): db[o["id"]] = o
        seed = ROOT / "seed_listings.json"
        if not db and seed.exists():
            for o in json.loads(seed.read_text()): db[o["id"]] = o
    stars = set(CFG.get("stars", []))
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(str(PROFILE), headless=("--login" not in args and CFG.get("headless", True)),
                                                   locale="lt-LT", viewport={"width": 1280, "height": 900})
        if "--login" in args:
            pg = ctx.new_page(); pg.goto("https://www.messenger.com/")
            print("Prisijunk prie Messenger atsidariusiame lange (turi iki 15 min.). Langas užsidarys pats, kai prisijungsi.")
            ok = False
            for _ in range(180):
                try:
                    if any(c["name"] == "c_user" for c in ctx.cookies()):
                        ok = True; break
                except Exception: pass
                time.sleep(5)
            if ok:
                print("Prisijungta. Atidarau pokalbį su Aiste...")
                try:
                    pg.goto(CFG["messenger_thread"], wait_until="domcontentloaded", timeout=60000)
                    print("Jei klausia PIN – spausk 'Don't restore'. Turi 60 s.")
                    time.sleep(60)
                except Exception: pass
                print("Messenger prisijungimas išsaugotas.")
            else:
                print("Prisijungimas nepavyko per 15 min. Paleisk dar kartą: ./.venv/bin/python butai.py --login")
            ctx.close(); return
        if "--test-send" in args and os.environ.get("TELEGRAM_TOKEN"):
            send_telegram(build_message(db, [o["id"] for o in db.values() if o.get("postedAt") and o["postedAt"] >= (NOW - timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M")], stars)); ctx.close(); return
        if "--test-send" in args:
            send_messenger(ctx, build_message(db, [o["id"] for o in db.values() if o.get("postedAt") and o["postedAt"] >= (NOW - timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M")], stars)); ctx.close(); return

        page = ctx.new_page()
        seen_now, new_ids = set(), []
        for P in PORTALS:
            for url in P["urls"]:
                try:
                    page.goto(url, wait_until="domcontentloaded", timeout=45000)
                    page.wait_for_timeout(2500)
                    for b in ["Atmesti", "Atmesti visus", "Reject all", "Nesutinku"]:
                        try:
                            btn = page.get_by_role("button", name=b)
                            if btn.count(): btn.first.click(timeout=1500); break
                        except Exception: pass
                    cards = page.evaluate(JS_CARDS, P["rx"])
                except Exception as e:
                    log(P["src"], "sąrašas nepasiekiamas:", e); continue
                n = 0
                for c in cards:
                    t = c["text"]
                    if re.search(r"nuomoj|nuomuoj|nuoma", t, re.I) or re.search(r"PARDUOTA", t): continue
                    f = parse_card(t)
                    if not f.get("price") or not f.get("area"): continue
                    if not (2 <= (f.get("rooms") or 0) <= 3 and 45 <= f["area"] <= 70 and f["price"] <= CFG["price_max"]): continue
                    if P["src"] == "capital" and not f.get("district"):
                        m = re.search(r"-([a-z-]+)-vilniuje-", c["url"])
                        if m and m.group(1).split("-g-")[-1] in DLOC: f["district"] = DLOC[m.group(1).split("-g-")[-1]]
                    if P["src"] == "capital" and not f.get("district"):
                        for k, v in DLOC.items():
                            if "-" + k + "-" in c["url"]: f["district"] = v
                    did = P["pre"] + c["sid"]; seen_now.add(did); n += 1
                    o = db.get(did)
                    posted = None
                    m = re.search(r"prieš\s*\d+\s*(?:min|val|d\.|sav|mėn)[^,]*", t)
                    if m and P["src"] == "skelbiu": posted = ago_to_dt(m.group())
                    if not o:
                        o = dict(id=did, src=P["src"], sid=c["sid"], url=c["url"], firstSeen=TODAY, seen=False,
                                 prices=[{"d": TODAY, "p": f["price"]}], status="active")
                        if posted: o["postedAt"] = posted
                        o.update(f); db[did] = o; new_ids.append(did)
                    else:
                        if f["price"] != o.get("price"):
                            o.setdefault("prices", []).append({"d": TODAY, "p": f["price"]})
                            o["price"] = f["price"]
                        for k, v in f.items():
                            if k != "price" and not o.get(k): o[k] = v
                        if posted and not o.get("postedAt"): o["postedAt"] = posted
                    o["lastSeen"] = TODAY
                    if c.get("reserved"): o["status"] = "reserved"
                log(P["src"], url[-30:], "kortelių:", len(cards), "tinkamų:", n)
                if not cards:
                    try: page.screenshot(path=str(LOG / f"tuscia_{P['src']}.png"))
                    except Exception: pass

        # detalės ir nuotraukos: nauji + tie, kuriems trūksta nuotraukų (prioritetas ★ ir tinkami)
        budget = [CFG.get("max_photos_per_run", 600)]
        def prio(o):
            c = calc(o)
            return (0 if o["id"] in stars else 1 if o["id"] in new_ids else 2 if c["fit"] else 3)
        todo = [o for o in db.values() if o.get("status") != "gone" and (o["id"] in new_ids or not o.get("detailed") or (len(o.get("photos") or []) < 3 and o.get("detailed") != TODAY))]
        todo.sort(key=prio)
        for o in todo:
            if budget[0] <= 0: break
            if o["src"] == "aruodas" or "aruodas.lt" in (o.get("url") or ""): continue
            try:
                d = detail(page, o["src"], o["sid"], o["url"])
            except Exception as e:
                log("detalės klaida", o["id"], str(e)[:120]); continue
            urls = d.pop("photo_urls", [])
            if d.pop("gone", False): o["status"] = "gone"
            if d.pop("reserved", False): o["status"] = "reserved"
            for k, v in d.items():
                if k == "price": continue
                if k == "postedAt" and o.get("postedAt"): continue
                o[k] = v
            o["detailed"] = TODAY
            if urls:
                ph = download_photos(ctx, o, urls, budget)
                if ph: o["photos"] = ph; o["photo"] = ph[0]
            log("detalės", o["id"], o.get("street"), "nuotraukų:", len(o.get("photos") or []))

        # žvaigždutės ir dingę
        for o in db.values():
            o["star"] = o["id"] in stars
        # svetainė
        rows = sorted(db.values(), key=lambda o: o["id"])
        (DATA).write_text(json.dumps(rows, ensure_ascii=False, indent=0))
        (SITE / "data.json").write_text(json.dumps({"updated": T, "listings": rows}, ensure_ascii=False, separators=(",", ":")))
        src_html = ROOT / "index.html"
        if not CI and src_html.exists(): (SITE / "index.html").write_text(src_html.read_text())
        if not CI: git_push()

        msg = build_message(db, new_ids, stars)
        log("Žinutė:", msg)
        (LOG / "last_message.txt").write_text(msg)
        if "--no-send" not in args:
            if os.environ.get("TELEGRAM_TOKEN"):
                try: send_telegram(msg)
                except Exception as e: log("Telegram klaida:", e)
            elif CFG.get("send_messenger") and not CI:
                try: send_messenger(ctx, msg)
                except Exception as e: log("Messenger klaida:", e)
        ctx.close()

if __name__ == "__main__":
    try:
        main()
    except Exception:
        log(traceback.format_exc())
        raise
