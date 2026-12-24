"""Search live English news and read price/time pairs from the same quote."""

import html
import json
import logging
import math
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from urllib.parse import quote, urlencode, urlsplit
from xml.etree import ElementTree

from .http import NETWORK_ERRORS, get

TOP = "Top stories"
MARKETS = "Markets"
FINANCE = "Finance and economy"
TECH = "Tech and AI"
VIETNAM = "Vietnam"
WORLD = "World"
SEARCH = {
    MARKETS: "stock market",
    FINANCE: "global economy",
    TECH: "artificial intelligence",
    VIETNAM: "Vietnam",
    WORLD: "world news",
}
# The order within each feed is the publisher's own ranking.
FEEDS = {
    TOP: [
        "https://feeds.bbci.co.uk/news/rss.xml",
        "https://www.theguardian.com/international/rss",
        "https://www.cnbc.com/id/100727362/device/rss/rss.html",
    ],
    MARKETS: [
        "https://www.ft.com/markets?format=rss",
        "https://www.marketwatch.com/rss/topstories",
        "https://www.scmp.com/rss/92/feed",
    ],
    FINANCE: [
        "https://feeds.bbci.co.uk/news/business/rss.xml",
        "https://www.theguardian.com/business/economics/rss",
        "https://www.cnbc.com/id/20910258/device/rss/rss.html",
        "https://www.cnbc.com/id/10000664/device/rss/rss.html",
    ],
    TECH: [
        "https://feeds.bbci.co.uk/news/technology/rss.xml",
        "https://techcrunch.com/category/artificial-intelligence/feed/",
        "https://techcrunch.com/feed/",
        "https://www.theguardian.com/technology/rss",
        "https://www.cnbc.com/id/19854910/device/rss/rss.html",
    ],
    VIETNAM: [
        "https://e.vnexpress.net/rss/news.rss",
        "https://e.vnexpress.net/rss/business.rss",
        "https://vietnamnews.vn/rss/society.rss",
    ],
    WORLD: [
        "https://feeds.bbci.co.uk/news/world/rss.xml",
        "https://www.theguardian.com/world/rss",
        "https://www.aljazeera.com/xml/rss/all.xml",
    ],
}
# Display label, Yahoo Finance identifier, expected quote currency (indices are points).
INSTRUMENTS = (
    ("S&P 500", "^GSPC", None),
    ("Dow", "^DJI", None),
    ("Nasdaq Composite", "^IXIC", None),
    ("VN-Index", "^VNINDEX.VN", None),
    ("Nikkei 225", "^N225", None),
    ("Hang Seng", "^HSI", None),
    ("Gold futures (USD/oz)", "GC=F", "USD"),
    ("WTI oil futures (USD/bbl)", "CL=F", "USD"),
    ("Bitcoin (USD)", "BTC-USD", "USD"),
)


@dataclass(frozen=True)
class Article:
    section: str
    title: str
    link: str
    published: datetime
    rank: int

    @property
    def publisher(self):
        return urlsplit(self.link).hostname.removeprefix("www.")


@dataclass(frozen=True)
class Price:
    value: float
    timestamp: datetime
    url: str


def article(section, title, link, published, rank, now):
    if not isinstance(title, str) or not isinstance(link, str):
        return None
    parsed = urlsplit(link)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
            or not re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", parsed.hostname)
            or len(link) > 900 or re.search(r'[\s<>\\\[\]\x00-\x1f]', link)):
        return None
    if published.tzinfo is None or not now - timedelta(hours=24) <= published <= now:
        return None
    title = " ".join(html.unescape(title).split())
    if not 5 <= len(title.split()) <= 20 or len(title) > 180:
        return None
    if re.search(r'https?://|www\.|[<>\[\]`|?]|…|\.\.\.', title, re.I):
        return None
    if re.search(r'^(watch|live|why|what|how|when|where|who)\b|'
                 r'\b(opinion|podcast|quiz|sponsored|live updates|as it happened|'
                 r'stocks? to (buy|watch)|beat the market|dividend king|should buy|'
                 r'how to|explained|what to know|review)\b', title, re.I):
        return None
    # Skip multi-sentence headlines without rejecting initials or decimals.
    if re.search(r'(?<!\b[A-Z])(?<!\bMr)(?<!\bDr)[.!]\s+[A-Z]', title):
        return None
    return Article(section, title, link, published, rank)


def news(section, url, now):
    data = get(url)
    results = []
    if url.startswith("https://query1.finance.yahoo.com/"):
        rows = json.loads(data)["news"]
        for rank, row in enumerate(rows):
            try:
                if row.get("type") != "STORY":
                    continue
                published = datetime.fromtimestamp(row["providerPublishTime"], UTC)
                item = article(section, row["title"], row["link"], published, rank, now)
            except (ValueError, KeyError, TypeError, OSError, OverflowError, AttributeError):
                continue
            if item:
                results.append(item)
    else:
        rows = ElementTree.fromstring(data).findall("./channel/item")
        for rank, row in enumerate(rows):
            try:
                published = parsedate_to_datetime(row.findtext("pubDate", ""))
                item = article(section, row.findtext("title"), row.findtext("link"), published, rank, now)
            except (ValueError, TypeError, OverflowError):
                continue
            if item:
                results.append(item)
    return results


def price(symbol, currency):
    code = quote(symbol, safe="")
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{code}?interval=1d&range=5d"
    meta = json.loads(get(url))["chart"]["result"][0]["meta"]
    value, stamp = meta["regularMarketPrice"], meta["regularMarketTime"]
    if (meta["symbol"] != symbol or (currency and meta["currency"] != currency)
            or type(value) not in (int, float) or not math.isfinite(value)
            or type(stamp) is not int or stamp <= 0):
        raise ValueError("Inconsistent quote")
    return Price(value, datetime.fromtimestamp(stamp, UTC), f"https://finance.yahoo.com/quote/{code}/")


def collect(now):
    articles, prices = [], {}
    with ThreadPoolExecutor(max_workers=6) as pool:
        jobs = {}
        for section, query in SEARCH.items():
            params = urlencode(dict(q=query, quotesCount=0, newsCount=20, lang="en-US", region="US"))
            url = "https://query1.finance.yahoo.com/v1/finance/search?" + params
            jobs[pool.submit(news, section, url, now)] = (None, f"Search for {query}")
        for section, urls in FEEDS.items():
            for url in urls:
                jobs[pool.submit(news, section, url, now)] = (None, url)
        for _, symbol, currency in INSTRUMENTS:
            jobs[pool.submit(price, symbol, currency)] = (symbol, symbol)
        for job, (symbol, label) in jobs.items():
            try:
                if symbol:
                    prices[symbol] = job.result()
                else:
                    articles.extend(job.result())
            except (*NETWORK_ERRORS, ElementTree.ParseError, ValueError, TypeError,
                    KeyError, IndexError, OverflowError) as error:
                logging.warning("%s unavailable (%s)", label, type(error).__name__)
    return articles, prices
