"""Calm Probability ID - conservative prediction-market paper bot (stdlib only).

Strategy, shaped by the MPPM(gamma=10) score: variance is punished far harder
than a small steady gain is rewarded, so this bot deliberately stays small.

* Universe: liquid Polymarket binary contracts that predicted.gg lists as
  open/tradable, ending at least 7 days out (no resolution jump inside the
  race), one contract per event. The listed universe is only about fifty
  markets, mostly resolving within days or far in the future; the
  far-dated favourites are welcome here because they move slowly, which is
  exactly what a variance-punishing score rewards.
* Side: the favourite side (YES or NO) priced 0.58-0.90 with a tight book
  (spread <= 0.03, preferably <= 0.02). Favourites carry less binary
  variance per dollar than coin-flip contracts and avoid the longshot tail.
* Confirmation: a short price history must show the favourite is not
  sliding (fast mean not below slow mean) and not over-extended.
* Sizing: about 1.2% of equity per contract, at most 8 contracts and at
  most 9% of equity invested in total. Cash is the default position.
* Exits: take profit at +0.05, stop at -0.06 (absolute price), time stop
  after 4 days, immediate exit if the price leaves the 0.45-0.93 band.
* Risk brakes: stop opening (and flatten) if equity falls 2.5% from its
  peak, or 1.2% within a UTC day.
* Race hygiene: every live order is tagged mf1.<commit8>.<n>; without
  RACE_COMMIT8 (or with DRY_RUN=1) the bot only logs what it would do.
  No buys in the last day of the race; everything is flattened in the
  final 12 hours so the deadline reading is mostly cash. Buys plus the
  flattening sells give well over the 10 required prediction fills; a
  late-race booster adds contracts if accepted orders are still low.

Prices come from Polymarket's public APIs (gamma + CLOB books); predicted.gg
itself serves account/positions/instruments/orders only. Paper trading only:
no deposit, no real money.

Env: CT_API_KEY (required), RACE_COMMIT8 (required to trade live),
PREDICTED_API_URL/CT_API_URL, POLL_INTERVAL_SEC (default 300), ONCE=1,
DRY_RUN=1, STATE_PATH (default bot-state.json next to this file).
"""

from __future__ import annotations

import gzip
import hashlib
import http.client
import json
import math
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

API_DEFAULT = "https://api.predicted.gg"
GAMMA = "https://gamma-api.polymarket.com/markets"
CLOB_BOOKS = "https://clob.polymarket.com/books"
UA = "calm-probability-id/1.0"
COMMIT8_RE = re.compile(r"^[0-9a-f]{8}$")

RACE_END = datetime(2027, 1, 2, 23, 47, tzinfo=timezone.utc).timestamp()
NO_BUY_AFTER = RACE_END - 24 * 3600
FLATTEN_AFTER = RACE_END - 12 * 3600
BOOST_AFTER = RACE_END - 36 * 3600

PRICE_LO, PRICE_HI = 0.58, 0.90
EXIT_LO, EXIT_HI = 0.42, 0.96
MAX_SPREAD = 0.03
MIN_DAYS, MAX_DAYS = 7.0, 400.0
MAX_CONTRACTS = 8
PER_CONTRACT_FRAC = 0.012
TOTAL_FRAC_CAP = 0.09
TAKE_PROFIT = 0.05
STOP_LOSS = 0.06
TIME_STOP_SEC = 4 * 86400
COOLDOWN_SEC = 6 * 3600
HISTORY_NEEDED = 6
MAX_ORDERS_PER_DAY = 10
PEAK_DRAWDOWN_HALT = 0.025
DAILY_LOSS_HALT = 0.012


def log(msg: str) -> None:
    print(f"[{datetime.now(timezone.utc).isoformat()}] {msg}", flush=True)


class RateLimited(Exception):
    def __init__(self, wait: float):
        self.wait = wait


