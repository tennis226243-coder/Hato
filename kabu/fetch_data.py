"""株価ダッシュボード用のデータ取得（GitHub Actions で実行）

Yahoo Finance の株価と Google ニュースの見出しを取得し、
kabu/data/ に JSON で保存する。ページ（kabu/index.html）は同じサイト内の
この JSON を読むので、中継サーバーが不要になる。
標準ライブラリだけで動く。取れなかった銘柄はファイルを作らない
（ページ側は中継サーバー経由の取得に切り替える）。
"""
import json
import os
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

ROOT = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(ROOT, "data")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"

# ページのプリセットと同じ銘柄（追加するときは index.html の PRESETS にも足す）
SYMBOLS = [
    ("7203.T", "トヨタ自動車"), ("6758.T", "ソニーグループ"), ("8306.T", "三菱UFJ"), ("9984.T", "ソフトバンクG"),
    ("7974.T", "任天堂"), ("6861.T", "キーエンス"), ("8035.T", "東京エレクトロン"), ("9983.T", "ファーストリテイリング"),
    ("6501.T", "日立製作所"), ("8058.T", "三菱商事"), ("6098.T", "リクルート"), ("4063.T", "信越化学"),
    ("9433.T", "KDDI"), ("4502.T", "武田薬品"), ("7267.T", "ホンダ"),
    ("AAPL", "Apple"), ("MSFT", "Microsoft"), ("NVDA", "NVIDIA"), ("AMZN", "Amazon"), ("GOOGL", "Alphabet"),
    ("META", "Meta"), ("TSLA", "Tesla"), ("AVGO", "Broadcom"), ("JPM", "JPMorgan"), ("BRK-B", "Berkshire Hathaway"),
    ("LLY", "Eli Lilly"), ("V", "Visa"), ("WMT", "Walmart"), ("XOM", "Exxon Mobil"), ("NFLX", "Netflix"),
    ("^N225", "日経平均"), ("^TOPX", "TOPIX"), ("^GSPC", "S&P500"), ("^DJI", "NYダウ"), ("^IXIC", "ナスダック総合"),
    ("USDJPY=X", "ドル円"),
]
# ページが使う期間と足の組み合わせ
SERIES = [("1y", "1d"), ("1d", "5m"), ("5d", "15m"), ("5y", "1wk")]
REGIONS = [
    ("us", "米国 経済 OR FRB OR 米国株"), ("eu", "欧州 経済 OR ECB OR ユーロ圏"), ("cn", "中国 経済 OR 中国株 OR 人民元"),
    ("jp", "日本 経済 OR 日銀 OR 日経平均"), ("oil", "原油 OR 中東 OR OPEC"),
    ("em", "新興国 経済 OR インド経済 OR 東南アジア経済"), ("gl", "世界経済 OR 地政学 OR 世界株"),
]
META_KEYS = ["currency", "symbol", "exchangeName", "fullExchangeName", "regularMarketPrice", "regularMarketTime",
             "gmtoffset", "fiftyTwoWeekHigh", "fiftyTwoWeekLow", "regularMarketDayHigh", "regularMarketDayLow",
             "regularMarketVolume", "longName", "shortName", "currentTradingPeriod"]


def safe(sym):
    return re.sub(r"[^A-Za-z0-9]", "_", sym)


def get(url, tries=3):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.read()
        except Exception as e:  # 429 などは少し待ってやり直す
            last = e
            time.sleep(2 + i * 3)
    raise last


def save(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))


def rnd(a):
    return [None if v is None else round(v, 4) for v in (a or [])]


def fetch_chart(sym, rng, itv):
    q = urllib.parse.quote(sym)
    last = None
    for host in ("query1", "query2"):
        url = f"https://{host}.finance.yahoo.com/v8/finance/chart/{q}?range={rng}&interval={itv}&includePrePost=false"
        try:
            j = json.loads(get(url))
            r = j["chart"]["result"][0]
            if not r.get("timestamp"):
                raise ValueError("timestamp なし")
            qt = r["indicators"]["quote"][0]
            meta = {k: r["meta"][k] for k in META_KEYS if k in r["meta"]}
            return {"chart": {"result": [{"meta": meta, "timestamp": r["timestamp"], "indicators": {"quote": [{
                "open": rnd(qt.get("open")), "high": rnd(qt.get("high")), "low": rnd(qt.get("low")),
                "close": rnd(qt.get("close")), "volume": qt.get("volume") or []}]}}], "error": None}}
        except Exception as e:
            last = e
    raise last


def fetch_news(query, lang):
    loc = "hl=en-US&gl=US&ceid=US:en" if lang == "en" else "hl=ja&gl=JP&ceid=JP:ja"
    url = "https://news.google.com/rss/search?q=" + urllib.parse.quote(query + " when:3d") + "&" + loc
    root = ET.fromstring(get(url))
    items = []
    for it in root.iter("item"):
        src = (it.findtext("source") or "").strip()
        title = (it.findtext("title") or "").strip()
        if src and title.endswith(" - " + src):
            title = title[: -(len(src) + 3)]
        try:
            ms = int(parsedate_to_datetime(it.findtext("pubDate")).timestamp() * 1000)
        except Exception:
            ms = int(time.time() * 1000)
        items.append({"title": title, "link": (it.findtext("link") or "").strip(), "src": src, "date": ms})
        if len(items) >= 20:
            break
    return items


def news_query(sym, name):
    # ページ（index.html の openSym）と同じ検索語
    if not (sym.endswith(".T") or sym in ("^N225", "^TOPX", "USDJPY=X")) and not sym.startswith("^"):
        return name + " stock", "en"
    return name, "ja"


def main():
    ok = ng = 0
    for sym, name in SYMBOLS:
        for rng, itv in SERIES:
            try:
                save(os.path.join(OUT, "c", f"{safe(sym)}_{rng}_{itv}.json"), fetch_chart(sym, rng, itv))
                ok += 1
            except Exception as e:
                ng += 1
                print(f"株価 失敗 {sym} {rng}/{itv}: {e}")
            time.sleep(0.4)
        try:
            q, lang = news_query(sym, name)
            save(os.path.join(OUT, "n", safe(sym) + ".json"), fetch_news(q, lang))
        except Exception as e:
            print(f"ニュース 失敗 {sym}: {e}")
        time.sleep(0.4)
    for rid, q in REGIONS:
        try:
            save(os.path.join(OUT, "n", "world_" + rid + ".json"), fetch_news(q, "ja"))
        except Exception as e:
            print(f"世界ニュース 失敗 {rid}: {e}")
        time.sleep(0.4)
    save(os.path.join(OUT, "meta.json"), {"updated": int(time.time() * 1000), "ok": ok, "ng": ng})
    print(f"完了 {datetime.now(timezone.utc).isoformat()} 株価 成功{ok} 失敗{ng}")


if __name__ == "__main__":
    main()
