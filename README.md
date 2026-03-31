# Upbit Session Bot
<img width="1235" height="1217" alt="image" src="https://github.com/user-attachments/assets/83661ca4-ae1f-40e6-bcc0-94fa0c591c5f" />


업비트 `KRW` 마켓용 로컬 세션 자동매매 봇입니다.  
화면이 없는 `Python` 봇과, 브라우저에서 상태를 확인하고 시작/종료할 수 있는 로컬 대시보드로 구성되어 있습니다.

이 저장소는 공개용 정리본입니다.

- 실제 API 키는 `.env`에만 넣습니다
- `.env`, 거래 로그, 상태 파일은 Git에 포함되지 않습니다
- 복제 후 `README` 순서대로 세팅하면 바로 실행할 수 있습니다

## 기능

- 업비트 `pyupbit` 기반 실주문 봇
- `3분봉 ETH` 세션형 단타 전략
- 로컬 웹 대시보드
- 현재가, 보유 상태, 평균 매수가, 순손익률 확인
- 최근 거래 로그 확인
- `stop`, `force-stop` 제어
- 기존 보유 포지션 자동 인수 옵션

## 파일 구성

- `session_bot.py`
  - 실제 자동매매 봇
- `dashboard_server.py`
  - 브라우저 대시보드 서버
- `Open-Upbit-Dashboard.bat`
  - 윈도우 원클릭 실행 파일
- `switch_after_flat.py`
  - 기존 포지션을 마무리한 뒤 최신 전략으로 자동 재시작할 때 쓰는 보조 스크립트
- `.env.example`
  - 공개용 환경변수 예시
- `.gitignore`
  - 민감 정보와 런타임 파일 제외 규칙

## 요구 사항

- Windows
- Python 3.11 이상 권장
- 업비트 Open API 키
  - 자산 조회
  - 주문 조회
  - 주문하기
- 허용 IP 등록 완료

## 설치

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

## 환경변수 설정

`.env.example`를 복사해서 `.env`로 만들고 값을 채우세요.

```powershell
Copy-Item .env.example .env
```

예시:

```env
UPBIT_ACCESS_KEY=your_access_key
UPBIT_SECRET_KEY=your_secret_key
UPBIT_TICKER=KRW-ETH
ADOPT_EXISTING_POSITION=false

BUY_PORTION=0.999
MAX_ORDER_KRW=30000
MIN_ORDER_KRW=5000
LOOP_INTERVAL_SEC=1
LOG_LEVEL=INFO

SESSION_INTERVAL=minute3
SESSION_CANDLE_COUNT=120
SESSION_FAST_MA=5
SESSION_SLOW_MA=18
SESSION_RSI_PERIOD=14
MOMENTUM_RSI_MIN=52
FEE_RATE_PCT=0.05
TAKE_PROFIT_PCT=0.45
STOP_LOSS_PCT=0.55
TRAIL_ARM_PCT=0.28
TRAIL_GAP_PCT=0.12
MAX_HOLD_MINUTES=45
REENTRY_COOLDOWN_MINUTES=2

STATE_FILE=state.json
STATUS_FILE=status.json
TRADE_LOG_FILE=trade_log.csv
COMMAND_FILE=bot_command.json
RUNTIME_LOG_FILE=runtime.log
DASHBOARD_PORT=8765
```

## 빠른 시작

가장 편한 방법은 아래 파일을 실행하는 것입니다.

```bat
Open-Upbit-Dashboard.bat
```

그러면 브라우저가 자동으로 열리고, 대시보드에서 아래 작업을 할 수 있습니다.

- 봇 시작
- 수익권 정리 후 종료
- 즉시 정리 후 종료
- 현재 포지션 확인
- 최근 거래 로그 확인

## 전략 개요

현재 공개 버전의 기본 전략은 `KRW-ETH 3분봉 모멘텀 단타형`입니다.

진입:

- 현재가가 빠른 이동평균선 위
- 빠른 이동평균선이 느린 이동평균선 위
- RSI가 기준치 이상이면서 직전 RSI보다 상승 중
- 현재가가 직전 캔들 고가를 돌파

청산:

- 순손익 기준 익절
- 순손익 기준 손절
- 트레일링 스탑
- 최대 보유 시간 초과 후 수익권 청산

## 대시보드

기본 주소:

```text
http://127.0.0.1:8765
```

대시보드에는 아래 정보가 표시됩니다.

- 실행 여부
- 현재가
- 예상 순손익률
- 보유 상태
- 매수 대기 사유
- 런타임 로그
- 최근 거래 내역

## 실행 파일 없이 콘솔로 실행

봇만 직접 실행:

```bash
python session_bot.py
```

대시보드만 직접 실행:

```bash
python dashboard_server.py
```

## 주의

- 실제 주문이 발생합니다
- 노트북이 절전 모드로 들어가면 봇도 멈춥니다
- 실전 사용 전에는 소액으로 충분히 확인하는 것을 권장합니다
- 공개 저장소에 `.env`를 올리면 안 됩니다

## 공개 저장소 업로드 전 체크

- `.env`가 Git에 포함되지 않는지 확인
- `status.json`, `trade_log.csv`, `runtime.log`, `state.json`이 Git에 포함되지 않는지 확인
- README가 최신 전략과 일치하는지 확인