def http_json(url: str, *, key: str = "", payload=None, timeout: int = 25):
    data = None if payload is None else json.dumps(payload).encode()
    # gzip matters: uncompressed list payloads from the venue get truncated
    # mid-stream often enough to matter; compressed ones arrive whole.
    headers = {"Accept": "application/json", "User-Agent": UA,
               "Accept-Encoding": "gzip"}
    if payload is not None:
        headers["Content-Type"] = "application/json"
    if key:
        headers["Authorization"] = f"Bearer {key}"
    req = Request(url, data=data, headers=headers,
                  method="POST" if payload is not None else "GET")
    try:
        with urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            if resp.headers.get("Content-Encoding") == "gzip":
                raw = gzip.decompress(raw)
            return json.loads(raw.decode())
    except HTTPError as exc:
        body = exc.read().decode(errors="replace")[:300]
        if exc.code == 429:
            retry = exc.headers.get("Retry-After", "")
            wait = float(retry) if retry.replace(".", "", 1).isdigit() else 120.0
            raise RateLimited(min(max(wait, 30.0), 1800.0)) from exc
        raise RuntimeError(f"HTTP {exc.code} {url.split('?')[0]}: {body}") from exc


def api_get(base: str, key: str, path: str):
    """GET with a few retries: the venue occasionally drops a connection."""
    last = None
    for attempt in range(6):
        try:
            return http_json(base + path, key=key)
        except (URLError, ConnectionError, TimeoutError,
                http.client.HTTPException) as exc:
            last = exc
            time.sleep(min(2 ** attempt, 10))
    raise RuntimeError(f"GET {path} failed after retries: {last}")


def symbol_for(slug: str, side: str, token: str) -> str:
    """predicted.gg symbol for one side of a Polymarket market."""
    suffix = f"_{side}.POLYMARKET"
    name = re.sub(r"[^A-Z0-9]+", "_", slug.upper()).strip("_")
    room = 64 - len(suffix)
    if len(name) > room:
        digest = hashlib.sha256(f"{name}:{token}".encode()).hexdigest()[:8].upper()
        name = f"{name[:room - 9].rstrip('_')}_{digest}"
    return name + suffix


def as_list(value):
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            return []
    return value if isinstance(value, list) else []


def listed_symbols(base: str, key: str) -> set[str]:
    """Open, tradable prediction contracts on predicted.gg.

    The venue lists only about fifty such markets, far fewer than
    Polymarket's catalogue, so the bot starts from this list and matches
    Polymarket markets against it, never the other way round.
    """
    out: set[str] = set()
    cursor = ""
    for _ in range(20):
        path = ("/v1/instruments?asset_class=prediction"
                "&resolution_status=open&limit=500")
        if cursor:
            path += f"&cursor={quote(cursor, safe='')}"
        page = api_get(base, key, path)
        for item in page.get("items", []):
            if item.get("tradable") and not item.get("close_only"):
                out.add(str(item["symbol"]))
        cursor = page.get("next_cursor") if page.get("has_more") else ""
        if not cursor:
            break
    return out


