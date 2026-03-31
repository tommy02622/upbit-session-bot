from __future__ import annotations

import json
import logging
import os
import time
from csv import DictWriter
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict

import pyupbit
import schedule
from dotenv import load_dotenv


load_dotenv()

LOGGER = logging.getLogger("upbit-volatility-bot")
KST = None


@dataclass
class Config:
    access_key: str
    secret_key: str
    ticker: str
    breakout_k: float
    buy_portion: float
    min_order_krw: float
    loop_interval_sec: int
    state_file: Path
    status_file: Path
    trade_log_file: Path


def setup_logging() -> None:
    log_level = os.getenv("LOG_LEVEL", "INFO").upper()
    logging.basicConfig(
        level=log_level,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )


def load_config() -> Config:
    access_key = os.getenv("UPBIT_ACCESS_KEY", "").strip()
    secret_key = os.getenv("UPBIT_SECRET_KEY", "").strip()
    if not access_key or not secret_key:
        raise ValueError("UPBIT_ACCESS_KEY and UPBIT_SECRET_KEY must be set in .env")

    return Config(
        access_key=access_key,
        secret_key=secret_key,
        ticker=os.getenv("UPBIT_TICKER", "KRW-BTC").strip(),
        breakout_k=float(os.getenv("BREAKOUT_K", "0.5")),
        buy_portion=float(os.getenv("BUY_PORTION", "0.999")),
        min_order_krw=float(os.getenv("MIN_ORDER_KRW", "5000")),
        loop_interval_sec=int(os.getenv("LOOP_INTERVAL_SEC", "1")),
        state_file=Path(os.getenv("STATE_FILE", "state.json")),
        status_file=Path(os.getenv("STATUS_FILE", "status.json")),
        trade_log_file=Path(os.getenv("TRADE_LOG_FILE", "trade_log.csv")),
    )


class StateStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.data = self._load()

    def _load(self) -> Dict[str, Any]:
        if not self.path.exists():
            return {}
        try:
            with self.path.open("r", encoding="utf-8") as handle:
                data = json.load(handle)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("w", encoding="utf-8") as handle:
            json.dump(self.data, handle, indent=2, ensure_ascii=False)


def now_kst() -> datetime:
    return datetime.utcnow() + timedelta(hours=9)


def trading_day_key(now: datetime) -> str:
    if now.hour < 9:
        return (now - timedelta(days=1)).strftime("%Y-%m-%d")
    return now.strftime("%Y-%m-%d")


def coin_symbol(ticker: str) -> str:
    return ticker.split("-")[1]


def get_balances_map(upbit: pyupbit.Upbit) -> Dict[str, Dict[str, Any]]:
    balances = upbit.get_balances()
    balance_map: Dict[str, Dict[str, Any]] = {}
    if not isinstance(balances, list):
        return balance_map
    for item in balances:
        currency = item.get("currency")
        if currency:
            balance_map[currency] = item
    return balance_map


def get_balance_amount(upbit: pyupbit.Upbit, currency: str) -> float:
    balance_map = get_balances_map(upbit)
    item = balance_map.get(currency, {})
    try:
        return float(item.get("balance", 0) or 0)
    except (TypeError, ValueError):
        return 0.0


def get_target_price(ticker: str, breakout_k: float) -> float:
    df = pyupbit.get_ohlcv(ticker, interval="day", count=2)
    if df is None or len(df) < 2:
        raise ValueError("Unable to fetch day candles for target price calculation.")
    today_open = float(df.iloc[-1]["open"])
    yesterday_high = float(df.iloc[-2]["high"])
    yesterday_low = float(df.iloc[-2]["low"])
    return today_open + (yesterday_high - yesterday_low) * breakout_k


def get_ma5(ticker: str) -> float:
    df = pyupbit.get_ohlcv(ticker, interval="day", count=6)
    if df is None or len(df) < 6:
        raise ValueError("Unable to fetch enough day candles for MA5.")
    ma5_series = df["close"].rolling(5).mean()
    # Use the latest completed day MA5 to avoid depending on an unfinished daily candle.
    return float(ma5_series.iloc[-2])


