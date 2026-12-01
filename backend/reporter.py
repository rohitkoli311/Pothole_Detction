import os
import json
import smtplib
import ssl
from pathlib import Path
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.image import MIMEImage
from database import con, now_iso

CONFIG_PATH = Path(__file__).resolve().parent / 'email_config.json'
UPLOAD_DIR = Path(__file__).resolve().parent / 'uploads'

DEFAULT_APP_PASSWORD = "uxffzqpvtvdkqoeb"
DEFAULT_RECIPIENT = "pmc.roadcomplaints@gmail.com"

def load_email_config():
    cfg = {
        "smtp_server": "smtp.gmail.com",
        "smtp_port": 587,
        "app_password": DEFAULT_APP_PASSWORD,
        "sender_email": "",
        "default_recipient": DEFAULT_RECIPIENT,
        "auto_report_enabled": False
    }
    if CONFIG_PATH.exists():
        try:
            saved = json.loads(CONFIG_PATH.read_text(encoding='utf-8'))
            cfg.update(saved)
        except Exception:
            pass
    # Guarantee password is the generated app password
    if not cfg.get("app_password"):
        cfg["app_password"] = DEFAULT_APP_PASSWORD
    return cfg

def save_email_config(cfg):
    try:
        CONFIG_PATH.write_text(json.dumps(cfg, indent=2), encoding='utf-8')
        return True
    except Exception:
        return False

def verify_smtp_credentials(sender_email, password=None):
    cfg = load_email_config()
    sender = (sender_email or cfg.get('sender_email') or '').strip()
    if not sender or '@' not in sender:
        return {"success": False, "error": "Please enter a valid Gmail address."}
    
    pwd = (password or cfg.get('app_password') or DEFAULT_APP_PASSWORD).replace(" ", "").strip()
    if not pwd:
        return {"success": False, "error": "App password is missing."}
    
    try:
        ctx = ssl.create_default_context()
        with smtplib.SMTP(cfg.get('smtp_server', 'smtp.gmail.com'), cfg.get('smtp_port', 587), timeout=15) as server:
            server.ehlo('localhost')
            server.starttls(context=ctx)
            server.ehlo('localhost')
            server.login(sender, pwd)
            server.quit()
        return {"success": True, "message": f"Gmail authentication successful for {sender}!"}
    except smtplib.SMTPAuthenticationError as ae:
        return {
            "success": False,
            "error": f"Google rejected credentials: Ensure '{sender}' is the exact Google account where the App Password 'uxff zqpv tvdk qoeb' was generated."
        }
    except Exception as e:
        return {"success": False, "error": f"SMTP Connection error: {str(e)}"}

