"""
Kaki Break: Telegram bot for the "Sitting is the New Smoking" campaign.

Flow: /study -> break reminder (with study time) -> "Time for a break" -> random
activity with a mascot illustration -> break check-in (5 choices, reinforcement).
Also: onboarding + consent, daily facts / myth-vs-fact, /stats, weekly challenges,
friend groups with a weekly leaderboard, and moderated peer movement tips.
All data is stored in Google Sheets. Activity pictures live in the images/ folder.

Environment variables
  BOT_TOKEN             (required) token from @BotFather
  SHEET_NAME            name of your Google Sheet (default "StandUp Buddy Data")
  GOOGLE_CREDS_FILE     path to service-account JSON (default "creds.json")
  GOOGLE_CREDS_JSON     the JSON contents itself (use this on hosts like Render)
  WEEKLY_GOAL           breaks per week for the weekly-goal achievement (default 10)
  TEST_MODE = 1           1 "minute" = 6 seconds, so you can test quickly

"""
from dotenv import load_dotenv
load_dotenv()

import asyncio
import datetime as dt
import html
import json
import logging
import os
import random
import re
import threading
from pathlib import Path
from zoneinfo import ZoneInfo

import gspread
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import TelegramError
from telegram.ext import (Application, CallbackQueryHandler, CommandHandler,
                          ContextTypes)
from telegram.error import BadRequest, TelegramError

# --------------------------------------------------------------------------
# Config
# --------------------------------------------------------------------------
BOT_TOKEN = os.environ["BOT_TOKEN"]
SHEET_NAME = os.getenv("SHEET_NAME", "StandUp Buddy Data")
CREDS_FILE = os.getenv("GOOGLE_CREDS_FILE", "creds.json")
TEST_MODE = os.getenv("TEST_MODE") == "1"

SGT = ZoneInfo("Asia/Singapore")
MINUTE = 1 if TEST_MODE else 60          # seconds per "minute"
DEFAULT_INTERVAL = 45                    # minutes
SNOOZE_MIN = 10                          # "Remind me in 10 minutes"
BREAK_SECONDS = 2 * MINUTE               # check-in is sent this long after a break starts
MAX_IGNORED = 3                          # pause reminders after 3 unanswered nudges
IMAGE_DIR = Path(__file__).parent / "images"

# Check-in answers that count as a completed break. Remove "short" if you only
# want to count clear movement (option 1 could mean a seated break).
MOVEMENT_RESPONSES = {"short", "stretch", "water", "other"}
WEEKLY_GOAL = int(os.getenv("WEEKLY_GOAL", "10"))
# no E, I, O, 0, 1: avoids look-alikes and codes Sheets could read as numbers
CODE_CHARS = "ABCDFGHJKLMNPQRSTUVWXYZ23456789"
NICK_RE = re.compile(r"^\w[\w \-]{1,15}$")        # 2-16 characters
GROUP_RE = re.compile(r"^\w[\w \-]{2,23}$")       # 3-24 characters
TIP_MIN, TIP_MAX = 10, 200                         # length of a shared tip
MAX_TIPS_PER_DAY = 3

logging.basicConfig(format="%(asctime)s %(levelname)s %(message)s", level=logging.INFO)
log = logging.getLogger("kaki-break")

# --------------------------------------------------------------------------
# Content (edit freely; keep messages to 2-3 lines)
# --------------------------------------------------------------------------
FACTS = [
    "💡 <b>Did you know?</b>\nLong stretches of sitting carry health risks even if you exercise regularly.",
    "💡 <b>Did you know?</b>\nThe WHO recommends limiting sedentary time and replacing it with light activity. A short walk counts!",
    "💡 <b>Did you know?</b>\nShort, frequent movement breaks can ease back and neck stiffness and help you feel more alert.",
    "💡 <b>Did you know?</b>\nStanding up for even 2 minutes interrupts continuous sitting.",
    "💡 <b>Did you know?</b>\nLight movement counts. You don't need a full workout to break up a long study session.",
]

MYTHS = [
    "🧠 <b>Myth:</b> \"Breaks kill my flow.\"\n✅ <b>Fact:</b> A 2-minute reset can help you refocus. You come back sharper, not slower.",
    "🧠 <b>Myth:</b> \"I work out, so sitting all day is fine.\"\n✅ <b>Fact:</b> Long uninterrupted sitting carries risk even for people who exercise.",
    "🧠 <b>Myth:</b> \"Scrolling my phone is a proper break.\"\n✅ <b>Fact:</b> If you stay seated, you haven't broken up your sitting. Stand, stretch or walk.",
    "🧠 <b>Myth:</b> \"Breaks need to be long to count.\"\n✅ <b>Fact:</b> Even 2 minutes of light movement helps.",
    "🧠 <b>Myth:</b> \"I'll make up for it later.\"\n✅ <b>Fact:</b> Little and often beats one big catch-up. Move throughout the day.",
]

# (id, name, steps separated by "|", image file in images/). Seeded into the sheet once.
SEED_ACTIVITIES = [
    ("armsup", "Arms-up stretch",
     "Stand up and reach both arms up.|Hold for 10 seconds and breathe.|Lower slowly. Stretch abit only. Steady pom pi pi!",
     "armsup.gif"),
    ("shoulders", "Shoulder rolls",
     "Stand up and let your arms hang loose.|Roll both shoulders backward 10 times.|Roll them forward 10 times. Steady pom pi pi!",
     "shoulders.gif"),
    ("wall", "Wall stretch",
     "Stand next to a wall and put one hand on it at shoulder height.|Gently turn your body away until you feel a stretch across your chest.|Hold for 15 seconds then switch sides. Steady lah!",
     "wall.gif"),
    ("water", "Water refill walk",
     "Grab your water bottle.|Walk walk go refill at a relaxed pace.|Sip then walk back slowly. Come back then shiok!",
     "water.gif"),
    ("distance", "Look into the distance",
     "Stand up and face a window or look down the corridor.|Look at something about 20 feet (6 m) away for 20 seconds.|Blink slowly and roll your shoulders once. Eh kaki relax a bit!",
     "distance.gif"),
]

