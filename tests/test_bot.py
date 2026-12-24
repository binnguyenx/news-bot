import io
import json
import os
import unittest
from datetime import UTC, datetime, timedelta
from unittest.mock import patch
from urllib.error import HTTPError

from newsbot.__main__ import main, next_run, schedule
from newsbot.digest import IncompleteDigest, quote_lines, render, select, size, split_messages
from newsbot.discord import DeliveryError, deliver, validate_webhook
from newsbot.sources import (
    FINANCE, INSTRUMENTS, MARKETS, SEARCH, TECH, TOP, VIETNAM, WORLD,
    Article, Price, article, news, price,
)

NOW = datetime(2026, 12, 25, 0, 0, tzinfo=UTC)
SOURCE = "https://example.org/news"
HEADLINES = {
    TOP: ["Nations sign a historic peace agreement", "Earthquake disrupts coastal rescue operations today"],
    MARKETS: ["Asian stocks advance as trading resumes", "Oil falls as new supplies arrive"],
    FINANCE: ["Central bank cuts rates again", "Companies expand hiring as jobs return"],
    TECH: ["New phone launches across Europe today", "Researchers release open AI training data"],
    VIETNAM: ["Hanoi opens a new train station", "Vietnam announces nationwide education reform plans"],
    WORLD: ["Storm forces island residents to evacuate", "Parliament approves a new coalition government"],
}


def stories():
    return [Article(section, title, f"{SOURCE}/{n}/{i}", NOW, i)
            for n, (section, pair) in enumerate(HEADLINES.items()) for i, title in enumerate(pair)]


class SourcesTest(unittest.TestCase):
    def test_rolling_window(self):
        for age, valid in [(0, True), (86400, True), (86401, False), (-1, False)]:
            with self.subTest(age=age):
                item = article(TOP, HEADLINES[TOP][0], SOURCE, NOW - timedelta(seconds=age), 0, NOW)
                self.assertEqual(bool(item), valid)

    @patch("newsbot.sources.get")
    def test_publisher_news(self, get):
        get.return_value = b"""<rss><channel>
            <item><pubDate>broken</pubDate></item>
            <item><title>Hanoi raises its budget by 3.5%</title>
            <link>https://example.org/news?a=1&amp;b=2</link>
            <pubDate>Fri, 25 Dec 2026 06:40:00 +0700</pubDate></item>
            </channel></rss>"""
        item, = news(VIETNAM, SOURCE, NOW)
        self.assertEqual(item.published, NOW - timedelta(minutes=20))
        self.assertEqual(item.link, SOURCE + "?a=1&b=2")
        self.assertEqual(item.title, "Hanoi raises its budget by 3.5%")

    @patch("newsbot.sources.get")
    def test_search_requires_dated_stories_and_safe_links(self, get):
        ok = dict(type="STORY", title=HEADLINES[TOP][0], link=SOURCE, providerPublishTime=NOW.timestamp())
        get.return_value = json.dumps({"news": [
            ok, {}, dict(ok, type="VIDEO"), dict(ok, providerPublishTime=0),
            dict(ok, link="javascript:alert(1)"), dict(ok, link=SOURCE + ">\n@everyone"),
            dict(ok, title="This is one sentence. Another follows."),
        ]})
        item, = news(TOP, "https://query1.finance.yahoo.com/search", NOW)
        self.assertEqual(item.link, SOURCE)

    @patch("newsbot.sources.get")
    def test_quote_uses_matched_metadata(self, get):
        meta = dict(symbol="BTC-USD", currency="USD", regularMarketPrice=12.125,
                    regularMarketTime=int(NOW.timestamp()))
        for change in ({}, {"symbol": "OTHER"}, {"currency": "EUR"},
                       {"regularMarketPrice": None}, {"regularMarketTime": 0}):
            get.return_value = json.dumps({"chart": {"result": [{"meta": meta | change}]}})
            if change:
                with self.assertRaises(ValueError):
                    price("BTC-USD", "USD")
            else:
                result = price("BTC-USD", "USD")
                self.assertEqual((result.value, result.timestamp), (12.125, NOW))