def send_pothole_complaint(report_id, sender_email=None, recipient_email=None, notes=""):
    cfg = load_email_config()
    sender = (sender_email or cfg.get('sender_email') or '').strip()
    if not sender or '@' not in sender:
        raise ValueError("Sender Gmail address is required. Please set your Gmail address in Municipal Reporting settings.")

    recipient = (recipient_email or cfg.get('default_recipient') or DEFAULT_RECIPIENT).strip()
    if not recipient or '@' not in recipient:
        raise ValueError("Municipal Corporation recipient email is required.")

    password = (cfg.get('app_password') or DEFAULT_APP_PASSWORD).replace(" ", "").strip()

    # Fetch report from database
    with con() as c:
        row = c.execute('SELECT * FROM potholes WHERE id=?', (report_id,)).fetchone()
        if not row:
            raise ValueError(f"Pothole report #{report_id} not found in database.")
        report = dict(row)

    lat = report.get('latitude')
    lon = report.get('longitude')
    conf = round(float(report.get('confidence', 0)) * 100)
    created_at = report.get('created_at', now_iso())
    reported_by = report.get('reported_by', 'Concerned Citizen')
    image_name = report.get('image_name')

    gmaps_link = f"https://www.google.com/maps?q={lat},{lon}" if (lat and lon) else "GPS coordinates not available"
    coords_text = f"{lat:.6f}, {lon:.6f}" if (lat and lon) else "Not recorded (approximate location)"

    # Construct email message
    msg = MIMEMultipart('related')
    msg['Subject'] = f"🚨 URGENT: Road Hazard / Pothole Report - GPS: {coords_text}"
    msg['From'] = f"PotholeAI Citizen Safety <{sender}>"
    msg['To'] = recipient
    msg['Reply-To'] = sender

    # Professional HTML Body
    html_content = f"""<!DOCTYPE html>
<html>
<head>
  <meta charset="utf-8">
  <style>
    body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; background-color: #f8fafc; margin: 0; padding: 20px; color: #1e293b; }}
    .container {{ max-width: 600px; margin: 0 auto; background: #ffffff; border-radius: 12px; border: 1px solid #e2e8f0; overflow: hidden; box-shadow: 0 4px 14px rgba(0,0,0,0.06); }}
    .header {{ background: #dc2626; color: #ffffff; padding: 22px 24px; text-align: center; }}
    .header h1 {{ margin: 0; font-size: 19px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.5px; }}
    .header p {{ margin: 6px 0 0; font-size: 13px; opacity: 0.92; }}
    .content {{ padding: 24px; }}
    .badge {{ display: inline-block; background: #fee2e2; color: #b91c1c; font-weight: 700; font-size: 12px; padding: 4px 10px; border-radius: 12px; margin-bottom: 12px; }}
    .meta-box {{ background: #f8fafc; border: 1px solid #e2e8f0; border-left: 4px solid #dc2626; border-radius: 8px; padding: 14px 18px; margin: 16px 0; }}
    .meta-table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
    .meta-table td {{ padding: 6px 0; }}
    .meta-label {{ font-weight: 600; color: #64748b; width: 40%; }}
    .meta-value {{ font-weight: 700; color: #0f172a; text-align: right; }}
    .btn {{ display: inline-block; background: #1a73e8; color: #ffffff !important; text-decoration: none; padding: 12px 22px; border-radius: 8px; font-weight: 600; font-size: 13px; margin: 14px 0; text-align: center; }}
    .img-box {{ margin: 18px 0; border-radius: 8px; overflow: hidden; border: 1px solid #cbd5e1; text-align: center; background: #000; }}
    .img-box img {{ width: 100%; max-height: 380px; object-fit: contain; display: block; }}
    .footer {{ background: #f1f5f9; border-top: 1px solid #e2e8f0; padding: 16px 24px; font-size: 12px; color: #64748b; text-align: center; line-height: 1.5; }}
  </style>
</head>
<body>
  <div class="container">
    <div class="header">
      <h1>⚠️ Official Road Pothole Complaint</h1>
      <p>Municipal Road Maintenance & Public Safety Cell</p>
    </div>
    <div class="content">
      <div class="badge">CIVIC SAFETY ALERT</div>
      <p>Dear Municipal Authorities,</p>
      <p style="font-size: 13px; line-height: 1.5; color: #334155;">
        A severe road defect/pothole has been identified on the public road network. This presents an active hazard to two-wheelers, pedestrians, and commuters. Immediate road surface repair is urgently requested.
      </p>

      <div class="meta-box">
        <table class="meta-table">
          <tr>
            <td class="meta-label">Incident Reference:</td>
            <td class="meta-value">Pothole #{report['id']}</td>
          </tr>
          <tr>
            <td class="meta-label">AI Hazard Level:</td>
            <td class="meta-value" style="color:#dc2626;">{conf}% Severity</td>
          </tr>
          <tr>
            <td class="meta-label">GPS Coordinates:</td>
            <td class="meta-value">{coords_text}</td>
          </tr>
          <tr>
            <td class="meta-label">Date & Time:</td>
            <td class="meta-value">{created_at}</td>
          </tr>
          <tr>
            <td class="meta-label">Reported By:</td>
            <td class="meta-value">{reported_by}</td>
          </tr>
          {f'<tr><td class="meta-label">Citizen Notes:</td><td class="meta-value">{notes}</td></tr>' if notes else ''}
        </table>
      </div>

      <div style="text-align: center;">
        <a href="{gmaps_link}" class="btn" target="_blank">📍 Open Location in Google Maps</a>
      </div>

      <p style="font-weight: 600; font-size: 13px; margin: 18px 0 6px;">Photographic Evidence Captured at Scene:</p>
      <div class="img-box">
        <img src="cid:pothole_evidence" alt="Pothole Photographic Evidence">
      </div>

      <p style="font-size: 13px; line-height: 1.5; color: #475569;">
        Please inspect the location and deploy the road maintenance crew to execute asphalt patchwork at the earliest.
      </p>
    </div>
    <div class="footer">
      Dispatched via <strong>PotholeAI Civic Reporting System</strong> on behalf of citizen <strong>{sender}</strong>.<br>
      This email was authorized directly by the user.
    </div>
  </div>
</body>
</html>"""

    msg_alt = MIMEMultipart('alternative')
    msg.attach(msg_alt)

    plain_text = f"""OFFICIAL ROAD COMPLAINT: Pothole #{report['id']}
To: Road Maintenance Department / Municipal Corporation

Hazard Confidence: {conf}%
GPS Location: {coords_text}
Google Maps Link: {gmaps_link}
Reported by: {reported_by} ({sender})
Date: {created_at}
Citizen Notes: {notes or 'N/A'}

Please inspect and repair this pothole immediately.
"""
    msg_alt.attach(MIMEText(plain_text, 'plain', 'utf-8'))
    msg_alt.attach(MIMEText(html_content, 'html', 'utf-8'))

    # Attach evidence image
    if image_name:
        img_path = UPLOAD_DIR / image_name
        if img_path.exists():
            with open(img_path, 'rb') as f:
                img_data = f.read()
                mime_img = MIMEImage(img_data)
                mime_img.add_header('Content-ID', '<pothole_evidence>')
                mime_img.add_header('Content-Disposition', 'inline', filename=image_name)
                msg.attach(mime_img)

    # Send through Gmail SMTP
    ctx = ssl.create_default_context()
    with smtplib.SMTP(cfg.get('smtp_server', 'smtp.gmail.com'), cfg.get('smtp_port', 587), timeout=25) as server:
        server.ehlo('localhost')
        server.starttls(context=ctx)
        server.ehlo('localhost')
        server.login(sender, password)
        server.send_message(msg)

    # Update database record
    now = now_iso()
    with con() as c:
        c.execute('UPDATE potholes SET complaint_sent_at=?, complaint_to=? WHERE id=?', (now, recipient, report_id))
        c.commit()

    # Save sender email in config
    if sender != cfg.get('sender_email'):
        cfg['sender_email'] = sender
        save_email_config(cfg)

    return {
        "success": True,
        "report_id": report_id,
        "sent_to": recipient,
        "sent_at": now,
        "message": f"Official complaint email successfully sent to {recipient}!"
    }
