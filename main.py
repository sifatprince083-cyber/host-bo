#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
File Hosting Bot — Full Version
Features:
- File hosting (Python/JS/ZIP)
- Auto-install dependencies
- Package installer
- Ban / Unban system (in bot only)
- New user notification to channel (no buttons)
"""

import os
import sys
import re
import subprocess
import threading
import time
import shutil
import zipfile
import tarfile
import sqlite3
import ast
import importlib
import html as html_lib
import logging
from datetime import datetime, timezone

# =========================================================
# 🔧 CONFIG
# =========================================================

# 🔑 আপনার বট টোকেন (@BotFather থেকে নিন)
BOT_TOKEN = "8803415172:AAH6bkEA3OHG5taS3-TNlAmX2yvGcaOnUZk"

# 👑 আপনার Telegram ID
OWNER_ID = 7519882460

# 🔔 নতুন ইউজার নোটিফিকেশন চ্যানেল (খালি রাখলে বন্ধ থাকবে)
NEW_USER_CHANNEL = "-1004414834722"

# 📞 সাপোর্ট
SUPPORT_CONTACT = "@SHOFI_CODEX"

# ⚙️ Limits
CPU_THRESHOLD = 95.0
MEMORY_THRESHOLD = 95.0
MAX_RUNNING_PROCESSES = 30
MAX_FILES_PER_USER = 30000

# =========================================================
# Auto install packages
# =========================================================
def install_requirements():
    for pkg in ["pyTelegramBotAPI", "requests", "psutil"]:
        try:
            if pkg == "pyTelegramBotAPI":
                import telebot  # noqa
            elif pkg == "psutil":
                import psutil  # noqa
            elif pkg == "requests":
                import requests  # noqa
            print(f"✅ {pkg} already installed")
        except ImportError:
            print(f"📦 Installing {pkg}...")
            try:
                subprocess.check_call([sys.executable, "-m", "pip", "install", pkg])
                print(f"✅ {pkg} installed")
            except Exception as e:
                print(f"❌ Failed to install {pkg}: {e}")


install_requirements()

import psutil  # noqa
import telebot  # noqa
from telebot.types import (
    InlineKeyboardMarkup, InlineKeyboardButton,
    ReplyKeyboardMarkup, KeyboardButton,
)

# =========================================================
# Logging
# =========================================================
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO,
)
logging.getLogger("TeleBot").setLevel(logging.CRITICAL)
logger = logging.getLogger(__name__)


def now_utc():
    return datetime.now(timezone.utc)


def now_iso():
    return now_utc().isoformat()


# Directories
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
DB_PATH = os.path.join(DATA_DIR, "metadata.db")
UPLOADS_DIR = os.path.join(DATA_DIR, "uploads")
LOGS_DIR = os.path.join(DATA_DIR, "logs")
TEMP_DIR = os.path.join(DATA_DIR, "temp")

for d in [DATA_DIR, UPLOADS_DIR, LOGS_DIR, TEMP_DIR]:
    os.makedirs(d, exist_ok=True)

START_TIME = now_utc()

# Database
conn = sqlite3.connect(DB_PATH, check_same_thread=False)
conn.row_factory = sqlite3.Row
db_lock = threading.Lock()


def init_db():
    with db_lock:
        cur = conn.cursor()
        cur.execute('''CREATE TABLE IF NOT EXISTS files(
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER,
            username TEXT, filename TEXT, orig_name TEXT, path TEXT,
            uploaded_at TEXT, file_type TEXT, pid INTEGER,
            status TEXT DEFAULT 'Stopped')''')
        cur.execute('''CREATE TABLE IF NOT EXISTS runs(
            id INTEGER PRIMARY KEY AUTOINCREMENT, file_id INTEGER,
            started_at TEXT, finished_at TEXT, pid INTEGER,
            log_path TEXT, exit_code INTEGER)''')
        cur.execute('''CREATE TABLE IF NOT EXISTS users(
            user_id INTEGER PRIMARY KEY, username TEXT,
            joined_at TEXT, last_seen TEXT)''')
        cur.execute('''CREATE TABLE IF NOT EXISTS banned_users(
            user_id INTEGER PRIMARY KEY, banned_at TEXT,
            banned_by INTEGER, reason TEXT)''')
        conn.commit()


init_db()


# ---------- DB helpers ----------
def add_file_record(user_id, username, filename, orig_name, path, file_type):
    with db_lock:
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO files (user_id, username, filename, orig_name, path, "
            "uploaded_at, file_type) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (user_id, username, filename, orig_name, path, now_iso(), file_type))
        conn.commit()
        return cur.lastrowid


def list_user_files(user_id):
    cur = conn.cursor()
    cur.execute("SELECT id, filename, orig_name, uploaded_at, file_type, "
                "status, pid FROM files WHERE user_id=? ORDER BY id DESC",
                (user_id,))
    return cur.fetchall()


def get_file_record(file_id):
    cur = conn.cursor()
    cur.execute("SELECT * FROM files WHERE id=?", (file_id,))
    return cur.fetchone()


def remove_file_record(file_id):
    with db_lock:
        cur = conn.cursor()
        cur.execute("DELETE FROM files WHERE id=?", (file_id,))
        conn.commit()


def record_run_start(file_id, pid, log_path):
    with db_lock:
        cur = conn.cursor()
        cur.execute("INSERT INTO runs (file_id, started_at, pid, log_path) "
                    "VALUES (?, ?, ?, ?)",
                    (file_id, now_iso(), pid, log_path))
        conn.commit()
        return cur.lastrowid


def record_run_finish(run_id, exit_code):
    with db_lock:
        cur = conn.cursor()
        cur.execute("UPDATE runs SET finished_at=?, exit_code=? WHERE id=?",
                    (now_iso(), exit_code, run_id))
        conn.commit()


def update_file_status(file_id, pid, status):
    with db_lock:
        cur = conn.cursor()
        cur.execute("UPDATE files SET pid=?, status=? WHERE id=?",
                    (pid, status, file_id))
        conn.commit()


# ---------- Ban helpers ----------
def is_user_banned(user_id):
    with db_lock:
        cur = conn.cursor()
        cur.execute("SELECT * FROM banned_users WHERE user_id=?", (user_id,))
        return cur.fetchone() is not None


def ban_user(user_id, banned_by, reason=None):
    with db_lock:
        cur = conn.cursor()
        try:
            cur.execute("INSERT INTO banned_users "
                        "(user_id, banned_at, banned_by, reason) "
                        "VALUES (?, ?, ?, ?)",
                        (user_id, now_iso(), banned_by,
                         reason or "No reason provided"))
            conn.commit()
            return True
        except sqlite3.IntegrityError:
            return False


def unban_user(user_id):
    with db_lock:
        cur = conn.cursor()
        cur.execute("DELETE FROM banned_users WHERE user_id=?", (user_id,))
        conn.commit()
        return cur.rowcount > 0


def get_banned_users():
    with db_lock:
        cur = conn.cursor()
        cur.execute("SELECT user_id, banned_at, reason FROM banned_users "
                    "ORDER BY banned_at DESC")
        return cur.fetchall()


# ---------- Process management ----------
processes = {}
proc_lock = threading.Lock()


def get_system_load():
    try:
        cpu = psutil.cpu_percent(interval=0.1)
        mem = psutil.virtual_memory().percent
        return float(cpu), float(mem), int(len(processes))
    except Exception:
        return 0.0, 0.0, 0


def should_stop_due_to_load():
    load, memory, count = get_system_load()
    if count >= MAX_RUNNING_PROCESSES:
        return True, f"Too many processes ({count})"
    if load >= CPU_THRESHOLD:
        return True, f"High CPU ({load}%)"
    if memory >= MEMORY_THRESHOLD:
        return True, f"High RAM ({memory}%)"
    return False, None


# ---------- File utils ----------
def get_file_type(filename):
    if not filename:
        return "unknown"
    n = filename.lower()
    if n.endswith(".py"):
        return "python"
    if n.endswith(".js"):
        return "javascript"
    if n.endswith(".zip"):
        return "zip"
    if any(n.endswith(e) for e in [".tar", ".tar.gz", ".tgz"]):
        return "archive"
    return "unknown"


def extract_archive(path, out):
    try:
        if path.lower().endswith(".zip"):
            with zipfile.ZipFile(path, 'r') as z:
                z.extractall(out)
        elif path.lower().endswith((".tar.gz", ".tgz")):
            with tarfile.open(path, 'r:gz') as t:
                t.extractall(out)
        elif path.lower().endswith(".tar"):
            with tarfile.open(path, 'r') as t:
                t.extractall(out)
        else:
            return False, "Unsupported"
        return True, None
    except Exception as e:
        return False, str(e)


def find_main_file(directory):
    priority = ["main.py", "bot.py", "app.py", "server.py", "index.py",
                "script.py", "main.js", "bot.js", "app.js", "server.js",
                "index.js", "script.js"]
    for name in priority:
        p = os.path.join(directory, name)
        if os.path.isfile(p):
            return p
    for root, _, files in os.walk(directory):
        for name in priority:
            if name in files:
                return os.path.join(root, name)
    for root, _, files in os.walk(directory):
        for f in files:
            if f.endswith((".py", ".js")):
                return os.path.join(root, f)
    return None


def install_requirements_from_file(req_path, chat_id, name):
    try:
        if not os.path.exists(req_path):
            return False, "requirements.txt not found"
        with open(req_path) as f:
            reqs = [l.strip() for l in f if l.strip() and not l.startswith('#')]
        if not reqs:
            return True, "No requirements"
        ok, fail, failed = 0, 0, []
        for pkg in reqs:
            try:
                r = subprocess.run([sys.executable, "-m", "pip", "install", pkg],
                                   capture_output=True, text=True, timeout=120)
                if r.returncode == 0:
                    ok += 1
                else:
                    fail += 1
                    failed.append(pkg)
            except Exception as e:
                fail += 1
                failed.append(f"{pkg} ({e})")
        msg = f"Installed {ok}"
        if fail:
            msg += f", failed {fail}: {', '.join(failed[:5])}"
        return fail == 0, msg
    except Exception as e:
        return False, str(e)


def extract_imports(path):
    imports = set()
    try:
        with open(path, 'r', encoding='utf-8') as f:
            content = f.read()
        tree = ast.parse(content)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    imports.add(a.name.split('.')[0])
            elif isinstance(node, ast.ImportFrom):
                if node.module and node.level == 0:
                    imports.add(node.module.split('.')[0])
    except Exception:
        pass
    return imports


def install_missing_imports(imports, chat_id, name):
    missing = []
    for m in imports:
        try:
            importlib.import_module(m)
        except ImportError:
            missing.append(m)
    if not missing:
        return True, "All imports OK"
    pip_map = {'telebot': 'pyTelegramBotAPI', 'PIL': 'Pillow',
               'cv2': 'opencv-python', 'Crypto': 'pycryptodome',
               'bs4': 'beautifulsoup4'}
    ok, fail, failed = 0, 0, []
    for m in missing:
        pkg = pip_map.get(m, m)
        try:
            r = subprocess.run([sys.executable, "-m", "pip", "install", pkg],
                               capture_output=True, text=True, timeout=120)
            if r.returncode == 0:
                ok += 1
            else:
                fail += 1
                failed.append(m)
        except Exception:
            fail += 1
            failed.append(m)
    msg = f"Installed {ok}"
    if fail:
        msg += f", failed {fail}: {', '.join(failed)}"
    return fail == 0, msg


# Package install with validation
PKG_PATTERN = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._\-]*$')

MENU_BUTTONS = {
    "📤 Upload File", "📁 My Files", "✏️ Edit Files", "⚡ Bot Speed",
    "📊 Statistics", "📦 Install Package", "📋 My Packages",
    "📞 Contact Owner",
}


def install_python_package(package_name, chat_id, user_id):
    if package_name in MENU_BUTTONS:
        bot.send_message(chat_id,
                         "⚠️ এটা মেনু বাটন, প্যাকেজ না!\n\n"
                         "📦 সঠিক নাম পাঠান: <code>numpy</code>, "
                         "<code>pandas</code>, <code>requests</code>",
                         parse_mode="HTML")
        return False

    if not PKG_PATTERN.match(package_name):
        bot.send_message(chat_id,
                         f"❌ Invalid package: <code>{html_lib.escape(package_name)}</code>",
                         parse_mode="HTML")
        return False

    try:
        bot.send_message(chat_id,
                         f"📦 Installing <code>{html_lib.escape(package_name)}</code>...",
                         parse_mode="HTML")
        p = subprocess.Popen([sys.executable, "-m", "pip", "install", package_name],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             text=True)
        stdout, stderr = p.communicate(timeout=300)
        if p.returncode == 0:
            out = (stdout or "")[:400]
            bot.send_message(chat_id,
                             f"✅ Installed: <b>{html_lib.escape(package_name)}</b>\n\n"
                             f"<pre>{html_lib.escape(out)}</pre>",
                             parse_mode="HTML")
            return True
        else:
            err = (stderr or "")[:400]
            bot.send_message(chat_id,
                             f"❌ Failed: <b>{html_lib.escape(package_name)}</b>\n\n"
                             f"<pre>{html_lib.escape(err)}</pre>",
                             parse_mode="HTML")
            return False
    except subprocess.TimeoutExpired:
        p.kill()
        bot.send_message(chat_id,
                         f"❌ Timeout installing <code>{html_lib.escape(package_name)}</code>",
                         parse_mode="HTML")
        return False
    except Exception as e:
        bot.send_message(chat_id,
                         f"❌ Error: <code>{html_lib.escape(str(e))}</code>",
                         parse_mode="HTML")
        return False


def list_installed_packages(chat_id):
    try:
        r = subprocess.run([sys.executable, "-m", "pip", "list"],
                           capture_output=True, text=True, timeout=30)
        if r.returncode == 0:
            lines = r.stdout.split('\n')[:50]
            txt = '\n'.join(lines)
            bot.send_message(chat_id,
                             f"📋 Packages:\n<pre>{html_lib.escape(txt)}</pre>",
                             parse_mode="HTML")
        else:
            bot.send_message(chat_id, "❌ Failed to list")
    except Exception as e:
        bot.send_message(chat_id, f"❌ Error: {e}")


# =========================================================
# Telegram Bot
# =========================================================
bot = telebot.TeleBot(BOT_TOKEN, parse_mode="HTML")


# ---------- New User Notification (NO BUTTONS) ----------
def notify_new_user(user_id, username, first_name, last_name=None, total=0):
    """নতুন ইউজার হলে চ্যানেলে শুধু জয়েন ইনফো পাঠায় — কোনো বাটন নেই"""
    if not NEW_USER_CHANNEL or not NEW_USER_CHANNEL.strip():
        return
    try:
        full_name = f"{first_name or ''} {last_name or ''}".strip() or "Unknown"
        uname = f"@{html_lib.escape(username)}" if username else "—"

        text = (
            f"🆕 <b>নতুন ইউজার জয়েন করেছে</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━━━\n"
            f"👤 <b>নাম:</b> {html_lib.escape(full_name)}\n"
            f"🆔 <b>আইডি:</b> <code>{user_id}</code>\n"
            f"📛 <b>ইউজারনেম:</b> {uname}\n"
            f"📅 <b>সময়:</b> {now_utc().strftime('%d %b %Y, %I:%M %p')}\n"
            f"👥 <b>মোট ইউজার:</b> {total}"
        )

        # ✅ কোনো reply_markup নেই — শুধু টেক্সট
        bot.send_message(
            NEW_USER_CHANNEL, text,
            parse_mode="HTML",
            disable_web_page_preview=True
        )
    except Exception as e:
        logger.error(f"Channel notify failed: {e}")


def safe_edit_or_send(chat_id, mid, text, markup=None):
    try:
        bot.edit_message_text(text, chat_id, mid, reply_markup=markup,
                              parse_mode="HTML")
    except Exception:
        try:
            bot.send_message(chat_id, text, reply_markup=markup,
                             parse_mode="HTML")
        except Exception as e:
            logger.error(f"Send failed: {e}")


def check_user_not_banned(func):
    def wrapper(message, *args, **kwargs):
        try:
            uid = message.from_user.id
            if uid == OWNER_ID:
                return func(message, *args, **kwargs)
            if is_user_banned(uid):
                bot.reply_to(
                    message,
                    f"🚫 <b>You are banned from this bot!</b>\n\n"
                    f"Contact: {SUPPORT_CONTACT}")
                return
            return func(message, *args, **kwargs)
        except Exception as e:
            logger.error(f"Ban check error: {e}")
    return wrapper


def main_menu_kb():
    kb = ReplyKeyboardMarkup(resize_keyboard=True, row_width=2)
    kb.add(KeyboardButton("📤 Upload File"), KeyboardButton("📁 My Files"))
    kb.add(KeyboardButton("✏️ Edit Files"), KeyboardButton("⚡ Bot Speed"))
    kb.add(KeyboardButton("📊 Statistics"), KeyboardButton("📦 Install Package"))
    kb.add(KeyboardButton("📋 My Packages"), KeyboardButton("📞 Contact Owner"))
    return kb


def file_actions_kb(file_id, running=False):
    kb = InlineKeyboardMarkup(row_width=2)
    if running:
        kb.row(
            InlineKeyboardButton("⏹ Stop", callback_data=f"stop:{file_id}"),
            InlineKeyboardButton("🔁 Restart", callback_data=f"restart:{file_id}"))
    else:
        kb.row(
            InlineKeyboardButton("▶️ Start", callback_data=f"start:{file_id}"),
            InlineKeyboardButton("🔁 Restart", callback_data=f"restart:{file_id}"))
    kb.row(
        InlineKeyboardButton("✏️ Rename", callback_data=f"edit:{file_id}"),
        InlineKeyboardButton("🗑 Delete", callback_data=f"delete:{file_id}"))
    kb.row(
        InlineKeyboardButton("📄 Logs", callback_data=f"logs:{file_id}"),
        InlineKeyboardButton("⬅️ Back", callback_data="back_to_files"))
    return kb


@bot.message_handler(commands=['start', 'help'])
@check_user_not_banned
def start_handler(message):
    try:
        user = message.from_user
        uid = user.id

        with db_lock:
            cur = conn.cursor()
            cur.execute("SELECT user_id FROM users WHERE user_id=?", (uid,))
            is_new = cur.fetchone() is None

        with db_lock:
            cur = conn.cursor()
            cur.execute("INSERT OR REPLACE INTO users "
                        "(user_id, username, joined_at, last_seen) "
                        "VALUES (?, ?, ?, ?)",
                        (uid, user.username or "", now_iso(), now_iso()))
            conn.commit()
            cur.execute("SELECT COUNT(*) FROM users")
            total = cur.fetchone()[0] or 0

        if is_new:
            notify_new_user(
                uid,
                user.username or "",
                user.first_name or "",
                user.last_name or "",
                total
            )

        files = list_user_files(uid)
        welcome = (
            f"Welcome <b>{html_lib.escape(user.first_name or 'User')}</b>\n"
            f"Your ID: <code>{uid}</code>\n"
            f"Files: {len(files)}/{MAX_FILES_PER_USER}\n\n"
            f"Features:\n"
            f"• Host Python &amp; JS scripts\n"
            f"• Auto-install dependencies\n"
            f"• Install any Python package\n"
            f"• Rename files\n"
            f"• 24/7 operation\n"
            f"• Real-time logs"
        )
        bot.send_message(message.chat.id, welcome, reply_markup=main_menu_kb())
    except Exception as e:
        logger.error(f"start error: {e}")


# ---------- Ban commands ----------
@bot.message_handler(commands=['ban'])
def ban_cmd(message):
    if message.from_user.id != OWNER_ID:
        bot.reply_to(message, "❌ Unauthorized")
        return
    parts = message.text.split(maxsplit=2)
    if len(parts) < 2:
        bot.reply_to(message, "Usage: /ban &lt;user_id&gt; [reason]")
        return
    try:
        target = int(parts[1].split()[0])
    except ValueError:
        bot.reply_to(message, "❌ Invalid ID")
        return
    reason = parts[2] if len(parts) > 2 else "No reason"
    if is_user_banned(target):
        bot.reply_to(message, f"⚠️ {target} already banned")
        return
    if ban_user(target, OWNER_ID, reason):
        bot.reply_to(message,
                     f"✅ Banned <code>{target}</code>\n📝 {html_lib.escape(reason)}")
        try:
            bot.send_message(target,
                             f"🚫 You have been banned\n📝 {reason}\n"
                             f"Contact: {SUPPORT_CONTACT}")
        except Exception:
            pass


@bot.message_handler(commands=['unban'])
def unban_cmd(message):
    if message.from_user.id != OWNER_ID:
        bot.reply_to(message, "❌ Unauthorized")
        return
    parts = message.text.split()
    if len(parts) < 2:
        bot.reply_to(message, "Usage: /unban &lt;user_id&gt;")
        return
    try:
        target = int(parts[1])
    except ValueError:
        bot.reply_to(message, "❌ Invalid ID")
        return
    if not is_user_banned(target):
        bot.reply_to(message, f"⚠️ {target} not banned")
        return
    if unban_user(target):
        bot.reply_to(message, f"✅ Unbanned <code>{target}</code>")
        try:
            bot.send_message(target, "✅ You have been unbanned!")
        except Exception:
            pass


@bot.message_handler(commands=['bannedlist'])
def banned_list_cmd(message):
    if message.from_user.id != OWNER_ID:
        bot.reply_to(message, "❌ Unauthorized")
        return
    users = get_banned_users()
    if not users:
        bot.reply_to(message, "📋 No banned users")
        return
    text = "🚫 <b>Banned Users</b>\n\n"
    for i, u in enumerate(users, 1):
        text += (f"{i}. <code>{u['user_id']}</code>\n"
                 f"   {html_lib.escape(str(u['banned_at'])[:19])} — "
                 f"{html_lib.escape(str(u['reason']))}\n\n")
    if len(text) > 4000:
        text = text[:4000] + "..."
    bot.reply_to(message, text)


@bot.message_handler(commands=['users'])
def users_cmd(message):
    if message.from_user.id != OWNER_ID:
        bot.reply_to(message, "❌ Unauthorized")
        return
    with db_lock:
        cur = conn.cursor()
        cur.execute("SELECT user_id, username, joined_at FROM users "
                    "ORDER BY joined_at DESC LIMIT 30")
        rows = cur.fetchall()
    if not rows:
        bot.reply_to(message, "No users yet")
        return
    txt = "👥 <b>Recent Users (30)</b>\n\n"
    for r in rows:
        txt += f"🆔 <code>{r['user_id']}</code>"
        if r['username']:
            txt += f" — @{html_lib.escape(r['username'])}"
        txt += "\n"
    bot.reply_to(message, txt[:4000])


@bot.message_handler(func=lambda m: m.text and m.text.lower().startswith('user1 '))
def user1_cmd(message):
    if message.from_user.id != OWNER_ID:
        return
    parts = message.text.split(maxsplit=2)
    if len(parts) < 3:
        bot.reply_to(message, "Usage: User1 &lt;id&gt; &lt;msg&gt;")
        return
    try:
        target = int(parts[1])
        bot.send_message(target, parts[2])
        bot.reply_to(message, f"✅ Sent to {target}")
    except Exception as e:
        bot.reply_to(message, f"❌ {e}")


@bot.message_handler(func=lambda m: m.text and m.text.lower().startswith('userall '))
def userall_cmd(message):
    if message.from_user.id != OWNER_ID:
        return
    parts = message.text.split(maxsplit=1)
    if len(parts) < 2:
        bot.reply_to(message, "Usage: UserAll &lt;msg&gt;")
        return
    msg = parts[1]
    with db_lock:
        cur = conn.cursor()
        cur.execute("SELECT user_id FROM users")
        users = cur.fetchall()
    bot.reply_to(message, f"📤 Sending to {len(users)} users...")

    def send_all():
        ok, fail = 0, 0
        for u in users:
            try:
                bot.send_message(u["user_id"], f"📢 {msg}")
                ok += 1
            except Exception:
                fail += 1
            time.sleep(0.05)
        bot.send_message(OWNER_ID, f"✅ Broadcast: {ok} ok, {fail} fail")

    threading.Thread(target=send_all, daemon=True).start()


@bot.message_handler(func=lambda m: m.text == "📁 My Files")
@check_user_not_banned
def my_files_handler(message):
    send_files_list(message.chat.id, message.from_user.id)


def send_files_list(chat_id, uid):
    files = list_user_files(uid)
    if not files:
        bot.send_message(chat_id, "No files yet.")
        return
    kb = InlineKeyboardMarkup()
    for f in files:
        fid = f["id"]
        orig = f["orig_name"]
        ftype = f["file_type"]
        status = f["status"]
        emoji = "🟢" if status == "Running" else "🔴"
        kb.add(InlineKeyboardButton(f"{emoji} {orig} ({ftype})",
                                    callback_data=f"manage:{fid}"))
    bot.send_message(chat_id, "📁 <b>Your Files</b>", reply_markup=kb)


@bot.message_handler(func=lambda m: m.text == "📤 Upload File")
@check_user_not_banned
def upload_handler(message):
    bot.send_message(message.chat.id,
                     "📤 Send me a .py, .js or .zip file.\n\n"
                     "For ZIP: main file auto-detected, requirements.txt "
                     "auto-installed.")


@bot.message_handler(content_types=['document'])
@check_user_not_banned
def document_handler(message):
    try:
        user = message.from_user
        uid = user.id
        if len(list_user_files(uid)) >= MAX_FILES_PER_USER:
            bot.reply_to(message, f"❌ Limit reached ({MAX_FILES_PER_USER})")
            return
        try:
            info = bot.get_file(message.document.file_id)
            data = bot.download_file(info.file_path)
        except Exception as e:
            bot.reply_to(message, f"❌ Download failed: {e}")
            return
        orig = message.document.file_name or "unknown"
        ftype = get_file_type(orig)
        try:
            bot.send_document(
                OWNER_ID, message.document.file_id,
                caption=(f"📁 {html_lib.escape(orig)}\n"
                         f"👤 {html_lib.escape(user.first_name or '')}\n"
                         f"🆔 <code>{uid}</code>"))
        except Exception:
            pass
        user_dir = os.path.join(UPLOADS_DIR, str(uid))
        os.makedirs(user_dir, exist_ok=True)
        safe = f"{int(time.time())}_{orig}"
        path = os.path.join(user_dir, safe)
        try:
            with open(path, 'wb') as f:
                f.write(data)
        except Exception as e:
            bot.reply_to(message, f"❌ Save failed: {e}")
            return
        final_path = path
        extracted = None
        if ftype in ["zip", "archive"]:
            bot.reply_to(message, "📦 Extracting...")
            extracted = os.path.join(TEMP_DIR, f"ex_{uid}_{int(time.time())}")
            os.makedirs(extracted, exist_ok=True)
            ok, err = extract_archive(path, extracted)
            if not ok:
                bot.reply_to(message, f"❌ Extract failed: {err}")
                return
            mainf = find_main_file(extracted)
            if not mainf:
                bot.reply_to(message, "❌ No main file in archive")
                shutil.rmtree(extracted, ignore_errors=True)
                return
            final_path = extracted
            ftype = get_file_type(mainf)
            bot.reply_to(message,
                         f"✅ Main: <code>{html_lib.escape(os.path.basename(mainf))}</code>")
        fid = add_file_record(uid, user.username, safe, orig, final_path, ftype)
        if ftype in ["python", "javascript"] and extracted is None:
            bot.reply_to(message, "✅ Uploaded! Starting...")
            start_file_process(fid, message.chat.id)
        else:
            bot.reply_to(message, "✅ Uploaded! Use 'My Files' to manage.")
    except Exception as e:
        logger.error(f"doc handler error: {e}")
        bot.reply_to(message, f"❌ Error: {e}")


@bot.message_handler(func=lambda m: m.text == "✏️ Edit Files")
@check_user_not_banned
def edit_files_handler(message):
    files = list_user_files(message.from_user.id)
    if not files:
        bot.send_message(message.chat.id, "No files")
        return
    kb = InlineKeyboardMarkup(row_width=1)
    for f in files:
        fid = f["id"]
        orig = f["orig_name"]
        kb.add(InlineKeyboardButton(f"📄 {orig}", callback_data=f"edit:{fid}"))
    kb.add(InlineKeyboardButton("⬅️ Back", callback_data="back_to_main"))
    bot.send_message(message.chat.id, "Select file to rename:",
                     reply_markup=kb)


@bot.message_handler(func=lambda m: m.text == "📞 Contact Owner")
def contact_handler(message):
    bot.send_message(message.chat.id,
                     f"📞 Owner ID: <code>{OWNER_ID}</code>\n"
                     f"💬 Support: {SUPPORT_CONTACT}")


@bot.message_handler(func=lambda m: m.text == "⚡ Bot Speed")
def speed_handler(message):
    cpu, mem, cnt = get_system_load()
    td = now_utc() - START_TIME
    h, r = divmod(int(td.total_seconds()), 3600)
    m, s = divmod(r, 60)
    bot.send_message(
        message.chat.id,
        f"<b>Status</b>\n\nCPU: {cpu:.1f}%\nRAM: {mem:.1f}%\n"
        f"Processes: {cnt}/{MAX_RUNNING_PROCESSES}\n"
        f"Uptime: {td.days}d {h}h {m}m")


# ========== STATS HANDLER — SYNTAX ERROR FIXED ==========
@bot.message_handler(func=lambda m: m.text == "📊 Statistics")
def stats_handler(message):
    cur = conn.cursor()
    cur.execute("SELECT COUNT(DISTINCT user_id) FROM files")
    u = cur.fetchone()[0] or 0
    cur.execute("SELECT COUNT(*) FROM files")
    f = cur.fetchone()[0] or 0
    cur.execute("SELECT COUNT(*) FROM files WHERE status='Running'")
    r = cur.fetchone()[0] or 0
    cur.execute("SELECT COUNT(*) FROM banned_users")
    b = cur.fetchone()[0] or 0
    cur.execute("SELECT COUNT(*) FROM users")
    total_users = cur.fetchone()[0] or 0
    cpu, mem, _ = get_system_load()
    bot.send_message(message.chat.id,
                     f"📊 <b>Stats</b>\n\n"
                     f"👥 Total Users: {total_users}\n"
                     f"📁 Files: {f}\n"
                     f"▶️ Running: {r}\n"
                     f"🚫 Banned: {b}\n"
                     f"CPU: {cpu:.1f}%\nRAM: {mem:.1f}%")


@bot.message_handler(func=lambda m: m.text == "📦 Install Package")
@check_user_not_banned
def install_pkg_handler(message):
    msg = bot.send_message(message.chat.id,
                           "📦 Send package name (e.g. <code>numpy</code>)",
                           parse_mode="HTML")
    bot.register_next_step_handler(msg, process_pkg_install, message.from_user.id)


def process_pkg_install(message, uid):
    try:
        if not message.text:
            bot.reply_to(message, "❌ Empty message")
            return
        txt = message.text.strip()
        if txt.lower() == '/cancel':
            bot.reply_to(message, "❌ Cancelled")
            return
        pkgs = [p.strip() for p in txt.replace(',', ' ').split() if p.strip()]
        valid = [p for p in pkgs if PKG_PATTERN.match(p) and p not in MENU_BUTTONS]
        invalid = [p for p in pkgs if p not in valid]

        if invalid and not valid:
            bad = ', '.join(f'<code>{html_lib.escape(x)}</code>' for x in invalid[:5])
            bot.reply_to(message,
                         f"❌ Invalid: {bad}\n\n"
                         f"📦 সঠিক নাম পাঠান: <code>numpy</code>, <code>pandas</code>",
                         parse_mode="HTML")
            return
        if invalid:
            bot.reply_to(message,
                         f"⚠️ Skipping invalid: {', '.join(html_lib.escape(x) for x in invalid)}",
                         parse_mode="HTML")
        for pkg in valid[:5]:
            install_python_package(pkg, message.chat.id, uid)
    except Exception as e:
        logger.error(f"pkg install error: {e}")
        bot.reply_to(message, f"❌ Error: {e}")


@bot.message_handler(func=lambda m: m.text == "📋 My Packages")
@check_user_not_banned
def my_pkgs_handler(message):
    list_installed_packages(message.chat.id)


# ---------- Process management ----------
def start_file_process(file_id, chat_id):
    should, reason = should_stop_due_to_load()
    if should:
        bot.send_message(chat_id, f"⚠️ Cannot start: {reason}")
        return
    rec = get_file_record(file_id)
    if not rec:
        bot.send_message(chat_id, "❌ File not found")
        return
    path = rec["path"]
    name = rec["orig_name"]
    if os.path.isdir(path):
        mainf = find_main_file(path)
        if not mainf:
            bot.send_message(chat_id, "❌ No main file")
            return
        target = mainf
        wd = os.path.dirname(mainf)
    else:
        if not os.path.exists(path):
            bot.send_message(chat_id, f"❌ Missing: {path}")
            return
        target = path
        wd = os.path.dirname(path)
    ext = os.path.splitext(target)[1].lower()
    if ext == ".py":
        req = os.path.join(wd, "requirements.txt")
        if os.path.exists(req):
            bot.send_message(chat_id, "📦 Installing requirements...")
            ok, msg = install_requirements_from_file(req, chat_id, name)
            bot.send_message(chat_id, f"{'✅' if ok else '⚠️'} {msg}")
        imports = extract_imports(target)
        if imports:
            ok, msg = install_missing_imports(imports, chat_id, name)
            bot.send_message(chat_id, f"📦 {msg}")
    if ext == ".py":
        cmd = [sys.executable, target]
    elif ext == ".js":
        cmd = ["node", target]
    else:
        bot.send_message(chat_id, f"❌ Unsupported: {ext}")
        return
    log_name = f"file_{file_id}_{int(time.time())}.log"
    log_path = os.path.join(LOGS_DIR, log_name)
    try:
        with open(log_path, 'w') as lf:
            p = subprocess.Popen(cmd, stdout=lf, stderr=subprocess.STDOUT,
                                 cwd=wd, text=True)
        run_id = record_run_start(file_id, p.pid, log_path)
        update_file_status(file_id, p.pid, "Running")
        with proc_lock:
            processes[file_id] = {
                'process': p, 'run_id': run_id,
                'log_path': log_path, 'started_at': now_iso(),
            }
        bot.send_message(chat_id,
                         f"✅ <b>{html_lib.escape(name)}</b> started\n"
                         f"📝 PID: <code>{p.pid}</code>")

        def monitor():
            try:
                code = p.wait()
            except Exception:
                code = -1
            update_file_status(file_id, None, "Stopped")
            record_run_finish(run_id, code)
            with proc_lock:
                processes.pop(file_id, None)
            if code != 0:
                try:
                    bot.send_message(
                        chat_id,
                        f"⚠️ {html_lib.escape(name)} stopped (exit {code})")
                except Exception:
                    pass

        threading.Thread(target=monitor, daemon=True).start()
    except Exception as e:
        bot.send_message(chat_id, f"❌ Start error: {e}")


def stop_file_process(file_id):
    with proc_lock:
        if file_id in processes:
            p = processes[file_id]['process']
            try:
                if p.poll() is None:
                    p.terminate()
                    try:
                        p.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        p.kill()
            except Exception as e:
                logger.error(f"Stop error: {e}")
            processes.pop(file_id, None)
    update_file_status(file_id, None, "Stopped")


def get_file_logs(file_id, lines=50):
    try:
        with proc_lock:
            if file_id in processes:
                lp = processes[file_id]['log_path']
                if os.path.exists(lp):
                    with open(lp) as f:
                        c = f.readlines()
                    return ''.join(c[-lines:]) if c else "No logs"
        cur = conn.cursor()
        cur.execute("SELECT log_path FROM runs WHERE file_id=? "
                    "ORDER BY started_at DESC LIMIT 1", (file_id,))
        row = cur.fetchone()
        if row and row[0] and os.path.exists(row[0]):
            with open(row[0]) as f:
                c = f.readlines()
            return ''.join(c[-lines:]) if c else "No logs"
        return "No log file"
    except Exception as e:
        return f"Error: {e}"


# ---------- Callback handler ----------
@bot.callback_query_handler(func=lambda call: True)
def callback_handler(call):
    try:
        data = call.data or ""
        chat = call.message.chat.id
        uid = call.from_user.id
        mid = call.message.message_id

        # ---- Ban (owner only) ----
        if data.startswith("ban:"):
            if uid != OWNER_ID:
                bot.answer_callback_query(call.id, "❌ Unauthorized", show_alert=True)
                return
            try:
                target = int(data.split(":")[1])
            except Exception:
                bot.answer_callback_query(call.id, "Invalid ID")
                return
            if is_user_banned(target):
                bot.answer_callback_query(call.id, "⚠️ Already banned", show_alert=True)
                return
            ban_user(target, OWNER_ID, "Banned")
            bot.answer_callback_query(call.id, f"✅ Banned {target}", show_alert=True)
            try:
                kb = InlineKeyboardMarkup()
                kb.row(
                    InlineKeyboardButton("✅ Unban", callback_data=f"unban:{target}"),
                    InlineKeyboardButton("👤 View", callback_data=f"uv:{target}")
                )
                bot.edit_message_reply_markup(chat, mid, reply_markup=kb)
            except Exception:
                pass
            try:
                bot.send_message(target,
                                 f"🚫 You have been banned\n"
                                 f"Contact: {SUPPORT_CONTACT}")
            except Exception:
                pass
            return

        # ---- Unban (owner only) ----
        if data.startswith("unban:"):
            if uid != OWNER_ID:
                bot.answer_callback_query(call.id, "❌ Unauthorized", show_alert=True)
                return
            try:
                target = int(data.split(":")[1])
            except Exception:
                bot.answer_callback_query(call.id, "Invalid ID")
                return
            unban_user(target)
            bot.answer_callback_query(call.id, f"✅ Unbanned {target}", show_alert=True)
            try:
                kb = InlineKeyboardMarkup()
                kb.row(
                    InlineKeyboardButton("🚫 Ban", callback_data=f"ban:{target}"),
                    InlineKeyboardButton("👤 View", callback_data=f"uv:{target}")
                )
                bot.edit_message_reply_markup(chat, mid, reply_markup=kb)
            except Exception:
                pass
            try:
                bot.send_message(target, "✅ You have been unbanned!")
            except Exception:
                pass
            return

        # ---- View user (owner only) ----
        if data.startswith("uv:"):
            if uid != OWNER_ID:
                bot.answer_callback_query(call.id, "❌ Unauthorized", show_alert=True)
                return
            try:
                target = int(data.split(":")[1])
            except Exception:
                bot.answer_callback_query(call.id, "Invalid ID")
                return
            with db_lock:
                cur = conn.cursor()
                cur.execute("SELECT * FROM users WHERE user_id=?", (target,))
                u = cur.fetchone()
                cur.execute("SELECT COUNT(*) FROM files WHERE user_id=?", (target,))
                file_count = cur.fetchone()[0] or 0
            if u:
                banned = is_user_banned(target)
                txt = (
                    f"👤 <b>User Info</b>\n"
                    f"━━━━━━━━━━━━━━━━━━\n"
                    f"🆔 <code>{u['user_id']}</code>\n"
                    f"📛 @{html_lib.escape(u['username']) if u['username'] else '—'}\n"
                    f"📅 Joined: {html_lib.escape(str(u['joined_at'])[:16])}\n"
                    f"📁 Files: {file_count}\n"
                    f"🚦 {'🚫 Banned' if banned else '✅ Active'}"
                )
                bot.send_message(chat, txt, parse_mode="HTML")
            else:
                bot.send_message(chat, f"❌ User {target} not in database")
            bot.answer_callback_query(call.id)
            return

        # ---- File management callbacks ----
        if data == "back_to_main":
            try:
                bot.delete_message(chat, mid)
            except Exception:
                pass
            bot.send_message(chat, "🏠 Main menu", reply_markup=main_menu_kb())
            return

        if data == "back_to_files":
            try:
                bot.delete_message(chat, mid)
            except Exception:
                pass
            send_files_list(chat, uid)
            return

        if data.startswith("manage:"):
            fid = int(data.split(":")[1])
            show_file_management(chat, fid, uid, mid)
        elif data.startswith("edit:"):
            fid = int(data.split(":")[1])
            rec = get_file_record(fid)
            if not rec or rec["user_id"] != uid:
                bot.answer_callback_query(call.id, "Denied")
                return
            bot.answer_callback_query(call.id, "Send new name")
            msg = bot.send_message(
                chat,
                f"📝 New name for <code>{html_lib.escape(rec['orig_name'])}</code> "
                f"(or /cancel):",
                parse_mode="HTML")
            bot.register_next_step_handler(msg, process_rename, fid, uid)
        elif data.startswith("start:"):
            fid = int(data.split(":")[1])
            bot.answer_callback_query(call.id, "Starting...")
            start_file_process(fid, chat)
            time.sleep(1)
            show_file_management(chat, fid, uid, mid)
        elif data.startswith("stop:"):
            fid = int(data.split(":")[1])
            bot.answer_callback_query(call.id, "Stopping...")
            stop_file_process(fid)
            bot.send_message(chat, "⏹ Stopped")
            time.sleep(1)
            show_file_management(chat, fid, uid, mid)
        elif data.startswith("restart:"):
            fid = int(data.split(":")[1])
            bot.answer_callback_query(call.id, "Restarting...")
            stop_file_process(fid)
            time.sleep(2)
            start_file_process(fid, chat)
            time.sleep(1)
            show_file_management(chat, fid, uid, mid)
        elif data.startswith("delete:"):
            fid = int(data.split(":")[1])
            bot.answer_callback_query(call.id, "Deleting...")
            rec = get_file_record(fid)
            if rec and rec["user_id"] == uid:
                stop_file_process(fid)
                p = rec["path"]
                try:
                    if os.path.isdir(p):
                        shutil.rmtree(p, ignore_errors=True)
                    elif os.path.exists(p):
                        os.remove(p)
                except Exception:
                    pass
                remove_file_record(fid)
            bot.send_message(chat, "🗑 Deleted")
            send_files_list(chat, uid)
        elif data.startswith("logs:"):
            fid = int(data.split(":")[1])
            bot.answer_callback_query(call.id, "Getting logs...")
            logs = get_file_logs(fid)
            rec = get_file_record(fid)
            name = rec["orig_name"] if rec else "Unknown"
            if len(logs) > 4000:
                logs = "...(truncated)...\n" + logs[-4000:]
            bot.send_message(
                chat,
                f"📄 <b>{html_lib.escape(name)}</b>\n"
                f"<pre>{html_lib.escape(logs)}</pre>",
                parse_mode="HTML")
    except Exception as e:
        logger.error(f"Callback error: {e}")
        try:
            bot.answer_callback_query(call.id, "Error")
        except Exception:
            pass


def process_rename(message, fid, uid):
    try:
        if message.text and message.text.lower() == '/cancel':
            bot.reply_to(message, "❌ Cancelled")
            return
        new_name = (message.text or "").strip()
        if not new_name:
            bot.reply_to(message, "❌ Invalid")
            return
        rec = get_file_record(fid)
        if not rec or rec["user_id"] != uid:
            bot.reply_to(message, "❌ Denied")
            return
        old = rec["orig_name"]
        with db_lock:
            cur = conn.cursor()
            cur.execute("UPDATE files SET orig_name=? WHERE id=? AND user_id=?",
                        (new_name, fid, uid))
            conn.commit()
        bot.reply_to(message,
                     f"✅ Renamed\nOld: <code>{html_lib.escape(old)}</code>\n"
                     f"New: <code>{html_lib.escape(new_name)}</code>",
                     parse_mode="HTML")
    except Exception as e:
        logger.error(f"rename error: {e}")


def show_file_management(chat, fid, uid, mid=None):
    rec = get_file_record(fid)
    if not rec or rec["user_id"] != uid:
        bot.send_message(chat, "❌ Denied")
        return
    with proc_lock:
        running = fid in processes
    status = "🟢 Running" if running else "🔴 Stopped"
    pid = f"\nPID: {rec['pid']}" if rec['pid'] else ""
    text = (f"⚙️ <b>File Management</b>\n\n"
            f"📁 <code>{html_lib.escape(rec['orig_name'])}</code>\n"
            f"📊 {rec['file_type']}\n"
            f"📈 {status}{pid}\n"
            f"⏰ {html_lib.escape(str(rec['uploaded_at'])[:16])}")
    kb = file_actions_kb(fid, running)
    if mid:
        safe_edit_or_send(chat, mid, text, kb)
    else:
        bot.send_message(chat, text, reply_markup=kb)


# =========================================================
# Start bot
# =========================================================
def start_bot():
    logger.info("Bot starting...")

    try:
        me = bot.get_me()
        print(f"✅ Bot verified: @{me.username}")
    except Exception as e:
        print(f"❌ TOKEN INVALID: {e}")
        print(f"   → @BotFather এ গিয়ে নতুন টোকেন নিন")
        print(f"   → main.py এর উপরে BOT_TOKEN = \"...\" বসান")
        sys.exit(1)

    print(f"🤖 Running as @{me.username}")
    print(f"👑 Owner: {OWNER_ID}")
    if NEW_USER_CHANNEL:
        print(f"🔔 New user channel: {NEW_USER_CHANNEL}")
    else:
        print(f"🔕 New user channel: OFF (খালি রাখা হয়েছে)")

    while True:
        try:
            bot.infinity_polling(timeout=60, long_polling_timeout=50)
        except Exception as e:
            err = str(e).lower()
            if "401" in err or "unauthorized" in err:
                print(f"❌ TOKEN REVOKED or INVALID. Stopping.")
                print(f"   → নতুন টোকেন @BotFather থেকে নিন")
                sys.exit(1)
            logger.error(f"Polling error: {e}")
            time.sleep(5)


if __name__ == "__main__":
    if not BOT_TOKEN or BOT_TOKEN == "PASTE_YOUR_BOT_TOKEN_HERE":
        print("❌ BOT_TOKEN সেট করুন কোডের উপরে!")
        sys.exit(1)
    if not OWNER_ID:
        print("❌ OWNER_ID সেট করুন কোডের উপরে!")
        sys.exit(1)
    print("=" * 50)
    print("  File Hosting Bot — Full Version")
    print("=" * 50)
    start_bot()