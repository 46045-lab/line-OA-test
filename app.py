import datetime
import threading
import time
import requests
from flask import Flask, request, abort

app = Flask(__name__)

# 1. PASTE YOUR LONG-LIVED CHANNEL ACCESS TOKEN HERE
import os
CHANNEL_ACCESS_TOKEN = os.environ.get("CHANNEL_ACCESS_TOKEN", "")

# 2. PASTE YOUR GITHUB WEBSITE LINKS HERE
GITHUB_FORECAST_URL = "https://46045-lab.github.io/forecast/"
GITHUB_INFO_URL = "https://46045-lab.github.io/informative/"

# Default location (Bangkok - Ram Inthra / Khan Na Yao corridor)
DEFAULT_LAT = 13.8476
DEFAULT_LON = 100.6713
DEFAULT_AREA = "กรุงเทพมหานคร (โซนรามอินทรา)"

user_profiles = {}
user_wizard = {}
sent_hourly_log = set()


def get_bangkok_now():
    bkk_tz = datetime.timezone(datetime.timedelta(hours=7))
    return datetime.datetime.now(bkk_tz)


def get_default_profile():
    return {
        "age": "วัยทำงาน (25-59)",
        "condition": "ไม่มีโรคประจำตัว",
        "job": "เรียน/ทำงานในอาคาร",
        "lat": DEFAULT_LAT,
        "lon": DEFAULT_LON,
        "area_name": DEFAULT_AREA,
        "notify_level": "orange"  # Options: "yellow" (51+), "orange" (101+), "red" (201+), "off"
    }


def pm25_to_thai_aqi(pm):
    """Converts PM2.5 (µg/m³) to official Thailand PCD AQI (100 AQI = 37.5 µg/m³, 200 AQI = 75.0 µg/m³)."""
    pm = max(0.0, float(pm))
    if pm <= 15.0:
        return round((25.0 / 15.0) * pm)
    elif pm <= 25.0:
        return round(26.0 + ((50.0 - 26.0) / (25.0 - 15.1)) * (pm - 15.1))
    elif pm <= 37.5:
        return round(51.0 + ((100.0 - 51.0) / (37.5 - 25.1)) * (pm - 25.1))
    elif pm <= 75.0:
        return round(101.0 + ((200.0 - 101.0) / (75.0 - 37.6)) * (pm - 37.6))
    else:
        return round(201.0 + ((300.0 - 201.0) / (150.0 - 75.1)) * (pm - 75.1))


def get_aqi_band(aqi):
    """Returns Thai PCD color hex and status text for a given AQI value."""
    if aqi <= 25:
        return "#0288D1", "ดีมาก (สีฟ้า)"
    elif aqi <= 50:
        return "#2E7D32", "ดี (สีเขียว)"
    elif aqi <= 100:
        return "#D9A404", "ปานกลาง (สีเหลือง)"
    elif aqi <= 200:
        return "#E65100", "เริ่มมีผลกระทบ (สีส้ม)"
    else:
        return "#B71C1C", "มีผลกระทบต่อสุขภาพ (สีแดง)"


def get_effective_aqi_trigger(profile):
    """Determines the user's AQI notification threshold based on their setting + health risk."""
    level = profile.get("notify_level", "orange")
    if level == "off":
        return None
    base_aqi = {"yellow": 51, "orange": 101, "red": 201}.get(level, 101)

    # If user is high-risk (asthma/heart/kids/elderly/outdoor) and left setting on Orange, tighten to 85 AQI
    is_vulnerable = (
        "ภูมิแพ้" in profile["condition"]
        or "หอบหืด" in profile["condition"]
        or "หัวใจ" in profile["condition"]
        or "เด็ก" in profile["age"]
        or "ผู้สูงอายุ" in profile["age"]
        or "กลางแจ้ง" in profile["job"]
    )
    if level == "orange" and is_vulnerable:
        return 85
    return base_aqi


