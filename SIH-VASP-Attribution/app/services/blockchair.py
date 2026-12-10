"""Blockchair Ethereum API client with disk caching and offline fixture fallback.

Rate-limit policy: Blockchair free tier allows ~30 req/min.
We cache every response to data/cache/ so repeated lookups are instant.
"""

from __future__ import annotations

import hashlib
import json
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent.parent
CACHE_DIR = BASE_DIR / "data" / "cache"
FIXTURE_DIR = BASE_DIR / "data" / "fixtures"
CACHE_DIR.mkdir(parents=True, exist_ok=True)

_BLOCKCHAIR_BASE = "https://api.blockchair.com/ethereum"
_HEADERS = {"User-Agent": "SIH-VASP-Attribution/1.0 (+github:sih-vasp)"}
_TIMEOUT = 20
_MAX_TX_HASHES_PER_BATCH = 10  # Blockchair allows up to 10 in one call


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _cache_key(url: str) -> Path:
    slug = hashlib.md5(url.encode()).hexdigest()
    return CACHE_DIR / f"{slug}.json"


def _fetch(url: str, *, force_live: bool = False) -> dict:
    """Fetch a URL with cache-first strategy (24 h TTL)."""
    cache_path = _cache_key(url)
    if not force_live and cache_path.is_file():
        age = time.time() - cache_path.stat().st_mtime
        if age < 86_400:  # 24 h
            return json.loads(cache_path.read_text(encoding="utf-8"))

    # Try live network
    try:
        req = urllib.request.Request(url, headers=_HEADERS)
        with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
            raw = resp.read().decode("utf-8")
        data = json.loads(raw)
        cache_path.write_text(json.dumps(data), encoding="utf-8")
        return data
    except Exception as exc:
        # Fall back to stale cache if available
        if cache_path.is_file():
            return json.loads(cache_path.read_text(encoding="utf-8"))
        raise RuntimeError(f"Blockchair fetch failed and no cache: {exc}") from exc


def _fixture_path(address: str) -> Path:
    return FIXTURE_DIR / f"addr_{address.lower()}.json"


def _tx_fixture_path(tx_hash: str) -> Path:
    return FIXTURE_DIR / f"tx_{tx_hash.lower()}.json"


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

class Transaction:
    """Minimal normalised Ethereum transaction."""
    __slots__ = ("hash", "sender", "recipient", "value_eth", "timestamp")

    def __init__(self, hash: str, sender: str, recipient: str, value_eth: float, timestamp: datetime):
        self.hash = hash
        self.sender = sender.lower()
        self.recipient = recipient.lower()
        self.value_eth = value_eth
        self.timestamp = timestamp

    def age_days(self) -> float:
        return (datetime.now(timezone.utc) - self.timestamp).total_seconds() / 86_400


def fetch_recent_tx_hashes(address: str, limit: int = 15) -> list[str]:
    """Return up to *limit* recent transaction hashes for *address*.

    Uses transactions_instead_of_calls=true so ERC-20 transfers are included.
    Returns [] on fixture fallback if no live data.
    """
    address = address.lower()
    fixture = _fixture_path(address)
    if fixture.is_file():
        # Fixtures may have been exported by Windows tools that add a UTF-8 BOM.
        data = json.loads(fixture.read_text(encoding="utf-8-sig"))
        return data.get("transactions", [])[:limit]

    url = (
        f"{_BLOCKCHAIR_BASE}/dashboards/address/{address}"
        f"?transactions_instead_of_calls=true&limit={limit}"
    )
    try:
        data = _fetch(url)
        addr_key = address
        if addr_key not in data.get("data", {}):
            # Blockchair returns the checksummed form; find it
            addr_key = next(iter(data.get("data", {})), address)
        tx_hashes = data["data"][addr_key].get("transactions") or []
        return [h.lower() for h in tx_hashes[:limit]]
    except Exception:
        return []


def fetch_transactions(tx_hashes: list[str]) -> list[Transaction]:
    """Batch-fetch full transaction details for up to *_MAX_TX_HASHES_PER_BATCH* hashes.

    Returns a list of normalised Transaction objects.
    """
    if not tx_hashes:
        return []

    results: list[Transaction] = []
    # Split into batches of 10
    batches = [tx_hashes[i:i + _MAX_TX_HASHES_PER_BATCH] for i in range(0, len(tx_hashes), _MAX_TX_HASHES_PER_BATCH)]

    for batch in batches:
        # Check fixtures first
        fixture_data: dict[str, dict] = {}
        live_needed: list[str] = []
        for h in batch:
            fp = _tx_fixture_path(h)
            if fp.is_file():
                fixture_data[h] = json.loads(fp.read_text(encoding="utf-8-sig"))
            else:
                live_needed.append(h)

        fetched: dict[str, dict] = dict(fixture_data)

        if live_needed:
            url = f"{_BLOCKCHAIR_BASE}/dashboards/transactions/{','.join(live_needed)}"
            try:
                data = _fetch(url)
                raw_data = data.get("data", {})
                for h, payload in raw_data.items():
                    fetched[h.lower()] = payload
            except Exception:
                pass  # use whatever fixture data we have

        for h in batch:
            payload = fetched.get(h.lower())
            if not payload:
                continue
            tx_info = payload.get("transaction") or payload
            sender = (tx_info.get("sender") or "").lower()
            recipient = (tx_info.get("recipient") or "").lower()
            value_wei = int(tx_info.get("value") or 0)
            value_eth = value_wei / 1e18
            time_str = tx_info.get("time") or tx_info.get("block_time") or ""
            try:
                ts = datetime.strptime(time_str, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
            except Exception:
                ts = datetime.now(timezone.utc)

            if sender and recipient:
                results.append(Transaction(
                    hash=h,
                    sender=sender,
                    recipient=recipient,
                    value_eth=value_eth,
                    timestamp=ts,
                ))

    return results
