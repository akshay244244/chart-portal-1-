# Chart Portal

Upload an Excel/CSV file of OHLC candles + indicator values and analyse it in a
TradingView-style chart in the browser. No calculations are done – everything is
plotted straight from the file.

- Built with **FastAPI** (backend) and **TradingView Lightweight Charts v5** (chart, bundled in `static/`, works offline)
- X-axis is the **bar number** (Renko / non-uniform time); the real timestamp is shown in the legend, crosshair and Data Window

## Features

| Area | What it does |
|---|---|
| Upload | Toolbar button, empty-state button, or drag & drop anywhere. `.xlsx .xls .csv` |
| Date range | After upload the chart is NOT drawn yet. Pick **From** and **To** dates (date only) in the bar under the toolbar and click **Show** → only candles from From 00:00 to To 23:59 are drawn. Shows “Showing N of M candles · From → To”. Bar numbers stay the original row numbers (Excel row = bar # + 2). Files without a timestamp column are shown in full |
| Chart types | Candles, hollow candles, bars, line, area |
| Indicators | Popup with search: add/remove any column, choose **Overlay** or **Subplot**, colour, line width |
| Legend (top-left of each pane) | Live values on hover; hover a name for 👁 hide · ⚙ settings · ✕ remove |
| Buy / Sell arrows | From a `Type` column: `B` = Buy (green ▲ below the candle), `S` = Sell (red ▼ above). No `Type` column → no arrows |
| Data Window (right panel) | Every column of the hovered bar, including non-plotted ones |
| Navigation | Scroll = zoom, drag = pan, drag price axis = Y zoom, Fit / 100 / 300 bars, Go to bar # (original bar number, must be inside the chosen range), Alt+R reset |
| Other | Dark/light theme, screenshot download, fullscreen, settings remembered per browser |

## File format

Required: `open, high, low, close` (any letter case)
Optional: `timestamp`, `volume`, `Type` (B / S)

Dates are detected automatically: Indian `03-09-2026 20:02` (day first), US `2/3/26 0:01` (month first, as Excel saves in US format), ISO `2026-09-03` or real Excel date cells.
Every other numeric column becomes an indicator. Known names are placed automatically:

- Overlay: `EMA SMA MA VWAP BB_Upper BB_Middle BB_Lower ST_Value` (ST_Value = Supertrend line: green below price, red above)
- Subplot: `RSI`, `ADX + P_DI + N_DI` (one panel), `MACD + MACD_Signal + MACD_Hist` (one panel), `ATR`
- Other Supertrend columns (`ST_Trend ST_Ind ST_BLB ST_BUB ST_FLB ST_FUB`) are ignored – not plotted, not shown
- Unknown columns (e.g. helper columns `aa`, `bb`): NOT drawn by default; shown in the Data Window and can be switched on from the Indicators popup

Limit: `MAX_ROWS` candles per file (default 50 000) and `MAX_FILE_MB` (default 25).

## Run locally

```bash
pip install -r requirements.txt
uvicorn server:app --host 0.0.0.0 --port 8000
```
Open http://localhost:8000

## Deploy on the cloud server (static/public IP)

### Linux (Ubuntu) – runs as a service, restarts automatically

```bash
sudo apt update && sudo apt install -y python3-venv
sudo mkdir -p /opt/chart-portal && sudo chown $USER /opt/chart-portal
# copy this folder's contents into /opt/chart-portal (scp / WinSCP / git)
cd /opt/chart-portal
python3 -m venv venv && ./venv/bin/pip install -r requirements.txt

sudo tee /etc/systemd/system/chart-portal.service >/dev/null <<'EOF'
[Unit]
Description=Chart Portal
After=network.target
[Service]
WorkingDirectory=/opt/chart-portal
ExecStart=/opt/chart-portal/venv/bin/uvicorn server:app --host 0.0.0.0 --port 8000 --workers 2
Restart=always
[Install]
WantedBy=multi-user.target
EOF
sudo systemctl daemon-reload && sudo systemctl enable --now chart-portal
sudo ufw allow 8000/tcp        # if ufw is on
```
Also open **TCP port 8000** in the cloud provider's firewall / security group.
Then open `http://<STATIC_IP>:8000` from any browser.

### Windows Server

```powershell
cd C:\chart-portal
python -m venv venv
venv\Scripts\pip install -r requirements.txt
venv\Scripts\uvicorn server:app --host 0.0.0.0 --port 8000
New-NetFirewallRule -DisplayName "Chart Portal" -Direction Inbound -Protocol TCP -LocalPort 8000 -Action Allow
```
To keep it running after logout, register it with Task Scheduler ("At startup") or NSSM.

### Docker (either OS)

```bash
docker build -t chart-portal .
docker run -d --restart=always -p 8000:8000 --name chart-portal chart-portal
```

### Security note
The portal has no login. Anyone who knows the IP and port can open it. If that
matters, restrict port 8000 to your own IPs in the cloud firewall, or put it behind
nginx with basic auth.

## Project layout

```
server.py          FastAPI app: /  (page), /api/upload (file -> JSON), /api/health
static/index.html  The whole UI (toolbar, chart, legends, panels)
static/lightweight-charts.standalone.production.js   TradingView chart library (Apache-2.0)
sample_data/       Example files
```