def fetch_environment_data(lat, lon):
    """Fetches real-time and 48-hour forecasted PM2.5, wind speed, humidity, and rain."""
    aq_url = (
        f"https://air-quality-api.open-meteo.com/v1/air-quality"
        f"?latitude={lat}&longitude={lon}"
        f"&hourly=pm2_5&forecast_days=2&timezone=Asia%2FBangkok"
    )
    wx_url = (
        f"https://api.open-meteo.com/v1/forecast"
        f"?latitude={lat}&longitude={lon}"
        f"&current=wind_speed_10m,relative_humidity_2m,precipitation"
        f"&hourly=wind_speed_10m,relative_humidity_2m,precipitation"
        f"&forecast_days=2&timezone=Asia%2FBangkok"
    )
    now = get_bangkok_now()
    idx = now.hour

    try:
        aq_res = requests.get(aq_url, timeout=6).json()
        wx_res = requests.get(wx_url, timeout=6).json()

        pm_hourly = aq_res.get("hourly", {}).get("pm2_5", [])
        wind_hourly = wx_res.get("hourly", {}).get("wind_speed_10m", [])
        hum_hourly = wx_res.get("hourly", {}).get("relative_humidity_2m", [])
        rain_hourly = wx_res.get("hourly", {}).get("precipitation", [])
        current_wx = wx_res.get("current", {})

        pm_clean = [round(float(v), 1) if v is not None else 42.0 for v in pm_hourly[:48]]
        aqi_clean = [pm25_to_thai_aqi(v) for v in pm_clean]
        wind_clean = [round(float(v), 1) if v is not None else 8.0 for v in wind_hourly[:48]]
        hum_clean = [int(round(float(v))) if v is not None else 65 for v in hum_hourly[:48]]
        rain_clean = [round(float(v), 1) if v is not None else 0.0 for v in rain_hourly[:48]]

        return {
            "now_idx": idx,
            "pm_now": pm_clean[idx],
            "aqi_now": aqi_clean[idx],
            "wind_now": round(float(current_wx.get("wind_speed_10m", wind_clean[idx])), 1),
            "hum_now": int(round(float(current_wx.get("relative_humidity_2m", hum_clean[idx])))),
            "rain_now": round(float(current_wx.get("precipitation", rain_clean[idx])), 1),
            "pm_hourly": pm_clean,
            "aqi_hourly": aqi_clean
        }
    except Exception:
        return {
            "now_idx": idx,
            "pm_now": 45.0,
            "aqi_now": pm25_to_thai_aqi(45.0),
            "wind_now": 6.5,
            "hum_now": 68,
            "rain_now": 0.0,
            "pm_hourly": [45.0] * 48,
            "aqi_hourly": [pm25_to_thai_aqi(45.0)] * 48
        }


def build_prep_bullets(aqi, env, profile):
    """Generates exactly 3 short, scannable preparation bullets tailored to user's profile and weather."""
    is_outdoor = "กลางแจ้ง" in profile["job"] or "เดินทางบ่อย" in profile["job"]
    is_sensitive = (
        "ภูมิแพ้" in profile["condition"]
        or "หอบหืด" in profile["condition"]
        or "หัวใจ" in profile["condition"]
        or "เด็ก" in profile["age"]
        or "ผู้สูงอายุ" in profile["age"]
    )

    # Bullet 1: Mask & Gear
    if aqi > 200:
        b1 = "ใส่หน้ากาก N95 แนบสนิทตลอดเวลาที่อยู่นอกอาคาร"
    elif aqi > 100 or (aqi > 50 and (is_sensitive or is_outdoor)):
        b1 = "ใส่หน้ากาก N95 หรือ KF94 ทุกครั้งที่เดินทางหรืออยู่ริมถนน"
    else:
        b1 = "ไม่ต้องใส่แมสก์กันฝุ่น พก KF94 สำรองไว้เฉพาะช่วงรถติด"

    # Bullet 2: Window & Indoor Timing (scans next 6 hours)
    idx = env["now_idx"]
    next_6 = list(range(idx, min(idx + 6, len(env["aqi_hourly"]))))
    bad_hours = [h % 24 for h in next_6 if env["aqi_hourly"][h] > 100]
    if bad_hours:
        b2 = f"ปิดหน้าต่างให้สนิทช่วง {bad_hours[0]:02d}:00-{(bad_hours[-1] + 1) % 24:02d}:00 น. เพราะฝุ่นสะสมสูง"
    elif env["wind_now"] < 8.0:
        b2 = f"ลมอ่อน ({env['wind_now']} กม./ชม.) ควรปิดหน้าต่างฝั่งติดถนนใหญ่"
    else:
        b2 = "ลมถ่ายเทดี สามารถเปิดหน้าต่างระบายอากาศได้ตามปกติ"

    # Bullet 3: Activity & Recovery
    if aqi > 200:
        b3 = "งดออกกำลังกายกลางแจ้งทุกชนิด และล้างจมูกด้วยน้ำเกลือหลังเข้าบ้าน"
    elif aqi > 100:
        if is_outdoor:
            b3 = "พักในอาคารปิดทุก 1-2 ชม. ดื่มน้ำบ่อยๆ และล้างหน้าหลังเลิกงาน"
        elif is_sensitive:
            b3 = "งดออกกำลังกายกลางแจ้ง และพกยาประจำตัวติดกระเป๋าไว้เสมอ"
        else:
            b3 = "เปลี่ยนมาออกกำลังกายในร่มแทน และล้างหน้าทันทีเมื่อถึงที่หมาย"
    else:
        b3 = "ทำกิจกรรมและออกกำลังกายกลางแจ้งได้ตามปกติ"

    return [b1, b2, b3]


