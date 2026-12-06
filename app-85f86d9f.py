# -*- coding: utf-8 -*-
import os
import time
import threading
import json
import random
import secrets
import string
import re
import io
import base64
import colorsys
import hmac
import hashlib
import html
from datetime import datetime
from functools import lru_cache
from urllib.parse import quote

from flask import Flask, request, render_template_string, make_response, jsonify, redirect
from PIL import Image, ImageDraw, ImageFont, ImageOps

try:
    import requests
except ImportError:
    requests = None

app = Flask(__name__)

# ============================ الإعدادات الأساسية وتأمين الأسرار ============================
WORKSHOP_NAME = "أبو القيس"
WORKSHOP_PHONE = "05466126354"
IBAN_INFO = "TR00 0000 0000 0000 0000 0000 00"
PRO_PRICE = "250 TL / شهرياً"
TIERS = {
    "pro": {"name": "Pro (برو)", "price": "250 TL / شهرياً", "desc": "تقطيع الألواح + الفاتورة + قراءة الصور AI + القوالب الجاهزة"},
    "promax": {"name": "Pro Max (برو ماكس)", "price": "450 TL / شهرياً", "desc": "كل ميزات Pro + اسم الورشة + دفتر الورشة والمخزون + رابط عامل المنشار + واتساب"},
    "ultra": {"name": "Ultra (أولترا)", "price": "750 TL / شهرياً", "desc": "كل ميزات Pro Max + تصدير CNC CSV + قارتيلا 75+75 + PDF + ملصقات Etiket"}
}

ADMIN_UNLOCK_CODE = os.getenv("ADMIN_UNLOCK_CODE", "").strip()
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY", "").strip()
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN", "").strip()
GITHUB_REPO = os.getenv("GITHUB_REPO", "").strip()
ADMIN_CHAT_ID = os.getenv("ADMIN_CHAT_ID", "").strip()

# ============================ إعدادات Gumroad (اشتراك شهري بالبطاقة) ============================
# معرفات المنتجات من صفحة محتوى المنتج في Gumroad (كتلة License key). لا تُكتب أسرار هنا، فقط متغيرات بيئة.
GUMROAD_PRO_PRODUCT_ID = os.getenv("GUMROAD_PRO_PRODUCT_ID", "").strip()
GUMROAD_ULTRA_PRODUCT_ID = os.getenv("GUMROAD_ULTRA_PRODUCT_ID", "").strip()
# سر توقيع الـ Ping من إعدادات حسابك في Gumroad (اختياري لكن موصى به).
GUMROAD_PING_SECRET = os.getenv("GUMROAD_PING_SECRET", "").strip()
# رابط صفحتك/منتجك في Gumroad ليظهر للمستخدمين عند انتهاء التجربة (اختياري).
GUMROAD_STORE_URL = os.getenv("GUMROAD_STORE_URL", "").strip()
# روابط صفحات الاشتراك للأزرار (قابلة للتجاوز عبر متغيرات البيئة).
GUMROAD_PRO_URL = os.getenv("GUMROAD_PRO_URL", "https://asmaeeel.gumroad.com/l/bdagkq").strip()
GUMROAD_ULTRA_URL = os.getenv("GUMROAD_ULTRA_URL", "https://asmaeeel.gumroad.com/l/asvtej").strip()
GUMROAD_PRO_PRICE_LABEL = os.getenv("GUMROAD_PRO_PRICE_LABEL", "9.99$ شهرياً").strip()
GUMROAD_ULTRA_PRICE_LABEL = os.getenv("GUMROAD_ULTRA_PRICE_LABEL", "23.99$ شهرياً").strip()

GUMROAD_PRODUCT_TIERS = {}
if GUMROAD_PRO_PRODUCT_ID:
    GUMROAD_PRODUCT_TIERS[GUMROAD_PRO_PRODUCT_ID] = "pro"
if GUMROAD_ULTRA_PRODUCT_ID:
    GUMROAD_PRODUCT_TIERS[GUMROAD_ULTRA_PRODUCT_ID] = "ultra"
GUMROAD_LICENSE_RE = re.compile(r"^[0-9A-F]{8}(?:-[0-9A-F]{8}){3}$", re.IGNORECASE)
GUMROAD_MONTH_SECONDS = 31 * 86400

_RAW_SECRET = os.getenv("APP_SECRET_KEY", "").strip()
if not _RAW_SECRET:
    # No APP_SECRET_KEY set: use a random key (sessions reset on restart). Set APP_SECRET_KEY on Render.
    _RAW_SECRET = secrets.token_hex(32)
app.secret_key = _RAW_SECRET
SIGNING_KEY = _RAW_SECRET.encode("utf-8")

# Secret sent by Telegram in X-Telegram-Bot-Api-Secret-Token. Set TELEGRAM_WEBHOOK_SECRET (A-Z a-z 0-9 _ -),
# otherwise it is derived from the bot token.
TELEGRAM_WEBHOOK_SECRET = os.getenv("TELEGRAM_WEBHOOK_SECRET", "").strip()
if not TELEGRAM_WEBHOOK_SECRET and TELEGRAM_BOT_TOKEN:
    TELEGRAM_WEBHOOK_SECRET = hmac.new(TELEGRAM_BOT_TOKEN.encode("utf-8"), b"tg-webhook-secret", hashlib.sha256).hexdigest()

def is_admin_code(value) -> bool:
    """Constant-time check of the admin code. Always False when ADMIN_UNLOCK_CODE is not set."""
    if not ADMIN_UNLOCK_CODE or not value:
        return False
    return hmac.compare_digest(str(value).encode("utf-8"), ADMIN_UNLOCK_CODE.encode("utf-8"))

def sign_value(val: str) -> str:
    payload = str(val)
    sig = hmac.new(SIGNING_KEY, payload.encode("utf-8"), hashlib.sha256).hexdigest()[:24]
    return f"{payload}.{sig}"

def verify_signed_value(signed_str: str):
    if not signed_str or "." not in signed_str:
        return None
    payload, sig = signed_str.rsplit(".", 1)
    expected = hmac.new(SIGNING_KEY, payload.encode("utf-8"), hashlib.sha256).hexdigest()[:24]
    if hmac.compare_digest(sig, expected):
        return payload
    return None

# ============================ كتالوج أنواع الخشب والألواح ============================
WOOD_CATALOG = [
    ("MDF 18mm (ألواح مضغوطة قياسية)", "https://images.unsplash.com/photo-1589939705384-5185137a7f0f?w=600&q=80"),
    ("Suntalam / Chipboard (خشب حبيبي ملبس)", "https://images.unsplash.com/photo-1610505466122-b1d9482901ef?w=600&q=80"),
    ("Kontraplak / Plywood (خشب معاكس)", "https://images.unsplash.com/photo-1541123437800-1bb1317badc2?w=600&q=80"),
    ("OSB (ألواح رقائق الخشب الموجهة)", "https://images.unsplash.com/photo-1513694203232-719a280e022f?w=600&q=80"),
    ("Masif / Solid Wood (خشب طبيعي صلب)", "https://images.unsplash.com/photo-1533090161767-e6ffed986c88?w=600&q=80"),
]

# ============================ إدارة الأكواد والاشتراكات والدعوات (GitHub) ============================
_STORE_CACHE = None
TRIAL_SECONDS = 24 * 3600          # 24 ساعة بالثواني
REFERRAL_TARGET = 5              # 5 دعوات صحيحة
REFERRAL_REWARD_SECONDS = 3 * 86400  # 3 أيام مكافأة

def normalize_digits(text):
    trans = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
    return text.translate(trans)

def _normalize_user_record(uid, u):
    if not isinstance(u, dict):
        u = {}
    now_ts = int(time.time())
    u.setdefault("name", f"User {uid}")
    u.setdefault("id", str(uid))
    u.setdefault("ip", "-")
    u.setdefault("loc", "غير معروف")
    u.setdefault("device", "-")
    u.setdefault("first_seen", now_ts)
    u.setdefault("trial_start", now_ts)
    u.setdefault("trial_used", False)
    u.setdefault("pro_until", 0)
    u.setdefault("tier", "pro")
    u.setdefault("ref_code", "")
    u.setdefault("referred_by", "")
    u.setdefault("referrals", [])
    u.setdefault("messages", [])
    u.setdefault("banned", False)
    return u

def load_store(force=False):
    global _STORE_CACHE
    if _STORE_CACHE is not None and not force:
        return _STORE_CACHE
    default_store = {
        "codes": {},
        "tg_users": {},
        "users_meta": {},
        "banned": [],
        "banned_codes": [],
        "web_users": [],
        "offcuts": [],
        "ledger": [],
        "trial_ips": [],
        "ref_index": {},
        "gumroad_licenses": {},
        "gumroad_pings": []
    }
    if not (GITHUB_TOKEN and GITHUB_REPO and requests):
        _STORE_CACHE = default_store
        return _STORE_CACHE
    try:
        url = f"https://api.github.com/repos/{GITHUB_REPO}/contents/codes.json"
        headers = {"Authorization": f"token {GITHUB_TOKEN}", "Accept": "application/vnd.github.v3+json"}
        res = requests.get(url, headers=headers, timeout=15)
        if res.status_code == 200:
            content = base64.b64decode(res.json()["content"]).decode("utf-8")
            data = json.loads(content)
            if isinstance(data, dict):
                data.setdefault("codes", {})
                data.setdefault("tg_users", {})
                data.setdefault("users_meta", {})
                data.setdefault("banned", [])
                data.setdefault("offcuts", [])
                data.setdefault("ledger", [])
                data.setdefault("trial_ips", [])
                data.setdefault("banned_codes", [])
                data.setdefault("web_users", [])
                data.setdefault("ref_index", {})
                data.setdefault("gumroad_licenses", {})
                data.setdefault("gumroad_pings", [])
                for k, v in list(data["tg_users"].items()):
                    data["tg_users"][str(k)] = _normalize_user_record(str(k), v)
                for k, v in list(data["users_meta"].items()):
                    data["users_meta"][str(k)] = _normalize_user_record(str(k), v)
                _STORE_CACHE = data
                return _STORE_CACHE
    except Exception:
        pass
    _STORE_CACHE = default_store
    return _STORE_CACHE

def save_store(store):
    global _STORE_CACHE
    _STORE_CACHE = store
    if not (GITHUB_TOKEN and GITHUB_REPO and requests):
        return False
    try:
        raw = json.dumps(store, ensure_ascii=False, indent=2).encode("utf-8")
        github_upload_file("codes.json", raw, "Update codes.json")
        return True
    except Exception:
        return False

def ensure_ref_code(user_id: str, store=None) -> str:
    uid = str(user_id).strip()
    st = store if store is not None else load_store()
    st.setdefault("ref_index", {})
    rec = st["tg_users"].get(uid) or st["users_meta"].get(uid)
    if not rec:
        rec = _normalize_user_record(uid, {})
    code = (rec.get("ref_code") or "").strip().upper()
    if not code:
        while True:
            cand = "REF" + "".join(random.choices(string.ascii_uppercase + string.digits, k=6))
            if cand not in st["ref_index"]:
                code = cand
                break
    rec["ref_code"] = code
    st["ref_index"][code] = uid
    if uid in st["tg_users"]:
        st["tg_users"][uid] = rec
    else:
        st["users_meta"][uid] = rec
    if store is None:
        save_store(st)
    return code

def register_referral(inviter_code_or_id: str, invited_user_id: str, store=None):
    invited_id = str(invited_user_id).strip()
    raw_ref = (inviter_code_or_id or "").strip()
    if raw_ref.startswith("ref_"):
        raw_ref = raw_ref[4:]
    raw_ref_up = raw_ref.upper()
    if not raw_ref_up or not invited_id:
        return False, "بيانات الدعوة غير مكتملة"

    st = store if store is not None else load_store(force=True)
    st.setdefault("ref_index", {})
    inviter_id = st["ref_index"].get(raw_ref_up)
    if not inviter_id:
        for cand_uid, urec in list(st.get("tg_users", {}).items()) + list(st.get("users_meta", {}).items()):
            if str(urec.get("ref_code", "")).upper() == raw_ref_up or str(cand_uid) == raw_ref:
                inviter_id = str(cand_uid)
                break
    if not inviter_id or inviter_id == invited_id:
        return False, "كود الدعوة غير صالح أو دعوة ذاتية"

    inviter_rec = _normalize_user_record(inviter_id, st["tg_users"].get(inviter_id) or st["users_meta"].get(inviter_id) or {})
    invited_rec = _normalize_user_record(invited_id, st["tg_users"].get(invited_id) or st["users_meta"].get(invited_id) or {})

    if invited_rec.get("referred_by"):
        return False, "تم تسجيل إحالة لهذا المستخدم مسبقاً"

    refs_list = inviter_rec.setdefault("referrals", [])
    if invited_id in refs_list:
        return False, "الدعوة مسجلة مسبقاً"

    refs_list.append(invited_id)
    invited_rec["referred_by"] = inviter_id
    ensure_ref_code(inviter_id, st)
    ensure_ref_code(invited_id, st)

    reward_granted = False
    now_ts = int(time.time())
    if len(refs_list) % REFERRAL_TARGET == 0:
        base_ts = max(int(inviter_rec.get("pro_until") or 0), now_ts)
        inviter_rec["pro_until"] = base_ts + REFERRAL_REWARD_SECONDS
        inviter_rec["tier"] = inviter_rec.get("tier") if inviter_rec.get("tier") in ("promax", "ultra") else "pro"
        reward_granted = True

    if inviter_id in st["tg_users"] or str(inviter_id).isdigit():
        st["tg_users"][inviter_id] = inviter_rec
    st["users_meta"][inviter_id] = inviter_rec

    if invited_id in st["tg_users"] or str(invited_id).isdigit():
        st["tg_users"][invited_id] = invited_rec
    st["users_meta"][invited_id] = invited_rec

    if store is None:
        save_store(st)
    return True, ("reward" if reward_granted else "counted")

def get_web_trial_status(client_ip: str, cookie_trial_start: str = "", store=None):
    st = store if store is not None else load_store()
    now_ts = int(time.time())
    ip_key = (client_ip or "").strip()

    matched_uid = None
    for uid, urec in st.get("users_meta", {}).items():
        if ip_key and urec.get("ip") == ip_key:
            matched_uid = uid
            break

    start_ts = None
    if matched_uid and st["users_meta"][matched_uid].get("trial_start"):
        start_ts = int(st["users_meta"][matched_uid]["trial_start"])
    elif ip_key:
        tmp_s = _tmp_get("trial_start_ip", ip_key.replace(".", "_").replace(":", "_"))
        if tmp_s:
            start_ts = int(tmp_s)

    if start_ts is None and cookie_trial_start and cookie_trial_start.isdigit():
        start_ts = int(cookie_trial_start)

    if start_ts is None:
        start_ts = now_ts
        if ip_key:
            _tmp_set("trial_start_ip", ip_key.replace(".", "_").replace(":", "_"), start_ts)

    elapsed = max(0, now_ts - start_ts)
    remaining = max(0, TRIAL_SECONDS - elapsed)
    active = remaining > 0

    bonus_active = False
    ref_count = 0
    ref_code = ""
    if matched_uid:
        urec = _normalize_user_record(matched_uid, st["users_meta"][matched_uid])
        ref_count = len(urec.get("referrals", []))
        ref_code = ensure_ref_code(matched_uid, st)
        if int(urec.get("pro_until") or 0) > now_ts:
            bonus_active = True
            remaining = max(remaining, int(urec["pro_until"]) - now_ts)
            active = True

    return {
        "trial_start": start_ts,
        "elapsed_seconds": elapsed,
        "remaining_seconds": remaining,
        "trial_active": active,
        "trial_expired": not active,
        "bonus_active": bonus_active,
        "ref_count": ref_count,
        "ref_code": ref_code,
        "matched_uid": matched_uid or ""
    }

def fmt_remaining(seconds):
    seconds = max(0, int(seconds))
    d = seconds // 86400
    h = (seconds % 86400) // 3600
    m = (seconds % 3600) // 60
    if d:
        return f"{d} يوم و {h} ساعة"
    return f"{h} ساعة و {m} دقيقة"