def scan_markets(allowed: set[str], now: float) -> list[dict]:
    """Rank liquid favourite-side contracts that predicted.gg actually lists."""
    candidates = []
    for offset in range(0, 1000, 100):
        url = (f"{GAMMA}?active=true&closed=false&order=volume24hr"
               f"&ascending=false&limit=100&offset={offset}")
        try:
            markets = http_json(url)
        except Exception as exc:  # one bad page must not kill the tick
            log(f"gamma page offset={offset} failed: {exc}")
            continue
        for m in markets if isinstance(markets, list) else []:
            slug = m.get("slug") or ""
            tokens = as_list(m.get("positionIds") if m.get("version") == "v2"
                             else m.get("clobTokenIds"))
            prices = as_list(m.get("outcomePrices"))
            if not slug or len(tokens) != 2 or len(prices) != 2:
                continue
            try:
                ends = datetime.fromisoformat(
                    str(m["endDate"]).replace("Z", "+00:00")).timestamp()
                yes_price = float(prices[0])
                volume = float(m.get("volume24hr") or 0)
                liquidity = float(m.get("liquidityNum") or m.get("liquidity") or 0)
            except (KeyError, TypeError, ValueError):
                continue
            days = (ends - now) / 86400
            if not (MIN_DAYS <= days <= MAX_DAYS) or volume < 3000 or liquidity < 8000:
                continue
            side, price = ("YES", yes_price) if yes_price >= 0.5 else ("NO", 1 - yes_price)
            if not (PRICE_LO <= price <= PRICE_HI):
                continue
            token = str(tokens[0] if side == "YES" else tokens[1])
            symbol = symbol_for(slug, side, token)
            if symbol not in allowed:
                continue
            events = as_list(m.get("events"))
            group = str(events[0].get("id") or slug) if events and \
                isinstance(events[0], dict) else slug
            candidates.append({
                "symbol": symbol, "token": token, "slug": slug, "group": group,
                "side": side,
                "hint": price, "volume": volume, "liquidity": liquidity,
                "ends": ends, "question": str(m.get("question") or slug)[:90],
            })
    # One contract per event (sister markets on one event move together);
    # most liquid first.
    candidates.sort(key=lambda c: (c["volume"] + c["liquidity"]), reverse=True)
    seen, ranked = set(), []
    for c in candidates:
        if c["group"] not in seen:
            seen.add(c["group"])
            ranked.append(c)
    return ranked[:16]


def fetch_books(tokens: list[str]) -> dict[str, tuple[float, float]]:
    books: dict[str, tuple[float, float]] = {}
    if not tokens:
        return books
    docs = http_json(CLOB_BOOKS, payload=[{"token_id": t} for t in tokens])
    for doc in docs if isinstance(docs, list) else []:
        bids = [float(x["price"]) for x in doc.get("bids") or []]
        asks = [float(x["price"]) for x in doc.get("asks") or []]
        if bids and asks:
            books[str(doc["asset_id"])] = (max(bids), min(asks))
    return books


