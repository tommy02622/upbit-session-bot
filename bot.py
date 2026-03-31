from __future__ import annotations

import argparse
import hashlib
import json
import logging
import math
import os
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import unquote, urlencode

import jwt
import requests


LOGGER = logging.getLogger("upbit-bot")


class UpbitApiError(RuntimeError):
    def __init__(self, status_code: int, name: Optional[str], message: str):
        self.status_code = status_code
        self.name = name
        self.message = message
        super().__init__(f"[{status_code}] {name or 'UnknownError'}: {message}")


class RateLimiter:
    def __init__(self) -> None:
        # (capacity, window_seconds)
        self.cfg = {
            "candle": (10, 1),
            "default": (30, 1),
            "order": (8, 1),
        }
        self.state: Dict[str, Dict[str, float]] = {}

    def _window_start(self, now: float, window: int) -> int:
        return int(now // window * window)

    def acquire(self, group: str) -> None:
        cap, window = self.cfg.get(group, (10, 1))
        now = time.time()
        ws = self._window_start(now, window)
        slot = self.state.get(group, {"remaining": cap, "window_start": ws})

        if int(slot["window_start"]) != ws:
            slot = {"remaining": cap, "window_start": ws}

        if slot["remaining"] <= 0:
            sleep_for = ws + window - now + 0.01
            if sleep_for > 0:
                LOGGER.debug("Rate limit sleep: group=%s sleep=%.3f", group, sleep_for)
                time.sleep(sleep_for)
            now = time.time()
            ws = self._window_start(now, window)
            slot = {"remaining": cap, "window_start": ws}

        slot["remaining"] -= 1
        self.state[group] = slot

    def update_from_header(self, header_value: Optional[str]) -> None:
        if not header_value:
            return
        group = "default"
        sec = None
        try:
            for part in [s.strip() for s in header_value.split(";")]:
                if part.startswith("group="):
                    group = part.split("=", 1)[1].strip()
                elif part.startswith("sec="):
                    sec = int(part.split("=", 1)[1].strip())
        except Exception:
            return
        if sec is None:
            return
        cap, window = self.cfg.get(group, (10, 1))
        now = time.time()
        self.state[group] = {"remaining": min(cap, sec), "window_start": self._window_start(now, window)}

    def mark_exhausted(self, group: str) -> None:
        _, window = self.cfg.get(group, (10, 1))
        now = time.time()
        self.state[group] = {"remaining": 0, "window_start": self._window_start(now, window)}


class UpbitClient:
    def __init__(self, base_url: str, access_key: str, secret_key: str, timeout: int = 10) -> None:
        self.base_url = base_url.rstrip("/")
        self.access_key = access_key
        self.secret_key = secret_key
        self.timeout = timeout
        self.session = requests.Session()
        self.limiter = RateLimiter()
        self.public_prefixes = ("/v1/market", "/v1/ticker", "/v1/trades", "/v1/candles", "/v1/orderbook")

    def _build_query_string(self, params: Dict[str, Any]) -> str:
        return unquote(urlencode(params, doseq=True))

    def _create_jwt_token(self, query_string: str = "") -> str:
        payload: Dict[str, Any] = {"access_key": self.access_key, "nonce": str(uuid.uuid4())}
        if query_string:
            payload["query_hash"] = hashlib.sha512(query_string.encode("utf-8")).hexdigest()
            payload["query_hash_alg"] = "SHA512"
        token = jwt.encode(payload, self.secret_key, algorithm="HS512")
        return token if isinstance(token, str) else token.decode("utf-8")

    def _requires_auth(self, path: str) -> bool:
        return not any(path.startswith(prefix) for prefix in self.public_prefixes)

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        json_body: Optional[Dict[str, Any]] = None,
        group: str = "default",
    ) -> Any:
        url = f"{self.base_url}/{path.lstrip('/')}"
        query_string = ""

        if method in {"GET", "DELETE"} and params:
            query_string = self._build_query_string(params)
            url = f"{url}?{query_string}"
        elif method in {"POST", "PUT", "PATCH"} and json_body:
            # Upbit requires query_hash for POST body as query-string format.
            query_string = self._build_query_string(json_body)

        headers = {"Accept": "application/json"}
        if self._requires_auth(path):
            if not self.access_key or not self.secret_key:
                raise ValueError("This endpoint requires access_key and secret_key.")
            headers["Authorization"] = f"Bearer {self._create_jwt_token(query_string)}"

        self.limiter.acquire(group)
        response = self.session.request(
            method,
            url,
            json=json_body if method in {"POST", "PUT", "PATCH"} else None,
            headers=headers,
            timeout=self.timeout,
        )

        if response.status_code == 429:
            self.limiter.mark_exhausted(group)
        self.limiter.update_from_header(response.headers.get("Remaining-Req"))

        if 200 <= response.status_code < 300:
            try:
                return response.json()
            except ValueError:
                return response.text

        name = None
        message = response.text
        try:
            body = response.json()
            if isinstance(body, dict) and "error" in body:
                name = body["error"].get("name")
                message = body["error"].get("message", message)
        except ValueError:
            pass
        raise UpbitApiError(response.status_code, name, message)

    def get_accounts(self) -> List[Dict[str, Any]]:
        return self._request("GET", "/v1/accounts", group="default")

    def get_order_chance(self, market: str) -> Dict[str, Any]:
        return self._request("GET", "/v1/orders/chance", params={"market": market}, group="default")

    def get_order(self, *, uuid_value: Optional[str] = None, identifier: Optional[str] = None) -> Dict[str, Any]:
        if not uuid_value and not identifier:
            raise ValueError("uuid_value or identifier is required")
        params: Dict[str, Any] = {}
        if uuid_value:
            params["uuid"] = uuid_value
        if identifier:
            params["identifier"] = identifier
        return self._request("GET", "/v1/order", params=params, group="default")

    def get_minute_candles(self, market: str, unit: int, count: int) -> List[Dict[str, Any]]:
        return self._request(
            "GET",
            f"/v1/candles/minutes/{unit}",
            params={"market": market, "count": count},
            group="candle",
        )

    def create_market_buy(self, market: str, total_quote_amount: float, identifier: Optional[str] = None) -> Dict[str, Any]:
        body: Dict[str, Any] = {
            "market": market,
            "side": "bid",
            "ord_type": "price",
            "price": f"{total_quote_amount:.0f}",
        }
        if identifier:
            body["identifier"] = identifier
        return self._request("POST", "/v1/orders", json_body=body, group="order")

    def create_market_sell(self, market: str, volume: float, identifier: Optional[str] = None) -> Dict[str, Any]:
        body: Dict[str, Any] = {
            "market": market,
            "side": "ask",
            "ord_type": "market",
            "volume": f"{volume:.8f}".rstrip("0").rstrip("."),
        }
        if identifier:
            body["identifier"] = identifier
        return self._request("POST", "/v1/orders", json_body=body, group="order")