def get_plan_info(uid_str, store=None):
    """معلومات خطة المستخدم: النوع والمصدر والمتبقي والمكافأة (للأمر /myplan)."""
    st = store if store is not None else load_store(force=True)
    uid_str = str(uid_str)
    now_ts = int(time.time())
    u = _normalize_user_record(uid_str, st.get("tg_users", {}).get(uid_str) or st.get("users_meta", {}).get(uid_str) or {})
    pro_until = int(u.get("pro_until") or 0)
    t_start = int(u.get("trial_start") or now_ts)
    trial_rem = max(0, TRIAL_SECONDS - max(0, now_ts - t_start))
    refs = len(u.get("referrals") or [])
    bonus_days = (refs // REFERRAL_TARGET) * (REFERRAL_REWARD_SECONDS // 86400)
    used_code = None
    for c_key, c_val in (st.get("codes") or {}).items():
        if isinstance(c_val, dict) and str(c_val.get("used_by")) == uid_str:
            used_code = c_key
    if pro_until > now_ts:
        tier = u.get("tier") if u.get("tier") in TIERS else "pro"
        if u.get("gumroad_license"):
            source = "اشتراك Gumroad (يتجدد تلقائياً)"
        elif used_code:
            source = "كود تفعيل يدوي"
        elif bonus_days:
            source = "مكافأة الدعوات"
        else:
            source = "تفعيل يدوي"
        kind, remaining = "paid", pro_until - now_ts
    elif trial_rem > 0:
        tier, source, kind, remaining = None, "", "trial", trial_rem
    else:
        tier, source, kind, remaining = None, "", "expired", 0
    return {"kind": kind, "tier": tier, "source": source, "remaining": remaining,
            "referrals": refs, "bonus_days": bonus_days,
            "ref_code": u.get("ref_code") or ""}

def build_myplan_text(uid_str, is_admin=False):
    info = get_plan_info(uid_str)
    lines = ["📋 خطتك الحالية"]
    if is_admin:
        lines.append("👑 أنت الأدمن: وصول كامل بدون حدود.")
    if info["kind"] == "paid":
        lines.append(f"⭐ الباقة: {TIERS[info['tier']]['name']}")
        lines.append(f"🔖 المصدر: {info['source']}")
        lines.append(f"⏳ المتبقي: {fmt_remaining(info['remaining'])}")
    elif info["kind"] == "trial":
        lines.append("🆓 الباقة: فترة تجربة مجانية")
        lines.append(f"⏳ المتبقي: {fmt_remaining(info['remaining'])}")
    else:
        lines.append("🔒 انتهت فترة التجربة ولا يوجد اشتراك فعّال.")
        for _label, _url in gumroad_subscribe_links():
            lines.append(f"💳 {_label}: {_url}")
        lines.append("لتفعيل كود أو مفتاح أرسل: /activate الكود")
    ref_line = f"🎁 دعواتك: {info['referrals']}/{REFERRAL_TARGET}"
    if info["bonus_days"]:
        ref_line += f" | مكافأة الدعوات المكتسبة: {info['bonus_days']} أيام"
    lines.append(ref_line)
    if info["ref_code"]:
        lines.append(f"🔗 كود دعوتك: {info['ref_code']}")
    return "\n".join(lines)

def record_user_message(user_id: str, text_msg: str, channel: str = "web", name: str = "", ip: str = "", loc: str = "", device: str = ""):
    uid = str(user_id).strip()
    if not uid:
        return
    st = load_store(force=True)
    rec = _normalize_user_record(uid, st["tg_users"].get(uid) or st["users_meta"].get(uid) or {})
    if name:
        rec["name"] = name
    if ip:
        rec["ip"] = ip
    if loc:
        rec["loc"] = loc
    if device:
        rec["device"] = device
    ensure_ref_code(uid, st)
    msgs = rec.setdefault("messages", [])
    msgs.append({
        "time": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "channel": channel,
        "text": (text_msg or "")[:300]
    })
    rec["messages"] = msgs[-50:]
    if channel == "tg" or uid.isdigit():
        st["tg_users"][uid] = rec
    st["users_meta"][uid] = rec
    save_store(st)

def is_user_banned(user_id: str, ip: str = "", store=None) -> bool:
    st = store if store is not None else load_store()
    banned_list = [str(x) for x in st.get("banned", [])]
    if str(user_id) in banned_list:
        return True
    if ip and str(ip) in banned_list:
        return True
    urec = st.get("users_meta", {}).get(str(user_id)) or st.get("tg_users", {}).get(str(user_id))
    if isinstance(urec, dict) and urec.get("banned"):
        return True
    return False

def set_user_ban_state(user_id: str, banned: bool):
    uid = str(user_id).strip()
    st = load_store(force=True)
    st.setdefault("banned", [])
    urec = _normalize_user_record(uid, st["tg_users"].get(uid) or st["users_meta"].get(uid) or {})
    urec["banned"] = bool(banned)
    targets = {uid}
    if urec.get("ip") and urec["ip"] != "-":
        targets.add(str(urec["ip"]))
    if banned:
        for t_id in targets:
            if t_id not in st["banned"]:
                st["banned"].append(t_id)
    else:
        st["banned"] = [x for x in st["banned"] if str(x) not in targets]
    if uid in st["tg_users"]:
        st["tg_users"][uid] = urec
    st["users_meta"][uid] = urec
    save_store(st)
    return urec

def generate_single_code(tier="pro"):
    tier = tier.lower().strip()
    if tier not in TIERS:
        tier = "pro"
    store = load_store(force=True)
    part1 = "".join(secrets.choice(string.digits) for _ in range(4))
    part2 = "".join(secrets.choice(string.ascii_uppercase) for _ in range(2))
    prefix = {"pro": "PRO", "promax": "MAX", "ultra": "ULT"}[tier]
    new_code = f"QAIS-{prefix}-{part1}-{part2}"
    store["codes"][new_code] = {"used": False, "tier": tier, "created_at": int(time.time()), "used_at": None, "used_by": None}
    save_store(store)
    return new_code

def redeem_single_code(code_str, user_id="web"):
    code_str = code_str.strip().upper()
    if is_admin_code(code_str):
        return True, "تم التفعيل (كود الإدارة - Ultra)!", "ultra"
    store = load_store(force=True)
    c_info = store["codes"].get(code_str)
    if not c_info:
        return False, "كود التفعيل غير صحيح!", "pro"
    if code_str in store.get("banned_codes", []) or c_info.get("banned"):
        return False, "⛔ هذا الكود محظور من الإدارة!", "pro"
    if c_info.get("used"):
        return False, "هذا الكود تم استخدامه مسبقاً!", "pro"
    tier = c_info.get("tier", "pro")
    c_info["used"] = True
    c_info["used_at"] = int(time.time())
    c_info["used_by"] = str(user_id)
    uid_str = str(user_id)
    u = _normalize_user_record(uid_str, store["tg_users"].get(uid_str) or store["users_meta"].get(uid_str) or {})
    u["trial_used"] = True
    u["pro_until"] = int(time.time()) + 30 * 86400
    u["tier"] = tier
    ensure_ref_code(uid_str, store)
    if uid_str.isdigit():
        store["tg_users"][uid_str] = u
    store["users_meta"][uid_str] = u
    save_store(store)
    t_name = TIERS.get(tier, TIERS["pro"])["name"]
    return True, f"تم تفعيل باقة {t_name} بنجاح لمدة 30 يوماً!", tier

# ============================ تكامل Gumroad: مفاتيح الترخيص والاشتراك الشهري ============================
def gumroad_verify_license(product_id, license_key):
    """التحقق من مفتاح ترخيص عبر API الرسمي لـ Gumroad. يرجع (ok, purchase, error)."""
    if not requests:
        return False, None, "مكتبة requests غير متوفرة على السيرفر"
    try:
        res = requests.post(
            "https://api.gumroad.com/v2/licenses/verify",
            data={"product_id": product_id, "license_key": license_key, "increment_uses_count": "false"},
            timeout=15,
        )
        if res.status_code == 404:
            return False, None, "not_found"
        data = res.json()
        if data.get("success"):
            return True, (data.get("purchase") or {}), ""
        return False, None, str(data.get("message") or "verification failed")
    except Exception as exc:
        return False, None, f"network: {exc}"

def gumroad_purchase_active(purchase):
    """True إذا كانت العضوية ما زالت فعّالة حسب حقول الاشتراك في رد Gumroad."""
    if not isinstance(purchase, dict):
        return False
    if purchase.get("refunded") or purchase.get("chargebacked"):
        return False
    if purchase.get("disputed") and not purchase.get("dispute_won"):
        return False
    for field in ("subscription_ended_at", "subscription_cancelled_at", "subscription_failed_at"):
        if purchase.get(field):
            return False
    return True

def redeem_gumroad_license(license_key, user_id="web"):
    """تفعيل اشتراك من مفتاح ترخيص Gumroad. يرجع (ok, message, tier)."""
    key = (license_key or "").strip().upper()
    if not GUMROAD_PRODUCT_TIERS:
        return False, "ربط Gumroad غير مفعّل بعد (لم تُضبط معرفات المنتجات في الخادم).", "pro"
    store = load_store(force=True)
    store.setdefault("gumroad_licenses", {})
    uid_str = str(user_id)
    owner = store["gumroad_licenses"].get(key)
    if owner and str(owner) != uid_str:
        return False, "مفتاح الترخيص هذا مستخدم من حساب آخر!", "pro"
    matched = None
    last_err = ""
    for pid, tier in GUMROAD_PRODUCT_TIERS.items():
        ok, purchase, err = gumroad_verify_license(pid, key)
        if ok:
            matched = (pid, tier, purchase)
            break
        if err == "not_found":
            last_err = "not_found"
        elif err and last_err != "not_found":
            last_err = err
    if not matched:
        if last_err == "not_found":
            return False, "مفتاح الترخيص غير صحيح أو غير موجود في Gumroad!", "pro"
        return False, "تعذّر التحقق من المفتاح الآن، حاول بعد قليل.", "pro"
    pid, tier, purchase = matched
    if not gumroad_purchase_active(purchase):
        return False, "هذا الاشتراك غير فعّال (ملغي أو مسترجع أو متوقف الدفع).", tier
    u = _normalize_user_record(uid_str, store["tg_users"].get(uid_str) or store["users_meta"].get(uid_str) or {})
    u["trial_used"] = True
    u["pro_until"] = int(time.time()) + GUMROAD_MONTH_SECONDS
    u["tier"] = tier
    u["gumroad_license"] = key
    u["gumroad_product_id"] = pid
    u["gumroad_sale_id"] = str(purchase.get("sale_id") or "")
    u["gumroad_sub_id"] = str(purchase.get("subscription_id") or "")
    u["gumroad_email"] = str(purchase.get("email") or "")
    store["gumroad_licenses"][key] = uid_str
    ensure_ref_code(uid_str, store)
    if uid_str.isdigit():
        store["tg_users"][uid_str] = u
    store["users_meta"][uid_str] = u
    save_store(store)
    t_name = TIERS.get(tier, TIERS["pro"])["name"]
    return True, f"تم تفعيل اشتراك {t_name} عبر Gumroad بنجاح! يتجدد تلقائياً كل شهر ما دام اشتراكك فعّالاً.", tier

def gumroad_refresh_if_expired(uid_str, u, store):
    """عند انتهاء شهر مشترك Gumroad: إعادة التحقق من المفتاح، فإما تجديد شهر أو إيقاف الاشتراك."""
    if not isinstance(u, dict) or not u.get("gumroad_license") or not GUMROAD_PRODUCT_TIERS:
        return u
    pid = u.get("gumroad_product_id") or ""
    if pid not in GUMROAD_PRODUCT_TIERS:
        pid = next(iter(GUMROAD_PRODUCT_TIERS))
    ok, purchase, _ = gumroad_verify_license(pid, u["gumroad_license"])
    if ok and gumroad_purchase_active(purchase):
        u["pro_until"] = int(time.time()) + GUMROAD_MONTH_SECONDS
        u["tier"] = GUMROAD_PRODUCT_TIERS.get(pid, u.get("tier", "pro"))
    else:
        for f in ("gumroad_license", "gumroad_product_id", "gumroad_sale_id", "gumroad_sub_id"):
            u.pop(f, None)
    uid_str = str(uid_str)
    if uid_str in store.get("tg_users", {}):
        store["tg_users"][uid_str] = u
    store.setdefault("users_meta", {})[uid_str] = u
    save_store(store)
    return u

def build_cut_summary(groups):
    lines = ["📋 ملخص القص لعامل المنشار:"]
    for g in groups:
        edge_txt = f"طول:{g['le']} عرض:{g['we']} ({g.get('thick','0.4')}mm)" if (g["le"] or g["we"]) else "بدون شريط"
        lines.append(f"#{g['gi']} | {g['l']} × {g['w']} مم | العدد: {g['qty']} | {edge_txt}")
    return "\n".join(lines)

# ============================ قاموس اللغات ============================
TR = {
    "ar": {
        "dir": "rtl", "title": "أبو القيس - نظام النجارة المتكامل",
        "sub": "نظام تقطيع الأخشاب والتسعير | هاتف: " + WORKSHOP_PHONE,
        "tab_cut": "📐 التقطيع والطلب", "tab_set": "⚙️ الأسعار والعملات", "tab_acc": "🔩 الإكسسوارات", "tab_tpl": "🧊 قوالب 3D", "tab_led": "♻️ المخزون (البقايا)", "tab_kar": "🎨 قارتيلا 75+75",
        "tab_admin": "👑 الإدارة",
        "badge_pro": "⭐ عضو PRO مميز — أنت من نخبة المحترفين!",
        "badge_promax": "🔥 عضو PRO MAX — ورشتك تعمل باحترافية عالية!",
        "badge_ultra": "👑 عضو ULTRA VIP — القمة في عالم النجارة والتقطيع!",
        "th_blue": "🔵 أزرق", "th_wood": "🪵 خشبي", "th_dark": "🌙 ليلي",
        "kar_c_btn": "🎨 قارتيلا الألوان (75 لون)", "kar_cnc_btn": "🚪 قارتيلا كاباك CNC (75 تصميم)",
        "mat_lbl": "نوع الخشب:", "sw_lbl": "طول اللوح (مم)", "sh_lbl": "عرض اللوح (مم)",
        "kerf_lbl": "سمك المنشار (Kerf)", "rot_lbl": "تدوير القطع", "yes": "مسموح", "no": "ممنوع",
        "qa_title": "⚡ إضافة سريعة (الطول × العرض × العدد + أطراف اللزق):",
        "qa_l": "الطول", "qa_w": "العرض", "qa_q": "العدد",
        "qa_edge_btn": "🎀 تحديد أطراف اللزق (طويل / قصير) ▾",
        "qa_e_all": "4 أطراف (2 طويل + 2 قصير)", "qa_e_l1": "1 طويل", "qa_e_w1": "1 قصير",
        "qa_cb_l1": "طويل 1", "qa_cb_l2": "طويل 2", "qa_cb_w1": "قصير 1", "qa_cb_w2": "قصير 2",
        "qa_add_btn": "➕ إضافة القطعة للقائمة",
        "pieces_lbl": "المقاسات (الطول العرض العدد الحواف):",
        "pieces_ph": "800 600 4 2\n1200 400 2 LL\n450 300 6",
        "ocr_lbl": "📸 قراءة فورية بالذكاء الاصطناعي (كاميرا أو صورة):",
        "cam_btn": "📷 تصوير بالكاميرا",
        "gal_btn": "🖼️ اختيار صورة",
        "reading": "⏳ جاري قراءة المقاسات من الصورة...",
        "curr_lbl": "العملة:", "rate_usd": "سعر الدولار (TL)", "rate_eur": "سعر اليورو (TL)",
        "p_sheet": "سعر اللوح (TL)", "p_pvc": "شريط PVC 0.4mm (TL)", "p_pvc2": "شريط PVC 2mm (TL)",
        "p_cut": "أجرة قص اللوح (TL)", "margin": "هامش الربح (%)",
        "ws_name_lbl": "🏷️ اسم الورشة (للفاتورة):", "ws_phone_lbl": "📞 هاتف الورشة:",
        "inv_mode_lbl": "📄 نوع الفاتورة:",
        "inv_mode_ws": "🔧 نسخة الورشة (تظهر الهدر والتفاصيل)",
        "inv_mode_cust": "🤝 عرض سعر للزبون (يخفي الهدر)",
        "acc_hinge": "عدد المفصلات (Menteşe)", "acc_hinge_p": "سعر المفصلة (TL)",
        "acc_rail": "عدد سكك الجوارير (Ray)", "acc_rail_p": "سعر السكة (TL)",
        "acc_handle": "عدد المقابض (Kulp)", "acc_handle_p": "سعر المقبض (TL)",
        "tpl_choose": "🧊 اختر قالباً جاهزاً (22+ نموذج):",
        "tpl_grp_ward": "🚪 خزائن وملابس",
        "tpl_wardrobe2": "خزانة ملابس ببابين", "tpl_wardrobe3": "خزانة ملابس 3 أبواب",
        "tpl_wardrobe_slide": "خزانة سحاب (جرار)", "tpl_shoe_cab": "خزانة أحذية",
        "tpl_bookcase": "مكتبة / رفوف مفتوحة (4 رفوف)",
        "tpl_grp_kit": "🍳 مطابخ",
        "tpl_kit_base": "خزانة مطبخ سفلية (بابين)", "tpl_kit_wall": "خزانة مطبخ علوية (بابين)",
        "tpl_kit_drawers": "وحدة أدراج مطبخ (3 دروج)", "tpl_kit_tall": "خزانة مطبخ عالية (ثلاجة/فرن)",
        "tpl_grp_bed": "🛏️ غرف نوم وأدراج",
        "tpl_nightstand": "كومودينو (طاولة سرير 2 درج)", "tpl_chiffonier": "شفونير (4 دروج)",
        "tpl_dresser": "تسريحة مع أدراج", "tpl_bed_single": "هيكل سرير مفرد", "tpl_bed_double": "هيكل سرير مزدوج",
        "tpl_grp_tbl": "🪑 طاولات ومكاتب وكراسي",
        "tpl_table_dining": "طاولة طعام مستطيلة", "tpl_table_coffee": "طاولة قهوة / وسط",
        "tpl_desk_office": "مكتب دراسة / عمل", "tpl_tv_unit": "طاولة تلفزيون (TV Ünitesi)",
        "tpl_chair_simple": "كرسي خشبي بسيط", "tpl_bench_storage": "بنش / مقعد مع تخزين",
        "tpl_storage_box": "صندوق تخزين (مطمورة)",
        "tpl_h": "الارتفاع H (مم)", "tpl_w": "العرض W (مم)", "tpl_d": "العمق D (مم)",
        "tpl_rot_r": "⬅️ يمين", "tpl_rot_l": "يسار ➡️",
        "tpl_apply_btn": "📥 توليد المقاسات وإضافتها للتقطيع",
        "btn_calc": "🚀 احسب التقطيع وأصدر الفاتورة",
        "inv_title": "🧾 الفاتورة الجاهزة للزبون:", "dl_btn": "⬇️ تحميل الصورة",
        "sheets_title": "📐 مخططات التقطيع:",
        "pay_title": "🔒 انتهت تجربتك المجانية (24 ساعة)",
        "pay_desc": "للاستمرار في استخدام النظام، اشترك في إحدى الباقات أو ادعُ 5 أصدقاء للحصول على 3 أيام مجانية",
        "pay_btn": "🔓 تفعيل الاشتراك", "pay_ph": "أدخل كود التفعيل...",
        "tip_grain": "💡 نصيحة: أضف <b>G</b> بنهاية السطر لمنع التدوير (اتجاه العرق)، وأضف <b>2mm</b> للشريط السميك (مثال: <code>800 600 2 4 2mm G</code>)",
        "use_offcuts": "♻️ استخدام البقايا المحفوظة تلقائياً قبل فتح لوح جديد",
        "cust_lbl": "👤 اسم الزبون (اختياري):",
        "cust_ph": "مثال: أحمد محمد",
        "dep_lbl": "💵 العربون المدفوع:",
        "wa_btn": "📲 إرسال عبر واتساب",
        "print_btn": "🏷️ طباعة ملصقات القص (Etiket)",
        "saw_btn": "🪚 رابط عامل المنشار (بدون أسعار)",
        "csv_btn": "📊 تصدير CSV لماكينة القص (CNC)",
        "pdf_btn": "📄 تحميل الفاتورة PDF",
        "etiket_btn": "🏷️ صفحة ملصقات (Etiket)",
        "tier_pro": "🔹 باقة Pro — 250 TL / شهرياً",
        "tier_pro_d": "تقطيع الألواح + الفاتورة + قراءة الصور AI + القوالب الجاهزة",
        "tier_max": "🔸 باقة Pro Max — 450 TL / شهرياً",
        "tier_max_d": "كل ميزات Pro + اسم الورشة + دفتر الورشة والمخزون + رابط عامل المنشار + واتساب",
        "tier_ult": "👑 باقة Ultra — 750 TL / شهرياً",
        "tier_ult_d": "كل ميزات Pro Max + تصدير CNC CSV + قارتيلا 75+75 + PDF + ملصقات Etiket",
        "js_enter_lw": "أدخل الطول والعرض",
        "js_conn_err": "❌ خطأ في الاتصال بالسيرفر",
        "js_picked": "تم اختيار:",
        "js_cnc_ready": "جاهز للتنفيذ",
        "adm_title": "👑 لوحة الإدارة: المستخدمون الجدد والتسويق",
        "adm_ban_ph": "أدخل كود التفعيل لحظره (QAIS-...)",
        "adm_ban_btn": "🚫 حظر الكود",
        "adm_ban_ok": "🚫 تم حظر الكود {code} بنجاح",
        "adm_enter_code": "أدخل الكود",
        "adm_unknown": "غير معروف",
        "adm_direct": "مباشر",
        "wa_tpl": "🪵 {ws}\nالمادة: {mat}\nالألواح: {sheets}\nالسعر الإجمالي: {price} {curr}\nللتواصل: {phone}",
        "err_no_pieces": "أدخل مقاساً واحداً على الأقل",
        "err_too_big": "القطعة أكبر من اللوح",
        "err_all_fit": "تأكد أن جميع المقاسات أصغر من مقاس اللوح",
        "err_code_bad": "كود التفعيل غير صحيح!",
        "err_code_banned": "⛔ هذا الكود محظور من الإدارة!",
        "err_code_used": "هذا الكود تم استخدامه مسبقاً!",
        "err_no_image": "لم يتم اختيار صورة",
        "err_no_key": "مفتاح OPENROUTER_API_KEY غير موجود في إعدادات السيرفر",
        "err_no_requests": "مكتبة requests غير مثبتة",
        "err_img_read": "تعذر قراءة ملف الصورة",
        "err_ocr_fail": "تعذر القراءة من OpenRouter"
    },
    "tr": {
        "dir": "ltr", "title": "Abu Al-Qais - Kesim Optimizasyon",
        "sub": "Ahşap Kesim ve Maliyet Sistemi | Tel: " + WORKSHOP_PHONE,
        "tab_cut": "📐 Kesim & Sipariş", "tab_set": "⚙️ Fiyat & Döviz", "tab_acc": "🔩 Aksesuar", "tab_tpl": "🧊 3D Şablonlar", "tab_led": "♻️ Fire & Stok", "tab_kar": "🎨 Kartela 75+75",
        "tab_admin": "👑 Yönetim",
        "badge_pro": "⭐ PRO ÜYE — Profesyonellerin Seçkin Üyesisiniz!",
        "badge_promax": "🔥 PRO MAX ÜYE — Atölyeniz Üst Düzey Profesyonellikle Çalışıyor!",
        "badge_ultra": "👑 ULTRA VIP ÜYE — Marangozluk ve Kesim Dünyasının Zirvesindesiniz!",
        "th_blue": "🔵 Mavi", "th_wood": "🪵 Ahşap", "th_dark": "🌙 Gece",
        "kar_c_btn": "🎨 Renk Kartelası (75 Renk)", "kar_cnc_btn": "🚪 CNC Kapak Kartelası (75 Model)",
        "mat_lbl": "Malzeme Türü:", "sw_lbl": "Plaka Boyu (mm)", "sh_lbl": "Plaka Eni (mm)",
        "kerf_lbl": "Testere Payı (Kerf)", "rot_lbl": "Döndürme", "yes": "Serbest", "no": "Yasak",
        "qa_title": "⚡ Hızlı Ekleme (Boy × En × Adet + Kenar Bantları):",
        "qa_l": "Boy", "qa_w": "En", "qa_q": "Adet",
        "qa_edge_btn": "🎀 Kenar Bantlarını Seç (Uzun / Kısa) ▾",
        "qa_e_all": "4 Kenar (2 Uzun + 2 Kısa)", "qa_e_l1": "1 Uzun", "qa_e_w1": "1 Kısa",
        "qa_cb_l1": "Uzun 1", "qa_cb_l2": "Uzun 2", "qa_cb_w1": "Kısa 1", "qa_cb_w2": "Kısa 2",
        "qa_add_btn": "➕ Parçayı Listeye Ekle",
        "pieces_lbl": "Ölçüler (Boy En Adet Kenar):",
        "pieces_ph": "800 600 4 2\n1200 400 2 LL\n450 300 6",
        "ocr_lbl": "📸 Yapay Zeka ile Anında Okuma (Kamera veya Fotoğraf):",
        "cam_btn": "📷 Kamera ile Çek",
        "gal_btn": "🖼️ Galeriden Seç",
        "reading": "⏳ Ölçüler okunuyor...",
        "curr_lbl": "Para Birimi:", "rate_usd": "Dolar Kuru (TL)", "rate_eur": "Euro Kuru (TL)",
        "p_sheet": "Plaka Fiyatı (TL)", "p_pvc": "PVC Bant 0.4mm (TL)", "p_pvc2": "PVC Bant 2mm (TL)",
        "p_cut": "Kesim Ücreti (TL)", "margin": "Kar Marjı (%)",
        "ws_name_lbl": "🏷️ Atölye Adı (Fatura İçin):", "ws_phone_lbl": "📞 Atölye Telefonu:",
        "inv_mode_lbl": "📄 Fatura Türü:",
        "inv_mode_ws": "🔧 Atölye Nüshası (Fire ve detaylar görünür)",
        "inv_mode_cust": "🤝 Müşteri Teklifi (Fire gizlenir)",
        "acc_hinge": "Menteşe Adedi", "acc_hinge_p": "Menteşe Fiyatı (TL)",
        "acc_rail": "Çekmece Rayı", "acc_rail_p": "Ray Fiyatı (TL)",
        "acc_handle": "Kulp Adedi", "acc_handle_p": "Kulp Fiyatı (TL)",
        "tpl_choose": "🧊 Hazır Şablon Seçin (22+ Model):",
        "tpl_grp_ward": "🚪 Gardırop ve Dolaplar",
        "tpl_wardrobe2": "2 Kapaklı Gardırop", "tpl_wardrobe3": "3 Kapaklı Gardırop",
        "tpl_wardrobe_slide": "Sürgülü Gardırop", "tpl_shoe_cab": "Ayakkabılık",
        "tpl_bookcase": "Kitaplık / Açık Raf (4 Raflı)",
        "tpl_grp_kit": "🍳 Mutfak Dolapları",
        "tpl_kit_base": "Alt Mutfak Dolabı (2 Kapaklı)", "tpl_kit_wall": "Üst Mutfak Dolabı (2 Kapaklı)",
        "tpl_kit_drawers": "Mutfak Çekmece Modülü (3 Çekmeceli)", "tpl_kit_tall": "Boy Mutfak Dolabı (Fırın/Buzdolabı)",
        "tpl_grp_bed": "🛏️ Yatak Odası ve Şifonyer",
        "tpl_nightstand": "Komodin (2 Çekmeceli)", "tpl_chiffonier": "Şifonyer (4 Çekmeceli)",
        "tpl_dresser": "Makyaj Masası (Çekmeceli)", "tpl_bed_single": "Tek Kişilik Karyola", "tpl_bed_double": "Çift Kişilik Karyola",
        "tpl_grp_tbl": "🪑 Masa, Çalışma Masası ve Sandalye",
        "tpl_table_dining": "Dikdörtgen Yemek Masası", "tpl_table_coffee": "Orta Sehpa",
        "tpl_desk_office": "Çalışma / Ofis Masası", "tpl_tv_unit": "TV Ünitesi",
        "tpl_chair_simple": "Ahşap Sandalye", "tpl_bench_storage": "Depolamalı Bank / Oturak",
        "tpl_storage_box": "Depolama Sandığı",
        "tpl_h": "Yükseklik H (mm)", "tpl_w": "Genişlik W (mm)", "tpl_d": "Derinlik D (mm)",
        "tpl_rot_r": "⬅️ Sağ", "tpl_rot_l": "Sol ➡️",
        "tpl_apply_btn": "📥 Ölçüleri Oluştur ve Kesime Ekle",
        "btn_calc": "🚀 Hesapla ve Fatura Oluştur",
        "inv_title": "🧾 Müşteri Faturası:", "dl_btn": "⬇️ Resmi İndir",
        "sheets_title": "📐 Kesim Planları:",
        "pay_title": "🔒 24 Saatlik Ücretsiz Deneme Bitti",
        "pay_desc": "Devam etmek için paket seçin veya 5 arkadaş davet edip 3 gün kazanın",
        "pay_btn": "🔓 Aktifleştir", "pay_ph": "Aktivasyon kodu...",
        "tip_grain": "💡 İpucu: Döndürmeyi engellemek (desen yönü) için satır sonuna <b>G</b>, kalın bant için <b>2mm</b> ekleyin (Örn: <code>800 600 2 4 2mm G</code>)",
        "use_offcuts": "♻️ Yeni plaka açmadan önce kayıtlı fireleri (parçaları) otomatik kullan",
        "cust_lbl": "👤 Müşteri Adı (İsteğe bağlı):",
        "cust_ph": "Örn: Ahmet Yılmaz",
        "dep_lbl": "💵 Alınan Kapora:",
        "wa_btn": "📲 WhatsApp ile Gönder",
        "print_btn": "🏷️ Kesim Etiketlerini Yazdır",
        "saw_btn": "🪚 Kesimci Bağlantısı (Fiyatsız)",
        "csv_btn": "📊 CNC Kesim Makinesi için CSV İndir",
        "pdf_btn": "📄 Faturayı PDF İndir",
        "etiket_btn": "🏷️ Etiket Sayfası (Etiket)",
        "tier_pro": "🔹 Pro Paket — 250 TL / Aylık",
        "tier_pro_d": "Plaka Kesim + Fatura + Yapay Zeka Fotoğraf Okuma + Hazır Şablonlar",
        "tier_max": "🔸 Pro Max Paket — 450 TL / Aylık",
        "tier_max_d": "Tüm Pro özellikleri + Atölye Adı + Defter & Fire + Kesimci Linki + WhatsApp",
        "tier_ult": "👑 Ultra Paket — 750 TL / Aylık",
        "tier_ult_d": "Tüm Pro Max özellikleri + CNC CSV + 75+75 Kartela + PDF + Etiket",
        "js_enter_lw": "Boy ve en giriniz",
        "js_conn_err": "❌ Sunucu bağlantı hatası",
        "js_picked": "Seçildi:",
        "js_cnc_ready": "Üretime hazır",
        "adm_title": "👑 Yönetim Paneli: Yeni Kullanıcılar ve Pazarlama",
        "adm_ban_ph": "Yasaklanacak aktivasyon kodunu girin (QAIS-...)",
        "adm_ban_btn": "🚫 Kodu Yasakla",
        "adm_ban_ok": "🚫 {code} kodu başarıyla yasaklandı",
        "adm_enter_code": "Kodu girin",
        "adm_unknown": "Bilinmiyor",
        "adm_direct": "Doğrudan",
        "wa_tpl": "🪵 {ws}\nMalzeme: {mat}\nPlaka sayısı: {sheets}\nToplam fiyat: {price} {curr}\nİletişim: {phone}",
        "err_no_pieces": "En az bir ölçü girin",
        "err_too_big": "Parça plakadan büyük",
        "err_all_fit": "Tüm ölçülerin plaka ölçüsünden küçük olduğundan emin olun",
        "err_code_bad": "Aktivasyon kodu hatalı!",
        "err_code_banned": "⛔ Bu kod yönetim tarafından yasaklandı!",
        "err_code_used": "Bu kod daha önce kullanıldı!",
        "err_no_image": "Fotoğraf seçilmedi",
        "err_no_key": "OPENROUTER_API_KEY anahtarı sunucu ayarlarında bulunamadı",
        "err_no_requests": "requests kütüphanesi yüklü değil",
        "err_img_read": "Görsel dosyası okunamadı",
        "err_ocr_fail": "OpenRouter'dan okunamadı"
    },
    "en": {
        "dir": "ltr", "title": "Abu Al-Qais - Woodwork Pro",
        "sub": "Cutting & Costing System | Tel: " + WORKSHOP_PHONE,
        "tab_cut": "📐 Cutting", "tab_set": "⚙️ Prices & Currency", "tab_acc": "🔩 Hardware", "tab_tpl": "🧊 3D Templates", "tab_led": "♻️ Offcuts", "tab_kar": "🎨 Kartela 75+75",
        "tab_admin": "👑 Admin",
        "badge_pro": "⭐ PRO MEMBER — You are among the Elite Professionals!",
        "badge_promax": "🔥 PRO MAX MEMBER — Your Workshop Runs at Peak Professionalism!",
        "badge_ultra": "👑 ULTRA VIP MEMBER — You are at the Pinnacle of Woodwork!",
        "th_blue": "🔵 Blue", "th_wood": "🪵 Wood", "th_dark": "🌙 Dark",
        "kar_c_btn": "🎨 Color Kartela (75 Colors)", "kar_cnc_btn": "🚪 CNC Door Kartela (75 Designs)",
        "mat_lbl": "Material:", "sw_lbl": "Sheet Length (mm)", "sh_lbl": "Sheet Width (mm)",
        "kerf_lbl": "Saw Kerf (mm)", "rot_lbl": "Rotation", "yes": "Allowed", "no": "Forbidden",
        "qa_title": "⚡ Quick Add (Length × Width × Qty + Edge Banding):",
        "qa_l": "Length", "qa_w": "Width", "qa_q": "Qty",
        "qa_edge_btn": "🎀 Select Edge Banding (Long / Short) ▾",
        "qa_e_all": "4 Edges (2 Long + 2 Short)", "qa_e_l1": "1 Long", "qa_e_w1": "1 Short",
        "qa_cb_l1": "Long 1", "qa_cb_l2": "Long 2", "qa_cb_w1": "Short 1", "qa_cb_w2": "Short 2",
        "qa_add_btn": "➕ Add Piece to List",
        "pieces_lbl": "Dimensions (L W Qty Edges):",
        "pieces_ph": "800 600 4 2\n1200 400 2 LL\n450 300 6",
        "ocr_lbl": "📸 Instant AI Reading (Camera or Photo):",
        "cam_btn": "📷 Take Photo",
        "gal_btn": "🖼️ Choose Image",
        "reading": "⏳ Reading dimensions...",
        "curr_lbl": "Currency:", "rate_usd": "USD Rate (TL)", "rate_eur": "EUR Rate (TL)",
        "p_sheet": "Sheet Price (TL)", "p_pvc": "PVC Band 0.4mm (TL)", "p_pvc2": "PVC Band 2mm (TL)",
        "p_cut": "Cutting Fee (TL)", "margin": "Profit (%)",
        "ws_name_lbl": "🏷️ Workshop Name (Invoice):", "ws_phone_lbl": "📞 Workshop Phone:",
        "inv_mode_lbl": "📄 Invoice Mode:",
        "inv_mode_ws": "🔧 Workshop Copy (Shows waste & details)",
        "inv_mode_cust": "🤝 Customer Quote (Hides waste)",
        "acc_hinge": "Hinges Qty", "acc_hinge_p": "Hinge Price (TL)",
        "acc_rail": "Drawer Rails Qty", "acc_rail_p": "Rail Price (TL)",
        "acc_handle": "Handles Qty", "acc_handle_p": "Handle Price (TL)",
        "tpl_choose": "🧊 Choose Ready Template (22+ Models):",
        "tpl_grp_ward": "🚪 Wardrobes & Cabinets",
        "tpl_wardrobe2": "2-Door Wardrobe", "tpl_wardrobe3": "3-Door Wardrobe",
        "tpl_wardrobe_slide": "Sliding Door Wardrobe", "tpl_shoe_cab": "Shoe Cabinet",
        "tpl_bookcase": "Bookcase / Open Shelves (4 Shelves)",
        "tpl_grp_kit": "🍳 Kitchen Cabinets",
        "tpl_kit_base": "Kitchen Base Cabinet (2 Doors)", "tpl_kit_wall": "Kitchen Wall Cabinet (2 Doors)",
        "tpl_kit_drawers": "Kitchen Drawer Unit (3 Drawers)", "tpl_kit_tall": "Kitchen Tall Cabinet (Oven/Fridge)",
        "tpl_grp_bed": "🛏️ Bedroom & Drawers",
        "tpl_nightstand": "Nightstand (2 Drawers)", "tpl_chiffonier": "Chiffonier (4 Drawers)",
        "tpl_dresser": "Dresser with Drawers", "tpl_bed_single": "Single Bed Frame", "tpl_bed_double": "Double Bed Frame",
        "tpl_grp_tbl": "🪑 Tables, Desks & Chairs",
        "tpl_table_dining": "Rectangular Dining Table", "tpl_table_coffee": "Coffee / Center Table",
        "tpl_desk_office": "Study / Office Desk", "tpl_tv_unit": "TV Stand Unit",
        "tpl_chair_simple": "Simple Wooden Chair", "tpl_bench_storage": "Storage Bench",
        "tpl_storage_box": "Storage Box",
        "tpl_h": "Height H (mm)", "tpl_w": "Width W (mm)", "tpl_d": "Depth D (mm)",
        "tpl_rot_r": "⬅️ Right", "tpl_rot_l": "Left ➡️",
        "tpl_apply_btn": "📥 Generate Dimensions & Add to Cut List",
        "btn_calc": "🚀 Calculate & Generate Invoice",
        "inv_title": "🧾 Customer Invoice:", "dl_btn": "⬇️ Download Image",
        "sheets_title": "📐 Cutting Layouts:",
        "pay_title": "🔒 24-Hour Free Trial Ended",
        "pay_desc": "Subscribe to a plan or invite 5 friends to earn 3 free days",
        "pay_btn": "🔓 Activate", "pay_ph": "Activation code...",
        "tip_grain": "💡 Tip: Add <b>G</b> at the end of a line to lock grain direction, and <b>2mm</b> for thick edge banding (e.g. <code>800 600 2 4 2mm G</code>)",
        "use_offcuts": "♻️ Automatically use saved offcuts before opening a new sheet",
        "cust_lbl": "👤 Customer Name (Optional):",
        "cust_ph": "e.g. John Doe",
        "dep_lbl": "💵 Deposit Paid:",
        "wa_btn": "📲 Send via WhatsApp",
        "print_btn": "🏷️ Print Cutting Labels (Etiket)",
        "saw_btn": "🪚 Saw Operator Link (No Prices)",
        "csv_btn": "📊 Export CSV for CNC Machine",
        "pdf_btn": "📄 Download Invoice PDF",
        "etiket_btn": "🏷️ Labels Page (Etiket)",
        "tier_pro": "🔹 Pro Plan — 250 TL / Month",
        "tier_pro_d": "Sheet Cutting + Invoice + AI Photo Reading + 3D Templates",
        "tier_max": "🔸 Pro Max Plan — 450 TL / Month",
        "tier_max_d": "All Pro features + Workshop Name + Ledger & Offcuts + Saw Link + WhatsApp",
        "tier_ult": "👑 Ultra Plan — 750 TL / Month",
        "tier_ult_d": "All Pro Max features + CNC CSV + 75+75 Kartela + PDF + Etiket Labels",
        "js_enter_lw": "Enter length and width",
        "js_conn_err": "❌ Server connection error",
        "js_picked": "Selected:",
        "js_cnc_ready": "Ready for CNC",
        "adm_title": "👑 Admin Panel: New Users & Marketing",
        "adm_ban_ph": "Enter the activation code to ban (QAIS-...)",
        "adm_ban_btn": "🚫 Ban Code",
        "adm_ban_ok": "🚫 Code {code} banned successfully",
        "adm_enter_code": "Enter the code",
        "adm_unknown": "Unknown",
        "adm_direct": "Direct",
        "wa_tpl": "🪵 {ws}\nMaterial: {mat}\nSheets: {sheets}\nTotal price: {price} {curr}\nContact: {phone}",
        "err_no_pieces": "Enter at least one dimension",
        "err_too_big": "The piece is larger than the sheet",
        "err_all_fit": "Make sure all dimensions are smaller than the sheet size",
        "err_code_bad": "Invalid activation code!",
        "err_code_banned": "⛔ This code has been banned by the admin!",
        "err_code_used": "This code has already been used!",
        "err_no_image": "No image selected",
        "err_no_key": "OPENROUTER_API_KEY is missing from the server settings",
        "err_no_requests": "The requests library is not installed",
        "err_img_read": "Could not read the image file",
        "err_ocr_fail": "Could not read from OpenRouter"
    }
}

ERR_MAP = {
    "أدخل مقاساً واحداً على الأقل": "err_no_pieces",
    "القطعة أكبر من اللوح": "err_too_big",
    "تأكد أن جميع المقاسات أصغر من مقاس اللوح": "err_all_fit",
    "كود التفعيل غير صحيح!": "err_code_bad",
    "⛔ هذا الكود محظور من الإدارة!": "err_code_banned",
    "هذا الكود تم استخدامه مسبقاً!": "err_code_used",
    "لم يتم اختيار صورة": "err_no_image",
    "مفتاح OPENROUTER_API_KEY غير موجود في إعدادات السيرفر": "err_no_key",
    "مكتبة requests غير مثبتة": "err_no_requests",
}
ERR_PREFIX = (
    ("تعذر قراءة ملف الصورة", "err_img_read"),
    ("تعذر القراءة من OpenRouter", "err_ocr_fail"),
)

def web_lang():
    lg = request.args.get("lang") or request.cookies.get("lang") or "ar"
    return lg if lg in TR else "ar"

def tr_err(msg, lang):
    tt = TR.get(lang, TR["ar"])
    msg = str(msg)
    if msg in ERR_MAP:
        return tt[ERR_MAP[msg]]
    for pre, key in ERR_PREFIX:
        if msg.startswith(pre):
            return tt[key] + msg[len(pre):]
    return msg

# ============================ خوارزمية التعشيش ============================
SORT_KEYS = [
    lambda p: (-p["l"] * p["w"], -max(p["l"], p["w"])),
    lambda p: (-max(p["l"], p["w"]), -p["l"] * p["w"]),
    lambda p: (-p["l"] * p["w"], -min(p["l"], p["w"])),
    lambda p: (-max(p["l"], p["w"]), -min(p["l"], p["w"])),
]

class MaxRectsBin:
    def __init__(self, w, h):
        self.w, self.h = w, h
        self.free = [(0, 0, w, h)]
        self.items = []

    def find(self, pw, ph, strat, rotate):
        best = None
        for fx, fy, fw, fh in self.free:
            opts = [(pw, ph, False)]
            if rotate and pw != ph:
                opts.append((ph, pw, True))
            for w, h, rot in opts:
                if w <= fw and h <= fh:
                    dw, dh = fw - w, fh - h
                    if strat == 0: sc = (min(dw, dh), max(dw, dh))
                    elif strat == 1: sc = (max(dw, dh), min(dw, dh))
                    elif strat == 2: sc = (fw * fh - w * h, min(dw, dh))
                    else: sc = (fy + h, fx)
                    if best is None or sc < best[0]:
                        best = (sc, fx, fy, w, h, rot)
        return best

    def place(self, piece, x, y, w, h, rot):
        nf = []
        for fx, fy, fw, fh in self.free:
            if x >= fx + fw or x + w <= fx or y >= fy + fh or y + h <= fy:
                nf.append((fx, fy, fw, fh))
                continue
            if x > fx: nf.append((fx, fy, x - fx, fh))
            if x + w < fx + fw: nf.append((x + w, fy, fx + fw - x - w, fh))
            if y > fy: nf.append((fx, fy, fw, y - fy))
            if y + h < fy + fh: nf.append((fx, y + h, fw, fy + fh - y - h))
        pruned = [a for i, a in enumerate(nf) if not any(j != i and a[0] >= b[0] and a[1] >= b[1] and a[0]+a[2] <= b[0]+b[2] and a[1]+a[3] <= b[1]+b[3] for j, b in enumerate(nf))]
        self.free = pruned
        self.items.append((piece, x, y, w, h, rot))

def best_layout(pieces, sw, sh, kerf, rotate):
    results = []
    for s in range(4):
        try:
            order = sorted(pieces, key=SORT_KEYS[s])
            bins = []
            for p in order:
                pw, ph = p["l"] + kerf, p["w"] + kerf
                best = None
                for b in bins:
                    r = b.find(pw, ph, s, rotate and not p.get('no_rot', False))
                    if r and (best is None or r[0] < best[1][0]): best = (b, r)
                if best is None:
                    b = MaxRectsBin(sw + kerf, sh + kerf)
                    r = b.find(pw, ph, s, rotate and not p.get('no_rot', False))
                    if not r: raise ValueError("القطعة أكبر من اللوح")
                    bins.append(b)
                    best = (b, r)
                b, r = best
                _, x, y, w, h, rot = r
                b.place(p, x, y, w, h, rot)
            max_free = max((fw * fh for b in bins for _, _, fw, fh in b.free), default=0)
            results.append(((len(bins), -max_free), s, bins))
        except Exception:
            continue
    if not results: raise ValueError("تأكد أن جميع المقاسات أصغر من مقاس اللوح")
    results.sort(key=lambda r: r[0])
    return results[0][1], results[0][2]

# ============================ تحليل الحواف والصور ============================
def parse_edges(tok):
    tok = tok.strip().lower()
    if tok.isdigit():
        return {0: (0, 0), 1: (1, 0), 2: (2, 0), 3: (2, 1), 4: (2, 2)}.get(int(tok), (0, 0))
    le = we = 0
    for letter, num in re.findall(r"([lwطع])(\d?)", tok):
        c = int(num) if num else 1
        if letter in ("l", "ط"): le += c
        else: we += c
    return min(le, 2), min(we, 2)

def ocr_image_ai(img_bytes):
    if not OPENROUTER_API_KEY:
        raise ValueError("مفتاح OPENROUTER_API_KEY غير موجود في إعدادات السيرفر")
    if not requests:
        raise ValueError("مكتبة requests غير مثبتة")

    try:
        im = ImageOps.exif_transpose(Image.open(io.BytesIO(img_bytes)))
        if im.mode != "RGB":
            im = im.convert("RGB")
        im.thumbnail((1280, 1280))
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=88)
        jpeg_bytes = buf.getvalue()
    except Exception as e:
        raise ValueError(f"تعذر قراءة ملف الصورة: {e}")

    b64 = base64.b64encode(jpeg_bytes).decode("utf-8")
    url = "https://openrouter.ai/api/v1/chat/completions"
    headers = {
        "Authorization": f"Bearer {OPENROUTER_API_KEY}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://abu-alqais.onrender.com",
        "X-Title": "Abu Al-Qais Woodwork"
    }

    free_models = []
    try:
        m_res = requests.get("https://openrouter.ai/api/v1/models", timeout=15)
        if m_res.status_code == 200:
            for m in m_res.json().get("data", []):
                mid = m.get("id", "")
                arch = m.get("architecture") or {}
                mods = arch.get("input_modalities") or []
                if mid.endswith(":free") and ("image" in mods or "image" in str(arch.get("modality", "")).lower()):
                    free_models.append(mid)
    except Exception:
        pass

    if not free_models:
        free_models = [
            "google/gemma-3-27b-it:free",
            "qwen/qwen2.5-vl-32b-instruct:free",
            "mistralai/mistral-small-3.1-24b-instruct:free",
            "nvidia/nemotron-nano-12b-v2-vl:free",
        ]

    last_err = ""
    for model in free_models[:3]:
        payload = {
            "model": model,
            "messages": [{
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "text": "You are a carpentry cutting-list OCR expert. Read this image (even if rotated, handwritten, or a Turkish form like BOY / EN / ADET / PVC U U K K, or a rough cabinet sketch). Convert cm to mm if values look like cm (e.g. 44.9 -> 449, 35 -> 350, or keep mm if already >= 100). Count X marks in PVC/Bantlama for edges (e.g. L2W1 or 0-4). Output ONLY lines in format: Length Width Qty Edges (example: 800 600 4 L2W1). No markdown, no extra text."
                    },
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/jpeg;base64,{b64}"}
                    }
                ]
            }]
        }
        try:
            res = requests.post(url, headers=headers, json=payload, timeout=12)
            if res.status_code == 200:
                data = res.json()
                text = data["choices"][0]["message"]["content"].strip()
                if text:
                    return text
            last_err = f"({res.status_code}) [{model}]: {res.text[:120]}"
        except Exception as e:
            last_err = f"[{model}]: {e}"

    raise ValueError(f"تعذر القراءة من OpenRouter {last_err}")

