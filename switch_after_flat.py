from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

import pyupbit
from dotenv import load_dotenv


BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env", override=True)

DASHBOARD_URL = "http://127.0.0.1:8765"
LOG_FILE = BASE_DIR / "switch_after_flat.log"
TICKER = __import__("os").getenv("UPBIT_TICKER", "KRW-ETH").strip()
ACCESS_KEY = __import__("os").getenv("UPBIT_ACCESS_KEY", "").strip()
SECRET_KEY = __import__("os").getenv("UPBIT_SECRET_KEY", "").strip()


def log(message: str) -> None:
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"{timestamp} | {message}"
    print(line)
    with LOG_FILE.open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")


def post_action(action: str) -> dict:
    req = urllib.request.Request(f"{DASHBOARD_URL}/api/{action}", method="POST")
    with urllib.request.urlopen(req, timeout=5) as response:
        return json.loads(response.read().decode("utf-8"))


def get_dashboard_status() -> dict:
    with urllib.request.urlopen(f"{DASHBOARD_URL}/api/status", timeout=5) as response:
        return json.loads(response.read().decode("utf-8"))


def get_coin_balance(upbit: pyupbit.Upbit, ticker: str) -> float:
    try:
        balance = upbit.get_balance(ticker)
        return float(balance or 0.0)
    except Exception:
        symbol = ticker.split("-")[1]
        balance = upbit.get_balance(symbol)
        return float(balance or 0.0)


def main() -> None:
    if not ACCESS_KEY or not SECRET_KEY:
        raise RuntimeError("Missing Upbit API keys in .env")

    upbit = pyupbit.Upbit(ACCESS_KEY, SECRET_KEY)
    log(f"Watcher armed for {TICKER}. Sending graceful stop to current bot.")

    try:
        result = post_action("stop")
        log(f"Stop response: {result.get('message', result)}")
    except urllib.error.URLError as exc:
        log(f"Failed to send stop request: {exc}")
        raise

    last_balance_log_at = 0.0
    while True:
        try:
            payload = get_dashboard_status()
            bot_running = bool(payload.get("bot", {}).get("running"))
            balance = get_coin_balance(upbit, TICKER)

            now = time.time()
            if now - last_balance_log_at >= 15:
                log(f"Watching position | bot_running={bot_running} | balance={balance:.8f}")
                last_balance_log_at = now

            if balance > 0:
                time.sleep(3)
                continue

            if bot_running:
                time.sleep(2)
                continue

            result = post_action("start")
            log(f"Restarted bot with latest strategy: {result.get('message', result)}")
            break
        except Exception as exc:  # noqa: BLE001
            log(f"Watcher loop error: {exc}")
            time.sleep(3)


if __name__ == "__main__":
    main()
