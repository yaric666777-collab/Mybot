"""
🦆 Duck Sideload — Telegram Mini App про сайдлоадинг на iOS
Всё в одном файле: aiogram 3 + aiohttp + SQLite + HTML (внутри).

Установка:
    pip install aiogram aiohttp

Запуск:
    1) Получи токен у @BotFather
    2) Подними HTTPS-туннель на порт 8080 (Telegram требует https):
           cloudflared tunnel --url http://localhost:8080
       или  ngrok http 8080
    3) export BOT_TOKEN="123:ABC"
       export WEBAPP_URL="https://твой-туннель.trycloudflare.com"
       export ADMIN_ID="твой_telegram_id"   # необязательно, для /stats
       python duck_sideload_bot.py
"""
import asyncio
import hashlib
import hmac
import json
import logging
import os
import sqlite3
import time
from urllib.parse import parse_qsl

from aiogram import Bot, Dispatcher
from aiogram.filters import Command, CommandStart
from aiogram.types import (InlineKeyboardButton, InlineKeyboardMarkup,
                           MenuButtonWebApp, Message, WebAppInfo)
from aiohttp import web

BOT_TOKEN = os.getenv("BOT_TOKEN", "PUT_TOKEN_HERE")
WEBAPP_URL = os.getenv("WEBAPP_URL", "https://example.com")
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))
PORT = int(os.getenv("PORT", "8080"))
DB_PATH = os.getenv("DB_PATH", "ducks.db")

logging.basicConfig(level=logging.INFO)

# ───────────────────────── SQLite ─────────────────────────
db = sqlite3.connect(DB_PATH, check_same_thread=False)
db.row_factory = sqlite3.Row


def init_db():
    db.executescript("""
    CREATE TABLE IF NOT EXISTS users(
        id INTEGER PRIMARY KEY,
        name TEXT, username TEXT,
        joined INTEGER, last_seen INTEGER
    );
    CREATE TABLE IF NOT EXISTS progress(
        user_id INTEGER, method TEXT, step INTEGER,
        PRIMARY KEY(user_id, method, step)
    );
    """)
    db.commit()


def upsert_user(uid, name, username):
    now = int(time.time())
    db.execute("""INSERT INTO users(id,name,username,joined,last_seen) VALUES(?,?,?,?,?)
                  ON CONFLICT(id) DO UPDATE SET name=excluded.name,
                  username=excluded.username, last_seen=excluded.last_seen""",
               (uid, name, username, now, now))
    db.commit()


def get_progress(uid):
    res = {}
    for r in db.execute("SELECT method, step FROM progress WHERE user_id=?", (uid,)):
        res.setdefault(r["method"], []).append(r["step"])
    return res


def set_step(uid, method, step, done):
    if done:
        db.execute("INSERT OR IGNORE INTO progress VALUES(?,?,?)", (uid, method, step))
    else:
        db.execute("DELETE FROM progress WHERE user_id=? AND method=? AND step=?",
                   (uid, method, step))
    db.commit()


# ─────────────── Проверка initData от Telegram ───────────────
def check_init_data(init_data: str):
    try:
        data = dict(parse_qsl(init_data, keep_blank_values=True))
        got_hash = data.pop("hash", None)
        if not got_hash:
            return None
        check = "\n".join(f"{k}={v}" for k, v in sorted(data.items()))
        secret = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
        calc = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(calc, got_hash):
            return None
        if time.time() - int(data.get("auth_date", 0)) > 86400:
            return None
        return json.loads(data["user"])
    except Exception:
        return None


# ───────────────────────── Web API ─────────────────────────
async def index(request):
    return web.Response(text=HTML, content_type="text/html")


async def api_state(request):
    body = await request.json()
    user = check_init_data(body.get("initData", ""))
    if not user:
        return web.json_response({"error": "auth"}, status=401)
    upsert_user(user["id"], user.get("first_name", ""), user.get("username"))
    return web.json_response({"progress": get_progress(user["id"]),
                              "name": user.get("first_name", "")})