# ============================ الرسم والفواتير ============================
@lru_cache(maxsize=16)
def get_font(size):
    for name in ("DejaVuSans-Bold.ttf", "DejaVuSans.ttf", "arialbd.ttf", "arial.ttf"):
        try: return ImageFont.truetype(name, size)
        except Exception: continue
    return ImageFont.load_default()

def to_b64(img):
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return base64.b64encode(buf.getvalue()).decode("utf-8")

def render_sheet_b64(b, idx, total, sw, sh, kerf):
    scale = min(1000.0 / sw, 750.0 / sh)
    margin, header = 30, 55
    sheet_w, sheet_h = int(sw * scale), int(sh * scale)
    img = Image.new("RGB", (sheet_w + margin * 2, sheet_h + header + 30), (255, 255, 255))
    d = ImageDraw.Draw(img)
    used = sum(p["l"] * p["w"] for p, *_ in b.items)
    waste = (1 - used / float(sw * sh)) * 100
    d.text((margin, 15), f"Sheet {idx}/{total} | {sw}x{sh} mm | Waste {waste:.1f}%", font=get_font(18), fill=(20, 20, 20))
    ox, oy = margin, header
    d.rectangle([ox, oy, ox + sheet_w, oy + sheet_h], fill=(235, 235, 235), outline=(0, 0, 0), width=2)
    for p, x, y, w, h, rot in b.items:
        aw, ah = w - kerf, h - kerf
        x0, y0 = ox + x * scale, oy + y * scale
        x1, y1 = x0 + aw * scale, y0 + ah * scale
        r, g, bl = colorsys.hsv_to_rgb((p["gi"] * 0.618033) % 1.0, 0.35, 0.96)
        d.rectangle([x0, y0, x1, y1], fill=(int(r*255), int(g*255), int(bl*255)), outline=(40, 40, 40), width=1)
        nh, nv = (p["we"], p["le"]) if rot else (p["le"], p["we"])
        if nh >= 1: d.rectangle([x0, y0, x1, y0 + 3], fill=(220, 20, 60))
        if nh >= 2: d.rectangle([x0, y1 - 3, x1, y1], fill=(220, 20, 60))
        if nv >= 1: d.rectangle([x0, y0, x0 + 3, y1], fill=(220, 20, 60))
        if nv >= 2: d.rectangle([x1 - 3, y0, x1, y1], fill=(220, 20, 60))
        if (x1 - x0) > 45 and (y1 - y0) > 25:
            d.text((x0 + 5, y0 + 5), f"#{p['gi']} ({aw}x{ah})", font=get_font(11), fill=(0, 0, 0))
    return to_b64(img), waste

def render_invoice_b64(mat, sw, sh, pieces_cnt, sheets_cnt, waste_pct, pvc_m, acc_cost, final_price, curr, ws_name="ABU AL-QAIS WOODWORK", ws_phone=WORKSHOP_PHONE, inv_mode="workshop", cust_name="", deposit=0.0):
    W, H = 750, 610
    img = Image.new("RGB", (W, H), (255, 255, 255))
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, W, 100], fill=(30, 58, 138))
    d.text((25, 20), str(ws_name)[:28], font=get_font(26), fill=(255, 255, 255))
    d.text((25, 58), f"Tel: {ws_phone}", font=get_font(16), fill=(219, 234, 254))
    d.text((W - 180, 35), datetime.now().strftime("%Y-%m-%d"), font=get_font(18), fill=(255, 255, 255))
    y = 125
    rows = [
        ("Customer:", cust_name if cust_name else "-"),
        ("Material:", mat),
        ("Sheet Size:", f"{sw} x {sh} mm"),
        ("Total Pieces:", f"{pieces_cnt}"),
        ("Sheets Needed:", f"{sheets_cnt}" if inv_mode == "customer" else f"{sheets_cnt} (Waste: {waste_pct:.1f}%)"),
        ("PVC Edge Banding:", f"{pvc_m:.1f} m"),
        ("Hardware / Aksesuar:", f"{acc_cost:.1f} {curr}"),
    ]
    for label, val in rows:
        d.text((35, y), label, font=get_font(18), fill=(55, 65, 81))
        d.text((430, y), str(val), font=get_font(18), fill=(17, 24, 39))
        d.line([35, y + 30, W - 35, y + 30], fill=(229, 231, 235), width=1)
        y += 46
    d.rectangle([35, y + 10, W - 35, y + 72], fill=(243, 244, 246), outline=(30, 58, 138), width=2)
    d.text((55, y + 26), "TOTAL:", font=get_font(20), fill=(30, 58, 138))
    rem = max(0.0, final_price - deposit)
    if deposit > 0:
        d.text((220, y + 26), f"{final_price:.1f} | Paid: {deposit:.1f} | Rem: {rem:.1f} {curr}", font=get_font(18), fill=(220, 38, 38))
    else:
        d.text((430, y + 24), f"{final_price:.1f} {curr}", font=get_font(24), fill=(220, 38, 38))
    return to_b64(img)