def build_clean_aqi_card(env, profile, override_aqi=None, override_pm=None, alert_header=None):
    """Clean, readable AQI-first Flex Card with 3 preparation bullets and zero clutter buttons."""
    aqi = override_aqi if override_aqi is not None else env["aqi_now"]
    pm = override_pm if override_pm is not None else env["pm_now"]
    color, status_text = get_aqi_band(aqi)
    bullets = build_prep_bullets(aqi, env, profile)

    top_label = alert_header if alert_header else f"คุณภาพอากาศปัจจุบัน | {profile['area_name']}"
    rain_text = f"ฝน {env['rain_now']} มม." if env["rain_now"] > 0 else "ไม่มีฝน"
    sub_metrics = f"PM2.5: {pm} µg/m³ | ลม {env['wind_now']} กม./ชม. | ความชื้น {env['hum_now']}% ({rain_text})"

    bullet_boxes = []
    for item in bullets:
        bullet_boxes.append({
            "type": "box",
            "layout": "horizontal",
            "spacing": "sm",
            "contents": [
                {"type": "text", "text": "•", "size": "sm", "weight": "bold", "color": color, "flex": 0},
                {"type": "text", "text": item, "size": "sm", "color": "#111827", "wrap": True, "flex": 1}
            ]
        })

    return {
        "type": "flex",
        "altText": f"Thai AQI {aqi} ({status_text})",
        "contents": {
            "type": "bubble",
            "size": "mega",
            "header": {
                "type": "box",
                "layout": "vertical",
                "backgroundColor": color,
                "paddingAll": "16px",
                "contents": [
                    {"type": "text", "text": top_label, "color": "#FFFFFF", "size": "xs", "weight": "bold", "wrap": True},
                    {"type": "text", "text": f"AQI {aqi}", "color": "#FFFFFF", "size": "3xl", "weight": "bold", "margin": "xs"},
                    {"type": "text", "text": status_text, "color": "#FFFFFF", "size": "sm", "weight": "bold", "margin": "xs"}
                ]
            },
            "body": {
                "type": "box",
                "layout": "vertical",
                "spacing": "md",
                "contents": [
                    {
                        "type": "text",
                        "text": sub_metrics,
                        "size": "xs",
                        "color": "#4B5563",
                        "wrap": True
                    },
                    {"type": "separator"},
                    {
                        "type": "text",
                        "text": "วิธีเตรียมตัวตอนนี้",
                        "size": "xs",
                        "weight": "bold",
                        "color": "#6B7280"
                    },
                    {
                        "type": "box",
                        "layout": "vertical",
                        "spacing": "sm",
                        "contents": bullet_boxes
                    },
                    {"type": "separator"},
                    {
                        "type": "text",
                        "text": f"กลุ่มของคุณ: {profile['age']} | {profile['condition']} | {profile['job']}",
                        "size": "xxs",
                        "color": "#6B7280",
                        "wrap": True
                    }
                ]
            }
        }
    }


def make_pill_tile(icon_text, icon_bg, icon_color, title_th, subtitle_en, action_obj):
    """Builds a rounded white pill tile with a left icon badge and bilingual two-line text."""
    return {
        "type": "box",
        "layout": "horizontal",
        "backgroundColor": "#FFFFFF",
        "cornerRadius": "14px",
        "borderWidth": "1px",
        "borderColor": "#E2E8F0",
        "paddingAll": "10px",
        "spacing": "sm",
        "alignItems": "center",
        "flex": 1,
        "action": action_obj,
        "contents": [
            {
                "type": "box",
                "layout": "vertical",
                "width": "34px",
                "height": "34px",
                "cornerRadius": "10px",
                "backgroundColor": icon_bg,
                "justifyContent": "center",
                "alignItems": "center",
                "flex": 0,
                "contents": [
                    {
                        "type": "text",
                        "text": icon_text,
                        "size": "sm",
                        "weight": "bold",
                        "color": icon_color,
                        "align": "center"
                    }
                ]
            },
            {
                "type": "box",
                "layout": "vertical",
                "flex": 1,
                "spacing": "none",
                "contents": [
                    {
                        "type": "text",
                        "text": title_th,
                        "size": "xs",
                        "weight": "bold",
                        "color": "#0F172A",
                        "wrap": True
                    },
                    {
                        "type": "text",
                        "text": subtitle_en,
                        "size": "xxs",
                        "color": "#64748B",
                        "wrap": True
                    }
                ]
            }
        ]
    }


