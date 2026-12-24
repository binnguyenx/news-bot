"""Select distinct, sourced headlines and pack whole lines into Discord messages."""

import re
from datetime import timedelta
from functools import cached_property
from zoneinfo import ZoneInfo

from .sources import FINANCE, INSTRUMENTS, MARKETS, SEARCH, TECH, TOP, VIETNAM, WORLD

ZONE = ZoneInfo("Asia/Ho_Chi_Minh")
TOPICS = {
    MARKETS: r"stocks?|shares?|markets?|trading|bonds?|yields?|investors?|gold|crude|oil|"
             r"bitcoin|crypto|futures|dollar|yen|yuan|nasdaq|nikkei|dow|hang seng|wall street|"
             r"vn-index|s&p|equities|ipo|commodities|indexes|index|rally|bullion|currencies",
    FINANCE: r"econom\w*|financ\w*|bank\w*|wages?|inflation|jobs?|trade|tariffs?|fed|"
             r"debt|loans?|rates?|gdp|tax\w*|exports?|imports?|growth|budget|prices?|"
             r"earnings|profits?|lenders?|funds?|investment|takeover|merger|spending|payrolls?",
    TECH: r"ai|artificial intelligence|llms?|chatgpt|claude|openai|anthropic|gemini|deepmind",
    VIETNAM: r"vi[eệ]t ?nam\w*|hanoi|h[aà] n[oộ]i|hcmc?|ho chi minh|saigon|da nang|"
             r"mekong|viet\w+|phu quoc|nha trang|ha long|dong|vnd",
}
EXCLUDE = re.compile(
    r"\b(football\w*|cricket|soccer|premier league|moneyist|"
    r"horoscope|box office|prediction\w*|my|your|i|we|our|you)\b", re.I
)
STOP = set("the for with over from into says and after amid about this that will has have new "
           "out more than first are how its all his her their they but not what".split())


class IncompleteDigest(Exception):
    pass


class Candidate:
    def __init__(self, article):
        self.item = article
        self.match = {section for section, pattern in TOPICS.items()
                      if re.search(rf"\b(?:{pattern})\b", article.title, re.I)}
        self.support = set()

    @cached_property
    def words(self):
        title = self.item.title.lower().replace("u.s.", "us")
        return {word.removesuffix("s") for word in re.findall(r"\w{3,}", title)
                if word not in STOP}

    def same_event(self, other):
        if self.item.link == other.item.link or self.item.title == other.item.title:
            return True
        shared = len(self.words & other.words)
        return shared >= 3 and shared >= 0.5 * min(len(self.words), len(other.words))

    def belongs(self, section):
        if section == TOP:
            return True
        if section == VIETNAM:
            return VIETNAM in self.match
        if section in (MARKETS, FINANCE):
            return section in self.match and self.item.section in (MARKETS, FINANCE, TOP)
        if section == TECH:
            return self.item.section == TECH or TECH in self.match
        return self.item.section == WORLD and self.item.publisher != "finance.yahoo.com"

    def score(self, section):
        # Favor front-page placement and independent reporting on the same event.
        placement = 10 / (1 + self.item.rank / 3)
        if self.item.section == section:
            placement *= 2 if section == TOP else 1.5
        return (placement + 5 * len(self.support) + 2 * (section in self.match),
                self.item.published)


def select(articles):
    pool = [Candidate(item) for item in articles if not EXCLUDE.search(item.title)]
    for i, a in enumerate(pool):
        for b in pool[i + 1:]:
            if a.item.publisher != b.item.publisher and a.same_event(b):
                a.support.add(b.item.publisher)
                b.support.add(a.item.publisher)

    rankings = {section: sorted((c for c in pool if c.belongs(section)),
                                key=lambda c: c.score(section), reverse=True)
                for section in (TOP, *SEARCH)}
    try:
        return pick_pairs(rankings, rankings)
    except IncompleteDigest:
        # On quiet days, a lead may be one of only two reports in its section.
        scarce_first = sorted(rankings, key=lambda section: len(rankings[section]))
        return pick_pairs(rankings, scarce_first)


def pick_pairs(rankings, order):
    chosen = {}
    used = []
    for section in order:
        ranked = rankings[section]
        if section == TECH:
            # Reserve one slot for AI when a distinct AI story is available.
            ai = next((c for c in ranked if TECH in c.match
                       and not any(c.same_event(old) for old in used)), None)
            if ai:
                ranked = [ai, *ranked]
        pair = []
        for candidate in ranked:
            if any(candidate.same_event(old) for old in used):
                continue
            pair.append(candidate.item)
            used.append(candidate)
            if len(pair) == 2:
                break
        if len(pair) < 2:
            raise IncompleteDigest(f"Too few independent headlines for {section}")
        chosen[section] = pair
    return {section: chosen[section] for section in rankings}


def story(item):
    title = re.sub(r"([*_~\\])", r"\\\1", item.title)
    if not title.endswith((".", "!")):
        title += "."
    return f"• {title} [{item.publisher}](<{item.link}>)"


def quote_lines(prices, now):
    yield "**Latest quotes · Vietnam time (UTC+7)**"
    for label, symbol, _ in INSTRUMENTS:
        price = prices.get(symbol)
        if not price or price.timestamp > now or now - price.timestamp > timedelta(days=7):
            yield f"{label} — unavailable"
            continue
        stamp = price.timestamp.astimezone(ZONE)
        stale = " (older than 24h)" if now - price.timestamp > timedelta(hours=24) else ""
        yield f"[{label}](<{price.url}>) {price.value:,} · {stamp:%d %b %H:%M}{stale}"


def size(text):
    return len(text.encode("utf-16-le")) // 2


def split_messages(blocks):
    """Keep sections together where possible, never split an article or Markdown link."""
    messages = []
    current = ""
    for block in blocks:
        if size(block) > 2000:
            raise IncompleteDigest("Section exceeds Discord limit")
        joined = f"{current}\n\n{block}" if current else block
        if size(joined) > 2000:
            messages.append(current)
            current = block
        else:
            current = joined
    if current:
        messages.append(current)
    return messages


def render(articles, prices, now):
    fresh = [a for a in articles if now - timedelta(days=1) <= a.published <= now]
    selected = select(fresh)
    blocks = []
    for section, pair in selected.items():
        date = f" · {now.astimezone(ZONE):%d %b %Y}" if section == TOP else ""
        header = f"**{section}{date}**"
        lines = [story(item) for item in pair]
        block = "\n".join([header, *lines])
        if size(block) > 2000:
            blocks.extend([header + "\n" + lines[0], lines[1]])
        else:
            blocks.append(block)
        if section == MARKETS:
            blocks.append("\n".join(quote_lines(prices, now)))
    if sum(len(block.split()) for block in blocks) >= 400:
        raise IncompleteDigest("Digest exceeds word budget")
    return split_messages(blocks)
