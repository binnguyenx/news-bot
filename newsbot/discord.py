"""One incoming webhook, scoped to one channel. Never log the URL."""

import json
import re
import time
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .http import NETWORK_ERRORS


class DeliveryError(Exception):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def validate_webhook(url):
    if not re.fullmatch(r"https://(?:canary\.|ptb\.)?discord(?:app)?\.com/api/(?:v\d+/)?webhooks/\d+/[\w.-]+", url):
        raise DeliveryError("Set DISCORD_WEBHOOK_URL to a Discord channel webhook URL.")


def deliver(url, messages):
    validate_webhook(url)
    client = build_opener(NoRedirect())
    for number, message in enumerate(messages, start=1):
        payload = {"content": message, "allowed_mentions": {"parse": []}, "flags": 4}
        request = Request(url + "?wait=true", data=json.dumps(payload).encode(),
                          headers={"Content-Type": "application/json", "User-Agent": "NewsDigest/1.0"})
        # A timeout may mean Discord already accepted this message. Retry only explicit 429s.
        for attempt in range(4):
            try:
                with client.open(request, timeout=20) as response:
                    response.read()
                break
            except HTTPError as error:
                if error.code == 429 and attempt < 3:
                    try:
                        delay = float(json.loads(error.read())["retry_after"])
                        if 0 < delay <= 300:
                            time.sleep(delay)
                            continue
                    except (ValueError, KeyError, TypeError, *NETWORK_ERRORS):
                        pass
                raise DeliveryError(f"Message {number} rejected (HTTP {error.code}).") from None
            except NETWORK_ERRORS:
                raise DeliveryError(f"Delivery of message {number} could not be confirmed.") from None