def build_settings_menu_card(profile):
    """Pill-grid Rich Message menu triggered by the 2nd Rich Menu button."""
    level_short = {
        "yellow": "เหลือง 51+",
        "orange": "ส้ม 101+",
        "red": "แดง 201+",
        "off": "ปิดเตือน"
    }
    active_alert = level_short.get(profile.get("notify_level", "orange"), "ส้ม 101+")

    health_tile = make_pill_tile(
        "+", "#E0F2FE", "#0284C7",
        "ข้อมูลสุขภาพ", "Health & Job",
        {"type": "message", "label": "แก้ไขข้อมูลสุขภาพ", "text": "เริ่มตั้งค่าสุขภาพ"}
    )
    gps_tile = make_pill_tile(
        "◎", "#DCFCE7", "#16A34A",
        "ตำแหน่ง GPS", "Location Pin",
        {"type": "message", "label": "อัปเดตตำแหน่ง GPS", "text": "เริ่มอัปเดตพิกัด"}
    )
    notify_tile = make_pill_tile(
        "!", "#FEF3C7", "#D97706",
        "ระดับแจ้งเตือน", f"Alert: {active_alert}",
        {"type": "message", "label": "ตั้งค่าการแจ้งเตือน", "text": "เมนูตั้งค่าแจ้งเตือน"}
    )

    return {
        "type": "flex",
        "altText": "ตั้งค่าข้อมูลส่วนตัว พิกัด และการแจ้งเตือน",
        "contents": {
            "type": "bubble",
            "size": "mega",
            "body": {
                "type": "box",
                "layout": "vertical",
                "backgroundColor": "#F1F5F9",
                "paddingAll": "16px",
                "spacing": "md",
                "contents": [
                    {
                        "type": "box",
                        "layout": "vertical",
                        "alignItems": "center",
                        "spacing": "xs",
                        "contents": [
                            {"type": "text", "text": "ตั้งค่าและข้อมูลส่วนตัว", "size": "md", "weight": "bold", "color": "#0F172A"},
                            {"type": "text", "text": "Profile & Alert Settings", "size": "xs", "color": "#64748B"}
                        ]
                    },
                    {
                        "type": "box",
                        "layout": "vertical",
                        "backgroundColor": "#E2E8F0",
                        "cornerRadius": "8px",
                        "paddingAll": "8px",
                        "contents": [
                            {
                                "type": "text",
                                "text": f"{profile['age']} • {profile['condition']} • {profile['area_name']}",
                                "size": "xxs",
                                "color": "#334155",
                                "align": "center",
                                "wrap": True
                            }
                        ]
                    },
                    {
                        "type": "box",
                        "layout": "horizontal",
                        "spacing": "sm",
                        "contents": [health_tile, gps_tile]
                    },
                    {
                        "type": "box",
                        "layout": "horizontal",
                        "justifyContent": "center",
                        "contents": [
                            {
                                "type": "box",
                                "layout": "vertical",
                                "width": "68%",
                                "contents": [notify_tile]
                            }
                        ]
                    }
                ]
            }
        }
    }


def build_notify_level_card(profile):
    """Pill-grid Rich Message menu to pick Yellow+, Orange+, Red+, or Off."""
    t_yellow = make_pill_tile(
        "51", "#FEF9C3", "#CA8A04",
        "เหลืองขึ้นไป", "Moderate (51+)",
        {"type": "message", "label": "เหลืองขึ้นไป (51+)", "text": "ตั้งเตือน: เหลือง"}
    )
    t_orange = make_pill_tile(
        "101", "#FFEDD5", "#EA580C",
        "ส้มขึ้นไป", "Unhealthy (101+)",
        {"type": "message", "label": "ส้มขึ้นไป (101+)", "text": "ตั้งเตือน: ส้ม"}
    )
    t_red = make_pill_tile(
        "201", "#FEE2E2", "#DC2626",
        "แดงเท่านั้น", "Severe (201+)",
        {"type": "message", "label": "แดงเท่านั้น (201+)", "text": "ตั้งเตือน: แดง"}
    )
    t_off = make_pill_tile(
        "×", "#E2E8F0", "#475569",
        "ปิดแจ้งเตือน", "Silent Mode",
        {"type": "message", "label": "ปิดการแจ้งเตือน", "text": "ตั้งเตือน: ปิด"}
    )

    return {
        "type": "flex",
        "altText": "เลือกระดับความรุนแรงที่จะให้แจ้งเตือนอัตโนมัติ",
        "contents": {
            "type": "bubble",
            "size": "mega",
            "body": {
                "type": "box",
                "layout": "vertical",
                "backgroundColor": "#F1F5F9",
                "paddingAll": "16px",
                "spacing": "md",
                "contents": [
                    {
                        "type": "box",
                        "layout": "vertical",
                        "alignItems": "center",
                        "spacing": "xs",
                        "contents": [
                            {"type": "text", "text": "ระดับการแจ้งเตือนอัตโนมัติ", "size": "md", "weight": "bold", "color": "#0F172A"},
                            {"type": "text", "text": "Hourly AQI Alert Threshold", "size": "xs", "color": "#64748B"}
                        ]
                    },
                    {
                        "type": "box",
                        "layout": "horizontal",
                        "spacing": "sm",
                        "contents": [t_yellow, t_orange]
                    },
                    {
                        "type": "box",
                        "layout": "horizontal",
                        "spacing": "sm",
                        "contents": [t_red, t_off]
                    }
                ]
            }
        }
    }


