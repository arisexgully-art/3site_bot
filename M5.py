import logging
import requests
import asyncio
import sqlite3
import random
import string
import time
from urllib.parse import quote
from telegram import Update, ReplyKeyboardMarkup, KeyboardButton
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes
from typing import Optional

# --- CONFIGURATION ---
BOT_TOKEN = "8516737892:AAHDCaTuDfGfCadcTEnjKzWDqS2tmC5Gs8A"  # আপনার বটের টোকেন
ROOT_ADMIN_ID = 8018233985          # আপনার টেলিগ্রাম আইডি

# --- SITE CONFIGURATION (3 Sites) ---
SITES = {
    "oekxc":  {"base": "https://api.oekxc.com",  "host": "api.oekxc.com",  "platform": "oekxc.com",  "origin": "https://oekxc.com"},
    "sorina": {"base": "https://api.sorina.vip", "host": "api.sorina.vip", "platform": "sorina.vip", "origin": "https://sorina.vip"},
    "valeno": {"base": "https://api.valeno.vip", "host": "api.valeno.vip", "platform": "valeno.vip", "origin": "https://valeno.vip"}
}

# --- PROXY SETTINGS ---
PROXY_HOST = "eu.a455dd28c5cb69e2.abcproxy.vip"
PROXY_PORT = "4950"
BASE_PROXY_USER = "user_1769277767_30bc-zone-abc-region-IN"
PROXY_PASS = "AjqT6JPN"

# Logging
logging.basicConfig(format='%(asctime)s - %(levelname)s - %(message)s', level=logging.INFO)
logger = logging.getLogger(__name__)

# --- RUNTIME (IN-MEMORY) ---
# Per-user lock so one user's flow doesn't block others
USER_LOCKS = {}


# --- DATABASE ---
def init_db():
    conn = sqlite3.connect("multisite.db")
    c = conn.cursor()
    # Users table
    c.execute('''CREATE TABLE IF NOT EXISTS users (
                    user_id INTEGER PRIMARY KEY, 
                    role TEXT DEFAULT 'user', 
                    ref_oekxc TEXT, 
                    ref_sorina TEXT, 
                    ref_valeno TEXT,
                    username TEXT
                 )''')
    
    # Accounts table
    c.execute('''CREATE TABLE IF NOT EXISTS accounts (
                    email TEXT PRIMARY KEY,
                    password TEXT,
                    owner_id INTEGER,
                    phone TEXT,
                    created_at INTEGER,
                    
                    token_oekxc TEXT,
                    time_oekxc INTEGER DEFAULT 0,
                    alert_oekxc_24 INTEGER DEFAULT 0,
                    alert_oekxc_48 INTEGER DEFAULT 0,
                    
                    token_sorina TEXT,
                    time_sorina INTEGER DEFAULT 0,
                    alert_sorina_24 INTEGER DEFAULT 0,
                    alert_sorina_48 INTEGER DEFAULT 0,
                    
                    token_valeno TEXT,
                    time_valeno INTEGER DEFAULT 0,
                    alert_valeno_24 INTEGER DEFAULT 0,
                    alert_valeno_48 INTEGER DEFAULT 0
                 )''')
             
    # Settings table (for proxy etc.)
    c.execute('''CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT
                 )''')
    
    conn.commit()
    conn.close()

def db_query(query, args=(), fetch="none", commit=False):
    try:
        conn = sqlite3.connect("multisite.db")
        conn.row_factory = sqlite3.Row
        c = conn.cursor()
        c.execute(query, args)
        res = None
        if fetch == "one": res = c.fetchone()
        elif fetch == "all": res = c.fetchall()
        if commit: conn.commit()
        conn.close()
        return res
    except Exception as e:
        logger.error(f"DB Error: {e}")
        return None

# --- SETTINGS HELPERS ---
def get_setting(key: str, default: Optional[str] = None) -> Optional[str]:
    row = db_query("SELECT value FROM settings WHERE key = ?", (key,), fetch="one")
    return row["value"] if row and row["value"] is not None else default