# (id, name, description, target number of breaks). Seeded into the sheet once.
SEED_CHALLENGES = [
    ("flashcard", "Standing Flashcard Day",
     "Review your flashcards standing up for at least 2 of your breaks today.", 2),
    ("walklisten", "Walk-and-Listen Lecture Day",
     "Listen to a recorded lecture while walking for 5 minutes.", 1),
    ("waterrun", "Water Refill Run",
     "Walk to refill your water bottle on 3 of your breaks today.", 3),
    ("stretch", "Stretch Streak",
     "Do a different stretch on each of 3 breaks today.", 3),
]

WELCOME = (
    "👋 Hi, I'm <b>Kaki Break</b>!\n\n"
    "Short breaks help you study better, not less. While you study, I'll nudge you "
    "to take a quick 2-minute reset.\n\n"
    "🔒 <b>Privacy:</b> I only store your anonymous Telegram ID and your break "
    "responses for this campaign's evaluation. No names. Groups are optional: "
    "if you join one, only its members can see your nickname and weekly break "
    "completion. Stop any time with /stop.\n\n"
    "Tap below to agree and get started."
)

HELP = (
    "<b>Commands</b>\n"
    "/study - start a study session\n"
    "/stop - end your session\n"
    "/stats - your breaks, weekly goal, streak and badges\n"
    "/challenge - today's challenge\n"
    "/tip - a quick fact or myth\n"
    "/nickname - set your nickname\n"
    "/creategroup - start a group with friends\n"
    "/joingroup - join a friend's group with a code\n"
    "/leaderboard - your group's week\n"
    "/leavegroup - leave your group\n"
    "/sharetip - share your own movement tip\n"
    "/tips - tips from fellow students\n"
    "/interval - change reminder interval\n"
    "/feedback - send us feedback"
)

NUDGE_KB = InlineKeyboardMarkup([
    [InlineKeyboardButton("🧍 Time for a break", callback_data="brk"),
     InlineKeyboardButton(f"⏰ Remind me in {SNOOZE_MIN} min", callback_data="snz")],
    [InlineKeyboardButton("⏭ Skip break", callback_data="skp")],
])

BACK_KB = InlineKeyboardMarkup([[InlineKeyboardButton("✅ I'm back", callback_data="back")]])

CHECKIN_KB = InlineKeyboardMarkup([
    [InlineKeyboardButton("😌 I took a short break", callback_data="chk:short")],
    [InlineKeyboardButton("🙆 I did standing stretches", callback_data="chk:stretch")],
    [InlineKeyboardButton("💧 I went to get food or water", callback_data="chk:water")],
    [InlineKeyboardButton("🚶 I did another movement activity", callback_data="chk:other")],
    [InlineKeyboardButton("🪑 I didn't take a movement break", callback_data="chk:none")],
])

# Positive feedback after each check-in answer (reinforcement)
REINFORCE = {
    "short": "😌 Nice one! Every break counts. Next time, try standing up too! 👏",
    "stretch": "🙆 Great stretching! Your back and shoulders thank you. 🎉",
    "water": "💧 Smart move, you moved and hydrated at the same time! 🌟",
    "other": "🚶 Love it! Any movement counts. Well done! 🌟",
    "none": "No worries, it happens! I'll check in again soon. Even 30 seconds of standing helps. 💪",
}

# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------
TABS = {}        # worksheet name -> gspread Worksheet
USERS = {}       # telegram user id -> reminder interval (minutes)
FILE_IDS = {}    # image filename -> Telegram file_id (so each picture uploads once)
PROFILE = {}     # user id -> {"nickname": str, "group": code}
GROUPS = {}      # group code -> group name
_lock = threading.Lock()


def now():
    return dt.datetime.now(SGT)


def today_str():
    return now().date().isoformat()


def esc(s):
    return html.escape(str(s))


def truthy(v):
    return str(v).strip().lower() in ("1", "true", "yes")


async def run(fn, *args):
    """Run a (blocking) Google Sheets function without freezing the bot."""
    def inner():
        with _lock:
            return fn(*args)
    return await asyncio.to_thread(inner)


async def safe_send(bot, uid, text, **kwargs):
    try:
        await bot.send_message(uid, text, parse_mode="HTML", **kwargs)
    except TelegramError as e:      # e.g. user blocked the bot
        log.warning("Could not message %s: %s", uid, e)
    await asyncio.sleep(0.05)       # stay under Telegram rate limits


# --------------------------------------------------------------------------
# Google Sheets layer (all functions below are synchronous; call via run())
# --------------------------------------------------------------------------
HEADERS = {
    "Users": ["user_id", "interval_min", "joined_at", "nickname", "group_code"],
    "Breaks": ["timestamp", "user_id", "date", "action", "mood", "activity", "response"],
    "Activities": ["id", "name", "steps", "image"],
    "Challenges": ["id", "name", "desc", "target", "date"],
    "Joins": ["user_id", "challenge_id", "breaks_done", "completed"],
    "Feedback": ["timestamp", "user_id", "text"],
    "Groups": ["code", "name", "created_by", "created_at"],
    "Tips": ["timestamp", "user_id", "nickname", "text", "approved"],
}


def seed_challenges(ws):
    """Fill the Challenges tab with 4 weekly challenges starting next Monday."""
    today = now().date()
    monday = today + dt.timedelta(days=(7 - today.weekday()) % 7 or 7)
    rows = [[cid, name, desc, target, (monday + dt.timedelta(weeks=i)).isoformat()]
            for i, (cid, name, desc, target) in enumerate(SEED_CHALLENGES)]
    ws.append_rows(rows)