def get_current_price(ticker: str) -> float:
    price = pyupbit.get_current_price(ticker)
    if price is None:
        raise ValueError("Unable to fetch current price.")
    return float(price)


def append_trade_log(path: Path, row: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "timestamp_kst",
        "action",
        "ticker",
        "current_price",
        "target_price",
        "ma5",
        "krw_balance",
        "coin_balance",
        "avg_buy_price",
        "order_value_krw",
        "uuid",
    ]
    file_exists = path.exists()
    with path.open("a", newline="", encoding="utf-8") as handle:
        writer = DictWriter(handle, fieldnames=fieldnames)
        if not file_exists:
            writer.writeheader()
        writer.writerow(row)


def build_status_snapshot(
    upbit: pyupbit.Upbit,
    config: Config,
    state: StateStore,
    *,
    current_price: float | None = None,
    target_price: float | None = None,
    ma5: float | None = None,
) -> Dict[str, Any]:
    balance_map = get_balances_map(upbit)
    krw_info = balance_map.get("KRW", {})
    symbol = coin_symbol(config.ticker)
    coin_info = balance_map.get(symbol, {})

    krw_balance = float(krw_info.get("balance", 0) or 0)
    coin_balance = float(coin_info.get("balance", 0) or 0)
    avg_buy_price = float(coin_info.get("avg_buy_price", 0) or 0)

    if current_price is None:
        current_price = get_current_price(config.ticker)
    if target_price is None:
        try:
            target_price = get_target_price(config.ticker, config.breakout_k)
        except Exception:
            target_price = None
    if ma5 is None:
        try:
            ma5 = get_ma5(config.ticker)
        except Exception:
            ma5 = None

    invested_value = coin_balance * avg_buy_price
    current_value = coin_balance * current_price
    unrealized_profit = current_value - invested_value
    unrealized_profit_rate = 0.0
    if invested_value > 0:
        unrealized_profit_rate = (unrealized_profit / invested_value) * 100

    return {
        "timestamp_kst": now_kst().strftime("%Y-%m-%d %H:%M:%S"),
        "ticker": config.ticker,
        "current_price": round(current_price, 4),
        "target_price": round(target_price, 4) if target_price is not None else None,
        "ma5": round(ma5, 4) if ma5 is not None else None,
        "krw_balance": round(krw_balance, 4),
        "coin_balance": round(coin_balance, 8),
        "avg_buy_price": round(avg_buy_price, 4),
        "current_value_krw": round(current_value, 4),
        "invested_value_krw": round(invested_value, 4),
        "unrealized_profit_krw": round(unrealized_profit, 4),
        "unrealized_profit_rate": round(unrealized_profit_rate, 4),
        "holding": coin_balance > 0,
        "last_buy_day": state.data.get("last_buy_day"),
        "last_sell_day": state.data.get("last_sell_day"),
        "last_buy_uuid": state.data.get("last_buy_uuid"),
        "last_sell_uuid": state.data.get("last_sell_uuid"),
        "last_action": state.data.get("last_action"),
    }