def sma(values: List[float], window: int) -> List[float]:
    if window <= 0:
        raise ValueError("window must be > 0")
    if len(values) < window:
        return []
    result: List[float] = []
    rolling = sum(values[:window])
    result.append(rolling / window)
    for idx in range(window, len(values)):
        rolling += values[idx] - values[idx - window]
        result.append(rolling / window)
    return result


def crossover_signal(closes: List[float], fast_window: int, slow_window: int) -> str:
    if fast_window >= slow_window:
        raise ValueError("fast_window must be smaller than slow_window")
    fast = sma(closes, fast_window)
    slow = sma(closes, slow_window)
    if len(slow) < 2:
        return "HOLD"
    fast = fast[-len(slow) :]

    prev_fast, curr_fast = fast[-2], fast[-1]
    prev_slow, curr_slow = slow[-2], slow[-1]
    if prev_fast <= prev_slow and curr_fast > curr_slow:
        return "BUY"
    if prev_fast >= prev_slow and curr_fast < curr_slow:
        return "SELL"
    return "HOLD"


@dataclass
class BotConfig:
    base_url: str
    access_key: str
    secret_key: str
    market: str
    candle_unit: int
    candle_count: int
    fast_ma: int
    slow_ma: int
    poll_interval_sec: int
    buy_fraction: float
    max_krw_per_trade: float
    min_krw_order: float
    min_asset_volume: float
    cooldown_sec: int
    dry_run: bool
    state_file: Path


