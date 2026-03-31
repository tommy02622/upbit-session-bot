from __future__ import annotations

import csv
import json
import os
import subprocess
import sys
import threading
import time
import webbrowser
from collections import deque
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from dotenv import dotenv_values, load_dotenv


BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

HOST = "127.0.0.1"
PORT = int(os.getenv("DASHBOARD_PORT", "8765"))
STATUS_FILE = BASE_DIR / os.getenv("STATUS_FILE", "session_status.json")
TRADE_LOG_FILE = BASE_DIR / os.getenv("TRADE_LOG_FILE", "session_trade_log.csv")
COMMAND_FILE = BASE_DIR / os.getenv("COMMAND_FILE", "bot_command.json")
RUNTIME_LOG_FILE = BASE_DIR / os.getenv("RUNTIME_LOG_FILE", "runtime.log")
BOT_SCRIPT = BASE_DIR / "session_bot.py"


HTML = """<!doctype html>
<html lang="ko">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Upbit Session Bot</title>
  <style>
    :root {
      color-scheme: light;
      --bg: #f4f6fb;
      --panel: #ffffff;
      --ink: #162033;
      --muted: #667085;
      --line: #d7dfef;
      --accent: #1666ff;
      --danger: #d92d20;
      --warn: #b54708;
      --good: #067647;
      --shadow: 0 18px 50px rgba(16, 24, 40, 0.08);
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      font-family: "Segoe UI", "Pretendard", "Noto Sans KR", sans-serif;
      background:
        radial-gradient(circle at top left, rgba(22, 102, 255, 0.10), transparent 28%),
        radial-gradient(circle at top right, rgba(6, 118, 71, 0.10), transparent 22%),
        var(--bg);
      color: var(--ink);
    }
    .wrap {
      max-width: 1200px;
      margin: 0 auto;
      padding: 28px 20px 56px;
    }
    .hero {
      display: flex;
      justify-content: space-between;
      gap: 20px;
      align-items: center;
      margin-bottom: 20px;
    }
    h1 {
      margin: 0;
      font-size: 30px;
      line-height: 1.1;
    }
    .sub {
      margin-top: 8px;
      color: var(--muted);
      font-size: 15px;
    }
    .badge {
      display: inline-flex;
      align-items: center;
      gap: 8px;
      padding: 10px 14px;
      border-radius: 999px;
      font-weight: 700;
      background: rgba(22, 102, 255, 0.10);
      color: var(--accent);
    }
    .grid {
      display: grid;
      grid-template-columns: repeat(12, minmax(0, 1fr));
      gap: 16px;
    }
    .panel {
      background: var(--panel);
      border: 1px solid var(--line);
      border-radius: 22px;
      box-shadow: var(--shadow);
      padding: 18px;
    }
    .panel h2 {
      margin: 0 0 14px;
      font-size: 18px;
    }
    .controls { grid-column: span 12; }
    .summary { grid-column: span 12; }
    .status { grid-column: span 7; }
    .log { grid-column: span 5; }
    .trades { grid-column: span 12; }
    .button-row {
      display: flex;
      flex-wrap: wrap;
      gap: 10px;
    }
    button {
      appearance: none;
      border: 0;
      border-radius: 14px;
      padding: 12px 16px;
      font-size: 14px;
      font-weight: 700;
      cursor: pointer;
      transition: transform 0.15s ease, opacity 0.15s ease;
    }
    button:hover { transform: translateY(-1px); }
    button.primary { background: var(--accent); color: #fff; }
    button.secondary { background: #e9eefb; color: var(--ink); }
    button.warn { background: #fff4e5; color: var(--warn); }
    button.danger { background: #fee4e2; color: var(--danger); }
    .hint {
      margin-top: 12px;
      color: var(--muted);
      font-size: 13px;
    }
    .cards {
      display: grid;
      grid-template-columns: repeat(4, minmax(0, 1fr));
      gap: 12px;
    }
    .card {
      background: linear-gradient(180deg, #fff, #f8faff);
      border: 1px solid var(--line);
      border-radius: 18px;
      padding: 14px;
    }
    .label {
      color: var(--muted);
      font-size: 12px;
      font-weight: 700;
      letter-spacing: 0.02em;
      text-transform: uppercase;
    }
    .value {
      margin-top: 8px;
      font-size: 22px;
      font-weight: 800;
    }
    .value.small { font-size: 18px; }
    .meta {
      margin-top: 6px;
      color: var(--muted);
      font-size: 12px;
    }
    .rows {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 12px;
    }
    .row {
      padding: 12px 14px;
      border: 1px solid var(--line);
      border-radius: 16px;
      background: #fbfcff;
    }
    .row strong {
      display: block;
      margin-bottom: 6px;
      font-size: 13px;
      color: var(--muted);
    }
    .row span {
      font-size: 17px;
      font-weight: 700;
    }
    pre {
      margin: 0;
      max-height: 410px;
      overflow: auto;
      background: #111827;
      color: #e5e7eb;
      border-radius: 18px;
      padding: 14px;
      font-size: 12px;
      line-height: 1.5;
      white-space: pre-wrap;
      word-break: break-word;
    }
    table {
      width: 100%;
      border-collapse: collapse;
      font-size: 13px;
    }
    th, td {
      text-align: left;
      padding: 12px 10px;
      border-bottom: 1px solid var(--line);
    }
    th { color: var(--muted); font-weight: 700; }
    .good { color: var(--good); }
    .bad { color: var(--danger); }
    .muted { color: var(--muted); }
    #flash {
      margin-top: 14px;
      min-height: 20px;
      font-size: 13px;
      color: var(--accent);
      font-weight: 700;
    }
    @media (max-width: 980px) {
      .status, .log { grid-column: span 12; }
      .cards { grid-template-columns: repeat(2, minmax(0, 1fr)); }
    }
    @media (max-width: 680px) {
      .hero { flex-direction: column; align-items: flex-start; }
      .cards, .rows { grid-template-columns: 1fr; }
      .wrap { padding: 20px 14px 40px; }
      h1 { font-size: 24px; }
    }
  </style>
</head>
<body>
  <div class="wrap">
    <div class="hero">
      <div>
        <h1>업비트 세션 봇 대시보드</h1>
        <div class="sub">한 번에 켜고, 실시간 상태와 최근 거래를 로컬 브라우저에서 바로 확인합니다.</div>
      </div>
      <div class="badge" id="bot-state">불러오는 중...</div>
    </div>

    <div class="grid">
      <section class="panel controls">
        <h2>제어</h2>
        <div class="button-row">
          <button class="primary" onclick="sendAction('start')">봇 시작</button>
          <button class="warn" onclick="sendAction('stop')">수익권 정리 후 종료</button>
          <button class="danger" onclick="sendAction('force-stop')">즉시 매도 후 종료</button>
          <button class="secondary" onclick="refreshData(true)">지금 새로고침</button>
        </div>
        <div class="hint">`stop`은 신규 매수를 막고 수익권에서 정리합니다. `force-stop`은 즉시 정리 요청입니다.</div>
        <div id="flash"></div>
      </section>

      <section class="panel summary">
        <h2>한눈에 보기</h2>
        <div class="cards">
          <div class="card">
            <div class="label">현재가</div>
            <div class="value" id="current-price">-</div>
            <div class="meta" id="ticker">-</div>
          </div>
          <div class="card">
          <div class="label">예상 순손익률</div>
          <div class="value" id="pnl-rate">-</div>
          <div class="meta" id="pnl-krw">-</div>
          </div>
          <div class="card">
            <div class="label">보유 상태</div>
            <div class="value small" id="holding-state">-</div>
            <div class="meta" id="managed-state">-</div>
          </div>
          <div class="card">
            <div class="label">현재 시그널</div>
            <div class="value small" id="signal">-</div>
            <div class="meta" id="last-action">-</div>
          </div>
        </div>
      </section>

      <section class="panel status">
        <h2>상세 상태</h2>
        <div class="rows">
          <div class="row"><strong>원화 잔고</strong><span id="krw-balance">-</span></div>
          <div class="row"><strong>코인 수량</strong><span id="coin-balance">-</span></div>
          <div class="row"><strong>평균 매수가</strong><span id="avg-buy-price">-</span></div>
          <div class="row"><strong>현재 평가금액</strong><span id="current-value">-</span></div>
          <div class="row"><strong>진입 트리거 가격</strong><span id="entry-trigger">-</span></div>
          <div class="row"><strong>RSI / 이전 RSI</strong><span id="rsi">-</span></div>
          <div class="row"><strong>MA 빠름 / 느림</strong><span id="ma">-</span></div>
          <div class="row"><strong>예상 왕복 수수료</strong><span id="fee-rate">-</span></div>
          <div class="row"><strong>현재 매수 대기 사유</strong><span id="wait-reason">-</span></div>
          <div class="row"><strong>마지막 매수 / 매도</strong><span id="last-times">-</span></div>
        </div>
      </section>

      <section class="panel log">
        <h2>실행 로그</h2>
        <pre id="runtime-log">로그를 불러오는 중입니다...</pre>
      </section>

      <section class="panel trades">
        <h2>최근 거래</h2>
        <table>
          <thead>
            <tr>
              <th>시간</th>
              <th>액션</th>
              <th>가격</th>
              <th>평가손익률</th>
              <th>주문금액</th>
              <th>메모</th>
            </tr>
          </thead>
          <tbody id="trade-rows">
            <tr><td colspan="6" class="muted">아직 거래 기록이 없습니다.</td></tr>
          </tbody>
        </table>
      </section>
    </div>
  </div>

  <script>
    const money = (value) => {
      if (value === null || value === undefined || value === "") return "-";
      const number = Number(value);
      if (Number.isNaN(number)) return String(value);
      return new Intl.NumberFormat("ko-KR", { maximumFractionDigits: 0 }).format(number) + "원";
    };

    const number = (value, digits = 4) => {
      if (value === null || value === undefined || value === "") return "-";
      const num = Number(value);
      if (Number.isNaN(num)) return String(value);
      return num.toLocaleString("ko-KR", { maximumFractionDigits: digits });
    };

    const pct = (value) => {
      if (value === null || value === undefined || value === "") return "-";
      const num = Number(value);
      if (Number.isNaN(num)) return String(value);
      return `${num.toFixed(3)}%`;
    };

    function setText(id, text, className = "") {
      const el = document.getElementById(id);
      if (!el) return;
      el.textContent = text;
      el.className = className;
    }

    async function sendAction(action) {
      const response = await fetch(`/api/${action}`, { method: "POST" });
      const payload = await response.json();
      setText("flash", payload.message || "요청을 보냈습니다.");
      await refreshData(false);
    }

    async function refreshData(showFlash) {
      const response = await fetch("/api/status");
      const payload = await response.json();
      const bot = payload.bot || {};
      const status = payload.status || {};
      const trades = payload.trades || [];
      const logs = payload.runtime_log || [];

      const stateLabel = bot.running ? `실행 중 (PID ${bot.pid ?? "-"})` : "중지됨";
      setText("bot-state", stateLabel);
      setText("ticker", status.ticker || "-");
      setText("current-price", number(status.current_price, 0));
      const netRate = Number(status.estimated_net_profit_rate ?? status.unrealized_profit_rate ?? 0);
      const netKrw = Number(status.estimated_net_profit_krw ?? status.unrealized_profit_krw ?? 0);
      setText("pnl-rate", pct(netRate), netRate >= 0 ? "value good" : "value bad");
      setText("pnl-krw", money(netKrw), netKrw >= 0 ? "meta good" : "meta bad");
      setText("holding-state", status.holding ? "보유 중" : "미보유");
      setText("managed-state", status.managed_position ? "봇 관리 포지션" : "직접 보유 또는 없음");
      setText("signal", status.signal || "-");
      setText("last-action", status.last_action ? `마지막 액션: ${status.last_action}` : "마지막 액션 없음");
      setText("krw-balance", money(status.krw_balance));
      setText("coin-balance", number(status.coin_balance, 8));
      setText("avg-buy-price", money(status.avg_buy_price));
      setText("current-value", money(status.current_value_krw));
      setText("entry-trigger", money(status.entry_trigger_price));
      setText("rsi", `${number(status.rsi, 2)} / ${number(status.prev_rsi, 2)}`);
      setText("ma", `${number(status.ma_fast, 0)} / ${number(status.ma_slow, 0)}`);
      setText("fee-rate", pct(status.estimated_round_trip_fee_pct));
      setText("wait-reason", status.buy_wait_reason || "-");
      const lastBuy = status.last_buy_time_kst || "-";
      const lastSell = status.last_sell_time_kst || "-";
      setText("last-times", `매수 ${lastBuy} | 매도 ${lastSell}`);

      const logEl = document.getElementById("runtime-log");
      logEl.textContent = logs.length ? logs.join("\\n") : "아직 실행 로그가 없습니다.";
      logEl.scrollTop = logEl.scrollHeight;

      const rows = document.getElementById("trade-rows");
      rows.innerHTML = "";
      if (!trades.length) {
        rows.innerHTML = '<tr><td colspan="6" class="muted">아직 거래 기록이 없습니다.</td></tr>';
      } else {
        for (const trade of trades) {
          const pnl = Number(trade.pnl_pct || 0);
          const tr = document.createElement("tr");
          tr.innerHTML = `
            <td>${trade.timestamp_kst || "-"}</td>
            <td>${trade.action || "-"}</td>
            <td>${money(trade.price)}</td>
            <td class="${pnl >= 0 ? "good" : "bad"}">${pct(trade.pnl_pct)}</td>
            <td>${money(trade.order_value_krw)}</td>
            <td>${trade.note || "-"}</td>
          `;
          rows.appendChild(tr);
        }
      }

      if (showFlash) {
        setText("flash", `마지막 갱신: ${new Date().toLocaleTimeString("ko-KR")}`);
      }
    }

    refreshData(true);
    setInterval(() => refreshData(false), 2000);
  </script>
</body>
</html>
"""


