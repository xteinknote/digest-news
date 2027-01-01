#!/usr/bin/env python3
"""朝刊 (Asakan) digest generator.

Fetches Japanese economic-news RSS feeds + Kawasaki weather (Open-Meteo)
+ a market snapshot (stooq, free/no-key) and writes a compact digest.json
for the InkApp. Headlines + short extractive summaries only; never full text.

Usage:
  python3 gen_digest.py            # write digest.json next to this script
  python3 gen_digest.py --check    # only verify which feeds work today
  python3 gen_digest.py --lua app/digest_data.lua   # also emit bundled Lua data

Stdlib only. To swap in LLM summarisation later, replace summarise().
"""
import argparse, html, json, re, sys, urllib.request, urllib.error
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta

JST = timezone(timedelta(hours=9))
UA = "Mozilla/5.0 (compatible; AsakanDigest/0.1; personal use)"

# name, category, url  (verified 2027-01-01; see README for results)
FEEDS = [
    ("NHK経済",        "トップ",       "https://www.nhk.or.jp/rss/news/cat5.xml"),
    ("日経ビジネス",    "企業",         "https://business.nikkei.com/rss/sns/nb.rdf"),
    ("東洋経済オンライン", "企業",       "https://toyokeizai.net/list/feed/rss"),
    ("ダイヤモンド・オンライン", "企業", "https://diamond.jp/list/feed/rss/dol"),
    ("ITmediaビジネス", "テクノロジー",  "https://rss.itmedia.co.jp/rss/2.0/business.xml"),
    ("ロイター",        "マーケット",   "https://assets.wor.jp/rss/rdf/reuters/economy.rdf"),
]

# Miyamae-ku, Kawasaki
LAT, LON = 35.59, 139.57
WEATHER_URL = (
    "https://api.open-meteo.com/v1/forecast?latitude=%s&longitude=%s"
    "&daily=weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max"
    "&timezone=Asia%%2FTokyo&forecast_days=1" % (LAT, LON)
)
# Frankfurter (ECB reference rates, free/no-key): USD/JPY.
MARKET_URL = "https://api.frankfurter.app/latest?from=USD&to=JPY"
# Nikkei 225 via Yahoo Finance chart API (no key; verified 2027-01-01,
# needs a browser User-Agent). Stooq bot-blocks, do not use.
NIKKEI_URL = ("https://query1.finance.yahoo.com/v8/finance/chart/%5EN225"
              "?range=5d&interval=1d")
BROWSER_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
              "AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/120.0 Safari/537.36")

WMO = {0:"快晴",1:"晴れ",2:"晴れ時々曇り",3:"曇り",45:"霧",48:"霧",51:"小雨",53:"雨",55:"雨",
       56:"みぞれ",57:"みぞれ",61:"雨",63:"雨",65:"大雨",66:"みぞれ",67:"みぞれ",
       71:"雪",73:"雪",75:"大雪",77:"雪",80:"にわか雨",81:"雨",82:"大雨",
       85:"雪",86:"雪",95:"雷雨",96:"雷雨",99:"雷雨"}