def env_bool(value: str, default: bool) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "y", "on"}


def load_config(live_override: bool) -> BotConfig:
    dry_run_env = env_bool(os.getenv("DRY_RUN"), True)
    return BotConfig(
        base_url=os.getenv("UPBIT_BASE_URL", "https://api.upbit.com"),
        access_key=os.getenv("UPBIT_ACCESS_KEY", ""),
        secret_key=os.getenv("UPBIT_SECRET_KEY", ""),
        market=os.getenv("UPBIT_MARKET", "KRW-BTC"),
        candle_unit=int(os.getenv("CANDLE_UNIT", "5")),
        candle_count=int(os.getenv("CANDLE_COUNT", "80")),
        fast_ma=int(os.getenv("FAST_MA", "7")),
        slow_ma=int(os.getenv("SLOW_MA", "25")),
        poll_interval_sec=int(os.getenv("POLL_INTERVAL_SEC", "30")),
        buy_fraction=float(os.getenv("BUY_FRACTION", "0.2")),
        max_krw_per_trade=float(os.getenv("MAX_KRW_PER_TRADE", "50000")),
        min_krw_order=float(os.getenv("MIN_KRW_ORDER", "5000")),
        min_asset_volume=float(os.getenv("MIN_ASSET_VOLUME", "0.0001")),
        cooldown_sec=int(os.getenv("COOLDOWN_SEC", "120")),
        dry_run=False if live_override else dry_run_env,
        state_file=Path(os.getenv("STATE_FILE", "state.json")),
    )


class StateStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.state = self._load()

    def _load(self) -> Dict[str, Any]:
        if not self.path.exists():
            return {}
        try:
            with self.path.open("r", encoding="utf-8") as fp:
                data = json.load(fp)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("w", encoding="utf-8") as fp:
            json.dump(self.state, fp, indent=2, ensure_ascii=False)


