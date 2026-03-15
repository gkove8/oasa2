"""
Athens Bus Alert Bot — Render deployment
Polls OASA Telematics API every minute and sends an email alert
when your bus is approaching your stop.
"""

import os
import time
import logging
import smtplib
import requests
from email.mime.text import MIMEText
from datetime import datetime, timedelta
from threading import Thread
from flask import Flask

# ── Config ────────────────────────────────────────────────────────────────────
LINE_NUMBER   = os.environ.get("LINE_NUMBER", "608")
STOP_ID       = os.environ.get("STOP_ID", "190004")
ALERT_MINUTES = int(os.environ.get("ALERT_MINUTES", "5"))
POLL_INTERVAL = int(os.environ.get("POLL_INTERVAL", "60"))
COOLDOWN_MINS = int(os.environ.get("COOLDOWN_MINS", "15"))

GMAIL_ADDRESS  = os.environ["GMAIL_ADDRESS"]
GMAIL_APP_PASS = os.environ["GMAIL_APP_PASSWORD"]
ALERT_EMAIL    = os.environ["ALERT_EMAIL"]

# ── Logging ───────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger(__name__)

OASA_BASE = "http://telematics.oasa.gr/api/"


# ── OASA API — all calls are POST with params in the URL ──────────────────────
def oasa_post(act, p1=None, p2=None):
    url = f"{OASA_BASE}?act={act}"
    if p1:
        url += f"&p1={p1}"
    if p2:
        url += f"&p2={p2}"
    resp = requests.post(url, timeout=10)
    resp.raise_for_status()
    return resp.json()


def get_line_code(line_number):
    lines = oasa_post("webGetLines")
    for line in lines:
        if line.get("LineID", "").strip() == line_number.strip():
            return line["LineCode"]
    return None


def get_route_codes(line_code):
    routes = oasa_post("webGetRoutes", p1=line_code)
    return [str(r["RouteCode"]) for r in routes]


def get_arrivals(stop_id):
    result = oasa_post("getStopArrivals", p1=stop_id)
    return result or []


# ── Gmail SMTP ────────────────────────────────────────────────────────────────
def send_email(message):
    msg = MIMEText(message)
    msg["Subject"] = f"Bus {LINE_NUMBER} arriving soon!"
    msg["From"] = GMAIL_ADDRESS
    msg["To"] = ALERT_EMAIL
    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as smtp:
        smtp.login(GMAIL_ADDRESS, GMAIL_APP_PASS)
        smtp.send_message(msg)


# ── Bot logic ─────────────────────────────────────────────────────────────────
last_alert_time = None


def check_and_alert(line_code, route_codes):
    global last_alert_time

    if last_alert_time:
        elapsed = datetime.now() - last_alert_time
        if elapsed < timedelta(minutes=COOLDOWN_MINS):
            remaining = COOLDOWN_MINS - int(elapsed.total_seconds() / 60)
            log.info(f"Cooldown active, skipping ({remaining} min remaining)")
            return

    arrivals = get_arrivals(STOP_ID)
    if not arrivals:
        log.info(f"No arrival data for stop {STOP_ID}")
        return

    our_arrivals = [
        a for a in arrivals
        if str(a.get("route_code")) in route_codes
    ]

    if not our_arrivals:
        log.info(f"Line {LINE_NUMBER} not in arrivals at stop {STOP_ID}")
        return

    for arrival in our_arrivals:
        try:
            minutes = int(arrival["btime2"])
        except (KeyError, ValueError):
            continue

        log.info(f"Line {LINE_NUMBER} arriving in {minutes} min(s)")

        if minutes <= ALERT_MINUTES:
            direction = arrival.get("route_descr", "")
            send_email(
                f"Bus {LINE_NUMBER} arriving in {minutes} minute(s)!\n"
                f"Stop: {STOP_ID}\n"
                f"Direction: {direction}"
            )
            last_alert_time = datetime.now()
            log.info(f"Alert sent! Bus in {minutes} min(s).")
            break


def run_bot():
    log.info(f"Bus Alert Bot starting — Line: {LINE_NUMBER}, Stop: {STOP_ID}")

    line_code = get_line_code(LINE_NUMBER)
    if not line_code:
        log.error(f"Cannot resolve LineCode for '{LINE_NUMBER}'. Check LINE_NUMBER env var.")
        return

    log.info(f"Resolved LineCode: {line_code}")

    route_codes = get_route_codes(line_code)
    if not route_codes:
        log.error("No routes found for this line.")
        return

    log.info(f"Route codes: {route_codes}")

    while True:
        try:
            check_and_alert(line_code, route_codes)
        except Exception as e:
            log.error(f"Error in check loop: {e}")
        time.sleep(POLL_INTERVAL)


# ── Flask keepalive (required for Render free tier) ───────────────────────────
app = Flask(__name__)

@app.route("/")
def health():
    return {"status": "running", "line": LINE_NUMBER, "stop": STOP_ID}, 200

@app.route("/status")
def status():
    return {
        "line": LINE_NUMBER,
        "stop": STOP_ID,
        "alert_minutes": ALERT_MINUTES,
        "last_alert": str(last_alert_time) if last_alert_time else "Never",
    }, 200


if __name__ == "__main__":
    bot_thread = Thread(target=run_bot, daemon=True)
    bot_thread.start()
    port = int(os.environ.get("PORT", 8080))
    app.run(host="0.0.0.0", port=port)