def ensure_headers(ws, headers):
    """Add any missing header columns to an existing tab (keeps old data)."""
    current = ws.row_values(1)
    for h in headers:
        if h not in current:
            if len(current) + 1 > ws.col_count:
                ws.add_cols(1)
            ws.update_cell(1, len(current) + 1, h)
            current.append(h)


def connect():
    if os.getenv("GOOGLE_CREDS_JSON"):
        gc = gspread.service_account_from_dict(json.loads(os.environ["GOOGLE_CREDS_JSON"]))
    else:
        gc = gspread.service_account(filename=CREDS_FILE)
    sh = gc.open(SHEET_NAME)
    existing = {w.title: w for w in sh.worksheets()}
    for name, headers in HEADERS.items():
        ws = existing.get(name)
        if ws is None:                                   # create missing tabs
            ws = sh.add_worksheet(title=name, rows=1000, cols=len(headers))
            ws.append_row(headers)
            if name == "Challenges":
                ws.format("E:E", {"numberFormat": {"type": "TEXT"}})
                seed_challenges(ws)
            elif name == "Activities":
                ws.append_rows([list(a) for a in SEED_ACTIVITIES])
        else:
            ensure_headers(ws, headers)
        TABS[name] = ws


def db_all_users():
    out = {}
    for r in TABS["Users"].get_all_records():
        try:
            out[int(r["user_id"])] = int(r["interval_min"] or DEFAULT_INTERVAL)
        except (ValueError, TypeError):
            continue
    return out


def db_add_user(uid, interval):
    TABS["Users"].append_row([uid, interval, now().isoformat(timespec="seconds"), "", ""])


def db_set_interval(uid, interval):
    ids = TABS["Users"].col_values(1)
    if str(uid) in ids:
        TABS["Users"].update_cell(ids.index(str(uid)) + 1, 2, interval)


def db_log(uid, action, activity="", response=""):
    """action: start | snooze | skip | done | no_break"""
    TABS["Breaks"].append_row(
        [now().isoformat(timespec="seconds"), uid, today_str(), action, "", activity, response])


def db_feedback(uid, text):
    TABS["Feedback"].append_row([now().isoformat(timespec="seconds"), uid, text])


_cache = {}


def cached(tab, ttl=60):
    """Read a whole tab, cached for `ttl` seconds to save Google API calls."""
    entry = _cache.get(tab)
    if entry is None or entry[0] < now().timestamp() - ttl:
        entry = (now().timestamp(), TABS[tab].get_all_records())
        _cache[tab] = entry
    return entry[1]


def all_activities():
    return [a for a in cached("Activities") if str(a.get("name", "")).strip()]


def all_challenges():
    return cached("Challenges")


def today_challenge():
    for r in all_challenges():
        if str(r["date"]).strip() == today_str():
            return r
    return None


def db_join(uid, cid):
    """Returns 'joined', 'already' or 'expired'."""
    ch = today_challenge()
    if not ch or str(ch["id"]) != cid:
        return "expired"
    for r in TABS["Joins"].get_all_records():
        if str(r["user_id"]) == str(uid) and str(r["challenge_id"]) == cid:
            return "already"
    TABS["Joins"].append_row([uid, cid, 0, 0])
    return "joined"


def active_joined_challenge(uid):
    """Today's challenge if the user joined it and hasn't finished yet."""
    ch = today_challenge()
    if not ch:
        return None
    for r in TABS["Joins"].get_all_records():
        if (str(r["user_id"]) == str(uid) and str(r["challenge_id"]) == str(ch["id"])
                and not truthy(r["completed"])):
            return ch
    return None


def update_challenge_progress(uid):
    """+1 break on the user's joined challenge. Returns a message or None."""
    ch = today_challenge()
    if not ch:
        return None
    ws = TABS["Joins"]
    rows = ws.get_all_records()
    for i, r in enumerate(rows, start=2):               # row 1 is the header
        if str(r["user_id"]) == str(uid) and str(r["challenge_id"]) == str(ch["id"]):
            if truthy(r["completed"]):
                return None
            count = int(r["breaks_done"] or 0) + 1
            target = int(ch["target"])
            ws.update_cell(i, 3, count)
            if count >= target:
                ws.update_cell(i, 4, 1)
                others = sum(1 for x in rows
                             if str(x["challenge_id"]) == str(ch["id"])
                             and truthy(x["completed"])
                             and str(x["user_id"]) != str(uid))
                return (f"🏅 <b>Challenge complete: {esc(ch['name'])}!</b>\n"
                        f"Badge earned! {others + 1} student(s) have completed today's challenge.")
            return f"🔥 Challenge progress: {count}/{target}"
    return None


def unfinished_joins(ch):
    out = []
    for r in TABS["Joins"].get_all_records():
        if str(r["challenge_id"]) == str(ch["id"]) and not truthy(r["completed"]):
            left = max(int(ch["target"]) - int(r["breaks_done"] or 0), 1)
            out.append((int(r["user_id"]), left))
    return out


# ---- Feature 4: groups, weekly numbers, peer tips ------------------------------
def week_start():
    today = now().date()
    return today - dt.timedelta(days=today.weekday())


def weekly_counts(records, start, end=None):
    """Per-user counts of done / no_break / skip from `start` (inclusive) to `end` (exclusive)."""
    out = {}
    for r in records:
        if r["action"] not in ("done", "no_break", "skip"):
            continue
        try:
            d = dt.date.fromisoformat(str(r["date"]))
            u = int(r["user_id"])
        except (ValueError, TypeError):
            continue
        if d < start or (end is not None and d >= end):
            continue
        c = out.setdefault(u, {"done": 0, "no_break": 0, "skip": 0})
        c[r["action"]] += 1
    return out


def approved(v):
    return str(v).strip().lower() in ("yes", "y", "true", "1", "approved")


