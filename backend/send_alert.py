"""
Email Alert Dispatcher for BYOD Anomaly Detection System.
Uses Brevo HTTP API for reliable delivery on cloud platforms.
"""

import logging
import os
import threading
from typing import Optional, Tuple
import requests
import pandas as pd

try:
    from backend.config import (
        BREVO_API_KEY,
        SENDER_EMAIL,
        SENDER_NAME,
        REAL_TIME_ANOMALIES_LOG,
    )
except ImportError:
    from config import (
        BREVO_API_KEY,
        SENDER_EMAIL,
        SENDER_NAME,
        REAL_TIME_ANOMALIES_LOG,
    )

logger = logging.getLogger("BYOD.SendAlert")
if not logger.handlers:
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("[%(asctime)s] %(levelname)s [%(name)s]: %(message)s"))
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)

BREVO_API_URL = "https://api.brevo.com/v3/smtp/email"


def _get_credentials() -> Tuple[str, str, str]:
    """Retrieves Brevo API key and sender details from environment."""
    api_key = os.environ.get("BREVO_API_KEY", BREVO_API_KEY or "").strip()
    sender = os.environ.get("SMTP_SENDER_EMAIL", SENDER_EMAIL or "").strip()
    name = os.environ.get("SENDER_NAME", SENDER_NAME or "BYOD Sentinel").strip()
    return api_key, sender, name


def _send_email(recipient: str, subject: str, body: str) -> Tuple[bool, str]:
    """Sends email via Brevo HTTP API."""
    api_key, sender, name = _get_credentials()

    if not api_key or not sender:
        logger.error("Brevo not configured: missing BREVO_API_KEY or SMTP_SENDER_EMAIL")
        return False, "Set BREVO_API_KEY and SMTP_SENDER_EMAIL to enable email."

    logger.info(f"Sending email: {sender} -> {recipient}")

    payload = {
        "sender": {"name": name, "email": sender},
        "to": [{"email": recipient}],
        "subject": subject,
        "textContent": body,
    }

    headers = {
        "accept": "application/json",
        "content-type": "application/json",
        "api-key": api_key,
    }

    try:
        resp = requests.post(BREVO_API_URL, json=payload, headers=headers, timeout=15, allow_redirects=False)
        if resp.status_code == 201:
            logger.info("Brevo accepted email for %s", recipient)
            return True, "Brevo accepted the email for delivery."

        detail = resp.text.replace(api_key, "[redacted]")[:200]
        logger.error("Brevo API error (%s): %s", resp.status_code, detail)
        return False, f"Brevo rejected the request (HTTP {resp.status_code}). See server logs for details."
    except requests.Timeout:
        logger.error("Brevo email request timed out")
        return False, "The Brevo API request timed out."
    except requests.RequestException as exc:
        logger.error("Brevo request failed: %s", type(exc).__name__)
        return False, "Could not complete the Brevo API request."


def send_test_email(test_recipient: Optional[str] = None) -> Tuple[bool, str]:
    """Sends a test email to verify Brevo configuration."""
    _, sender, _ = _get_credentials()
    recipient = test_recipient or sender
    return _send_email(recipient, "BYOD Sentinel: Email Verification", "Email configuration verified successfully.")


def send_threshold_alert(
    recipient_email: str,
    user_id: int,
    url: str,
    category: str,
    time_spent: int,
    excess_time: any,
    threshold: int = 300,
) -> Tuple[bool, str]:
    """Sends notification when non-productive time limit is exceeded."""
    _, sender, _ = _get_credentials()
    target = recipient_email if (recipient_email and "@" in recipient_email) else sender

    subject = f"Alert: Non-Productive Limit Exceeded (User {user_id})"
    body = (
        f"User {user_id} exceeded allowed duration on {url} ({category}).\n"
        f"Time spent: {time_spent}s (Limit: {threshold}s, Excess: +{excess_time}s)."
    )

    logger.info(f"Sending threshold alert for User {user_id} to {target}")
    success, message = _send_email(target, subject, body)

    # CC to admin
    if success and sender and sender != target:
        _send_email(sender, subject, body)

    return success, message


def dispatch_threshold_alert_async(
    recipient_email: str,
    user_id: int,
    url: str,
    category: str,
    time_spent: int,
    excess_time: any,
    threshold: int = 300,
):
    """Fires threshold alert in background thread."""
    thread = threading.Thread(
        target=send_threshold_alert,
        args=(recipient_email, user_id, url, category, time_spent, excess_time, threshold),
        daemon=True,
    )
    thread.start()


def send_email(recipient_email: str, user_id: int, session_duration: int) -> bool:
    """Sends behavioral anomaly notification."""
    subject = f"Alert: Unusual Browsing Activity (User {user_id})"
    body = f"User {user_id} flagged for anomalous session pattern. Duration: {session_duration}s."
    success, _ = _send_email(recipient_email, subject, body)
    return success


def send_anomaly_alerts(csv_path: Optional[str] = None) -> int:
    """Processes anomalies file and dispatches notifications for flagged sessions."""
    target_csv = str(csv_path or REAL_TIME_ANOMALIES_LOG)
    if not os.path.exists(target_csv):
        return 0

    try:
        anomalies_df = pd.read_csv(target_csv)
    except Exception as e:
        logger.error(f"Failed to read anomalies file {target_csv}: {e}")
        return 0

    if anomalies_df.empty:
        return 0

    condition = False
    if "Anomaly" in anomalies_df.columns:
        condition = (anomalies_df["Anomaly"] == 1)
    if "Z_Anomaly" in anomalies_df.columns:
        condition = condition | (anomalies_df["Z_Anomaly"] == 1)

    anomalous_users = anomalies_df[condition] if isinstance(condition, pd.Series) else pd.DataFrame()
    dispatched_count = 0

    for _, row in anomalous_users.iterrows():
        email = row.get("E_mail")
        user_id = row.get("User_Id")
        duration = row.get("Session_Duration", 0)

        if pd.notna(email) and email:
            if send_email(str(email), user_id, int(duration)):
                dispatched_count += 1

    return dispatched_count


if __name__ == "__main__":
    success, msg = send_test_email()
    print("Test result:", success, msg)