def build_more_info_menu_card():
    """Pill-grid Rich Message menu triggered by the 3rd Rich Menu button."""
    t_forecast = make_pill_tile(
        "↗", "#DBEAFE", "#2563EB",
        "กราฟพยากรณ์", "Web Forecast",
        {"type": "uri", "label": "ดูพยากรณ์ฝุ่นบนเว็บ", "uri": GITHUB_FORECAST_URL}
    )
    t_health = make_pill_tile(
        "♥", "#FCE7F3", "#DB2777",
        "การดูแลสุขภาพ", "Health Care",
        {"type": "message", "label": "การดูแลสุขภาพ", "text": "อ่านหัวข้อ: การดูแลสุขภาพ"}
    )
    t_protect = make_pill_tile(
        "◈", "#CCFBF1", "#0D9488",
        "วิธีป้องกันฝุ่น", "Self Protection",
        {"type": "message", "label": "วิธีป้องกันฝุ่น", "text": "อ่านหัวข้อ: วิธีป้องกันฝุ่น"}
    )
    t_info = make_pill_tile(
        "i", "#EDE9FE", "#7C3AED",
        "ความรู้ PM2.5", "PM2.5 Guide",
        {"type": "uri", "label": "ความรู้เรื่อง PM2.5", "uri": GITHUB_INFO_URL}
    )

    return {
        "type": "flex",
        "altText": "ข้อมูลเพิ่มเติมและแหล่งความรู้ PM2.5",
        "contents": {
            "type": "bubble",
            "size": "mega",
            "body": {
                "type": "box",
                "layout": "vertical",
                "backgroundColor": "#F1F5F9",
                "paddingAll": "16px",
                "spacing": "md",
                "contents": [
                    {
                        "type": "box",
                        "layout": "vertical",
                        "alignItems": "center",
                        "spacing": "xs",
                        "contents": [
                            {"type": "text", "text": "ข้อมูลเพิ่มเติม", "size": "md", "weight": "bold", "color": "#0F172A"},
                            {"type": "text", "text": "PM2.5 Knowledge & Forecast", "size": "xs", "color": "#64748B"}
                        ]
                    },
                    {
                        "type": "box",
                        "layout": "horizontal",
                        "spacing": "sm",
                        "contents": [t_forecast, t_health]
                    },
                    {
                        "type": "box",
                        "layout": "horizontal",
                        "spacing": "sm",
                        "contents": [t_protect, t_info]
                    }
                ]
            }
        }
    }

def build_guide_card(title, bullets):
    """Short 3-bullet educational card for Healthcare and General Self-Care."""
    rows = []
    for b in bullets:
        rows.append({
            "type": "box",
            "layout": "horizontal",
            "spacing": "sm",
            "contents": [
                {"type": "text", "text": "•", "size": "sm", "weight": "bold", "color": "#2563EB", "flex": 0},
                {"type": "text", "text": b, "size": "sm", "color": "#111827", "wrap": True, "flex": 1}
            ]
        })
    return {
        "type": "flex",
        "altText": title,
        "contents": {
            "type": "bubble",
            "size": "mega",
            "header": {
                "type": "box",
                "layout": "vertical",
                "backgroundColor": "#2563EB",
                "paddingAll": "14px",
                "contents": [
                    {"type": "text", "text": title, "color": "#FFFFFF", "size": "md", "weight": "bold"}
                ]
            },
            "body": {
                "type": "box",
                "layout": "vertical",
                "spacing": "sm",
                "contents": rows
            }
        }
    }


def make_quick_reply_msg(question_text, options, include_location_btn=False):
    items = []
    if include_location_btn:
        items.append({"type": "action", "action": {"type": "location", "label": "ส่งตำแหน่ง GPS"}})
    for opt in options:
        items.append({"type": "action", "action": {"type": "message", "label": opt[:20], "text": opt}})
    return {"type": "text", "text": question_text, "quickReply": {"items": items}}