class DigestTest(unittest.TestCase):
    def test_two_leads_five_sections_nine_quotes_and_links(self):
        articles = stories()
        prices = {s: Price(10.123, NOW - timedelta(minutes=5), SOURCE) for _, s, _ in INSTRUMENTS}
        messages = render(articles, prices, NOW)
        text = "\n".join(messages)
        self.assertTrue(text.startswith("**Top stories · 25 Dec 2026**"))
        self.assertEqual(text.count("• "), 12)
        self.assertEqual(text.count("25 Dec 06:55"), 9)
        for item in articles:
            self.assertIn(f"{item.title}. [example.org](<{item.link}>)", text)
        for section in SEARCH:
            self.assertIn(f"**{section}**", text)
        self.assertLess(len(text.split()), 400)
        self.assertTrue(all(size(message) <= 2000 for message in messages))

    def test_no_fabrication_and_stale_label(self):
        prices = {"^GSPC": Price(100, NOW - timedelta(days=2), SOURCE),
                  "^DJI": Price(999, NOW + timedelta(seconds=60), SOURCE)}
        lines = list(quote_lines(prices, NOW))
        self.assertIn("23 Dec 07:00 (older than 24h)", lines[1])
        self.assertEqual(lines[2], "Dow — unavailable")
        self.assertEqual(lines[-1], "Bitcoin (USD) — unavailable")
        with self.assertRaises(IncompleteDigest):
            render(stories()[:-1], {}, NOW)

    def test_drop_repeat_coverage_and_prioritize_ai(self):
        articles = stories() + [
            Article(WORLD, "Countries sign a historic peace agreement today", SOURCE, NOW, 0),
            Article(TECH, "Streaming service adds new language options", SOURCE + "/tv", NOW, 0),
        ]
        result = select(articles)
        self.assertEqual(result[TOP][0].title, HEADLINES[TOP][0])
        self.assertEqual(result[TECH][0].title, HEADLINES[TECH][1])
        self.assertNotIn(SOURCE, [a.link for a in result[WORLD]])

    def test_limited_local_coverage_is_preserved(self):
        lead = Article(TOP, HEADLINES[VIETNAM][0], SOURCE + "/front", NOW, 0)
        result = select([lead, *stories()])
        self.assertEqual(list(result), [TOP, *SEARCH])
        self.assertEqual([a.title for a in result[VIETNAM]], HEADLINES[VIETNAM])
        self.assertNotIn(lead, result[TOP])

    def test_skip_speculative_stock_picks(self):
        title = "This Dividend King Has the Setup to Beat the Market"
        self.assertIsNone(article(MARKETS, title, SOURCE, NOW, 0, NOW))

    def test_split_boundaries_and_long_urls(self):
        self.assertEqual(split_messages(["x" * 1997, "a"]), ["x" * 1997 + "\n\na"])
        self.assertEqual(split_messages(["x" * 1997, "📰"]), ["x" * 1997, "📰"])
        long = [Article(a.section, a.title, a.link + "x" * 870, NOW, a.rank) for a in stories()]
        parts = render(long, {}, NOW)
        self.assertGreater(len(parts), 1)
        self.assertTrue(all(size(part) <= 2000 for part in parts))
        self.assertTrue(all(any(a.link in part for part in parts) for a in long))


class ScheduleTest(unittest.TestCase):
    def test_vietnam_midnight_utc(self):
        self.assertEqual(next_run(NOW - timedelta(seconds=1)), NOW)
        self.assertEqual(next_run(NOW), NOW)
        self.assertEqual(next_run(NOW + timedelta(seconds=1)), NOW + timedelta(days=1))

    @patch("newsbot.__main__.time.sleep")
    @patch("newsbot.__main__.run")
    @patch("newsbot.__main__.datetime")
    def test_incomplete_run_retries_before_delivery(self, clock, run, sleep):
        clock.now.side_effect = [NOW, NOW, KeyboardInterrupt]
        run.side_effect = [IncompleteDigest("missing data"), None]
        with self.assertLogs(level="WARNING"), self.assertRaises(KeyboardInterrupt):
            schedule("test")
        sleep.assert_called_once_with(300)
        self.assertEqual(run.call_count, 2)

    @patch.dict(os.environ, {}, clear=True)
    @patch("sys.argv", ["newsbot", "--dry-run"])
    @patch("newsbot.__main__.collect", return_value=(stories(), {}))
    @patch("newsbot.__main__.datetime")
    @patch("newsbot.__main__.deliver")
    @patch("builtins.print")
    def test_preview_never_posts(self, output, send, clock, collect):
        clock.now.return_value = NOW
        main()
        output.assert_called_once()
        send.assert_not_called()


class DiscordTest(unittest.TestCase):
    url = "https://discord.com/api/webhooks/123/" + "placeholder"

    def test_wrong_or_missing_webhook(self):
        for url in ("", self.url.replace("discord.com", "example.org"), self.url + "?thread_id=42"):
            with self.assertRaises(DeliveryError):
                validate_webhook(url)

    @patch("newsbot.discord.build_opener")
    @patch("newsbot.discord.time.sleep")
    def test_rate_limit_and_delivery_order(self, sleep, opener):
        client = opener.return_value
        limit = HTTPError(self.url, 429, "", {}, io.BytesIO(b'{"retry_after":1.25}'))
        client.open.side_effect = [limit, io.BytesIO(), io.BytesIO()]
        deliver(self.url, ["first", "second"])
        sleep.assert_called_once_with(1.25)
        requests = [call.args[0] for call in client.open.call_args_list]
        self.assertTrue(all(req.full_url == self.url + "?wait=true" for req in requests))
        bodies = [json.loads(req.data) for req in requests]
        self.assertEqual([b["content"] for b in bodies], ["first", "first", "second"])
        self.assertEqual(bodies[0]["allowed_mentions"], {"parse": []})

    @patch("newsbot.discord.build_opener")
    def test_ambiguous_timeout_never_retried_or_leaked(self, opener):
        client = opener.return_value
        client.open.side_effect = TimeoutError(self.url)
        with self.assertRaises(DeliveryError) as error:
            deliver(self.url, ["first", "second"])
        self.assertNotIn(self.url, str(error.exception))
        client.open.assert_called_once()