class TradingBot:
    def __init__(self, config: BotConfig) -> None:
        self.config = config
        self.client = UpbitClient(config.base_url, config.access_key, config.secret_key)
        self.state_store = StateStore(config.state_file)

    def _should_skip_duplicate(self, signal: str, candle_time: str) -> bool:
        last_signal = self.state_store.state.get("last_signal")
        last_candle = self.state_store.state.get("last_signal_candle")
        if last_signal == signal and last_candle == candle_time:
            return True
        return False

    def _cooldown_ok(self) -> bool:
        last_trade_ts = self.state_store.state.get("last_trade_ts")
        if not last_trade_ts:
            return True
        elapsed = time.time() - float(last_trade_ts)
        return elapsed >= self.config.cooldown_sec

    def _mark_signal(self, signal: str, candle_time: str) -> None:
        self.state_store.state["last_signal"] = signal
        self.state_store.state["last_signal_candle"] = candle_time
        self.state_store.save()

    def _mark_trade(self, order_uuid: str, side: str) -> None:
        self.state_store.state["last_order_uuid"] = order_uuid
        self.state_store.state["last_order_side"] = side
        self.state_store.state["last_trade_ts"] = time.time()
        self.state_store.save()

    def run_once(self) -> None:
        if not self.config.access_key or not self.config.secret_key:
            raise ValueError("UPBIT_ACCESS_KEY / UPBIT_SECRET_KEY must be set.")

        chance = self.client.get_order_chance(self.config.market)
        bid_balance = float(chance["bid_account"]["balance"])
        ask_balance = float(chance["ask_account"]["balance"])
        min_total = float(chance["market"]["bid"]["min_total"])

        candles = self.client.get_minute_candles(
            market=self.config.market,
            unit=self.config.candle_unit,
            count=self.config.candle_count,
        )
        if len(candles) < self.config.slow_ma + 2:
            LOGGER.warning("Not enough candles yet: got=%d", len(candles))
            return

        candles = list(reversed(candles))
        closes = [float(c["trade_price"]) for c in candles]
        latest_candle = candles[-1]["candle_date_time_utc"]
        signal = crossover_signal(closes, self.config.fast_ma, self.config.slow_ma)

        LOGGER.info(
            "signal=%s market=%s latest_close=%.2f bid_balance=%.2f ask_balance=%.8f",
            signal,
            self.config.market,
            closes[-1],
            bid_balance,
            ask_balance,
        )

        if signal == "HOLD":
            self._mark_signal(signal, latest_candle)
            return
        if self._should_skip_duplicate(signal, latest_candle):
            LOGGER.info("Skip duplicate signal for same candle: %s", latest_candle)
            return
        if not self._cooldown_ok():
            LOGGER.info("Cooldown active. Skip order.")
            return

        if signal == "BUY":
            if ask_balance > self.config.min_asset_volume:
                LOGGER.info("Asset already held (%.8f). Skip BUY.", ask_balance)
                self._mark_signal(signal, latest_candle)
                return

            raw_budget = bid_balance * self.config.buy_fraction
            budget = min(raw_budget, self.config.max_krw_per_trade)
            budget = math.floor(budget)
            budget_floor = max(min_total, self.config.min_krw_order)
            if budget < budget_floor:
                LOGGER.info("Not enough KRW for BUY. budget=%s required=%s", budget, budget_floor)
                self._mark_signal(signal, latest_candle)
                return

            identifier = f"bot-{int(time.time())}-buy"
            if self.config.dry_run:
                LOGGER.warning("[DRY_RUN] BUY order would be placed: market=%s price=%s", self.config.market, budget)
                self._mark_signal(signal, latest_candle)
                return

            result = self.client.create_market_buy(self.config.market, budget, identifier=identifier)
            order_uuid = result.get("uuid", "")
            LOGGER.info("BUY order submitted. uuid=%s", order_uuid)
            if order_uuid:
                detail = self.client.get_order(uuid_value=order_uuid)
                LOGGER.info("BUY order detail state=%s executed_volume=%s", detail.get("state"), detail.get("executed_volume"))
                self._mark_trade(order_uuid, "BUY")
            self._mark_signal(signal, latest_candle)
            return

        if signal == "SELL":
            if ask_balance <= self.config.min_asset_volume:
                LOGGER.info("Not enough asset volume for SELL: %.8f", ask_balance)
                self._mark_signal(signal, latest_candle)
                return

            identifier = f"bot-{int(time.time())}-sell"
            if self.config.dry_run:
                LOGGER.warning("[DRY_RUN] SELL order would be placed: market=%s volume=%.8f", self.config.market, ask_balance)
                self._mark_signal(signal, latest_candle)
                return

            result = self.client.create_market_sell(self.config.market, ask_balance, identifier=identifier)
            order_uuid = result.get("uuid", "")
            LOGGER.info("SELL order submitted. uuid=%s", order_uuid)
            if order_uuid:
                detail = self.client.get_order(uuid_value=order_uuid)
                LOGGER.info("SELL order detail state=%s executed_volume=%s", detail.get("state"), detail.get("executed_volume"))
                self._mark_trade(order_uuid, "SELL")
            self._mark_signal(signal, latest_candle)

    def run_forever(self) -> None:
        while True:
            try:
                self.run_once()
            except UpbitApiError as exc:
                LOGGER.error("Upbit API error: %s", exc)
            except Exception as exc:  # noqa: BLE001
                LOGGER.exception("Unexpected error: %s", exc)
            time.sleep(self.config.poll_interval_sec)


def main() -> None:
    parser = argparse.ArgumentParser(description="Upbit auto trading bot (SMA crossover)")
    parser.add_argument("--once", action="store_true", help="Run one cycle and exit.")
    parser.add_argument(
        "--live",
        action="store_true",
        help="Enable real orders. Without this flag, DRY_RUN mode is used.",
    )
    args = parser.parse_args()

    log_level = os.getenv("LOG_LEVEL", "INFO").upper()
    logging.basicConfig(
        level=log_level,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )

    config = load_config(live_override=args.live)
    LOGGER.info("Bot start | market=%s dry_run=%s", config.market, config.dry_run)
    bot = TradingBot(config)

    if args.once:
        bot.run_once()
    else:
        bot.run_forever()


if __name__ == "__main__":
    main()
