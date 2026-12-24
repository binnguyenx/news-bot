"""Small, bounded HTTP client. Only idempotent reads are retried here."""

import time
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.request import Request, urlopen

NETWORK_ERRORS = (OSError, HTTPException)


def get(url: str) -> bytes:
    request = Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; NewsDigest/1.0)"})
    for attempt in range(2):
        try:
            with urlopen(request, timeout=10) as response:
                data = response.read(4_000_001)
            if len(data) > 4_000_000:
                raise ValueError("Oversized response")
            return data
        except NETWORK_ERRORS as error:
            if attempt or (isinstance(error, HTTPError) and error.code < 500):
                raise
            time.sleep(1)