def load_community():
    """Load nicknames, group membership and group names into memory at startup."""
    for r in TABS["Users"].get_all_records():
        try:
            uid = int(r["user_id"])
        except (ValueError, TypeError):
            continue
        PROFILE[uid] = {"nickname": str(r.get("nickname", "")).strip(),
                        "group": str(r.get("group_code", "")).strip().upper()}
    for r in TABS["Groups"].get_all_records():
        if str(r.get("code", "")).strip():
            GROUPS[str(r["code"]).strip().upper()] = str(r.get("name", "")).strip()


def db_set_user_field(uid, field, value):
    ws = TABS["Users"]
    ids = ws.col_values(1)
    headers = ws.row_values(1)
    if str(uid) in ids and field in headers:
        ws.update_cell(ids.index(str(uid)) + 1, headers.index(field) + 1, value)


def db_create_group(uid, name):
    while True:
        code = "".join(random.choices(CODE_CHARS, k=5))
        if code not in GROUPS:
            break
    TABS["Groups"].append_row([code, name, uid, now().isoformat(timespec="seconds")])
    GROUPS[code] = name
    db_set_user_field(uid, "group_code", code)
    return code


def db_add_tip(uid, nickname, text):
    """Returns False if the student has reached today's limit."""
    today = today_str()
    n = sum(1 for r in TABS["Tips"].get_all_records()
            if str(r["user_id"]) == str(uid) and str(r["timestamp"]).startswith(today))
    if n >= MAX_TIPS_PER_DAY:
        return False
    TABS["Tips"].append_row([now().isoformat(timespec="seconds"), uid, nickname, text, ""])
    return True


def approved_tips():
    """Only tips that a teammate marked approved in the sheet are ever shown."""
    return [r for r in cached("Tips")
            if approved(r.get("approved")) and str(r.get("text", "")).strip()]


def format_tip(t):
    who = str(t.get("nickname", "")).strip() or "a fellow student"
    return f"• {esc(t['text'])} - <i>{esc(who)}</i>"


def bar(n, total, width=10):
    filled = min(width, round(width * n / total)) if total else 0
    return "▓" * filled + "░" * (width - filled)


def build_stats(uid):
    today = now().date()
    ws0 = week_start()
    days = []
    for r in TABS["Breaks"].get_all_records():
        if str(r["user_id"]) == str(uid) and r["action"] == "done":
            try:
                days.append(dt.date.fromisoformat(str(r["date"])))
            except ValueError:
                pass
    today_n = sum(1 for d in days if d == today)
    week_n = sum(1 for d in days if d >= ws0)
    last_week_n = sum(1 for d in days if ws0 - dt.timedelta(days=7) <= d < ws0)

    day_set = set(days)
    cursor = today if today in day_set else today - dt.timedelta(days=1)
    streak = 0
    while cursor in day_set:
        streak += 1
        cursor -= dt.timedelta(days=1)

    badges = []
    if today_n >= 3:
        badges.append("🥉 3 breaks today")
    if streak >= 5:
        badges.append("🏆 5-day streak")
    if week_n >= WEEKLY_GOAL:
        badges.append("🎯 Weekly goal reached")
    names = {str(c["id"]): c["name"] for c in all_challenges()}
    joins = TABS["Joins"].get_all_records()
    for r in joins:
        if str(r["user_id"]) == str(uid) and truthy(r["completed"]):
            badges.append(f"🏅 {esc(names.get(str(r['challenge_id']), r['challenge_id']))}")

    challenges_done = sum(1 for r in joins
                          if str(r["user_id"]) == str(uid) and truthy(r["completed"]))

    text = (f"📊 <b>Your stats</b>\n"
            f"Today: {today_n} break(s)\n"
            f"This week: {week_n} break(s) (last week: {last_week_n})\n"
            f"🎯 Weekly goal: {week_n}/{WEEKLY_GOAL}  {bar(week_n, WEEKLY_GOAL)}\n"
            f"Streak: {streak} day(s) 🔥\n"
            f"Challenges completed: {challenges_done} 🏅\n\n"
            f"<b>Badges</b>\n" + ("\n".join(badges) if badges else "None yet. Take your first break!"))
    code = PROFILE.get(uid, {}).get("group")
    if code in GROUPS:
        text += f"\n\n👥 Group: {esc(GROUPS[code])} (see /leaderboard)"
    ch = today_challenge()
    if ch:
        n = sum(1 for r in joins
                if str(r["challenge_id"]) == str(ch["id"]) and truthy(r["completed"]))
        text += f"\n\n🔥 {n} student(s) completed today's challenge"
    return text


def build_leaderboard(uid):
    code = PROFILE.get(uid, {}).get("group")
    if not code or code not in GROUPS:
        return None
    members = [(u, p) for u, p in list(PROFILE.items()) if p.get("group") == code]
    counts = weekly_counts(TABS["Breaks"].get_all_records(), week_start())
    rows = []
    for u, p in members:
        c = counts.get(u, {"done": 0, "no_break": 0, "skip": 0})
        answered = c["done"] + c["no_break"] + c["skip"]
        rate = round(100 * c["done"] / answered) if answered else None
        rows.append({"uid": u, "name": p.get("nickname") or "Student",
                     "done": c["done"], "answered": answered, "rate": rate})
    rows.sort(key=lambda r: (-r["done"], -(r["rate"] if r["rate"] is not None else -1)))
    team_done = sum(r["done"] for r in rows)
    team_answered = sum(r["answered"] for r in rows)
    team_rate = f" · {round(100 * team_done / team_answered)}% completion" if team_answered else ""
    medals = ["🥇", "🥈", "🥉"]
    lines = []
    for i, r in enumerate(rows, 1):
        if i > 10 and r["uid"] != uid:
            continue
        mark = medals[i - 1] if i <= 3 and r["done"] > 0 else f"{i}."
        you = " (you)" if r["uid"] == uid else ""
        rate = f" ({r['rate']}%)" if r["rate"] is not None else ""
        lines.append(f"{mark} {esc(r['name'])}{you}: {r['done']} break(s){rate}")
    return (f"🏆 <b>{esc(GROUPS[code])}</b> · this week\n"
            f"Team: {team_done} breaks{team_rate}\n"
            f"Members: {len(rows)} · Code: <code>{code}</code>\n\n"
            + "\n".join(lines) +
            "\n\n<i>Completion = breaks completed out of breaks answered.</i>\n"
            "Every break helps your team. Keep it up! 💪")