# ============================ واجهة التطبيق الاحترافية ============================
HTML_TEMPLATE = """
<!DOCTYPE html>
<html lang="{{ lang }}" dir="{{ t['dir'] }}">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>{{ t['title'] }}</title>
    <link rel="manifest" href="/manifest.webmanifest">
    <meta name="theme-color" content="#5c3418">
    <meta name="mobile-web-app-capable" content="yes">
    <meta name="apple-mobile-web-app-capable" content="yes">
    <meta name="apple-mobile-web-app-title" content="النجار">
    <link rel="icon" type="image/png" sizes="192x192" href="/icons/icon-192.png">
    <link rel="apple-touch-icon" href="/icons/icon-192.png">
    <script>if("serviceWorker" in navigator){window.addEventListener("load",function(){navigator.serviceWorker.register("/sw.js",{scope:"/"}).catch(function(){});});}</script>
    <style>
        :root {
            --bg-body: #eef2f6; --bg-card: #ffffff; --text-main: #1f2937; --text-lbl: #374151;
            --hdr-bg: linear-gradient(135deg, #1e3a8a, #2563eb); --hdr-sub: #dbeafe;
            --inp-bg: #f9fafb; --inp-brd: #d1d5db; --tab-bg: #f3f4f6; --tab-txt: #4b5563;
            --tab-act: #1e3a8a; --btn-main: #10b981; --ocr-bg: #f1f5f9; --ocr-txt: #1e293b;
        }
        body.theme-wood {
            --bg-body: #f5efe6; --bg-card: #fffdf9; --text-main: #3e2723; --text-lbl: #5d4037;
            --hdr-bg: linear-gradient(135deg, #5d4037, #8d6e63); --hdr-sub: #efebe9;
            --inp-bg: #faf6f0; --inp-brd: #d7ccc8; --tab-bg: #efebe9; --tab-txt: #5d4037;
            --tab-act: #6d4c41; --btn-main: #b45309; --ocr-bg: #f5ebe0; --ocr-txt: #4e342e;
        }
        body.theme-dark {
            --bg-body: #0f172a; --bg-card: #1e293b; --text-main: #f1f5f9; --text-lbl: #cbd5e1;
            --hdr-bg: linear-gradient(135deg, #0f172a, #334155); --hdr-sub: #94a3b8;
            --inp-bg: #0f172a; --inp-brd: #334155; --tab-bg: #334155; --tab-txt: #cbd5e1;
            --tab-act: #3b82f6; --btn-main: #059669; --ocr-bg: #0f172a; --ocr-txt: #e2e8f0;
        }
        body { font-family: Tahoma, Arial, sans-serif; background: var(--bg-body); margin: 0; padding: 12px; color: var(--text-main); transition: 0.25s; }
        .container { max-width: 650px; margin: auto; background: var(--bg-card); padding: 18px; border-radius: 16px; box-shadow: 0 6px 20px rgba(0,0,0,0.08); }
        .lang-bar { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 6px; margin-bottom: 10px; }
        .lang-bar a { text-decoration: none; padding: 5px 10px; border-radius: 6px; font-size: 12px; font-weight: bold; background: #e5e7eb; color: #374151; }
        .lang-bar a.active { background: #1e3a8a; color: #fff; }
        .header { background: var(--hdr-bg); color: #fff; padding: 16px; border-radius: 12px; text-align: center; margin-bottom: 14px; }
        .header h2 { margin: 0; font-size: 20px; }
        .header p { margin: 5px 0 0; font-size: 13px; color: var(--hdr-sub); }
        .ref-banner { background: var(--inp-bg); border: 1px solid var(--inp-brd); border-radius: 10px; padding: 10px 12px; margin-bottom: 14px; font-size: 12px; display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 8px; }
        .tabs { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 15px; border-bottom: 2px solid #e5e7eb; padding-bottom: 8px; }
        .tab-btn { flex: 1 1 30%; min-width: 95px; padding: 9px 6px; border: none; border-radius: 8px; background: var(--tab-bg); font-weight: bold; font-size: 12px; cursor: pointer; color: var(--tab-txt); text-align: center; }
        .tab-btn.active { background: var(--tab-act); color: #fff; }
        .tab-content { display: none; }
        .tab-content.active { display: block; }
        label { display: block; font-weight: bold; margin: 10px 0 4px; font-size: 13px; color: var(--text-lbl); }
        input, textarea, select { width: 100%; padding: 10px; border: 1px solid var(--inp-brd); border-radius: 8px; box-sizing: border-box; font-size: 14px; background: var(--inp-bg); color: var(--text-main); }
        .row { display: flex; gap: 10px; }
        .row div { flex: 1; }
        .ocr-btns { display: flex; gap: 10px; margin-top: 6px; }
        .ocr-btn { flex: 1; padding: 12px 8px; background: var(--ocr-bg); border: 2px dashed #94a3b8; border-radius: 8px; text-align: center; cursor: pointer; font-weight: bold; color: var(--ocr-txt); font-size: 13px; margin: 0; }
        .ocr-status { margin-top: 8px; font-size: 13px; font-weight: bold; color: #2563eb; display: none; }
        .submit-btn { width: 100%; padding: 14px; background: var(--btn-main); color: #fff; border: none; border-radius: 10px; font-size: 16px; font-weight: bold; margin-top: 16px; cursor: pointer; }
        .dl-btn { display: inline-block; padding: 8px 14px; background: #2563eb; color: #fff; text-decoration: none; border-radius: 6px; font-size: 13px; font-weight: bold; margin-top: 6px; }
        .paywall { background: #fef2f2; border: 2px solid #ef4444; padding: 15px; border-radius: 10px; text-align: center; }
        .iban { background: #fff; color: #111827; padding: 10px; border-radius: 6px; font-family: monospace; font-size: 14px; border: 1px dashed #ef4444; margin: 10px 0; direction: ltr; }
        .result-box { margin-top: 20px; border-top: 2px solid #e5e7eb; padding-top: 15px; }
        img { width: 100%; border-radius: 8px; margin-top: 8px; border: 1px solid #d1d5db; }
        .error { background: #fee2e2; color: #991b1b; padding: 10px; border-radius: 8px; margin-top: 10px; font-size: 14px; }
    </style>
    <script>
        let angle3D = 35;
        function rot3D(deg) { angle3D += deg; draw3D(); }

        const TPL_PHOTOS = {
            wardrobe2: "https://images.unsplash.com/photo-1595428774223-ef52624120d2?w=500&q=80",
            wardrobe3: "https://images.unsplash.com/photo-1558997519-83ea9252edf8?w=500&q=80",
            wardrobe_slide: "https://images.unsplash.com/photo-1595428774223-ef52624120d2?w=500&q=80",
            shoe_cab: "https://images.unsplash.com/photo-1595428774223-ef52624120d2?w=500&q=80",
            bookcase: "https://images.unsplash.com/photo-1594620302200-9a762244a156?w=500&q=80",
            kit_base: "https://images.unsplash.com/photo-1556911220-bff31c812dba?w=500&q=80",
            kit_wall: "https://images.unsplash.com/photo-1556911220-bff31c812dba?w=500&q=80",
            kit_drawers: "https://images.unsplash.com/photo-1556911220-bff31c812dba?w=500&q=80",
            kit_tall: "https://images.unsplash.com/photo-1556911220-bff31c812dba?w=500&q=80",
            nightstand: "https://images.unsplash.com/photo-1532372320572-cda25653a26d?w=500&q=80",
            chiffonier: "https://images.unsplash.com/photo-1595428774223-ef52624120d2?w=500&q=80",
            dresser: "https://images.unsplash.com/photo-1595428774223-ef52624120d2?w=500&q=80",
            bed_single: "https://images.unsplash.com/photo-1505693416388-ac5ce068fe85?w=500&q=80",
            bed_double: "https://images.unsplash.com/photo-1505693416388-ac5ce068fe85?w=500&q=80",
            table_dining: "https://images.unsplash.com/photo-1577140917170-285929fb55b7?w=500&q=80",
            table_coffee: "https://images.unsplash.com/photo-1533090481720-856c6e3c1fdc?w=500&q=80",
            desk_office: "https://images.unsplash.com/photo-1518455027359-f3f8164ba6bd?w=500&q=80",
            tv_unit: "https://images.unsplash.com/photo-1593359677879-a4bb92f829d1?w=500&q=80",
            chair_simple: "https://images.unsplash.com/photo-1503602642458-232111445657?w=500&q=80",
            bench_storage: "https://images.unsplash.com/photo-1503602642458-232111445657?w=500&q=80",
            storage_box: "https://images.unsplash.com/photo-1595428774223-ef52624120d2?w=500&q=80"
        };
        const TPL_DEFAULTS = {
            wardrobe2: [2000, 1000, 600], wardrobe3: [2100, 1500, 600], wardrobe_slide: [2200, 1800, 650],
            shoe_cab: [1100, 800, 350], bookcase: [1800, 800, 320],
            kit_base: [720, 800, 560], kit_wall: [720, 800, 320], kit_drawers: [720, 600, 560], kit_tall: [2100, 600, 580],
            nightstand: [500, 450, 400], chiffonier: [900, 800, 450], dresser: [780, 1100, 450],
            bed_single: [400, 950, 1950], bed_double: [400, 1650, 2050],
            table_dining: [750, 1400, 800], table_coffee: [450, 1000, 600], desk_office: [750, 1200, 600],
            tv_unit: [500, 1600, 400], chair_simple: [850, 450, 450], bench_storage: [450, 1000, 400], storage_box: [450, 800, 400]
        };

        function onTplChange() {
            const k = document.getElementById('tpl_select').value;
            const d = TPL_DEFAULTS[k] || [1000, 800, 500];
            document.getElementById('tpl_h').value = d[0];
            document.getElementById('tpl_w').value = d[1];
            document.getElementById('tpl_d').value = d[2];
            const imgEl = document.getElementById('tpl_preview_img');
            if (imgEl && TPL_PHOTOS[k]) imgEl.src = TPL_PHOTOS[k];
            draw3D();
        }

        function proj3D(x, y, z, rad, cx, cy, sc) {
            const rx = x * Math.cos(rad) - z * Math.sin(rad);
            const rz = x * Math.sin(rad) + z * Math.cos(rad);
            return [cx + rx * sc, cy - y * sc + rz * 0.38 * sc];
        }

        function draw3D() {
            const c = document.getElementById('canvas3d');
            if (!c) return;
            const ctx = c.getContext('2d');
            ctx.clearRect(0, 0, c.width, c.height);
            const H = parseFloat(document.getElementById('tpl_h').value) || 1000;
            const W = parseFloat(document.getElementById('tpl_w').value) || 800;
            const D = parseFloat(document.getElementById('tpl_d').value) || 500;
            const maxDim = Math.max(H, W, D, 1);
            const sc = 135 / maxDim;
            const rad = angle3D * Math.PI / 180;
            const cx = c.width / 2, cy = c.height / 2 + (H * sc) * 0.35;

            const pts = [
                [-W/2, 0, -D/2], [W/2, 0, -D/2], [W/2, H, -D/2], [-W/2, H, -D/2],
                [-W/2, 0,  D/2], [W/2, 0,  D/2], [W/2, H,  D/2], [-W/2, H,  D/2]
            ].map(p => proj3D(p[0], p[1], p[2], rad, cx, cy, sc));

            ctx.strokeStyle = '#2563eb';
            ctx.lineWidth = 2;
            const edges = [[0,1],[1,2],[2,3],[3,0],[4,5],[5,6],[6,7],[7,4],[0,4],[1,5],[2,6],[3,7]];
            edges.forEach(e => {
                ctx.beginPath(); ctx.moveTo(pts[e[0]][0], pts[e[0]][1]); ctx.lineTo(pts[e[1]][0], pts[e[1]][1]); ctx.stroke();
            });
            ctx.fillStyle = '#64748b';
            ctx.font = 'bold 12px Tahoma';
            ctx.fillText(`${W} × ${H} × ${D} mm`, 10, 18);
        }

        function applyTemplate() {
            const k = document.getElementById('tpl_select').value;
            const H = parseInt(document.getElementById('tpl_h').value) || 1000;
            const W = parseInt(document.getElementById('tpl_w').value) || 800;
            const D = parseInt(document.getElementById('tpl_d').value) || 500;
            const T = 18;
            const iw = W - 2 * T;
            let lines = [];
            if (k === 'wardrobe2' || k === 'kit_base' || k === 'kit_wall' || k === 'shoe_cab') {
                lines = [`${H} ${D} 2 1`, `${iw} ${D} 2 1`, `${iw} ${D-20} 2 1`, `${H-4} ${Math.floor(W/2)-3} 2 4`];
            } else if (k === 'wardrobe3' || k === 'wardrobe_slide') {
                lines = [`${H} ${D} 2 1`, `${iw} ${D} 2 1`, `${H-2*T} ${D-20} 1 1`, `${Math.floor(iw/2)} ${D-20} 4 1`, `${H-4} ${Math.floor(W/3)-3} 3 4`];
            } else if (k === 'bookcase') {
                lines = [`${H} ${D} 2 1`, `${iw} ${D} 5 1`];
            } else if (k === 'nightstand' || k === 'chiffonier' || k === 'kit_drawers') {
                const dc = k === 'nightstand' ? 2 : (k === 'kit_drawers' ? 3 : 4);
                const dh = Math.floor((H - 2*T) / dc) - 4;
                lines = [`${H} ${D} 2 1`, `${iw} ${D} 2 1`, `${dh} ${W-4} ${dc} 4`, `${D-50} 140 ${dc*2} 1`, `${iw-60} 140 ${dc*2} 1`];
            } else if (k.includes('table') || k === 'desk_office') {
                lines = [`${W} ${D} 1 4`, `${H-T} ${D-40} 2 2`, `${W-100} 120 2 1`];
            } else if (k === 'storage_box' || k === 'bench_storage') {
                lines = [`${W} ${D} 2 4`, `${H-2*T} ${W} 2 2`, `${H-2*T} ${D-2*T} 2 2`];
            } else {
                lines = [`${H} ${D} 2 1`, `${iw} ${D} 2 1`, `${iw} ${H-2*T} 1 0`];
            }
            const box = document.getElementById('pieces_box');
            box.value = (box.value.trim() ? box.value.trim() + String.fromCharCode(10) : '') + lines.join(String.fromCharCode(10));
            openTab('tab1', document.querySelector('.tab-btn'));
        }
        window.addEventListener('DOMContentLoaded', () => { setTimeout(draw3D, 200); });

        function showKartela(type) {
            document.getElementById('kar_colors_grid').style.display = type === 'colors' ? 'grid' : 'none';
            document.getElementById('kar_cnc_grid').style.display = type === 'cnc' ? 'grid' : 'none';
        }

        function initKartela() {
            const cGrid = document.getElementById('kar_colors_grid');
            const cncGrid = document.getElementById('kar_cnc_grid');
            if (!cGrid || !cncGrid || cGrid.children.length > 0) return;
            const boardTypes = ['MDF 18mm', 'Suntalam 18mm', 'High Gloss', 'Akrilik', 'Lak MDF'];
            const colorNamesMap = {
                ar: ['أبيض ثلجي', 'كريمي', 'بيج رملي', 'رمادي فاتح', 'أنثراسيت', 'أسود مطفي', 'جوز تركي', 'بلوط طبيعي', 'صنوبر', 'سنديان', 'ماهوجني', 'تييك', 'أزرق بترولي', 'أخضر زيتوني', 'تراكوتا'],
                tr: ['Kar Beyazı', 'Krem', 'Kum Beji', 'Açık Gri', 'Antrasit', 'Mat Siyah', 'Türk Cevizi', 'Doğal Meşe', 'Çam', 'Meşe', 'Maun', 'Tik', 'Petrol Mavisi', 'Zeytin Yeşili', 'Terracotta'],
                en: ['Snow White', 'Cream', 'Sand Beige', 'Light Grey', 'Anthracite', 'Matte Black', 'Turkish Walnut', 'Natural Oak', 'Pine', 'Oak', 'Mahogany', 'Teak', 'Petrol Blue', 'Olive Green', 'Terracotta']
            };
            const colorNames = colorNamesMap['{{ lang }}'] || colorNamesMap['ar'];
            let cHtml = '';
            for (let i = 0; i < 75; i++) {
                const hue = (i * 29) % 360;
                const sat = (i % 5 === 0) ? 8 : (35 + (i % 4) * 15);
                const lig = 22 + ((i * 7) % 65);
                const bg = `hsl(${hue}, ${sat}%, ${lig}%)`;
                const bType = boardTypes[i % boardTypes.length];
                const cName = colorNames[i % colorNames.length] + ' #' + (i + 1);
                cHtml += `<div onclick="showToast('{{ t['js_picked'] }} ${cName} (${bType})')" style="cursor:pointer; background:var(--inp-bg); border:1px solid var(--inp-brd); border-radius:8px; padding:6px; text-align:center;">
                    <div style="height:46px; border-radius:6px; background:${bg}; border:1px solid rgba(0,0,0,0.15);"></div>
                    <div style="font-size:10px; font-weight:bold; margin-top:5px; line-height:1.2;">${cName}</div>
                    <div style="font-size:9px; color:#64748b;">${bType}</div>
                </div>`;
            }
            cGrid.innerHTML = cHtml;

            let cncHtml = '';
            for (let i = 1; i <= 75; i++) {
                const mode = i % 6;
                let inner = '';
                if (mode === 0) inner = `<rect x="12" y="12" width="56" height="86" fill="none" stroke="#8d6e63" stroke-width="2"/><rect x="20" y="20" width="40" height="70" fill="none" stroke="#8d6e63" stroke-width="1.5"/>`;
                else if (mode === 1) inner = `<path d="M14,98 L14,35 Q40,10 66,35 L66,98 Z" fill="none" stroke="#8d6e63" stroke-width="2"/>`;
                else if (mode === 2) inner = `<line x1="15" y1="22" x2="65" y2="22" stroke="#8d6e63" stroke-width="2"/><line x1="15" y1="42" x2="65" y2="42" stroke="#8d6e63" stroke-width="2"/><line x1="15" y1="62" x2="65" y2="62" stroke="#8d6e63" stroke-width="2"/><line x1="15" y1="82" x2="65" y2="82" stroke="#8d6e63" stroke-width="2"/>`;
                else if (mode === 3) inner = `<polygon points="40,15 65,55 40,95 15,55" fill="none" stroke="#8d6e63" stroke-width="2"/>`;
                else if (mode === 4) inner = `<path d="M12,30 Q40,15 68,30 M12,55 Q40,40 68,55 M12,80 Q40,65 68,80" fill="none" stroke="#8d6e63" stroke-width="2"/>`;
                else inner = `<rect x="14" y="14" width="22" height="36" fill="none" stroke="#8d6e63" stroke-width="1.8"/><rect x="44" y="14" width="22" height="36" fill="none" stroke="#8d6e63" stroke-width="1.8"/><rect x="14" y="58" width="52" height="36" fill="none" stroke="#8d6e63" stroke-width="1.8"/>`;

                cncHtml += `<div onclick="showToast('CNC-${i} — {{ t['js_cnc_ready'] }}')" style="cursor:pointer; background:var(--inp-bg); border:1px solid var(--inp-brd); border-radius:8px; padding:6px; text-align:center;">
                    <svg viewBox="0 0 80 110" style="width:100%; height:75px; background:#faf6f0; border-radius:4px; border:1px solid #d7ccc8;">
                        <rect x="4" y="4" width="72" height="102" fill="none" stroke="#5d4037" stroke-width="2"/>
                        ${inner}
                    </svg>
                    <div style="font-size:10px; font-weight:bold; margin-top:4px;">CNC-${i}</div>
                </div>`;
            }
            cncGrid.innerHTML = cncHtml;
        }
        window.addEventListener('DOMContentLoaded', () => { setTimeout(initKartela, 300); });

        function toggleEdgeOpts() {
            const b = document.getElementById('edge_opts_box');
            b.style.display = b.style.display === 'none' ? 'block' : 'none';
        }
        function setQuickEdge(mode) {
            document.getElementById('ed_l1').checked = (mode === 'L2W2' || mode === 'L1');
            document.getElementById('ed_l2').checked = (mode === 'L2W2');
            document.getElementById('ed_w1').checked = (mode === 'L2W2' || mode === 'W1');
            document.getElementById('ed_w2').checked = (mode === 'L2W2');
        }
        function addQuickPiece() {
            const l = document.getElementById('qp_l').value.trim();
            const w = document.getElementById('qp_w').value.trim();
            const q = document.getElementById('qp_q').value.trim() || '1';
            if (!l || !w) { showToast('{{ t['js_enter_lw'] }}'); return; }
            const lc = (document.getElementById('ed_l1').checked ? 1 : 0) + (document.getElementById('ed_l2').checked ? 1 : 0);
            const wc = (document.getElementById('ed_w1').checked ? 1 : 0) + (document.getElementById('ed_w2').checked ? 1 : 0);
            let ed = '0';
            if (lc || wc) ed = (lc ? 'L' + lc : '') + (wc ? 'W' + wc : '');
            const box = document.getElementById('pieces_box');
            box.value = (box.value.trim() ? box.value.trim() + String.fromCharCode(10) : '') + `${l} ${w} ${q} ${ed}`;
            document.getElementById('qp_l').value = '';
            document.getElementById('qp_w').value = '';
        }

        function copyRefLink(link) {
            if (navigator.clipboard) navigator.clipboard.writeText(link).catch(()=>{});
            showToast('🔗 ' + link);
        }

        function showToast(msg) {
            let t = document.getElementById('aq_toast');
            if (!t) {
                t = document.createElement('div');
                t.id = 'aq_toast';
                t.style.cssText = 'position:fixed; bottom:20px; left:50%; transform:translateX(-50%); background:#1e293b; color:#fff; padding:10px 18px; border-radius:8px; font-size:13px; font-weight:bold; z-index:9999; box-shadow:0 4px 12px rgba(0,0,0,0.25); display:none; text-align:center; max-width:90%;';
                document.body.appendChild(t);
            }
            t.innerText = msg;
            t.style.display = 'block';
            clearTimeout(window._aqToastTimer);
            window._aqToastTimer = setTimeout(() => { t.style.display = 'none'; }, 3000);
        }

        function setTheme(t) {
            document.body.className = t ? ('theme-' + t) : '';
            localStorage.setItem('aq_theme', t);
        }
        window.addEventListener('DOMContentLoaded', () => {
            const saved = localStorage.getItem('aq_theme') || '';
            if (saved) document.body.className = 'theme-' + saved;
        });

        function openTab(id, btn) {
            document.querySelectorAll('.tab-content').forEach(el => el.classList.remove('active'));
            document.querySelectorAll('.tab-btn').forEach(el => el.classList.remove('active'));
            document.getElementById(id).classList.add('active');
            btn.classList.add('active');
        }

        async function instantOCR(input) {
            if (!input.files || !input.files[0]) return;
            const status = document.getElementById('ocr_status');
            const box = document.getElementById('pieces_box');
            status.style.display = 'block';
            status.style.color = '#2563eb';
            status.innerText = "{{ t['reading'] }}";
            const fd = new FormData();
            fd.append('order_img', input.files[0]);
            try {
                const res = await fetch('/ocr', { method: 'POST', body: fd });
                const data = await res.json();
                if (data.ok) {
                    box.value = data.text;
                    status.style.color = '#059669';
                    status.innerText = "✅ " + input.files[0].name;
                } else {
                    status.style.color = '#dc2626';
                    status.innerText = "❌ " + data.error;
                }
            } catch (e) {
                status.style.color = '#dc2626';
                status.innerText = "{{ t['js_conn_err'] }}";
            }
        }
    </script>
</head>
<body>
<div class="container">
    <div class="lang-bar">
        <div style="display:flex; gap:5px;">
            <button type="button" onclick="setTheme('')" style="padding:5px 9px; border:none; border-radius:6px; cursor:pointer; font-size:12px; background:#2563eb; color:#fff;">{{ t['th_blue'] }}</button>
            <button type="button" onclick="setTheme('wood')" style="padding:5px 9px; border:none; border-radius:6px; cursor:pointer; font-size:12px; background:#8d6e63; color:#fff;">{{ t['th_wood'] }}</button>
            <button type="button" onclick="setTheme('dark')" style="padding:5px 9px; border:none; border-radius:6px; cursor:pointer; font-size:12px; background:#1e293b; color:#fff;">{{ t['th_dark'] }}</button>
        </div>
        <div style="display:flex; gap:5px;">
            <a href="/?lang=ar" class="{{ 'active' if lang=='ar' else '' }}">🇸🇦 العربية</a>
            <a href="/?lang=tr" class="{{ 'active' if lang=='tr' else '' }}">🇹🇷 Türkçe</a>
            <a href="/?lang=en" class="{{ 'active' if lang=='en' else '' }}">🇬🇧 English</a>
        </div>
    </div>

    <div class="header">
        <h2>🪵 {{ t['title'] }}</h2>
        <p>{{ t['sub'] }}</p>
        {% if is_pro %}
        <div style="margin-top:10px; padding:8px 14px; border-radius:20px; display:inline-block; font-size:13px; font-weight:bold; {% if sub_tier=='ultra' %}background:linear-gradient(135deg,#f59e0b,#d97706); color:#fff;{% elif sub_tier=='promax' %}background:linear-gradient(135deg,#8b5cf6,#6d28d9); color:#fff;{% else %}background:linear-gradient(135deg,#10b981,#059669); color:#fff;{% endif %}">
            {% if sub_tier=='ultra' %}{{ t['badge_ultra'] }}{% elif sub_tier=='promax' %}{{ t['badge_promax'] }}{% else %}{{ t['badge_pro'] }}{% endif %}
        </div>
        {% if sub_remaining_text %}
        <div style="margin-top:8px; font-size:12px; opacity:0.95;">
            ⏳ المتبقي في اشتراكك: <b>{{ sub_remaining_text }}</b>
        </div>
        {% endif %}
        {% else %}
        <div style="margin-top:8px; font-size:12px; opacity:0.95;">
            ⏳ التجربة / الصلاحية المتبقية: <b>{{ trial_hours }} ساعة و {{ trial_mins }} دقيقة</b>
        </div>
        {% endif %}
    </div>

    <div class="ref-banner">
        <div>🎁 الدعوات: <b>{{ ref_count }} / 5</b> (كل 5 دعوات = <b>3 أيام مجانية</b>)</div>
        <button type="button" onclick="copyRefLink('{{ ref_link }}')" style="padding:5px 10px; border:none; border-radius:6px; background:#2563eb; color:#fff; font-weight:bold; cursor:pointer; font-size:12px;">📋 نسخ رابط الدعوة ({{ ref_code }})</button>
    </div>

    {% if paywall %}
    <div class="paywall">
        <h3>{{ t['pay_title'] }}</h3>
        <p>{{ t['pay_desc'] }}</p>
        <p style="font-size:12px; font-weight:bold;">🎁 دعواتك الحالية: {{ ref_count }} / 5 — رابطك: <code>{{ ref_link }}</code></p>
        <div style="display:flex; flex-direction:column; gap:8px; margin:12px 0; text-align:{{ 'right' if lang=='ar' else 'left' }};">
            <div style="background:#fff; color:#111827; padding:10px; border-radius:8px; border:1px solid #cbd5e1;">
                <b>{{ t['tier_pro'] }}</b><br><span style="font-size:12px; color:#475569;">{{ t['tier_pro_d'] }}</span>
            </div>
            <div style="background:#fff; color:#111827; padding:10px; border-radius:8px; border:2px solid #2563eb;">
                <b>{{ t['tier_max'] }}</b><br><span style="font-size:12px; color:#475569;">{{ t['tier_max_d'] }}</span>
            </div>
            <div style="background:#fff; color:#111827; padding:10px; border-radius:8px; border:2px solid #b45309;">
                <b>{{ t['tier_ult'] }}</b><br><span style="font-size:12px; color:#475569;">{{ t['tier_ult_d'] }}</span>
            </div>
        </div>
        <div class="iban">{{ iban }}</div>
        <form method="POST">
            <input type="text" name="unlock_code" placeholder="{{ t['pay_ph'] }}" required>
            <button type="submit" class="submit-btn">{{ t['pay_btn'] }}</button>
        </form>
    </div>
    {% else %}
    <div class="tabs">
        <button type="button" class="tab-btn active" onclick="openTab('tab1', this)">{{ t['tab_cut'] }}</button>
        <button type="button" class="tab-btn" onclick="openTab('tab2', this)">{{ t['tab_set'] }}</button>
        <button type="button" class="tab-btn" onclick="openTab('tab3', this)">{{ t['tab_acc'] }}</button>
        <button type="button" class="tab-btn" onclick="openTab('tab4', this)">{{ t['tab_tpl'] }}</button>
        {% if is_admin_web %}<button type="button" class="tab-btn" onclick="openTab('tab5', this)">{{ t['tab_admin'] }}</button>{% endif %}
        <button type="button" class="tab-btn" onclick="openTab('tab6', this)">{{ t['tab_kar'] }}</button>
    </div>

    <form method="POST" enctype="multipart/form-data">
        <div id="tab1" class="tab-content active">
            <label>{{ t['mat_lbl'] }}</label>
            <select name="material">
                <option value="MDF 18mm">MDF 18mm</option>
                <option value="Suntalam 18mm">Suntalam 18mm</option>
                <option value="MDF 8mm (Arkalik)">MDF 8mm (Arkalık)</option>
                <option value="Kontraplak">Kontraplak</option>
            </select>
            <div class="row">
                <div><label>{{ t['sw_lbl'] }}</label><input type="text" inputmode="numeric" dir="ltr" lang="en" name="sw" value="{{ sw }}"></div>
                <div><label>{{ t['sh_lbl'] }}</label><input type="text" inputmode="numeric" dir="ltr" lang="en" name="sh" value="{{ sh }}"></div>
            </div>
            <div class="row">
                <div><label>{{ t['kerf_lbl'] }}</label><input type="text" inputmode="numeric" dir="ltr" lang="en" name="kerf" value="{{ kerf }}"></div>
                <div>
                    <label>{{ t['rot_lbl'] }}</label>
                    <select name="rotate">
                        <option value="1" selected>{{ t['yes'] }}</option>
                        <option value="0">{{ t['no'] }}</option>
                    </select>
                </div>
            </div>

            <div style="background:var(--inp-bg); border:1px solid var(--inp-brd); border-radius:10px; padding:10px; margin:10px 0;">
                <div style="font-weight:bold; font-size:12px; margin-bottom:6px; color:var(--text-lbl);">{{ t['qa_title'] }}</div>
                <div class="row" style="gap:6px;">
                    <div><input type="number" id="qp_l" placeholder="{{ t['qa_l'] }}" dir="ltr"></div>
                    <div><input type="number" id="qp_w" placeholder="{{ t['qa_w'] }}" dir="ltr"></div>
                    <div><input type="number" id="qp_q" placeholder="{{ t['qa_q'] }}" value="1" dir="ltr"></div>
                </div>
                <div style="margin-top:8px;">
                    <button type="button" onclick="toggleEdgeOpts()" style="width:100%; padding:8px; background:#e2e8f0; color:#1e293b; border:1px solid #94a3b8; border-radius:6px; font-weight:bold; cursor:pointer; font-size:12px;">{{ t['qa_edge_btn'] }}</button>
                    <div id="edge_opts_box" style="display:none; margin-top:6px; padding:8px; background:var(--bg-card); border:1px solid var(--inp-brd); border-radius:8px; font-size:12px;">
                        <div style="display:flex; gap:6px; flex-wrap:wrap; margin-bottom:6px;">
                            <button type="button" onclick="setQuickEdge('L2W2')" style="flex:1; padding:6px; border:1px solid #2563eb; background:#eff6ff; color:#1e3a8a; border-radius:6px; cursor:pointer; font-weight:bold;">{{ t['qa_e_all'] }}</button>
                            <button type="button" onclick="setQuickEdge('L1')" style="flex:1; padding:6px; border:1px solid #2563eb; background:#eff6ff; color:#1e3a8a; border-radius:6px; cursor:pointer; font-weight:bold;">{{ t['qa_e_l1'] }}</button>
                            <button type="button" onclick="setQuickEdge('W1')" style="flex:1; padding:6px; border:1px solid #2563eb; background:#eff6ff; color:#1e3a8a; border-radius:6px; cursor:pointer; font-weight:bold;">{{ t['qa_e_w1'] }}</button>
                        </div>
                        <div style="display:flex; gap:10px; justify-content:space-around;">
                            <label style="display:flex; align-items:center; gap:4px; margin:0; font-weight:normal;"><input type="checkbox" id="ed_l1" style="width:auto;"> {{ t['qa_cb_l1'] }}</label>
                            <label style="display:flex; align-items:center; gap:4px; margin:0; font-weight:normal;"><input type="checkbox" id="ed_l2" style="width:auto;"> {{ t['qa_cb_l2'] }}</label>
                            <label style="display:flex; align-items:center; gap:4px; margin:0; font-weight:normal;"><input type="checkbox" id="ed_w1" style="width:auto;"> {{ t['qa_cb_w1'] }}</label>
                            <label style="display:flex; align-items:center; gap:4px; margin:0; font-weight:normal;"><input type="checkbox" id="ed_w2" style="width:auto;"> {{ t['qa_cb_w2'] }}</label>
                        </div>
                    </div>
                </div>
                <button type="button" onclick="addQuickPiece()" style="width:100%; margin-top:8px; padding:9px; background:#2563eb; color:#fff; border:none; border-radius:8px; font-weight:bold; cursor:pointer; font-size:13px;">{{ t['qa_add_btn'] }}</button>
            </div>

            <label>{{ t['pieces_lbl'] }}</label>
            <textarea id="pieces_box" name="pieces" rows="5" dir="ltr" lang="en" placeholder="{{ t['pieces_ph'] }}">{{ pieces_text }}</textarea>
            <div style="margin:6px 0; font-size:12px; color:#64748b;">{{ t['tip_grain']|safe }}</div>

            <div><label>{{ t['cust_lbl'] }}</label><input type="text" name="cust_name" value="{{ cust_name }}" placeholder="{{ t['cust_ph'] }}"></div>
            <label>{{ t['ocr_lbl'] }}</label>
            <div class="ocr-btns">
                <label for="cam_upload" class="ocr-btn">{{ t['cam_btn'] }}</label>
                <label for="gal_upload" class="ocr-btn">{{ t['gal_btn'] }}</label>
            </div>
            <input type="file" id="cam_upload" accept="image/*" capture="environment" style="display:none;" onchange="instantOCR(this)">
            <input type="file" id="gal_upload" accept="image/*" style="display:none;" onchange="instantOCR(this)">
            <div id="ocr_status" class="ocr-status"></div>
        </div>

        <div id="tab2" class="tab-content">
            <div class="row">
                <div>
                    <label>{{ t['curr_lbl'] }}</label>
                    <select name="currency">
                        <option value="TL">TL (₺)</option>
                        <option value="USD">USD ($)</option>
                        <option value="EUR">EUR (€)</option>
                    </select>
                </div>
                <div><label>{{ t['margin'] }}</label><input type="text" inputmode="numeric" dir="ltr" lang="en" name="margin" value="20"></div>
            </div>
            <div class="row">
                <div><label>{{ t['rate_usd'] }}</label><input type="text" inputmode="decimal" dir="ltr" lang="en" name="rate_usd" value="35.0"></div>
                <div><label>{{ t['rate_eur'] }}</label><input type="text" inputmode="decimal" dir="ltr" lang="en" name="rate_eur" value="38.0"></div>
            </div>
            <div class="row">
                <div><label>{{ t['p_sheet'] }}</label><input type="text" inputmode="numeric" dir="ltr" lang="en" name="p_sheet" value="650"></div>
                <div><label>{{ t['p_pvc'] }}</label><input type="text" inputmode="numeric" dir="ltr" lang="en" name="p_pvc" value="12"></div>
                <div><label>{{ t['p_pvc2'] }}</label><input type="text" inputmode="numeric" dir="ltr" lang="en" name="p_pvc2" value="25"></div>
            </div>
            <label>{{ t['p_cut'] }}</label><input type="text" inputmode="numeric" dir="ltr" lang="en" name="p_cut" value="100">
            <hr style="margin:14px 0; border:0; border-top:1px solid var(--inp-brd);">
            <div class="row">
                <div><label>{{ t['ws_name_lbl'] }}</label><input type="text" name="ws_name" value="{{ ws_name }}"></div>
                <div><label>{{ t['ws_phone_lbl'] }}</label><input type="text" dir="ltr" name="ws_phone" value="{{ ws_phone }}"></div>
            </div>
            <label>{{ t['inv_mode_lbl'] }}</label>
            <select name="inv_mode">
                <option value="workshop" {{ 'selected' if inv_mode=='workshop' else '' }}>{{ t['inv_mode_ws'] }}</option>
                <option value="customer" {{ 'selected' if inv_mode=='customer' else '' }}>{{ t['inv_mode_cust'] }}</option>
            </select>
        </div>

        <div id="tab3" class="tab-content">
            <div class="row">
                <div><label>{{ t['acc_hinge'] }}</label><input type="text" inputmode="numeric" dir="ltr" lang="en" name="h_qty" value="0"></div>
                <div><label>{{ t['acc_hinge_p'] }}</label><input type="text" inputmode="numeric" dir="ltr" lang="en" name="h_price" value="25"></div>
            </div>
            <div class="row">
                <div><label>{{ t['acc_rail'] }}</label><input type="text" inputmode="numeric" dir="ltr" lang="en" name="r_qty" value="0"></div>
                <div><label>{{ t['acc_rail_p'] }}</label><input type="text" inputmode="numeric" dir="ltr" lang="en" name="r_price" value="120"></div>
            </div>
            <div class="row">
                <div><label>{{ t['acc_handle'] }}</label><input type="text" inputmode="numeric" dir="ltr" lang="en" name="k_qty" value="0"></div>
                <div><label>{{ t['acc_handle_p'] }}</label><input type="text" inputmode="numeric" dir="ltr" lang="en" name="k_price" value="40"></div>
            </div>
        </div>

        <div id="tab4" class="tab-content">
            <label>{{ t['tpl_choose'] }}</label>
            <select id="tpl_select" onchange="onTplChange()">
                <optgroup label="{{ t['tpl_grp_ward'] }}">
                    <option value="wardrobe2">{{ t['tpl_wardrobe2'] }}</option>
                    <option value="wardrobe3">{{ t['tpl_wardrobe3'] }}</option>
                    <option value="wardrobe_slide">{{ t['tpl_wardrobe_slide'] }}</option>
                    <option value="shoe_cab">{{ t['tpl_shoe_cab'] }}</option>
                    <option value="bookcase">{{ t['tpl_bookcase'] }}</option>
                </optgroup>
                <optgroup label="{{ t['tpl_grp_kit'] }}">
                    <option value="kit_base">{{ t['tpl_kit_base'] }}</option>
                    <option value="kit_wall">{{ t['tpl_kit_wall'] }}</option>
                    <option value="kit_drawers">{{ t['tpl_kit_drawers'] }}</option>
                    <option value="kit_tall">{{ t['tpl_kit_tall'] }}</option>
                </optgroup>
                <optgroup label="{{ t['tpl_grp_bed'] }}">
                    <option value="nightstand">{{ t['tpl_nightstand'] }}</option>
                    <option value="chiffonier">{{ t['tpl_chiffonier'] }}</option>
                    <option value="dresser">{{ t['tpl_dresser'] }}</option>
                    <option value="bed_single">{{ t['tpl_bed_single'] }}</option>
                    <option value="bed_double">{{ t['tpl_bed_double'] }}</option>
                </optgroup>
                <optgroup label="{{ t['tpl_grp_tbl'] }}">
                    <option value="table_dining">{{ t['tpl_table_dining'] }}</option>
                    <option value="table_coffee">{{ t['tpl_table_coffee'] }}</option>
                    <option value="desk_office">{{ t['tpl_desk_office'] }}</option>
                    <option value="tv_unit">{{ t['tpl_tv_unit'] }}</option>
                    <option value="chair_simple">{{ t['tpl_chair_simple'] }}</option>
                    <option value="bench_storage">{{ t['tpl_bench_storage'] }}</option>
                    <option value="storage_box">{{ t['tpl_storage_box'] }}</option>
                </optgroup>
            </select>
            <div class="row">
                <div><label>{{ t['tpl_h'] }}</label><input type="number" id="tpl_h" value="2000" oninput="draw3D()"></div>
                <div><label>{{ t['tpl_w'] }}</label><input type="number" id="tpl_w" value="1000" oninput="draw3D()"></div>
                <div><label>{{ t['tpl_d'] }}</label><input type="number" id="tpl_d" value="600" oninput="draw3D()"></div>
            </div>
            <div style="text-align:center; margin:10px 0;">
                <img id="tpl_preview_img" src="https://images.unsplash.com/photo-1595428774223-ef52624120d2?w=500&q=80" style="max-height:170px; width:auto; max-width:100%; object-fit:cover; border-radius:10px; border:1px solid var(--inp-brd);" alt="3D">
            </div>
            <div style="text-align:center; margin:12px 0; background:var(--inp-bg); border:1px solid var(--inp-brd); border-radius:10px; padding:10px;">
                <canvas id="canvas3d" width="320" height="220" style="max-width:100%;"></canvas>
                <div style="display:flex; justify-content:center; gap:10px; margin-top:8px;">
                    <button type="button" onclick="rot3D(-15)" style="padding:6px 14px; border:none; border-radius:6px; background:#2563eb; color:#fff; cursor:pointer; font-weight:bold;">{{ t['tpl_rot_r'] }}</button>
                    <button type="button" onclick="rot3D(15)" style="padding:6px 14px; border:none; border-radius:6px; background:#2563eb; color:#fff; cursor:pointer; font-weight:bold;">{{ t['tpl_rot_l'] }}</button>
                </div>
            </div>
            <button type="button" onclick="applyTemplate()" style="width:100%; padding:12px; background:#f59e0b; color:#fff; border:none; border-radius:8px; font-weight:bold; font-size:15px; cursor:pointer;">{{ t['tpl_apply_btn'] }}</button>
        </div>

        <div id="tab5" class="tab-content">
            {% if is_admin_web %}
            <h4 style="margin:6px 0; color:#1e3a8a;">{{ t['adm_title'] }}</h4>
            <div style="margin-bottom:10px;">
                <a href="/admin/users" target="_blank" class="dl-btn" style="background:#1e3a8a;">👥 فتح صفحة إدارة المستخدمين المستقلة (/admin/users)</a>
            </div>
            <div style="display:flex; gap:6px; margin-bottom:10px;">
                <input type="text" id="ban_code_inp" placeholder="{{ t['adm_ban_ph'] }}" dir="ltr" style="flex:1;">
                <button type="button" onclick="banCodeWeb()" style="background:#dc2626; color:#fff; border:none; border-radius:8px; padding:0 14px; font-weight:bold; cursor:pointer;">{{ t['adm_ban_btn'] }}</button>
            </div>
            <div style="max-height:220px; overflow-y:auto; border:1px solid var(--inp-brd); border-radius:8px; padding:8px; background:var(--inp-bg); font-size:12px;">
                {% for u in web_users %}
                <div style="padding:6px 0; border-bottom:1px dashed var(--inp-brd);">
                    <div>
                        <a href="/admin/user/{{ u.id }}" target="_blank" style="font-weight:bold; color:#2563eb; text-decoration:none;">👤 {{ u.name or u.id }}</a>
                        | <b>📍 {{ t['adm_unknown'] if u.loc == 'غير معروف' else u.loc }}</b> | 🕒 {{ u.time }} | 📣 {{ t['adm_direct'] if u.ref == 'مباشر' else u.ref }}
                    </div>
                    <div style="color:#64748b; font-size:11px;">📱 {{ u.device }} | 🌐 {{ u.ip }} | 🎁 {{ u.ref_count or 0 }}</div>
                </div>
                {% endfor %}
            </div>
            <script>
            async function banCodeWeb() {
                const c = document.getElementById('ban_code_inp').value.trim();
                if (!c) return;
                const r = await fetch('/ban_code_web', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({code:c})});
                const d = await r.json();
                showToast(d.msg);
                document.getElementById('ban_code_inp').value = '';
            }
            </script>
            {% endif %}
        </div>

        <div id="tab6" class="tab-content">
            <div style="display:flex; gap:8px; margin-bottom:12px;">
                <button type="button" onclick="showKartela('colors')" style="flex:1; padding:10px; border:none; border-radius:8px; background:#2563eb; color:#fff; font-weight:bold; cursor:pointer;">{{ t['kar_c_btn'] }}</button>
                <button type="button" onclick="showKartela('cnc')" style="flex:1; padding:10px; border:none; border-radius:8px; background:#b45309; color:#fff; font-weight:bold; cursor:pointer;">{{ t['kar_cnc_btn'] }}</button>
            </div>
            <div id="kar_colors_grid" style="display:grid; grid-template-columns:repeat(auto-fill, minmax(90px, 1fr)); gap:10px; max-height:420px; overflow-y:auto; padding:6px;"></div>
            <div id="kar_cnc_grid" style="display:none; grid-template-columns:repeat(auto-fill, minmax(95px, 1fr)); gap:10px; max-height:420px; overflow-y:auto; padding:6px;"></div>
        </div>

        <button type="submit" class="submit-btn">{{ t['btn_calc'] }}</button>
    </form>
    {% endif %}

    {% if error %}<div class="error">❌ {{ error }}</div>{% endif %}

    {% if invoice %}
    <div class="result-box">
        <h3>{{ t['inv_title'] }}</h3>
        <img src="data:image/png;base64,{{ invoice }}">
        <a href="/download/{{ invoice_id }}" class="dl-btn">{{ t['dl_btn'] }}</a>
        <a href="https://wa.me/?text={{ wa_text }}" target="_blank" class="dl-btn" style="background:#25D366;">{{ t['wa_btn'] }}</a>
        <button type="button" onclick="window.print()" class="dl-btn" style="background:#64748b; border:none; cursor:pointer;">{{ t['print_btn'] }}</button>
        <a href="/saw/{{ order_id }}" target="_blank" class="dl-btn" style="background:#f59e0b;">{{ t['saw_btn'] }}</a>
        <a href="/export_csv/{{ order_id }}" class="dl-btn" style="background:#0f766e;">{{ t['csv_btn'] }}</a>
        <a href="/invoice_pdf/{{ order_id }}" class="dl-btn" style="background:#dc2626;">{{ t['pdf_btn'] }}</a>
        <a href="/etiket/{{ order_id }}" target="_blank" class="dl-btn" style="background:#7c3aed;">{{ t['etiket_btn'] }}</a>

        <h3>{{ t['sheets_title'] }} ({{ sheets_cnt }})</h3>
        {% for s in sheets %}
        <img src="data:image/png;base64,{{ s.b64 }}">
        <a href="/download/{{ s.id }}" class="dl-btn">{{ t['dl_btn'] }} #{{ loop.index }}</a>
        {% endfor %}
    </div>
    {% endif %}
</div>
</body>
</html>
"""