def set_setting(key: str, value: str) -> None:
    db_query("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, value), commit=True)

# --- HELPERS ---
def get_rotated_proxy():
    # Read proxy config from DB if set (fallback to constants)
    proxy_host = get_setting("proxy_host", PROXY_HOST)
    proxy_port = get_setting("proxy_port", PROXY_PORT)
    base_user = get_setting("proxy_user", BASE_PROXY_USER)
    proxy_pass = get_setting("proxy_pass", PROXY_PASS)

    session_id = ''.join(random.choices(string.ascii_letters + string.digits, k=8))
    rotated_user = f"{base_user}-session-{session_id}"
    encoded_user = quote(rotated_user)
    encoded_pass = quote(proxy_pass)
    p_url = f"http://{encoded_user}:{encoded_pass}@{proxy_host}:{proxy_port}"
    return {"http": p_url, "https": p_url}

def generate_random_email():
    name = ''.join(random.choices(string.ascii_lowercase + string.digits, k=10))
    return f"{name}@gmail.com"

def generate_password():
    return "Pass" + ''.join(random.choices(string.digits, k=6))

def format_duration(seconds):
    try:
        if not seconds: return "0h 0m"
        m, s = divmod(int(seconds), 60)
        h, m = divmod(m, 60)
        return f"{h}h {m}m"
    except: return "0h 0m"

# --- UNIVERSAL API HANDLER ---
def call_api(site_key, endpoint, method="POST", payload=None, token=None, retries=5):
    site = SITES.get(site_key)
    if not site: return None
    
    url = f"{site['base']}{endpoint}"
    headers = {
        "User-Agent": "Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/144.0.0.0 Mobile Safari/537.36",
        "h5-platform": site['platform'],
        "Content-Type": "application/json",
        "Origin": site['origin'],
        "Referer": site['origin'] + "/"
    }
    if token:
        headers["x-token"] = token

    for attempt in range(1, retries + 1):
        try:
            proxies = get_rotated_proxy()
            if method == "POST":
                resp = requests.post(url, json=payload, headers=headers, proxies=proxies, timeout=20)
            else:
                resp = requests.get(url, headers=headers, proxies=proxies, timeout=20)
            
            data = resp.json()
            if data.get("code") == 0:
                return data
            
            if "frequency" in str(data.get("msg", "")).lower():
                logger.warning(f"⚠️ {site_key} Rate Limit (Try {attempt}). Rotating Proxy...")
                time.sleep(2)
                continue
                
            return data
            
        except Exception as e:
            logger.error(f"❌ {site_key} API Error: {e}")
            time.sleep(2)
            
    return None

# --- ASYNC WRAPPERS ---
async def async_api_call(site_key, endpoint, method="POST", payload=None, token=None):
    return await asyncio.to_thread(call_api, site_key, endpoint, method, payload, token)

# --- CORE LOGIC ---

async def perform_registration(ref_code, site_key, email, password):
    payload = {
        "email": email, "password": password, 
        "confirmPassword": password, "promo_code": ref_code, "source": None
    }
    res = await async_api_call(site_key, "/h5/taskBase/biz3/register", payload=payload)
    if res and res.get("code") == 0:
        return True
    return False

async def perform_login(site_key, email, password):
    payload = {"email": email, "password": password}
    res = await async_api_call(site_key, "/h5/taskBase/login", payload=payload)
    if res and res.get("code") == 0 and "token" in res.get("data", {}):
        return res["data"]["token"]
    return None

async def process_linking(update, context, site_key, email, password, phone, display_name):
    msg = await update.message.reply_text(f"🔄 **{display_name}:** Logging in...")
    
    token = await perform_login(site_key, email, password)
    if not token:
        await msg.edit_text(f"❌ **{display_name}:** Login Failed.")
        return False

    db_query(f"UPDATE accounts SET token_{site_key} = ? WHERE email = ?", (token, email), commit=True)

    await msg.edit_text(f"🔄 **{display_name}:** Requesting Code...")
    uuid = f"req_{int(time.time())}_{phone}"
    code_res = await async_api_call(site_key, "/h5/taskUser/phoneCode", payload={"uuid": uuid, "phone": phone, "type": 2}, token=token)
    
    if not code_res or code_res.get("code") != 0:
        await msg.edit_text(f"❌ **{display_name}:** Failed to get code.")
        return False
        
    code_display = code_res["data"]["phone_code"]
    await msg.edit_text(f"✅ **{display_name} Code:** `{code_display}`\n⏳ Waiting for scan (24s)...", parse_mode="Markdown")
    
    for _ in range(12):
        await asyncio.sleep(2)
        scan_res = await async_api_call(site_key, "/h5/taskUser/scanCodeResult", payload={"uuid": uuid}, token=token)
        if scan_res and scan_res.get("code") == 0:
            await msg.edit_text(f"✅ **{display_name}:** Link Successful!")
            return True
            
    await msg.edit_text(f"❌ **{display_name}:** Timeout/Failed.")
    return False



# --- NON-BLOCKING MULTI-USER LINK FLOW (BOT-BASED) ---
def _get_user_lock(user_id: int) -> asyncio.Lock:
    lock = USER_LOCKS.get(user_id)
    if lock is None:
        lock = asyncio.Lock()
        USER_LOCKS[user_id] = lock
    return lock

async def process_linking_chat(app: Application, chat_id: int, site_key: str, email: str, password: str, phone: str, display_name: str) -> bool:
    # Sends & edits messages via bot (so it can run in background task)
    msg = await app.bot.send_message(chat_id, f"🔄 **{display_name}:** Logging in...", parse_mode="Markdown")

    token = await perform_login(site_key, email, password)
    if not token:
        await msg.edit_text(f"❌ **{display_name}:** Login Failed.", parse_mode="Markdown")
        return False

    db_query(f"UPDATE accounts SET token_{site_key} = ? WHERE email = ?", (token, email), commit=True)

    await msg.edit_text(f"📩 **{display_name}:** Requesting Code...", parse_mode="Markdown")
    uuid = f"req_{int(time.time())}_{phone}"
    code_res = await async_api_call(
        site_key,
        "/h5/taskUser/phoneCode",
        payload={"uuid": uuid, "phone": phone, "type": 2},
        token=token
    )

    if not code_res or code_res.get("code") != 0:
        await msg.edit_text(f"❌ **{display_name}:** Failed to get code.", parse_mode="Markdown")
        return False

    code_display = code_res["data"]["phone_code"]
    await msg.edit_text(
        f"✅ **{display_name} Code:** `{code_display}`\n"
        f"⏳ **Waiting for scan:** 24s...",
        parse_mode="Markdown"
    )

    for _ in range(12):
        await asyncio.sleep(2)
        scan_res = await async_api_call(site_key, "/h5/taskUser/scanCodeResult", payload={"uuid": uuid}, token=token)
        if scan_res and scan_res.get("code") == 0:
            await msg.edit_text(f"✅ **{display_name}:** Link Successful! 🎉", parse_mode="Markdown")
            return True

    await msg.edit_text(f"❌ **{display_name}:** Timeout/Failed.", parse_mode="Markdown")
    return False

async def link_all_sites_flow(app: Application, chat_id: int, user_id: int, email: str, password: str, phone: str) -> None:
    # Ensures this user's linking doesn't overlap with their own other linking, but never blocks other users
    lock = _get_user_lock(user_id)
    async with lock:
        try:
            await app.bot.send_message(
                chat_id,
                "╭━━━ 🚀 **LINK PROCESS STARTED** 🚀 ━━━╮\n"
                f"│ 📱 **Phone:** `{phone}`\n"
                "│ 🔗 **Sites:** Oekxc • Sorina • Valneo\n"
                "╰━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━╯",
                parse_mode="Markdown"
            )

            ok1 = await process_linking_chat(app, chat_id, "oekxc", email, password, phone, "Oekxc")
            if ok1:
                await asyncio.sleep(10)
                ok2 = await process_linking_chat(app, chat_id, "sorina", email, password, phone, "Sorina")
                if ok2:
                    await asyncio.sleep(10)
                    ok3 = await process_linking_chat(app, chat_id, "valeno", email, password, phone, "Valneo")
                    if ok3:
                        await app.bot.send_message(
                            chat_id,
                            "╭━━━ 🎉 **ALL SITES LINKED** 🎉 ━━━╮\n"
                            f"│ ✅ `{phone}`\n"
                            "╰━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━╯",
                            parse_mode="Markdown"
                        )
                    else:
                        await app.bot.send_message(
                            chat_id,
                            "⚠️ **Valneo failed**, but others linked. ✅",
                            parse_mode="Markdown"
                        )
                else:
                    await app.bot.send_message(chat_id, "⚠️ **Sorina failed.** Stopping. ❌", parse_mode="Markdown")
            else:
                await app.bot.send_message(chat_id, "⚠️ **Oekxc failed.** Stopping. ❌", parse_mode="Markdown")
        except Exception as e:
            logger.error(f"Link Flow Error: {e}")
            try:
                await app.bot.send_message(chat_id, "❌ **Linking Error occurred.** Please try again.", parse_mode="Markdown")
            except Exception:
                pass

# --- MONITOR TASK ---

async def monitor_task(app):
    logger.info("🚀 Background Monitor Started (3 Sites)...")
    while True:
        try:
            accounts = db_query("SELECT * FROM accounts", fetch="all")
            if accounts:
                logger.info(f"♻️ Checking {len(accounts)} accounts...")
                
                for acc in accounts:
                    email = acc['email']
                    pwd = acc['password']
                    phone = acc['phone']
                    
                    if not phone: continue

                    for site_key in SITES.keys():
                        token = await perform_login(site_key, email, pwd)
                        if not token: continue
                        
                        db_query(f"UPDATE accounts SET token_{site_key} = ? WHERE email = ?", (token, email), commit=True)
                        
                        list_res = await async_api_call(site_key, "/h5/taskUser/bindWsList", method="GET", token=token)
                        
                        if list_res and list_res.get("code") == 0:
                            data_list = list_res.get("data", [])
                            api_phones = {str(item['phone']): int(item.get('online_time', 0)) for item in data_list}
                            
                            if phone not in api_phones:
                                try: await app.bot.send_message(acc['owner_id'], f"⚠️ **Unlink Alert [{site_key.upper()}]**\nPhone: `{phone}`")
                                except: pass
                            else:
                                server_time = api_phones[phone]
                                db_query(f"UPDATE accounts SET time_{site_key} = ? WHERE email = ?", (server_time, email), commit=True)
                                
                                alert_24 = acc[f'alert_{site_key}_24']
                                alert_48 = acc[f'alert_{site_key}_48']
                                
                                if server_time >= 86400 and alert_24 == 0:
                                    db_query(f"UPDATE accounts SET alert_{site_key}_24 = 1 WHERE email = ?", (email,), commit=True)
                                    try: await app.bot.send_message(acc['owner_id'], f"✅ **24h Done [{site_key.upper()}]**\n📱 `{phone}`", parse_mode="Markdown")
                                    except: pass
                                    
                                if server_time >= 172800 and alert_48 == 0:
                                    db_query(f"UPDATE accounts SET alert_{site_key}_48 = 1 WHERE email = ?", (email,), commit=True)
                                    try: await app.bot.send_message(acc['owner_id'], f"🔥 **48h Done [{site_key.upper()}]**\n📱 `{phone}`", parse_mode="Markdown")
                                    except: pass
                        
                        await asyncio.sleep(2)

            await asyncio.sleep(300)
        except Exception as e:
            logger.error(f"Monitor Error: {e}")
            await asyncio.sleep(10)

# --- BOT HANDLERS ---

def get_role(user_id):
    res = db_query("SELECT role FROM users WHERE user_id = ?", (user_id,), fetch="one")
    return res['role'] if res else None

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    uname = update.effective_user.username or ""

    # Root admin always allowed + forced admin role
    if user_id == ROOT_ADMIN_ID:
        db_query(
            "INSERT OR REPLACE INTO users (user_id, role, username) VALUES (?, 'admin', ?)",
            (user_id, uname or "RootAdmin"),
            commit=True
        )
    else:
        # Access control
        existing = db_query("SELECT role FROM users WHERE user_id = ?", (user_id,), fetch="one")
        if not existing:
            await update.message.reply_text("⛔ **Access Denied.**\nOnly admin-approved users can use this bot.", parse_mode="Markdown")
            return
        if uname:
            db_query("UPDATE users SET username=? WHERE user_id=?", (uname, user_id), commit=True)

    role = get_role(user_id)
    if not role:
        await update.message.reply_text("⛔ Access Denied.")
        return

    kb = [
        [KeyboardButton("📝 Set Ref Code"), KeyboardButton("🆕 Create Account")]
    ]
    if role == 'admin':
        kb.append([KeyboardButton("👮 Admin Panel")])

    await update.message.reply_text(
        "👋 **Welcome to Multi-Site Bot!**\nManage Oekxc, Sorina & Valneo.",
        reply_markup=ReplyKeyboardMarkup(kb, resize_keyboard=True),
        parse_mode="Markdown"
    )


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text
    user_id = update.effective_user.id
    role = get_role(user_id)
    state = context.user_data.get('state')

    if not role: return

    # --- MENU & ADMIN ---
    if text == "🔙 Back":
        context.user_data.clear()
        await start(update, context)
        return

    if text == "👮 Admin Panel" and role == 'admin':
        kb = [
            [KeyboardButton("➕ Add User"), KeyboardButton("➖ Remove User")],
            [KeyboardButton("➕ Add Admin"), KeyboardButton("➖ Remove Admin")],
            [KeyboardButton("➕ Add Proxy")],
            [KeyboardButton("👥 User List"), KeyboardButton("🔙 Back")]
        ]
        await update.message.reply_text("👮 Admin Panel", reply_markup=ReplyKeyboardMarkup(kb, resize_keyboard=True))
        return

    # Admin Logic
    if role == 'admin':
        if text == "👥 User List":
            users = db_query("SELECT * FROM users", fetch="all")
            msg = "👥 **Users:**\n"
            for u in users: msg += f"`{u['user_id']}` | {u['role']}\n"
            await update.message.reply_text(msg, parse_mode="Markdown")
            return
            
        if text in ["➕ Add User", "➖ Remove User", "➕ Add Admin", "➖ Remove Admin"]:
            context.user_data['admin_action'] = text
            await update.message.reply_text("✍️ Enter User ID:")
            return

        if text == "➕ Add Proxy":
            context.user_data['admin_action'] = "ADD_PROXY"
            await update.message.reply_text(
                "🧩 Send proxy details in this format:\n`host:port|user|pass`\n\nExample:\n`eu.example.com:4950|myuser-zone-IN|mypassword`",
                parse_mode="Markdown"
            )
            return

        # --- Admin action execution ---
        act = context.user_data.get('admin_action')

        if act in ["➕ Add User", "➖ Remove User", "➕ Add Admin", "➖ Remove Admin"] and text.isdigit():
            tid = int(text)

            if act == "➕ Add User":
                db_query(
                    "INSERT OR IGNORE INTO users (user_id, role) VALUES (?, 'user')",
                    (tid,),
                    commit=True
                )
                await update.message.reply_text("✅ User added.")

            elif act == "➖ Remove User":
                db_query("DELETE FROM users WHERE user_id = ?", (tid,), commit=True)
                await update.message.reply_text("❌ User removed.")

            elif act in ["➕ Add Admin", "➖ Remove Admin"]:
                if user_id != ROOT_ADMIN_ID:
                    await update.message.reply_text("⛔ Only **Root Admin** can add/remove admins.", parse_mode="Markdown")
                else:
                    if act == "➕ Add Admin":
                        db_query(
                            "INSERT OR REPLACE INTO users (user_id, role) VALUES (?, 'admin')",
                            (tid,),
                            commit=True
                        )
                        await update.message.reply_text("✅ Admin added.")
                    else:
                        db_query(
                            "INSERT OR REPLACE INTO users (user_id, role) VALUES (?, 'user')",
                            (tid,),
                            commit=True
                        )
                        await update.message.reply_text("✅ Admin removed (set to user).")

            context.user_data['admin_action'] = None
            return

        if act == "ADD_PROXY":
            raw = text.strip()
            try:
                hostport, puser, ppass = raw.split("|", 2)
                host, port = hostport.split(":", 1)
                host = host.strip()
                port = port.strip()
                puser = puser.strip()
                ppass = ppass.strip()

                if not host or not port or not puser or not ppass:
                    raise ValueError("Empty field")

                set_setting("proxy_host", host)
                set_setting("proxy_port", port)
                set_setting("proxy_user", puser)
                set_setting("proxy_pass", ppass)

                await update.message.reply_text("✅ Proxy saved. Bot will use this proxy from now on.")
            except Exception:
                await update.message.reply_text("❌ Invalid format. Use: `host:port|user|pass`", parse_mode="Markdown")

            context.user_data['admin_action'] = None
            return

    # --- REF CODE ---
    if text == "📝 Set Ref Code":
        context.user_data['state'] = 'REF_OEKXC'
        await update.message.reply_text("1️⃣ Enter **Oekxc** Referral Code:", parse_mode="Markdown")
        return

    if state == 'REF_OEKXC':
        context.user_data['temp_ref_oekxc'] = text.strip()
        context.user_data['state'] = 'REF_SORINA'
        await update.message.reply_text("2️⃣ Enter **Sorina** Referral Code:", parse_mode="Markdown")
        return

    if state == 'REF_SORINA':
        context.user_data['temp_ref_sorina'] = text.strip()
        context.user_data['state'] = 'REF_VALENO'
        await update.message.reply_text("3️⃣ Enter **Valneo** Referral Code:", parse_mode="Markdown")
        return

    if state == 'REF_VALENO':
        ref_valeno = text.strip()
        ref_oekxc = context.user_data['temp_ref_oekxc']
        ref_sorina = context.user_data['temp_ref_sorina']
        
        db_query("UPDATE users SET ref_oekxc=?, ref_sorina=?, ref_valeno=? WHERE user_id=?", 
                 (ref_oekxc, ref_sorina, ref_valeno, user_id), commit=True)
        
        context.user_data['state'] = None
        await update.message.reply_text("✅ All Referral Codes Saved!", parse_mode="Markdown")
        return

    # --- CREATE ACCOUNT ---
    if text == "🆕 Create Account":
        u = db_query("SELECT * FROM users WHERE user_id=?", (user_id,), fetch="one")
        if not u or not u['ref_oekxc']:
            await update.message.reply_text("⚠️ Please **Set Ref Codes** first!")
            return
        
        msg = await update.message.reply_text("🔄 **Creating Accounts on 3 Sites...**", parse_mode="Markdown")
        
        email = generate_random_email()
        password = generate_password()
        
        res1, res2, res3 = await asyncio.gather(
            perform_registration(u['ref_oekxc'], "oekxc", email, password),
            perform_registration(u['ref_sorina'], "sorina", email, password),
            perform_registration(u['ref_valeno'], "valeno", email, password)
        )
        
        status_msg = f"📧 `{email}`\n🔑 `{password}`\n\n"
        status_msg += f"1️⃣ Oekxc: {'✅' if res1 else '❌'}\n"
        status_msg += f"2️⃣ Sorina: {'✅' if res2 else '❌'}\n"
        status_msg += f"3️⃣ Valneo: {'✅' if res3 else '❌'}\n\n"
        status_msg += "👇 **Send Phone Number to Link:**"
        
        db_query("INSERT INTO accounts (email, password, owner_id, created_at) VALUES (?,?,?,?)", 
                 (email, password, user_id, int(time.time())), commit=True)
        
        context.user_data['active_email'] = email
        context.user_data['active_pass'] = password
        context.user_data['state'] = 'WAIT_PHONE'
        
        await msg.edit_text(status_msg, parse_mode="Markdown")
        return

    # --- LINKING NUMBER ---
    if state == 'WAIT_PHONE':
        phone = text.strip()
        email = context.user_data.get('active_email')
        password = context.user_data.get('active_pass')

        db_query("UPDATE accounts SET phone=? WHERE email=?", (phone, email), commit=True)

        # ✅ Non-blocking: run linking in background so other users won't wait
        chat_id = update.effective_chat.id
        task = asyncio.create_task(link_all_sites_flow(context.application, chat_id, user_id, email, password, phone))
        context.user_data['link_task'] = task

        # Clear state immediately so user can keep using the bot
        context.user_data['state'] = None

        await update.message.reply_text(
            "╭━━━ 🚀 **LINK STARTED** 🚀 ━━━╮\n"
            f"│ 📱 **Phone:** `{phone}`\n"
            "│ ⏳ **Running in background...**\n"
            "│ ✅ You don't need to wait — you can use other menus.\n"
            "╰━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━╯",
            parse_mode="Markdown"
        )
        return

# --- MAIN ---
def main():
    init_db()
    app = Application.builder().token(BOT_TOKEN).concurrent_updates(64).build()
    
    app.add_handler(CommandHandler("start", start))
    app.add_handler(MessageHandler(filters.TEXT, handle_message))
    
    print("🚀 Multi-Site Bot Started (FIXED)...")
    app.run_polling()

if __name__ == "__main__":
    main()