def fetch(url, timeout=20, ua=None):
    req = urllib.request.Request(url, headers={"User-Agent": ua or UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, r.geturl(), r.read()

def clean(s):
    if not s: return ""
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    return re.sub(r"\s+", " ", s).strip()

def summarise(title, desc):
    """Extractive placeholder: complete sentences only, never truncated.

    Take as many whole sentences (ending 。！？) from the RSS description
    as fit within ~250 chars. If no complete sentence exists, return ""
    (the app renders headline-only) rather than ending mid-clause.
    Replace with an LLM call later; keep the same completeness rule.
    """
    d = clean(desc)
    # drop leading source tags like 【NHK】 and boilerplate tails
    d = re.sub(r"^【[^】]{1,12}】", "", d).strip()
    # sentence split keeping terminators; also absorb closing quotes/brackets
    sentences = re.findall(r"[^。！？]*[。！？][」』）)]?", d)
    out = ""
    for s in sentences:
        s = s.strip()
        if not s:
            continue
        if len(out) + len(s) > 250:
            break
        out += s
    # A single sentence longer than the article frame can hold is dropped
    # entirely (headline-only) instead of being cut mid-sentence.
    return out

def parse_feed(raw):
    """Return list of dicts {title, desc, link, date} for RSS2 / RDF / Atom."""
    root = ET.fromstring(raw)
    def local(tag): return tag.rsplit("}", 1)[-1]
    items = []
    for el in root.iter():
        if local(el.tag) not in ("item", "entry"):
            continue
        d = {}
        for ch in el:
            k = local(ch.tag)
            if k == "title": d["title"] = clean(ch.text)
            elif k in ("description", "summary", "content") and "desc" not in d:
                d["desc"] = ch.text or ""
            elif k == "link":
                d["link"] = (ch.text or ch.get("href") or "").strip()
            elif k in ("pubDate", "date", "published", "updated") and "date" not in d:
                d["date"] = (ch.text or "").strip()
        if d.get("title"):
            items.append(d)
    return items

def parse_time(s):
    if not s: return None
    for fmt in ("%a, %d %b %Y %H:%M:%S %z", "%a, %d %b %Y %H:%M:%S %Z",
                "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S.%f%z"):
        try:
            return datetime.strptime(s.replace("Z", "+0000"), fmt)
        except ValueError:
            pass
    return None

def check_feeds():
    results = []
    for name, cat, url in FEEDS:
        try:
            status, final, raw = fetch(url)
            items = parse_feed(raw)
            withdesc = sum(1 for i in items if clean(i.get("desc")))
            newest = items[0]["title"][:40] if items else "-"
            print(f"OK   {name:14s} HTTP {status} items={len(items)} desc={withdesc} "
                  f"bytes={len(raw)} final={final}\n     newest: {newest}")
            results.append((name, True, items))
        except Exception as e:
            print(f"FAIL {name:14s} {type(e).__name__}: {e}  ({url})")
            results.append((name, False, []))
    return results

def weather():
    try:
        _, _, raw = fetch(WEATHER_URL)
        d = json.loads(raw)["daily"]
        return {
            "place": "川崎",
            "cond": WMO.get(d["weather_code"][0], "—"),
            "high": round(d["temperature_2m_max"][0]),
            "low": round(d["temperature_2m_min"][0]),
            "pop": d["precipitation_probability_max"][0],
        }
    except Exception as e:
        print("weather failed:", e, file=sys.stderr)
        return None

def nikkei():
    """Nikkei 225 close + day change. Fail soft: None on any problem,
    never fabricate numbers."""
    try:
        _, _, raw = fetch(NIKKEI_URL, ua=BROWSER_UA)
        result = json.loads(raw)["chart"]["result"][0]
        meta = result.get("meta") or {}
        closes = [c for c in
                  result["indicators"]["quote"][0].get("close") or []
                  if isinstance(c, (int, float))]
        price = meta.get("regularMarketPrice")
        if not isinstance(price, (int, float)):
            price = closes[-1] if closes else None
        if price is None:
            return None
        change = meta.get("fulldayChange")
        pct = meta.get("fulldayChangePercent")
        if not isinstance(change, (int, float)) and len(closes) >= 2:
            change = closes[-1] - closes[-2]
            pct = change / closes[-2] * 100 if closes[-2] else None
        ts = meta.get("regularMarketTime")
        if not ts and result.get("timestamp"):
            ts = result["timestamp"][-1]
        date = (datetime.fromtimestamp(ts, JST).strftime("%Y-%m-%d")
                if ts else datetime.now(JST).strftime("%Y-%m-%d"))
        item = {"label": "日経平均", "value": f"{price:,.0f}円", "date": date}
        if isinstance(change, (int, float)):
            sign = "+" if change >= 0 else "-"
            ch = f"前日比 {sign}{abs(change):,.0f}円"
            if isinstance(pct, (int, float)):
                ch += f" ({sign}{abs(pct):.2f}%)"
            item["change"] = ch
        return item
    except Exception as e:
        print("nikkei failed:", e, file=sys.stderr)
        return None

def market():
    items = []
    try:
        _, _, raw = fetch(MARKET_URL)
        d = json.loads(raw)
        items.append({"label": "ドル円", "value": f"{d['rates']['JPY']:.2f}円",
                      "date": d["date"], "note": "ECB参考"})
    except Exception as e:
        print("market failed:", e, file=sys.stderr)
    nk = nikkei()
    if nk:
        items.append(nk)
    return items or None

def build():
    now = datetime.now(JST)
    per_cat = {}
    seen = set()
    for name, cat, url in FEEDS:
        try:
            _, _, raw = fetch(url)
            items = parse_feed(raw)
        except Exception as e:
            print(f"skip {name}: {e}", file=sys.stderr)
            continue
        def score(it):
            t = it["title"]
            kw = ["株","円相場","日銀","金利","決算","企業","経済","市場","投資","銀行","半導体",
                  "賃金","物価","経営","社長","組織","輸出","貿易","株価","為替","業績","売上","利益","AI","政府","税","年金"]
            soft = ["年収","占い","小説","盆栽","格付け","ランキング","口コミ","恋愛","健康","グルメ"]
            return sum(2 for k in kw if k in t) - sum(3 for k in soft if k in t)
        def rank(it):
            t = parse_time(it.get("date"))
            age_h = (now - t.astimezone(JST)).total_seconds()/3600 if t else 999
            # prefer items whose description yields a complete-sentence summary
            bonus = 1.5 if summarise(it["title"], it.get("desc")) else 0
            return score(it) + bonus - max(0.0, age_h - 12) / 12.0
        items = sorted(items, key=rank, reverse=True)
        picked = []
        for it in items:
            if name != "NHK経済" and score(it) < 0:
                continue
            key = re.sub(r"\W+", "", it["title"])[:30]
            if key in seen:
                continue
            seen.add(key)
            t = parse_time(it.get("date"))
            picked.append({
                "title": re.sub(r"\s*\|[^|]*$", "",
                            re.sub(r"\s*-\s*ダイヤモンド[^\s]*$", "", it["title"]))[:90],
                "summary": summarise(it["title"], it.get("desc")),
                "source": name,
                "time": (t.astimezone(JST).strftime("%H:%M")
                         if t and t.astimezone(JST).date() == now.date()
                         else t.astimezone(JST).strftime("%-m/%-d %H:%M") if t else ""),
            })
            if len(picked) >= (4 if name == 'NHK経済' else 3):
                break
        if picked:
            per_cat.setdefault(cat, []).append(picked)
    # cap each category, keep newspaper order
    order = ["トップ", "企業", "テクノロジー"]
    sections = []
    for c in order:
        if not per_cat.get(c):
            continue
        merged, i = [], 0
        while len(merged) < 4 and any(i < len(f) for f in per_cat[c]):
            for f in per_cat[c]:
                if i < len(f) and len(merged) < 4:
                    merged.append(f[i])
            i += 1
        sections.append({"name": c, "items": merged})
    return {
        "date": now.strftime("%Y-%m-%d"),
        "date_label": now.strftime("%Y年%-m月%-d日"),
        "generated": now.strftime("%H:%M"),
        "weather": weather(),
        "market": market(),
        "sections": sections,
    }

def lua_escape(s):
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ") + '"'

def to_lua(digest):
    """Bundled fallback data as a Lua module returning the same table shape."""
    out = ["-- generated by gen_digest.py; bundled sample/fallback digest", "return {"]
    out.append(f"  date = {lua_escape(digest['date'])}, date_label = {lua_escape(digest['date_label'])},"
               f" generated = {lua_escape(digest['generated'])},")
    w = digest.get("weather")
    if w:
        out.append(f"  weather = {{ place = {lua_escape(w['place'])}, cond = {lua_escape(w['cond'])},"
                   f" high = {w['high']}, low = {w['low']}, pop = {w['pop']} }},")
    if digest.get("market"):
        def market_lua(m):
            s = "{ label = %s, value = %s, date = %s" % (
                lua_escape(m["label"]), lua_escape(m["value"]),
                lua_escape(m["date"]))
            if m.get("change"):
                s += ", change = %s" % lua_escape(m["change"])
            return s + " }"
        ms = ", ".join(market_lua(m) for m in digest["market"])
        out.append(f"  market = {{ {ms} }},")
    out.append("  sections = {")
    for sec in digest["sections"]:
        out.append(f"    {{ name = {lua_escape(sec['name'])}, items = {{")
        for it in sec["items"]:
            out.append("      { title = %s, summary = %s, source = %s, time = %s }," %
                       (lua_escape(it["title"]), lua_escape(it["summary"]),
                        lua_escape(it["source"]), lua_escape(it["time"])))
        out.append("    } },")
    out.append("  },")
    out.append("}")
    return "\n".join(out) + "\n"

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--lua", metavar="PATH")
    ap.add_argument("--out", default="digest.json")
    a = ap.parse_args()
    if a.check:
        check_feeds()
        print("weather:", weather())
        print("market:", market())
        sys.exit(0)
    digest = build()
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(digest, f, ensure_ascii=False, separators=(",", ":"))
    n = sum(len(s["items"]) for s in digest["sections"])
    print(f"wrote {a.out}: {n} items, {len(json.dumps(digest, ensure_ascii=False))} chars")
    if a.lua:
        with open(a.lua, "w", encoding="utf-8") as f:
            f.write(to_lua(digest))
        print("wrote", a.lua)