def process_checkin(uid, action, activity, response):
    """Log a check-in answer and work out the extra messages (challenge, goal, group)."""
    db_log(uid, action, activity, response)
    out = {"challenge": None, "goal": None, "group": None}
    if action != "done":
        return out
    counts = weekly_counts(TABS["Breaks"].get_all_records(), week_start())
    mine = counts.get(uid, {}).get("done", 0)
    if mine == WEEKLY_GOAL:
        out["goal"] = (f"🎯 <b>Weekly goal reached!</b>\n"
                       f"{WEEKLY_GOAL} breaks this week. Amazing work!")
    code = PROFILE.get(uid, {}).get("group")
    if code in GROUPS:
        members = [u for u, p in list(PROFILE.items()) if p.get("group") == code]
        if len(members) > 1:
            total = sum(counts.get(u, {}).get("done", 0) for u in members)
            out["group"] = f"👥 Your group has taken {total} breaks this week!"
    return out


# --------------------------------------------------------------------------
# Session state (in memory) and scheduling
# --------------------------------------------------------------------------
def active_set(ctx):
    return ctx.bot_data.setdefault("active", set())


def reset_ignored(ctx, uid):
    ctx.bot_data.setdefault("ignored", {})[uid] = 0


def remove_jobs(ctx, name):
    jobs = ctx.job_queue.get_jobs_by_name(name)
    for j in jobs:
        j.schedule_removal()
    return jobs


def schedule_nudge(jq, uid, delay):
    for j in jq.get_jobs_by_name(f"nudge_{uid}"):
        j.schedule_removal()
    jq.run_once(send_nudge, delay, chat_id=uid, name=f"nudge_{uid}")


def reschedule_if_active(ctx, uid, delay):
    """Only reschedule if the student still has a running session."""
    if uid in active_set(ctx):
        schedule_nudge(ctx.job_queue, uid, delay)


def studied_minutes(ctx, uid):
    since = ctx.bot_data.setdefault("since", {}).get(uid)
    if since is None:
        return USERS.get(uid, DEFAULT_INTERVAL)
    return max(1, round((now().timestamp() - since) / MINUTE))


# --------------------------------------------------------------------------
# Feature 1: study timer and break reminder
# --------------------------------------------------------------------------
async def send_nudge(ctx: ContextTypes.DEFAULT_TYPE):
    uid = ctx.job.chat_id
    if uid not in active_set(ctx):
        return
    ignored = ctx.bot_data.setdefault("ignored", {})
    if ignored.get(uid, 0) >= MAX_IGNORED:
        ignored[uid] = 0
        active_set(ctx).discard(uid)
        await safe_send(ctx.bot, uid,
                        "Looks like you've finished studying, so I'll pause reminders. "
                        "Send /study when you start again 📚")
        return
    ignored[uid] = ignored.get(uid, 0) + 1

    text = (f"⏰ <b>Time for a study reset!</b>\n"
            f"You've been studying for {studied_minutes(ctx, uid)} minutes. "
            f"How about a 2-minute movement break?\n"
            f"Even a short walk is a way to interrupt sitting!")
    ch = await run(active_joined_challenge, uid)
    if ch:
        text += f"\n\n🔥 Challenge: <b>{esc(ch['name'])}</b>\n{esc(ch['desc'])}\nLog it with /challenge when you've done it."
    await safe_send(ctx.bot, uid, text, reply_markup=NUDGE_KB)
    # fallback: if they ignore this nudge, another one comes after the interval
    schedule_nudge(ctx.job_queue, uid, USERS.get(uid, DEFAULT_INTERVAL) * MINUTE)