async def api_toggle(request):
    body = await request.json()
    user = check_init_data(body.get("initData", ""))
    if not user:
        return web.json_response({"error": "auth"}, status=401)
    method, step = str(body.get("method", ""))[:32], int(body.get("step", 0))
    if 0 <= step < 20:
        set_step(user["id"], method, step, bool(body.get("done")))
    return web.json_response({"ok": True})


# ───────────────────────── Бот ─────────────────────────
dp = Dispatcher()


def kb():
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="🦆 Открыть гайд", web_app=WebAppInfo(url=WEBAPP_URL))
    ]])


@dp.message(CommandStart())
async def start(m: Message):
    u = m.from_user
    upsert_user(u.id, u.first_name, u.username)
    await m.answer(
        f"Кря, {u.first_name}! 🦆\n\n"
        "Я помогу разобраться, как ставить приложения на iPhone "
        "без App Store: AltStore, SideStore, Sideloadly, TrollStore и "
        "маркетплейсы в ЕС.\n\nЖми кнопку — внутри пошаговые чек-листы, "
        "твой прогресс сохраняется.",
        reply_markup=kb())


@dp.message(Command("help"))
async def help_(m: Message):
    await m.answer("/start — открыть мини-апп\n/progress — мой прогресс", reply_markup=kb())


@dp.message(Command("progress"))
async def progress(m: Message):
    p = get_progress(m.from_user.id)
    done = sum(len(v) for v in p.values())
    await m.answer(f"🦆 Выполнено шагов: {done}", reply_markup=kb())


@dp.message(Command("stats"))
async def stats(m: Message):
    if m.from_user.id != ADMIN_ID:
        return
    n = db.execute("SELECT COUNT(*) c FROM users").fetchone()["c"]
    s = db.execute("SELECT COUNT(*) c FROM progress").fetchone()["c"]
    await m.answer(f"👥 Пользователей: {n}\n✅ Отмеченных шагов: {s}")


async def main():
    init_db()
    app = web.Application()
    app.router.add_get("/", index)
    app.router.add_post("/api/state", api_state)
    app.router.add_post("/api/toggle", api_toggle)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", PORT).start()
    logging.info("Mini App на порту %s", PORT)

    bot = Bot(BOT_TOKEN)
    try:
        await bot.set_chat_menu_button(
            menu_button=MenuButtonWebApp(text="🦆 Гайд", web_app=WebAppInfo(url=WEBAPP_URL)))
    except Exception as e:
        logging.warning("menu button: %s", e)
    await dp.start_polling(bot)


# ───────────────────────── HTML (Mini App) ─────────────────────────
HTML = r"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover, user-scalable=no">
<title>Duck Sideload</title>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<style>
:root{
  --duck:#FFD43B; --duck2:#FFC61A; --beak:#FF9F1C;
  --tg:#2AABEE; --pond:#0F2D4A;
  --bg1:#DFF3FF; --bg2:#FFF6CF;
  --card:rgba(255,255,255,.78); --text:#0F2D4A; --sub:#5B7794; --line:rgba(15,45,74,.10);
  --ok:#2BC48A;
}
[data-theme=dark]{
  --bg1:#0B1D30; --bg2:#14283F;
  --card:rgba(24,48,74,.72); --text:#EAF6FF; --sub:#9DB7CE; --line:rgba(255,255,255,.10);
}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
html,body{margin:0}
body{
  font-family:-apple-system,"SF Pro Rounded","Nunito","Segoe UI",system-ui,sans-serif;
  color:var(--text);
  background:linear-gradient(180deg,var(--bg1) 0%,var(--bg2) 100%) fixed;
  min-height:100vh;
  padding:env(safe-area-inset-top) 16px calc(28px + env(safe-area-inset-bottom));
  overflow-x:hidden;
}
/* пузыри на фоне */
.bubbles{position:fixed;inset:0;pointer-events:none;z-index:0;overflow:hidden}
.bubbles i{position:absolute;bottom:-40px;width:var(--s);height:var(--s);border-radius:50%;
  background:radial-gradient(circle at 30% 30%,rgba(255,255,255,.9),rgba(255,255,255,.15));
  opacity:.5;animation:rise var(--d) linear infinite;left:var(--x)}