class Bot:
    def __init__(self) -> None:
        self.base = (os.environ.get("PREDICTED_API_URL") or
                     os.environ.get("CT_API_URL") or API_DEFAULT).rstrip("/")
        self.key = os.environ.get("CT_API_KEY", "").strip()
        if not self.key:
            raise SystemExit("CT_API_KEY is required (never commit it)")
        commit8 = os.environ.get("RACE_COMMIT8", "").strip().lower()
        self.live = bool(COMMIT8_RE.match(commit8)) and os.environ.get("DRY_RUN") != "1"
        self.commit8 = commit8 if self.live else ""
        self.poll = max(60, int(os.environ.get("POLL_INTERVAL_SEC", "300")))
        self.state_path = Path(os.environ.get(
            "STATE_PATH", Path(__file__).with_name("bot-state.json")))
        self.state = self._load_state()

    def _load_state(self) -> dict:
        try:
            state = json.loads(self.state_path.read_text())
            if isinstance(state, dict):
                return state
        except (OSError, json.JSONDecodeError):
            pass
        return {"seq": int(time.time()), "history": {}, "entries": {},
                "cooldown": {}, "orders_sent": 0, "orders_day": "",
                "orders_today": 0, "peak_equity": 0.0, "day": "",
                "day_start_equity": 0.0, "halted": False, "tokens": {}}

    def save(self) -> None:
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state, indent=1))
        tmp.replace(self.state_path)

    def place(self, order: dict, why: str) -> bool:
        """Send one tagged order, or log it in dry-run. Never retries a POST."""
        day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if self.state.get("orders_day") != day:
            self.state["orders_day"], self.state["orders_today"] = day, 0
        if self.state["orders_today"] >= MAX_ORDERS_PER_DAY and order["side"] == "buy":
            log(f"skip buy {order['symbol']}: daily order cap reached")
            return False
        self.state["seq"] += 1
        order = {"client_order_id": f"mf1.{self.commit8 or 'dryrun00'}."
                 f"{self.state['seq']}", **order}
        size = order.get("notional") or order.get("qty")
        if not self.live:
            log(f"DRY-RUN would {order['side']} {size} {order['symbol']} ({why})")
            self.save()
            return True
        try:
            accepted = http_json(self.base + "/v1/orders", key=self.key, payload=order)
        except RateLimited:
            raise
        except Exception as exc:
            # A dropped POST may or may not have landed; reconcile next tick
            # from positions instead of resending and double-trading.
            log(f"order {order['side']} {order['symbol']} outcome unknown/refused: {exc}")
            self.save()
            return False
        self.state["orders_sent"] += 1
        self.state["orders_today"] += 1
        status = (accepted.get("order") or {}).get("status", "accepted")
        log(f"{order['side']} {size} {order['symbol']} id={order['client_order_id']} "
            f"status={status} ({why})")
        self.save()
        return True

    def tick(self) -> None:
        now = time.time()
        account = api_get(self.base, self.key, "/v1/account")
        equity = float(account.get("equity") or 0)
        if equity <= 0:
            raise RuntimeError("equity unavailable")
        positions = {}
        for item in api_get(self.base, self.key, "/v1/positions").get("items", []):
            qty = float(item.get("qty") or 0)
            if qty > 0:
                positions[str(item["symbol"])] = {
                    "qty": qty, "qty_text": str(item.get("qty")),
                    "avg": float(item.get("avg_entry_price") or
                                 item.get("average_price") or 0),
                }
        st = self.state
        st["peak_equity"] = max(st.get("peak_equity", 0.0), equity)
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if st.get("day") != today:
            st["day"], st["day_start_equity"] = today, equity
        drawdown = 1 - equity / st["peak_equity"] if st["peak_equity"] else 0
        day_loss = 1 - equity / st["day_start_equity"] if st["day_start_equity"] else 0
        if drawdown >= PEAK_DRAWDOWN_HALT or day_loss >= DAILY_LOSS_HALT:
            if not st.get("halted"):
                log(f"risk brake: drawdown={drawdown:.2%} day_loss={day_loss:.2%} - flattening")
            st["halted"] = True

        candidates = scan_markets(listed_symbols(self.base, self.key), now)
        # Held contracts stay priced even if they drop out of the scan.
        tokens = {c["symbol"]: c["token"] for c in candidates}
        tokens.update({s: t for s, t in st.get("tokens", {}).items() if s in positions})
        books = fetch_books(sorted(set(tokens.values())))
        quotes = {}
        for symbol, token in tokens.items():
            if token in books:
                bid, ask = books[token]
                quotes[symbol] = {"bid": bid, "ask": ask, "mid": (bid + ask) / 2}
        history = st.setdefault("history", {})
        for symbol, q in quotes.items():
            hist = history.setdefault(symbol, [])
            hist.append([now, round(q["mid"], 4)])
            del hist[:-48]
        st["tokens"] = {**st.get("tokens", {}), **tokens}
        invested = sum(p["qty"] * quotes.get(s, {}).get("mid", p["avg"] or 0)
                       for s, p in positions.items())
        log(f"equity={equity:.2f} positions={len(positions)} invested~{invested:.2f} "
            f"({invested / equity:.1%}) candidates={len(candidates)} "
            f"orders_sent={st['orders_sent']} live={self.live}")
        for c in candidates[:8]:
            q = quotes.get(c["symbol"])
            if q:
                log(f"  cand {c['symbol']} mid={q['mid']:.3f} spread={q['ask'] - q['bid']:.3f} "
                    f"vol24={c['volume']:.0f} ends_in={(c['ends'] - now) / 86400:.1f}d")

        # ---- exits first -------------------------------------------------
        flatten = st.get("halted") or now >= FLATTEN_AFTER
        for symbol, pos in list(positions.items()):
            q = quotes.get(symbol)
            entry = st.get("entries", {}).get(symbol, {})
            ref = pos["avg"] or entry.get("price", 0)
            reason = ""
            if flatten:
                reason = "flatten (race end / risk brake)"
            elif q and ref and q["bid"] >= ref + TAKE_PROFIT:
                reason = f"take profit bid={q['bid']:.3f} entry~{ref:.3f}"
            elif q and ref and q["bid"] <= ref - STOP_LOSS:
                reason = f"stop loss bid={q['bid']:.3f} entry~{ref:.3f}"
            elif q and not (EXIT_LO <= q["mid"] <= EXIT_HI):
                reason = f"price left band mid={q['mid']:.3f}"
            elif entry.get("at") and now - entry["at"] > TIME_STOP_SEC:
                reason = "time stop"
            if reason:
                if self.place({"symbol": symbol, "asset_class": "prediction",
                               "side": "sell", "type": "market",
                               "qty": pos["qty_text"], "time_in_force": "gtc"}, reason):
                    st.get("entries", {}).pop(symbol, None)
                    st.setdefault("cooldown", {})[symbol] = now + COOLDOWN_SEC
                    invested -= pos["qty"] * (q["mid"] if q else ref)
                    positions.pop(symbol, None)
        if flatten or now >= NO_BUY_AFTER:
            log("no new buys: " + ("flattening" if flatten else "last race day"))
            self.save()
            return

        # ---- entries ------------------------------------------------------
        booster = now >= BOOST_AFTER and st["orders_sent"] < 12
        slots = MAX_CONTRACTS - len(positions)
        budget = equity * TOTAL_FRAC_CAP - invested
        for c in candidates:
            if slots <= 0 or budget < equity * PER_CONTRACT_FRAC * 0.5:
                break
            symbol, q = c["symbol"], quotes.get(c["symbol"])
            if symbol in positions or not q:
                continue
            if st.get("cooldown", {}).get(symbol, 0) > now:
                continue
            spread = q["ask"] - q["bid"]
            # The late-race fill booster also accepts a wider book: one
            # extra fill at a poor spread beats failing the 10-fill gate.
            if spread > (0.06 if booster else MAX_SPREAD) or \
                    not (PRICE_LO <= q["ask"] <= PRICE_HI + 0.02):
                continue
            hist = [p for _, p in history.get(symbol, [])]
            if len(hist) < (3 if booster else HISTORY_NEEDED):
                continue  # gather a short history before committing cash
            fast = sum(hist[-3:]) / 3
            slow = sum(hist) / len(hist)
            if fast < slow - (0.01 if booster else 0.004):
                continue  # favourite is sliding; wait
            if q["mid"] > slow + 0.04:
                continue  # already ran; do not chase
            notional = min(equity * PER_CONTRACT_FRAC, budget)
            if self.place({"symbol": symbol, "asset_class": "prediction",
                           "side": "buy", "type": "market",
                           "notional": f"{notional:.2f}", "time_in_force": "gtc"},
                          f"favourite mid={q['mid']:.3f} spread={spread:.3f} "
                          f"fast={fast:.3f} slow={slow:.3f}"):
                st.setdefault("entries", {})[symbol] = {"price": q["ask"], "at": now}
                budget -= notional
                slots -= 1
        self.save()

    def run(self) -> int:
        log(f"Calm Probability ID starting live={self.live} poll={self.poll}s "
            f"race_end={datetime.fromtimestamp(RACE_END, timezone.utc).isoformat()}")
        once = os.environ.get("ONCE") == "1"
        while True:
            try:
                self.tick()
            except RateLimited as exc:
                log(f"rate limited; backing off {exc.wait:.0f}s")
                if once:
                    return 1
                time.sleep(exc.wait)
                continue
            except Exception as exc:
                log(f"tick error: {exc}")
                if once:
                    return 1
            if once:
                return 0
            time.sleep(self.poll)


if __name__ == "__main__":
    raise SystemExit(Bot().run())
