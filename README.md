# Morning news for Discord

A Python bot that starts a fresh news search every day at **07:00 Asia/Ho_Chi_Minh** and sends the digest to the channel connected to one incoming Discord webhook. Delivery follows collection, usually a few seconds later.

## Preview

Use Python 3.11+ with system time zone data. No API key or Python package installation is needed for the preview.

```sh
python3 -m newsbot --dry-run
```

This fetches live data, prints the digest with message boundaries, and never contacts Discord.

## Start the daily bot

1. In the destination Discord channel, open **Edit Channel → Integrations → Webhooks**. Create a webhook, confirm its channel, then copy its URL.
2. Run `cp .env.example .env` and paste the URL after `DISCORD_WEBHOOK_URL=` in the new file. Keep it private. Git and the Docker build context exclude this file.
3. On a machine that stays online, run the following commands from the repository root.

```sh
docker compose up -d --build
docker compose logs -f digest
```

The log shows the next scheduled run. Use `docker compose down` to stop. For a real, immediate test post, run `docker compose run --rm digest --once`. This sends a separate digest and leaves the regular schedule unchanged.

### Without Docker

Export the variable in the process environment. To use the same local `.env` file in a POSIX shell, run the following.

```sh
set -a
. ./.env
set +a
python3 -m newsbot
```

Run just one scheduler per channel and leave it running. Alternatively use `python3 -m newsbot --once` with an external scheduler at 00:00 UTC. The built-in scheduler waits for the next 07:00 on startup. It does not backfill days when the host was off.

## How it chooses stories

- Each run queries Yahoo Finance news search for five topics and scans English-language publisher feeds including BBC, CNBC, the Guardian, VnExpress International and TechCrunch. Only dated stories from the preceding 24 hours with HTTPS source links are eligible.
- The two leads are ranked by front-page placement and overlapping coverage across publishers. Headline similarity helps remove repeat stories. These are heuristics and can miss a duplicate or a major story.
- Each of the five sections has two more stories. The bot preserves publisher headline wording and links, adding punctuation and escaping Discord formatting. It does not generate claims or numbers. Tech and AI prioritizes one AI story when available.
- A separate markets table shows six indices in points, gold and WTI crude futures in USD per troy ounce and barrel, and Bitcoin in USD. Each price and timestamp come from the same Yahoo Finance quote. Times are in Vietnam time. Prices can be delayed. Quotes older than 24 hours are labeled, including on weekends. Missing, future-dated or more than seven-day-old quotes appear as unavailable.
- The entire digest stays below 400 whitespace-separated words. Messages keep whole stories and URLs together and stay within 2,000 UTF-16 units each. Mentions and link previews are disabled.
- Public endpoints can change or rate-limit requests. If the news is insufficient for a complete digest, the scheduler retries twice at five-minute intervals, then skips that day. It retries Discord rate limits but stops on an ambiguous delivery error to avoid duplicate posts. Check the logs for partial delivery.

## Tests

```sh
python3 -m unittest -v
```

Tests use fixed inputs and mocked HTTP calls. They do not require secrets or access to the internet.