class BotProcessManager:
    def __init__(self) -> None:
        self.process: subprocess.Popen[str] | None = None
        self.lock = threading.Lock()

    def is_running(self) -> bool:
        with self.lock:
            if self.process and self.process.poll() is None:
                return True
            if self.process and self.process.poll() is not None:
                self.process = None
            return False

    def get_pid(self) -> int | None:
        with self.lock:
            if self.process and self.process.poll() is None:
                return self.process.pid
            return None

    def start(self) -> tuple[bool, str]:
        with self.lock:
            if self.process and self.process.poll() is None:
                return False, "봇이 이미 실행 중입니다."
            try:
                COMMAND_FILE.unlink()
            except FileNotFoundError:
                pass
            except OSError:
                pass

            log_handle = RUNTIME_LOG_FILE.open("a", encoding="utf-8")
            env = os.environ.copy()
            env.update({key: value for key, value in dotenv_values(BASE_DIR / ".env").items() if value is not None})
            self.process = subprocess.Popen(
                [sys.executable, str(BOT_SCRIPT)],
                cwd=str(BASE_DIR),
                stdin=subprocess.DEVNULL,
                stdout=log_handle,
                stderr=subprocess.STDOUT,
                text=True,
                env=env,
            )
            return True, f"봇을 시작했습니다. PID {self.process.pid}"

    def send_command(self, command: str) -> str:
        if not self.is_running():
            return "현재 대시보드에서 실행 중인 봇이 없어 명령을 보내지 않았습니다."
        payload = {
            "command": command,
            "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        COMMAND_FILE.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return f"{command} 요청을 보냈습니다."

    def snapshot(self) -> dict[str, Any]:
        running = self.is_running()
        return {
            "running": running,
            "pid": self.get_pid() if running else None,
        }


MANAGER = BotProcessManager()


def load_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def tail_lines(path: Path, limit: int = 120) -> list[str]:
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8", errors="ignore") as handle:
        return list(deque((line.rstrip() for line in handle), maxlen=limit))


def load_recent_trades(path: Path, limit: int = 15) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    return list(reversed(rows[-limit:]))


class DashboardHandler(BaseHTTPRequestHandler):
    def _send_json(self, payload: dict[str, Any], status: int = HTTPStatus.OK) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _send_html(self, html: str) -> None:
        raw = html.encode("utf-8")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, format: str, *args: Any) -> None:
        return

    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/":
            self._send_html(HTML)
            return

        if self.path == "/api/status":
            self._send_json(
                {
                    "bot": MANAGER.snapshot(),
                    "status": load_json(STATUS_FILE),
                    "trades": load_recent_trades(TRADE_LOG_FILE),
                    "runtime_log": tail_lines(RUNTIME_LOG_FILE),
                }
            )
            return

        self._send_json({"message": "Not found"}, status=HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:  # noqa: N802
        if self.path == "/api/start":
            ok, message = MANAGER.start()
            self._send_json({"ok": ok, "message": message})
            return

        if self.path == "/api/stop":
            self._send_json({"ok": True, "message": MANAGER.send_command("stop")})
            return

        if self.path == "/api/force-stop":
            self._send_json({"ok": True, "message": MANAGER.send_command("force-stop")})
            return

        self._send_json({"message": "Not found"}, status=HTTPStatus.NOT_FOUND)


def open_browser_later() -> None:
    time.sleep(1)
    webbrowser.open(f"http://{HOST}:{PORT}")


def main() -> None:
    print(f"Dashboard running at http://{HOST}:{PORT}")
    print("Press Ctrl+C to stop the dashboard server.")
    threading.Thread(target=open_browser_later, daemon=True).start()
    server = ThreadingHTTPServer((HOST, PORT), DashboardHandler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