async def study(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if uid not in USERS:
        await update.message.reply_text("Please send /start first to agree and set up 🙂")
        return
    minutes = USERS[uid]
    active_set(ctx).add(uid)
    ctx.bot_data.setdefault("since", {})[uid] = now().timestamp()
    reset_ignored(ctx, uid)
    schedule_nudge(ctx.job_queue, uid, minutes * MINUTE)
    await update.message.reply_text(
        f"📚 Study session started! I'll remind you in {minutes} min.\n"
        "Send /stop when you're done.")


async def stop(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    was_active = uid in active_set(ctx)
    active_set(ctx).discard(uid)
    remove_jobs(ctx, f"nudge_{uid}")
    remove_jobs(ctx, f"checkin_{uid}")
    await update.message.reply_text(
        "Session ended. Great work! 🎉 Check /stats to see your progress." if was_active
        else "No active session. Send /study to start one.")


async def on_snooze(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    uid = q.from_user.id
    await q.answer()
    reset_ignored(ctx, uid)
    reschedule_if_active(ctx, uid, SNOOZE_MIN * MINUTE)
    await run(db_log, uid, "snooze")
    await q.edit_message_text(f"⏰ Okay, I'll remind you in {SNOOZE_MIN} minutes.")


async def on_skip(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    uid = q.from_user.id
    await q.answer()
    minutes = USERS.get(uid, DEFAULT_INTERVAL)
    reset_ignored(ctx, uid)
    reschedule_if_active(ctx, uid, minutes * MINUTE)
    await run(db_log, uid, "skip")
    await q.edit_message_text(f"No worries! I'll check in again in {minutes} min. 👍")


# --------------------------------------------------------------------------
# Feature 2: suggested movement activity (with mascot illustration)
# --------------------------------------------------------------------------
def activity_caption(act):
    steps = [x.strip() for x in str(act["steps"]).split("|") if x.strip()]
    lines = "\n".join(f"{i}. {esc(t)}" for i, t in enumerate(steps, 1))
    return (f"<b>{esc(act['name'])}</b>\n{lines}\n\n"
            "⏱ Takes about 2 minutes. Tap below when you're back!")


async def send_activity(bot, uid, act):
    caption = activity_caption(act)
    img = str(act.get("image", "")).strip()
    path = IMAGE_DIR / img
    is_gif = img.lower().endswith(".gif")
    send = bot.send_animation if is_gif else bot.send_photo
    kw = dict(caption=caption, parse_mode="HTML", reply_markup=BACK_KB)
    try:
        if img and img in FILE_IDS:
            await send(uid, FILE_IDS[img], **kw)
        elif img and path.is_file():
            with open(path, "rb") as f:
                msg = await send(uid, f, **kw)
            FILE_IDS[img] = msg.animation.file_id if is_gif else msg.photo[-1].file_id
        else:                                            # no picture: text only
            await bot.send_message(uid, caption, parse_mode="HTML", reply_markup=BACK_KB)
    except TelegramError as e:
        log.warning("Could not send activity to %s: %s", uid, e)


async def on_break(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    uid = q.from_user.id
    await q.answer()
    reset_ignored(ctx, uid)
    remove_jobs(ctx, f"nudge_{uid}")                     # pause nudges during the break
    remove_jobs(ctx, f"checkin_{uid}")
    acts = await run(all_activities)
    act = random.choice(acts) if acts else None
    ctx.bot_data.setdefault("last_activity", {})[uid] = act["id"] if act else ""
    await run(db_log, uid, "start", act["id"] if act else "")
    await q.edit_message_text("🧍 Great choice! Here's your activity 👇")
    if act:
        await send_activity(ctx.bot, uid, act)
    else:
        await safe_send(ctx.bot, uid, "Stand up, stretch and walk around for 2 minutes! 🙆",
                        reply_markup=BACK_KB)
    ctx.job_queue.run_once(send_checkin, BREAK_SECONDS, chat_id=uid, name=f"checkin_{uid}")


# --------------------------------------------------------------------------
# Feature 3: break check-in (reinforcement)
# --------------------------------------------------------------------------
async def prompt_checkin(bot, jq, uid):
    await safe_send(bot, uid, "🌿 <b>How was your break?</b>\nWhat did you do?",
                    reply_markup=CHECKIN_KB)
    # keep reminders going even if they never answer the check-in
    schedule_nudge(jq, uid, USERS.get(uid, DEFAULT_INTERVAL) * MINUTE)


async def send_checkin(ctx: ContextTypes.DEFAULT_TYPE):
    await prompt_checkin(ctx.bot, ctx.job_queue, ctx.job.chat_id)


async def on_back(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    uid = q.from_user.id
    jobs = remove_jobs(ctx, f"checkin_{uid}")
    if not jobs:                                         # check-in already sent
        await q.answer("Your check-in is below 👇")
        return
    await q.answer()
    try:
        await q.edit_message_reply_markup(reply_markup=None)
    except TelegramError:
        pass
    await prompt_checkin(ctx.bot, ctx.job_queue, uid)


async def on_checkin(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    uid = q.from_user.id
    key = q.data.split(":", 1)[1]
    if key not in REINFORCE:
        await q.answer()
        return
    await q.answer()
    counts = key in MOVEMENT_RESPONSES
    reset_ignored(ctx, uid)
    activity = ctx.bot_data.setdefault("last_activity", {}).get(uid, "")
    result = await run(process_checkin, uid, "done" if counts else "no_break", activity, key)
    if counts:
        ctx.bot_data.setdefault("since", {})[uid] = now().timestamp()
    reschedule_if_active(ctx, uid, USERS.get(uid, DEFAULT_INTERVAL) * MINUTE)
    await q.edit_message_text(REINFORCE[key])
    extras = [m for m in (result["goal"], result["group"]) if m]
    if extras:
        await safe_send(ctx.bot, uid, "\n\n".join(extras))


# --------------------------------------------------------------------------
# Onboarding
# --------------------------------------------------------------------------
def interval_markup():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(f"⏱ {m} min", callback_data=f"iv:{m}") for m in (30, 45, 60)]])


ONBOARDING_TEXT = "✅ Thanks! How often should I remind you to take a break while you study?"


async def start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if uid in USERS:
        await update.message.reply_text("👋 Welcome back! How often should I remind you to take a break?",
                                        reply_markup=interval_markup())
        return
    kb = InlineKeyboardMarkup([[InlineKeyboardButton("✅ I agree, let's go", callback_data="consent")]])
    await update.message.reply_text(WELCOME, reply_markup=kb, parse_mode="HTML")


async def on_consent(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    uid = q.from_user.id
    if uid not in USERS:
        await run(db_add_user, uid, DEFAULT_INTERVAL)
        USERS[uid] = DEFAULT_INTERVAL
        PROFILE[uid] = {"nickname": "", "group": ""}
    await q.edit_message_text(ONBOARDING_TEXT, reply_markup=interval_markup())


async def on_interval(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    uid = q.from_user.id
    if uid not in USERS:
        await q.answer("Please send /start first.", show_alert=True)
        return
    await q.answer()
    minutes = int(q.data.split(":")[1])
    USERS[uid] = minutes
    await run(db_set_interval, uid, minutes)
    try:
        await q.edit_message_text(
            f"⏱ Got it! I'll remind you every {minutes} min while you study.\n\n"
            "Ready? Send /study to start a session.")
    except BadRequest as e:
        if "Message is not modified" not in str(e):
            raise

async def interval_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in USERS:
        await update.message.reply_text("Please send /start first 🙂")
        return
    await update.message.reply_text("How often should I remind you?", reply_markup=interval_markup())


# --------------------------------------------------------------------------
# Knowledge content
# --------------------------------------------------------------------------
def daily_content():
    d = now().date().toordinal()
    pool = FACTS if d % 2 == 0 else MYTHS
    return pool[(d // 2) % len(pool)]


async def daily_tip(ctx: ContextTypes.DEFAULT_TYPE):
    peer = await run(approved_tips)
    d = now().date().toordinal()
    if peer and d % 3 == 2:                      # every third day: a tip from a student
        text = "💬 <b>Tip from a fellow student</b>\n" + format_tip(peer[(d // 3) % len(peer)])
    else:
        text = daily_content()
    for uid in list(USERS):
        await safe_send(ctx.bot, uid, text)


async def tip(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(random.choice(FACTS + MYTHS), parse_mode="HTML")


# --------------------------------------------------------------------------
# Stats and challenges
# --------------------------------------------------------------------------
async def stats(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if uid not in USERS:
        await update.message.reply_text("Please send /start first 🙂")
        return
    await update.message.reply_text(await run(build_stats, uid), parse_mode="HTML")


def challenge_text(ch):
    return (f"🔥 <b>Today's challenge: {esc(ch['name'])}</b>\n"
            f"{esc(ch['desc'])}\nTarget: {esc(ch['target'])} break(s)")


def join_markup(cid):
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("🙌 I'm in!", callback_data=f"join:{cid}"),
        InlineKeyboardButton("Not today", callback_data="nojoin"),
    ]])


def progress_markup(cid):
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ I did it! (log 1)", callback_data=f"cdone:{cid}")]])


async def challenge_broadcast(ctx: ContextTypes.DEFAULT_TYPE):
    ch = await run(today_challenge)
    if not ch:
        return
    for uid in list(USERS):
        await safe_send(ctx.bot, uid, challenge_text(ch), reply_markup=join_markup(ch["id"]))


async def challenge_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    ch = await run(today_challenge)
    if not ch:
        await update.message.reply_text("No challenge today, but a new one is coming soon! 🔥")
        return
    joined = await run(active_joined_challenge, update.effective_user.id)
    markup = progress_markup(ch["id"]) if joined else join_markup(ch["id"])
    await update.message.reply_text(challenge_text(ch), reply_markup=markup,
                                    parse_mode="HTML")


async def on_join(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    uid = q.from_user.id
    if uid not in USERS:
        await q.answer("Please send /start first.", show_alert=True)
        return
    await q.answer()
    result = await run(db_join, uid, q.data.split(":", 1)[1])
    msg = {"joined": "🙌 You're in! Complete your breaks and I'll track your progress.",
           "already": "You've already joined today's challenge. Keep going! 💪",
           "expired": "That challenge has ended. Watch out for the next one!"}[result]
    cid = q.data.split(":", 1)[1]
    await q.edit_message_text(
        msg, reply_markup=progress_markup(cid) if result != "expired" else None)


async def on_cdone(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    uid = q.from_user.id
    if uid not in USERS:
        await q.answer("Please send /start first.", show_alert=True)
        return
    await q.answer()
    cid = q.data.split(":", 1)[1]
    ch = await run(today_challenge)
    if not ch or str(ch["id"]) != cid:
        await q.edit_message_text("That challenge has ended. Watch out for the next one!")
        return
    msg = await run(update_challenge_progress, uid)
    if msg is None:   # not joined, or already completed
        await q.edit_message_text("You've already completed today's challenge! 🏅")
        return
    finished = "Challenge complete" in msg
    await q.edit_message_text(
        msg, parse_mode="HTML",
        reply_markup=None if finished else progress_markup(cid))


async def on_nojoin(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    await q.edit_message_text("No problem, see you at the next one! 👋")


async def evening_nudge(ctx: ContextTypes.DEFAULT_TYPE):
    ch = await run(today_challenge)
    if not ch:
        return
    for uid, left in await run(unfinished_joins, ch):
        await safe_send(ctx.bot, uid,
                        f"💪 You're {left} break(s) away from finishing today's challenge: "
                        f"<b>{esc(ch['name'])}</b>!")


# --------------------------------------------------------------------------
# Feature 4: nickname, groups, leaderboard, peer tips
# --------------------------------------------------------------------------
async def need_user(update: Update):
    if update.effective_user.id in USERS:
        return True
    await update.message.reply_text("Please send /start first to agree and set up 🙂")
    return False


def profile(uid):
    return PROFILE.setdefault(uid, {"nickname": "", "group": ""})


async def nickname_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await need_user(update):
        return
    uid = update.effective_user.id
    name = " ".join(ctx.args).strip()
    if not NICK_RE.match(name):
        cur = profile(uid)["nickname"]
        await update.message.reply_text(
            "Pick a nickname (2-16 letters or numbers, not your real name):\n/nickname Pip"
            + (f"\nCurrent nickname: {cur}" if cur else ""))
        return
    profile(uid)["nickname"] = name
    await run(db_set_user_field, uid, "nickname", name)
    await update.message.reply_text(
        f"✅ Nickname set to <b>{esc(name)}</b>. It's only shown to groups you join "
        "and next to tips you share.", parse_mode="HTML")


async def creategroup_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await need_user(update):
        return
    uid = update.effective_user.id
    prof = profile(uid)
    if not prof["nickname"]:
        await update.message.reply_text(
            "First choose a nickname so friends can see you on the leaderboard:\n/nickname Pip")
        return
    if prof["group"]:
        await update.message.reply_text(
            "You're already in a group. Send /leavegroup first to start or join a different one.")
        return
    name = " ".join(ctx.args).strip()
    if not GROUP_RE.match(name):
        await update.message.reply_text(
            "Give your group a name (3-24 letters or numbers):\n/creategroup Hall 5 Study Squad")
        return
    code = await run(db_create_group, uid, name)
    prof["group"] = code
    await update.message.reply_text(
        f"🎉 Group <b>{esc(name)}</b> created!\n\n"
        f"Share this code with friends: <code>{code}</code>\n"
        f"They join with /joingroup {code}\n\n"
        "See your group's week with /leaderboard.", parse_mode="HTML")


async def joingroup_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await need_user(update):
        return
    uid = update.effective_user.id
    prof = profile(uid)
    if not prof["nickname"]:
        await update.message.reply_text(
            "First choose a nickname so friends can see you on the leaderboard:\n/nickname Pip")
        return
    if prof["group"]:
        await update.message.reply_text(
            "You're already in a group. Send /leavegroup first to join a different one.")
        return
    code = (ctx.args[0] if ctx.args else "").strip().upper()
    if not code:
        await update.message.reply_text("Send the code your friend gave you:\n/joingroup ABC23")
        return
    if code not in GROUPS:
        await update.message.reply_text("I couldn't find that code. Check it with your friend and try again.")
        return
    prof["group"] = code
    await run(db_set_user_field, uid, "group_code", code)
    await update.message.reply_text(
        f"👥 You joined <b>{esc(GROUPS[code])}</b>!\n"
        f"Members can see your nickname ({esc(prof['nickname'])}) and your weekly break "
        "completion. Leave any time with /leavegroup.\n\nSee the group with /leaderboard.",
        parse_mode="HTML")


async def leavegroup_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await need_user(update):
        return
    uid = update.effective_user.id
    prof = profile(uid)
    if not prof["group"]:
        await update.message.reply_text("You're not in a group.")
        return
    prof["group"] = ""
    await run(db_set_user_field, uid, "group_code", "")
    await update.message.reply_text(
        "You left the group, and its members can no longer see your stats. "
        "You can join another any time with /joingroup CODE.")


async def leaderboard_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await need_user(update):
        return
    text = await run(build_leaderboard, update.effective_user.id)
    if text is None:
        await update.message.reply_text(
            "You're not in a group yet.\nStart one with /creategroup Name "
            "or join a friend's with /joingroup CODE.")
        return
    await update.message.reply_text(text, parse_mode="HTML")


async def sharetip_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await need_user(update):
        return
    uid = update.effective_user.id
    text = " ".join(ctx.args).strip()
    if not TIP_MIN <= len(text) <= TIP_MAX:
        await update.message.reply_text(
            f"Share a short movement tip ({TIP_MIN}-{TIP_MAX} characters):\n"
            "/sharetip I stand up and stretch every time I finish a chapter")
        return
    ok = await run(db_add_tip, uid, profile(uid)["nickname"], text)
    await update.message.reply_text(
        "Thanks! Your tip will appear after a quick check ✅" if ok
        else f"You've shared {MAX_TIPS_PER_DAY} tips today. Come back tomorrow! 🙏")


async def tips_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    tips = await run(approved_tips)
    if not tips:
        await update.message.reply_text(
            "No student tips yet. Be the first!\n/sharetip your movement tip")
        return
    picks = random.sample(tips, min(3, len(tips)))
    await update.message.reply_text(
        "💬 <b>Tips from fellow students</b>\n" + "\n".join(format_tip(t) for t in picks)
        + "\n\nGot your own? /sharetip your tip", parse_mode="HTML")


# --------------------------------------------------------------------------
# Feedback, help, errors
# --------------------------------------------------------------------------
async def feedback(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    text = " ".join(ctx.args).strip()
    if not text:
        await update.message.reply_text("Send your comments like this:\n/feedback your message here")
        return
    await run(db_feedback, update.effective_user.id, text)
    await update.message.reply_text("Thanks for your feedback! 🙏")


async def help_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(HELP, parse_mode="HTML")


async def on_error(update, ctx: ContextTypes.DEFAULT_TYPE):
    log.error("Error while handling an update", exc_info=ctx.error)


async def post_init(app: Application):
    await app.bot.set_my_commands([
        ("start", "Set up the bot"), ("study", "Start a study session"),
        ("stop", "End your session"), ("stats", "Your breaks, streak and badges"),
        ("challenge", "Today's challenge"), ("tip", "A quick fact or myth"),
        ("nickname", "Set your nickname"), ("creategroup", "Start a group with friends"),
        ("joingroup", "Join a group with a code"), ("leaderboard", "Your group's week"),
        ("leavegroup", "Leave your group"), ("sharetip", "Share a movement tip"),
        ("tips", "Tips from fellow students"),
        ("interval", "Change reminder interval"), ("feedback", "Send feedback"),
        ("help", "List commands"),
    ])


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------
def main():
    connect()
    USERS.update(db_all_users())
    load_community()
    log.info("Connected to Google Sheets. %d existing users.", len(USERS))

    app = Application.builder().token(BOT_TOKEN).post_init(post_init).build()

    for name, fn in [("start", start), ("study", study), ("stop", stop),
                     ("stats", stats), ("challenge", challenge_cmd), ("tip", tip),
                     ("interval", interval_cmd), ("feedback", feedback),
                     ("nickname", nickname_cmd), ("creategroup", creategroup_cmd),
                     ("joingroup", joingroup_cmd), ("leavegroup", leavegroup_cmd),
                     ("leaderboard", leaderboard_cmd), ("sharetip", sharetip_cmd),
                     ("tips", tips_cmd), ("help", help_cmd)]:
        app.add_handler(CommandHandler(name, fn))

    for pattern, fn in [("^consent$", on_consent), ("^iv:", on_interval),
                        ("^brk$", on_break), ("^snz$", on_snooze), ("^skp$", on_skip),
                        ("^back$", on_back), ("^chk:", on_checkin),
                        ("^join:", on_join), ("^nojoin$", on_nojoin),
                        ("^cdone:", on_cdone)]:
        app.add_handler(CallbackQueryHandler(fn, pattern=pattern))
    app.add_error_handler(on_error)

    jq = app.job_queue
    jq.run_daily(challenge_broadcast, time=dt.time(9, 0, tzinfo=SGT), name="challenge_broadcast")
    jq.run_daily(daily_tip, time=dt.time(12, 0, tzinfo=SGT), name="daily_tip")
    jq.run_daily(evening_nudge, time=dt.time(18, 0, tzinfo=SGT), name="evening_nudge")

    log.info("Kaki Break is running.")
    app.run_polling()


if __name__ == "__main__":
    main()
