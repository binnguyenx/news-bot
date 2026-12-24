import argparse
import logging
import os
import time
from datetime import UTC, datetime, timedelta

from .digest import ZONE, IncompleteDigest, render
from .discord import DeliveryError, deliver, validate_webhook
from .sources import collect


def next_run(now):
    local = now.astimezone(ZONE)
    target = local.replace(hour=7, minute=0, second=0, microsecond=0)
    return target if local <= target else target + timedelta(days=1)


def run(url, dry_run=False):
    articles, prices = collect(datetime.now(UTC))
    messages = render(articles, prices, datetime.now(UTC))
    if dry_run:
        print("\n\n--- next Discord message ---\n\n".join(messages))
    else:
        deliver(url, messages)
        logging.info("Posted %d message(s)", len(messages))


def schedule(url):
    while True:
        target = next_run(datetime.now(UTC))
        logging.info("Next run at %s", target.isoformat())
        while (remaining := (target - datetime.now(UTC)).total_seconds()) > 0:
            time.sleep(min(60, remaining))
        for attempt in range(3):
            try:
                run(url)
                break
            except IncompleteDigest as error:
                logging.warning("%s", error)
                if attempt < 2:
                    time.sleep(300)
            except DeliveryError as error:
                logging.error("%s", error)
                break


def main():
    parser = argparse.ArgumentParser(description="Daily Discord news at 07:00 Vietnam time")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--once", action="store_true", help="Post now and exit")
    modes.add_argument("--dry-run", action="store_true", help="Preview live results without posting")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    url = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
    try:
        if not args.dry_run:
            validate_webhook(url)
        if args.once or args.dry_run:
            run(url, args.dry_run)
        else:
            schedule(url)
    except (DeliveryError, IncompleteDigest) as error:
        parser.exit(1, f"{error}\n")
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