def send_line_message(endpoint, payload):
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {CHANNEL_ACCESS_TOKEN}"
    }
    res = requests.post(f"https://api.line.me/v2/bot/message/{endpoint}", headers=headers, json=payload, timeout=6)
    print("LINE API Response:", res.status_code, res.text)


def run_hourly_forecast_check(simulate=False, target_uid=None):
    """Checks next hour's AQI forecast at user's GPS; sends push ONLY if it exceeds user's threshold."""
    now = get_bangkok_now()
    users_to_check = (
        {target_uid: user_profiles[target_uid]}
        if (simulate and target_uid and target_uid in user_profiles)
        else dict(user_profiles)
    )

    for uid, profile in users_to_check.items():
        trigger_aqi = get_effective_aqi_trigger(profile)
        if trigger_aqi is None and not simulate:
            continue

        env = fetch_environment_data(profile["lat"], profile["lon"])
        next_idx = min(env["now_idx"] + 1, len(env["aqi_hourly"]) - 1)
        next_hour = next_idx % 24
        next_aqi = env["aqi_hourly"][next_idx]
        next_pm = env["pm_hourly"][next_idx]

        # If simulating on stage and actual next-hour air is clean, project a spike above their chosen band
        if simulate:
            effective_limit = trigger_aqi if trigger_aqi is not None else 101
            if next_aqi < effective_limit:
                next_aqi = effective_limit + 24
                next_pm = 52.0 if next_aqi <= 200 else 86.5

        if trigger_aqi is not None and next_aqi >= trigger_aqi:
            dedup_key = f"{uid}_{now.strftime('%Y-%m-%d_%H')}"
            if simulate or dedup_key not in sent_hourly_log:
                if not simulate:
                    sent_hourly_log.add(dedup_key)
                banner = f"แจ้งเตือนรายชั่วโมง: เวลา {next_hour:02d}:00 น. ค่าฝุ่นบริเวณคุณจะถึง AQI {next_aqi}"
                card = build_clean_aqi_card(
                    env, profile, override_aqi=next_aqi, override_pm=next_pm, alert_header=banner
                )
                send_line_message("push", {"to": uid, "messages": [card]})


def hourly_scheduler_loop():
    """Runs continuously while VS Code is open; checks forecasts at the top of every hour (minute == 0)."""
    last_checked_hour = None
    while True:
        now = get_bangkok_now()
        current_hour_tag = now.strftime("%Y-%m-%d_%H")
        if now.minute == 0 and current_hour_tag != last_checked_hour:
            last_checked_hour = current_hour_tag
            if user_profiles:
                run_hourly_forecast_check(simulate=False)
        time.sleep(20)