@keyframes rise{to{transform:translateY(-110vh) translateX(20px)}}
main{position:relative;z-index:1;max-width:520px;margin:0 auto}

/* hero */
.hero{text-align:center;padding:18px 0 6px}
.hero .duck{width:150px;height:150px;margin:0 auto;animation:bob 3s ease-in-out infinite}
@keyframes bob{50%{transform:translateY(-7px) rotate(-2deg)}}
.hero h1{font-size:30px;line-height:1.1;margin:6px 0 6px;font-weight:800;letter-spacing:-.5px}
.hero p{margin:0 auto;color:var(--sub);font-size:15px;max-width:320px}
.wave{height:18px;margin:10px auto 0;max-width:200px;
  background:radial-gradient(circle at 10px 0,transparent 9px,var(--tg) 10px,var(--tg) 12px,transparent 13px) 0 0/20px 18px repeat-x;opacity:.5}

/* tabs */
.tabs{position:relative;display:grid;grid-template-columns:repeat(3,1fr);background:var(--card);
  border:1px solid var(--line);border-radius:18px;padding:4px;margin:14px 0 16px;backdrop-filter:blur(14px)}
.tabs button{position:relative;z-index:1;border:0;background:none;font:inherit;font-weight:700;font-size:14px;
  color:var(--sub);padding:10px 0;border-radius:14px;transition:color .2s}
