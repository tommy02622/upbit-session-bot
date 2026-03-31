from __future__ import annotations

import json
import logging
import os
import threading
import time
from csv import DictWriter
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Optional

import pyupbit
from dotenv import load_dotenv


BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

LOGGER = logging.getLogger("upbit-session-bot")


@dataclass
class SessionConfig:
    access_key: str
    secret_key: str
    ticker: str
    interval: str
    candle_count: int
    fast_ma: int
    slow_ma: int
    rsi_period: int
    momentum_rsi_min: float
    buy_portion: float
    max_order_krw: float
    min_order_krw: float
    fee_rate_pct: float
    take_profit_pct: float
    stop_loss_pct: float
    trail_arm_pct: float
    trail_gap_pct: float
    max_hold_minutes: int
    reentry_cooldown_minutes: int
    adopt_existing_position: bool
    loop_interval_sec: int
    state_file: Path
    status_file: Path
    trade_log_file: Path
    command_file: Path


def setup_logging() -> None:
    log_level = os.getenv("LOG_LEVEL", "INFO").upper()
    logging.basicConfig(
        level=log_level,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )


def now_kst() -> datetime:
    return datetime.utcnow() + timedelta(hours=9)


def load_config() -> SessionConfig:
    access_key = os.getenv("UPBIT_ACCESS_KEY", "").strip()
    secret_key = os.getenv("UPBIT_SECRET_KEY", "").strip()
    if not access_key or not secret_key:
        raise ValueError("UPBIT_ACCESS_KEY and UPBIT_SECRET_KEY must be set in .env")

    return SessionConfig(
        access_key=access_key,
        secret_key=secret_key,
        ticker=os.getenv("UPBIT_TICKER", "KRW-BTC").strip(),
        interval=os.getenv("SESSION_INTERVAL", "minute5").strip(),
        candle_count=int(os.getenv("SESSION_CANDLE_COUNT", "120")),
        fast_ma=int(os.getenv("SESSION_FAST_MA", "20")),
        slow_ma=int(os.getenv("SESSION_SLOW_MA", "60")),
        rsi_period=int(os.getenv("SESSION_RSI_PERIOD", "14")),
        momentum_rsi_min=float(os.getenv("MOMENTUM_RSI_MIN", "52")),
        buy_portion=float(os.getenv("BUY_PORTION", "0.999")),
        max_order_krw=float(os.getenv("MAX_ORDER_KRW", "30000")),
        min_order_krw=float(os.getenv("MIN_ORDER_KRW", "5000")),
        fee_rate_pct=float(os.getenv("FEE_RATE_PCT", "0.05")),
        take_profit_pct=float(os.getenv("TAKE_PROFIT_PCT", "0.6")),
        stop_loss_pct=float(os.getenv("STOP_LOSS_PCT", "0.45")),
        trail_arm_pct=float(os.getenv("TRAIL_ARM_PCT", "0.4")),
        trail_gap_pct=float(os.getenv("TRAIL_GAP_PCT", "0.2")),
        max_hold_minutes=int(os.getenv("MAX_HOLD_MINUTES", "180")),
        reentry_cooldown_minutes=int(os.getenv("REENTRY_COOLDOWN_MINUTES", "10")),
        adopt_existing_position=os.getenv("ADOPT_EXISTING_POSITION", "false").strip().lower() in {"1", "true", "yes", "y", "on"},
        loop_interval_sec=int(os.getenv("LOOP_INTERVAL_SEC", "2")),
        state_file=Path(os.getenv("STATE_FILE", "session_state.json")),
        status_file=Path(os.getenv("STATUS_FILE", "session_status.json")),
        trade_log_file=Path(os.getenv("TRADE_LOG_FILE", "session_trade_log.csv")),
        command_file=Path(os.getenv("COMMAND_FILE", "bot_command.json")),
    )


class JsonStore:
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