@app.route("/webhook", methods=["POST"])
def webhook():
    body = request.get_json(silent=True)
    if not body:
        abort(400)

    for event in body.get("events", []):
        user_id = event.get("source", {}).get("userId")
        reply_token = event.get("replyToken")
        event_type = event.get("type")

        if user_id and user_id not in user_profiles:
            user_profiles[user_id] = get_default_profile()

        if event_type == "follow":
            send_line_message("reply", {
                "replyToken": reply_token,
                "messages": [
                    {
                        "type": "text",
                        "text": "สวัสดีครับ ระบบจะไม่ส่งข้อความรบกวนพร่ำเพรื่อ แต่จะคอยพยากรณ์ค่า AQI ตามพิกัดและสุขภาพของคุณทุกชั่วโมง และแจ้งเตือนเฉพาะช่วงที่ฝุ่นเริ่มกระทบคุณครับ"
                    },
                    build_settings_menu_card(user_profiles[user_id])
                ]
            })

        elif event_type == "message" and event["message"]["type"] == "location":
            msg = event["message"]
            lat = float(msg["latitude"])
            lon = float(msg["longitude"])
            raw_name = msg.get("title") or msg.get("address") or "ตำแหน่ง GPS ปัจจุบัน"
            area_name = raw_name[:28]

            user_profiles[user_id]["lat"] = lat
            user_profiles[user_id]["lon"] = lon
            user_profiles[user_id]["area_name"] = area_name

            send_line_message("reply", {
                "replyToken": reply_token,
                "messages": [
                    {"type": "text", "text": f"บันทึกพิกัด '{area_name}' เรียบร้อยครับ ระบบจะใช้จุดนี้พยากรณ์รายชั่วโมงให้คุณ"},
                    build_settings_menu_card(user_profiles[user_id])
                ]
            })

        elif event_type == "message" and event["message"]["type"] == "text":
            text = event["message"]["text"].strip()

            # 1. Rich Menu Button 1: Check Advice Card (Only sent when asked)
            if text == "เช็กคำแนะนำวันนี้" or "เช็กฝุ่น" in text:
                user_wizard.pop(user_id, None)
                env = fetch_environment_data(user_profiles[user_id]["lat"], user_profiles[user_id]["lon"])
                card = build_clean_aqi_card(env, user_profiles[user_id])
                send_line_message("reply", {"replyToken": reply_token, "messages": [card]})
                continue

            # 2. Rich Menu Button 2: Open Settings Rich Message
            if text == "ตั้งค่าและข้อมูลส่วนตัว" or text == "เลือกกลุ่มสุขภาพ":
                user_wizard.pop(user_id, None)
                send_line_message("reply", {
                    "replyToken": reply_token,
                    "messages": [build_settings_menu_card(user_profiles[user_id])]
                })
                continue

            # 3. Rich Menu Button 3: Open More Information Rich Message
            if text == "ข้อมูลเพิ่มเติม":
                user_wizard.pop(user_id, None)
                send_line_message("reply", {
                    "replyToken": reply_token,
                    "messages": [build_more_info_menu_card()]
                })
                continue

            # Sub-menu: Healthcare Guide (3 bullets)
            if text == "อ่านหัวข้อ: การดูแลสุขภาพ":
                card = build_guide_card("การดูแลสุขภาพและสังเกตอาการ", [
                    "หากแสบตา คัดจมูก หรือระคายคอ ให้รีบเข้าอาคารปิดและล้างจมูกด้วยน้ำเกลือทันที",
                    "ผู้ป่วยหอบหืดและโรคหัวใจควรพกยาประจำตัวติดกระเป๋า และงดออกแรงกลางแจ้งเมื่อ AQI เกิน 100",
                    "หากมีอาการแน่นหน้าอก หายใจมีเสียงหวีด หรือเหนื่อยหอบผิดปกติ ควรรีบพบแพทย์"
                ])
                send_line_message("reply", {"replyToken": reply_token, "messages": [card]})
                continue

            # Sub-menu: General PM2.5 Protection (3 bullets)
            if text == "อ่านหัวข้อ: วิธีป้องกันฝุ่น":
                card = build_guide_card("วิธีป้องกันฝุ่น PM2.5 ในชีวิตประจำวัน", [
                    "เลือกใส่หน้ากากมาตรฐาน N95 หรือ KF94 ที่แนบกระชับใบหน้า หน้ากากผ้าและหน้ากากอนามัยทั่วไปกันฝุ่น PM2.5 ไม่ได้",
                    "เก็บหน้ากาก N95 ในซองซิปแห้งหลังใช้งาน สามารถใช้ซ้ำได้ 3-4 วันหากไม่เปียกชื้นหรือเสียทรง",
                    "ปิดประตูหน้าต่างช่วงเวลาที่ค่าฝุ่นพุ่งสูง และทำความสะอาดพื้นผิวด้วยผ้าชุบน้ำหมาดแทนการกวาด"
                ])
                send_line_message("reply", {"replyToken": reply_token, "messages": [card]})
                continue

            # Sub-menu: Start Location Update
            if text == "เริ่มอัปเดตพิกัด":
                user_wizard.pop(user_id, None)
                send_line_message("reply", {
                    "replyToken": reply_token,
                    "messages": [
                        make_quick_reply_msg(
                            "กด 'ส่งตำแหน่ง GPS' ด้านล่างเพื่ออัปเดตจุดพยากรณ์ฝุ่นของคุณครับ",
                            ["ใช้พิกัดกรุงเทพฯ"],
                            include_location_btn=True
                        )
                    ]
                })
                continue

            if text == "ใช้พิกัดกรุงเทพฯ":
                user_profiles[user_id]["lat"] = DEFAULT_LAT
                user_profiles[user_id]["lon"] = DEFAULT_LON
                user_profiles[user_id]["area_name"] = DEFAULT_AREA
                send_line_message("reply", {
                    "replyToken": reply_token,
                    "messages": [
                        {"type": "text", "text": "อัปเดตพิกัดเป็นกรุงเทพมหานคร (โซนรามอินทรา) เรียบร้อยครับ"},
                        build_settings_menu_card(user_profiles[user_id])
                    ]
                })
                continue

            # Sub-menu: Open Notification Threshold Selector
            if text == "เมนูตั้งค่าแจ้งเตือน":
                user_wizard.pop(user_id, None)
                send_line_message("reply", {
                    "replyToken": reply_token,
                    "messages": [build_notify_level_card(user_profiles[user_id])]
                })
                continue

            if text.startswith("ตั้งเตือน:"):
                if "เหลือง" in text:
                    user_profiles[user_id]["notify_level"] = "yellow"
                    msg_txt = "ตั้งค่าแจ้งเตือนเมื่อระดับสีเหลืองขึ้นไป (AQI 51+) เรียบร้อยครับ"
                elif "ส้ม" in text:
                    user_profiles[user_id]["notify_level"] = "orange"
                    msg_txt = "ตั้งค่าแจ้งเตือนเมื่อระดับสีส้มขึ้นไป (AQI 101+) เรียบร้อยครับ"
                elif "แดง" in text:
                    user_profiles[user_id]["notify_level"] = "red"
                    msg_txt = "ตั้งค่าแจ้งเตือนเฉพาะระดับสีแดง (AQI 201+) เรียบร้อยครับ"
                else:
                    user_profiles[user_id]["notify_level"] = "off"
                    msg_txt = "ปิดการแจ้งเตือนอัตโนมัติเรียบร้อยครับ ระบบจะไม่ส่งข้อความรบกวนจนกว่าคุณจะกดเช็กเอง"

                send_line_message("reply", {
                    "replyToken": reply_token,
                    "messages": [
                        {"type": "text", "text": msg_txt},
                        build_settings_menu_card(user_profiles[user_id])
                    ]
                })
                continue

            # Sub-menu: Start 3-Step Health Profile Wizard
            if text == "เริ่มตั้งค่าสุขภาพ":
                user_wizard[user_id] = {"step": "age"}
                send_line_message("reply", {
                    "replyToken": reply_token,
                    "messages": [
                        make_quick_reply_msg(
                            "ข้อ 1/3: อายุของคุณอยู่ในช่วงไหนครับ",
                            ["เด็ก (ต่ำกว่า 15)", "วัยรุ่น (15-24)", "วัยทำงาน (25-59)", "ผู้สูงอายุ (60+)"]
                        )
                    ]
                })
                continue

            # Process active 3-step health wizard
            if user_id in user_wizard:
                step = user_wizard[user_id].get("step")

                if step == "age" and any(k in text for k in ["เด็ก", "วัยรุ่น", "วัยทำงาน", "ผู้สูงอายุ"]):
                    user_wizard[user_id]["age"] = text
                    user_wizard[user_id]["step"] = "condition"
                    send_line_message("reply", {
                        "replyToken": reply_token,
                        "messages": [
                            make_quick_reply_msg(
                                "ข้อ 2/3: คุณมีโรคประจำตัวกลุ่มไหนไหมครับ",
                                ["ไม่มีโรคประจำตัว", "ภูมิแพ้ / หอบหืด", "โรคหัวใจ / ความดัน", "โรคประจำตัวอื่นๆ"]
                            )
                        ]
                    })
                    continue

                elif step == "condition" and any(k in text for k in ["ไม่มีโรค", "ภูมิแพ้", "หอบหืด", "หัวใจ", "อื่นๆ"]):
                    user_wizard[user_id]["condition"] = text
                    user_wizard[user_id]["step"] = "job"
                    send_line_message("reply", {
                        "replyToken": reply_token,
                        "messages": [
                            make_quick_reply_msg(
                                "ข้อ 3/3: ลักษณะงานหรือกิจกรรมหลักของคุณคือแบบไหนครับ",
                                ["เรียน/ทำงานในอาคาร", "ทำงานกลางแจ้ง", "เดินทางบ่อย", "อยู่บ้าน / ว่างงาน"]
                            )
                        ]
                    })
                    continue

                elif step == "job" and any(k in text for k in ["ในอาคาร", "กลางแจ้ง", "เดินทางบ่อย", "อยู่บ้าน"]):
                    wiz = user_wizard.pop(user_id)
                    user_profiles[user_id]["age"] = wiz["age"]
                    user_profiles[user_id]["condition"] = wiz["condition"]
                    user_profiles[user_id]["job"] = text
                    send_line_message("reply", {
                        "replyToken": reply_token,
                        "messages": [
                            {"type": "text", "text": "อัปเดตข้อมูลสุขภาพและลักษณะงานเรียบร้อยครับ"},
                            build_settings_menu_card(user_profiles[user_id])
                        ]
                    })
                    continue
                else:
                    user_wizard.pop(user_id, None)

            # Demo trigger for live pitch: type "จำลองเตือนรายชั่วโมง" to test the hourly push right away
            if "จำลองเตือนรายชั่วโมง" in text or "ทดสอบแจ้งเตือน" in text:
                run_hourly_forecast_check(simulate=True, target_uid=user_id)

    return "OK", 200


@app.route("/health", methods=["GET"])
def health():
    return "OK", 200


if __name__ == "__main__":
    t = threading.Thread(target=hourly_scheduler_loop, daemon=True)
    t.start()
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