.tabs button.on{color:#3a2a00}
.tabs .pill{position:absolute;top:4px;bottom:4px;left:4px;width:calc((100% - 8px)/3);border-radius:14px;
  background:linear-gradient(180deg,var(--duck),var(--duck2));box-shadow:0 4px 12px rgba(255,170,0,.35);
  transition:transform .3s cubic-bezier(.3,1.4,.5,1)}

/* карточки методов */
.card{background:var(--card);border:1px solid var(--line);border-radius:24px;padding:16px;
  margin-bottom:12px;backdrop-filter:blur(14px);box-shadow:0 8px 24px rgba(15,45,74,.07)}
.m{display:grid;grid-template-columns:64px 1fr;gap:12px;align-items:center;cursor:pointer;transition:transform .15s}
.m:active{transform:scale(.97)}
.m .duck{width:64px;height:64px}
.m h3{margin:0 0 3px;font-size:18px}
.m p{margin:0;font-size:13.5px;color:var(--sub);line-height:1.35}
.tags{display:flex;flex-wrap:wrap;gap:6px;margin-top:8px}
.tag{font-size:12px;font-weight:700;padding:4px 9px;border-radius:99px;background:rgba(42,171,238,.14);color:var(--tg)}
.tag.warn{background:rgba(255,159,28,.18);color:#C97400}
[data-theme=dark] .tag.warn{color:#FFB84D}
.bar{height:6px;border-radius:9px;background:var(--line);margin-top:10px;overflow:hidden}
.bar b{display:block;height:100%;border-radius:9px;background:linear-gradient(90deg,var(--duck),var(--ok));transition:width .4s}

/* sheet */
.dim{position:fixed;inset:0;background:rgba(5,20,35,.5);opacity:0;pointer-events:none;transition:opacity .25s;z-index:5}
.dim.on{opacity:1;pointer-events:auto}
.sheet{position:fixed;left:0;right:0;bottom:0;z-index:6;max-height:88vh;overflow:auto;
  background:var(--bg1);border-radius:28px 28px 0 0;padding:10px 18px calc(24px + env(safe-area-inset-bottom));
  transform:translateY(105%);transition:transform .38s cubic-bezier(.2,1,.3,1);box-shadow:0 -10px 40px rgba(0,0,0,.25)}
.sheet.on{transform:none}
.grab{width:40px;height:5px;border-radius:9px;background:var(--line);margin:0 auto 12px}
.sheet h2{margin:0;font-size:24px}
.sheet .lead{color:var(--sub);font-size:14.5px;margin:4px 0 14px}
.step{display:grid;grid-template-columns:30px 1fr;gap:12px;align-items:start;padding:13px 0;border-top:1px solid var(--line);cursor:pointer}
.chk{width:28px;height:28px;border-radius:50%;border:2.5px solid var(--sub);display:grid;place-items:center;
  transition:all .25s cubic-bezier(.3,1.6,.5,1);color:transparent;font-size:15px;font-weight:900}
.step.done .chk{background:var(--duck);border-color:var(--duck2);color:#3a2a00;transform:scale(1.08)}
.step span{font-size:15.5px;line-height:1.4}
.step.done span{opacity:.55;text-decoration:line-through}
.note{margin-top:12px;padding:12px 14px;border-radius:16px;background:rgba(255,159,28,.15);font-size:13.5px;line-height:1.4}

/* progress */
.ring{display:grid;place-items:center;position:relative;margin:4px auto 10px;width:170px;height:170px}
.ring svg.r{position:absolute;inset:0;transform:rotate(-90deg)}
.ring .duck{width:96px;height:96px}
.big{text-align:center}
.big h2{margin:6px 0 2px;font-size:22px}
.big p{margin:0;color:var(--sub);font-size:14px}
.row{display:flex;justify-content:space-between;align-items:center;padding:10px 0;border-top:1px solid var(--line);font-size:15px}
.row:first-child{border-top:0}

/* faq */
details{border-top:1px solid var(--line);padding:12px 0}
details:first-child{border-top:0}
summary{font-weight:700;font-size:15.5px;cursor:pointer;list-style:none;display:flex;justify-content:space-between;gap:10px}
summary::-webkit-details-marker{display:none}
summary::after{content:"＋";color:var(--tg);font-weight:900;transition:transform .25s}
details[open] summary::after{transform:rotate(45deg)}
details p{margin:8px 0 0;color:var(--sub);font-size:14.5px;line-height:1.45}

.foot{text-align:center;color:var(--sub);font-size:12.5px;margin-top:18px;line-height:1.4}
.rain{position:fixed;top:-60px;z-index:9;pointer-events:none;animation:fall 2.4s ease-in forwards;font-size:30px}
@keyframes fall{to{transform:translateY(115vh) rotate(360deg)}}
.eye{transform-box:fill-box;transform-origin:center;animation:blink 4.5s infinite}
@keyframes blink{0%,94%,100%{transform:scaleY(1)}97%{transform:scaleY(.1)}}
@media (prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}}
</style>
</head>
<body>
<div class="bubbles" id="bubbles"></div>
<main>
  <section class="hero">
    <div class="duck" id="heroDuck"></div>
    <h1>Кря-гайд по сайдлоадингу</h1>
    <p id="hello">Ставим приложения на iPhone без App Store. Выбери способ и отмечай шаги.</p>
    <div class="wave"></div>
  </section>

  <nav class="tabs" id="tabs">
    <div class="pill" id="pill"></div>
    <button class="on" data-t="0">Способы</button>
    <button data-t="1">Прогресс</button>
    <button data-t="2">Вопросы</button>
  </nav>

  <div id="view"></div>
  <p class="foot">Сайдлоадинг — только для приложений, на которые у тебя есть права.<br>Условия Apple и версии iOS меняются — сверяйся с официальными сайтами.</p>
</main>

<div class="dim" id="dim"></div>
<div class="sheet" id="sheet"></div>

<script>
const tg = window.Telegram && Telegram.WebApp;
if (tg){ tg.ready(); tg.expand(); }
document.documentElement.dataset.theme = (tg && tg.colorScheme) || (matchMedia('(prefers-color-scheme:dark)').matches ? 'dark':'light');
try{ tg && tg.setHeaderColor && tg.setHeaderColor(document.documentElement.dataset.theme==='dark' ? '#0B1D30' : '#DFF3FF'); }catch(e){}
const hap = t => { try{ tg.HapticFeedback.impactOccurred(t||'light'); }catch(e){} };
const hapOk = () => { try{ tg.HapticFeedback.notificationOccurred('success'); }catch(e){} };

/* ───── 🦆 утка в стиле тг-стикеров ───── */
function duck(acc){
  acc = acc || '';
  const A = {
    glasses:'<g fill="none" stroke="#1d3557" stroke-width="2.6"><circle cx="82" cy="41" r="8" fill="rgba(255,255,255,.35)"/><circle cx="64" cy="43" r="7" fill="rgba(255,255,255,.35)"/><path d="M72 41 L74 41 M57 43 L50 40"/></g>',
    cap:'<path d="M55 30 Q76 4 98 28 Z" fill="#2AABEE"/><path d="M92 27 Q112 26 114 32 Q104 34 90 31Z" fill="#1c8fcb"/><circle cx="76" cy="12" r="3" fill="#fff"/>',
    crown:'<path d="M56 26 L60 8 L70 20 L78 4 L86 20 L96 8 L98 26 Z" fill="#FFB000" stroke="#E08A00" stroke-width="2" stroke-linejoin="round"/><circle cx="60" cy="8" r="2.5" fill="#FF5E5B"/><circle cx="78" cy="4" r="2.5" fill="#2AABEE"/><circle cx="96" cy="8" r="2.5" fill="#2BC48A"/>',
    phone:'<g transform="rotate(-12 46 84)"><rect x="36" y="70" width="22" height="34" rx="5" fill="#223B57"/><rect x="39" y="74" width="16" height="24" rx="2.5" fill="#2AABEE"/><circle cx="47" cy="86" r="4" fill="#fff"/></g>'
  };
  const head = (acc==='cap'||acc==='crown') ? A[acc] : '';
  const face = acc==='glasses' ? A.glasses : '';
  const hold = acc==='phone' ? A.phone : '';
  return `<svg viewBox="0 0 120 120" width="100%" height="100%" aria-hidden="true">
    <ellipse cx="60" cy="111" rx="34" ry="6" fill="rgba(15,45,74,.16)"/>
    <path d="M22 78 Q6 66 12 54 Q28 58 32 74Z" fill="#FFC61A"/>
    <ellipse cx="58" cy="84" rx="38" ry="27" fill="#FFD43B"/>
    <ellipse cx="52" cy="96" rx="26" ry="9" fill="#FFE27A" opacity=".7"/>
    <path d="M38 82 Q58 62 78 84 Q60 98 38 82Z" fill="#FFC61A"/>
    <circle cx="76" cy="44" r="25" fill="#FFDD57"/>
    <ellipse cx="68" cy="30" rx="9" ry="5" fill="#fff" opacity=".35" transform="rotate(-25 68 30)"/>
    <path d="M97 46 Q116 45 113 55 Q108 62 94 57Z" fill="#FF9F1C"/>
    <path d="M97 51 Q106 52 110 53" stroke="#D97B00" stroke-width="1.8" fill="none" stroke-linecap="round"/>
    <circle cx="90" cy="53" r="4.5" fill="#FF8FA3" opacity=".65"/>
    <g class="eye"><circle cx="83" cy="40" r="4" fill="#1d2b3a"/><circle cx="84.4" cy="38.6" r="1.4" fill="#fff"/></g>
    ${face}${head}${hold}
  </svg>`;
}

/* пузыри */
(function(){ const b=document.getElementById('bubbles'); for(let i=0;i<10;i++){
  const e=document.createElement('i'); e.style.setProperty('--s',(10+Math.random()*26)+'px');
  e.style.setProperty('--x',(Math.random()*100)+'%'); e.style.setProperty('--d',(9+Math.random()*10)+'s');
  e.style.animationDelay=(-Math.random()*14)+'s'; b.appendChild(e);} })();

/* ───── данные ───── */
const METHODS = [
 {id:'altstore', acc:'glasses', name:'AltStore', short:'Классика: нужен компьютер для установки и обновлений',
  tags:[['Нужен ПК'],['7 дней','warn'],['Бесплатно']],
  lead:'Ставит приложения через твой Apple ID. Раз в 7 дней приложения нужно обновлять — AltServer на компьютере делает это по Wi-Fi.',
  steps:['Установи AltServer на Mac или Windows-компьютер','Подключи iPhone по USB и включи синхронизацию по Wi-Fi','Через AltServer установи AltStore на iPhone (Apple ID нужен только для подписи)','Включи «Режим разработчика» (iOS 16+) и доверяй профилю в Настройках','Добавь .ipa в «My Apps» и обновляй приложения каждые 7 дней'],
  note:'С бесплатным Apple ID можно держать не более 3 активных приложений.'},
 {id:'sidestore', acc:'phone', name:'SideStore', short:'Как AltStore, но обновляется прямо с телефона',
  tags:[['ПК только раз'],['7 дней','warn'],['Бесплатно']],
  lead:'Форк AltStore: после первой установки компьютер не нужен — обновления идут через локальный VPN-профиль на самом iPhone.',
  steps:['Открой официальный сайт SideStore и выбери установку под свою ОС','Установи SideStore на iPhone с компьютера (первичная настройка)','Создай pairing-файл и загрузи его в SideStore','Включи локальный VPN-профиль, который просит SideStore','Добавляй источники приложений и обновляй всё с телефона'],
  note:'Следуй только официальной документации — шаги установки периодически меняются.'},
 {id:'sideloadly', acc:'cap', name:'Sideloadly', short:'Перетащил .ipa — получил приложение',
  tags:[['Нужен ПК'],['7 дней','warn'],['Просто']],
  lead:'Десктопная программа для Windows и macOS: подписывает .ipa твоим Apple ID и ставит на подключённый iPhone.',
  steps:['Скачай Sideloadly с официального сайта (Windows или macOS)','Подключи iPhone по USB и нажми «Доверять» на экране','Введи Apple ID (лучше отдельный, не основной)','Перетащи .ipa в окно и нажми Start','Включи «Режим разработчика» и доверяй профилю в Настройках → VPN и управление устройством'],
  note:'Подпись действует 7 дней — потом переустанови или обнови приложение.'},
 {id:'trollstore', acc:'crown', name:'TrollStore', short:'Навсегда, без подписи — но только на некоторых iOS',
  tags:[['Без срока'],['Ограничено iOS','warn'],['Без ПК*']],
  lead:'Использует особенность подписи в определённых версиях iOS и ставит приложения навсегда. Работает не на всех версиях и устройствах.',
  steps:['Проверь версию iOS и модель устройства в списке поддерживаемых на странице проекта TrollStore','Выбери установщик под свою версию iOS','Установи TrollStore и перезагрузи устройство','Ставь .ipa прямо из TrollStore — без 7-дневного срока'],
  note:'Если твоя версия не в списке — не пытайся ставить сторонние «установщики». Это частый способ подцепить мусор.'},
 {id:'eu', acc:'', name:'Маркетплейсы в ЕС', short:'Официально, но только если ты в Евросоюзе',
  tags:[['Только ЕС','warn'],['Официально'],['iOS 17.4+']],
  lead:'Из-за закона DMA в ЕС можно устанавливать альтернативные магазины приложений легально — без подписи на 7 дней.',
  steps:['Убедись, что у тебя iOS 17.4+ и ты находишься в ЕС с Apple ID региона ЕС','Открой сайт выбранного маркетплейса (например, AltStore PAL) в Safari','Разреши установку маркетплейса: Настройки → разработчик маркетплейса','Ставь приложения из каталога магазина'],
  note:'Доступность зависит от региона и правил Apple — проверь на официальных страницах.'}
];
const FAQ = [
 ['Это безопасно?','Сам способ — да, если брать инструменты с официальных сайтов и ставить .ipa из надёжных источников. Подозрительные «модифицированные» файлы — главный риск.'],
 ['Почему приложение пропадает через 7 дней?','Бесплатный Apple ID подписывает приложения на 7 дней. Нужно переподписать их (AltStore/SideStore делают это автоматически, пока открыты). Платный Developer-аккаунт даёт год.'],
 ['Нужен ли джейлбрейк?','Нет. Все способы, кроме TrollStore, работают на обычной системе. TrollStore тоже не джейлбрейк, но зависит от версии iOS.'],
 ['Приложение вылетает при запуске','Проверь «Режим разработчика» и доверие профилю в Настройках. Если подпись истекла — обнови приложение.'],
 ['Сколько приложений можно поставить?','С бесплатным Apple ID — до 3 активных приложений и ограниченное число новых App ID в неделю.'],
 ['Я в России / не в ЕС — что выбрать?','AltStore, SideStore или Sideloadly. Маркетплейсы по DMA доступны только в ЕС.']
];
const TOTAL = METHODS.reduce((a,m)=>a+m.steps.length,0);

/* ───── состояние ───── */
let progress = {};   // {method:[step,...]}
let authed = false, userName = '';
try{ progress = JSON.parse(localStorage.getItem('duck_progress')||'{}'); }catch(e){}
const saveLocal = () => { try{ localStorage.setItem('duck_progress', JSON.stringify(progress)); }catch(e){} };
async function api(path, body){
  const r = await fetch(path,{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify(Object.assign({initData:(tg&&tg.initData)||''},body||{}))});
  if(!r.ok) throw new Error(r.status); return r.json();
}
const isDone = (m,i) => (progress[m]||[]).includes(i);
const doneCount = m => (progress[m]||[]).length;
const doneTotal = () => Object.values(progress).reduce((a,v)=>a+v.length,0);

/* ───── вкладки ───── */
let tab = 0;
const view = document.getElementById('view');
function setTab(t){
  tab = t; hap('light');
  document.querySelectorAll('#tabs button').forEach(b=>b.classList.toggle('on', +b.dataset.t===t));
  document.getElementById('pill').style.transform = `translateX(${t*100}%)`;
  render();
}
document.querySelectorAll('#tabs button').forEach(b=>b.onclick=()=>setTab(+b.dataset.t));

function render(){ [renderMethods, renderProgress, renderFaq][tab](); }

function renderMethods(){
  view.innerHTML = METHODS.map(m=>{
    const p = Math.round(doneCount(m.id)/m.steps.length*100);
    return `<div class="card m" data-id="${m.id}">
      <div class="duck">${duck(m.acc)}</div>
      <div><h3>${m.name}</h3><p>${m.short}</p>
      <div class="tags">${m.tags.map(t=>`<span class="tag ${t[1]||''}">${t[0]}</span>`).join('')}</div>
      <div class="bar"><b style="width:${p}%"></b></div></div></div>`;
  }).join('');
  view.querySelectorAll('.m').forEach(el=>el.onclick=()=>openSheet(el.dataset.id));
}

function mood(p){
  if(p===0) return ['Утка скучает','Открой любой способ и отметь первый шаг.',''];
  if(p<40)  return ['Неплохое начало','Утка уже заинтересовалась.','glasses'];
  if(p<80)  return ['Плывём дальше','Ещё немного — и ты в теме.','cap'];
  if(p<100) return ['Почти готово','Остались последние шаги.','phone'];
  return ['Ты настоящий сайдлоадер!','Все шаги выполнены.','crown'];
}
function renderProgress(){
  const p = Math.round(doneTotal()/TOTAL*100), md = mood(p), C = 2*Math.PI*78;
  view.innerHTML = `<div class="card big">
    <div class="ring"><svg class="r" viewBox="0 0 170 170"><circle cx="85" cy="85" r="78" fill="none" stroke="var(--line)" stroke-width="10"/>
      <circle cx="85" cy="85" r="78" fill="none" stroke="var(--duck2)" stroke-width="10" stroke-linecap="round"
        stroke-dasharray="${C}" stroke-dashoffset="${C*(1-p/100)}" style="transition:stroke-dashoffset .6s"/></svg>
      <div class="duck">${duck(md[2])}</div></div>
    <h2>${md[0]}</h2><p>${md[1]} · ${p}%</p></div>
    <div class="card">${METHODS.map(m=>`<div class="row"><b>${m.name}</b><span>${doneCount(m.id)} / ${m.steps.length}</span></div>`).join('')}</div>`;
}
function renderFaq(){
  view.innerHTML = `<div class="card">${FAQ.map(f=>`<details><summary>${f[0]}</summary><p>${f[1]}</p></details>`).join('')}</div>`;
}

/* ───── шторка с шагами ───── */
const sheet = document.getElementById('sheet'), dim = document.getElementById('dim');
function openSheet(id){
  hap('medium');
  const m = METHODS.find(x=>x.id===id);
  sheet.innerHTML = `<div class="grab"></div>
    <div style="display:flex;gap:12px;align-items:center"><div style="width:56px;height:56px">${duck(m.acc)}</div>
    <h2>${m.name}</h2></div><p class="lead">${m.lead}</p>
    <div id="steps">${m.steps.map((s,i)=>`<div class="step ${isDone(id,i)?'done':''}" data-i="${i}"><div class="chk">✓</div><span>${s}</span></div>`).join('')}</div>
    <div class="note">⚠️ ${m.note}</div>`;
  sheet.querySelectorAll('.step').forEach(el=>el.onclick=()=>toggle(m, +el.dataset.i, el));
  sheet.scrollTop = 0;
  sheet.classList.add('on'); dim.classList.add('on');
  if(tg){ tg.BackButton.show(); tg.BackButton.onClick(closeSheet); }
}
function closeSheet(){
  sheet.classList.remove('on'); dim.classList.remove('on');
  if(tg){ tg.BackButton.hide(); tg.BackButton.offClick(closeSheet); }
  render();
}
dim.onclick = closeSheet;

async function toggle(m, i, el){
  const done = !isDone(m.id,i);
  const arr = progress[m.id] = (progress[m.id]||[]).filter(x=>x!==i);
  if(done) arr.push(i);
  el.classList.toggle('done', done); hap('light'); saveLocal();
  if(done && arr.length===m.steps.length){ hapOk(); rain(); }
  if(authed){ try{ await api('/api/toggle',{method:m.id,step:i,done}); }catch(e){} }
}
function rain(){
  for(let i=0;i<14;i++){ const d=document.createElement('div'); d.className='rain'; d.textContent='🦆';
    d.style.left=(Math.random()*95)+'vw'; d.style.animationDelay=(Math.random()*.9)+'s'; document.body.appendChild(d);
    setTimeout(()=>d.remove(),3600); }
}

/* ───── старт ───── */
document.getElementById('heroDuck').innerHTML = duck('glasses');
render();
(async function(){
  if(!(tg && tg.initData)) return;
  try{
    const r = await api('/api/state');
    progress = r.progress || {}; authed = true; userName = r.name || ''; saveLocal();
    if(userName) document.getElementById('hello').textContent = `Привет, ${userName}! Выбери способ и отмечай шаги — прогресс сохранится.`;
    render();
  }catch(e){}
})();
</script>
</body>
</html>
"""

if __name__ == "__main__":
    asyncio.run(main())