def write_status_file(path: Path, snapshot: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(snapshot, handle, indent=2, ensure_ascii=False)


def can_buy_now(now: datetime) -> bool:
    if now.hour < 9:
        cutoff = now.replace(hour=8, minute=59, second=50, microsecond=0)
        return now < cutoff
    return True


def market_buy(upbit: pyupbit.Upbit, ticker: str, krw_amount: float) -> Dict[str, Any]:
    result = upbit.buy_market_order(ticker, krw_amount)
    if not isinstance(result, dict):
        raise RuntimeError(f"Unexpected buy response: {result}")
    return result


def market_sell(upbit: pyupbit.Upbit, ticker: str, volume: float) -> Dict[str, Any]:
    result = upbit.sell_market_order(ticker, volume)
    if not isinstance(result, dict):
        raise RuntimeError(f"Unexpected sell response: {result}")
    return result


def execute_sell(upbit: pyupbit.Upbit, config: Config, state: StateStore) -> None:
    symbol = coin_symbol(config.ticker)
    volume = get_balance_amount(upbit, symbol)
    if volume <= 0:
        LOGGER.info("Sell schedule hit, but no %s balance found.", symbol)
        return

    current_price = get_current_price(config.ticker)
    result = market_sell(upbit, config.ticker, volume)
    LOGGER.info("SELL submitted | volume=%.8f | uuid=%s", volume, result.get("uuid"))
    state.data["last_sell_day"] = trading_day_key(now_kst())
    state.data["last_sell_uuid"] = result.get("uuid")
    state.data["last_action"] = "SELL"
    state.save()
    append_trade_log(
        config.trade_log_file,
        {
            "timestamp_kst": now_kst().strftime("%Y-%m-%d %H:%M:%S"),
            "action": "SELL",
            "ticker": config.ticker,
            "current_price": current_price,
            "target_price": "",
            "ma5": "",
            "krw_balance": get_balance_amount(upbit, "KRW"),
            "coin_balance": volume,
            "avg_buy_price": "",
            "order_value_krw": round(current_price * volume, 4),
            "uuid": result.get("uuid"),
        },
    )


def maybe_buy(upbit: pyupbit.Upbit, config: Config, state: StateStore) -> None:
    now = now_kst()
    day_key = trading_day_key(now)

    if not can_buy_now(now):
        return
    if state.data.get("last_buy_day") == day_key:
        return

    current_price = get_current_price(config.ticker)
    target_price = get_target_price(config.ticker, config.breakout_k)
    ma5 = get_ma5(config.ticker)

    LOGGER.info(
        "CHECK | now=%s | current=%.0f | target=%.0f | ma5=%.0f",
        now.strftime("%Y-%m-%d %H:%M:%S"),
        current_price,
        target_price,
        ma5,
    )

    if current_price <= target_price:
        return
    if current_price <= ma5:
        LOGGER.info("Trend filter blocked buy. current=%.0f <= ma5=%.0f", current_price, ma5)
        return

    krw_balance = get_balance_amount(upbit, "KRW")
    order_value = krw_balance * config.buy_portion
    if order_value < config.min_order_krw:
        LOGGER.info("Not enough KRW to buy. available=%.0f order=%.0f", krw_balance, order_value)
        return

    result = market_buy(upbit, config.ticker, order_value)
    LOGGER.info("BUY submitted | order_value=%.0f | uuid=%s", order_value, result.get("uuid"))
    state.data["last_buy_day"] = day_key
    state.data["last_buy_uuid"] = result.get("uuid")
    state.data["last_target_price"] = target_price
    state.data["last_ma5"] = ma5
    state.data["last_action"] = "BUY"
    state.save()
    append_trade_log(
        config.trade_log_file,
        {
            "timestamp_kst": now.strftime("%Y-%m-%d %H:%M:%S"),
            "action": "BUY",
            "ticker": config.ticker,
            "current_price": current_price,
            "target_price": target_price,
            "ma5": ma5,
            "krw_balance": krw_balance,
            "coin_balance": get_balance_amount(upbit, coin_symbol(config.ticker)),
            "avg_buy_price": get_balances_map(upbit).get(coin_symbol(config.ticker), {}).get("avg_buy_price", ""),
            "order_value_krw": round(order_value, 4),
            "uuid": result.get("uuid"),
        },
    )


def run() -> None:
    setup_logging()
    config = load_config()
    upbit = pyupbit.Upbit(config.access_key, config.secret_key)
    state = StateStore(config.state_file)

    schedule.every().day.at("08:59:50").do(execute_sell, upbit=upbit, config=config, state=state)
    LOGGER.info("Bot started | ticker=%s | k=%.2f", config.ticker, config.breakout_k)

    while True:
        try:
            schedule.run_pending()
            maybe_buy(upbit, config, state)
            snapshot = build_status_snapshot(upbit, config, state)
            write_status_file(config.status_file, snapshot)
        except Exception as exc:  # noqa: BLE001
            LOGGER.exception("Loop error: %s", exc)
        time.sleep(config.loop_interval_sec)


if __name__ == "__main__":
    run()