def _tmp_set(prefix, key, val):
    try:
        with open(f"/tmp/aq_{prefix}_{key}.json", "w", encoding="utf-8") as f:
            json.dump(val, f, ensure_ascii=False)
    except Exception:
        pass

def _tmp_get(prefix, key):
    try:
        with open(f"/tmp/aq_{prefix}_{key}.json", "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None

class _TmpDict:
    def __init__(self, prefix):
        self.prefix = prefix
    def __setitem__(self, k, v):
        _tmp_set(self.prefix, k, v)
    def get(self, k, default=None):
        v = _tmp_get(self.prefix, k)
        return v if v is not None else default

IMG_CACHE = _TmpDict("img")

def cache_img(b64_str, fname):
    img_id = "".join(random.choices(string.ascii_lowercase + string.digits, k=10))
    IMG_CACHE[img_id] = [b64_str, fname]
    return img_id

SAW_CACHE = _TmpDict("saw")
CSV_CACHE = _TmpDict("csv")
ETIKET_CACHE = _TmpDict("etiket")

def _check_web_admin():
    signed_adm = request.cookies.get("adm_sig", "")
    if verify_signed_value(signed_adm) == "1":
        return True
    if is_admin_code(request.args.get("admin")):
        return True
    return False

@app.route("/saw/<oid>", methods=["GET"])
def saw_view(oid):
    data = SAW_CACHE.get(oid)
    if not data:
        return "انتهت صلاحية رابط عامل المنشار.", 404
    safe_mat = html.escape(str(data.get("mat", "")))
    safe_sum = html.escape(str(data.get("summary", "")))
    imgs_html = "".join(
        f'<img src="/download/{html.escape(str(sid))}" style="width:100%; margin-top:12px; border:1px solid #ccc; border-radius:8px;">'
        for sid in data.get("sheet_ids", [])
    )
    return f"""<!DOCTYPE html><html lang="ar" dir="rtl"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1.0"><title>أمر قص - عامل المنشار</title></head>
    <body style="font-family:Tahoma,Arial; padding:14px; background:#f8fafc; max-width:650px; margin:auto;">
    <h2 style="color:#1e3a8a;">🪚 أمر قص لعامل المنشار ({safe_mat})</h2>
    <pre style="background:#fff; padding:12px; border-radius:8px; border:1px solid #cbd5e1; white-space:pre-wrap; font-size:14px; direction:rtl;">{safe_sum}</pre>
    {imgs_html}
    </body></html>"""

@app.route("/export_csv/<oid>", methods=["GET"])
def export_csv(oid):
    csv_txt = CSV_CACHE.get(oid)
    if not csv_txt:
        return "انتهت صلاحية ملف CSV.", 404
    resp = make_response(csv_txt.encode("utf-8-sig"))
    resp.headers["Content-Type"] = "text/csv; charset=utf-8"
    resp.headers["Content-Disposition"] = f"attachment; filename=cut_list_{oid}.csv"
    return resp

@app.route("/invoice_pdf/<oid>", methods=["GET"])
def invoice_pdf(oid):
    data = SAW_CACHE.get(oid)
    if not data or not data.get("inv_id"):
        return "انتهت صلاحية الفاتورة.", 404
    item = IMG_CACHE.get(data["inv_id"])
    if not item:
        return "انتهت صلاحية الفاتورة.", 404
    im = Image.open(io.BytesIO(base64.b64decode(item[0]))).convert("RGB")
    buf = io.BytesIO()
    im.save(buf, format="PDF", resolution=100.0)
    resp = make_response(buf.getvalue())
    resp.headers["Content-Type"] = "application/pdf"
    resp.headers["Content-Disposition"] = f"attachment; filename=invoice_{oid}.pdf"
    return resp

@app.route("/etiket/<oid>", methods=["GET"])
def etiket_view(oid):
    cards = ETIKET_CACHE.get(oid)
    if not cards:
        return "انتهت صلاحية الملصقات.", 404
    cards_html = ""
    for c in cards:
        cards_html += f"""<div style="border:2px solid #1e293b; border-radius:8px; padding:10px; width:210px; display:inline-block; margin:6px; font-family:Tahoma,Arial; background:#fff; page-break-inside:avoid;">
            <div style="font-weight:bold; font-size:15px; border-bottom:1px solid #cbd5e1; padding-bottom:4px;">#{html.escape(str(c['gi']))} | {html.escape(str(c['l']))} × {html.escape(str(c['w']))} مم</div>
            <div style="font-size:12px; margin-top:4px;">الكمية: <b>{html.escape(str(c['qty']))}</b> | {html.escape(str(c['mat']))}</div>
            <div style="font-size:12px;">شريط: طول({html.escape(str(c['le']))}) عرض({html.escape(str(c['we']))}) [{html.escape(str(c['thick']))}mm]</div>
            <div style="font-size:11px; color:#475569; margin-top:3px;">الزبون: {html.escape(str(c['cust']))}</div>
        </div>"""
    return f"""<!DOCTYPE html><html lang="ar" dir="rtl"><head><meta charset="UTF-8"><title>ملصقات القص - Etiket</title></head>
    <body style="background:#f1f5f9; padding:12px;">
    <button onclick="window.print()" style="padding:10px 20px; background:#2563eb; color:#fff; border:none; border-radius:6px; font-weight:bold; cursor:pointer; margin-bottom:12px;">🖨️ طباعة الملصقات</button>
    <div>{cards_html}</div></body></html>"""

# ============================ صفحات إدارة المستخدمين والحظر المستقلة ============================
@app.route("/admin/users", methods=["GET"])
def admin_users_page():
    if not _check_web_admin():
        return "⛔ غير مصرح لك بالوصول إلى صفحة الإدارة.", 403
    st = load_store(force=True)
    merged = {}
    for uid, rec in (st.get("users_meta") or {}).items():
        merged[str(uid)] = _normalize_user_record(str(uid), rec)
    for uid, rec in (st.get("tg_users") or {}).items():
        base = merged.get(str(uid), {})
        base.update(rec if isinstance(rec, dict) else {})
        merged[str(uid)] = _normalize_user_record(str(uid), base)
    for wu in (st.get("web_users") or []):
        if isinstance(wu, dict) and wu.get("id"):
            uid = str(wu["id"])
            if uid not in merged:
                merged[uid] = _normalize_user_record(uid, wu)

    rows_html = ""
    _old_first = (request.args.get("order") or "").lower() == "old"
    for uid, u in sorted(merged.items(), key=lambda kv: int(kv[1].get("first_seen") or 0), reverse=not _old_first):
        banned_now = is_user_banned(uid, u.get("ip", ""), st)
        badge_txt = "🚫 محظور" if banned_now else "✅ نشط"
        badge_col = "#dc2626" if banned_now else "#059669"
        btn_txt = "إلغاء الحظر" if banned_now else "حظر المستخدم"
        btn_col = "#10b981" if banned_now else "#dc2626"
        rows_html += f"""
        <div style="background:#fff; border:1px solid #cbd5e1; border-radius:10px; padding:12px; margin-bottom:10px;">
            <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:8px;">
                <div>
                    <a href="/admin/user/{html.escape(uid)}" style="font-size:15px; font-weight:bold; color:#1e3a8a; text-decoration:none;">👤 {html.escape(str(u.get('name') or uid))}</a>
                    <span style="margin-right:8px; font-size:12px; font-weight:bold; color:{badge_col};">{badge_txt}</span>
                </div>
                <form method="POST" action="/admin/user/{html.escape(uid)}/toggle_ban" style="margin:0;">
                    <button type="submit" style="background:{btn_col}; color:#fff; border:none; border-radius:6px; padding:6px 12px; font-weight:bold; cursor:pointer; font-size:12px;">{btn_txt}</button>
                </form>
            </div>
            <div style="font-size:12px; color:#475569; margin-top:6px;">
                المعرف: <code>{html.escape(uid)}</code> | IP: <code>{html.escape(str(u.get('ip','-')))}</code> | الموقع: {html.escape(str(u.get('loc','غير معروف')))} | الدعوات: <b>{len(u.get('referrals') or [])}</b>
            </div>
            <div style="font-size:11px; color:#64748b; margin-top:4px;">📱 {html.escape(str(u.get('device','-')))}</div>
        </div>
        """
    if not rows_html:
        rows_html = "<div style='background:#fff; padding:16px; border-radius:10px; text-align:center;'>لا يوجد مستخدمون مسجلون بعد.</div>"

    resp = make_response(f"""<!DOCTYPE html><html lang="ar" dir="rtl"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1.0"><title>إدارة المستخدمين</title></head>
    <body style="font-family:Tahoma,Arial; background:#f1f5f9; padding:14px; max-width:720px; margin:auto;">
        <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:14px;">
            <h2 style="margin:0; color:#1e3a8a;">👑 إدارة المستخدمين ({len(merged)})</h2>
            <a href="/admin/users?order={'new' if _old_first else 'old'}" style="text-decoration:none; background:#475569; color:#fff; padding:7px 12px; border-radius:8px; font-size:12px; font-weight:bold;">{'⬇️ الأحدث أولاً' if _old_first else '⬆️ الأقدم أولاً'}</a>
            <a href="/" style="text-decoration:none; background:#2563eb; color:#fff; padding:7px 12px; border-radius:8px; font-size:12px; font-weight:bold;">🏠 الرئيسية</a>
        </div>
        {rows_html}
    </body></html>""")
    if is_admin_code(request.args.get("admin")):
        resp.set_cookie("adm_sig", sign_value("1"), max_age=30*86400, httponly=True, samesite="Lax")
    return resp

@app.route("/admin/user/<uid>", methods=["GET"])
def admin_user_detail(uid):
    if not _check_web_admin():
        return "⛔ غير مصرح لك بالوصول إلى صفحة الإدارة.", 403
    st = load_store(force=True)
    clean_uid = str(uid).strip()
    raw_u = st.get("users_meta", {}).get(clean_uid) or st.get("tg_users", {}).get(clean_uid)
    if not raw_u:
        for wu in (st.get("web_users") or []):
            if isinstance(wu, dict) and str(wu.get("id")) == clean_uid:
                raw_u = wu
                break
    u = _normalize_user_record(clean_uid, raw_u or {})
    banned_now = is_user_banned(clean_uid, u.get("ip", ""), st)
    msgs = u.get("messages") or []
    msgs_html = "".join(
        f"<div style='padding:6px; border-bottom:1px dashed #cbd5e1; font-size:12px;'><b>[{html.escape(str(m.get('time','')))} - {html.escape(str(m.get('channel','')))}]</b> {html.escape(str(m.get('text','')))}</div>"
        for m in reversed(msgs)
    ) or "<div style='padding:8px; font-size:12px; color:#64748b;'>لا توجد رسائل مسجلة.</div>"

    resp = make_response(f"""<!DOCTYPE html><html lang="ar" dir="rtl"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1.0"><title>تفاصيل المستخدم</title></head>
    <body style="font-family:Tahoma,Arial; background:#f1f5f9; padding:14px; max-width:680px; margin:auto;">
        <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:12px;">
            <h2 style="margin:0; color:#1e3a8a;">👤 ملف المستخدم</h2>
            <div style="display:flex; gap:6px;">
                <a href="/admin/users" style="text-decoration:none; background:#475569; color:#fff; padding:7px 12px; border-radius:8px; font-size:12px; font-weight:bold;">📋 كل المستخدمين</a>
                <a href="/" style="text-decoration:none; background:#2563eb; color:#fff; padding:7px 12px; border-radius:8px; font-size:12px; font-weight:bold;">🏠 الرئيسية</a>
            </div>
        </div>
        <div style="background:#fff; border:1px solid #cbd5e1; border-radius:12px; padding:14px; margin-bottom:12px; font-size:13px; line-height:1.9;">
            <div><b>الاسم:</b> {html.escape(str(u.get('name') or clean_uid))}</div>
            <div><b>المعرف (ID):</b> <code>{html.escape(clean_uid)}</code></div>
            <div><b>عنوان IP:</b> <code>{html.escape(str(u.get('ip','-')))}</code></div>
            <div><b>الموقع:</b> {html.escape(str(u.get('loc','غير معروف')))}</div>
            <div><b>الجهاز:</b> {html.escape(str(u.get('device','-')))}</div>
            <div><b>كود الدعوة:</b> <code>{html.escape(str(u.get('ref_code') or ensure_ref_code(clean_uid, st)))}</code> | <b>عدد الدعوات:</b> <b>{len(u.get('referrals') or [])}</b></div>
            <div><b>الحالة:</b> <b style="color:{'#dc2626' if banned_now else '#059669'};">{'🚫 محظور' if banned_now else '✅ نشط'}</b></div>
            <form method="POST" action="/admin/user/{html.escape(clean_uid)}/toggle_ban" style="margin-top:10px;">
                <button type="submit" style="background:{'#10b981' if banned_now else '#dc2626'}; color:#fff; border:none; border-radius:8px; padding:9px 16px; font-weight:bold; cursor:pointer;">
                    {'✅ إلغاء حظر المستخدم' if banned_now else '🚫 حظر المستخدم فوراً'}
                </button>
            </form>
        </div>
        <div style="background:#fff; border:1px solid #cbd5e1; border-radius:12px; padding:12px;">
            <h4 style="margin:0 0 8px; color:#1e3a8a;">💬 سجل الرسائل ({len(msgs)})</h4>
            {msgs_html}
        </div>
    </body></html>""")
    return resp

@app.route("/admin/user/<uid>/toggle_ban", methods=["POST"])
def admin_toggle_ban_route(uid):
    if not _check_web_admin():
        return "⛔ غير مصرح لك.", 403
    clean_uid = str(uid).strip()
    st = load_store(force=True)
    currently_banned = is_user_banned(clean_uid, "", st)
    set_user_ban_state(clean_uid, not currently_banned)
    return redirect(f"/admin/user/{clean_uid}")

@app.route("/ban_code_web", methods=["POST"])
def ban_code_web():
    if not _check_web_admin():
        return jsonify({"ok": False, "msg": "⛔ غير مصرح"}), 403
    lang = web_lang()
    data = request.get_json(silent=True) or {}
    target_c = (data.get("code") or "").strip().upper()
    if not target_c:
        return jsonify({"ok": False, "msg": TR[lang]["adm_enter_code"]})
    st = load_store(force=True)
    if target_c not in st.setdefault("banned_codes", []):
        st["banned_codes"].append(target_c)
    if target_c in st.get("codes", {}):
        st["codes"][target_c]["banned"] = True
        uid = st["codes"][target_c].get("used_by")
        if uid and uid in st.get("tg_users", {}):
            st["tg_users"][uid]["pro_until"] = 0
    save_store(st)
    return jsonify({"ok": True, "msg": TR[lang]["adm_ban_ok"].format(code=target_c)})

# ===== PWA support =====
_PWA_ICONS = {
    "icon-192.png": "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",
    "icon-512.png": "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",
    "icon-maskable-512.png": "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",
}

@app.route("/manifest.webmanifest", methods=["GET"])
def pwa_manifest():
    data = {
        "name": "النجار",
        "short_name": "النجار",
        "description": "تطبيق النجار",
        "id": "/",
        "start_url": "/",
        "scope": "/",
        "display": "standalone",
        "orientation": "portrait",
        "lang": "ar",
        "dir": "rtl",
        "background_color": "#5c3418",
        "theme_color": "#5c3418",
        "icons": [
            {"src": "/icons/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
            {"src": "/icons/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"},
            {"src": "/icons/icon-maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
        ],
    }
    resp = make_response(json.dumps(data, ensure_ascii=False))
    resp.headers["Content-Type"] = "application/manifest+json; charset=utf-8"
    resp.headers["Cache-Control"] = "public, max-age=3600"
    return resp

@app.route("/sw.js", methods=["GET"])
def pwa_sw():
    js = (
        "self.addEventListener('install',function(e){self.skipWaiting();});\n"
        "self.addEventListener('activate',function(e){e.waitUntil(self.clients.claim());});\n"
        "self.addEventListener('fetch',function(e){});\n"
    )
    resp = make_response(js)
    resp.headers["Content-Type"] = "application/javascript; charset=utf-8"
    resp.headers["Service-Worker-Allowed"] = "/"
    resp.headers["Cache-Control"] = "no-cache"
    return resp

@app.route("/icons/<name>", methods=["GET"])
def pwa_icon(name):
    b = _PWA_ICONS.get(name)
    if not b:
        return "Not found", 404
    resp = make_response(base64.b64decode(b))
    resp.headers["Content-Type"] = "image/png"
    resp.headers["Cache-Control"] = "public, max-age=86400"
    return resp

@app.route("/favicon.ico", methods=["GET"])
def pwa_favicon():
    return pwa_icon("icon-192.png")

@app.route("/health", methods=["GET"])
def health():
    return "OK", 200

@app.route("/gumroad_ping", methods=["POST"])
def gumroad_ping():
    """يستقبل إشعارات Gumroad (بيع/استرجاع). التوثيق: https://gumroad.com/ping"""
    raw_body = request.get_data()
    if GUMROAD_PING_SECRET:
        sig_header = request.headers.get("X-Gumroad-Signature", "")
        t_val, v1_val = "", ""
        for part in sig_header.split(","):
            part = part.strip()
            if part.startswith("t="):
                t_val = part[2:]
            elif part.startswith("v1="):
                v1_val = part[3:]
        if not t_val.isascii() or not t_val.isdigit() or abs(time.time() - int(t_val)) > 300:
            return "stale", 400
        expected = hmac.new(GUMROAD_PING_SECRET.encode("utf-8"), f"{t_val}.".encode("utf-8") + raw_body, hashlib.sha256).hexdigest()
        if not v1_val or not hmac.compare_digest(expected.encode("utf-8"), v1_val.encode("utf-8")):
            return "bad signature", 400
    form = request.form
    resource_name = (form.get("resource_name") or "sale").strip()
    sale_id = (form.get("sale_id") or "").strip()
    license_key = (form.get("license_key") or "").strip().upper()
    store = load_store(force=True)
    pings = store.setdefault("gumroad_pings", [])
    dedupe_key = f"{sale_id}:{resource_name}"
    if sale_id and dedupe_key in pings:
        return "OK", 200
    if sale_id:
        pings.append(dedupe_key)
        store["gumroad_pings"] = pings[-5000:]
    if resource_name == "refund" and license_key:
        lic_map = store.setdefault("gumroad_licenses", {})
        owner_uid = lic_map.pop(license_key, None)
        if owner_uid:
            for coll in ("tg_users", "users_meta"):
                rec = store.get(coll, {}).get(str(owner_uid))
                if isinstance(rec, dict):
                    rec["pro_until"] = 0
                    for f in ("gumroad_license", "gumroad_product_id", "gumroad_sale_id", "gumroad_sub_id"):
                        rec.pop(f, None)
            save_store(store)
            if str(owner_uid).isdigit():
                try:
                    tg_send_msg(owner_uid, "⚠️ تم استرجاع مبلغ اشتراكك في Gumroad فتوقّف اشتراكك. للعودة: جدّد الاشتراك ثم أرسل مفتاحك بأمر /activate")
                except Exception:
                    pass
        else:
            save_store(store)
    else:
        save_store(store)
    return "OK", 200

@app.route("/download/<img_id>", methods=["GET"])
def download_img(img_id):
    item = IMG_CACHE.get(img_id)
    if not item:
        return "انتهت صلاحية الصورة، يرجى الضغط على احسب التقطيع مرة أخرى.", 404
    b64_str, fname = item
    resp = make_response(base64.b64decode(b64_str))
    resp.headers["Content-Type"] = "image/png"
    resp.headers["Content-Disposition"] = f"attachment; filename={fname}"
    return resp

@app.route("/ocr", methods=["POST"])
def ocr_endpoint():
    lang = web_lang()
    try:
        img_file = request.files.get("order_img")
        if not img_file or not img_file.filename:
            return jsonify({"ok": False, "error": tr_err("لم يتم اختيار صورة", lang)})
        text = ocr_image_ai(img_file.read())
        return jsonify({"ok": True, "text": text})
    except Exception as e:
        return jsonify({"ok": False, "error": tr_err(str(e), lang)})

@app.route("/", methods=["GET", "POST"])
def home():
    lang = request.args.get("lang") or request.cookies.get("lang")
    if not lang:
        lang = request.accept_languages.best_match(["tr", "ar", "en"]) or "ar"
    if lang not in TR:
        lang = "ar"

    client_ip = (request.headers.get("X-Forwarded-For") or request.remote_addr or "").split(",")[0].strip()
    st_ip = load_store()

    if is_user_banned(client_ip, client_ip, st_ip):
        return "⛔ تم حظر الوصول من هذا العنوان.", 403

    is_pro = verify_signed_value(request.cookies.get("pro_sig", "")) == "1"
    sub_tier = verify_signed_value(request.cookies.get("tier_sig", "")) or "pro"
    if sub_tier not in TIERS:
        sub_tier = "pro"
    used_code_ck = request.cookies.get("used_code", "")
    is_admin_web = _check_web_admin()

    if used_code_ck and used_code_ck in st_ip.get("banned_codes", []):
        is_pro = False

    cookie_t_start = verify_signed_value(request.cookies.get("tstart_sig", "")) or ""
    trial_info = get_web_trial_status(client_ip, cookie_t_start, st_ip)
    web_uid = trial_info["matched_uid"] or (f"web_{client_ip}" if client_ip else "web_guest")
    ref_code = ensure_ref_code(web_uid, st_ip)

    ref_param = (request.args.get("ref") or "").strip()
    if ref_param and ref_param.lower() not in ("مباشر", "direct", "unknown"):
        register_referral(ref_param, web_uid, st_ip)
        st_ip = load_store()
        trial_info = get_web_trial_status(client_ip, str(trial_info["trial_start"]), st_ip)

    if request.method == "GET" and client_ip and not any(u.get("ip") == client_ip for u in st_ip.get("web_users", [])):
        ua = request.headers.get("User-Agent", "Unknown")[:80]
        ref_src = ref_param if ref_param else "مباشر"
        loc_str = "غير معروف"
        if requests:
            try:
                g_res = requests.get(f"http://ip-api.com/json/{client_ip}?fields=country,city", timeout=2).json()
                if g_res.get("country"):
                    loc_str = f"{g_res.get('country', '')} - {g_res.get('city', '')}"
            except Exception:
                pass
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
        u_rec = {
            "id": web_uid, "name": f"زائر ({client_ip})",
            "ip": client_ip, "device": ua, "loc": loc_str,
            "time": now_str, "ref": ref_src, "trial_start": trial_info["trial_start"],
            "ref_code": ref_code, "referrals": [], "messages": []
        }
        st_ip.setdefault("web_users", []).append(u_rec)
        st_ip["web_users"] = st_ip["web_users"][-100:]
        st_ip.setdefault("users_meta", {})[web_uid] = _normalize_user_record(web_uid, u_rec)
        save_store(st_ip)
        if ADMIN_CHAT_ID:
            tg_send_msg(ADMIN_CHAT_ID, f"🆕 مستخدم/زائر جديد في التطبيق!\n📍 الموقع: {loc_str}\n📱 الجهاز: {ua}\n📣 المصدر: {ref_src}\n🕒 الوقت: {now_str}\n🌐 IP: {client_ip}")

    trial_active = trial_info["trial_active"]
    rem_sec = trial_info["remaining_seconds"]
    trial_hours = rem_sec // 3600
    trial_mins = (rem_sec % 3600) // 60

    sub_remaining_text = ""
    if is_pro:
        try:
            now_w = int(time.time())
            pu = 0
            if trial_info["matched_uid"]:
                pu = int((st_ip.get("users_meta", {}).get(trial_info["matched_uid"], {}) or {}).get("pro_until") or 0)
            if pu <= now_w and used_code_ck:
                ci = (st_ip.get("codes", {}) or {}).get(used_code_ck.upper()) or {}
                if ci.get("used_at"):
                    pu = int(ci["used_at"]) + 30 * 86400
            if pu > now_w:
                sub_remaining_text = fmt_remaining(pu - now_w)
        except Exception:
            sub_remaining_text = ""

    users_for_view = []
    for wu in reversed(st_ip.get("web_users", [])[-30:]):
        wcopy = dict(wu)
        w_uid = str(wcopy.get("id") or "")
        um = st_ip.get("users_meta", {}).get(w_uid, {})
        wcopy["ref_count"] = len(um.get("referrals") or [])
        users_for_view.append(wcopy)

    host_base = f"https://{request.host}"
    ref_link = f"{host_base}/?ref={ref_code}"

    ctx = {
        "lang": lang, "t": TR[lang], "iban": IBAN_INFO, "price": PRO_PRICE,
        "ws_name": WORKSHOP_NAME, "ws_phone": WORKSHOP_PHONE, "inv_mode": "workshop",
        "cust_name": "", "deposit": "0", "order_id": "",
        "web_users": users_for_view,
        "is_admin_web": is_admin_web,
        "is_pro": is_pro,
        "sub_tier": sub_tier,
        "sub_remaining_text": sub_remaining_text,
        "trial_hours": trial_hours,
        "trial_mins": trial_mins,
        "ref_count": trial_info["ref_count"],
        "ref_code": ref_code,
        "ref_link": ref_link,
        "sw": 2800, "sh": 2100, "kerf": 4, "pieces_text": "", "wa_text": "",
        "paywall": False, "error": None, "invoice": None, "sheets": []
    }

    def attach_security_cookies(response):
        response.set_cookie("lang", lang, max_age=365*86400, samesite="Lax")
        response.set_cookie("tstart_sig", sign_value(str(trial_info["trial_start"])), max_age=365*86400, httponly=True, samesite="Lax")
        if ctx["is_pro"]:
            response.set_cookie("pro_sig", sign_value("1"), max_age=30*86400, httponly=True, samesite="Lax")
            response.set_cookie("tier_sig", sign_value(ctx["sub_tier"]), max_age=30*86400, httponly=True, samesite="Lax")
        if is_admin_web:
            response.set_cookie("adm_sig", sign_value("1"), max_age=30*86400, httponly=True, samesite="Lax")
        return response

    if request.method == "POST":
        code = request.form.get("unlock_code", "").strip()
        if code:
            ok, msg_txt, tier = redeem_single_code(code, web_uid)
            if ok:
                ctx["is_pro"] = True
                ctx["sub_tier"] = tier
                resp = make_response(render_template_string(HTML_TEMPLATE, **ctx))
                resp.set_cookie("pro_sig", sign_value("1"), max_age=30*86400, httponly=True, samesite="Lax")
                resp.set_cookie("tier_sig", sign_value(tier), max_age=30*86400, httponly=True, samesite="Lax")
                resp.set_cookie("used_code", code.strip().upper(), max_age=30*86400, httponly=True, samesite="Lax")
                if is_admin_code(code.strip().upper()):
                    resp.set_cookie("adm_sig", sign_value("1"), max_age=30*86400, httponly=True, samesite="Lax")
                return attach_security_cookies(resp)
            ctx["paywall"], ctx["error"] = True, tr_err(msg_txt, lang)
            return attach_security_cookies(make_response(render_template_string(HTML_TEMPLATE, **ctx)))

        if not trial_active and not is_pro and not is_admin_web:
            ctx["paywall"] = True
            return attach_security_cookies(make_response(render_template_string(HTML_TEMPLATE, **ctx)))

        try:
            mat = request.form.get("material", "MDF 18mm")
            sw = int(float(normalize_digits(str(request.form.get("sw", 2800)))))
            sh = int(float(normalize_digits(str(request.form.get("sh", 2100)))))
            kerf = int(float(normalize_digits(str(request.form.get("kerf", 4)))))
            rotate = request.form.get("rotate", "1") == "1"
            pieces_text = normalize_digits(request.form.get("pieces", "").strip())

            ctx.update({"sw": sw, "sh": sh, "kerf": kerf, "pieces_text": pieces_text})

            groups = []
            for line in pieces_text.splitlines():
                tokens = [t for t in re.split(r"[\s,;*×x:=]+", line.strip()) if t]
                if len(tokens) >= 2:
                    l, w = int(float(tokens[0])), int(float(tokens[1]))
                    qty = int(tokens[2]) if len(tokens) > 2 and tokens[2].isdigit() else 1
                    le, we = parse_edges(tokens[3]) if len(tokens) > 3 else (0, 0)
                    up_line = line.upper()
                    no_rot = (" G" in up_line or up_line.endswith("G") or "عرق" in line)
                    thick = "2" if "2MM" in up_line else "0.4"
                    groups.append({"l": l, "w": w, "qty": qty, "le": le, "we": we, "gi": len(groups) + 1, "no_rot": no_rot, "thick": thick})

            if not groups:
                raise ValueError("أدخل مقاساً واحداً على الأقل")

            record_user_message(web_uid, pieces_text[:200], channel="web", ip=client_ip)

            pieces = [dict(g) for g in groups for _ in range(g["qty"])]
            _, bins = best_layout(pieces, sw, sh, kerf, rotate)
            total_sheets = len(bins)
            waste_pct = (1 - sum(p["l"] * p["w"] for p in pieces) / float(total_sheets * sw * sh)) * 100

            pvc_04_m = sum((p["le"] * p["l"] + p["we"] * p["w"]) for p in pieces if p.get("thick") != "2") / 1000.0
            pvc_2_m = sum((p["le"] * p["l"] + p["we"] * p["w"]) for p in pieces if p.get("thick") == "2") / 1000.0
            pvc_m = pvc_04_m + pvc_2_m

            p_sheet = float(normalize_digits(str(request.form.get("p_sheet", 650))))
            p_pvc = float(normalize_digits(str(request.form.get("p_pvc", 15))))
            p_pvc2 = float(normalize_digits(str(request.form.get("p_pvc2", 25))))
            p_cut = float(normalize_digits(str(request.form.get("p_cut", 100))))
            margin = float(normalize_digits(str(request.form.get("margin", 20))))
            acc_tl = (
                int(float(normalize_digits(str(request.form.get("h_qty", 0))))) * float(normalize_digits(str(request.form.get("h_price", 0)))) +
                int(float(normalize_digits(str(request.form.get("r_qty", 0))))) * float(normalize_digits(str(request.form.get("r_price", 0)))) +
                int(float(normalize_digits(str(request.form.get("k_qty", 0))))) * float(normalize_digits(str(request.form.get("k_price", 0))))
            )
            pvc_cost_tl = (pvc_04_m * p_pvc) + (pvc_2_m * p_pvc2)
            total_tl = ((total_sheets * (p_sheet + p_cut)) + pvc_cost_tl + acc_tl) * (1 + margin / 100.0)

            curr = request.form.get("currency", "TL")
            if curr == "USD":
                rate = float(normalize_digits(str(request.form.get("rate_usd", 35.0))))
                final_price, acc_disp = total_tl / rate, acc_tl / rate
            elif curr == "EUR":
                rate = float(normalize_digits(str(request.form.get("rate_eur", 38.0))))
                final_price, acc_disp = total_tl / rate, acc_tl / rate
            else:
                final_price, acc_disp = total_tl, acc_tl

            ws_name = request.form.get("ws_name", WORKSHOP_NAME).strip() or WORKSHOP_NAME
            ws_phone = request.form.get("ws_phone", WORKSHOP_PHONE).strip() or WORKSHOP_PHONE
            inv_mode = request.form.get("inv_mode", "workshop")
            ctx.update({"ws_name": ws_name, "ws_phone": ws_phone, "inv_mode": inv_mode})

            wa_msg = TR[lang]["wa_tpl"].format(ws=ws_name, mat=mat, sheets=total_sheets, price=f"{final_price:.1f}", curr=curr, phone=ws_phone)
            ctx["wa_text"] = quote(wa_msg)
            cust_name = request.form.get("cust_name", "").strip()
            ctx.update({"cust_name": cust_name, "deposit": "0"})

            inv_b64 = render_invoice_b64(mat, sw, sh, len(pieces), total_sheets, waste_pct, pvc_m, acc_disp, final_price, curr, ws_name, ws_phone, inv_mode, cust_name, 0.0)
            ctx["invoice"] = inv_b64
            ctx["invoice_id"] = cache_img(inv_b64, "invoice.png")
            ctx["sheets_cnt"] = total_sheets
            sheets_list = []
            for i, b in enumerate(bins):
                sb64 = render_sheet_b64(b, i + 1, total_sheets, sw, sh, kerf)[0]
                sheets_list.append({"b64": sb64, "id": cache_img(sb64, f"sheet_{i+1}.png")})
            ctx["sheets"] = sheets_list

            oid = "".join(random.choices(string.ascii_lowercase + string.digits, k=8))
            ctx["order_id"] = oid
            SAW_CACHE[oid] = {"mat": mat, "summary": build_cut_summary(groups), "sheet_ids": [x["id"] for x in sheets_list], "inv_id": ctx["invoice_id"]}
            ETIKET_CACHE[oid] = [{"gi": g["gi"], "l": g["l"], "w": g["w"], "qty": g["qty"], "le": g["le"], "we": g["we"], "thick": g["thick"], "mat": mat, "cust": cust_name or "-"} for g in groups]

            csv_lines = ["BOY;EN;ADET;DESEN;U1;U2;K1;K2"]
            for g in groups:
                u1 = "1" if g["le"] >= 1 else "0"
                u2 = "1" if g["le"] >= 2 else "0"
                k1 = "1" if g["we"] >= 1 else "0"
                k2 = "1" if g["we"] >= 2 else "0"
                desen = "1" if g.get("no_rot") else "0"
                csv_lines.append(f"{g['l']};{g['w']};{g['qty']};{desen};{u1};{u2};{k1};{k2}")
            CSV_CACHE[oid] = "\n".join(csv_lines)

            return attach_security_cookies(make_response(render_template_string(HTML_TEMPLATE, **ctx)))
        except Exception as e:
            ctx["error"] = tr_err(str(e), lang)

    elif not trial_active and not is_pro and not is_admin_web:
        ctx["paywall"] = True

    return attach_security_cookies(make_response(render_template_string(HTML_TEMPLATE, **ctx)))

# ============================ بوت تليجرام (Webhook) ============================
TG_TEMPLATES = {
    "wardrobe2": ("خزانة ملابس ببابين (2000×1000×600)", "2000 600 2 1\n964 600 2 1\n964 580 2 1\n1996 497 2 4", "https://images.unsplash.com/photo-1595428774223-ef52624120d2?w=600&q=80"),
    "wardrobe3": ("خزانة ملابس 3 أبواب (2100×1500×600)", "2100 600 2 1\n1464 600 2 1\n2064 580 1 1\n732 580 4 1\n2096 497 3 4", "https://images.unsplash.com/photo-1558997519-83ea9252edf8?w=600&q=80"),
    "kit_base": ("مطبخ سفلي بابين (720×800×560)", "720 560 2 1\n764 560 2 1\n764 540 1 1\n716 397 2 4", "https://images.unsplash.com/photo-1556911220-bff31c812dba?w=600&q=80"),
    "kit_wall": ("مطبخ علوي بابين (720×800×320)", "720 320 2 1\n764 320 2 1\n764 300 1 1\n716 397 2 4", "https://images.unsplash.com/photo-1556911220-bff31c812dba?w=600&q=80"),
    "nightstand": ("كومودينو 2 درج (500×450×400)", "500 400 2 1\n414 400 2 1\n228 446 2 4\n350 140 4 1\n354 140 4 1", "https://images.unsplash.com/photo-1532372320572-cda25653a26d?w=600&q=80"),
    "chiffonier": ("شفونير 4 دروج (900×800×450)", "900 450 2 1\n764 450 2 1\n212 796 4 4\n400 140 8 1\n704 140 8 1", "https://images.unsplash.com/photo-1595428774223-ef52624120d2?w=600&q=80"),
    "table_dining": ("طاولة طعام (750×1400×800)", "1400 800 1 4\n732 760 2 2\n1300 120 2 1", "https://images.unsplash.com/photo-1577140917170-285929fb55b7?w=600&q=80"),
    "desk_office": ("مكتب عمل (750×1200×600)", "1200 600 1 4\n732 560 2 2\n1100 120 2 1", "https://images.unsplash.com/photo-1518455027359-f3f8164ba6bd?w=600&q=80"),
    "storage_box": ("صندوق تخزين (450×800×400)", "800 400 2 4\n414 800 2 2\n414 364 2 2", "https://images.unsplash.com/photo-1595428774223-ef52624120d2?w=600&q=80"),
}

BOT_SESSIONS = {}

def get_session(chat_id):
    cid = str(chat_id)
    if cid not in BOT_SESSIONS:
        BOT_SESSIONS[cid] = {
            "sw": 2800, "sh": 2100, "kerf": 4, "mat": "MDF 18mm",
            "curr": "TL", "rot": True, "p_sheet": 650, "p_pvc": 15, "p_cut": 100, "margin": 20
        }
    return BOT_SESSIONS[cid]

def tg_api(method, data=None, files=None):
    if not (TELEGRAM_BOT_TOKEN and requests):
        return None
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/{method}"
    try:
        return requests.post(url, data=data, files=files, timeout=30).json()
    except Exception:
        return None

def tg_send_msg(chat_id, text, reply_markup=None):
    payload = {"chat_id": chat_id, "text": text}
    if reply_markup:
        payload["reply_markup"] = json.dumps(reply_markup)
    tg_api("sendMessage", data=payload)

def tg_edit_msg(chat_id, message_id, text, reply_markup=None):
    payload = {"chat_id": chat_id, "message_id": message_id, "text": text}
    if reply_markup:
        payload["reply_markup"] = json.dumps(reply_markup)
    tg_api("editMessageText", data=payload)

# ===== لوحة إدارة المشتركين بالأزرار (للأدمن فقط) =====
AU_PER_PAGE = 8

def _au_fmt(ts):
    return time.strftime("%Y-%m-%d %H:%M", time.gmtime(int(ts) + 3 * 3600)) if ts else "-"

def _au_merged(st):
    merged = {}
    for k, rec in (st.get("users_meta") or {}).items():
        merged[str(k)] = _normalize_user_record(str(k), rec)
    for k, rec in (st.get("tg_users") or {}).items():
        base = merged.get(str(k), {})
        base.update(rec if isinstance(rec, dict) else {})
        merged[str(k)] = _normalize_user_record(str(k), base)
    return merged

def _au_status(uid, u, st, now_ts):
    pu = int(u.get("pro_until") or 0)
    if is_user_banned(uid, u.get("ip", ""), st):
        return "🚫"
    if pu > now_ts:
        return "⭐"
    return "✅"

def au_list_view(page=1, oldest=False, filt="all"):
    st = load_store(force=True)
    now_ts = int(time.time())
    items = [(k, u) for k, u in _au_merged(st).items() if len(k) <= 40]
    if filt == "paid":
        items = [(k, u) for k, u in items if int(u.get("pro_until") or 0) > now_ts]
    elif filt == "banned":
        items = [(k, u) for k, u in items if is_user_banned(k, u.get("ip", ""), st)]
    items.sort(key=lambda kv: int(kv[1].get("first_seen") or 0), reverse=not oldest)
    pages = max(1, (len(items) + AU_PER_PAGE - 1) // AU_PER_PAGE)
    page = min(max(1, page), pages)
    chunk = items[(page - 1) * AU_PER_PAGE: page * AU_PER_PAGE]
    o = 1 if oldest else 0
    kb = []
    for k, u in chunk:
        pu = int(u.get("pro_until") or 0)
        extra = ""
        if pu > now_ts:
            extra = f" · {TIERS.get(u.get('tier'), TIERS['pro'])['name'].split(' ')[0]} {(pu - now_ts) // 86400}ي"
        label = f"{_au_status(k, u, st, now_ts)} {str(u.get('name') or k)[:22]}{extra}"
        kb.append([{"text": label, "callback_data": f"au:v:{k}"}])
    nav = []
    if page > 1:
        nav.append({"text": "◀️ السابق", "callback_data": f"au:l:{page - 1}:{o}:{filt}"})
    nav.append({"text": f"{page}/{pages}", "callback_data": "au:noop"})
    if page < pages:
        nav.append({"text": "التالي ▶️", "callback_data": f"au:l:{page + 1}:{o}:{filt}"})
    kb.append(nav)
    kb.append([
        {"text": "الكل", "callback_data": f"au:l:1:{o}:all"},
        {"text": "⭐ المشتركون", "callback_data": f"au:l:1:{o}:paid"},
        {"text": "🚫 المحظورون", "callback_data": f"au:l:1:{o}:banned"},
    ])
    kb.append([{"text": "🔄 الأقدم أولاً" if not oldest else "🔄 الأحدث أولاً", "callback_data": f"au:l:1:{0 if oldest else 1}:{filt}"}])
    names = {"all": "الكل", "paid": "المشتركون", "banned": "المحظورون"}
    text = f"👥 المستخدمون ({len(items)}) - {names.get(filt, 'الكل')}\n⭐ مشترك | ✅ عادي | 🚫 محظور\nاضغط على مستخدم لإدارته:"
    return text, {"inline_keyboard": kb}

def au_user_view(uid):
    st = load_store(force=True)
    now_ts = int(time.time())
    rec = st["tg_users"].get(uid) or st["users_meta"].get(uid)
    if rec is None:
        return "❌ المستخدم غير موجود.", {"inline_keyboard": [[{"text": "🔙 القائمة", "callback_data": "au:l:1:0:all"}]]}
    u = _normalize_user_record(uid, rec)
    pu = int(u.get("pro_until") or 0)
    left = max(0, pu - now_ts)
    banned = is_user_banned(uid, u.get("ip", ""), st)
    info = get_plan_info(uid, st)
    if info["kind"] == "paid":
        plan = f"{TIERS[info['tier']]['name']} ({info['source']})"
    elif info["kind"] == "trial":
        plan = f"تجربة مجانية (المتبقي {fmt_remaining(info['remaining'])})"
    else:
        plan = "بدون اشتراك (التجربة منتهية)"
    text = (f"👤 {str(u.get('name'))[:40]}\n🆔 {uid}\n"
            f"• الخطة: {plan}\n• الباقة المسجلة: {u.get('tier')}\n"
            f"• ينتهي: {_au_fmt(pu)}\n• المتبقي: {left // 86400} يوم و {(left % 86400) // 3600} ساعة\n"
            f"• محظور: {'نعم 🚫' if banned else 'لا'}\n"
            f"• Gumroad: {'نعم' if u.get('gumroad_license') else 'لا'}")
    kb = [
        [{"text": "➖ 30", "callback_data": f"au:d:{uid}:-30"}, {"text": "➖ 7", "callback_data": f"au:d:{uid}:-7"},
         {"text": "➕ 7", "callback_data": f"au:d:{uid}:7"}, {"text": "➕ 30", "callback_data": f"au:d:{uid}:30"}],
        [{"text": "⭐ Pro", "callback_data": f"au:t:{uid}:pro"}, {"text": "⭐ Pro Max", "callback_data": f"au:t:{uid}:promax"},
         {"text": "⭐ Ultra", "callback_data": f"au:t:{uid}:ultra"}],
        [{"text": "✅ فك الحظر" if banned else "🚫 حظر", "callback_data": f"au:{'ub' if banned else 'b'}:{uid}"},
         {"text": "❌ إلغاء الاشتراك", "callback_data": f"au:r:{uid}"}],
        [{"text": "🔄 تحديث", "callback_data": f"au:v:{uid}"}, {"text": "🔙 القائمة", "callback_data": "au:l:1:0:all"}],
    ]
    return text, {"inline_keyboard": kb}

def au_handle_callback(chat_id, msg_id, data):
    """معالجة أزرار لوحة الأدمن. تُرجع نصاً قصيراً للإشعار (أو None)."""
    parts = data.split(":")
    act = parts[1] if len(parts) > 1 else ""
    now_ts = int(time.time())
    note = None

    def show_user(uid):
        t, k = au_user_view(uid)
        tg_edit_msg(chat_id, msg_id, t, k)

    if act == "noop":
        return None
    if act == "l":
        page = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 1
        oldest = len(parts) > 3 and parts[3] == "1"
        filt = parts[4] if len(parts) > 4 and parts[4] in ("all", "paid", "banned") else "all"
        t, k = au_list_view(page, oldest, filt)
        tg_edit_msg(chat_id, msg_id, t, k)
        return None
    uid = parts[2] if len(parts) > 2 else ""
    if not uid:
        return None
    if act == "v":
        show_user(uid)
        return None
    st = load_store(force=True)
    rec = st["tg_users"].get(uid) or st["users_meta"].get(uid)
    if rec is None:
        tg_edit_msg(chat_id, msg_id, "❌ المستخدم غير موجود.", {"inline_keyboard": [[{"text": "🔙 القائمة", "callback_data": "au:l:1:0:all"}]]})
        return None
    rec = _normalize_user_record(uid, rec)

    def put():
        st["tg_users"][uid] = rec
        st["users_meta"][uid] = rec
        save_store(st)

    if act == "d":
        try:
            days = float(parts[3])
        except Exception:
            return None
        cur = int(rec.get("pro_until") or 0)
        base = max(cur, now_ts) if days > 0 else cur
        rec["pro_until"] = max(0, int(base + days * 86400))
        if rec["pro_until"] and rec["pro_until"] <= now_ts:
            rec["pro_until"] = 0
        rec["trial_used"] = True
        put()
        note = f"تم تعديل {days:+g} يوم"
        show_user(uid)
    elif act == "t":
        tier = parts[3] if len(parts) > 3 else ""
        if tier not in TIERS:
            return None
        rec["tier"] = tier
        put()
        note = f"الباقة الآن {TIERS[tier]['name']}"
        show_user(uid)
    elif act == "b" or act == "ub":
        # تأكيد قبل الحظر
        t = f"⚠️ تأكيد {'حظر' if act == 'b' else 'فك حظر'} المستخدم {str(rec.get('name'))[:30]} ({uid})؟"
        kb = {"inline_keyboard": [[{"text": "✅ نعم، تأكيد", "callback_data": f"au:{act}c:{uid}"},
                                   {"text": "↩️ تراجع", "callback_data": f"au:v:{uid}"}]]}
        tg_edit_msg(chat_id, msg_id, t, kb)
    elif act in ("bc", "ubc"):
        set_user_ban_state(uid, act == "bc")
        note = "تم الحظر" if act == "bc" else "تم فك الحظر"
        show_user(uid)
    elif act == "r":
        t = f"⚠️ تأكيد إلغاء اشتراك {str(rec.get('name'))[:30]} ({uid})؟\nيتحول لبدون اشتراك (بدون حظر)."
        kb = {"inline_keyboard": [[{"text": "✅ نعم، إلغاء الاشتراك", "callback_data": f"au:rc:{uid}"},
                                   {"text": "↩️ تراجع", "callback_data": f"au:v:{uid}"}]]}
        tg_edit_msg(chat_id, msg_id, t, kb)
    elif act == "rc":
        rec["pro_until"] = 0
        put()
        note = "تم إلغاء الاشتراك"
        show_user(uid)
    return note

def tg_send_b64_photo(chat_id, b64_str, caption=""):
    img_bytes = base64.b64decode(b64_str)
    tg_api("sendPhoto", data={"chat_id": chat_id, "caption": caption}, files={"photo": ("image.png", img_bytes, "image/png")})

def main_menu_markup(s, host_url=""):
    rot_txt = "✅ مسموح" if s["rot"] else "❌ ممنوع"
    kb = [
        [{"text": f"📐 اللوح: {s['sw']}×{s['sh']}", "callback_data": "menu_sheet"},
         {"text": f"🪵 النوع: {s['mat']}", "callback_data": "menu_mat"}],
        [{"text": f"💰 العملة: {s['curr']}", "callback_data": "toggle_curr"},
         {"text": f"🔄 التدوير: {rot_txt}", "callback_data": "toggle_rot"}],
        [{"text": f"🪚 المنشار: {s['kerf']} مم", "callback_data": "toggle_kerf"},
         {"text": "🖼️ أنواع الخشب", "callback_data": "wood_catalog"}],
        [{"text": "🧊 قوالب جاهزة (خزائن/طاولات)", "callback_data": "menu_tpl"}],
    ]
    if host_url:
        kb.append([{"text": "🌐 فتح الموقع الكامل", "url": host_url}])
    return {"inline_keyboard": kb}

def gumroad_subscribe_links():
    """روابط الاشتراك المعروضة للمستخدم (أزرار). إن وُجدت روابط Pro/Ultra لا يظهر نص الآيبان."""
    links = []
    if GUMROAD_PRO_URL:
        links.append((f"💳 اشترك Pro ({GUMROAD_PRO_PRICE_LABEL})", GUMROAD_PRO_URL))
    if GUMROAD_ULTRA_URL:
        links.append((f"👑 اشترك Ultra ({GUMROAD_ULTRA_PRICE_LABEL})", GUMROAD_ULTRA_URL))
    if not links and GUMROAD_STORE_URL:
        links.append(("💳 الاشتراك الشهري بالبطاقة", GUMROAD_STORE_URL))
    return links

def subscribe_markup():
    links = gumroad_subscribe_links()
    if not links:
        return None
    return {"inline_keyboard": [[{"text": label, "url": url}] for label, url in links]}

def github_upload_file(filename, content_bytes, commit_msg="Update via Telegram Bot"):
    if not (GITHUB_TOKEN and GITHUB_REPO and requests):
        raise ValueError("يرجى إضافة GITHUB_TOKEN و GITHUB_REPO في إعدادات Render أولاً.")
    url = f"https://api.github.com/repos/{GITHUB_REPO}/contents/{filename}"
    headers = {
        "Authorization": f"token {GITHUB_TOKEN}",
        "Accept": "application/vnd.github.v3+json"
    }
    sha = None
    get_res = requests.get(url, headers=headers, timeout=20)
    if get_res.status_code == 200:
        sha = get_res.json().get("sha")
    elif get_res.status_code not in (404,):
        raise ValueError(f"خطأ في فحص GitHub ({get_res.status_code}): {get_res.text[:150]}")

    payload = {
        "message": commit_msg,
        "content": base64.b64encode(content_bytes).decode("utf-8")
    }
    if sha:
        payload["sha"] = sha

    put_res = requests.put(url, headers=headers, json=payload, timeout=30)
    if put_res.status_code not in (200, 201):
        raise ValueError(f"فشل الرفع إلى GitHub ({put_res.status_code}): {put_res.text[:150]}")
    return True

def tg_download_file(file_id):
    info = tg_api("getFile", data={"file_id": file_id})
    if not info or not info.get("ok"):
        return None
    file_path = info["result"]["file_path"]
    url = f"https://api.telegram.org/file/bot{TELEGRAM_BOT_TOKEN}/{file_path}"
    res = requests.get(url, timeout=30)
    return res.content if res.status_code == 200 else None

@app.route("/set_webhook", methods=["GET"])
def set_webhook():
    if not TELEGRAM_BOT_TOKEN:
        return "❌ يرجى إضافة TELEGRAM_BOT_TOKEN في إعدادات Environment Variables على Render أولاً.", 400
    if not is_admin_code(request.args.get("admin")):
        return "Forbidden", 403
    webhook_url = f"https://{request.host}/telegram_webhook"
    res = tg_api("setWebhook", data={"url": webhook_url, "secret_token": TELEGRAM_WEBHOOK_SECRET})
    return jsonify({"webhook_url": webhook_url, "telegram_response": res})

@app.route("/telegram_webhook", methods=["POST"])
def telegram_webhook():
    if not TELEGRAM_WEBHOOK_SECRET or not hmac.compare_digest(
            request.headers.get("X-Telegram-Bot-Api-Secret-Token", "").encode("utf-8"),
            TELEGRAM_WEBHOOK_SECRET.encode("utf-8")):
        return "Forbidden", 403
    update = request.get_json(silent=True) or {}
    upd_id = update.get("update_id")
    if upd_id is not None:
        if _tmp_get("tg_upd", str(upd_id)):
            return "OK", 200
        _tmp_set("tg_upd", str(upd_id), 1)
    host_url = f"https://{request.host}"

    if "callback_query" in update:
        cb = update["callback_query"]
        cb_id = cb["id"]
        chat_id = cb["message"]["chat"]["id"]
        msg_id = cb["message"]["message_id"]
        data = cb.get("data", "")
        s = get_session(chat_id)
        if data.startswith("au:"):
            _cb_from = str((cb.get("from") or {}).get("id", ""))
            if not (ADMIN_CHAT_ID and _cb_from == str(ADMIN_CHAT_ID).strip()):
                tg_api("answerCallbackQuery", data={"callback_query_id": cb_id})
                return "OK", 200
            try:
                _note = au_handle_callback(chat_id, msg_id, data)
            except Exception as _ex:
                _note = f"خطأ: {str(_ex)[:100]}"
            _pl = {"callback_query_id": cb_id}
            if _note:
                _pl["text"] = _note
            tg_api("answerCallbackQuery", data=_pl)
            return "OK", 200
        tg_api("answerCallbackQuery", data={"callback_query_id": cb_id})

        if data == "menu_sheet":
            kb = {"inline_keyboard": [
                [{"text": "2800 × 2100", "callback_data": "set_sheet_2800_2100"},
                 {"text": "2440 × 1220", "callback_data": "set_sheet_2440_1220"}],
                [{"text": "3660 × 1830", "callback_data": "set_sheet_3660_1830"},
                 {"text": "🔙 رجوع", "callback_data": "back_main"}]
            ]}
            tg_edit_msg(chat_id, msg_id, "📐 اختر مقاس اللوح القياسي:", kb)
        elif data.startswith("set_sheet_"):
            _, _, sw_s, sh_s = data.split("_")
            s["sw"], s["sh"] = int(sw_s), int(sh_s)
            tg_edit_msg(chat_id, msg_id, "⚙️ إعدادات التقطيع الحالية:", main_menu_markup(s, host_url))
        elif data == "menu_mat":
            kb = {"inline_keyboard": [
                [{"text": "MDF 18mm", "callback_data": "set_mat_MDF 18mm"},
                 {"text": "Suntalam 18mm", "callback_data": "set_mat_Suntalam 18mm"}],
                [{"text": "MDF 8mm", "callback_data": "set_mat_MDF 8mm"},
                 {"text": "Kontraplak", "callback_data": "set_mat_Kontraplak"}],
                [{"text": "🔙 رجوع", "callback_data": "back_main"}]
            ]}
            tg_edit_msg(chat_id, msg_id, "🪵 اختر نوع الخشب:", kb)
        elif data.startswith("set_mat_"):
            s["mat"] = data.replace("set_mat_", "")
            tg_edit_msg(chat_id, msg_id, "⚙️ إعدادات التقطيع الحالية:", main_menu_markup(s, host_url))
        elif data == "toggle_curr":
            order = ["TL", "USD", "EUR"]
            s["curr"] = order[(order.index(s["curr"]) + 1) % len(order)]
            tg_edit_msg(chat_id, msg_id, "⚙️ إعدادات التقطيع الحالية:", main_menu_markup(s, host_url))
        elif data == "toggle_rot":
            s["rot"] = not s["rot"]
            tg_edit_msg(chat_id, msg_id, "⚙️ إعدادات التقطيع الحالية:", main_menu_markup(s, host_url))
        elif data == "toggle_kerf":
            k_order = [3, 4, 5]
            s["kerf"] = k_order[(k_order.index(s["kerf"]) + 1) % len(k_order)] if s["kerf"] in k_order else 4
            tg_edit_msg(chat_id, msg_id, "⚙️ إعدادات التقطيع الحالية:", main_menu_markup(s, host_url))
        elif data == "menu_tpl":
            kb = {"inline_keyboard": [
                [{"text": "🚪 خزانة بابين", "callback_data": "run_tpl_wardrobe2"},
                 {"text": "🚪 خزانة 3 أبواب", "callback_data": "run_tpl_wardrobe3"}],
                [{"text": "🍳 مطبخ سفلي", "callback_data": "run_tpl_kit_base"},
                 {"text": "🍳 مطبخ علوي", "callback_data": "run_tpl_kit_wall"}],
                [{"text": "🛏️ كومودينو", "callback_data": "run_tpl_nightstand"},
                 {"text": "🗄️ شفونير 4 دروج", "callback_data": "run_tpl_chiffonier"}],
                [{"text": "🪑 طاولة طعام", "callback_data": "run_tpl_table_dining"},
                 {"text": "💻 مكتب عمل", "callback_data": "run_tpl_desk_office"}],
                [{"text": "📦 صندوق تخزين", "callback_data": "run_tpl_storage_box"},
                 {"text": "🔙 رجوع", "callback_data": "back_main"}]
            ]}
            tg_edit_msg(chat_id, msg_id, "🧊 اختر القالب الجاهز لحساب التقطيع والفاتورة فوراً:", kb)
        elif data.startswith("run_tpl_"):
            tkey = data.replace("run_tpl_", "")
            if tkey in TG_TEMPLATES:
                tname, tpieces, tphoto = TG_TEMPLATES[tkey]
                tg_api("sendPhoto", data={"chat_id": chat_id, "photo": tphoto, "caption": f"🪑 شكل القطعة بعد التركيب: {tname}\n⏳ جاري حساب التقطيع وإصدار الفاتورة..."})
                try:
                    groups = []
                    for line in tpieces.splitlines():
                        tokens = line.split()
                        l, w, qty = int(tokens[0]), int(tokens[1]), int(tokens[2])
                        le, we = parse_edges(tokens[3])
                        groups.append({"l": l, "w": w, "qty": qty, "le": le, "we": we, "gi": len(groups) + 1})
                    sw, sh, kerf = s["sw"], s["sh"], s["kerf"]
                    pieces = [dict(g) for g in groups for _ in range(g["qty"])]
                    _, bins = best_layout(pieces, sw, sh, kerf, s["rot"])
                    total_sheets = len(bins)
                    waste_pct = (1 - sum(p["l"] * p["w"] for p in pieces) / float(total_sheets * sw * sh)) * 100
                    pvc_m = sum(p["le"] * p["l"] + p["we"] * p["w"] for p in pieces) / 1000.0
                    total_tl = ((total_sheets * (s["p_sheet"] + s["p_cut"])) + (pvc_m * s["p_pvc"])) * (1 + s["margin"] / 100.0)
                    curr = s["curr"]
                    final_price = total_tl / 35.0 if curr == "USD" else (total_tl / 38.0 if curr == "EUR" else total_tl)
                    tg_send_msg(chat_id, build_cut_summary(groups))
                    inv_b64 = render_invoice_b64(s["mat"], sw, sh, len(pieces), total_sheets, waste_pct, pvc_m, 0, final_price, curr)
                    tg_send_b64_photo(chat_id, inv_b64, caption=f"🧾 الفاتورة ({tname}) | الألواح: {total_sheets} | الهدر: {waste_pct:.1f}%")
                    for i, b in enumerate(bins):
                        s_b64, w_pct = render_sheet_b64(b, i + 1, total_sheets, sw, sh, kerf)
                        tg_send_b64_photo(chat_id, s_b64, caption=f"📐 لوح {i + 1}/{total_sheets} (هدر {w_pct:.1f}%)")
                except Exception as ex:
                    tg_send_msg(chat_id, f"❌ خطأ: {ex}")
        elif data == "wood_catalog":
            for w_name, w_url in WOOD_CATALOG:
                tg_api("sendPhoto", data={"chat_id": chat_id, "photo": w_url, "caption": f"🪵 {w_name}"})
            tg_send_msg(chat_id, "اختر من القائمة:", main_menu_markup(s, host_url))
        elif data == "back_main":
            tg_edit_msg(chat_id, msg_id, "⚙️ إعدادات التقطيع الحالية:", main_menu_markup(s, host_url))
        return "OK", 200

    msg = update.get("message")
    if not msg:
        return "OK", 200

    chat_id = msg["chat"]["id"]
    uid_str = str(chat_id)
    text = msg.get("text", "").strip()
    s = get_session(chat_id)

    is_admin = bool(ADMIN_CHAT_ID and uid_str == str(ADMIN_CHAT_ID).strip())
    st_global = load_store()

    if not is_admin and is_user_banned(uid_str, "", st_global):
        tg_send_msg(chat_id, "⛔ تم حظرك من استخدام البوت.")
        return "OK", 200

    u_obj = msg.get("from", {})
    u_name = (u_obj.get("first_name", "") + (" @" + u_obj["username"] if u_obj.get("username") else "")).strip() or f"TG_{uid_str}"

    now_ts = int(time.time())
    if uid_str not in st_global["tg_users"]:
        st_global["tg_users"][uid_str] = _normalize_user_record(uid_str, {
            "name": u_name, "trial_start": now_ts, "trial_used": False, "pro_until": 0
        })
        ensure_ref_code(uid_str, st_global)
        st_global["users_meta"][uid_str] = st_global["tg_users"][uid_str]
        save_store(st_global)

    fwd_txt = text if text else ("[صورة]" if "photo" in msg else "[ملف/رسالة]")
    record_user_message(uid_str, fwd_txt, channel="tg", name=u_name)
    if not is_admin and ADMIN_CHAT_ID:
        tg_send_msg(ADMIN_CHAT_ID, f"📩 رسالة من: {u_name} (`{chat_id}`)\n{fwd_txt}")
        if not text and msg.get("message_id"):
            tg_api("copyMessage", data={"chat_id": ADMIN_CHAT_ID, "from_chat_id": chat_id, "message_id": msg["message_id"]})

    if text.startswith("/start"):
        parts = text.split(maxsplit=1)
        ref_note = ""
        if len(parts) > 1 and parts[1].strip():
            ok_ref, status_ref = register_referral(parts[1].strip(), uid_str)
            if ok_ref:
                ref_note = "\n🎁 تم تسجيل دعوتك بنجاح!"
                st_after = load_store(force=True)
                inviter_id = st_after["users_meta"].get(uid_str, {}).get("referred_by")
                if inviter_id:
                    inv_u = st_after["users_meta"].get(inviter_id, {})
                    rcnt = len(inv_u.get("referrals") or [])
                    if status_ref == "reward":
                        tg_send_msg(inviter_id, f"🎉 مبروك! اكتملت {rcnt} دعوات وتم منحك 3 أيام إضافية مجاناً!")
                    else:
                        tg_send_msg(inviter_id, f"🎁 تمت إضافة دعوة جديدة! رصيدك الآن: {rcnt} / 5 دعوات.")

        my_ref = ensure_ref_code(uid_str)
        my_rec = load_store().get("users_meta", {}).get(uid_str, {})
        my_rcnt = len(my_rec.get("referrals") or [])
        welcome = (
            f"أهلاً بك في بوت أبو القيس لتقطيع الأخشاب 🪵{ref_note}\n\n"
            "• أرسل **صورة الطلبية** لقراءتها بالذكاء الاصطناعي.\n"
            "• أو اكتب المقاسات مباشرة (مثال: `800 600 4 2`).\n"
            "• لتفعيل اشتراكك أرسل: `/activate الكود أو مفتاح الترخيص`\n"
            "• لمعرفة باقتك والوقت المتبقي أرسل: `/myplan`\n"
            f"• كود دعوتك: `{my_ref}` (دعواتك: {my_rcnt}/5 — كل 5 دعوات = 3 أيام مجانية)\n"
            "• استخدم الأزرار بالأسفل لتغيير الإعدادات:"
        )
        if GUMROAD_STORE_URL:
            welcome += f"\n💳 الاشتراك الشهري بالبطاقة: {GUMROAD_STORE_URL}"
        if not is_admin:
            try:
                _info = get_plan_info(uid_str)
                if _info["kind"] == "paid":
                    welcome += f"\n⏳ المتبقي في اشتراكك: {fmt_remaining(_info['remaining'])}"
                elif _info["kind"] == "trial":
                    welcome += f"\n⏳ المتبقي في تجربتك المجانية: {fmt_remaining(_info['remaining'])}"
                else:
                    welcome += "\n🔒 انتهت تجربتك المجانية. اشترك من أزرار الاشتراك بالأسفل ثم أرسل المفتاح مع /activate"
            except Exception:
                pass
        if is_admin:
            welcome += "\n\n👑 أوامر الإدارة:\n`/newcode pro` | `/newcode promax` | `/newcode ultra` | `/stats` | `/broadcast الرسالة`\n`/ban المعرف` | `/unban المعرف` | `/users` (قائمة المشتركين بأزرار: أيام، باقة، حظر، إلغاء)\n`/admin` (أوامر إدارة المشتركين: أيام، باقة، إلغاء، أكواد)"
        markup = main_menu_markup(s, host_url)
        sub_links = gumroad_subscribe_links()
        if sub_links:
            markup["inline_keyboard"] += [[{"text": label, "url": url}] for label, url in sub_links]
        tg_send_msg(chat_id, welcome, markup)
        return "OK", 200

    if text == "/myplan" or text.startswith("/myplan@"):
        tg_send_msg(chat_id, build_myplan_text(uid_str, is_admin))
        return "OK", 200

    if text in ("/menu",):
        tg_send_msg(chat_id, "⚙️ إعدادات التقطيع الحالية:", main_menu_markup(s, host_url))
        return "OK", 200

    if text == "/woods":
        for w_name, w_url in WOOD_CATALOG:
            tg_api("sendPhoto", data={"chat_id": chat_id, "photo": w_url, "caption": f"🪵 {w_name}"})
        return "OK", 200

    if text.startswith("/broadcast"):
        if not is_admin:
            tg_send_msg(chat_id, "⛔ هذا الأمر مخصص لصاحب البوت فقط.")
            return "OK", 200
        b_msg = text.replace("/broadcast", "", 1).strip()
        if not b_msg:
            tg_send_msg(chat_id, "⚠️ اكتب الرسالة بعد الأمر، مثال:\n`/broadcast خصم 20% اليوم!`")
            return "OK", 200
        st = load_store(force=True)
        users = list(st["tg_users"].keys())
        sent = 0
        for uid in users:
            if not is_user_banned(uid, "", st):
                tg_send_msg(uid, f"📢 إعلان من الإدارة:\n\n{b_msg}")
                sent += 1
        tg_send_msg(chat_id, f"✅ تم إرسال الإذاعة إلى {sent} مستخدم.")
        return "OK", 200

    if text == "/users" or text.startswith("/users "):
        if not is_admin:
            return "OK", 200
        _uargs = [x.lower() for x in text.split()[1:]]
        _upage = 1
        for x in _uargs:
            if x.isdigit():
                _upage = max(1, int(x))
        _ut, _uk = au_list_view(_upage, "old" in _uargs, "all")
        tg_send_msg(chat_id, _ut, _uk)
        return "OK", 200

    if text.startswith("/ban_code "):
        if not is_admin:
            return "OK", 200
        target_c = text.split(maxsplit=1)[1].strip().upper()
        st = load_store(force=True)
        if target_c not in st.setdefault("banned_codes", []):
            st["banned_codes"].append(target_c)
        if target_c in st.get("codes", {}):
            st["codes"][target_c]["banned"] = True
            uid = st["codes"][target_c].get("used_by")
            if uid and uid in st.get("tg_users", {}):
                st["tg_users"][uid]["pro_until"] = 0
        save_store(st)
        tg_send_msg(chat_id, f"🚫 تم حظر كود التفعيل `{target_c}` وإيقاف اشتراكه.")
        return "OK", 200

    if text.startswith("/ban "):
        if not is_admin:
            return "OK", 200
        target_id = text.split(maxsplit=1)[1].strip()
        set_user_ban_state(target_id, True)
        tg_send_msg(chat_id, f"🚫 تم حظر المستخدم `{target_id}`.")
        return "OK", 200

    if text.startswith("/unban "):
        if not is_admin:
            return "OK", 200
        target_id = text.split(maxsplit=1)[1].strip()
        set_user_ban_state(target_id, False)
        tg_send_msg(chat_id, f"✅ تم إلغاء حظر المستخدم `{target_id}`.")
        return "OK", 200

    # ===== أوامر الإدارة الإضافية (للأدمن فقط) =====
    _adm_cmd = text.split(maxsplit=1)[0].lower().split("@")[0] if text.startswith("/") else ""
    if _adm_cmd in ("/adddays", "/settier", "/grant", "/revoke", "/userinfo", "/codeinfo", "/unban_code", "/delcode", "/codetier", "/admin"):
        if not is_admin:
            return "OK", 200
        _a = text.split()[1:]
        _fmt = lambda ts: time.strftime("%Y-%m-%d %H:%M", time.gmtime(int(ts) + 3 * 3600)) if ts else "-"
        def _adm_get(st, uid):
            rec = st["tg_users"].get(uid) or st["users_meta"].get(uid)
            return _normalize_user_record(uid, rec) if rec is not None else None
        def _adm_put(st, uid, rec):
            st["tg_users"][uid] = rec
            st["users_meta"][uid] = rec
            save_store(st)
        if _adm_cmd == "/admin":
            tg_send_msg(chat_id, "👑 أوامر إدارة المشتركين:\n`/userinfo المعرف`\n`/adddays المعرف 10` (للإنقاص: -5)\n`/settier المعرف pro|promax|ultra`\n`/grant المعرف ultra 30` (يعطيه باقة وأيام)\n`/revoke المعرف` (يلغي الاشتراك)\n`/ban المعرف` | `/unban المعرف`\n`/codeinfo الكود`\n`/codetier الكود pro|promax|ultra`\n`/ban_code الكود` | `/unban_code الكود` | `/delcode الكود`")
            return "OK", 200
        if _adm_cmd == "/userinfo":
            if len(_a) < 1:
                tg_send_msg(chat_id, "الصيغة: `/userinfo المعرف`")
                return "OK", 200
            st = load_store(force=True)
            uid = _a[0]
            rec = _adm_get(st, uid)
            if rec is None:
                tg_send_msg(chat_id, "❌ المستخدم غير موجود.")
                return "OK", 200
            pu = int(rec.get("pro_until") or 0)
            left = max(0, pu - now_ts)
            used_codes = [c for c, v in st.get("codes", {}).items() if str(v.get("used_by")) == uid]
            tg_send_msg(chat_id, f"👤 {str(rec.get('name'))[:40]} | `{uid}`\n• الباقة: {rec.get('tier')}\n• ينتهي: {_fmt(pu)}\n• المتبقي: {left // 86400} يوم و {(left % 86400) // 3600} ساعة\n• محظور: {'نعم' if is_user_banned(uid, '', st) else 'لا'}\n• الأكواد المستخدمة: {', '.join(used_codes) or '-'}\n• Gumroad: {'نعم' if rec.get('gumroad_license') else 'لا'}")
            return "OK", 200
        if _adm_cmd == "/adddays":
            try:
                uid, days = _a[0], float(_a[1])
            except Exception:
                tg_send_msg(chat_id, "الصيغة: `/adddays المعرف عدد_الأيام`\nمثال: `/adddays 123456 10` أو `/adddays 123456 -5`")
                return "OK", 200
            st = load_store(force=True)
            rec = _adm_get(st, uid)
            if rec is None:
                tg_send_msg(chat_id, "❌ المستخدم غير موجود.")
                return "OK", 200
            cur = int(rec.get("pro_until") or 0)
            base = max(cur, now_ts) if days > 0 else cur
            rec["pro_until"] = max(0, int(base + days * 86400))
            if rec["pro_until"] and rec["pro_until"] <= now_ts:
                rec["pro_until"] = 0
            rec["trial_used"] = True
            _adm_put(st, uid, rec)
            left = max(0, rec["pro_until"] - now_ts)
            tg_send_msg(chat_id, f"✅ تم تعديل `{uid}` بمقدار {days:g} يوم.\nينتهي: {_fmt(rec['pro_until'])} (المتبقي {left // 86400} يوم)")
            return "OK", 200
        if _adm_cmd in ("/settier", "/codetier") or _adm_cmd == "/grant":
            try:
                target, tier = _a[0], _a[1].lower()
                assert tier in TIERS
            except Exception:
                tg_send_msg(chat_id, "الصيغة:\n`/settier المعرف pro|promax|ultra`\n`/codetier الكود pro|promax|ultra`\n`/grant المعرف ultra 30`")
                return "OK", 200
            st = load_store(force=True)
            if _adm_cmd == "/codetier":
                ck = target.upper()
                if ck not in st.get("codes", {}):
                    tg_send_msg(chat_id, "❌ الكود غير موجود.")
                    return "OK", 200
                st["codes"][ck]["tier"] = tier
                owner = st["codes"][ck].get("used_by")
                if owner and owner in st.get("tg_users", {}):
                    st["tg_users"][owner]["tier"] = tier
                    if owner in st.get("users_meta", {}):
                        st["users_meta"][owner]["tier"] = tier
                save_store(st)
                tg_send_msg(chat_id, f"✅ الكود `{ck}` صار باقة {TIERS[tier]['name']}." + (" وتم تحديث صاحبه." if owner else ""))
                return "OK", 200
            rec = _adm_get(st, target)
            if rec is None:
                tg_send_msg(chat_id, "❌ المستخدم غير موجود.")
                return "OK", 200
            rec["tier"] = tier
            extra = ""
            if _adm_cmd == "/grant":
                try:
                    gdays = float(_a[2]) if len(_a) > 2 else 30.0
                except Exception:
                    gdays = 30.0
                rec["pro_until"] = int(max(int(rec.get("pro_until") or 0), now_ts) + gdays * 86400)
                rec["trial_used"] = True
                extra = f" لمدة {gdays:g} يوم"
            _adm_put(st, target, rec)
            tg_send_msg(chat_id, f"✅ `{target}` الآن باقة {TIERS[tier]['name']}{extra}.\nينتهي: {_fmt(rec.get('pro_until'))}")
            return "OK", 200
        if _adm_cmd == "/revoke":
            if len(_a) < 1:
                tg_send_msg(chat_id, "الصيغة: `/revoke المعرف`")
                return "OK", 200
            st = load_store(force=True)
            uid = _a[0]
            rec = _adm_get(st, uid)
            if rec is None:
                tg_send_msg(chat_id, "❌ المستخدم غير موجود.")
                return "OK", 200
            rec["pro_until"] = 0
            _adm_put(st, uid, rec)
            tg_send_msg(chat_id, f"✅ تم إلغاء اشتراك `{uid}` (بدون حظر).")
            return "OK", 200
        if _adm_cmd in ("/codeinfo", "/unban_code", "/delcode"):
            if len(_a) < 1:
                tg_send_msg(chat_id, f"الصيغة: `{_adm_cmd} الكود`")
                return "OK", 200
            ck = _a[0].upper()
            st = load_store(force=True)
            ci = st.get("codes", {}).get(ck)
            if _adm_cmd == "/unban_code":
                st["banned_codes"] = [x for x in st.get("banned_codes", []) if x != ck]
                if ci:
                    ci["banned"] = False
                save_store(st)
                tg_send_msg(chat_id, f"✅ تم فك حظر الكود `{ck}`. (اشتراك صاحبه يرجع بـ /adddays لو تبي)")
                return "OK", 200
            if not ci:
                tg_send_msg(chat_id, "❌ الكود غير موجود.")
                return "OK", 200
            if _adm_cmd == "/delcode":
                if ci.get("used"):
                    tg_send_msg(chat_id, "⚠️ الكود مستخدم. استخدم `/ban_code` أو `/revoke` بدل الحذف.")
                    return "OK", 200
                st["codes"].pop(ck, None)
                save_store(st)
                tg_send_msg(chat_id, f"🗑️ تم حذف الكود `{ck}`.")
                return "OK", 200
            tg_send_msg(chat_id, f"🎟️ `{ck}`\n• الباقة: {ci.get('tier')}\n• مستخدم: {'نعم' if ci.get('used') else 'لا'}\n• بواسطة: {ci.get('used_by') or '-'}\n• محظور: {'نعم' if (ci.get('banned') or ck in st.get('banned_codes', [])) else 'لا'}")
            return "OK", 200

    if text.startswith("/newcode"):
        if not is_admin:
            tg_send_msg(chat_id, "⛔ هذا الأمر مخصص لصاحب البوت فقط.")
            return "OK", 200
        parts = text.split(maxsplit=1)
        tier = parts[1].strip().lower() if len(parts) > 1 else "pro"
        if tier not in TIERS:
            tier = "pro"
        new_c = generate_single_code(tier)
        t_name = TIERS[tier]["name"]
        tg_send_msg(chat_id, f"🎟️ كود تفعيل جديد لباقة **{t_name}** (لمدة 30 يوماً):\n`{new_c}`")
        return "OK", 200

    if text == "/stats":
        if not is_admin:
            tg_send_msg(chat_id, "⛔ هذا الأمر مخصص لصاحب البوت فقط.")
            return "OK", 200
        st = load_store(force=True)
        total_c = len(st["codes"])
        unused_c = sum(1 for v in st["codes"].values() if not v.get("used"))
        active_u = sum(1 for u in st["tg_users"].values() if int(u.get("pro_until") or 0) > now_ts)
        total_u = len(st["tg_users"])
        banned_u = len(st.get("banned", []))
        tg_send_msg(chat_id, f"📊 إحصائيات النظام:\n• إجمالي المستخدمين: {total_u}\n• المحظورون: {banned_u}\n• مشتركون نشطون: {active_u}\n• إجمالي الأكواد: {total_c} (غير مستخدم: {unused_c})\n• صفحة المستخدمين: {host_url}/admin/users?admin={ADMIN_UNLOCK_CODE}")
        return "OK", 200

    if text.startswith("/activate"):
        parts = text.split(maxsplit=1)
        if len(parts) < 2:
            how_txt = (
                "⚠️ أرسل الكود هكذا:\n`/activate الكود`\n\n"
                "كيف تحصل على مفتاح الترخيص؟\n"
                "1) اشترك من أزرار الاشتراك بالأسفل.\n"
                "2) بعد الدفع يصلك إيميل إيصال من Gumroad فيه مفتاح الترخيص (License key).\n"
                "3) انسخ المفتاح وأرسله هكذا: `/activate المفتاح`\n"
                "وإذا عندك كود تفعيل يدوي أرسله بنفس الطريقة."
            )
            tg_send_msg(chat_id, how_txt, subscribe_markup())
            return "OK", 200
        code_arg = parts[1].strip()
        if GUMROAD_LICENSE_RE.match(code_arg):
            ok, msg_txt, _ = redeem_gumroad_license(code_arg, chat_id)
        else:
            ok, msg_txt, _ = redeem_single_code(code_arg, chat_id)
        tg_send_msg(chat_id, ("✅ " if ok else "❌ ") + msg_txt)
        return "OK", 200

    try:
        if "document" in msg:
            if not is_admin:
                tg_send_msg(chat_id, "⛔ عذراً، ميزة تحديث الملفات مخصصة لصاحب البوت فقط.")
                return "OK", 200
            doc = msg["document"]
            fname = doc.get("file_name", "app.py")
            tg_send_msg(chat_id, f"⏳ جاري تحميل الملف `{fname}` ورفعه إلى GitHub...")
            file_bytes = tg_download_file(doc["file_id"])
            if not file_bytes:
                raise ValueError("تعذر تحميل الملف من تليجرام")
            github_upload_file(fname, file_bytes, f"Update {fname} via Telegram Bot")
            tg_send_msg(chat_id, f"✅ تم رفع `{fname}` إلى GitHub بنجاح!\n⏳ جاري تحديث السيرفر على Render، سأرسل لك إشعاراً بعد دقيقة عند الجاهزية.")

            def notify_ready(cid, fn):
                time.sleep(65)
                tg_send_msg(cid, f"🚀 تم تحديث السيرفر بالملف `{fn}` بنجاح! يمكنك استخدام البوت الآن.")

            threading.Thread(target=notify_ready, args=(chat_id, fname), daemon=True).start()
            return "OK", 200

        if not is_admin and ("photo" in msg or text):
            st = load_store()
            u_info = _normalize_user_record(uid_str, st["tg_users"].get(uid_str) or {})
            t_start = int(u_info.get("trial_start") or now_ts)
            trial_rem = max(0, TRIAL_SECONDS - max(0, now_ts - t_start))
            pro_until = int(u_info.get("pro_until") or 0)
            if pro_until <= now_ts and u_info.get("gumroad_license"):
                u_info = gumroad_refresh_if_expired(uid_str, u_info, st)
                pro_until = int(u_info.get("pro_until") or 0)
            has_access = (pro_until > now_ts) or (trial_rem > 0)

            if not has_access:
                m_code = ensure_ref_code(uid_str, st)
                rc = len(u_info.get("referrals") or [])
                if gumroad_subscribe_links():
                    pay_txt = "💳 اشترك من أزرار الاشتراك بالأسفل، وبعد الدفع يصلك مفتاح الترخيص في إيميل الإيصال من Gumroad، أرسله هكذا: `/activate المفتاح`"
                else:
                    pay_txt = f"أو اشترك ({PRO_PRICE}) عبر الآيبان:\n{IBAN_INFO}\nثم أرسل: `/activate الكود`"
                tg_send_msg(
                    chat_id,
                    f"🔒 انتهت فترة التجربة المجانية (24 ساعة)!\n"
                    f"🎁 دعواتك: {rc}/5 (كل 5 دعوات = 3 أيام مجانية)\n"
                    f"🔗 رابط دعوتك: `{host_url}/?ref={m_code}`\n"
                    f"{pay_txt}",
                    subscribe_markup()
                )
                return "OK", 200

        if "photo" in msg:
            tg_send_msg(chat_id, "⏳ جاري قراءة المقاسات من الصورة...")
            file_id = msg["photo"][-1]["file_id"]
            def process_photo_bg(cid, fid, sess):
                try:
                    img_bytes = tg_download_file(fid)
                    if not img_bytes:
                        raise ValueError("تعذر تحميل الصورة من تليجرام")
                    ptxt = ocr_image_ai(img_bytes)
                    tg_send_msg(cid, f"📋 المقاسات المستخرجة:\n{ptxt}")
                    grps = []
                    for line in normalize_digits(ptxt).splitlines():
                        tokens = [t for t in re.split(r"[\s,;*×x:=]+", line.strip()) if t]
                        if len(tokens) >= 2:
                            l, w = int(float(tokens[0])), int(float(tokens[1]))
                            qty = int(tokens[2]) if len(tokens) > 2 and tokens[2].isdigit() else 1
                            le, we = parse_edges(tokens[3]) if len(tokens) > 3 else (0, 0)
                            grps.append({"l": l, "w": w, "qty": qty, "le": le, "we": we, "gi": len(grps) + 1})
                    if not grps:
                        raise ValueError("لم أتمكن من استخراج مقاسات واضحة من الصورة.")
                    sw_b, sh_b, kerf_b = sess["sw"], sess["sh"], sess["kerf"]
                    pcs = [dict(g) for g in grps for _ in range(g["qty"])]
                    _, bns = best_layout(pcs, sw_b, sh_b, kerf_b, sess["rot"])
                    t_sh = len(bns)
                    w_pct_tot = (1 - sum(p["l"] * p["w"] for p in pcs) / float(t_sh * sw_b * sh_b)) * 100
                    pvc_m_b = sum(p["le"] * p["l"] + p["we"] * p["w"] for p in pcs) / 1000.0
                    tot_tl = ((t_sh * (sess["p_sheet"] + sess["p_cut"])) + (pvc_m_b * sess["p_pvc"])) * (1 + sess["margin"] / 100.0)
                    cur_b = sess["curr"]
                    f_pr = tot_tl / 35.0 if cur_b == "USD" else (tot_tl / 38.0 if cur_b == "EUR" else tot_tl)
                    tg_send_msg(cid, build_cut_summary(grps))
                    inv_b = render_invoice_b64(sess["mat"], sw_b, sh_b, len(pcs), t_sh, w_pct_tot, pvc_m_b, 0, f_pr, cur_b)
                    tg_send_b64_photo(cid, inv_b, caption=f"🧾 الفاتورة ({sess['mat']}) | الألواح: {t_sh} | الهدر: {w_pct_tot:.1f}%")
                    for idx_b, bn in enumerate(bns):
                        sb, wp = render_sheet_b64(bn, idx_b + 1, t_sh, sw_b, sh_b, kerf_b)
                        tg_send_b64_photo(cid, sb, caption=f"📐 لوح {idx_b + 1}/{t_sh} (هدر {wp:.1f}%)")
                except Exception as ex:
                    tg_send_msg(cid, f"❌ خطأ: {ex}")
            threading.Thread(target=process_photo_bg, args=(chat_id, file_id, dict(s)), daemon=True).start()
            return "OK", 200

        pieces_text = text if text else ""
        if not pieces_text:
            return "OK", 200

        groups = []
        for line in normalize_digits(pieces_text).splitlines():
            tokens = [t for t in re.split(r"[\s,;*×x:=]+", line.strip()) if t]
            if len(tokens) >= 2:
                l, w = int(float(tokens[0])), int(float(tokens[1]))
                qty = int(tokens[2]) if len(tokens) > 2 and tokens[2].isdigit() else 1
                le, we = parse_edges(tokens[3]) if len(tokens) > 3 else (0, 0)
                groups.append({"l": l, "w": w, "qty": qty, "le": le, "we": we, "gi": len(groups) + 1})

        if not groups:
            raise ValueError("لم أتمكن من فهم المقاسات. أرسلها بشكل: الطول العرض العدد الحواف")

        sw, sh, kerf = s["sw"], s["sh"], s["kerf"]
        pieces = [dict(g) for g in groups for _ in range(g["qty"])]
        _, bins = best_layout(pieces, sw, sh, kerf, s["rot"])
        total_sheets = len(bins)
        waste_pct = (1 - sum(p["l"] * p["w"] for p in pieces) / float(total_sheets * sw * sh)) * 100
        pvc_m = sum(p["le"] * p["l"] + p["we"] * p["w"] for p in pieces) / 1000.0
        total_tl = ((total_sheets * (s["p_sheet"] + s["p_cut"])) + (pvc_m * s["p_pvc"])) * (1 + s["margin"] / 100.0)

        curr = s["curr"]
        final_price = total_tl / 35.0 if curr == "USD" else (total_tl / 38.0 if curr == "EUR" else total_tl)

        tg_send_msg(chat_id, build_cut_summary(groups))
        inv_b64 = render_invoice_b64(s["mat"], sw, sh, len(pieces), total_sheets, waste_pct, pvc_m, 0, final_price, curr)
        tg_send_b64_photo(chat_id, inv_b64, caption=f"🧾 الفاتورة ({s['mat']}) | الألواح: {total_sheets} | الهدر: {waste_pct:.1f}%")

        for i, b in enumerate(bins):
            s_b64, w_pct = render_sheet_b64(b, i + 1, total_sheets, sw, sh, kerf)
            tg_send_b64_photo(chat_id, s_b64, caption=f"📐 لوح {i + 1}/{total_sheets} (هدر {w_pct:.1f}%)")

    except Exception as e:
        tg_send_msg(chat_id, f"❌ خطأ: {e}")

    return "OK", 200

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