def append_trade_log(path: Path, row: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "timestamp_kst",
        "action",
        "ticker",
        "price",
        "krw_balance",
        "coin_balance",
        "avg_buy_price",
        "pnl_pct",
        "order_value_krw",
        "uuid",
        "note",
    ]
    file_exists = path.exists()
    with path.open("a", newline="", encoding="utf-8") as handle:
        writer = DictWriter(handle, fieldnames=fieldnames)
        if not file_exists:
            writer.writeheader()
        writer.writerow(row)


def coin_symbol(ticker: str) -> str:
    return ticker.split("-")[1]


def safe_float(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def get_balance(upbit: pyupbit.Upbit, currency: str) -> float:
    value = upbit.get_balance(currency)
    return safe_float(value)


def get_avg_buy_price(upbit: pyupbit.Upbit, ticker: str) -> float:
    return safe_float(upbit.get_avg_buy_price(ticker))


def get_current_price(ticker: str) -> float:
    price = pyupbit.get_current_price(ticker)
    if price is None:
        raise ValueError("Unable to fetch current price.")
    return float(price)


def compute_rsi_series(series, period: int):
    delta = series.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.rolling(period).mean()
    avg_loss = loss.rolling(period).mean()
    rs = avg_gain / avg_loss.replace(0, float("nan"))
    return 100 - (100 / (1 + rs))


def fetch_market_context(config: SessionConfig) -> Dict[str, Any]:
    df = pyupbit.get_ohlcv(config.ticker, interval=config.interval, count=config.candle_count)
    if df is None or len(df) < max(config.slow_ma + 2, config.rsi_period + 2, config.volume_ma_period + 2):
        raise ValueError("Not enough OHLCV data to build signal.")

    completed = df.iloc[:-1].copy()
    if len(completed) < max(config.slow_ma + 1, config.rsi_period + 1, config.volume_ma_period + 1):
        raise ValueError("Not enough completed candles.")

    current_price = get_current_price(config.ticker)
    prev_candle = completed.iloc[-1]
    prev_high = float(prev_candle["high"])
    ma_fast = float(completed["close"].rolling(config.fast_ma).mean().iloc[-1])
    ma_slow = float(completed["close"].rolling(config.slow_ma).mean().iloc[-1])
    rsi_series = compute_rsi_series(completed["close"], config.rsi_period)
    prev_rsi = float(rsi_series.iloc[-2]) if rsi_series.iloc[-2] == rsi_series.iloc[-2] else 50.0
    rsi = float(rsi_series.iloc[-1]) if rsi_series.iloc[-1] == rsi_series.iloc[-1] else 50.0
    signal_candle_time = str(completed.index[-1])

    trend_ok = current_price > ma_fast and ma_fast > ma_slow
    momentum_ok = rsi >= config.momentum_rsi_min and rsi > prev_rsi
    breakout_ok = current_price > prev_high

    return {
        "current_price": current_price,
        "entry_trigger_price": prev_high,
        "ma_fast": ma_fast,
        "ma_slow": ma_slow,
        "rsi": rsi,
        "prev_rsi": prev_rsi,
        "trend_ok": trend_ok,
        "momentum_ok": momentum_ok,
        "rebound_ok": momentum_ok,
        "breakout_ok": breakout_ok,
        "price_confirm_ok": breakout_ok,
        "signal_candle_time": signal_candle_time,
        "buy_signal": trend_ok and momentum_ok and breakout_ok,
    }


class SessionBot:
    def __init__(self, config: SessionConfig) -> None:
        self.config = config
        self.upbit = pyupbit.Upbit(config.access_key, config.secret_key)
        self.state = JsonStore(config.state_file)
        self.latest_status: Dict[str, Any] = {}
        self.stop_requested = False
        self.force_stop_requested = False
        self.exit_after_close = False
        self._status_lock = threading.Lock()
        self._command_thread_started = False
        self._unmanaged_notice_shown = False

    def is_managed_position(self) -> bool:
        return bool(self.state.data.get("managed_position", False))

    def _apply_command(self, command: str, source: str) -> None:
        command = command.strip().lower()
        if command == "status":
            self.print_status()
        elif command == "stop":
            self.stop_requested = True
            self.exit_after_close = True
            LOGGER.info("Graceful stop requested from %s. New buys are blocked.", source)
        elif command in {"force-stop", "quit", "exit"}:
            self.force_stop_requested = True
            self.exit_after_close = True
            LOGGER.warning("Force stop requested from %s. Position will be closed immediately.", source)
        elif command == "help":
            LOGGER.info("Commands: status | stop | force-stop | help")
        elif command:
            LOGGER.info("Unknown command from %s: %s", source, command)

    def start_command_thread(self) -> None:
        if self._command_thread_started:
            return
        thread = threading.Thread(target=self._command_loop, daemon=True)
        thread.start()
        self._command_thread_started = True

    def _command_loop(self) -> None:
        LOGGER.info("Commands available: status | stop | force-stop | help")
        while True:
            try:
                command = input().strip()
            except EOFError:
                return
            except Exception:
                continue
            self._apply_command(command, "console")

    def consume_command_file(self) -> None:
        path = self.config.command_file
        if not path.exists():
            return
        try:
            with path.open("r", encoding="utf-8") as handle:
                payload = json.load(handle)
            command = str(payload.get("command", "")).strip()
        except Exception as exc:  # noqa: BLE001
            LOGGER.error("Failed to read command file: %s", exc)
            command = ""
        try:
            path.unlink()
        except OSError:
            pass
        if command:
            self._apply_command(command, "dashboard")

    def print_status(self) -> None:
        with self._status_lock:
            snapshot = dict(self.latest_status)
        if not snapshot:
            LOGGER.info("Status is not ready yet.")
            return
        LOGGER.info(
            "STATUS | price=%s | avg=%s | gross=%s%% | net=%s%% | holding=%s | managed=%s | signal=%s | stop_requested=%s",
            snapshot.get("current_price"),
            snapshot.get("avg_buy_price"),
            snapshot.get("unrealized_profit_rate"),
            snapshot.get("estimated_net_profit_rate"),
            snapshot.get("holding"),
            snapshot.get("managed_position"),
            snapshot.get("signal"),
            snapshot.get("stop_requested"),
        )

    def update_status(self, snapshot: Dict[str, Any]) -> None:
        with self._status_lock:
            self.latest_status = snapshot
        self.config.status_file.parent.mkdir(parents=True, exist_ok=True)
        with self.config.status_file.open("w", encoding="utf-8") as handle:
            json.dump(snapshot, handle, indent=2, ensure_ascii=False)

    def build_status(self, context: Dict[str, Any]) -> Dict[str, Any]:
        symbol = coin_symbol(self.config.ticker)
        krw_balance = get_balance(self.upbit, "KRW")
        coin_balance = get_balance(self.upbit, self.config.ticker)
        avg_buy_price = get_avg_buy_price(self.upbit, self.config.ticker)
        current_value = coin_balance * context["current_price"]
        invested_value = coin_balance * avg_buy_price
        unrealized_profit = current_value - invested_value
        unrealized_profit_rate = 0.0
        if invested_value > 0:
            unrealized_profit_rate = (unrealized_profit / invested_value) * 100
        estimated_round_trip_fee_pct = self.config.fee_rate_pct * 2 if coin_balance > 0 else 0.0
        estimated_net_profit_rate = unrealized_profit_rate - estimated_round_trip_fee_pct
        estimated_net_profit_krw = 0.0
        if invested_value > 0:
            estimated_net_profit_krw = invested_value * (estimated_net_profit_rate / 100)

        if self.force_stop_requested:
            buy_wait_reason = "즉시 종료 요청 상태입니다."
        elif self.stop_requested:
            buy_wait_reason = "종료 요청 상태라 신규 매수를 멈췄습니다."
        elif coin_balance > 0 and self.is_managed_position():
            buy_wait_reason = "현재 포지션을 관리 중이라 신규 진입을 기다립니다."
        elif coin_balance > 0:
            buy_wait_reason = "기존 보유 포지션을 관리 중입니다."
        else:
            reasons = []
            if self.in_reentry_cooldown():
                reasons.append("재진입 쿨다운 중")
            if not context["trend_ok"]:
                reasons.append("추세 필터 대기")
            if not context["momentum_ok"]:
                reasons.append("RSI 모멘텀 대기")
            if not context["breakout_ok"]:
                reasons.append("가격 돌파 대기")
            buy_wait_reason = " / ".join(reasons) if reasons else "매수 조건 충족"

        return {
            "timestamp_kst": now_kst().strftime("%Y-%m-%d %H:%M:%S"),
            "ticker": self.config.ticker,
            "symbol": symbol,
            "current_price": round(context["current_price"], 4),
            "entry_trigger_price": round(context["entry_trigger_price"], 4),
            "ma_fast": round(context["ma_fast"], 4),
            "ma_slow": round(context["ma_slow"], 4),
            "prev_rsi": round(context["prev_rsi"], 4),
            "rsi": round(context["rsi"], 4),
            "signal": "BUY" if context["buy_signal"] else "HOLD",
            "trend_ok": context["trend_ok"],
            "momentum_ok": context["momentum_ok"],
            "rebound_ok": context["rebound_ok"],
            "breakout_ok": context["breakout_ok"],
            "price_confirm_ok": context["price_confirm_ok"],
            "buy_wait_reason": buy_wait_reason,
            "krw_balance": round(krw_balance, 4),
            "coin_balance": round(coin_balance, 8),
            "avg_buy_price": round(avg_buy_price, 4),
            "current_value_krw": round(current_value, 4),
            "invested_value_krw": round(invested_value, 4),
            "unrealized_profit_krw": round(unrealized_profit, 4),
            "unrealized_profit_rate": round(unrealized_profit_rate, 4),
            "estimated_round_trip_fee_pct": round(estimated_round_trip_fee_pct, 4),
            "estimated_net_profit_krw": round(estimated_net_profit_krw, 4),
            "estimated_net_profit_rate": round(estimated_net_profit_rate, 4),
            "holding": coin_balance > 0,
            "managed_position": self.is_managed_position(),
            "last_action": self.state.data.get("last_action"),
            "last_buy_uuid": self.state.data.get("last_buy_uuid"),
            "last_sell_uuid": self.state.data.get("last_sell_uuid"),
            "last_buy_time_kst": self.state.data.get("last_buy_time_kst"),
            "last_sell_time_kst": self.state.data.get("last_sell_time_kst"),
            "stop_requested": self.stop_requested,
            "force_stop_requested": self.force_stop_requested,
        }

    def in_reentry_cooldown(self) -> bool:
        last_sell_time = self.state.data.get("last_sell_time_kst")
        if not last_sell_time:
            return False
        try:
            last_dt = datetime.strptime(last_sell_time, "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return False
        return now_kst() - last_dt < timedelta(minutes=self.config.reentry_cooldown_minutes)

    def should_buy(self, status: Dict[str, Any], context: Dict[str, Any]) -> bool:
        if self.stop_requested or self.force_stop_requested:
            return False
        if status["holding"]:
            return False
        if self.in_reentry_cooldown():
            return False
        last_signal_candle = self.state.data.get("last_buy_signal_candle")
        if last_signal_candle == context["signal_candle_time"]:
            return False
        return context["buy_signal"]

    def record_buy(self, order_result: Dict[str, Any], status: Dict[str, Any]) -> None:
        now = now_kst().strftime("%Y-%m-%d %H:%M:%S")
        self.state.data["last_action"] = "BUY"
        self.state.data["last_buy_uuid"] = order_result.get("uuid")
        self.state.data["last_buy_time_kst"] = now
        self.state.data["entry_time_kst"] = now
        self.state.data["peak_price"] = status["current_price"]
        self.state.data["last_buy_signal_candle"] = status.get("signal_candle_time")
        self.state.data["managed_position"] = True
        self.state.save()

    def record_sell(self, order_result: Dict[str, Any], status: Dict[str, Any], note: str) -> None:
        now = now_kst().strftime("%Y-%m-%d %H:%M:%S")
        self.state.data["last_action"] = "SELL"
        self.state.data["last_sell_uuid"] = order_result.get("uuid")
        self.state.data["last_sell_time_kst"] = now
        self.state.data["peak_price"] = 0
        self.state.data["entry_time_kst"] = None
        self.state.data["managed_position"] = False
        self.state.save()
        append_trade_log(
            self.config.trade_log_file,
            {
                "timestamp_kst": now,
                "action": "SELL",
                "ticker": self.config.ticker,
                "price": status["current_price"],
                "krw_balance": status["krw_balance"],
                "coin_balance": status["coin_balance"],
                "avg_buy_price": status["avg_buy_price"],
                "pnl_pct": status["unrealized_profit_rate"],
                "order_value_krw": status["current_value_krw"],
                "uuid": order_result.get("uuid"),
                "note": note,
            },
        )

    def buy(self, status: Dict[str, Any], context: Dict[str, Any]) -> None:
        order_budget = min(status["krw_balance"] * self.config.buy_portion, self.config.max_order_krw)
        if order_budget < self.config.min_order_krw:
            LOGGER.info("BUY skipped: order_budget %.0f is below minimum %.0f", order_budget, self.config.min_order_krw)
            return

        result = self.upbit.buy_market_order(self.config.ticker, order_budget)
        if not isinstance(result, dict):
            raise RuntimeError(f"Unexpected buy response: {result}")

        now = now_kst().strftime("%Y-%m-%d %H:%M:%S")
        self.state.data["last_action"] = "BUY"
        self.state.data["last_buy_uuid"] = result.get("uuid")
        self.state.data["last_buy_time_kst"] = now
        self.state.data["entry_time_kst"] = now
        self.state.data["peak_price"] = status["current_price"]
        self.state.data["last_buy_signal_candle"] = context["signal_candle_time"]
        self.state.data["managed_position"] = True
        self.state.save()

        append_trade_log(
            self.config.trade_log_file,
            {
                "timestamp_kst": now,
                "action": "BUY",
                "ticker": self.config.ticker,
                "price": status["current_price"],
                "krw_balance": status["krw_balance"],
                "coin_balance": status["coin_balance"],
                "avg_buy_price": status["avg_buy_price"],
                "pnl_pct": status["unrealized_profit_rate"],
                "order_value_krw": round(order_budget, 4),
                "uuid": result.get("uuid"),
                "note": "signal_buy",
            },
        )
        LOGGER.info(
            "BUY submitted | uuid=%s | order_budget=%.0f | price=%.0f",
            result.get("uuid"),
            order_budget,
            status["current_price"],
        )

    def should_sell_by_strategy(self, status: Dict[str, Any]) -> Optional[str]:
        if not status["holding"]:
            return None
        if not self.is_managed_position():
            return None

        pnl_pct = status.get("estimated_net_profit_rate", status["unrealized_profit_rate"])
        current_price = status["current_price"]
        peak_price = safe_float(self.state.data.get("peak_price"))
        if current_price > peak_price:
            peak_price = current_price
            self.state.data["peak_price"] = peak_price
            self.state.save()

        peak_pnl_pct = 0.0
        if status["avg_buy_price"] > 0:
            peak_pnl_pct = ((peak_price - status["avg_buy_price"]) / status["avg_buy_price"]) * 100

        entry_time_kst = self.state.data.get("entry_time_kst")
        hold_minutes = 0.0
        if entry_time_kst:
            try:
                entry_time = datetime.strptime(entry_time_kst, "%Y-%m-%d %H:%M:%S")
                hold_minutes = (now_kst() - entry_time).total_seconds() / 60
            except ValueError:
                hold_minutes = 0.0

        if pnl_pct <= -self.config.stop_loss_pct:
            return "stop_loss"
        if pnl_pct >= self.config.take_profit_pct:
            return "take_profit"
        if peak_pnl_pct >= self.config.trail_arm_pct and peak_pnl_pct - status["unrealized_profit_rate"] >= self.config.trail_gap_pct:
            return "trailing_stop"
        if hold_minutes >= self.config.max_hold_minutes and pnl_pct > 0:
            return "time_exit"
        return None

    def should_sell_by_stop_request(self, status: Dict[str, Any]) -> Optional[str]:
        if not status["holding"]:
            return "session_stop" if self.exit_after_close else None
        if self.force_stop_requested:
            return "force_stop"
        if not self.is_managed_position():
            return None
        if self.stop_requested and status.get("estimated_net_profit_rate", status["unrealized_profit_rate"]) >= 0:
            return "graceful_stop_profit"
        return None

    def sell(self, status: Dict[str, Any], note: str) -> None:
        coin_balance = status["coin_balance"]
        if coin_balance <= 0:
            return
        result = self.upbit.sell_market_order(self.config.ticker, coin_balance)
        if not isinstance(result, dict):
            raise RuntimeError(f"Unexpected sell response: {result}")
        self.record_sell(result, status, note)
        LOGGER.info(
            "SELL submitted | uuid=%s | note=%s | pnl=%.3f%%",
            result.get("uuid"),
            note,
            status["unrealized_profit_rate"],
        )

    def run(self) -> None:
        self.start_command_thread()
        LOGGER.info(
            "Session bot started | ticker=%s | interval=%s | commands=status/stop/force-stop",
            self.config.ticker,
            self.config.interval,
        )

        while True:
            try:
                self.consume_command_file()
                context = fetch_market_context(self.config)
                status = self.build_status(context)
                status["signal_candle_time"] = context["signal_candle_time"]

                if self.config.adopt_existing_position and status["holding"] and not self.is_managed_position():
                    self.state.data["managed_position"] = True
                    self.state.data["entry_time_kst"] = self.state.data.get("entry_time_kst") or status["timestamp_kst"]
                    self.state.data["peak_price"] = max(
                        safe_float(self.state.data.get("peak_price")),
                        status["current_price"],
                    )
                    self.state.save()
                    status["managed_position"] = True
                    LOGGER.warning("Existing holding adopted into bot management.")

                if status["holding"] and not self.is_managed_position() and not self._unmanaged_notice_shown:
                    LOGGER.warning("Existing holding detected, but it is not managed by this bot. Observing only.")
                    self._unmanaged_notice_shown = True

                self.update_status(status)

                sell_reason = self.should_sell_by_stop_request(status) or self.should_sell_by_strategy(status)
                if sell_reason and status["holding"]:
                    self.sell(status, sell_reason)
                    if self.exit_after_close:
                        LOGGER.info("Session closed after sell.")
                        break
                    time.sleep(self.config.loop_interval_sec)
                    continue

                if self.exit_after_close and not status["holding"]:
                    LOGGER.info("No open position. Session stopped cleanly.")
                    break

                if self.exit_after_close and status["holding"] and not self.is_managed_position():
                    LOGGER.info("Unmanaged position is open. Session stopped without selling it.")
                    break

                if self.should_buy(status, context):
                    self.buy(status, context)

            except Exception as exc:  # noqa: BLE001
                LOGGER.exception("Loop error: %s", exc)

            time.sleep(self.config.loop_interval_sec)


def main() -> None:
    setup_logging()
    config = load_config()
    bot = SessionBot(config)
    bot.run()


if __name__ == "__main__":
    main()
