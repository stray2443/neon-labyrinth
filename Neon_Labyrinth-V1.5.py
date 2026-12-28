# -*- coding: utf-8 -*-
"""
NEON LABIRINT — v1.5
3D-шутер с видом от первого лица (raycast-движок, как в Wolfenstein 3D),
написан на чистом pygame: без картинок, без звуковых файлов, без numpy.

ОБ ИГРЕ:
    Ты — хакер, запертый в неоновом цифровом лабиринте. На каждом уровне нужно собрать
    все энергоячейки, чтобы активировать портал, и уйти на следующий уровень.
    Враги патрулируют коридоры: один ползают и бьют вблизи, другие стреляют издалека.
    Каждые 10 уровней уровень охраняет БОСС (страж → охотник → титан, цикл).
    С v1.2: личные уровни игрока (опыт за убийства/ячейки/уровни), новые враги
    (камикадзе, снайпер, делитель), иконки интерфейса и полоса опыта в HUD.
    Лабиринт генерируется заново и растёт.
    За убийства и ячейки дают кредиты — трать их в МЕНЮ → ПРОКАЧКА
    (здоровье, урон, скорострельность, скорость, боезапас). Прокачка сохраняется.

УПРАВЛЕНИЕ:
    W / S        — вперёд / назад
    A / D        —strafe (шаги в сторону)
    Мышь или ←/→ — поворот
    Пробел / ЛКМ — выстрел
    P / Esc      — пауза
    R            — заново (после смерти)

КАК СОБРАТЬ .EXE:
    pip install pygame-ce pyinstaller
    pyinstaller --onefile --windowed Neon_Labyrinth-V1.5.py
"""

import os
import sys
import math
import random
import struct
import wave
import io
import json
import base64
import hashlib
from collections import deque

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
import pygame

# ---------- настройки ----------
VERSION = "1.5"             # версия игры
SW, SH = 480, 300          # внутреннее разрешение (v1.3: вдвое выше — менее «пиксельно»)
SCALE = 2                  # 480*2 x 300*2 = 960x600
W, H = SW * SCALE, SH * SCALE
FPS = 60
FOV_PLANE = 0.66           # "~66 градусов"
FOG = 13.0                 # дальность тумана в клетках

# скрытые тестовые хуки (не мешают игре, нужны только для автотеста)
_SMOKE = int(os.environ.get("NEON_SMOKE_FRAMES", "0"))
_TEST = os.environ.get("GAME_TEST", "0") == "1"
_SHOP_TEST = os.environ.get("NEON_SHOP_TEST", "0") == "1"
_SHOT = os.environ.get("NEON_SHOT", "0") == "1"   # скриншоты для визуальной проверки
_UI_SHOT = os.environ.get("NEON_UI_SHOT", "0") == "1"   # скриншоты меню
_UI_SHOP = os.environ.get("NEON_UI_SHOP", "0") == "1"   # скриншоты магазина
_UI_UPDATES = os.environ.get("NEON_UI_UPDATES", "0") == "1"  # скриншоты апдейт-лога
_UI_SET = os.environ.get("NEON_UI_SETTINGS", "0") == "1"     # скриншоты настроек
_UI_REC = os.environ.get("NEON_UI_RECORDS", "0") == "1"      # скриншоты рекордов
_BOSS_TEST = os.environ.get("NEON_BOSS_TEST", "0") == "1"  # автотест боссов

# ---------- цвета ----------
BG      = (8, 8, 18)
CYAN    = (80, 230, 255)
MAGENTA = (255, 80, 180)
ORANGE  = (255, 160, 60)
GREEN   = (110, 255, 140)
YELLOW  = (255, 220, 90)
RED     = (255, 70, 70)
WHITE   = (235, 235, 245)
DIM     = (120, 120, 150)
PURPLE  = (170, 110, 255)

# ---------- звуки (генерируются кодом) ----------
def _tone(f0, f1, ms, vol=0.3):
    rate = 22050
    n = int(rate * ms / 1000)
    phase = 0.0
    frames = bytearray()
    for i in range(n):
        t = i / n
        f = f0 + (f1 - f0) * t
        phase += 2 * math.pi * f / rate
        env = 1.0 - t
        v = (1.0 if math.sin(phase) >= 0 else -1.0) * env * vol
        frames += struct.pack("<h", int(v * 30000))
    w = io.BytesIO()
    with wave.open(w, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(bytes(frames))
    w.seek(0)
    return w


class _Mute:
    def play(self, *a):
        pass


def _init_sounds():
    try:
        pygame.mixer.init(22050, -16, 1, 512)
        return {
            "shoot":  pygame.mixer.Sound(_tone(1300, 220, 90, 0.12)),
            "hit":    pygame.mixer.Sound(_tone(320, 110, 70, 0.18)),
            "kill":   pygame.mixer.Sound(_tone(150, 30, 260, 0.30)),
            "hurt":   pygame.mixer.Sound(_tone(260, 50, 300, 0.32)),
            "pickup": pygame.mixer.Sound(_tone(520, 1050, 150, 0.20)),
            "portal": pygame.mixer.Sound(_tone(300, 900, 400, 0.22)),
            "eshoot": pygame.mixer.Sound(_tone(600, 280, 110, 0.12)),
        }
    except Exception:
        return {k: _Mute() for k in
                ("shoot", "hit", "kill", "hurt", "pickup", "portal", "eshoot")}


def make_music():
    """процедурный синтвейв-луп (v1.5): бас-арпеджио + пэд, без файлов."""
    try:
        import array, io, wave
        sr, dur = 22050, 4.0
        bass_seq = [55.0, 55.0, 65.4, 49.0]
        pad_ch = [(110.0, 164.8, 196.0), (130.8, 164.8, 196.0)]
        buf = array.array("h")
        for i in range(int(sr * dur)):
            t = i / sr
            step = int(t / (dur / 8)) % 8
            f = bass_seq[step // 2]
            v = 0.20 * math.sin(2 * math.pi * f * t)
            if (t % (dur / 8)) < (dur / 16):
                v += 0.07 * math.sin(2 * math.pi * f * 2 * t)
            ch = pad_ch[(step // 4) % 2]
            pad = 0.045 * (math.sin(2 * math.pi * ch[0] * t) +
                           math.sin(2 * math.pi * ch[1] * t) +
                           math.sin(2 * math.pi * ch[2] * t))
            buf.append(int(max(-1.0, min(1.0, v + pad)) * 32000))
        bio = io.BytesIO()
        w = wave.open(bio, "wb")
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr)
        w.writeframes(buf.tobytes()); w.close()
        return pygame.mixer.Sound(buffer=bio.getvalue())
    except Exception:
        return None


# фрагменты лора (v1.5): терминалы каждые 5 уровней
LORE = [
    "ЛАБИРИНТ — не тюрьма. Он — фильтр. Из выхода выходили единицы.",
    "Хранитель не охраняет ячейки. Он собирает вас, клетка за клеткой.",
    "Синяя метка на стене — прошлый забег. Чей? Не ваш. Пока что.",
    "Элита — не враг. Элита — тот, кто забыл, что он игрок.",
    "Порталы не ведут наружу. Они ведут туда, где вы ещё не были.",
    "Кислота помнит шаги тех, кто тут тонул.",
    "Титан спал вон там, за стеной, до того как стена появилась.",
    "Если увидишь три фигуры — бей ту, что мерцает. Она и есть ты.",
]


def _roll_level_flavor(g):
    """событие уровня + терминал лора (v1.5)."""
    g["event"] = random.choice(["glitch", "rain", "blackout", "slow"]) \
        if random.random() < 0.3 else None
    g["terminal"] = None
    if g["level"] % 5 == 0:
        grid = g["grid"]
        for _ in range(200):
            fx = random.randint(1, len(grid[0]) - 2)
            fy = random.randint(1, len(grid) - 2)
            if grid[fy][fx] == 0 and \
                    math.hypot(fx - g["px"], fy - g["py"]) > 6:
                g["terminal"] = (fx + 0.5, fy + 0.5)
                break
    if g["event"]:
        g["banner"] = f"УРОВЕНЬ {g['level']} — СОБЫТИЕ: " + {
            "glitch": "ГЛИТЧ", "rain": "ДОЖДЬ", "blackout": "БЛЭКАУТ",
            "slow": "ЗАМЕДЛЕНИЕ"}[g["event"]]
        g["banner_t"] = 3.0


# ---------- сохранения и прокачки ----------
SAVE_FILE = "neon_labyrinth_save.json"

# прокачки: (ключ, название, описание). Уровень 0..MAX_UPGRADE.
UPGRADES = [
    ("max_hp",   "ЗДОРОВЬЕ",    "+20 к максимальному HP"),
    ("damage",   "УРОН",        "+1 к урону выстрела"),
    ("firerate", "СКОРОСТРЕЛ",  "задержка выстрела -8%"),
    ("speed",    "СКОРОСТЬ",    "+0.15 к скорости бега"),
    ("ammo",     "БОЕЗАПАС",    "+6 патронов на старте"),
    ("mines",    "МИНЫ",        "+1 мина на старте (до 3)"),
    ("luck",     "УДАЧА",       "+5% шанс дропа за уровень"),
]
MAX_UPGRADE = 5

# апдейт-лог в игре (меню → «ОБНОВЛЕНИЯ»), с v1.3; новые версии добавляем сюда
UPDATE_LOG = [
    ("1.5", "28.12.2026", [
        "новые враги: щитовик, призрак, плевун (кислота)",
        "босс №4 «Мираж» + вторая фаза у всех боссов",
        "рельсотрон (Q), мины (E), перезарядка (опция)",
        "сложность: лёгкий / нормальный / кошмар",
        "бесконечный режим и рекорд глубины",
        "РЕКОРДЫ: топ-10 забегов и 30 достижений",
        "синтвейв-музыка, терминалы лора, события уровней",
        "пауза со статистикой, маркер портала на миникарте",
        "геймпад, апгрейды «Мины» и «Удача», авто-smooth",
    ]),
    ("1.4", "24.12.2026 — НЕ ВЫКЛАДЫВАЛАСЬ (вошла в 1.5)", [
        "выбор перка при повышении уровня (рогалик)",
        "рывок на Shift (перезарядка 2 с)",
        "элитные враги с 12-го уровня: жёлтое кольцо, двойной дроп",
        "настройки: чувствительность мыши, громкость, тряска",
        "статистика забега на экране смерти",
    ]),
    ("1.3", "23.12.2026", [
        "апдейт-лог прямо в игре — этот экран",
        "четыре палитры стен — меняются каждые 2 уровня",
        "гексагональный бейдж уровня игрока в HUD",
        "картинка менее пиксельная: 480×300 + сглаженный апскейл",
        "иконки и предметы — отдельными файлами из концепта (assets/)",
        "патроны, аптечка, порталы и энерго-ячейка — стиль концепта",
        "HUD патронов как в мок-концепте: пуля + крупная цифра",
        "обновлены версия и инструкция на GitHub",
    ]),
    ("1.2", "22.12.2026", [
        "уровень игрока: XP, награды, полоса опыта в HUD",
        "новые враги: камикадзе, снайпер, делитель",
        "боссы: охотник (20), титан (30), цикл 40+",
        "иконки в меню и HUD",
        "шифрование сейва + античит (подделка = стирание)",
    ]),
    ("1.1", "22.12.2026", [
        "босс каждые 10 уровней: HP-бар, портал запечатан",
        "улучшены текстуры стен и пушка",
    ]),
    ("1.0", "22.12.2026", [
        "первый релиз: raycast-движок, неоновый лабиринт",
        "процедурные текстуры, перспектива пола/потолка",
        "враги: ползун, стрелок, брут",
        "магазин прокачек, кредиты, сохранение",
        "звуки, пауза, меню, полный экран",
    ]),
]


def upgrade_cost(level):
    """Цена покупки уровня level -> level+1 (100, 200, 300, ...)."""
    return 100 * (level + 1)


def player_stats(data):
    """Боевые характеристики: прокачки + уровень игрока (v1.2) + перки (v1.4)."""
    u = data.get("upgrades", {})
    pk = data.get("perks", {})
    pl = max(1, int(data.get("p_level", 1)))
    return {
        # каждый уровень: +3 макс. HP; каждый 3-й: +1 урон; каждый 5-й: +5% скорость
        "max_hp": 100 + 20 * u.get("max_hp", 0) + 3 * (pl - 1) + 15 * pk.get("hp", 0),
        "dmg":    1 + u.get("damage", 0) + (pl - 1) // 3 + pk.get("dmg", 0),
        "cool":   max(0.10, 0.28 * (0.92 ** u.get("firerate", 0))),
        "spd":    (2.7 + 0.15 * u.get("speed", 0)) * (1 + 0.05 * (pl // 5))
                  * (1 + 0.08 * pk.get("spd", 0)),
        "ammo":   24 + 6 * u.get("ammo", 0),
        "crit":   0.10 * pk.get("crit", 0),
        "vamp":   0.06 * pk.get("vamp", 0),
    }


def data_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def _save_key():
    """Ключ шифра сейва, привязан к версии игры.

    Это защита от простого редактирования файла («накрутить статы»
    блокнотом), а не криптография от взлома кода игры.
    """
    # ВАЖНО: ключ НЕ должен зависеть от VERSION игры — иначе при повышении
    # версии сейв игрока станет нечитаемым и античит его сотрёт.
    return hashlib.sha256(b"NEON-LABYRINT::SAVE-KEY::").digest()


def _xor(data, key):
    return bytes(b ^ key[i % len(key)] for i, b in enumerate(data))


def encode_save(data):
    """dict -> зашифрованная base64-строка с контрольной суммой."""
    payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
    body = payload + hashlib.sha256(payload).digest()[:16]   # метка = хвост 16 байт
    return base64.b64encode(_xor(body, _save_key())).decode("ascii")


def decode_save(text):
    """Зашифрованная строка -> dict или None, если файл подделан/битый."""
    try:
        body = _xor(base64.b64decode(text.encode("ascii")), _save_key())
        payload, tag = body[:-16], body[-16:]
        if hashlib.sha256(payload).digest()[:16] != tag:
            return None                      # сейв подделан или повреждён
        raw = json.loads(payload.decode("utf-8"))
        return raw if isinstance(raw, dict) else None
    except Exception:
        return None


_anticheat_wiped = False    # флаг: прошлый сейв стёрт античитом (показ в меню)


def _save_path():
    return os.path.join(data_dir(), SAVE_FILE)


def _wipe_save(path):
    """античит: подделанный сейв стирается с диска."""
    try:
        os.remove(path)
    except OSError:
        pass


def load_save():
    global _anticheat_wiped
    default = {"hiscore": 0, "credits": 0,
               "upgrades": {k: 0 for k, _, _ in UPGRADES},
               "p_level": 1, "p_xp": 0,
               "perks": {k: 0 for k, _, _ in PERKS},
               "settings": {"sens": 1.0, "vol": 1.0, "shake": True,
                            "smooth": True, "reload": False},
               "difficulty": "normal", "depth": 1,
               "runs": [], "stats": {}, "ach": []}
    path = _save_path()
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw_text = f.read().strip()
        if raw_text.startswith("{"):
            raw = json.loads(raw_text)       # старый открытый формат — мигрируем
        else:
            raw = decode_save(raw_text)
        if not isinstance(raw, dict):
            if raw_text:
                _wipe_save(path)             # подделка/битый файл — стираем
                _anticheat_wiped = True
            return default
        d = {"hiscore": int(raw.get("hiscore", 0)),
             "credits": int(raw.get("credits", 0)),
             "upgrades": {k: int(raw.get("upgrades", {}).get(k, 0))
                          for k, _, _ in UPGRADES},
             "p_level": int(raw.get("p_level", 1)),
             "p_xp": int(raw.get("p_xp", 0)),
             "perks": {k: int(raw.get("perks", {}).get(k, 0))
                       for k, _, _ in PERKS}}
        stg = raw.get("settings") if isinstance(raw.get("settings"), dict) else {}
        d["settings"] = {"sens": min(3.0, max(0.2, float(stg.get("sens", 1.0)))),
                         "vol": min(1.0, max(0.0, float(stg.get("vol", 1.0)))),
                         "shake": bool(stg.get("shake", True)),
                         "smooth": bool(stg.get("smooth", True)),
                         "reload": bool(stg.get("reload", False))}
        d["difficulty"] = raw.get("difficulty") if raw.get("difficulty") \
            in DIFF else "normal"
        d["depth"] = int(raw.get("depth", 1))
        d["runs"] = [r for r in raw.get("runs", [])
                     if isinstance(r, dict)][:10]
        d["stats"] = raw.get("stats") if isinstance(raw.get("stats"), dict) else {}
        d["ach"] = [a for a in raw.get("ach", []) if isinstance(a, str)][:30]
        # здравый смысл: невозможные значения = читерский сейв, стираем
        if (d["hiscore"] < 0 or d["hiscore"] > 10_000_000 or
                d["credits"] < 0 or d["credits"] > 1_000_000 or
                not (1 <= d["p_level"] <= 999) or d["p_xp"] < 0 or
                any(v < 0 or v > MAX_UPGRADE for v in d["upgrades"].values()) or
                any(v < 0 or v > 999 for v in d["perks"].values())):
            _wipe_save(path)
            _anticheat_wiped = True
            return default
        return d
    except Exception:
        return default


def save_save(data):
    if _TEST or _SHOP_TEST or _UI_SHOT or _UI_SHOP or _UI_UPDATES or _UI_SET \
            or _UI_REC:
        return          # автотесты не трогают реальный файл сохранений
    try:
        with open(os.path.join(data_dir(), SAVE_FILE), "w", encoding="utf-8") as f:
            f.write(encode_save(data))       # всегда пишем зашифрованным
    except Exception:
        pass


# ---------- генерация уровня ----------
ENEMY_STATS = {
    "crawler": {"hp": 2, "speed": 1.7, "dmg": 12, "r": 0.30, "points": 100, "xp": 10},
    "shooter": {"hp": 3, "speed": 0.9, "dmg": 10, "r": 0.30, "points": 150, "xp": 15},
    "brute":   {"hp": 6, "speed": 1.1, "dmg": 22, "r": 0.42, "points": 300, "xp": 30},
    "kamikaze": {"hp": 2, "speed": 2.3, "dmg": 26, "r": 0.30, "points": 150, "xp": 15},
    "sniper":  {"hp": 3, "speed": 0.7, "dmg": 14, "r": 0.30, "points": 200, "xp": 20},
    "splitter": {"hp": 4, "speed": 1.2, "dmg": 10, "r": 0.34, "points": 180, "xp": 20},
    "shielder": {"hp": 4, "speed": 1.0, "dmg": 14, "r": 0.34, "points": 250, "xp": 20},
    "phantom":  {"hp": 3, "speed": 1.2, "dmg": 16, "r": 0.30, "points": 250, "xp": 20},
    "spitter":  {"hp": 3, "speed": 0.8, "dmg": 12, "r": 0.32, "points": 220, "xp": 18},
    "boss":     {"hp": 30, "speed": 1.3, "dmg": 30, "r": 0.55, "points": 1000, "xp": 200},
    "mirage_clone": {"hp": 1, "speed": 0.0, "dmg": 0, "r": 0.50, "points": 10, "xp": 0},
}
# вариации боссов: страж (10 ур.) → охотник (20) → титан (30), цикл с ростом HP
BOSS_VARIANTS = {
    "guardian": {},
    "hunter": {"speed": 1.8, "dmg": 26, "points": 1200},
    "titan":  {"speed": 0.9, "dmg": 34, "points": 1500},
    "mirage": {"speed": 1.2, "dmg": 30, "points": 1800, "xp": 300},
}

# перки на выбор при повышении уровня (v1.4): (id, имя, описание); стакаются,
# хранятся в сейве как мета-прогрессия
PERKS = [
    ("dmg",   "УРОН",      "+1 к урону выстрела"),
    ("hp",    "ЗДОРОВЬЕ",  "+15 макс. HP и лечение 15"),
    ("spd",   "СКОРОСТЬ",  "+8% к скорости бега"),
    ("crit",  "КРИТ",      "+10% шанс урона x2"),
    ("vamp",  "ВАМПИРИЗМ", "6% урона возвращается HP"),
    ("ammo",  "БОЕЗАПАС",  "+3 патрона за пикап"),
]

# сложность (v1.5): (множитель урона врагов, скорость, XP)
DIFF = {"easy": (0.7, 1.0, 1.2),
        "normal": (1.0, 1.0, 1.0),
        "nightmare": (1.35, 1.12, 0.9)}

# достижения (v1.5): 30 штук, хранятся в сейве
ACH = [
    ("k1", "ПЕРВАЯ КРОВЬ"), ("k50", "50 УБИЙСТВ"), ("k200", "200 УБИЙСТВ"),
    ("k500", "500 УБИЙСТВ"), ("cr25", "ОХОТНИК НА ПОЛЗУНОВ"),
    ("sh25", "МЕТАЛЛОЛОМ"), ("br10", "КРУШИТЕЛЬ БРЮТОВ"),
    ("ka10", "ТАНЕЦ КАМИКАДЗЕ"), ("sn10", "НОЧНОЙ СНАЙПЕР"),
    ("sp10", "РАСЩЕПЛЕНИЕ"), ("shd5", "ПРОБИТИЕ ЩИТА"),
    ("ph5", "ХОДЬБА СКВОЗЬ ФАЗУ"), ("ac5", "КИСЛОТНЫЙ ДОЖДЬ"),
    ("boss1", "ПЕРВЫЙ БОСС"), ("elite1", "ЭЛИТА ПОВЕРЖЕН"),
    ("elite5", "ОХОТА НА ЭЛИТ"), ("d5", "ГЛУБИНА 5"), ("d10", "ГЛУБИНА 10"),
    ("d15", "ГЛУБИНА 15"), ("d20", "ГЛУБИНА 20"), ("s1000", "1000 ОЧКОВ"),
    ("s5000", "5000 ОЧКОВ"), ("nohit", "БЕЗ УРОНА"), ("perk10", "10 ПЕРКОВ"),
    ("shop5", "МАКС АПГРЕЙД"), ("rail1", "ПЕРВЫЙ РЕЛСА-КИЛЛ"),
    ("mine1", "ПЕРВАЯ МИНА"), ("ph2k", "БОСС ВО 2-Й ФАЗЕ"),
    ("mirage", "МИРАЖ РАЗОБЛАЧЕН"), ("time10", "10 МИНУТ В ЛАБИРИНТЕ"),
]


def gen_level(level):
    """Лабиринт (алгоритм с возвратом) + расстановка ячеек, врагов и портала."""
    cw = ch = min(6 + level, 13)              # размер в "комнатах"
    gw, gh = cw * 2 + 1, ch * 2 + 1
    grid = [[1] * gw for _ in range(gh)]

    # прокладываем лабиринт
    vis = [[False] * cw for _ in range(ch)]
    stack = [(0, 0)]
    vis[0][0] = True
    grid[1][1] = 0
    while stack:
        cx, cy = stack[-1]
        opts = []
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            nx, ny = cx + dx, cy + dy
            if 0 <= nx < cw and 0 <= ny < ch and not vis[ny][nx]:
                opts.append((nx, ny, dx, dy))
        if opts:
            nx, ny, dx, dy = random.choice(opts)
            vis[ny][nx] = True
            grid[cy * 2 + 1 + dy][cx * 2 + 1 + dx] = 0   # сносим стену между
            grid[ny * 2 + 1][nx * 2 + 1] = 0
            stack.append((nx, ny))
        else:
            stack.pop()

    # делаем пару петель, чтобы не было тупиков-ловушек
    for y in range(1, gh - 1):
        for x in range(1, gw - 1):
            if grid[y][x] == 1 and random.random() < 0.16:
                if (grid[y][x - 1] == 0 and grid[y][x + 1] == 0) or \
                   (grid[y - 1][x] == 0 and grid[y + 1][x] == 0):
                    grid[y][x] = 0

    # BFS от старта: находим самую дальнюю клетку (там будет портал)
    dist = [[-1] * gw for _ in range(gh)]
    dq = deque([(1, 1)])
    dist[1][1] = 0
    far, maxd = (1, 1), 0
    while dq:
        x, y = dq.popleft()
        if dist[y][x] > maxd:
            maxd = dist[y][x]
            far = (x, y)
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            nx, ny = x + dx, y + dy
            if 0 <= nx < gw and 0 <= ny < gh and grid[ny][nx] == 0 and dist[ny][nx] < 0:
                dist[ny][nx] = dist[y][x] + 1
                dq.append((nx, ny))

    floors = [(x, y) for y in range(gh) for x in range(gw) if grid[y][x] == 0]

    # энергоячейки — подальше от старта
    need = min(3 + level // 2, 7)
    cand = [f for f in floors
            if dist[f[1]][f[0]] > 4 and f != far and dist[f[1]][f[0]] >= maxd * 0.3]
    random.shuffle(cand)
    cells = [{"x": x + 0.5, "y": y + 0.5, "kind": "cell", "bob": random.uniform(0, 6)}
             for x, y in cand[:need]]

    # враги
    n_en = min(3 + level * 2, 18)
    cand2 = [f for f in floors if dist[f[1]][f[0]] > 6 and f != far]
    random.shuffle(cand2)
    enemies = []
    for x, y in cand2[:n_en]:
        r = random.random()
        if level >= 3 and r < 0.15:
            kind = "brute"
        elif level >= 4 and r < 0.27:
            kind = "kamikaze"
        elif level >= 5 and r < 0.39:
            kind = "sniper"
        elif level >= 6 and r < 0.51:
            kind = "splitter"
        elif level >= 7 and r < 0.60:
            kind = "shielder"
        elif level >= 8 and r < 0.68:
            kind = "phantom"
        elif level >= 9 and r < 0.75:
            kind = "spitter"
        elif r < min(0.85, 0.12 + 0.07 * level):
            kind = "shooter"
        else:
            kind = "crawler"
        st = ENEMY_STATS[kind]
        en = {
            "kind": kind, "x": x + 0.5, "y": y + 0.5,
            "hp": st["hp"], "max_hp": st["hp"],
            "alert": False, "wt": random.uniform(0, 6),
            "wdx": random.uniform(-1, 1), "wdy": random.uniform(-1, 1),
            "shoot_t": random.uniform(1.0, 2.5), "atk_t": 0.0,
        }
        if kind == "shielder":
            en["shield"] = 4
        if kind == "phantom":
            en["ph_t"] = random.uniform(1.5, 3.0)
        st = ENEMY_STATS[kind]
        if level >= 12 and random.random() < 0.15:
            # элита (v1.4): жёлтое кольцо, быстрее и крепче, двойной дроп
            en["elite"] = True
            en["hp"] = en["max_hp"] = int(st["hp"] * 1.5)
            en["spd_mul"] = 1.3
            en["dmg_mul"] = 1.25
        enemies.append(en)

    # босс на каждом 10-м уровне: пока жив, портал заблокирован
    if level % 10 == 0:
        used = set(cand[:need]) | set(cand2[:n_en])
        cand3 = [f for f in floors
                 if dist[f[1]][f[0]] > 8 and f != far and f not in used]
        if not cand3:
            cand3 = [f for f in floors if f != far and f not in used]
        if cand3:
            bx, by = random.choice(cand3)
            bidx = (level // 10 - 1) % 4   # страж→охотник→титан→мираж
            btype = ("guardian", "hunter", "titan", "mirage")[bidx]
            bhp = 24 + 6 * (level // 10)      # 30 HP на 10-м, 36 на 20-м, 42 на 30-м
            enemies.append({
                "kind": "boss", "btype": btype, "x": bx + 0.5, "y": by + 0.5,
                "hp": bhp, "max_hp": bhp,
                "alert": False, "wt": random.uniform(0, 6),
                "wdx": random.uniform(-1, 1), "wdy": random.uniform(-1, 1),
                "shoot_t": random.uniform(1.0, 2.0), "atk_t": 0.0,
                "dash": 0.0, "dash_t": 1.5, "spin": 0.0,
            })

    return {
        "grid": grid, "gw": gw, "gh": gh,
        "portal": (far[0] + 0.5, far[1] + 0.5),
        "cells": cells, "cells_need": need, "cells_got": 0,
        "enemies": enemies,
    }


# ---------- помощники для карты ----------
def los(grid, x0, y0, x1, y1):
    """Есть ли прямая видимость (пробный рейкаст)."""
    dx, dy = x1 - x0, y1 - y0
    d = math.hypot(dx, dy)
    if d < 0.001:
        return True
    steps = max(2, int(d * 6))
    gh, gw = len(grid), len(grid[0])
    for i in range(1, steps):
        t = i / steps
        cx, cy = int(x0 + dx * t), int(y0 + dy * t)
        if not (0 <= cy < gh and 0 <= cx < gw) or grid[cy][cx] == 1:
            return False
    return True


def walkable(grid, x, y, r=0.22):
    gh, gw = len(grid), len(grid[0])
    for ox, oy in ((r, 0), (-r, 0), (0, r), (0, -r)):
        cx, cy = int(x + ox), int(y + oy)
        if not (0 <= cy < gh and 0 <= cx < gw) or grid[cy][cx] == 1:
            return False
    return True


def cast_dist(grid, px, py, dx, dy, maxd=30.0):
    """Расстояние до стены вдоль луча (для хитскана)."""
    gh, gw = len(grid), len(grid[0])
    mx, my = int(px), int(py)
    ddx = abs(1.0 / dx) if dx != 0 else 1e30
    ddy = abs(1.0 / dy) if dy != 0 else 1e30
    if dx < 0:
        step_x, sdx = -1, (px - mx) * ddx
    else:
        step_x, sdx = 1, (mx + 1 - px) * ddx
    if dy < 0:
        step_y, sdy = -1, (py - my) * ddy
    else:
        step_y, sdy = 1, (my + 1 - py) * ddy
    for _ in range(128):
        if sdx < sdy:
            sdx += ddx
            mx += step_x
            side = 0
        else:
            sdy += ddy
            my += step_y
            side = 1
        d = (sdx - ddx) if side == 0 else (sdy - ddy)
        if d > maxd:
            return maxd
        if not (0 <= my < gh and 0 <= mx < gw) or grid[my][mx] == 1:
            return d
    return maxd


# ---------- спрайты (рисуются кодом) ----------
_BASE = {}
_SHADE_CACHE = {}


def _asset_sprite(key, size=48):
    """Спрайт отдельным файлом из assets/ (растеризован из концепта v1.2)."""
    ap = os.path.join(data_dir(), "assets", key + ".png")
    if os.path.exists(ap):
        return pygame.transform.smoothscale(
            pygame.image.load(ap).convert_alpha(), (size, size))
    return None


def base_sprite(kind):
    if kind in _BASE:
        return _BASE[kind]
    s = pygame.Surface((48, 48), pygame.SRCALPHA)
    if kind == "crawler":
        for a in range(6):
            ang = a * math.pi / 3 + 0.3
            pygame.draw.line(s, (200, 60, 140), (24, 26),
                             (24 + math.cos(ang) * 18, 26 + math.sin(ang) * 18), 3)
        pygame.draw.circle(s, MAGENTA, (24, 26), 11)
        pygame.draw.circle(s, (255, 220, 240), (20, 23), 3)
        pygame.draw.circle(s, (255, 220, 240), (28, 23), 3)
    elif kind == "shooter":
        pygame.draw.circle(s, PURPLE, (24, 24), 13)
        pygame.draw.circle(s, CYAN, (24, 22), 6)
        pygame.draw.circle(s, (10, 10, 30), (24, 22), 3)
        pygame.draw.line(s, PURPLE, (24, 37), (24, 45), 4)
    elif kind == "brute":
        pts = [(24 + math.cos(a) * 16, 24 + math.sin(a) * 16)
               for a in [i * math.pi / 3 for i in range(6)]]
        pygame.draw.polygon(s, RED, pts)
        pygame.draw.polygon(s, (120, 20, 20), pts, 3)
        pygame.draw.circle(s, YELLOW, (24, 24), 5)
    elif kind == "boss":
        # босс: восьмиугольная броня, шипы и светящееся ядро
        for a in [i * math.pi / 4 for i in range(8)]:
            pygame.draw.line(s, (255, 140, 60),
                             (24 + math.cos(a) * 13, 24 + math.sin(a) * 13),
                             (24 + math.cos(a) * 23, 24 + math.sin(a) * 23), 3)
        pts = [(24 + math.cos(a) * 19, 24 + math.sin(a) * 19)
               for a in [i * math.pi / 4 + 0.4 for i in range(8)]]
        pygame.draw.polygon(s, (150, 30, 40), pts)
        pygame.draw.polygon(s, (255, 90, 60), pts, 2)
        pygame.draw.circle(s, YELLOW, (24, 24), 7)
        pygame.draw.circle(s, WHITE, (24, 24), 3)
    elif kind == "kamikaze":
        # быстрый дрон: оранжевый наконечник со светящимся ядром
        pygame.draw.polygon(s, (255, 150, 40),
                            [(24, 6), (40, 38), (24, 30), (8, 38)])
        pygame.draw.polygon(s, (120, 60, 10),
                            [(24, 6), (40, 38), (24, 30), (8, 38)], 2)
        pygame.draw.circle(s, YELLOW, (24, 26), 5)
        pygame.draw.line(s, (255, 200, 120), (16, 42), (12, 48), 2)
        pygame.draw.line(s, (255, 200, 120), (32, 42), (36, 48), 2)
    elif kind == "sniper":
        pygame.draw.circle(s, (60, 130, 170), (22, 28), 11)
        pygame.draw.circle(s, (154, 220, 255), (22, 28), 11, 2)
        pygame.draw.circle(s, WHITE, (22, 28), 3)
        pygame.draw.line(s, (154, 220, 255), (30, 20), (44, 6), 3)
        pygame.draw.line(s, (154, 220, 255), (22, 12), (22, 6), 2)
        pygame.draw.line(s, (154, 220, 255), (22, 44), (22, 48), 2)
    elif kind == "splitter":
        pygame.draw.circle(s, GREEN, (24, 20), 12)
        pygame.draw.circle(s, (20, 80, 40), (24, 20), 12, 2)
        pygame.draw.line(s, (20, 80, 40), (24, 8), (24, 32), 2)
        pygame.draw.circle(s, GREEN, (15, 40), 7)
        pygame.draw.circle(s, GREEN, (33, 40), 7)
        pygame.draw.line(s, (110, 255, 140), (20, 30), (16, 35), 2)
        pygame.draw.line(s, (110, 255, 140), (28, 30), (32, 35), 2)
    elif kind == "boss_hunter":
        # «охотник»: стреловидный корпус цвета фуксии и крылья
        pts = [(24, 4), (40, 26), (34, 46), (14, 46), (8, 26)]
        pygame.draw.polygon(s, (200, 40, 120), pts)
        pygame.draw.polygon(s, (255, 120, 190), pts, 2)
        pygame.draw.line(s, (255, 160, 210), (24, 14), (24, 38), 3)
        pygame.draw.line(s, (255, 160, 210), (6, 26), (12, 30), 2)
        pygame.draw.line(s, (255, 160, 210), (42, 26), (36, 30), 2)
    elif kind == "boss_titan":
        # «титан»: крупные пурпурные кольца и радиальные шипы
        pygame.draw.circle(s, (120, 60, 200), (24, 24), 21, 3)
        pygame.draw.circle(s, (170, 110, 255), (24, 24), 12, 2)
        pygame.draw.circle(s, PURPLE, (24, 24), 5)
        for a in [i * math.pi / 4 for i in range(8)]:
            pygame.draw.line(s, (170, 110, 255),
                             (24 + math.cos(a) * 22, 24 + math.sin(a) * 22),
                             (24 + math.cos(a) * 24, 24 + math.sin(a) * 24), 2)
    elif kind == "cell":
        # энерго-ячейка: файл-ассет из концепта v1.2 (ромб с контуром и ядром)
        ap = os.path.join(data_dir(), "assets", "cell.png")
        if os.path.exists(ap):
            s.blit(pygame.transform.smoothscale(
                pygame.image.load(ap).convert_alpha(), (48, 48)), (0, 0))
        else:
            pygame.draw.polygon(s, CYAN, [(24, 6), (40, 24), (24, 42), (8, 24)])
            pygame.draw.polygon(s, (20, 60, 80), [(24, 12), (34, 24), (24, 36), (14, 24)])
            pygame.draw.circle(s, WHITE, (24, 24), 4)
    elif kind == "health":
        # аптечка: ассет концепта (рамка + крест), иначе рисуем сами
        a = _asset_sprite("health")
        if a:
            s.blit(a, (0, 0))
        else:
            pygame.draw.rect(s, (30, 60, 40), (8, 8, 32, 32), border_radius=6)
            pygame.draw.rect(s, GREEN, (20, 12, 8, 24))
            pygame.draw.rect(s, GREEN, (12, 20, 24, 8))
    elif kind == "ammo":
        # патроны: пуля из концепта (наконечник + гильза), иначе ящик
        a = _asset_sprite("ammo")
        if a:
            s.blit(a, (0, 0))
        else:
            pygame.draw.rect(s, (70, 60, 20), (10, 14, 28, 22), border_radius=4)
            pygame.draw.rect(s, YELLOW, (14, 18, 6, 14))
            pygame.draw.rect(s, YELLOW, (22, 18, 6, 14))
            pygame.draw.rect(s, YELLOW, (30, 18, 6, 14))
    elif kind == "portal":
        # открытый портал: кольца концепта
        a = _asset_sprite("portal")
        if a:
            s.blit(a, (0, 0))
        else:
            pygame.draw.circle(s, GREEN, (24, 24), 20, 4)
            pygame.draw.circle(s, (180, 255, 200), (24, 24), 12, 2)
            pygame.draw.circle(s, GREEN, (24, 24), 6)
    elif kind == "portal_locked":
        # запечатанный портал: концепт (красные кольца + крест), иначе сами
        a = _asset_sprite("portal_locked")
        if a:
            s.blit(a, (0, 0))
        else:
            pygame.draw.circle(s, RED, (24, 24), 20, 4)
            pygame.draw.circle(s, (255, 150, 140), (24, 24), 12, 2)
            pygame.draw.circle(s, (90, 20, 20), (24, 24), 6)
            pygame.draw.line(s, RED, (15, 15), (33, 33), 3)
            pygame.draw.line(s, RED, (33, 15), (15, 33), 3)
    elif kind == "bullet":
        pygame.draw.circle(s, RED, (24, 24), 10)
        pygame.draw.circle(s, (255, 200, 200), (24, 24), 5)
    elif kind == "shielder":
        pts = [(24 + math.cos(a) * 14, 24 + math.sin(a) * 14)
               for a in [i * math.pi / 3 for i in range(6)]]
        pygame.draw.polygon(s, (150, 40, 40), pts)
        pygame.draw.polygon(s, (255, 120, 90), pts, 2)
        pygame.draw.arc(s, CYAN, (26, 6, 36, 36), -0.9, 0.9, 4)
    elif kind == "phantom":
        pygame.draw.circle(s, (140, 190, 230), (24, 24), 12)
        pygame.draw.circle(s, (220, 240, 255), (24, 24), 12, 2)
        pygame.draw.circle(s, (10, 14, 30), (20, 22), 3)
        pygame.draw.circle(s, (10, 14, 30), (28, 22), 3)
    elif kind == "spitter":
        pygame.draw.circle(s, (90, 160, 60), (24, 26), 12)
        pygame.draw.polygon(s, (170, 255, 120),
                            [(24, 10), (30, 20), (18, 20)])
        pygame.draw.circle(s, (220, 255, 160), (24, 30), 4)
    elif kind == "boss_mirage":
        pts = [(24, 6), (42, 24), (24, 42), (6, 24)]
        pygame.draw.polygon(s, (110, 60, 190), pts)
        pygame.draw.polygon(s, (200, 140, 255), pts, 2)
        pygame.draw.circle(s, YELLOW, (24, 22), 4)
        pygame.draw.circle(s, WHITE, (24, 22), 2)
    elif kind == "mirage_clone":
        pts = [(24, 6), (42, 24), (24, 42), (6, 24)]
        pygame.draw.polygon(s, (60, 34, 100), pts)
        pygame.draw.polygon(s, (120, 80, 160), pts, 2)
    elif kind == "mine":
        pygame.draw.circle(s, (120, 30, 30), (24, 24), 10)
        pygame.draw.circle(s, RED, (24, 24), 10, 3)
        for a in range(8):
            ang = a * math.pi / 4
            pygame.draw.line(s, (255, 120, 90),
                             (24 + math.cos(ang) * 10, 24 + math.sin(ang) * 10),
                             (24 + math.cos(ang) * 15, 24 + math.sin(ang) * 15), 2)
    elif kind == "puddle":
        pygame.draw.ellipse(s, (60, 140, 40), (8, 18, 32, 14))
        pygame.draw.ellipse(s, (140, 220, 90), (12, 21, 24, 8), 2)
    elif kind == "acid":
        pygame.draw.circle(s, (140, 220, 90), (24, 24), 8)
    elif kind == "rail":
        pygame.draw.rect(s, CYAN, (20, 10, 8, 28), border_radius=3)
        pygame.draw.circle(s, WHITE, (24, 12), 4)
    elif kind == "terminal":
        pygame.draw.rect(s, (20, 40, 30), (14, 10, 20, 28), border_radius=3)
        pygame.draw.rect(s, GREEN, (17, 13, 14, 14))
        pygame.draw.rect(s, (60, 120, 80), (14, 10, 20, 28), 2, border_radius=3)
    elif kind == "decal":
        pygame.draw.ellipse(s, (40, 12, 24), (10, 20, 28, 10))
    elif kind == "elite_ring":
        # жёлтое кольцо элитного врага (v1.4)
        pygame.draw.circle(s, YELLOW, (24, 24), 20, 3)
        pygame.draw.circle(s, (255, 245, 200), (24, 24), 15, 1)
    _BASE[kind] = s
    return s


def shaded_sprite(kind, bucket):
    """Затемнённая копия спрайта (туман). bucket 0..5, кэшируется."""
    key = (kind, bucket)
    if key not in _SHADE_CACHE:
        s = base_sprite(kind).copy()
        ov = pygame.Surface(s.get_size(), pygame.SRCALPHA)
        ov.fill((5, 5, 15, min(230, bucket * 42)))
        s.blit(ov, (0, 0))
        _SHADE_CACHE[key] = s
    return _SHADE_CACHE[key]


def make_bg():
    """Поверхности пола и потолка с градиентом (создаются один раз)."""
    ceil = pygame.Surface((SW, SH // 2))
    floor = pygame.Surface((SW, SH // 2))
    for y in range(SH // 2):
        k = y / (SH / 2)          # 0 у горизонта
        ceil.set_at((0, y), (0, 0, 0))
        c = (int(10 + 20 * k), int(10 + 14 * k), int(24 + 30 * k))
        pygame.draw.line(ceil, c, (0, y), (SW, y))
        f = (int(8 + 30 * (1 - k)), int(14 + 40 * (1 - k)), int(20 + 46 * (1 - k)))
        pygame.draw.line(floor, f, (0, y), (SW, y))
    # «сетка» пола: горизонтальные линии, густеющие к горизонту
    for i in range(1, 26):
        y = int((SH / 2) * (i / 26) ** 1.9)
        if y < SH // 2:
            pygame.draw.line(floor, (30, 70, 90), (0, SH // 2 - 1 - y),
                             (SW, SH // 2 - 1 - y))
    return ceil, floor


def make_wall_textures():
    """Процедурные текстуры стен 64×64 (создаются один раз): неоновые панели.
    Четыре варианта: синий/циан, пурпур/фуксия, бирюза/цепи, янтарь/шевроны.
    Палитра зависит от зоны уровня — стены не выглядят однообразно.
    Стабильная текстура заменяет старый «шахматный» плоский цвет —
    стены перестают плыть/мерцать при движении."""
    texs = []
    variants = [
        ((22, 40, 66), (58, 168, 205), (12, 16, 30)),    # синий / циан
        ((44, 28, 70), (196, 96, 235), (18, 12, 32)),    # пурпур / фуксия
        ((16, 48, 44), (64, 220, 170), (8, 20, 24)),     # бирюза / цепи
        ((52, 40, 20), (255, 170, 60), (22, 14, 10)),    # янтарь / шевроны
    ]
    for vi, (base, neon, dark) in enumerate(variants):
        s = pygame.Surface((64, 64))
        s.fill(base)
        hi = tuple(min(255, c + 26) for c in base)
        lo = tuple(max(0, c - 16) for c in base)
        # панели 2×2 с тёмными швами между ними
        for px_, py_ in ((1, 1), (33, 1), (1, 33), (33, 33)):
            pygame.draw.rect(s, base, (px_, py_, 30, 30))
            pygame.draw.rect(s, hi, (px_, py_, 30, 2))               # верхняя фаска
            pygame.draw.rect(s, lo, (px_, py_ + 28, 30, 2))          # нижняя фаска
            pygame.draw.rect(s, dark, (px_ + 2, py_ + 2, 26, 26), 1) # контур панели
            # внутренний градиент — чтобы панель не выглядела плоской вблизи
            pygame.draw.rect(s, tuple(max(0, c - 6) for c in base),
                             (px_ + 2, py_ + 10, 26, 8))
            pygame.draw.rect(s, tuple(max(0, c - 12) for c in base),
                             (px_ + 2, py_ + 18, 26, 8))
            # потёртость-царапина
            pygame.draw.line(s, lo, (px_ + 6, py_ + 25), (px_ + 15, py_ + 7), 1)
        # заклёпки по углам панелей
        for rx in (6, 26, 38, 58):
            for ry in (6, 26, 38, 58):
                pygame.draw.rect(s, hi, (rx, ry, 2, 2))
        # горизонтальный неоновый шов посередине стены
        pygame.draw.rect(s, neon, (0, 31, 64, 2))
        pygame.draw.rect(s, tuple(int(c * 0.45) for c in neon), (0, 30, 64, 1))
        # светящаяся шапка сверху и тёмный низ — кромки «запечены» в текстуру,
        # динамическая подсветка рёбер (дававшая мерцание) больше не нужна
        pygame.draw.rect(s, tuple(min(255, int(c * 1.6)) for c in neon), (0, 0, 64, 1))
        pygame.draw.rect(s, dark, (0, 62, 64, 2))
        if vi == 2:
            # «цепь»: дорожки и светящиеся узлы поверх панелей
            pygame.draw.line(s, neon, (6, 46), (26, 46), 2)
            pygame.draw.line(s, neon, (26, 46), (26, 58), 2)
            pygame.draw.circle(s, neon, (6, 46), 3)
            pygame.draw.circle(s, (220, 255, 240), (26, 58), 2)
            pygame.draw.line(s, neon, (40, 10), (58, 10), 2)
            pygame.draw.line(s, neon, (40, 10), (40, 24), 2)
            pygame.draw.circle(s, (220, 255, 240), (58, 10), 2)
            pygame.draw.rect(s, tuple(int(c * 0.7) for c in neon), (44, 44, 12, 2))
        if vi == 3:
            # «опасность»: диагональные шевроны в нижней половине
            for k in range(-48, 80, 14):
                pygame.draw.line(s, tuple(int(c * 0.75) for c in neon),
                                 (k, 62), (k + 14, 48), 3)
            pygame.draw.rect(s, tuple(min(255, int(c * 1.3)) for c in neon),
                             (8, 8, 6, 6))
            pygame.draw.rect(s, tuple(min(255, int(c * 1.3)) for c in neon),
                             (50, 8, 6, 6))
        texs.append(s)
    return texs


def make_fog():
    """Туман дальности для пола и потолка: градиенты прозрачные у игрока,
    плотные у горизонта (предрассчитываются один раз)."""
    out = []
    for ceil in (False, True):
        s = pygame.Surface((SW, SH // 2), pygame.SRCALPHA)
        for y in range(SH // 2):
            # пол: горизонт в y=0 (верх поверхности), perto у y=SH/2
            # потолок: горизонт в y=SH/2-1 (низ поверхности), perto у y=0
            k = y / (SH / 2) if not ceil else 1.0 - y / (SH / 2)
            a = int(235 * (1.0 - k) ** 1.55)
            if a:
                pygame.draw.line(s, (8, 9, 18, a), (0, y), (SW, y))
        out.append(s)
    return out[0], out[1]   # floor_fog, ceil_fog


def draw_grid_floor(world, px, py, dx, dy, plane_x, plane_y):
    """Перспективные пол и потолок: сетка мировых координат проецируется
    на экран — линии стоят в мире и честно движутся вместе с игроком
    (в отличие от старого статичного экранного градиента)."""
    inv_det = 1.0 / (plane_x * dy - dx * plane_y)
    near = 0.12                       # отсечка «позади камеры»
    R = 15                            # радиус прорисовки в клетках
    xa, xb = int(px) - R, int(px) + R + 1
    ya, yb = int(py) - R, int(py) + R + 1

    def cam(wx, wy):
        """Мировая точка -> координаты камеры (transformX, transformY)."""
        rx, ry = wx - px, wy - py
        return (inv_det * (dy * rx - dx * ry),
                inv_det * (-plane_y * rx + plane_x * ry))

    def seg(w0, w1, down):
        """Проецирует отрезок мира на экран, отрезает часть позади камеры.
        down=True — пол (уходит вниз от горизонта), False — потолок."""
        (t0x, t0y), (t1x, t1y) = cam(*w0), cam(*w1)
        if t0y < near and t1y < near:
            return None
        if t0y < near or t1y < near:   # один конец за камерой — клип по параметру
            s = (near - t0y) / (t1y - t0y)
            wp = (w0[0] + (w1[0] - w0[0]) * s, w0[1] + (w1[1] - w0[1]) * s)
            if t0y < near:
                w0 = wp
            else:
                w1 = wp
            (t0x, t0y), (t1x, t1y) = cam(*w0), cam(*w1)
        off = SH / 2 if down else -SH / 2
        x0 = (SW / 2) * (1 + t0x / t0y)
        y0 = SH / 2 + off / t0y
        x1 = (SW / 2) * (1 + t1x / t1y)
        y1 = SH / 2 + off / t1y
        # ограничиваем гигантские координаты у самой камеры
        x0 = max(-4000.0, min(4000.0, x0))
        x1 = max(-4000.0, min(4000.0, x1))
        y0 = max(-4000.0, min(4000.0, y0))
        y1 = max(-4000.0, min(4000.0, y1))
        return x0, y0, x1, y1

    grid_col = (26, 62, 82)           # линии пола — тёмный циан
    ceil_col = (22, 30, 58)           # линии потолка — ещё тусклее
    for X in range(xa, xb):
        s = seg((X, ya), (X, yb), True)
        if s:
            pygame.draw.line(world, grid_col, (s[0], s[1]), (s[2], s[3]))
        s = seg((X, ya), (X, yb), False)
        if s:
            pygame.draw.line(world, ceil_col, (s[0], s[1]), (s[2], s[3]))
    for Y in range(ya, yb):
        s = seg((xa, Y), (xb, Y), True)
        if s:
            pygame.draw.line(world, grid_col, (s[0], s[1]), (s[2], s[3]))
        s = seg((xa, Y), (xb, Y), False)
        if s:
            pygame.draw.line(world, ceil_col, (s[0], s[1]), (s[2], s[3]))


# ---------- графика: оружие и прицел (рисуются кодом, пиксельный стиль) ----------
def draw_gun(surf, g, t):
    """плазменный бластер от первого лица: детализированный корпус со
    скошенными панелями, ствол с охлаждением, дульный тормоз, отдача при
    выстреле, покачивание при ходьбе, вспышка у дула, индикатор ячейки."""
    f = min(1.0, g["flash_t"] / 0.06)              # сила отдачи/вспышки
    ph = g["walk_t"]
    sw_x = math.sin(ph * 8.0) * 6 * g["sway"]
    sw_y = abs(math.cos(ph * 8.0)) * 5 * g["sway"]
    cx = W // 2 + int(sw_x)
    by = H + int(sw_y) + int(16 * f)               # низ оружия (уходит вниз при отдаче)

    dark = (16, 18, 30)
    metal = (34, 38, 56)
    metal2 = (50, 56, 80)
    edge = (88, 96, 126)
    pulse = 0.6 + 0.4 * math.sin(t * 5.0)
    neon = tuple(int(c * pulse) for c in (0, 170, 210))

    # ---- ствол: тело, блик слева, тень справа, вентиляционные прорези ----
    pygame.draw.rect(surf, metal, (cx - 16, by - 208, 32, 150))
    pygame.draw.rect(surf, edge, (cx - 16, by - 208, 3, 150))     # блик слева
    pygame.draw.rect(surf, dark, (cx + 11, by - 208, 5, 150))     # тень справа
    for i in range(4):
        vy = by - 198 + i * 24
        pygame.draw.rect(surf, dark, (cx - 11, vy, 9, 7))         # прорези охлаждения
        pygame.draw.rect(surf, dark, (cx + 2, vy, 9, 7))
        pygame.draw.rect(surf, metal2, (cx - 11, vy + 7, 9, 1))   # кромки прорезей
        pygame.draw.rect(surf, metal2, (cx + 2, vy + 7, 9, 1))
    # неоновый канал по центру ствола
    pygame.draw.rect(surf, neon, (cx - 3, by - 204, 6, 140))
    # ---- дульный тормоз: блок, прорези, неоновое кольцо ----
    pygame.draw.rect(surf, metal2, (cx - 27, by - 224, 54, 20))
    pygame.draw.rect(surf, edge, (cx - 27, by - 224, 54, 2))
    pygame.draw.rect(surf, dark, (cx - 27, by - 206, 54, 2))
    pygame.draw.rect(surf, dark, (cx - 19, by - 219, 8, 10))      # прорезь слева
    pygame.draw.rect(surf, dark, (cx + 11, by - 219, 8, 10))      # прорезь справа
    pygame.draw.rect(surf, neon, (cx - 23, by - 212, 46, 2))      # неоновое кольцо
    # ---- корпус: трапеция со скошенными боковыми панелями ----
    body = [(cx - 92, by), (cx - 78, by - 112), (cx + 78, by - 112), (cx + 92, by)]
    pygame.draw.polygon(surf, metal, body)
    pygame.draw.polygon(surf, dark,
                        [(cx - 78, by - 112), (cx + 78, by - 112),
                         (cx + 74, by - 104), (cx - 74, by - 104)])   # верхняя плита
    pygame.draw.polygon(surf, edge,
                        [(cx - 78, by - 112), (cx + 78, by - 112),
                         (cx + 78, by - 110), (cx - 78, by - 110)])   # блик кромки
    pygame.draw.polygon(surf, dark,                               # левая скошенная панель
                        [(cx - 92, by), (cx - 78, by - 112),
                         (cx - 66, by - 108), (cx - 76, by)])
    pygame.draw.polygon(surf, dark,                               # правая скошенная панель
                        [(cx + 92, by), (cx + 78, by - 112),
                         (cx + 66, by - 108), (cx + 76, by)])
    # швы панелей
    pygame.draw.line(surf, dark, (cx - 52, by - 104), (cx - 58, by - 12), 2)
    pygame.draw.line(surf, dark, (cx + 52, by - 104), (cx + 58, by - 12), 2)
    # горизонтальная неон-полоса по корпусу
    pygame.draw.rect(surf, neon, (cx - 60, by - 66, 120, 3))
    # вентиляционные щели в нижней части корпуса
    for i in range(3):
        pygame.draw.rect(surf, dark, (cx - 44 + i * 10, by - 44, 6, 18))
        pygame.draw.rect(surf, dark, (cx + 24 + i * 10, by - 44, 6, 18))
    # ---- индикатор ячейки питания: пульсирует, краснеет при пустом магазине ----
    ec = GREEN if g["ammo"] > 5 else RED
    cpulse = 0.55 + 0.45 * math.sin(t * 6.0)
    ec = tuple(int(c * cpulse) for c in ec)
    pygame.draw.rect(surf, (10, 12, 22), (cx - 20, by - 84, 40, 30))   # окно
    pygame.draw.rect(surf, ec, (cx - 16, by - 80, 32, 22))             # ячейка
    for i in range(1, 3):                                              # сегменты ячейки
        pygame.draw.rect(surf, (10, 12, 22), (cx - 16 + i * 11, by - 80, 2, 22))
    pygame.draw.rect(surf, metal2, (cx - 20, by - 84, 40, 30), 2)      # рамка окна
    # ---- перчатки: пурпурные вставки с манжетами и швами пальцев ----
    for sgn in (-1, 1):
        gx = cx + sgn * 82
        pygame.draw.rect(surf, (150, 36, 135), (gx - 13, by - 96, 26, 96))
        pygame.draw.rect(surf, (96, 22, 88), (gx - 13, by - 96, 26, 6))    # манжета
        for i in range(3):                                                  # швы пальцев
            pygame.draw.line(surf, (96, 22, 88),
                             (gx - 10, by - 78 + i * 20),
                             (gx + 10, by - 78 + i * 20), 2)
    # ---- вспышка выстрела у дула ----
    if f > 0.05:
        mx, my = cx, by - 224
        pygame.draw.circle(surf, (255, 150, 40), (mx, my), int(30 * f))
        pygame.draw.circle(surf, (255, 220, 120), (mx, my), int(19 * f))
        pygame.draw.circle(surf, WHITE, (mx, my), int(9 * f))
        pygame.draw.polygon(surf, (255, 235, 160),
                            [(mx - 7, my), (mx + 7, my), (mx, my - int(46 * f))])


def draw_cross(surf, g):
    """прицел: точки-риски расходятся после выстрела, краснеют без патронов."""
    cx, cy = W // 2, H // 2
    f = g["shoot_cool"] / max(0.01, g["cool"])
    gap = int(7 + 13 * f)
    col = RED if g["ammo"] <= 0 else GREEN
    pygame.draw.rect(surf, col, (cx - 1, cy - 1, 3, 3))            # точка в центре
    pygame.draw.rect(surf, col, (cx - 1, cy - gap - 9, 3, 9))      # вверх
    pygame.draw.rect(surf, col, (cx - 1, cy + gap, 3, 9))          # вниз
    pygame.draw.rect(surf, col, (cx - gap - 9, cy - 1, 9, 3))      # влево
    pygame.draw.rect(surf, col, (cx + gap, cy - 1, 9, 3))          # вправо


# ---------- помощники интерфейса: неоновый текст, панели, иконки ----------
_NEON_CACHE = {}


def neon_text(font, text, color, glow=None, pad=16):
    """Текст с мягким неоновым свечением (ореол + размытие), кэшируется."""
    if glow is None:
        glow = color
    key = (id(font), text, tuple(color), tuple(glow), pad)
    cached = _NEON_CACHE.get(key)
    if cached is not None:
        return cached
    txt = font.render(text, True, color)
    w, h = txt.get_size()
    halo = pygame.Surface((w + pad * 2, h + pad * 2), pygame.SRCALPHA)
    for dx, dy in ((-2, 0), (2, 0), (0, -2), (0, 2), (-2, -2), (2, 2),
                   (-2, 2), (2, -2), (-4, 0), (4, 0), (0, -4), (0, 4)):
        c2 = font.render(text, True, glow)
        c2.set_alpha(24)
        halo.blit(c2, (pad + dx, pad + dy))
    small = pygame.transform.scale(
        halo, (max(1, halo.get_width() // 4), max(1, halo.get_height() // 4)))
    blur = pygame.transform.smoothscale(small, halo.get_size())
    surf = pygame.Surface(halo.get_size(), pygame.SRCALPHA)
    surf.blit(blur, (0, 0))
    surf.blit(blur, (0, 0))          # второй проход — плотнее свечение
    surf.blit(txt, (pad, pad))
    _NEON_CACHE[key] = surf
    return surf


def draw_panel(ov, x, y, w, h, fill=(8, 10, 24, 190),
               border=(70, 200, 230), radius=10):
    """Полупрозрачная панель с неоновой рамкой на оверлее (SRCALPHA)."""
    r = pygame.Rect(x, y, w, h)
    pygame.draw.rect(ov, (*border, 55), r.inflate(8, 8), 3,
                     border_radius=radius + 4)
    pygame.draw.rect(ov, fill, r, border_radius=radius)
    pygame.draw.rect(ov, (*border, 235), r, 2, border_radius=radius)
    return r


def draw_coin(surf, cx, cy, r=8):
    """Монета кредитов (жёлтый диск с ободком)."""
    pygame.draw.circle(surf, YELLOW, (cx, cy), r)
    pygame.draw.circle(surf, (170, 130, 40), (cx, cy), r, 2)
    pygame.draw.circle(surf, (255, 245, 200), (cx, cy), max(1, r - 4), 1)


def draw_icon(surf, key, cx, cy):
    """Процедурная иконка прокачки (~30 px)."""
    if key == "max_hp":                                   # сердце
        pygame.draw.circle(surf, RED, (cx - 6, cy - 4), 7)
        pygame.draw.circle(surf, RED, (cx + 6, cy - 4), 7)
        pygame.draw.polygon(surf, RED, [(cx - 12, cy - 1), (cx + 12, cy - 1),
                                        (cx, cy + 13)])
        pygame.draw.circle(surf, (255, 190, 190), (cx - 7, cy - 6), 2)
    elif key == "damage":                                 # молния
        pygame.draw.polygon(surf, YELLOW,
                            [(cx + 3, cy - 14), (cx - 8, cy + 2), (cx - 1, cy + 2),
                             (cx - 3, cy + 14), (cx + 8, cy - 2), (cx + 1, cy - 2)])
    elif key == "firerate":                               # двойная шеврон
        for off in (-7, 3):
            pygame.draw.polygon(surf, CYAN,
                                [(cx + off - 3, cy - 8), (cx + off + 5, cy),
                                 (cx + off - 3, cy + 8), (cx + off, cy + 8),
                                 (cx + off + 8, cy), (cx + off, cy - 8)])
    elif key == "speed":                                  # стрела со шлейфом
        pygame.draw.polygon(surf, GREEN, [(cx + 13, cy), (cx + 1, cy - 9),
                                          (cx + 1, cy + 9)])
        pygame.draw.line(surf, GREEN, (cx - 13, cy - 4), (cx - 5, cy - 4), 2)
        pygame.draw.line(surf, GREEN, (cx - 13, cy + 4), (cx - 5, cy + 4), 2)
    elif key == "ammo":                                   # пуля (как в концепте v1.2)
        pygame.draw.rect(surf, ORANGE, (cx - 6, cy, 12, 14), border_radius=2)
        pygame.draw.polygon(surf, (255, 205, 130),
                            [(cx - 6, cy), (cx - 6, cy - 6), (cx, cy - 13),
                             (cx + 6, cy - 6), (cx + 6, cy)])
        pygame.draw.line(surf, (255, 225, 160), (cx - 6, cy + 4), (cx + 6, cy + 4), 2)
        pygame.draw.line(surf, (130, 90, 35), (cx - 6, cy + 10), (cx + 6, cy + 10), 2)


# иконки UI: белые RGBA PNG 96x96, base64 (из SVG пользователя)
ICONS_B64 = {
    'esc_key':
        'AAAKAAAAAAAAAAAAYABgACAo3////wDf////AN////8A3////wDf////AN////8A3////wDf////AN////8A3////wDf////AN////8A3////wDf////AN////8A3////wDf////AN////8A3////wDf////AN////8A3////wDf////AN////8A3////wDf////AN////8A3////wCD////AJf/////i////wAD////Lf///5b////Z/////I//////i////wAD////Lf///5b////Z/////If/////A/////7////b////mf///ymH////AIP///8Al/////+J////AAL///8I////lf////2S/////4n///8AAv///wj///+V/////Y3/////Av////z///+V////BoX///8Ag////wCX/////4j///8AAf///wj////ClP////+I////AAH///8I////wpH/////Af///77///8HhP///wCD////AJf/////iP///wAA////kpX/////iP///wAA////kpP/////AP///5aE////AIP///8Al/////+H////AAH///8x/////pX/////h////wAB////Mf////6T/////wH////8////L4P///8Ag////wCX/////4f///8AAP///5OW/////4f///8AAP///5OV/////wD///+Ug////wCD////AJf/////h////wAA////3Zb/////h////wAA////3ZX/////AP///9KD////AIP///8Al/////+H////AAD////9lv////+H////AAD////9lf////8A////8YP///8Ag////wCH/////5f///8Ah/////+X////AIf/////h////wCH/////4P///8Ag////wCH/////5f///8Ah/////+X////AIf/////h////wCH/////4P///8Ag////wCH/////5f///8Ah/////+X////AIf/////h////wCH/////4P///8Ag////wCH/////5f///8Ah/////+X////AIf/////h////wCH/////4P///8Ag////wCH/////5f///8Ah/////+X////AIf/////k////wCD////AIf/////l////wCH/////5f///8Ah/////+T////AIP///8Ah/////+X////AIf/////l////wCH/////5P///8Ag////wCH/////5f///8Ah/////+X////AIf/////k////wCD////AJf/////h////wAA/////Y7/////A/////7////b////mf///ymL////AIf/////k////wCD////AJf/////h////wAA////3ZH/////Av////z///+V////Bon///8Ah/////+T////AIP///8Al/////+H////AAD///+ek/////8B////vv///weI////AIf/////k////wCD////AJf/////h////wAB////Nv////6T/////wD///+WiP///wCH/////5P///8Ag////wCX/////4j///8AAP///6KT/////wH////8////L4f///8Ah/////+T////AIP///8Al/////+I////AAH///8K////x5P/////AP///5SH////AIf/////k////wCD////AJf/////if///wAC////Cv///57////9kf////8A////0of///8Ah/////+T////AIP///8Al/////+L////AAP///8v////l////9T////xjv////8A////8Yf///8Ah/////+T////AIP///8Ah/////+n////AIf/////h////wCH/////5P///8Ag////wCH/////6f///8Ah/////+H////AIf/////k////wCD////AIf/////p////wCH/////4f///8Ah/////+T////AIP///8Ah/////+n////AIf/////h////wCH/////5P///8Ag////wCH/////6f///8Ah/////+H////AIf/////h////wCH/////4P///8Ag////wCH/////6f///8Ah/////+H////AIf/////h////wCH/////4P///8Ag////wCH/////6f///8Ah/////+H////AIf/////h////wCH/////4P///8Ag////wCH/////6f///8Ah/////+H////AIf/////h////wCH/////4P///8Ag////wCX/////4f///8Alv////8A/////If///8AAP////2V/////wD////8g////wCD////AJf/////h////wCW/////wD////bh////wAA////3ZX/////AP///9uD////AIP///8Al/////+H////AJb/////AP///5KH////AAD///+elf////8A////koP///8Ag////wCX/////4f///8Alf////8B/////v///y+H////AAH///82/////pP/////Af////7///8vg////wCD////AJf/////h////wCV/////wD///+bif///wAA////opP/////AP///5uE////AIP///8Al/////+H////AJT/////Af///8D///8Jif///wAB////Cv///8eR/////wH////A////CYT///8Ag////wCX/////4f///8Akv////8C/////f///5j///8Hi////wAC////Cv///57////9jf////8C/////f///5j///8Hhf///wCD////AJf/////h////wCP/////wP////7////1////5X///8uj////wAD////L////5f////U////8Yf/////A/////v////X////lf///y6H////AN////8A3////wDf////AN////8A3////wDf////AN////8A3////wDf////AN////8A3////wDf////AN////8A3////wDf////AN////8A3////wDf////AN////8A3////wDf////AN////8A3////wDf////AN////8A3////wDf////AN////8A',
    'fs_on':
        'AAAKAAAAAAAAAAAAYABgACAo3////wDf////AN////8A3////wDf////AN////8A3////wDf////AN////8A3////wDf////AN////8A3////wDf////AN////8A3////wDf////AN////8A3////wDf////AJ////8Ah/////+P////AIf/////n////wCf////AIf/////j////wCH/////5////8An////wCH/////4////8Ah/////+f////AJ////8Ah/////+P////AIf/////n////wCf////AIf/////j////wCH/////5////8An////wCH/////4////8Ah/////+f////AJ////8Ah/////+P////AIf/////n////wCf////AIf/////j////wCH/////5////8An////wCH/////4////8Ah/////+f////AJ////8Ah/////+P////AIf/////n////wCf////AIf/////j////wCH/////5////8An////wCH/////4////8Ah/////+f////AJP///8Ak/////+P////AJP/////k////wCT////AJP/////j////wCT/////5P///8Ak////wCT/////4////8Ak/////+T////AJP///8Ak/////+P////AJP/////k////wCT////AJP/////j////wCT/////5P///8Ak////wCT/////4////8Ak/////+T////AJP///8Ak/////+P////AJP/////k////wCT////AJP/////j////wCT/////5P///8A3////wDf////AN////8A3////wDf////AN////8A3////wDf////AN////8A3////wDf////AN////8A3////wDf////AN////8A3////wCT////AJP/////j////wCT/////5P///8Ak////wCT/////4////8Ak/////+T////AJP///8Ak/////+P////AJP/////k////wCT////AJP/////j////wCT/////5P///8Ak////wCT/////4////8Ak/////+T////AJP///8Ak/////+P////AJP/////k////wCT////AJP/////j////wCT/////5P///8Ak////wCT/////4////8Ak/////+T////AJ////8Ah/////+P////AIf/////n////wCf////AIf/////j////wCH/////5////8An////wCH/////4////8Ah/////+f////AJ////8Ah/////+P////AIf/////n////wCf////AIf/////j////wCH/////5////8An////wCH/////4////8Ah/////+f////AJ////8Ah/////+P////AIf/////n////wCf////AIf/////j////wCH/////5////8An////wCH/////4////8Ah/////+f////AJ////8Ah/////+P////AIf/////n////wCf////AIf/////j////wCH/////5////8An////wCH/////4////8Ah/////+f////AN////8A3////wDf////AN////8A3////wDf////AN////8A3////wDf////AN////8A3////wDf////AN////8A3////wDf////AN////8A3////wDf////AN////8A3////wA=',
    'fs_off':
        'AAAKAAAAAAAAAAAAYABgACAo3////wDf////AN////8A3////wDf////AN////8A3////wDf////AN////8A3////wDf////AN////8A3////wDf////AN////8A3////wDf////AN////8A3////wDf////AJP///8Ak/////+P////AJP/////k////wCT////AJP/////j////wCT/////5P///8Ak////wCT/////4////8Ak/////+T////AJP///8Ak/////+P////AJP/////k////wCT////AJP/////j////wCT/////5P///8Ak////wCT/////4////8Ak/////+T////AJP///8Ak/////+P////AJP/////k////wCT////AJP/////j////wCT/////5P///8Ak////wCH/////6f///8Ah/////+T////AJP///8Ah/////+n////AIf/////k////wCT////AIf/////p////wCH/////5P///8Ak////wCH/////6f///8Ah/////+T////AJP///8Ah/////+n////AIf/////k////wCT////AIf/////p////wCH/////5P///8Ak////wCH/////6f///8Ah/////+T////AJP///8Ah/////+n////AIf/////k////wCT////AIf/////p////wCH/////5P///8Ak////wCH/////6f///8Ah/////+T////AJP///8Ah/////+n////AIf/////k////wCT////AIf/////p////wCH/////5P///8A3////wDf////AN////8A3////wDf////AN////8A3////wDf////AN////8A3////wDf////AN////8A3////wDf////AN////8A3////wCT////AIf/////p////wCH/////5P///8Ak////wCH/////6f///8Ah/////+T////AJP///8Ah/////+n////AIf/////k////wCT////AIf/////p////wCH/////5P///8Ak////wCH/////6f///8Ah/////+T////AJP///8Ah/////+n////AIf/////k////wCT////AIf/////p////wCH/////5P///8Ak////wCH/////6f///8Ah/////+T////AJP///8Ah/////+n////AIf/////k////wCT////AIf/////p////wCH/////5P///8Ak////wCH/////6f///8Ah/////+T////AJP///8Ah/////+n////AIf/////k////wCT////AJP/////j////wCT/////5P///8Ak////wCT/////4////8Ak/////+T////AJP///8Ak/////+P////AJP/////k////wCT////AJP/////j////wCT/////5P///8Ak////wCT/////4////8Ak/////+T////AJP///8Ak/////+P////AJP/////k////wCT////AJP/////j////wCT/////5P///8Ak////wCT/////4////8Ak/////+T////AN////8A3////wDf////AN////8A3////wDf////AN////8A3////wDf////AN////8A3////wDf////AN////8A3////wDf////AN////8A3////wDf////AN////8A3////wA=',
    'btn_exit':
        'AAAKAAAAAAAAAAAAYABgACAo3////wDf////AN////8A3////wDf////AN////8A3////wDf////AKb///8ABv///xT///9H////d////5r////A////1v////CD/////wb////o////0v///7j///+e////df///03///8Upv///wCi////AAP///8L////Uv///5v////bkP////8E/////f///9X///+U////Uv///wui////AJ////8AA////wH///9G////p/////OX/////wL////y////pv///0Og////AJ3///8AAv///wv///9u////253/////Av///9n///9s////CJ3///8Am////wAC////C////3b////qof////8C////6f///3T///8Im////wCa////AAH///9Y////5qX/////Af///+H///9Ymv///wCY////AAH///8e////van/////Af///7f///8emP///wCX////AAH///9b////8av/////Af////H///9el////wCV////AAH///8I////mo//////Bf///93///+k////c////1D///8y////FIL///8ABv///wP///8d////O////1v///97////sv///++P/////wH///+c////B5X///8AlP///wAB////Ff///8mM/////wP////8////v////2b///8djv///wAD////Av///y////9z////0o3/////Af///8T///8RlP///wCT////AAH///8e////3Iv/////Av///+r///99////GZX///8AAv///zL///+Z////84v/////Af///9j///8gk////wCS////AAH///8n////5Yr/////Av///+b///9s////Cpn///8AAv///xX///+G////84r/////Af///+f///8okv///wCR////AAH///8n////5on/////Av////n///+D////Cp3///8AAv///xn///+n/////on/////Af///+f///8jkf///wCQ////AAH///8Z////44n/////Af///8f///8sof///wAB////Qv///+GJ/////wH////b////FJD///8Aj////wAB////CP///8iI/////wL////+////jf///wSj////AAH///8P////q4n/////Af///8D///8Fj////wCP////AAD///+diP////8B////+f///1qn////AAD///+Fif////8A////mo////8Ajv///wAA////YYj/////Af////L///9BxP///wCN////AAH///8f////8of/////Af////D///84xf///wCN////AAD///+8h/////8B////9f///zzG////AIz///8AAP///1SH/////wH////+////Vsf///8Ai////wAB////Cf///+GH/////wD///+LyP///wCL////AAD///96h/////8B////xv///wTI////AIr///8AAf///wj////rhv////8B////9////yXJ////AIr///8AAP///2uH/////wD///+Byv///wCJ////AAH///8D////3ob/////Af///+T///8Isv///wAA////fZb///8Aif///wAA////Sof/////AP///2Sz////AAH/////////fZX///8Aif///wAA////pob/////Af///+T///8Fs////wCB/////wD///99lP///wCI////AAH///8M////94b/////AP///3S0////AIL/////AP///32T////AIj///8AAP///1GG/////wH////3////E7T///8Ag/////8A////fZL///8AiP///wAA////nYb/////AP///6+1////AIT/////AP///32R////AIj///8AAP///9yG/////wD///9atf///wCF/////wD///99kP///wCH////AAH///8U/////oX/////Af////3///8Ttf///wCG/////wD///99j////wCH////AAD///9Ghv////8A////zLb///8Ah/////8A////fY7///8Ah////wAA////cYb/////AP///5e2////AIj/////AP///32N////AIf///8AAP///56G/////wD///9ftv///wCJ/////wD///99jP///wCH////AAD////Chv////8A////Pbb///8Aiv////8A////fYv///8Ah////wAA////2Ib/////AP///xWW////AKv/////AP///32K////AIf///8AAP///+2G/////5f///8ArP////8A////fYn///8Ah////wCG/////wD////xl////wCt/////wD///99iP///wCH////AIb/////AP///+SX////AK7/////AP///32H////AIf///8Ahv////8A////4pf///8Arv////8A////j4f///8Ah////wAA////+IX/////AP////CX////AK3/////AP///4+I////AIf///8AAP///++F/////wH////+////BZb///8ArP////8A////j4n///8Ah////wAA////24b/////AP///x+W////AKv/////AP///4+K////AIf///8AAP///8OG/////wD///86tv///wCK/////wD///+Pi////wCH////AAD///+ghv////8A////Y7b///8Aif////8A////j4z///8Ah////wAA////eYb/////AP///5C2////AIj/////AP///4+N////AIf///8AAP///0yG/////wD////Ntv///wCH/////wD///+Pjv///wCH////AAD///8Vhv////8B/////v///xK1////AIb/////AP///4+P////AIj///8AAP///96G/////wD///9Vtf///wCF/////wD///+PkP///wCI////AAD///+Zhv////8A////r7X///8AhP////8A////j5H///8AiP///wAA////Tob/////Af////r///8StP///wCD/////wD///+Pkv///wCI////AAH///8J////9Yb/////AP///2+0////AIL/////AP///4+T////AIn///8AAP///6iG/////wH////b////ArP///8Agf////8A////j5T///8Aif///wAA////S4f/////AP///2Sz////AAH/////////j5X///8Aif///wAB////Af///96G/////wH////f////BrL///8AAP///4+W////AIr///8AAP///2+H/////wD///+Byv///wCK////AAH///8L////7Yb/////Af////j///8oyf///wCL////AAD///92h/////8B////yP///wPI////AIv///8AAf///wf////jh/////8A////h8j///8AjP///wAA////YYf/////Af////7///9Xx////wCN////AAD///+5h/////8B////9f///0HG////AI3///8AAf///xv////zh/////8B////9P///zjF////AI7///8AAP///2KI/////wH////x////PsT///8Aj////wAA////o4j/////Af////n///9cp////wAB////g/////6I/////wD///+cj////wCP////AAH///8G////yIj/////Av////7///+M////BKP///8AAf///xD///+wif////8B////wv///wWP////AJD///8AAf///xf////jif////8B////yv///ymh////AAH///9I////34n/////Af///9v///8UkP///wCR////AAH///8p////6In/////Av////j///+M////CZ3///8AAf///xj///+liv////8B////5f///yOR////AJL///8AAf///yn////oiv////8C////4////27///8Imf///wAC////Fv///4X////1iv////8B////5P///yaS////AJP///8AAf///yH////Zi/////8C////5P///4L///8elf///wAC////LP///5b////1i/////8B////2////x2T////AJT///8AAf///xL////FjP////8D/////f///7v///9i////Io////8AAv///yr///98////0Y3/////Af///8j///8UlP///wCV////AAH///8I////n4//////Bf///+X///+k////cv///1P///81////F4P///8QBf///xn///86////WP///37///+u////6Y//////Af///5f///8Hlf///wCX////AAH///9g////8qv/////Af////D///9Wl////wCY////AAH///8g////uqn/////Af///7n///8cmP///wCa////AAH///9d////5qX/////Af///+T///9Qmv///wCb////AAL///8J////ev///+qh/////wL////p////c////wub////AJ3///8AAv///wj///9v////2p3/////Av///9r///9r////C53///8AoP///wAC////Rf///6n////zl/////8C////8////6P///9FoP///wCi////AAT///8M////Vf///5f////Z/////pD/////A////9f///+a////Tv///wqi////AKb///8ABv///xf///9P////d////5////+6////0////+mD////7gb////r////1f///77///+Y////df///0T///8Spv///wDf////AN////8A3////wDf////AN////8A3////wDf////AN////8A',
    'snd_off':
        'AAAKAAAAAAAAAAAAYABgACAo3////wDf////AN////8A3////wDf////AN////8A3////wDf////AKb///8ABv///xD///9C////df///6L///+9////1f///+2D/////wb////r////1P///7v///+g////cv///0D///8Ppv///wCi////AAP///8J////Sv///5f////ckP////8E/////v///9r///+X////R////wei////AJ////8AA////wH///9K////pf////WX/////wP////1////o////0j///8Bn////wCd////AAL///8L////cf///9+d/////wL////e////b////wud////AJv///8AAv///wj///90////76H/////Av///+v///9w////BZv///8Amv///wAB////Wf///+Gl/////wH////g////V5r///8AmP///wAB////Iv///76p/////wH///+4////IJj///8Al////wAB////Yf////Sr/////wH////y////XZf///8Alf///wAB////B////56P/////wb////m////p////3f///9M////Lf///xP///8Egf///wAG////Bf///xT///8v////Tf///3n///+q////6I//////Af///5r///8Glf///wCU////AAH///8X////yYz/////A/////3////C////aP///yeP////AAP///8p////bf///8b////9jP////8B////yP///xaU////AJP///8AAf///x/////ei/////8C////7P///4v///8dlf///wAC////If///47////ui/////8B////3f///x6T////AJL///8AAf///yj////niv////8C////7////3r///8Lmf///wAC////C////4D////ziv////8B////5v///yeS////AJH///8AAf///yj////nif////8C////+////4z///8Tnf///wAC////FP///5X////7if////8B////5v///yOR////AJD///8AAf///xj////jif////8B////0////zeh////AAH///85////14n/////Af///9v///8UkP///wCP////AAH///8H////yIn/////Af///57///8Jo////wAB////Cv///6CJ/////wH////B////BY////8Aj////wAA////pIj/////Af////z///9rp////wAB////bv////yI/////wD///+bj////wCO////AAD///9kiP////8B////9f///0ep////AAH///9M////+Yj/////AP///2OO////AI3///8AAf///x7////1h/////8B////9f///0ar////AAH///9H////+Yf/////Af////P///8cjf///wCN////AAD///+4h/////8B/////P///0yt////AAH///9Q/////If/////AP///7SN////AIz///8AAP///1iI/////wD///9qr////wAA////d4j/////AP///1GM////AIv///8AAf///wf////gh/////8A////oLH///8AAP///6WH/////wH////a////Bov///8Ai////wAA////dIf/////Af///9j///8Gsf///wAB////Cf///9mH/////wD///9xi////wCK////AAH///8P////74b/////Af////z///82s////wAB////OP////yG/////wH////s////C4r///8Aiv///wAA////dIf/////AP///5C1////AAD///+Sh/////8A////cor///8Aif///wAB////Af///9yG/////wH////u////ErX///8AAf///xT////vhv////8A////14r///8Aif///wAA////RYf/////AP///3q3////AAD///+Ah/////8A////Qon///8Aif///wAA////oob/////Af///+7///8Nt////wAB////Df////CG/////wD///+fif///wCI////AAH///8J////8ob/////AP///4u5////AAD///+Shv////8B////8f///weI////AIj///8AAP///1CG/////wH////9////Irn///8AAf///yb////+hv////8A////Toj///8AiP///wAA////lYb/////AP///8C7////AAD////Chv////8A////lIj///8AiP///wAA////14b/////AP///2y7////AAD///9vhv////8A////1oj///8Ah////wAA////F4f/////AP///ya7////AAD///8phv////8B/////v///xaH////AIf///8AAP///0qG/////wD////hvf///wAA////5Yb/////AP///0eH////AIf///8AAP///3WG/////wD///+jvf///wAA////p4b/////AP///3OH////AIf///8AAP///56G/////wD///93vf///wAA////eob/////AP///5yH////AIf///8AAP///76G/////wD///9Svf///wAA////U4b/////AP///7yH////AIf///8AAP///9qG/////wD///8svf///wAA////NIb/////AP///9mH////AIf///8AAP///++G/////wD///8Zvf///wAA////Hob/////AP///+yH////AIf///8Ah/////8A////A73///8AAP///w6G/////wD////wh////wCH////AIf/////vv///wAA////Bob/////AP////qH////AIf///8Ah/////++////AAD///8Ghv////8A////+of///8Ah////wCH/////wD///8Dvf///wAA////Dob/////AP////CH////AIf///8AAP///++G/////wD///8Zvf///wAA////Hob/////AP///+yH////AIf///8AAP///9qG/////wD///8svf///wAA////NIb/////AP///9mH////AIf///8AAP///76G/////wD///9Svf///wAA////U4b/////AP///7yH////AIf///8AAP///56G/////wD///93vf///wAA////eob/////AP///5yH////AIf///8AAP///3WG/////wD///+jvf///wAA////p4b/////AP///3OH////AIf///8AAP///0qG/////wD////hvf///wAA////5Yb/////AP///0eH////AIf///8AAP///xeH/////wD///8mu////wAA////KYb/////Af////7///8Wh////wCI////AAD////Xhv////8A////bLv///8AAP///2+G/////wD////WiP///wCI////AAD///+Vhv////8A////wLv///8AAP///8KG/////wD///+UiP///wCI////AAD///9Qhv////8B/////f///yK5////AAH///8m/////ob/////AP///06I////AIj///8AAf///wn////yhv////8A////i7n///8AAP///5KG/////wH////x////B4j///8Aif///wAA////oob/////Af///+7///8Nt////wAB////Df////CG/////wD///+fif///wCJ////AAD///9Fh/////8A////erf///8AAP///4CH/////wD///9Cif///wCJ////AAH///8B////3Ib/////Af///+7///8Ptf///wAB////E////++G/////wD////Xiv///wCK////AAD///90h/////8A////jbX///8AAP///5CH/////wD///9yiv///wCK////AAH///8P////74b/////Af////z///82s////wAB////OP////yG/////wH////s////C4r///8Ai////wAA////dIf/////Af///9j///8Gsf///wAB////Cf///9mH/////wD///9xi////wCL////AAH///8H////3of/////AP///6Cx////AAD///+lh/////8B////3v///waL////AIz///8AAP///1SI/////wD///9qr////wAA////d4j/////AP///1OM////AI3///8AAP///7iH/////wH////8////TK3///8AAf///1D////8h/////8A////tI3///8Ajf///wAB////Hv////WH/////wH////1////Rqv///8AAf///0f////5h/////8B////8////xyN////AI7///8AAP///2SI/////wH////1////R6n///8AAf///0z////5iP////8A////Y47///8Aj////wAA////pIj/////Af////z///9rp////wAB////bv////yI/////wD///+bj////wCP////AAH///8H////yIn/////Af///57///8Jo////wAB////Cv///6CJ/////wH////B////BY////8AkP///wAB////GP///+OJ/////wH////T////N6H///8AAf///zn////Xif////8B////2////xSQ////AJH///8AAf///yj////nif////8C////+////4z///8Tnf///wAC////GP///5X////7if////8B////5v///yOR////AJL///8AAf///yj////niv////8C////7////3r///8Lmf///wAC////C////4D////ziv////8B////5v///yeS////AJP///8AAf///x/////ei/////8C////7P///4v///8dlf///wAC////If///47////ui/////8B////3f///x6T////AJT///8AAf///xf////JjP////8D/////f///8L///9o////J4////8AA////yn///9t////xv////2M/////wH////I////FpT///8Alf///wAB////B////56P/////w/////m////p////3f///9M////Lf///x3///8Q////Bv///wf///8Q////Hv///y////9N////ef///6r////oj/////8B////mv///waV////AJf///8AAf///2H////0q/////8B////8v///12X////AJj///8AAf///yL///++qf////8B////uP///yCY////AJr///8AAf///17////hpf////8B////2////1ea////AJv///8AAv///wj///90////76H/////Av///+v///9w////BZv///8Anf///wAC////C////3H////fnf////8C////3v///2////8Lnf///wCf////AAP///8B////Sv///6X////1l/////8D////9f///6P///9I////AZ////8Aov///wAD////Cf///0r///+Z////3ZD/////BP////7////a////lP///0f///8Hov///wCm////ABH///8Q////Qv///3X///+i////vf///9X////r////7v////r////5////7v///+r////U////u////6D///9y////QP///w+m////AN////8A3////wDf////AN////8A3////wDf////AN////8A3////wA=',
    'btn_play':
        'AAAKAAAAAAAAAAAAYABgACAo3////wDf////AN////8A3////wDf////AN////8A3////wDf////AKb///8ABv///xD///9C////df///6L///+9////1f///+2D/////wb////r////1P///7v///+g////cv///0D///8Ppv///wCi////AAP///8J////Sv///5f////ckP////8E/////v///9r///+X////R////wei////AJ////8AA////wH///9K////pf////WX/////wP////1////o////0j///8Bn////wCd////AAL///8L////cf///9+d/////wL////e////b////wud////AJv///8AAv///wj///90////76H/////Av///+v///9w////BZv///8Amv///wAB////Wf///+Gl/////wH////g////V5r///8AmP///wAB////Iv///76p/////wH///+4////IJj///8Al////wAB////Yf////Sr/////wH////y////XZf///8Alf///wAB////B////56P/////wb////n////p////3b///9M////Lf///xn///8Fgf///wAG////Bv///xr///8u////Tv///3j///+o////6I//////Af///5r///8Glf///wCU////AAH///8X////yY3/////Av///8f///9w////Ko////8AAv///yv///9x////zI3/////Af///8j///8WlP///wCT////AAH///8f////3ov/////Av////D///+H////JZX///8AAv///yf///+K////8Yv/////Af///93///8ek////wCS////AAH///8o////54r/////Av///+////94////DZn///8AAv///w7///98////8or/////Af///+b///8nkv///wCR////AAH///8o////54n/////Av////3///+Y////Ep3///8AAv///xP///+Z/////Yn/////Af///+b///8jkf///wCQ////AAH///8Y////44n/////Af///9z///8/of///wAB////Qf///92J/////wH////b////FJD///8Aj////wAB////B////8iJ/////wH///+k////C6P///8AAf///wv///+mif////8B////wf///wWP////AI////8AAP///6SI/////wH////+////dKf///8AAf///3f////+iP////8A////m4////8Ajv///wAA////ZIj/////Af////b///9Pqf///wAB////Uf////eI/////wD///9jjv///wCN////AAH///8e////9Yf/////Af////n///9Gq////wAB////Tf////yH/////wH////z////HI3///8Ajf///wAA////uIf/////Af////z///9Urf///wAB////Wv////6H/////wD///+0jf///wCM////AAD///9YiP////8A////ba////8AAP///3eI/////wD///9RjP///wCL////AAH///8H////4If/////AP///6ix////AAD///+rh/////8B////2v///waL////AIv///8AAP///3SH/////wH////c////DrH///8AAf///w7////dh/////8A////cYv///8Aiv///wAB////D////++G/////wH////8////OJH///8AAf///57///8Jn////wAB////O/////yG/////wH////s////C4r///8Aiv///wAA////dIf/////AP///5aS////AAL/////////0////yef////AAD///+Yh/////8A////cor///8Aif///wAB////Af///9yG/////wH////u////FJL///8Agf////8B////8////1qe////AAH///8V////74b/////AP///9eK////AIn///8AAP///0WH/////wD///92k////wCD/////wH///+e////CZ3///8AAP///3iH/////wD///9Cif///wCJ////AAD///+ihv////8B////7////wyT////AIT/////Af///9P///8nnP///wAB////D/////KG/////wD///+fif///wCI////AAH///8J////8ob/////AP///4qU////AIX/////Af////P///9anP///wAA////i4b/////Af////H///8HiP///wCI////AAD///9Qh/////8A////I5T///8Ah/////8B////nv///wma////AAD///8kh/////8A////Toj///8AiP///wAA////lYb/////AP///8eV////AIj/////Af///9P///8nmv///wAA////yYb/////AP///5SI////AIj///8AAP///9eG/////wD///9vlf///wCJ/////wH////z////Wpn///8AAP///3CG/////wD////WiP///wCH////AAD///8Xh/////8A////JJX///8Ai/////8B////nv///wmX////AAD///8nhv////8B/////v///xaH////AIf///8AAP///0qG/////wD////glv///wCM/////wH////T////J5f///8AAP///+GG/////wD///9Hh////wCH////AAD///91hv////8A////rJb///8Ajf////8B////8////1qW////AAD///+vhv////8A////c4f///8Ah////wAA////nob/////AP///3mW////AI//////Af///57///8JlP///wAA////fIb/////AP///5yH////AIf///8AAP///76G/////wD///9Slv///wCQ/////wH////T////J5P///8AAP///1SG/////wD///+8h////wCH////AAD////ahv////8A////LZb///8Akf////8B////8////1qS////AAD///8uhv////8A////2Yf///8Ah////wAA////74b/////AP///xaW////AJP/////Af///57///8JkP///wAA////F4b/////AP///+yH////AIf///8Ah/////8A////BJb///8AlP////8B////0////yeP////AAD///8Ohv////8A////8If///8Ah////wCH/////5f///8Alf////8B////8////1qO////AAD///8Chv////8A////+of///8Ah////wCH/////5f///8Alf////8B////+P///2uO////AAD///8Chv////8A////+of///8Ah////wCH/////wD///8Elv///wCU/////wH////e////M4////8AAP///w6G/////wD////wh////wCH////AAD////vhv////8A////Fpb///8Ak/////8B////r////w+Q////AAD///8Xhv////8A////7If///8Ah////wAA////2ob/////AP///y2W////AJH/////Af////j///9rkv///wAA////Lob/////AP///9mH////AIf///8AAP///76G/////wD///9Slv///wCQ/////wH////e////M5P///8AAP///1SG/////wD///+8h////wCH////AAD///+ehv////8A////eZb///8Aj/////8B////r////w+U////AAD///98hv////8A////nIf///8Ah////wAA////dYb/////AP///6yW////AI3/////Af////j///9rlv///wAA////r4b/////AP///3OH////AIf///8AAP///0qG/////wD////glv///wCM/////wH////e////M5f///8AAP///+GG/////wD///9Hh////wCH////AAD///8Xh/////8A////JJX///8Ai/////8B////r////w+X////AAD///8nhv////8B/////v///xaH////AIj///8AAP///9eG/////wD///9vlf///wCJ/////wH////4////a5n///8AAP///3CG/////wD////WiP///wCI////AAD///+Vhv////8A////x5X///8AiP////8B////3v///zOa////AAD////Jhv////8A////lIj///8AiP///wAA////UIf/////AP///yOU////AIf/////Af///6////8Pmv///wAA////JIf/////AP///06I////AIj///8AAf///wn////yhv////8A////ipT///8Ahf////8B////+P///2uc////AAD///+Lhv////8B////8f///weI////AIn///8AAP///6KG/////wH////v////DJP///8AhP////8B////3v///zOc////AAH///8P////8ob/////AP///5+J////AIn///8AAP///0WH/////wD///92k////wCD/////wH///+v////D53///8AAP///3iH/////wD///9Cif///wCJ////AAH///8B////3Ib/////Af///+7///8Ukv///wCB/////wH////4////a57///8AAf///xX////vhv////8A////14r///8Aiv///wAA////dIf/////AP///5aS////AAL/////////3v///zOf////AAD///+Yh/////8A////cor///8Aiv///wAB////D////++G/////wH////8////OJH///8AAf///6////8Pn////wAB////O/////yG/////wH////s////C4r///8Ai////wAA////dIf/////Af///9z///8Osf///wAB////Dv///92H/////wD///9xi////wCL////AAH///8H////3of/////AP///6ix////AAD///+rh/////8B////3v///waL////AIz///8AAP///1SI/////wD///9tr////wAA////d4j/////AP///1OM////AI3///8AAP///7iH/////wH////8////VK3///8AAf///1r////+h/////8A////tI3///8Ajf///wAB////Hv////WH/////wH////5////Rqv///8AAf///03////8h/////8B////8////xyN////AI7///8AAP///2SI/////wH////2////T6n///8AAf///1H////3iP////8A////Y47///8Aj////wAA////pIj/////Af////7///90p////wAB////d/////6I/////wD///+bj////wCP////AAH///8H////yIn/////Af///6T///8Lo////wAB////C////6aJ/////wH////B////BY////8AkP///wAB////GP///+OJ/////wH////c////P6H///8AAf///0H////dif////8B////2////xSQ////AJH///8AAf///yj////nif////8C/////f///5j///8Snf///wAC////E////5n////9if////8B////5v///yOR////AJL///8AAf///yj////niv////8C////7////3j///8Nmf///wAC////Dv///3z////yiv////8B////5v///yeS////AJP///8AAf///x/////ei/////8C////8P///4f///8llf///wAC////J////4r////xi/////8B////3f///x6T////AJT///8AAf///xf////Jjf////8C////x////3D///8qj////wAC////K////3H////Mjf////8B////yP///xaU////AJX///8AAf///wf///+ej/////8P////5////6f///92////TP///y3///8Z////EP///wH///8C////EP///xr///8u////Tv///3j///+o////6I//////Af///5r///8Glf///wCX////AAH///9h////9Kv/////Af////L///9dl////wCY////AAH///8i////vqn/////Af///7j///8gmP///wCa////AAH///9e////4aX/////Af///9v///9Xmv///wCb////AAL///8I////dP///++h/////wL////r////cP///wWb////AJ3///8AAv///wv///9x////353/////Av///97///9v////C53///8An////wAD////Af///0r///+l////9Zf/////A/////X///+j////SP///wGf////AKL///8AA////wn///9K////mf///92Q/////wT////+////2v///5T///9H////B6L///8Apv///wAR////EP///0L///91////ov///73////V////6////+7////6////+f///+7////q////1P///7v///+g////cv///0D///8Ppv///wDf////AN////8A3////wDf////AN////8A3////wDf////AN////8A',
    'btn_upgrade':
        'AAAKAAAAAAAAAAAAYABgACAo3////wDf////AN////8A3////wDf////AN////8A3////wDf////AKb///8ABv///xb///9L////d////6X////F////2P///++D/////wb////u////1v///8T///+j////dP///0j///8Upv///wCi////AAP///8H////T////5/////bkf////8D////1////5v///9M////BaL///8An////wAD////Af///0L///+j////9Jf/////Av////L///+g////P6D///8Anf///wAC////Cf///2j////anf////8C////2P///2X///8Hnf///wCb////AAL///8I////cf///+mh/////wL////o////cP///wWb////AJr///8AAf///0r////gpf////8B////2////0aa////AJj///8AAf///xr///+zqf////8B////rf///xmY////AJf///8AAf///03////qq/////8B////6v///0qX////AJX///8AAf///wP///+Sj/////8G////5////6f///92////TP///y3///8Z////BYH///8ABv///wb///8a////Lv///07///94////qP///+iP/////wH///+Q////ApX///8AlP///wAB////Ev///7uN/////wL////H////cP///yqP////AAL///8r////cf///8yN/////wH///+6////EZT///8Ak////wAB////GP///9SL/////wL////w////h////yWV////AAL///8n////iv////GL/////wH////S////F5P///8Akv///wAB////H////9yK/////wL////v////eP///w2Z////AAL///8O////fP////KK/////wH////a////HpL///8Akf///wAB////G////92J/////wL////9////mP///xKd////AAL///8T////mf////2J/////wH////b////FJH///8AkP///wAB////Ef///9KJ/////wH////c////P6H///8AAf///0H////dif////8B////z////w6Q////AI////8AAf///wX////Gif////8B////pP///wuj////AAH///8L////pon/////Af///73///8Ej////wCP////AAD///+NiP////8B/////v///3Sn////AAH///93/////oj/////AP///4yP////AI7///8AAP///1OI/////wH////2////T5P///8AAf///1H///9fk////wAB////Uf////eI/////wD///9Qjv///wCN////AAH///8X////7Yf/////Af////n///9Gk////wAD////IP////D////1////KZP///8AAf///03////8h/////8B////6////xWN////AI3///8AAP///66H/////wH////8////VJP///8AAf///wX////Mgf////8B////1v///wmT////AAH///9a/////of/////AP///6uN////AIz///8AAP///1OI/////wD///9tlP///wAA////koP/////AP///6GU////AAD///93iP////8A////Toz///8Ai////wAB////Bv///96H/////wD///+olP///wAA////UYX/////AP///1+U////AAD///+rh/////8B////3f///wWL////AIv///8AAP///2+H/////wH////c////DpP///8AAf///yD////whf////8B////9f///ymT////AAH///8O////3Yf/////AP///26L////AIr///8AAf///wj////mhv////8B/////P///ziT////AAH///8F////zIf/////Af///9b///8Jk////wAB////O/////yG/////wH////m////B4r///8Aiv///wAA////aIf/////AP///5aU////AAD///+Sif////8A////oZT///8AAP///5iH/////wD///9kiv///wCJ////AAH///8B////24b/////Af///+7///8Uk////wAA////UYv/////AP///1+T////AAH///8V////74b/////AP///9WK////AIn///8AAP///0GH/////wD///92k////wAB////IP////CL/////wH////1////KZP///8AAP///3iH/////wD///8/if///wCJ////AAD///+jhv////8B////7////wyS////AAH///8F////zI3/////Af///9b///8Jkv///wAB////D/////KG/////wD///+hif///wCI////AAH///8G////9Ib/////AP///4qT////AAD///+Sj/////8A////oZP///8AAP///4uG/////wH////z////BYj///8AiP///wAA////TIf/////AP///yOS////AAD///9Rkf////8A////X5L///8AAP///ySH/////wD///9KiP///wCI////AAD///+ahv////8A////x5L///8AAf///yD////wkf////8B////9f///ymS////AAD////Jhv////8A////mIj///8AiP///wAA////24b/////AP///2+R////AAH///8F////zJP/////Af///9b///8Jkf///wAA////cIb/////AP///9iI////AIf///8AAP///xiH/////wD///8kkf///wAA////kpX/////AP///6GR////AAD///8nh/////8A////FYf///8Ah////wAA////Sob/////AP///+CR////AAD///9Rl/////8A////X5H///8AAP///+GG/////wD///9Hh////wCH////AAD///94hv////8A////rJD///8AAf///yD////wl/////8B////9f///ymQ////AAD///+vhv////8A////dof///8Ah////wAA////oYb/////AP///3mP////AAH///8F////zJn/////Af///9b///8Jj////wAA////fIb/////AP///5+H////AIf///8AAP///7+G/////wD///9Sj////wAA////kpv/////AP///6GP////AAD///9Uhv////8A////vYf///8Ah////wAA////3Ib/////AP///y2O////AAD///9Rnf////8A////X47///8AAP///y6G/////wD////ah////wCH////AAD////xhv////8A////Fo3///8AAf///yD////wnf////8B////9f///ymN////AAD///8Xhv////8A////6Yf///8Ah////wCH/////wD///8EjP///wAB////Bf///8yf/////wH////W////CYz///8AAP///w6G/////wD////wh////wCH////AIf/////jf///wAA////kqH/////AP///6GM////AAD///8Chv////8A////94f///8Ah////wCH/////77///8AAP///wKG/////wD////3h////wCH////AIf/////AP///wS9////AAD///8Ohv////8A////8If///8Ah////wAA////8Yb/////AP///xa9////AAD///8Xhv////8A////6Yf///8Ah////wAA////3Ib/////AP///y29////AAD///8uhv////8A////2of///8Ah////wAA////v4b/////AP///1K9////AAD///9Uhv////8A////vYf///8Ah////wAA////oYb/////AP///3m9////AAD///98hv////8A////n4f///8Ah////wAA////eIb/////AP///6y9////AAD///+vhv////8A////dof///8Ah////wAA////Sob/////AP///+C9////AAD////hhv////8A////R4f///8Ah////wAA////GIf/////AP///ySL////AKP/////i////wAA////J4f/////AP///xWH////AIj///8AAP///9uG/////wD///9vi////wCj/////4v///8AAP///3CG/////wD////YiP///wCI////AAD///+ahv////8A////x4v///8Ao/////+L////AAD////Jhv////8A////mIj///8AiP///wAA////TIf/////AP///yOK////AKP/////iv///wAA////JIf/////AP///0qI////AIj///8AAf///wb////0hv////8A////ior///8Ao/////+K////AAD///+Lhv////8B////8////wWI////AIn///8AAP///6OG/////wH////v////DIn///8Ao/////+J////AAH///8P////8ob/////AP///6GJ////AIn///8AAP///0GH/////wD///92if///wCj/////4n///8AAP///3iH/////wD///8/if///wCJ////AAH///8B////24b/////Af///+7///8UiP///wCj/////4j///8AAf///xX////vhv////8A////1Yr///8Aiv///wAA////aIf/////AP///5a1////AAD///+Yh/////8A////ZIr///8Aiv///wAB////CP///+aG/////wH////8////OLP///8AAf///zv////8hv////8B////5v///weK////AIv///8AAP///2+H/////wH////c////DrH///8AAf///w7////dh/////8A////bov///8Ai////wAB////Bv///96H/////wD///+osf///wAA////q4f/////Af///93///8Fi////wCM////AAD///9TiP////8A////ba////8AAP///3eI/////wD///9OjP///wCN////AAD///+uh/////8B/////P///1St////AAH///9a/////of/////AP///6uN////AI3///8AAf///xf////th/////8B////+f///0ar////AAH///9N/////If/////Af///+v///8Vjf///wCO////AAD///9TiP////8B////9v///0+p////AAH///9R////94j/////AP///1CO////AI////8AAP///42I/////wH////+////dKf///8AAf///3f////+iP////8A////jI////8Aj////wAB////Bf///8aJ/////wH///+k////C6P///8AAf///wv///+mif////8B////vf///wSP////AJD///8AAf///xH////Sif////8B////3P///z+h////AAH///9B////3Yn/////Af///8////8OkP///wCR////AAH///8b////3Yn/////Av////3///+Y////Ep3///8AAv///xP///+Z/////Yn/////Af///9v///8Ukf///wCS////AAH///8f////3Ir/////Av///+////94////DZn///8AAv///w7///98////8or/////Af///9r///8ekv///wCT////AAH///8Y////1Iv/////Av////D///+H////JZX///8AAv///yf///+K////8Yv/////Af///9L///8Xk////wCU////AAH///8S////u43/////Av///8f///9w////Ko////8AAv///yv///9x////zI3/////Af///7r///8RlP///wCV////AAH///8D////ko//////D////+f///+n////dv///0z///8t////Gf///xD///8B////Av///xD///8a////Lv///07///94////qP///+iP/////wH///+Q////ApX///8Al////wAB////Tf///+qr/////wH////q////Spf///8AmP///wAB////Gv///7Op/////wH///+t////GZj///8Amv///wAB////Sv///+Cl/////wH////b////Rpr///8Am////wAC////CP///3H////pof////8C////6P///3D///8Fm////wCd////AAL///8J////aP///9qd/////wL////Y////Zf///wed////AJ////8AA////wH///9C////o/////SX/////wL////y////oP///z+g////AKL///8AA////wf///9P////n////9uR/////wP////X////m////0z///8Fov///wCm////ABH///8W////S////3f///+l////vf///9b////n////7v////f////2////7v///+b////V////vP///6P///90////SP///xSm////AN////8A3////wDf////AN////8A3////wDf////AN////8A3////wA=',
    'coin':
        'AAAKAAAAAAAAAAAAYABgACAo3////wDf////AN////8A3////wDf////AN////8A3////wDf////AKb///8ABv///xD///9C////df///6L///+9////1f///+2D/////wb////r////1P///7v///+g////cv///0D///8Ppv///wCi////AAP///8J////Sv///5f////ckP////8E/////v///9r///+X////R////wei////AJ////8AA////wH///9K////pf////WX/////wP////1////o////0j///8Bn////wCd////AAL///8L////cf///9+d/////wL////e////b////wud////AJv///8AAv///wj///90////76H/////Av///+v///9w////BZv///8Amv///wAB////Wf///+Gl/////wH////g////V5r///8AmP///wAB////Iv///76p/////wH///+4////IJj///8Al////wAB////Yf////Sr/////wH////y////XZf///8Alf///wAB////B////56v/////wH///+a////BpX///8AlP///wAB////F////8mx/////wH////I////FpT///8Ak////wAB////H////96z/////wH////d////HpP///8Akv///wAB////KP///+e1/////wH////m////J5L///8Akf///wAB////KP///+e3/////wH////m////I5H///8AkP///wAB////GP///+O5/////wH////b////FJD///8Aj////wAB////B////8i7/////wH////B////BY////8Aj////wAA////pL3/////AP///5uP////AI7///8AAP///2S//////wD///9jjv///wCN////AAH///8e////9b//////Af////P///8cjf///wCN////AAD///+4wf////8A////tI3///8AjP///wAA////WMP/////AP///1GM////AIv///8AAf///wf////gnf////+H////AJ3/////Af///9r///8Gi////wCL////AAD///90nv////+H////AJ7/////AP///3GL////AIr///8AAf///w/////vnv////+H////AJ7/////Af///+z///8Liv///wCK////AAD///90n/////+H////AJ//////AP///3KK////AIn///8AAf///wH////cmP////8C////0f///0b///8Ek////wCX/////wD////Xiv///wCJ////AAD///9FmP////8B////0P///wuV////AJj/////AP///0KJ////AIn///8AAP///6KY/////wD///9Dlv///wCY/////wD///+fif///wCI////AAH///8J////8pj/////AP///wWW////AJj/////Af////H///8HiP///wCI////AAD///9Qmf////+X////AJn/////AP///06I////AIj///8AAP///5WZ/////5f///8Amf////8A////lIj///8AiP///wAA////15n/////l////wCZ/////wD////WiP///wCH////AAD///8Xmv////+X////AJn/////Af////7///8Wh////wCH////AAD///9Kmv////+H////AKr/////AP///0eH////AIf///8AAP///3Wa/////4f///8Aqv////8A////c4f///8Ah////wAA////npr/////h////wCq/////wD///+ch////wCH////AAD///++mv////+H////AKr/////AP///7yH////AIf///8AAP///9qa/////5P///8AAv///wb///9M////2Jv/////AP///9mH////AIf///8AAP///++a/////5X///8AAf///xD////amv////8A////7If///8Ah////wCb/////5b///8AAP///1Ka/////wD////wh////wCH////AJv/////lv///wAA////E5r/////AP////qH////AIf///8Am/////8A////BZb///8Amv////8A////+of///8Ah////wCb/////wD///9Dlv///wCa/////wD////wh////wCH////AAD////vmv////8B////0f///w2V////AJr/////AP///+yH////AIf///8AAP///9qb/////wL////X////UP///xKT////AJr/////AP///9mH////AIf///8AAP///76q/////4f///8Amv////8A////vIf///8Ah////wAA////nqr/////h////wCa/////wD///+ch////wCH////AAD///91qv////+H////AJr/////AP///3OH////AIf///8AAP///0qq/////4f///8Amv////8A////R4f///8Ah////wAA////F5r/////l////wCZ/////wH////+////Fof///8AiP///wAA////15n/////l////wCZ/////wD////WiP///wCI////AAD///+Vmf////+X////AJn/////AP///5SI////AIj///8AAP///1CZ/////5f///8Amf////8A////Toj///8AiP///wAB////Cf////KY/////5b///8AAP///xOY/////wH////x////B4j///8Aif///wAA////opj/////lv///wAA////Upj/////AP///5+J////AIn///8AAP///0WY/////5X///8AAf///xL////bmP////8A////Qon///8Aif///wAB////Af///9yX/////5P///8AAv///xT///9W////3Zj/////AP///9eK////AIr///8AAP///3Sf/////4f///8An/////8A////cor///8Aiv///wAB////D////++e/////4f///8Anv////8B////7P///wuK////AIv///8AAP///3Se/////4f///8Anv////8A////cYv///8Ai////wAB////B////96d/////4f///8Anf////8B////3v///waL////AIz///8AAP///1TD/////wD///9TjP///wCN////AAD///+4wf////8A////tI3///8Ajf///wAB////Hv////W//////wH////z////HI3///8Ajv///wAA////ZL//////AP///2OO////AI////8AAP///6S9/////wD///+bj////wCP////AAH///8H////yLv/////Af///8H///8Fj////wCQ////AAH///8Y////47n/////Af///9v///8UkP///wCR////AAH///8o////57f/////Af///+b///8jkf///wCS////AAH///8o////57X/////Af///+b///8nkv///wCT////AAH///8f////3rP/////Af///93///8ek////wCU////AAH///8X////ybH/////Af///8j///8WlP///wCV////AAH///8H////nq//////Af///5r///8Glf///wCX////AAH///9h////9Kv/////Af////L///9dl////wCY////AAH///8i////vqn/////Af///7j///8gmP///wCa////AAH///9e////4aX/////Af///9v///9Xmv///wCb////AAL///8I////dP///++h/////wL////r////cP///wWb////AJ3///8AAv///wv///9x////353/////Av///97///9v////C53///8An////wAD////Af///0r///+l////9Zf/////A/////X///+j////SP///wGf////AKL///8AA////wn///9K////mf///92Q/////wT////+////2v///5T///9H////B6L///8Apv///wAR////EP///0L///91////ov///73////V////6////+7////6////+f///+7////q////1P///7v///+g////cv///0D///8Ppv///wDf////AN////8A3////wDf////AN////8A3////wDf////AN////8A',
    'score':
        'AAAKAAAAAAAAAAAAYABgACAo3////wDf////AN////8A3////wDf////AN////8A3////wDf////AN////8A3////wDf////AN////8A3////wDf////AN////8A3////wCu////AAH///88////Sq7///8Arf///wAD////Av///8/////a////Bq3///8Arf///wAA////aIH/////AP///3et////AKz///8AAf///xL////sgf////8B////8////xqs////AIv///8AAP///2qf////AAD///+Rg/////8A////oJ////8AAP///2uL////AIv///8AAv///7T///+f////A5z///8AAf///yv////7g/////8B/////v///zec////AAL///8B////kv///8OL////AIv///8AA////4T/////////s////wmb////AAD///++hf////8B////y////wGa////AAP///8F////qP////////+Ti////wCL////AAD///9Wgf////8B////xv///xGZ////AAD///9Uh/////8A////Y5n///8AAf///wz///+8gf////8A////ZYv///8Ai////wAA////J4L/////Af///9X///8cl////wAB////B////96H/////wH////n////DZf///8AAf///xb////Mgv////8A////Nov///8Ai////wAB////Av////aC/////wH////g////J5b///8AAP///3yJ/////wD///+Mlv///wAB////H////9mC/////wH////9////Cov///8AjP///wAA////y4P/////Af///+z///82lP///wAB////Hf////WJ/////wH////6////J5T///8AAf///y3////mg/////8A////2oz///8AjP///wAA////nIT/////Af////T///9Ik////wAA////qov/////AP///7mT////AAH///8+////74T/////AP///6uM////AIz///8AAP///26F/////wH////6////XJH///8AAP///zyN/////wD///9Kkf///wAB////UP////eF/////wD///99jP///wCM////AAD///8+hv////8B/////v///3KP////AAH///8C////z43/////Af///9r///8Gj////wAB////Zf////yG/////wD///9NjP///wCM////AAD///8RiP////8A////iI7///8AAP///2iP/////wD///93jv///wAA////eoj/////AP///yCM////AI3///8AAP///+KI/////wH///+f////A4v///8AAf///xL////sj/////8B////8////xqL////AAH///8B////koj/////AP////CN////AI3///8AAP///7SJ/////wH///+z////CYr///8AAP///5GR/////wD///+giv///wAB////Bf///6iJ/////wD////Djf///wCN////AAD///+Eiv////8B////xv///xGI////AAH///8r////+5H/////Af////7///83iP///wAB////DP///7yK/////wD///+Tjf///wCN////AAD///9Wi/////8B////1f///xyH////AAD///++k/////8B////y////wGG////AAH///8W////zIv/////AP///2WN////AI3///8AAP///yeM/////wH////g////J4X///8AAP///1SV/////wD///9jhf///wAB////H////9mM/////wD///82jf///wCN////AAH///8C////9oz/////Af///+z///82g////wAB////B////96V/////wH////n////DYP///8AAf///y3////mjP////8B/////f///wqN////AI7///8AAP///8uN/////wH////0////SIL///8AAP///3yX/////wD///+Mgv///wAB////Pv///++N/////wD////ajv///wCO////AAD///+cjv////8E////+v///1z///8A////Hf////WX/////wT////6////J////wD///9Q////947/////AP///6uO////AI7///8AAP///26P/////wL////+////cv///6qZ/////wL///+5////Zf////yP/////wD///99jv///wCO////AAD///8+v/////8A////TY7///8Ajv///wAA////Eb//////AP///yCO////AI////8AAP///+K9/////wD////wj////wCP////AAD///+0vf////8A////w4////8Aj////wAA////hL3/////AP///5OP////AI////8AAP///1a9/////wD///9lj////wCP////AAD///8nvf////8A////No////8Aj////wAB////Av////a7/////wH////9////Co////8AkP///wAA////y7v/////AP///9qQ////AJD///8AAP///5y7/////wD///+rkP///wCQ////AAD///9uu/////8A////fZD///8AkP///wAA////Prv/////AP///02Q////AJD///8AAP///xG7/////wD///8gkP///wCR////AAD////iuf////8A////8JH///8Akf///wAA////tLn/////AP///8OR////AJH///8AAP///4S5/////wD///+Tkf///wCR////AAD///9Wuf////8A////ZZH///8Akf///wAA////J7n/////AP///zaR////AJH///8AAf///wL////2t/////8B/////f///wqR////AJL///8AAP///8u3/////wD////akv///wCS////AAD///+ct/////8A////q5L///8Akv///wAA////brf/////AP///32S////AJL///8AAP///z63/////wD///9Nkv///wCS////AAD///8Rt/////8A////IJL///8A3////wDf////AN////8A3////wDf////AN////8A3////wDf////AJP///8At/////+T////AJP///8At/////+T////AJP///8At/////+T////AJP///8At/////+T////AJP///8AAP////W1/////wD////zk////wCT////AAD////Atf////8A////vJP///8Ak////wAB////O/////qz/////wH////5////OpP///8AlP///wAC////Ov///7f////zr/////8C////8v///7b///85lP///wDf////AN////8A3////wDf////AN////8A3////wDf////AN////8A3////wDf////AN////8A3////wDf////AN////8A3////wDf////AA==',
    'snd_on':
        'AAAKAAAAAAAAAAAAYABgACAo3////wDf////AN////8A3////wDf////AN////8A3////wDf////AKb///8ABv///xb///9L////d////6X////F////2P///++D/////wb////u////1v///8T///+j////dP///0j///8Upv///wCi////AAP///8H////T////5/////bkf////8D////1////5v///9M////BaL///8An////wAD////Af///0L///+j////9Jf/////Av////L///+g////P6D///8Anf///wAC////Cf///2j////anf////8C////2P///2X///8Hnf///wCb////AAL///8I////cf///+mh/////wL////o////cP///wWb////AJr///8AAf///0r////gpf////8B////2////0aa////AJj///8AAf///xr///+zqf////8B////rf///xmY////AJf///8AAf///03////qq/////8B////6v///0qX////AJX///8AAf///wP///+Sj/////8G////5////6f///92////TP///y3///8Z////BIH///8ABv///wX///8a////Lv///07///94////qP///+iP/////wH///+Q////ApX///8AlP///wAB////Ev///7uM/////wP////+////x////3D///8qj////wAC////K////3H////Ijf////8B////uv///xGU////AJP///8AAf///xj////Ui/////8C////8P///4f///8ilf///wAC////J////4r////xi/////8B////0v///xeT////AJL///8AAf///x/////civ////8C////6v///3f///8Nmf///wAC////Dv///3j////riv////8B////2v///x6S////AJH///8AAf///xv////dif////8C////+////4////8Phv///wAG////Bv///z////93////qf///8X////e////9oH/////Bv////X////c////xP///6b///91////PP///wWG////AAL///8Q////lf////uJ/////wH////b////FJH///8AkP///wAB////Ef///9KJ/////wH////X////L4X///8AA////wb///9T////sf////iN/////wP////3////r////1L///8Fhf///wAB////Mf///9iJ/////wH////P////DpD///8Aj////wAB////Bf///8aJ/////wH///+j////C4T///8AAv///xn///+K////8JP/////Av///+////+I////F4T///8AAf///wv///+lif////8B////vf///wSP////AI////8AAP///42I/////wH////8////aYT///8AAv///w////+S////+Zf/////Av////j///+M////D4T///8AAf///2z////8iP////8A////jI////8Ajv///wAA////U4j/////Af////b///9OhP///wAB////Vf///+ab/////wH////k////ToT///8AAf///1D////3iP////8A////UI7///8Ajf///wAB////F////+2H/////wH////3////RoP///8AAf///wn///+fn/////8B////mf///weD////AAH///9H////+Yf/////Af///+v///8Vjf///wCN////AAD///+uh/////8B/////P///02D////AAH///8d////0qH/////Af///8////8cg////wAB////Vf////yH/////wD///+rjf///wCM////AAD///9TiP////8A////Z4P///8AAf///zD////lo/////8B////5P///y6D////AAD///9uiP////8A////Toz///8Ai////wAB////Bv///96H/////wD///+bg////wAB////LP///+6l/////wH////q////J4P///8AAP///6CH/////wH////d////BYv///8Ai////wAA////b4f/////Af///9n///8Lgv///wAB////I////+in/////wH////j////G4L///8AAf///wz////ah/////8A////bov///8Aiv///wAB////CP///+aG/////wH////8////MoL///8AAf///wr////Vqf////8B////0v///wmC////AAH///80/////Ib/////Af///+b///8Hiv///wCK////AAD///9oh/////8A////loP///8AAP///6ar/////wD///+jg////wAA////mIf/////AP///2SK////AIn///8AAf///wH////bhv////8B////7v///xSC////AAD///9Srf////8A////T4L///8AAf///xX////vhv////8A////1Yr///8Aif///wAA////QYf/////AP///3SC////AAH///8N////6q3/////Af///+f///8Ngv///wAA////d4f/////AP///z+J////AIn///8AAP///6OG/////wH////v////CoL///8AAP///4qv/////wD///+Ggv///wAB////C/////CG/////wD///+hif///wCI////AAH///8G////9Ib/////AP///4eC////AAH///8c////9a//////Af////T///8Zgv///wAA////i4b/////Af////P///8FiP///wCI////AAD///9Mhv////8B////+////xuC////AAD///+Fsf////8A////g4L///8AAf///x3////8hv////8A////Soj///8AiP///wAA////mob/////AP///76C////AAH///8M////77H/////Af///+7///8Lgv///wAA////wob/////AP///5iI////AIj///8AAP///9uG/////wD///9vgv///wAA////X7P/////AP///1yC////AAD///9whv////8A////2Ij///8Ah////wAA////GIf/////AP///ySC////AAD///+ws/////8A////rYL///8AAP///yeH/////wD///8Vh////wCH////AAD///9Khv////8A////4IL///8AAf///wn////zs/////8B////8f///weC////AAD////hhv////8A////R4f///8Ah////wAA////eIb/////AP///6yC////AAD///88tf////8A////O4L///8AAP///6+G/////wD///92h////wCH////AAD///+hhv////8A////eYL///8AAP///3W1/////wD///9zgv///wAA////e4b/////AP///5+H////AIf///8AAP///7+G/////wD///9Qgv///wAA////pbX/////AP///6KC////AAD///9Thv////8A////vYf///8Ah////wAA////3Ib/////AP///yuC////AAD////Ltf////8A////yoL///8AAP///y2G/////wD////ah////wCH////AAD////xhv////8A////FoL///8AAP///+K1/////wD////ggv///wAA////F4b/////AP///+mH////AIf///8Ah/////8A////BIL///8AAP////e1/////wD////wgv///wAA////Dob/////AP////CH////AIf///8Ah/////+D////ALb/////AP////qC////AAD///8Chv////8A////94f///8Ah////wCH/////4P///8Atv////8A////+oL///8AAP///wKG/////wD////3h////wCH////AIf/////AP///wSC////AAD////3tf////8A////8IL///8AAP///w6G/////wD////wh////wCH////AAD////xhv////8A////FoL///8AAP///+K1/////wD////ggv///wAA////F4b/////AP///+mH////AIf///8AAP///9yG/////wD///8rgv///wAA////y7X/////AP///8qC////AAD///8thv////8A////2of///8Ah////wAA////v4b/////AP///1CC////AAD///+ltf////8A////ooL///8AAP///1OG/////wD///+9h////wCH////AAD///+hhv////8A////eYL///8AAP///3W1/////wD///9zgv///wAA////e4b/////AP///5+H////AIf///8AAP///3iG/////wD///+sgv///wAA////PLX/////AP///zuC////AAD///+vhv////8A////dof///8Ah////wAA////Sob/////AP///+CC////AAH///8J////87P/////Af////H///8Hgv///wAA////4Yb/////AP///0eH////AIf///8AAP///xiH/////wD///8kgv///wAA////sLP/////AP///62C////AAD///8nh/////8A////FYf///8AiP///wAA////24b/////AP///2+C////AAD///9fs/////8A////XIL///8AAP///3CG/////wD////YiP///wCI////AAD///+ahv////8A////voL///8AAf///wz////vsf////8B////7v///wuC////AAD////Chv////8A////mIj///8AiP///wAA////TIb/////Af////v///8bgv///wAA////hbH/////AP///4OC////AAH///8d/////Ib/////AP///0qI////AIj///8AAf///wb////0hv////8A////h4L///8AAf///xz////1r/////8B////9P///xmC////AAD///+Lhv////8B////8////wWI////AIn///8AAP///6OG/////wH////v////CoL///8AAP///4qv/////wD///+Ggv///wAB////C/////CG/////wD///+hif///wCJ////AAD///9Bh/////8A////dIL///8AAf///w3////qrf////8B////5////w2C////AAD///93h/////8A////P4n///8Aif///wAB////Af///9uG/////wH////u////FIL///8AAP///1Kt/////wD///9Pgv///wAB////Ff///++G/////wD////Viv///wCK////AAD///9oh/////8A////loP///8AAP///6ar/////wD///+jg////wAA////mIf/////AP///2SK////AIr///8AAf///wj////mhv////8B/////P///zKC////AAH///8K////1an/////Af///9L///8Jgv///wAB////NP////yG/////wH////m////B4r///8Ai////wAA////b4f/////Af///9n///8Lgv///wAB////I////+in/////wH////j////G4L///8AAf///wz////ah/////8A////bov///8Ai////wAB////Bv///96H/////wD///+bg////wAB////LP///+6l/////wH////q////J4P///8AAP///6CH/////wH////d////BYv///8AjP///wAA////U4j/////AP///2eD////AAH///8w////5aP/////Af///+T///8ug////wAA////boj/////AP///06M////AI3///8AAP///66H/////wH////8////TYP///8AAf///x3////Sof////8B////z////xyD////AAH///9V/////If/////AP///6uN////AI3///8AAf///xf////th/////8B////9////0aD////AAH///8J////n5//////Af///5n///8Hg////wAB////R/////mH/////wH////r////FY3///8Ajv///wAA////U4j/////Af////b///9OhP///wAB////Vf///+ab/////wH////k////ToT///8AAf///1D////3iP////8A////UI7///8Aj////wAA////jYj/////Af////z///9phP///wAC////D////5L////5l/////8C////+P///4z///8PhP///wAB////bP////yI/////wD///+Mj////wCP////AAH///8F////xon/////Af///6P///8LhP///wAC////Gf///4r////wk/////8C////7////4j///8XhP///wAB////C////6WJ/////wH///+9////BI////8AkP///wAB////Ef///9KJ/////wH////X////L4X///8AA////wb///9T////sf////iN/////wP////3////r////1L///8Fhf///wAB////Mf///9iJ/////wH////P////DpD///8Akf///wAB////G////92J/////wL////7////j////w+G////AA////8G////P////3f///+p////xf///97////u////+/////r////u////3P///8T///+m////df///zz///8Fhv///wAC////EP///5X////7if////8B////2////xSR////AJL///8AAf///x/////civ////8C////6v///3f///8Nmf///wAC////Dv///3j////riv////8B////2v///x6S////AJP///8AAf///xj////Ui/////8C////8P///4f///8ilf///wAC////J////4r////xi/////8B////0v///xeT////AJT///8AAf///xL///+7jP////8D/////v///8f///9w////Ko////8AAv///yv///9x////yI3/////Af///7r///8RlP///wCV////AAH///8D////ko//////D////+f///+n////dv///0z///8t////Gf///xD///8B////Av///xD///8a////Lv///07///94////qP///+iP/////wH///+Q////ApX///8Al////wAB////Tf///+qr/////wH////q////Spf///8AmP///wAB////Gv///7Op/////wH///+t////GZj///8Amv///wAB////Sv///+Cl/////wH////b////Rpr///8Am////wAC////CP///3H////pof////8C////6P///3D///8Fm////wCd////AAL///8J////aP///9qd/////wL////Y////Zf///wed////AJ////8AA////wH///9C////o/////SX/////wL////y////oP///z+g////AKL///8AA////wf///9P////n////9uR/////wP////X////m////0z///8Fov///wCm////ABH///8W////S////3f///+l////vf///9b////n////7v////f////2////7v///+b////V////vP///6P///90////SP///xSm////AN////8A3////wDf////AN////8A3////wDf////AN////8A3////wA=',
}


# ---------- встроенные иконки интерфейса (base64 PNG из SVG пользователя) ----------
_ICONS = {}          # ключ -> исходный белый RGBA-спрайт 96x96
_ICON_CACHE = {}     # (ключ, цвет, размер) -> готовый спрайт


def _draw_fallback_icon(key):
    """Векторная иконка (белый контур 96×96) — запасной вариант, если base64 битый."""
    s = pygame.Surface((96, 96), pygame.SRCALPHA)
    W = (255, 255, 255, 255)
    # геометрия 1:1 с концептом v1.2 (icons_concept.html, viewBox 64 → 96 px)
    if key == "btn_play":
        pygame.draw.circle(s, W, (48, 48), 39, 4)          # круг r=26
        pygame.draw.polygon(s, W, [(36, 27), (69, 48), (36, 69)], 4)
    elif key == "btn_upgrade":
        pygame.draw.line(s, W, (48, 18), (48, 60), 5)      # стрелка вверх
        pygame.draw.polygon(s, W, [(30, 36), (48, 18), (66, 36)], 5)
        pygame.draw.line(s, W, (24, 75), (72, 75), 4)      # две основания
        pygame.draw.line(s, W, (33, 66), (63, 66), 3)
    elif key in ("fs_on", "fs_off"):
        for cx, cy, sx, sy in ((18, 18, 1, 1), (78, 18, -1, 1),
                               (18, 78, 1, -1), (78, 78, -1, -1)):
            pygame.draw.line(s, W, (cx, cy), (cx + 27 * sx, cy), 5)
            pygame.draw.line(s, W, (cx, cy), (cx, cy + 27 * sy), 5)
        if key == "fs_on":
            pygame.draw.rect(s, W, (36, 36, 24, 24), 4, border_radius=4)
        else:
            pygame.draw.rect(s, W, (39, 39, 18, 18), 4)
    elif key in ("snd_on", "snd_off"):
        pygame.draw.polygon(s, W, [(21, 39), (33, 39), (51, 24),
                                   (51, 72), (33, 57), (21, 57)], 4)
        if key == "snd_on":
            pygame.draw.arc(s, W, (54, 33, 27, 48), -1.05, 1.05, 4)
            pygame.draw.arc(s, W, (63, 22, 42, 70), -1.05, 1.05, 4)
        else:
            pygame.draw.line(s, W, (60, 36), (78, 60), 5)
            pygame.draw.line(s, W, (78, 36), (60, 60), 5)
    elif key == "btn_exit":
        pygame.draw.line(s, W, (57, 18), (24, 18), 5)      # дверной косяк
        pygame.draw.line(s, W, (24, 18), (24, 78), 5)
        pygame.draw.line(s, W, (24, 78), (57, 78), 5)
        pygame.draw.line(s, W, (42, 48), (78, 48), 5)      # стрела наружу
        pygame.draw.polygon(s, W, [(66, 36), (78, 48), (66, 60)], 4)
    elif key == "score":
        pygame.draw.polygon(s, W, [(48, 15), (55, 39), (81, 48), (55, 57),
                                   (48, 81), (41, 57), (15, 48), (41, 39)], 4)
    elif key == "updates":
        pygame.draw.rect(s, W, (22, 14, 52, 68), 5, border_radius=8)
        pygame.draw.line(s, W, (32, 32), (64, 32), 4)
        pygame.draw.line(s, W, (32, 48), (64, 48), 4)
        pygame.draw.line(s, W, (32, 64), (52, 64), 4)
    elif key == "records":
        # кубок (v1.5)
        pygame.draw.rect(s, W, (28, 14, 40, 26), 4, border_radius=6)
        pygame.draw.line(s, W, (48, 40), (48, 56), 4)
        pygame.draw.rect(s, W, (34, 56, 28, 6), border_radius=3)
        pygame.draw.arc(s, W, (14, 16, 16, 20), 1.5, 4.7, 3)
        pygame.draw.arc(s, W, (66, 16, 16, 20), 4.7, 1.5, 3)
    elif key == "settings":
        # три ползунка с ручками — настройки (v1.4)
        for yy, kx in ((30, 60), (48, 36), (66, 54)):
            pygame.draw.line(s, W, (20, yy), (76, yy), 4)
            pygame.draw.circle(s, W, (kx, yy), 7)
    else:
        pygame.draw.circle(s, W, (48, 48), 30, 4)
    return s


_HAVE_ASSETS = None


def _icon_color_ok(key):
    """Есть ли файл-иконка в assets/ (тогда рисуем её цвета концепта)."""
    global _HAVE_ASSETS
    if _HAVE_ASSETS is None:
        d = os.path.join(data_dir(), "assets")
        _HAVE_ASSETS = set(os.listdir(d)) if os.path.isdir(d) else set()
    return key + ".png" in _HAVE_ASSETS


def _icon_raw(key):
    """Иконки — отдельными файлами: assets/<key>.png (растеризованы из
    концепта v1.2). Нет файла — встроенный base64, потом векторный фолбэк."""
    s = _ICONS.get(key)
    if s is None:
        apath = os.path.join(data_dir(), "assets", key + ".png")
        try:
            if not os.path.exists(apath):
                raise FileNotFoundError(apath)
            s = pygame.image.load(apath).convert_alpha()
        except Exception:
            try:
                s = pygame.image.load(
                    io.BytesIO(base64.b64decode(ICONS_B64[key]))).convert_alpha()
            except Exception:
                s = _draw_fallback_icon(key)
        _ICONS[key] = s
    return s


def uicon(key, color=None, size=32):
    """Иконка интерфейса нужного размера; color — оттенок (белая иконка перекрашивается)."""
    ck = (key, tuple(color) if color else None, size)
    s = _ICON_CACHE.get(ck)
    if s is None:
        base = _icon_raw(key)
        if color is not None:
            col = tuple(int(c) for c in color)
            base = base.copy()
            for y in range(base.get_height()):
                for x in range(base.get_width()):
                    a = base.get_at((x, y)).a
                    if a:
                        base.set_at((x, y), (*col, a))
        if size != base.get_width():
            base = pygame.transform.smoothscale(base, (size, size))
        s = base
        _ICON_CACHE[ck] = s
    return s


def draw_uicon(surf, key, cx, cy, size=32, color=None):
    """Рисует иконку интерфейса с центром в (cx, cy)."""
    s = uicon(key, color, size)
    surf.blit(s, s.get_rect(center=(cx, cy)))


# ---------- игра ----------
def main():
    pygame.init()
    pygame.display.set_caption("NEON LABIRINT")
    fs_on = [True]           # полный экран по умолчанию (F11 — переключить)
    sound_on = [True]
    menu_sel = 0
    shop_sel = 0
    gp_mx = gp_my = 0.0      # геймпад (v1.5)             # выбранная строка в меню прокачек
    settings_sel = 0         # выбранная строка в настройках (v1.4)
    buy_fx = [0.0, -1]       # вспышка покупки: (время, номер строки)
    menu_rects = []          # области пунктов меню для кликов мыши
    shop_rects = []          # области строк прокачек для кликов мыши

    def apply_mode():
        try:
            if fs_on[0]:
                return pygame.display.set_mode((0, 0), pygame.FULLSCREEN)
        except pygame.error:
            pass
        return pygame.display.set_mode((W, H))

    screen = apply_mode()
    view = pygame.Surface((W, H))   # логическое разрешение, масштабируется на экран
    clock = pygame.time.Clock()

    # постобработка: скан-линии (CRT) и виньетка — считаются один раз при запуске
    scan_surf = pygame.Surface((W, H), pygame.SRCALPHA)
    for yy in range(1, H, 3):
        pygame.draw.line(scan_surf, (0, 0, 0, 26), (0, yy), (W, yy))
    vs = pygame.Surface((96, 60), pygame.SRCALPHA)     # мелкая сетка -> плавный градиент
    for yy in range(60):
        for xx in range(96):
            dd = math.hypot(xx - 47.5, yy - 29.5) / math.hypot(48, 30)
            aa = int(175 * max(0.0, (dd - 0.42) / 0.58) ** 1.7)
            if aa:
                vs.set_at((xx, yy), (0, 0, 0, aa))
    vig_surf = pygame.transform.smoothscale(vs, (W, H))
    blk_surf = pygame.Surface((W, H), pygame.SRCALPHA)   # блэкаут (v1.5)
    for rr in range(120, max(W, H), 20):
        pygame.draw.circle(blk_surf, (2, 2, 8, min(240, rr - 100)),
                           (W // 2, H // 2 + 30), rr, 20)

    snd = _init_sounds()
    MUSIC = make_music()
    try:
        pygame.joystick.init()
    except Exception:
        pass
    font_big = pygame.font.SysFont("arialblack,arial", 54, bold=True)
    font_mid = pygame.font.SysFont("arial", 27, bold=True)
    font_sml = pygame.font.SysFont("arial", 18)
    font_title = pygame.font.SysFont("arialblack,arial", 62, bold=True)
    font_num = pygame.font.SysFont("arial", 34, bold=True)

    data = load_save()
    stars = None  # не нужны, фон — градиент
    ceil_surf, floor_surf = make_bg()
    wall_texs = make_wall_textures()          # процедурные текстуры стен
    floor_fog, ceil_fog = make_fog()          # туман пола/потолка у горизонта
    fog_col = pygame.Surface((1, SH))         # переиспользуемый столбец тумана стен
    fog_col.fill((8, 9, 18))

    # menu / shop / play / over (тестовые хуки могут сразу открыть меню/магазин)
    if _TEST:
        state = "play"
    elif _UI_SHOP:
        state = "shop"
    elif _UI_UPDATES:
        state = "updates"
    elif _UI_SET:
        state = "settings"
    elif _UI_REC:
        state = "records"
    else:
        state = "menu"

    if _BOSS_TEST:
        # автотест: боссы появляются только на уровнях, кратных 10,
        # и с каждым десятком уровня становятся крепче
        ok = True
        if any(e["kind"] == "boss" for e in gen_level(9)["enemies"]):
            ok = False
        b10 = [e for e in gen_level(10)["enemies"] if e["kind"] == "boss"]
        b20 = [e for e in gen_level(20)["enemies"] if e["kind"] == "boss"]
        if len(b10) != 1 or len(b20) != 1 \
                or b20[0]["max_hp"] <= b10[0]["max_hp"]:
            ok = False
        print(f"BOSS_CHECK: {'OK' if ok else 'FAIL'}")

    paused = False
    frame = 0

    def new_game(level=1):
        global _anticheat_wiped
        _anticheat_wiped = False    # новый забег — предупреждение в меню больше не нужно
        st = player_stats(data)
        g = {
            "level": level,
            "px": 1.5, "py": 1.5, "ang": 0.0,
            "hp": float(st["max_hp"]), "max_hp": st["max_hp"],
            "ammo": st["ammo"],
            "dmg": st["dmg"], "cool": st["cool"], "spd": st["spd"],
            "credits": data["credits"],   # кредиты за забег (копятся до конца забега)
            "score": 0, "kills": 0,
            "shoot_cool": 0.0, "flash_t": 0.0,
            "hurt_t": 0.0, "shake": 0.0,
            "walk_t": 0.0, "sway": 0.0,     # покачивание оружия при ходьбе
            "inv": 0.0,
            "banner": "СОБЕРИ ЭНЕРГОЯЧЕЙКИ", "banner_t": 2.5,
            "particles": [],
            "visited": set(),
            # v1.4: перки, рывок, статистика забега
            "perk_offer": None, "perk_pending": False, "perk_sel": 0,
            "crit": st.get("crit", 0.0), "vamp": st.get("vamp", 0.0),
            "dash_t": 0.0, "dash_cd": 0.0, "dash_dx": 0.0, "dash_dy": 0.0,
            "shots": 0, "hits": 0, "dmg_dealt": 0, "dmg_taken": 0,
            "time": 0.0, "kills_by": {},
            # v1.5: рельса, мины, перезарядка, лужи, декали, события
            "rail": 2, "rail_cd": 0.0, "charging": 0.0, "rail_fx": 0.0,
            "mines": min(3, data.get("upgrades", {}).get("mines", 0)),
            "mine_list": [], "puddles": [], "decals": [],
            "mag": 8, "reloading": 0.0, "event": None, "lore_t": 0.0,
            "dmul": DIFF.get(data.get("difficulty", "normal"), (1, 1, 1))[0],
            "smul": DIFF.get(data.get("difficulty", "normal"), (1, 1, 1))[1],
            "xmul": DIFF.get(data.get("difficulty", "normal"), (1, 1, 1))[2],
        }
        g.update(gen_level(level))
        _roll_level_flavor(g)
        return g

    g = new_game()
    # тестовый хук: старт сразу с указанного уровня (NEON_TEST_LEVEL=10)
    if _TEST and os.environ.get("NEON_TEST_LEVEL", "0").isdigit():
        _tl = int(os.environ.get("NEON_TEST_LEVEL", "0"))
        if _tl > 0:
            g = new_game(_tl)

    # демо-камера для фона меню: отдельный экземпляр игры, камера которого
    # медленно вращается по лабиринту. Враги убраны — фон спокойный.
    demo_g = new_game()
    demo_g["enemies"] = []
    demo_g["bullets"] = []

    def menu_activate(idx):
        nonlocal state, paused, g, screen, running, shop_sel, settings_sel
        if idx == 0:                       # начать игру
            if MUSIC is not None and sound_on[0]:
                MUSIC.play(-1)
            state, paused = "play", False
            g = new_game()
        elif idx == 1:                     # прокачка
            state, paused = "shop", False
            shop_sel = 0
        elif idx == 2:                     # полный экран
            fs_on[0] = not fs_on[0]
            screen = apply_mode()
        elif idx == 3:                     # звук
            sound_on[0] = not sound_on[0]
            if MUSIC is not None:
                MUSIC.set_volume(data["settings"]["vol"] * 0.35)
            v = 1.0 if sound_on[0] else 0.0
            for s in snd.values():
                if hasattr(s, "set_volume"):
                    s.set_volume(v)
        elif idx == 4:                     # настройки (v1.4)
            state, settings_sel = "settings", 0
        elif idx == 5:                     # рекорды (v1.5)
            state = "records"
        elif idx == 6:                     # апдейт-лог
            state = "updates"
        elif idx == 7:                     # выход
            running = False

    def commit_credits():
        """Перенести заработанные за забег кредиты в общий баланс."""
        if g is not None and "credits" in g:
            data["credits"] = max(data.get("credits", 0), g["credits"])

    def buy_upgrade(i):
        """Купить уровень прокачки i. True — если покупка состоялась."""
        key = UPGRADES[i][0]
        lvl = data["upgrades"].get(key, 0)
        if lvl >= MAX_UPGRADE:
            return False
        cost = upgrade_cost(lvl)
        if data["credits"] < cost:
            return False
        data["credits"] -= cost
        data["upgrades"][key] = lvl + 1
        if not _SHOP_TEST:      # в автотесте не пишем файл сохранений
            save_save(data)
        snd["pickup"].play()
        buy_fx[0], buy_fx[1] = 0.35, i     # вспышка-эффект на карточке
        return True

    def adj_setting(i, d):
        """Изменить настройку i на шаг d (v1.4): чувствительность / громкость / тряска."""
        stg = data["settings"]
        if i == 0:
            stg["sens"] = min(3.0, max(0.2, round(stg["sens"] + 0.2 * d, 2)))
        elif i == 1:
            stg["vol"] = min(1.0, max(0.0, round(stg["vol"] + 0.1 * d, 2)))
            v = stg["vol"] if sound_on[0] else 0.0
            for s in snd.values():
                if hasattr(s, "set_volume"):
                    s.set_volume(v)
            if MUSIC is not None:
                MUSIC.set_volume(v * 0.35)
        elif i == 2:
            stg["shake"] = not stg["shake"]
        elif i == 3:
            order = ["easy", "normal", "nightmare"]
            cur = order.index(data["difficulty"])
            data["difficulty"] = order[(cur + d) % 3]
        elif i == 4:
            stg["smooth"] = not stg["smooth"]
        elif i == 5:
            stg["reload"] = not stg["reload"]
        save_save(data)

    def next_level():
        g["level"] += 1
        data["depth"] = max(data.get("depth", 1), g["level"])
        stx = data.setdefault("stats", {})
        stx["cells"] = stx.get("cells", 0) + g.get("cells_got", 0)
        if g.get("dmg_taken", 0) == 0:
            stx["no_hit"] = True
        g["score"] += 500
        add_xp(100)                   # опыт за пройденный уровень (v1.2)
        g["hp"] = min(float(g["max_hp"]), g["hp"] + 30)
        g["ammo"] += 10
        g["px"], g["py"], g["ang"] = 1.5, 1.5, 0.0
        g["banner"] = f"УРОВЕНЬ {g['level']}"
        g["banner_t"] = 2.5
        g["visited"] = set()
        lvl = gen_level(g["level"])
        for k in ("grid", "gw", "gh", "portal", "cells", "cells_need", "cells_got",
                  "enemies"):
            g[k] = lvl[k]
        _roll_level_flavor(g)
        snd["portal"].play()
        if g["score"] > data["hiscore"]:
            data["hiscore"] = g["score"]
            save_save(data)

    def xp_need(lvl):
        """XP для перехода с уровня lvl на lvl+1: 100 × lvl."""
        return 100 * lvl

    def add_xp(n):
        """Начислить опыт; при повышении — предложение перка на выбор (v1.4)."""
        if n <= 0 or g is None:
            return
        n = int(n * g.get("xmul", 1.0))
        data["p_xp"] = data.get("p_xp", 0) + n
        while data["p_xp"] >= xp_need(data.get("p_level", 1)):
            data["p_xp"] -= xp_need(data["p_level"])
            data["p_level"] = data.get("p_level", 1) + 1
            g["perk_pending"] = True
            g["banner"], g["banner_t"] = \
                f"УРОВЕНЬ ИГРОКА {data['p_level']}! ВЫБЕРИ ПЕРК", 2.5
            snd["pickup"].play()
            save_save(data)
        maybe_offer_perk()

    def maybe_offer_perk():
        """Если было повышение — открыть экран выбора перка (v1.4)."""
        nonlocal state
        if g is None or not g.get("perk_pending") or g.get("perk_offer"):
            return
        g["perk_pending"] = False
        g["perk_offer"] = random.sample(PERKS, 3)
        g["perk_sel"] = 0
        state = "perk"

    def apply_stats():
        """Подтянуть статы (включая перки) в текущий забег."""
        st = player_stats(data)
        g["max_hp"] = st["max_hp"]
        g["hp"] = min(float(st["max_hp"]), g["hp"] + 6)
        g["dmg"], g["spd"], g["cool"] = st["dmg"], st["spd"], st["cool"]
        g["crit"], g["vamp"] = st["crit"], st["vamp"]

    def pick_perk(i):
        """Выбрать перк i на экране повышения (v1.4)."""
        nonlocal state
        if not g.get("perk_offer"):
            return
        pk_id = g["perk_offer"][i][0]
        data.setdefault("perks", {})
        data["perks"][pk_id] = data["perks"].get(pk_id, 0) + 1
        g["perk_offer"] = None
        apply_stats()
        save_save(data)
        snd["pickup"].play()
        state = "play"
        if data["p_xp"] >= xp_need(data["p_level"]):
            g["perk_pending"] = True      # несколько повышений подряд
            maybe_offer_perk()

    def hurtPlayer(dmg):
        if g["inv"] > 0 or state != "play":
            return
        g["hp"] -= dmg
        g["dmg_taken"] += dmg
        g["inv"] = 0.7
        g["hurt_t"] = 0.4
        g["shake"] = 8
        snd["hurt"].play()
        if g["hp"] <= 0:
            g["hp"] = 0
            end_game()

    def end_game():
        nonlocal state
        state = "over"
        if g["score"] > data["hiscore"]:
            data["hiscore"] = g["score"]
        acc = int(100 * g["hits"] / g["shots"]) if g["shots"] else 0
        runs = data.setdefault("runs", [])
        runs.append({"s": g["score"], "d": g["level"], "a": acc})
        runs.sort(key=lambda r: -r["s"])
        data["runs"] = runs[:10]
        stx = data.setdefault("stats", {})
        stx["best_score"] = max(stx.get("best_score", 0), g["score"])
        if g.get("time", 0) >= 600:
            stx["time10"] = True
        ach_scan()
        commit_credits()
        save_save(data)

    def ach_scan():
        """проверка достижений (v1.5): разблокировка + баннер."""
        st = data.setdefault("stats", {})
        pk = data.get("perks", {})
        up = data.get("upgrades", {})
        cond = {
            "k1": st.get("kills", 0) >= 1, "k50": st.get("kills", 0) >= 50,
            "k200": st.get("kills", 0) >= 200,
            "k500": st.get("kills", 0) >= 500,
            "cr25": st.get("crawler", 0) >= 25, "sh25": st.get("shooter", 0) >= 25,
            "br10": st.get("brute", 0) >= 10, "ka10": st.get("kamikaze", 0) >= 10,
            "sn10": st.get("sniper", 0) >= 10, "sp10": st.get("splitter", 0) >= 10,
            "shd5": st.get("shielder", 0) >= 5, "ph5": st.get("phantom", 0) >= 5,
            "ac5": st.get("spitter", 0) >= 5, "boss1": st.get("boss", 0) >= 1,
            "elite1": st.get("elite", 0) >= 1, "elite5": st.get("elite", 0) >= 5,
            "d5": data.get("depth", 1) >= 5, "d10": data.get("depth", 1) >= 10,
            "d15": data.get("depth", 1) >= 15, "d20": data.get("depth", 1) >= 20,
            "s1000": st.get("best_score", 0) >= 1000,
            "s5000": st.get("best_score", 0) >= 5000,
            "nohit": st.get("no_hit", False), "perk10": sum(pk.values()) >= 10,
            "shop5": any(v >= MAX_UPGRADE for v in up.values()),
            "rail1": st.get("rail_kills", 0) >= 1,
            "mine1": st.get("mine_kills", 0) >= 1,
            "ph2k": st.get("ph2_kill", 0) >= 1,
            "mirage": st.get("b_mirage", 0) >= 1,
            "time10": st.get("time10", False),
        }
        for aid, aname in ACH:
            if cond.get(aid) and aid not in data["ach"]:
                data["ach"].append(aid)
                if g is not None:
                    g["banner"], g["banner_t"] = f"ДОСТИЖЕНИЕ: {aname}", 3.0
                save_save(data)

    def fire_rail():
        """рельсотрон (v1.5): заряд 0.6 с, потом пробивающий луч."""
        if g["rail_cd"] > 0 or g["rail"] <= 0 or g.get("charging", 0) > 0:
            return
        g["charging"] = 0.6

    def do_rail():
        g["rail"] -= 1
        g["rail_cd"] = 1.5
        g["rail_fx"] = 0.18
        dx, dy = math.cos(g["ang"]), math.sin(g["ang"])
        wall_d = cast_dist(g["grid"], g["px"], g["py"], dx, dy)
        for en in g["enemies"]:
            if en["kind"] == "mirage_clone":
                continue
            rx, ry = en["x"] - g["px"], en["y"] - g["py"]
            t = rx * dx + ry * dy
            if t <= 0.1 or t >= wall_d:
                continue
            if math.hypot(rx - t * dx, ry - t * dy) < \
                    ENEMY_STATS[en["kind"]]["r"] + 0.2:
                en["hp"] -= 3
                g["hits"] += 1
                g["dmg_dealt"] += 3
                spawn_sparks(en["x"], en["y"], CYAN, 14)
                if en["hp"] <= 0:
                    g["enemies"].remove(en)
                    g["kills"] += 1
                    st = ENEMY_STATS[en["kind"]]
                    g["score"] += st["points"]
                    g["credits"] += st["points"] // 10
                    stx = data.setdefault("stats", {})
                    stx["rail_kills"] = stx.get("rail_kills", 0) + 1
                    snd["kill"].play()

    def place_mine():
        """мина (v1.5): клавиша E, срабатывает на шаге врага."""
        if g["mines"] > 0:
            g["mines"] -= 1
            g["mine_list"].append({"x": g["px"], "y": g["py"]})
            snd["pickup"].play()

    def shoot():
        if g["shoot_cool"] > 0 or g["ammo"] <= 0:
            return
        if data.get("settings", {}).get("reload"):
            if g.get("reloading", 0) > 0:
                return
            if g.get("mag", 8) <= 0:
                g["reloading"] = 1.0
                g["banner"], g["banner_t"] = "ПЕРЕЗАРЯДКА", 1.0
                return
            g["mag"] -= 1
        g["shoot_cool"] = g["cool"]     # задержка от скорострельности
        g["ammo"] -= 1
        g["shots"] += 1
        g["flash_t"] = 0.06
        snd["shoot"].play()
        dx, dy = math.cos(g["ang"]), math.sin(g["ang"])
        wall_d = cast_dist(g["grid"], g["px"], g["py"], dx, dy)
        best, best_t = None, wall_d
        for en in g["enemies"]:
            rx, ry = en["x"] - g["px"], en["y"] - g["py"]
            t = rx * dx + ry * dy               # проекция на луч
            if t <= 0.1 or t >= best_t or en.get("phased"):
                continue
            perp = math.hypot(rx - t * dx, ry - t * dy)
            if perp < ENEMY_STATS[en["kind"]]["r"] + 0.12:
                best, best_t = en, t
        if best and best.get("shield", 0) > 0:
            best["shield"] -= 1                  # щит гасит выстрел
            snd["hit"].play()
            spawn_sparks(best["x"], best["y"], CYAN, 10)
        elif best:
            dmg = g["dmg"]
            if random.random() < g.get("crit", 0.0):
                dmg *= 2                              # крит x2 (v1.4)
            best["hp"] -= dmg                        # урон от прокачки
            g["hits"] += 1
            g["dmg_dealt"] += dmg
            if g.get("vamp", 0.0) > 0:
                g["hp"] = min(float(g["max_hp"]), g["hp"] + dmg * g["vamp"])
            snd["hit"].play()
            spawn_sparks(best["x"], best["y"], WHITE)
            if best["hp"] <= 0:
                st = ENEMY_STATS[best["kind"]]
                g["enemies"].remove(best)
                g["decals"].append({"x": best["x"], "y": best["y"],
                                    "c": (60, 20, 40)})
                g["decals"] = g["decals"][-50:]
                if best["kind"] == "mirage_clone":
                    g["score"] += st["points"]
                    return
                g["kills"] += 1
                g["kills_by"][best["kind"]] = \
                    g["kills_by"].get(best["kind"], 0) + 1
                stx = data.setdefault("stats", {})
                stx["kills"] = stx.get("kills", 0) + 1
                stx[best["kind"]] = stx.get(best["kind"], 0) + 1
                if best.get("elite"):
                    stx["elite"] = stx.get("elite", 0) + 1
                if best["kind"] == "boss":
                    bt = "b_" + best.get("btype", "guardian")
                    stx[bt] = stx.get(bt, 0) + 1
                    if best.get("ph2"):
                        stx["ph2_kill"] = stx.get("ph2_kill", 0) + 1
                ach_scan()
                g["score"] += st["points"]
                mult = 2 if best.get("elite") else 1     # элиты: двойной дроп
                g["credits"] += st["points"] // 10 * mult
                add_xp(st.get("xp", 0) * mult)           # опыт за убийство
                snd["kill"].play()
                spawn_sparks(best["x"], best["y"], MAGENTA, 20)
                if best["kind"] == "splitter":
                    # делитель распадается на двух ползунов
                    for ox, oy in ((0.4, 0.0), (-0.4, 0.2)):
                        if walkable(g["grid"], best["x"] + ox, best["y"] + oy):
                            g["enemies"].append({
                                "kind": "crawler", "x": best["x"] + ox,
                                "y": best["y"] + oy, "hp": 2, "max_hp": 2,
                                "alert": True, "wt": 0.5,
                                "wdx": 0.0, "wdy": 0.0,
                                "shoot_t": 99, "atk_t": 0.0})
                r = random.random() - 0.05 * \
                    data.get("upgrades", {}).get("luck", 0)
                if r < 0.35:
                    g["cells"].append({"x": best["x"], "y": best["y"],
                                       "kind": "ammo", "bob": 0.0})
                elif r < 0.47:
                    g["cells"].append({"x": best["x"], "y": best["y"],
                                       "kind": "health", "bob": 0.0})
                if best["kind"] == "boss":
                    # с босса всегда падают аптечка и боезапас
                    g["cells"].append({"x": best["x"], "y": best["y"],
                                       "kind": "health", "bob": 0.0})
                    g["cells"].append({"x": best["x"] + 0.25, "y": best["y"],
                                       "kind": "ammo", "bob": 0.0})
                    g["banner"], g["banner_t"] = "БОСС ПОВЕРЖЕН!", 3.0
                    g["shake"] = 10.0
                    if random.random() < 0.3:
                        g["cells"].append({"x": best["x"], "y": best["y"] + 0.25,
                                           "kind": "rail", "bob": 0.0})
                if best.get("elite") and random.random() < 0.2:
                    g["cells"].append({"x": best["x"] + 0.2, "y": best["y"],
                                       "kind": "rail", "bob": 0.0})

    def spawn_sparks(x, y, color, n=8):
        # экранная позиция цели → искры в 2D поверх сцены
        dx, dy = math.cos(g["ang"]), math.sin(g["ang"])
        px_, py_ = -dy * FOV_PLANE, dx * FOV_PLANE
        rx, ry = x - g["px"], y - g["py"]
        inv = 1.0 / (px_ * dy - dx * py_)
        tx = inv * (dy * rx - dx * ry)
        ty = inv * (-py_ * rx + px_ * ry)
        if ty <= 0.1:
            return
        sx = int((SW / 2) * (1 + tx / ty))
        sy = SH // 2
        for _ in range(n):
            a = random.uniform(0, 2 * math.pi)
            v = random.uniform(10, 50)
            g["particles"].append({"x": sx, "y": sy, "vx": math.cos(a) * v,
                                   "vy": math.sin(a) * v,
                                   "life": random.uniform(0.15, 0.4), "c": color})

    if _SHOP_TEST:
        # автотест прокачек: купить по одной каждой, проверить кредиты,
        # характеристики и отказы (не хватает кредитов / максимальный уровень)
        ok = True
        data["credits"] = 1000
        for k in list(data["upgrades"]):     # тест не должен зависеть от
            data["upgrades"][k] = 0          # текущего состояния сейва
        for i in range(len(UPGRADES)):
            if not buy_upgrade(i):
                ok = False
        ok = ok and all(data["upgrades"].get(k, 0) == 1
                        for k, _, _ in UPGRADES)
        ok = ok and data["credits"] == 1000 - len(UPGRADES) * upgrade_cost(0)
        st = player_stats(data)
        ok = ok and st["max_hp"] == 120 and st["dmg"] == 2 and st["ammo"] == 30
        data["credits"] = 50
        ok = ok and not buy_upgrade(0)          # не хватает кредитов
        data["upgrades"]["damage"] = MAX_UPGRADE
        ok = ok and not buy_upgrade(1)          # уровень уже максимальный
        print(f"SHOP_CHECK: {'OK' if ok else 'FAIL'}")
        pygame.quit()
        return

    running = True
    t_sum = 0.0
    t_cnt = 0
    while running:
        dt = clock.tick(FPS) / 1000.0
        dt = min(dt, 0.05)
        frame += 1
        t = frame / FPS
        buy_fx[0] = max(0.0, buy_fx[0] - dt)   # затухание вспышки покупки

        # автотест перков (v1.4) — работает в любом состоянии
        if _TEST and os.environ.get("NEON_XP_TEST") == "1":
            if frame == 30:
                add_xp(1000)          # гарантированные повышения -> экран перка
            elif 45 <= frame <= 58 and state == "perk":
                pick_perk(0)          # автотест выбирает первый перк
            elif frame == 60:
                print(f"XP_CHECK: p_level={data['p_level']} p_xp={data['p_xp']} "
                      f"max_hp={g['max_hp']} dmg={g['dmg']} "
                      f"perks={data.get('perks')} state={state}")

        # в бою курсор скрыт — двигается только камера
        if state == "play" and not paused:
            pygame.mouse.set_visible(False)
        else:
            pygame.mouse.set_visible(True)
        mrx, _mry = pygame.mouse.get_rel()

        for e in pygame.event.get():
            if e.type == pygame.QUIT:
                commit_credits()          # не потерять заработанные кредиты
                save_save(data)
                running = False
            elif e.type == pygame.KEYDOWN:
                if e.key in (pygame.K_F11, pygame.K_f):
                    fs_on[0] = not fs_on[0]
                    screen = apply_mode()
                if e.key == pygame.K_ESCAPE:
                    if state == "play":
                        paused = not paused
                    elif state in ("over", "shop", "updates", "settings",
                                   "records"):
                        state = "menu"
                if e.key == pygame.K_m and state in ("updates", "settings",
                                                     "records"):
                    state = "menu"
                if e.key == pygame.K_p and state == "play":
                    paused = not paused
                if e.key == pygame.K_m and state == "play" and paused:
                    commit_credits()      # занести кредиты забега в баланс
                    state, paused = "menu", False
                if e.key == pygame.K_m and state == "shop":
                    state = "menu"
                # рывок (v1.4): Shift, перезарядка 2 с
                if state == "play" and not paused and \
                        e.key in (pygame.K_LSHIFT, pygame.K_RSHIFT) and \
                        g.get("dash_cd", 1.0) <= 0.0:
                    ks = pygame.key.get_pressed()
                    kx = ky = 0.0
                    dx3, dy3 = math.cos(g["ang"]), math.sin(g["ang"])
                    if ks[pygame.K_w] or ks[pygame.K_UP]:
                        kx += dx3; ky += dy3
                    if ks[pygame.K_s] or ks[pygame.K_DOWN]:
                        kx -= dx3; ky -= dy3
                    if ks[pygame.K_a]:
                        kx += dy3; ky -= dx3
                    if ks[pygame.K_d]:
                        kx -= dy3; ky += dx3
                    if not (kx or ky):
                        kx, ky = dx3, dy3
                    nrm = math.hypot(kx, ky) or 1.0
                    g["dash_dx"], g["dash_dy"] = kx / nrm, ky / nrm
                    g["dash_t"], g["dash_cd"] = 0.16, 2.0
                if state == "play" and not paused:
                    if e.key == pygame.K_q:
                        fire_rail()
                    elif e.key == pygame.K_e:
                        place_mine()
                if state == "menu":
                    if e.key in (pygame.K_UP, pygame.K_w):
                        menu_sel = (menu_sel - 1) % 8
                    elif e.key in (pygame.K_DOWN, pygame.K_s):
                        menu_sel = (menu_sel + 1) % 8
                    elif e.key in (pygame.K_RETURN, pygame.K_SPACE):
                        menu_activate(menu_sel)
                elif state == "shop":
                    if e.key in (pygame.K_UP, pygame.K_w):
                        shop_sel = (shop_sel - 1) % len(UPGRADES)
                    elif e.key in (pygame.K_DOWN, pygame.K_s):
                        shop_sel = (shop_sel + 1) % len(UPGRADES)
                    elif e.key in (pygame.K_RETURN, pygame.K_SPACE):
                        buy_upgrade(shop_sel)
                elif state == "perk":          # экран выбора перка (v1.4)
                    if e.key in (pygame.K_1, pygame.K_2, pygame.K_3):
                        pick_perk(int(e.key) - pygame.K_1)
                    elif e.key in (pygame.K_LEFT, pygame.K_a):
                        g["perk_sel"] = (g["perk_sel"] - 1) % 3
                    elif e.key in (pygame.K_RIGHT, pygame.K_d):
                        g["perk_sel"] = (g["perk_sel"] + 1) % 3
                    elif e.key in (pygame.K_RETURN, pygame.K_SPACE):
                        pick_perk(g["perk_sel"])
                elif state == "records":
                    if e.key in (pygame.K_RETURN, pygame.K_SPACE):
                        state = "menu"
                elif state == "settings":      # настройки (v1.4)
                    if e.key in (pygame.K_UP, pygame.K_w):
                        settings_sel = (settings_sel - 1) % 7
                    elif e.key in (pygame.K_DOWN, pygame.K_s):
                        settings_sel = (settings_sel + 1) % 7
                    elif e.key in (pygame.K_LEFT, pygame.K_a):
                        adj_setting(settings_sel, -1)
                    elif e.key in (pygame.K_RIGHT, pygame.K_d):
                        adj_setting(settings_sel, +1)
                    elif e.key in (pygame.K_RETURN, pygame.K_SPACE):
                        state = "menu"
                if e.key == pygame.K_r and state in ("play", "over"):
                    state, paused = "play", False
                    g = new_game()
            elif e.type == pygame.JOYBUTTONDOWN:
                if state == "play" and not paused:
                    if e.button == 0:
                        shoot()
                    elif e.button == 2:
                        fire_rail()
                    elif e.button == 3:
                        place_mine()
                if e.button == 7 and state == "play":
                    paused = not paused
            elif e.type == pygame.JOYAXISMOTION and state == "play" \
                    and not paused:
                if e.axis in (2, 3):
                    g["ang"] += e.value * 0.045
                elif e.axis == 0:
                    gp_mx = e.value
                elif e.axis == 1:
                    gp_my = e.value
            elif e.type == pygame.MOUSEMOTION and state in ("menu", "shop"):
                # наведение мыши — пункт меню / строка магазина подсвечивается
                sw3, sh3 = screen.get_size()
                k3 = min(sw3 / W, sh3 / H)
                vx3 = (e.pos[0] - (sw3 - W * k3) / 2) / k3
                vy3 = (e.pos[1] - (sh3 - H * k3) / 2) / k3
                rects3 = menu_rects if state == "menu" else shop_rects
                for i, r in enumerate(rects3):
                    if r.collidepoint(vx3, vy3):
                        if state == "menu":
                            menu_sel = i
                        else:
                            shop_sel = i
                        break
            elif e.type == pygame.MOUSEBUTTONDOWN and e.button == 1:
                if state in ("menu", "shop"):
                    # переводим координаты клика в логические (с учётом полей)
                    sw2, sh2 = screen.get_size()
                    k2 = min(sw2 / W, sh2 / H)
                    vx = (e.pos[0] - (sw2 - W * k2) / 2) / k2
                    vy = (e.pos[1] - (sh2 - H * k2) / 2) / k2
                    rects = menu_rects if state == "menu" else shop_rects
                    for i, r in enumerate(rects):
                        if r.collidepoint(vx, vy):
                            if state == "menu":
                                menu_sel = i
                                menu_activate(i)
                            else:
                                shop_sel = i
                                buy_upgrade(i)
                            break
                elif state == "play" and not paused:
                    shoot()

        keys = pygame.key.get_pressed()

        if state == "play" and not paused:
            # ----- автотест -----
            if _TEST:
                g["ang"] += math.sin(frame * 0.015) * 0.03
                if frame % 16 == 0:
                    shoot()
                # имитация ходьбы (как будто зажата W) — тест того же кода,
                # что и при реальных нажатиях
                dx2, dy2 = math.cos(g["ang"]), math.sin(g["ang"])
                nx3, ny3 = g["px"] + dx2 * 2.7 * dt, g["py"] + dy2 * 2.7 * dt
                if walkable(g["grid"], nx3, g["py"]):
                    g["px"] = nx3
                if walkable(g["grid"], g["px"], ny3):
                    g["py"] = ny3
                g["walk_t"] += dt                     # имитация ходьбы идёт всегда
                g["sway"] = min(1.0, g["sway"] + dt * 4)

                if frame == 40:  # враг по курсу — проверим видимость и убийство
                    # ищем свободную точку ВРУГУГ раз: игрок мог завернуть
                    # к стене, и тогда по текущему курсу врага не поставить
                    placed = False
                    for rr in (1.6, 2.2, 1.2, 2.8):
                        for aa in range(8):
                            a2 = g["ang"] + aa * math.pi / 4
                            fx = g["px"] + math.cos(a2) * rr
                            fy = g["py"] + math.sin(a2) * rr
                            if walkable(g["grid"], fx, fy):
                                g["test_enemy"] = {
                                    "kind": "crawler", "x": fx, "y": fy,
                                    "hp": 2, "max_hp": 2, "alert": True,
                                    "wt": 0, "wdx": 0, "wdy": 0,
                                    "shoot_t": 99, "atk_t": 0}
                                g["enemies"].append(g["test_enemy"])
                                placed = True
                                break
                        if placed:
                            break
                if frame == 60 and g.get("test_enemy") in g["enemies"]:
                    # встать прямо перед тестовым врагом и смотреть на него —
                    # тогда он обязан быть в центре экрана (проверка ниже).
                    # требуется не только свободная клетка, но и прямая
                    # видимость, иначе враг может стоять за углом
                    en = g["test_enemy"]
                    ang_to = math.atan2(en["y"] - g["py"], en["x"] - g["px"])
                    done = False
                    for dd in (1.5, 1.2, 1.8, 2.2, 1.0, 2.5):
                        nx4 = en["x"] - math.cos(ang_to) * dd
                        ny4 = en["y"] - math.sin(ang_to) * dd
                        if walkable(g["grid"], nx4, ny4) and \
                                los(g["grid"], nx4, ny4, en["x"], en["y"]):
                            g["px"], g["py"], g["ang"] = nx4, ny4, ang_to
                            done = True
                            break
                    if not done:
                        # запасной вариант: кругом врага с прямой видимостью
                        for aa in range(16):
                            a2 = aa * math.pi / 8
                            nx4 = en["x"] + math.cos(a2) * 1.4
                            ny4 = en["y"] + math.sin(a2) * 1.4
                            if walkable(g["grid"], nx4, ny4) and \
                                    los(g["grid"], nx4, ny4, en["x"], en["y"]):
                                g["px"], g["py"] = nx4, ny4
                                g["ang"] = math.atan2(en["y"] - g["py"],
                                                      en["x"] - g["px"])
                                break
                if frame == 500:  # открываем портал и телепортируем к нему
                    g["cells_got"] = g["cells_need"]
                    g["px"], g["py"] = g["portal"][0] - 0.35, g["portal"][1]
            else:
                # ----- управление -----
                spd = g["spd"] * (0.75 if g.get("event") == "slow" else 1.0)
                strafe = g["spd"] * 0.8
                dx, dy = math.cos(g["ang"]), math.sin(g["ang"])
                mx = my = 0.0
                if keys[pygame.K_w] or keys[pygame.K_UP]:
                    mx += dx * spd
                    my += dy * spd
                if keys[pygame.K_s] or keys[pygame.K_DOWN]:
                    mx -= dx * spd
                    my -= dy * spd
                if keys[pygame.K_a]:
                    mx -= -dy * strafe
                    my -= dx * strafe
                if keys[pygame.K_d]:
                    mx += -dy * strafe
                    my += dx * strafe
                if abs(gp_mx) > 0.2 or abs(gp_my) > 0.2:
                    mx += (dx * -gp_my + -dy * gp_mx) * spd
                    my += (dy * -gp_my + dx * gp_mx) * spd
                if keys[pygame.K_LEFT]:
                    g["ang"] -= 2.6 * dt
                if keys[pygame.K_RIGHT]:
                    g["ang"] += 2.6 * dt
                g["ang"] += mrx * 0.0026 * data.get("settings", {}).get("sens", 1.0)
                # движение со скольжением вдоль стен
                nx, ny = g["px"] + mx * dt, g["py"] + my * dt
                if walkable(g["grid"], nx, g["py"]):
                    g["px"] = nx
                if walkable(g["grid"], g["px"], ny):
                    g["py"] = ny
                # фаза покачивания оружия: идёт всегда, амплитуда — только в движении
                g["walk_t"] += dt
                moving = 1.0 if (mx or my) else 0.0
                g["sway"] += (moving - g["sway"]) * min(1.0, dt * 8)
                # «якорь» курсора на случай реального экрана
                try:
                    mxs, mys = pygame.mouse.get_pos()
                    sw2, sh2 = screen.get_size()
                    if sw2 > 1 and (mxs < 40 or mxs > sw2 - 40
                                    or mys < 40 or mys > sh2 - 40):
                        pygame.mouse.set_pos(sw2 // 2, sh2 // 2)
                        pygame.mouse.get_rel()      # сбрасываем рывок телепорта
                except pygame.error:
                    pass

            g["ang"] %= 2 * math.pi
            grid = g["grid"]
            dx, dy = math.cos(g["ang"]), math.sin(g["ang"])
            plane_x, plane_y = -dy * FOV_PLANE, dx * FOV_PLANE

            # ----- таймеры -----
            g["time"] += dt
            g["dash_cd"] = max(0.0, g.get("dash_cd", 0.0) - dt)
            if g.get("dash_t", 0.0) > 0:            # рывок (v1.4)
                g["dash_t"] -= dt
                nx = g["px"] + g["dash_dx"] * 9.0 * dt
                ny = g["py"] + g["dash_dy"] * 9.0 * dt
                if walkable(g["grid"], nx, g["py"]):
                    g["px"] = nx
                if walkable(g["grid"], g["px"], ny):
                    g["py"] = ny
            if g.get("reloading", 0) > 0:
                g["reloading"] -= dt
                if g["reloading"] <= 0:
                    g["reloading"] = 0.0
                    g["mag"] = 8
            if g.get("rail_cd", 0) > 0:
                g["rail_cd"] -= dt
            if g.get("charging", 0) > 0:
                g["charging"] -= dt
                if g["charging"] <= 0:
                    g["charging"] = 0.0
                    do_rail()
            g["shoot_cool"] = max(0.0, g["shoot_cool"] - dt)
            g["flash_t"] = max(0.0, g["flash_t"] - dt)
            g["hurt_t"] = max(0.0, g["hurt_t"] - dt)
            g["inv"] = max(0.0, g["inv"] - dt)
            g["shake"] = max(0.0, g["shake"] - 26 * dt)
            g["banner_t"] = max(0.0, g["banner_t"] - dt)

            # ----- враги -----
            for en in g["enemies"]:
                st = ENEMY_STATS[en["kind"]]
                if en["kind"] == "boss":
                    st = dict(st, **BOSS_VARIANTS.get(en.get("btype", "guardian"),
                                                      {}))
                if en["kind"] == "mirage_clone":
                    en["life"] -= dt
                    if en["life"] <= 0:
                        en["dead"] = True
                    continue
                if en["kind"] == "boss" and en["hp"] <= en["max_hp"] * 0.5 \
                        and not en.get("ph2"):
                    en["ph2"] = True
                    g["banner"], g["banner_t"] = "БОСС: ФАЗА 2!", 2.5
                    g["shake"] = 8.0
                ex, ey = en["x"], en["y"]
                d = math.hypot(g["px"] - ex, g["py"] - ey)
                if d < 11 and los(grid, ex, ey, g["px"], g["py"]):
                    en["alert"] = True
                if en["alert"]:
                    tx = (g["px"] - ex) / (d or 1)
                    ty = (g["py"] - ey) / (d or 1)
                    sp = st["speed"] * en.get("spd_mul", 1.0) \
                        * g.get("smul", 1.0) \
                        * (0.75 if g.get("event") == "slow" else 1.0)
                    btype = en.get("btype", "guardian")
                    if en.get("dash", 0.0) > 0:          # рывок охотника
                        en["dash"] -= dt
                        sp *= 2.4
                    elif en["kind"] == "boss" and \
                            (btype == "hunter" or
                             (btype == "guardian" and en.get("ph2"))):
                        en["dash_t"] -= dt
                        if en["dash_t"] <= 0 and 1.0 < d < 9:
                            en["dash_t"], en["dash"] = 2.2, 0.45
                            sp *= 2.4
                    if en["kind"] == "sniper" and d < 4.5:
                        tx, ty = -tx, -ty            # снайпер держит дистанцию
                    if en["kind"] == "phantom":
                        en["ph_t"] -= dt
                        if en["ph_t"] <= 0:
                            en["phased"] = not en.get("phased", False)
                            en["ph_t"] = 1.2 if en["phased"] else \
                                random.uniform(2.2, 3.2)
                    if en["kind"] == "spitter":
                        if d < 4.0:
                            tx, ty = -tx, -ty        # держит дистанцию
                        en["shoot_t"] -= dt
                        if en["shoot_t"] <= 0 and 3.0 < d < 9:
                            en["shoot_t"] = random.uniform(2.2, 3.2)
                            g.setdefault("bullets", []).append(
                                {"x": ex, "y": ey, "vx": tx * 3.0,
                                 "vy": ty * 3.0,
                                 "dmg": st["dmg"], "acid": True, "life": 0.9})
                            snd["eshoot"].play()
                    if d > 0.55:
                        nx2, ny2 = ex + tx * sp * dt, ey + ty * sp * dt
                        if en.get("phased"):
                            en["x"], en["y"] = nx2, ny2   # сквозь стены
                        elif walkable(grid, nx2, ey, st["r"]):
                            en["x"] = nx2
                        elif walkable(grid, en["x"], ny2, st["r"]):
                            en["y"] = ny2
                    if en["kind"] == "kamikaze":
                        # камикадзе взрывается при контакте
                        if d < 0.7:
                            en["dead"] = True
                            hurtPlayer(st["dmg"] * en.get("dmg_mul", 1.0)
                                       * g.get("dmul", 1.0))
                            spawn_sparks(ex, ey, (255, 150, 40), 24)
                            g["shake"] = 8.0
                            snd["hit"].play()
                    elif en["kind"] in ("shooter", "sniper", "boss"):
                        en["shoot_t"] -= dt
                        if en["shoot_t"] <= 0 and d < 10:
                            if en["kind"] == "shooter":
                                en["shoot_t"] = random.uniform(1.8, 2.6)
                                sp2 = 3.6
                                dmg = st["dmg"] * en.get("dmg_mul", 1.0) \
                                    * g.get("dmul", 1.0)
                            elif en["kind"] == "sniper":
                                en["shoot_t"] = random.uniform(2.5, 3.5)
                                sp2 = 6.0                     # быстрый выстрел
                                dmg = st["dmg"] * en.get("dmg_mul", 1.0) \
                                    * g.get("dmul", 1.0)
                            elif btype == "hunter":
                                en["shoot_t"] = random.uniform(1.2, 1.7)
                                base = math.atan2(ty, tx)
                                offs = (-0.28, 0.0, 0.28)
                                if en.get("ph2"):
                                    offs = (-0.56, -0.28, 0.0, 0.28, 0.56)
                                for off in offs:
                                    a = base + off
                                    g.setdefault("bullets", []).append(
                                        {"x": ex, "y": ey, "vx": math.cos(a) * 4.6,
                                         "vy": math.sin(a) * 4.6, "dmg": 12})
                                snd["eshoot"].play()
                                continue
                            elif btype == "titan":
                                en["shoot_t"] = 2.2
                                for i in range(12 if en.get("ph2") else 8):
                                    a = i * math.pi / 4 + en.get("spin", 0.0)
                                    g.setdefault("bullets", []).append(
                                        {"x": ex, "y": ey, "vx": math.cos(a) * 3.2,
                                         "vy": math.sin(a) * 3.2, "dmg": 14})
                                en["spin"] = (en.get("spin", 0.0) + 0.35) % (2 * math.pi)
                                snd["eshoot"].play()
                                continue
                            elif btype == "mirage":
                                en["shoot_t"] = random.uniform(2.5, 3.5)
                                for _ in range(40):
                                    a = random.uniform(0, 2 * math.pi)
                                    rr = random.uniform(2.5, 5.0)
                                    tx2 = g["px"] + math.cos(a) * rr
                                    ty2 = g["py"] + math.sin(a) * rr
                                    if walkable(grid, tx2, ty2, st["r"]):
                                        en["x"], en["y"] = tx2, ty2
                                        break
                                for k in range(3):
                                    a = random.uniform(0, 2 * math.pi)
                                    g["enemies"].append({
                                        "kind": "mirage_clone", "btype": "mirage",
                                        "x": en["x"] + math.cos(a) * 0.8,
                                        "y": en["y"] + math.sin(a) * 0.8,
                                        "hp": 1, "max_hp": 1, "alert": True,
                                        "wt": 0.0, "wdx": 0.0, "wdy": 0.0,
                                        "shoot_t": 99.0, "atk_t": 0.0,
                                        "life": 2.0})
                                snd["eshoot"].play()
                                continue
                            else:
                                en["shoot_t"] = random.uniform(0.8, 1.3)
                                sp2, dmg = 4.4, st["dmg"]
                            g.setdefault("bullets", []).append(
                                {"x": ex, "y": ey, "vx": tx * sp2, "vy": ty * sp2,
                                 "dmg": dmg})
                            snd["eshoot"].play()
                    if en["kind"] not in ("shooter", "sniper", "kamikaze",
                                          "spitter"):
                        # ближний бой: ползуны, брюты и боссы
                        en["atk_t"] -= dt
                        if d < 0.62 and en["atk_t"] <= 0:
                            en["atk_t"] = 0.9
                            hurtPlayer(st["dmg"] * en.get("dmg_mul", 1.0)
                                       * g.get("dmul", 1.0))
                else:
                    en["wt"] -= dt
                    if en["wt"] <= 0:
                        en["wt"] = random.uniform(0.8, 2.0)
                        a = random.uniform(0, 2 * math.pi)
                        en["wdx"], en["wdy"] = math.cos(a) * 0.5, math.sin(a) * 0.5
                    nx2 = en["x"] + en["wdx"] * dt
                    ny2 = en["y"] + en["wdy"] * dt
                    if walkable(grid, nx2, en["y"], st["r"]):
                        en["x"] = nx2
                    else:
                        en["wdx"] = -en["wdx"]
                    if walkable(grid, en["x"], ny2, st["r"]):
                        en["y"] = ny2
                    else:
                        en["wdy"] = -en["wdy"]

            # взорванные камикадзе убираем со списка
            g["enemies"] = [en for en in g["enemies"] if not en.get("dead")]

            # ----- вражеские пули -----
            for b in g.get("bullets", []):
                b["x"] += b["vx"] * dt
                b["y"] += b["vy"] * dt
                bx, by = int(b["x"]), int(b["y"])
                hit_wall = not (0 <= by < len(grid) and 0 <= bx < len(grid[0])) \
                    or grid[by][bx] == 1
                if b.get("acid"):
                    b["life"] -= dt
                    if hit_wall or b["life"] <= 0:
                        b["dead"] = True
                        g.setdefault("puddles", []).append(
                            {"x": b["x"], "y": b["y"], "t": 4.0})
                    continue
                if hit_wall:
                    b["dead"] = True
                    continue
                if math.hypot(b["x"] - g["px"], b["y"] - g["py"]) < 0.35:
                    b["dead"] = True
                    hurtPlayer(b.get("dmg", ENEMY_STATS["shooter"]["dmg"]))
            g["bullets"] = [b for b in g.get("bullets", []) if not b.get("dead")]

            for p in g.get("puddles", []):
                p["t"] -= dt
                if p["t"] > 0 and \
                        math.hypot(p["x"] - g["px"], p["y"] - g["py"]) < 0.5:
                    hurtPlayer(10)
            g["puddles"] = [p for p in g.get("puddles", []) if p["t"] > 0]

            for m in g.get("mine_list", []):
                boom = any(math.hypot(en["x"] - m["x"], en["y"] - m["y"]) < 0.45
                           for en in g["enemies"])
                if boom:
                    m["dead"] = True
                    spawn_sparks(m["x"], m["y"], ORANGE, 24)
                    g["shake"] = 6.0
                    snd["hit"].play()
                    for en in g["enemies"]:
                        if math.hypot(en["x"] - m["x"],
                                      en["y"] - m["y"]) < 1.6:
                            en["hp"] -= 6
                    before = len(g["enemies"])
                    g["enemies"] = [e for e in g["enemies"] if e["hp"] > 0]
                    stx = data.setdefault("stats", {})
                    stx["mine_kills"] = stx.get("mine_kills", 0) + \
                        before - len(g["enemies"])
            g["mine_list"] = [m for m in g.get("mine_list", [])
                              if not m.get("dead")]

            # ----- подъём предметов -----
            boss_alive = any(en["kind"] == "boss" for en in g["enemies"])
            # портал заблокирован, пока жив босс (уровни, кратные 10)
            portal_open = g["cells_got"] >= g["cells_need"] and not boss_alive
            g["lore_t"] = max(0.0, g.get("lore_t", 0.0) - dt)
            if g.get("terminal") and g["lore_t"] <= 0 and \
                    math.hypot(g["terminal"][0] - g["px"],
                               g["terminal"][1] - g["py"]) < 0.8:
                g["lore_t"] = 6.0
                snd["pickup"].play()
            for it in list(g["cells"]):
                it["bob"] += dt
                d = math.hypot(it["x"] - g["px"], it["y"] - g["py"])
                if d < 0.55:
                    g["cells"].remove(it)
                    if it["kind"] == "cell":
                        g["cells_got"] += 1
                        g["score"] += 250
                        g["credits"] += 25          # кредиты за ячейку
                        add_xp(25)                  # опыт за ячейку (v1.2)
                        snd["pickup"].play()
                        if g["cells_got"] >= g["cells_need"]:
                            if boss_alive:
                                g["banner"], g["banner_t"] = \
                                    "ЯЧЕЙКИ СОБРАНЫ — НО БОСС ХРАНИТ ПОРТАЛ!", 3.0
                            else:
                                g["banner"], g["banner_t"] = "ПОРТАЛ ОТКРЫТ!", 2.5
                                snd["portal"].play()
                        else:
                            g["banner"] = f"ЯЧЕЙКА {g['cells_got']}/{g['cells_need']}"
                            g["banner_t"] = 1.5
                    elif it["kind"] == "health":
                        g["hp"] = min(float(g["max_hp"]), g["hp"] + 20)
                        snd["pickup"].play()
                    elif it["kind"] == "ammo":
                        g["ammo"] += 6 + 3 * data.get("perks", {}).get("ammo", 0)
                        snd["pickup"].play()
                    elif it["kind"] == "rail":
                        g["rail"] += 1
                        snd["pickup"].play()
                        g["banner"], g["banner_t"] = "РЕЛЬСОТРОН: +1", 1.5

            # ----- портал -----
            if portal_open and \
                    math.hypot(g["portal"][0] - g["px"], g["portal"][1] - g["py"]) < 0.6:
                next_level()

            # ----- частицы -----
            for pa in g["particles"]:
                pa["x"] += pa["vx"] * dt
                pa["y"] += pa["vy"] * dt
                pa["life"] -= dt
            g["particles"] = [p for p in g["particles"] if p["life"] > 0]

            # ----- посещённые клетки для миникарты -----
            pcx, pcy = int(g["px"]), int(g["py"])
            for yy in range(pcy - 4, pcy + 5):
                for xx in range(pcx - 4, pcx + 5):
                    if 0 <= yy < g["gh"] and 0 <= xx < g["gw"]:
                        g["visited"].add((xx, yy))

        # ================= отрисовка 3D-сцены =================
        if state in ("menu", "shop", "updates"):
            # фон меню — демо-камера медленно вращается по лабиринту
            demo_g["ang"] = (demo_g["ang"] + 0.22 * dt) % (2 * math.pi)
            for it in demo_g["cells"]:
                it["bob"] += dt
        rg = demo_g if state in ("menu", "shop", "updates") else g

        world = pygame.Surface((SW, SH))
        world.blit(ceil_surf, (0, 0))
        world.blit(floor_surf, (0, SH // 2))

        grid = rg["grid"]
        gh, gw = rg["gh"], rg["gw"]
        dx, dy = math.cos(rg["ang"]), math.sin(rg["ang"])
        plane_x, plane_y = -dy * FOV_PLANE, dx * FOV_PLANE
        px, py = rg["px"], rg["py"]
        zbuf = [FOG + 1.0] * SW

        # ----- пол и потолок: перспективная сетка мировых координат + туман -----
        draw_grid_floor(world, px, py, dx, dy, plane_x, plane_y)
        world.blit(floor_fog, (0, SH // 2))
        world.blit(ceil_fog, (0, 0))

        for x in range(SW):
            cam = 2.0 * x / SW - 1.0
            rdx, rdy = dx + plane_x * cam, dy + plane_y * cam
            mx, my = int(px), int(py)
            ddx = abs(1.0 / rdx) if rdx != 0 else 1e30
            ddy = abs(1.0 / rdy) if rdy != 0 else 1e30
            if rdx < 0:
                step_x, sdx = -1, (px - mx) * ddx
            else:
                step_x, sdx = 1, (mx + 1 - px) * ddx
            if rdy < 0:
                step_y, sdy = -1, (py - my) * ddy
            else:
                step_y, sdy = 1, (my + 1 - py) * ddy
            side = 0
            hit = False
            for _ in range(80):
                if sdx < sdy:
                    sdx += ddx
                    mx += step_x
                    side = 0
                else:
                    sdy += ddy
                    my += step_y
                    side = 1
                if not (0 <= my < gh and 0 <= mx < gw) or grid[my][mx] == 1:
                    hit = True
                    break
            if not hit:
                zbuf[x] = FOG + 1.0
                continue
            perp = max(0.05, (sdx - ddx) if side == 0 else (sdy - ddy))
            zbuf[x] = perp

            lh = int(SH / perp)
            y0 = SH // 2 - lh // 2
            if side == 0:
                wallx = py + perp * rdy
            else:
                wallx = px + perp * rdx
            wallx -= math.floor(wallx)
            # стабильная процедурная текстура вместо плоского «шахматного»
            # цвета: столбец берётся из текстуры по координате попадания и не
            # зависит от кадра — стены больше не плывут при движении.
            # Динамическая подсветка рёбер убрана (она и давала мерцание),
            # кромки теперь запечены в саму текстуру.
            # палитра стен меняется каждые 2 уровня — лабиринт не однообразный
            zone = (rg.get("level", 1) - 1) // 2
            tex = wall_texs[(zone + (mx + my) % 2) % len(wall_texs)]
            tx = int(wallx * 64) % 64
            col_slice = pygame.transform.scale(
                tex.subsurface((tx, 0, 1, 64)), (1, lh))
            world.blit(col_slice, (x, y0))
            # туман дальности затемняет столбец
            bright = max(0.10, 1.0 - perp / FOG)
            if side == 1:
                bright *= 0.78
            if bright < 0.98 and y0 >= 0 and y0 + lh <= SH:
                fog_col.set_alpha(int(255 * (1.0 - bright)))
                world.blit(fog_col, (x, y0), (0, 0, 1, lh))

        # ----- спрайты (биллборды) -----
        sprites = []
        for en in rg["enemies"]:
            spr_kind = en["kind"]
            if spr_kind == "boss":
                spr_kind = "boss_" + en.get("btype", "guardian")
            if en.get("phased") and int(t * 8) % 2 == 0:
                continue          # призрак мерцает в фазе
            sprites.append((en["x"], en["y"], spr_kind,
                            1.7 if en["kind"] == "boss" else 1.0, 0.0))
            if en.get("elite"):
                sprites.append((en["x"], en["y"], "elite_ring", 1.25, 0.0))
        for it in rg["cells"]:
            sprites.append((it["x"], it["y"], it["kind"], 0.7,
                            math.sin(it["bob"] * 3) * 3))
        for b in rg.get("bullets", []):
            sprites.append((b["x"], b["y"],
                            "acid" if b.get("acid") else "bullet",
                            0.35, 0.0))
        for p in rg.get("puddles", []):
            sprites.append((p["x"], p["y"], "puddle", 0.7, 0.0))
        for m in rg.get("mine_list", []):
            sprites.append((m["x"], m["y"], "mine", 0.45, 0.0))
        for dc in rg.get("decals", []):
            sprites.append((dc["x"], dc["y"], "decal", 0.5, 0.0))
        if rg.get("terminal"):
            sprites.append((rg["terminal"][0], rg["terminal"][1],
                            "terminal", 0.8, 0.0))
        # портал зелёный только когда открыт; иначе (ячейки не собраны или
        # жив босс) — красный запечатанный
        p_open = rg["cells_got"] >= rg["cells_need"] and \
            not any(en["kind"] == "boss" for en in rg["enemies"])
        sprites.append((rg["portal"][0], rg["portal"][1],
                        "portal" if p_open else "portal_locked",
                        1.3 + 0.12 * math.sin(t * 4), 0.0))

        inv_det = 1.0 / (plane_x * dy - dx * plane_y)
        for sx_, sy_, kind, size, bob in sorted(
                sprites, key=lambda s: -((s[0] - px) ** 2 + (s[1] - py) ** 2)):
            rx, ry = sx_ - px, sy_ - py
            tx = inv_det * (dy * rx - dx * ry)
            ty = inv_det * (-plane_y * rx + plane_x * ry)
            if ty <= 0.2:
                continue
            scr_x = int((SW / 2) * (1 + tx / ty))
            hgt = min(int(SH / ty * size), SH * 2)
            wdt = hgt
            if wdt < 2 or hgt < 2:
                continue
            y_top = SH // 2 - hgt // 2 + int(bob)
            x0 = scr_x - wdt // 2
            bucket = min(5, int(ty / 2.2))
            src = shaded_sprite(kind, bucket)
            scaled = pygame.transform.scale(src, (wdt, hgt))
            # ФИКС бага с невидимыми врагами: раньше координата столбца
            # считалась от исходной текстуры (48 px) и на далёких врагах
            # выходила за край уже отмасштабированной картинки — pygame
            # такой blit не рисовал, и спрайт пропадал. Теперь столбец
            # берётся напрямую из scaled (он уже ровно шириной wdt).
            for col in range(max(0, x0), min(SW, x0 + wdt)):
                if zbuf[col] > ty:
                    world.blit(scaled, (col, y_top), (col - x0, 0, 1, hgt))

        if _TEST and frame == 60:
            # автотест видимости врагов: тестовый crawler стоит прямо перед
            # игроком, поэтому его розовые пиксели обязаны быть на экране.
            # (раньше баг с blit обрезал спрайт и враг был не виден)
            vis = False
            for yy in range(0, SH, 2):
                for xx in range(0, SW, 2):
                    c = world.get_at((xx, yy))
                    if c[0] > 140 and c[2] > 110:   # розово-белые пиксели врага
                        vis = True
                        break
                if vis:
                    break
            print(f"SPRITE_CHECK: {'OK' if vis else 'FAIL'}")

        # ----- частицы -----
        for pa in rg["particles"]:
            k = max(0.0, pa["life"] * 3)
            pygame.draw.circle(world, pa["c"], (int(pa["x"]), int(pa["y"])),
                               max(1, int(2 * k)))
        # (вспышка выстрела больше не рисуется здесь — её рисует оружие
        #  поверх готового кадра, см. draw_gun)

        # ----- апскейл + тряска -----
        # сглаженный апскейл: картинка без рваных пикселей (запрос v1.3)
        if data.get("settings", {}).get("smooth"):
            big = pygame.transform.smoothscale(world, (W, H))
        else:
            big = pygame.transform.scale(world, (W, H))
        k_sh = 1.0 if data.get("settings", {}).get("shake", True) else 0.0
        shx = random.uniform(-rg["shake"], rg["shake"]) * k_sh \
            if rg["shake"] > 0.5 else 0
        shy = random.uniform(-rg["shake"], rg["shake"]) * k_sh \
            if rg["shake"] > 0.5 else 0
        view.fill(BG)
        view.blit(big, (shx, shy))

        # ----- красная вспышка урона -----
        if g["hurt_t"] > 0:
            ov = pygame.Surface((W, H), pygame.SRCALPHA)
            ov.fill((255, 20, 20, int(140 * g["hurt_t"] / 0.4)))
            view.blit(ov, (0, 0))

        # ----- виньетка (затемняет края кадра; под HUD, чтобы текст не темнел) -----
        view.blit(vig_surf, (0, 0))

        if state == "play":
            # ----- оружие и прицел поверх мира -----
            draw_gun(view, g, t)
            draw_cross(view, g)
            if g["flash_t"] > 0:
                # выстрел слегка подсвечивает всю сцену
                fl = pygame.Surface((W, H), pygame.SRCALPHA)
                fl.fill((255, 235, 170, int(26 * g["flash_t"] / 0.06)))
                view.blit(fl, (0, 0))

        # ================= HUD =================
        if state == "play":
            # панели интерфейса (рисуем на оверлее, одним блитом на экран)
            ui = pygame.Surface((W, H), pygame.SRCALPHA)
            draw_panel(ui, 12, 12, 268, 96)                    # слева: уровень/ячейки
            draw_panel(ui, 12, H - 74, 292, 62, border=(90, 220, 140))   # здоровье
            # патроны — без рамки, как в мок-концепте v1.2
            view.blit(ui, (0, 0))

            # миникарта (справа вверху) — в неоновой рамке
            msize = 156
            mpanel = pygame.Surface((msize, msize), pygame.SRCALPHA)
            mpanel.fill((6, 8, 18, 200))
            cell_px = 6
            rad = msize // cell_px // 2
            pcx, pcy = int(g["px"]), int(g["py"])
            for oy in range(-rad, rad + 1):
                for ox in range(-rad, rad + 1):
                    gx, gy = pcx + ox, pcy + oy
                    if not (0 <= gy < gh and 0 <= gx < gw):
                        continue
                    if (gx, gy) not in g["visited"]:
                        continue
                    c = (62, 78, 108) if g["grid"][gy][gx] == 1 else (14, 18, 32)
                    pygame.draw.rect(mpanel, c,
                                     ((ox + rad) * cell_px, (oy + rad) * cell_px,
                                      cell_px, cell_px))
            for en in g["enemies"]:
                if math.hypot(en["x"] - g["px"], en["y"] - g["py"]) < 9:
                    exm = int((en["x"] - g["px"] + rad) * cell_px)
                    eym = int((en["y"] - g["py"] + rad) * cell_px)
                    pygame.draw.circle(mpanel, (255, 90, 90, 90), (exm, eym), 4)
                    pygame.draw.circle(mpanel,
                                       YELLOW if en.get("elite") else RED,
                                       (exm, eym), 2)
            pxm = int((g["portal"][0] - g["px"] + rad) * cell_px)
            pym = int((g["portal"][1] - g["py"] + rad) * cell_px)
            if 0 <= pxm < msize and 0 <= pym < msize:
                if int(t * 3) % 2 == 0:
                    pygame.draw.circle(mpanel, GREEN, (pxm, pym), 3)
            else:
                ax = max(6, min(msize - 7, pxm))
                ay = max(6, min(msize - 7, pym))
                pygame.draw.circle(mpanel, (60, 200, 120, 160), (ax, ay), 3)
            for it in g["cells"]:
                if it["kind"] == "cell":
                    pygame.draw.circle(mpanel, CYAN,
                                       (int((it["x"] - g["px"] + rad) * cell_px),
                                        int((it["y"] - g["py"] + rad) * cell_px)), 2)
            pd = math.hypot(g["portal"][0] - g["px"], g["portal"][1] - g["py"])
            if pd < 14:
                pygame.draw.rect(mpanel,
                                 GREEN if (g["cells_got"] >= g["cells_need"] and
                                           not any(en["kind"] == "boss"
                                                   for en in g["enemies"]))
                                 else (110, 60, 60),
                                 (int((g["portal"][0] - g["px"] + rad) * cell_px) - 2,
                                  int((g["portal"][1] - g["py"] + rad) * cell_px) - 2, 5, 5))
            # игрок — треугольник по направлению
            cxm = cy = msize // 2
            ax = math.cos(g["ang"])
            ay = math.sin(g["ang"])
            pygame.draw.polygon(mpanel, CYAN,
                                [(cxm + ax * 5, cy + ay * 5),
                                 (cxm - ay * 3 - ax * 3, cy + ax * 3 - ay * 3),
                                 (cxm + ay * 3 - ax * 3, cy - ax * 3 - ay * 3)])
            mx0, my0 = W - msize - 14, 12
            pygame.draw.rect(mpanel, (60, 160, 190, 80),
                             pygame.Rect(mx0 - 4, my0 - 4, msize + 8, msize + 8),
                             3, border_radius=9)
            pygame.draw.rect(mpanel, (80, 230, 255, 220),
                             pygame.Rect(mx0, my0, msize, msize), 2,
                             border_radius=6)
            view.blit(mpanel, (mx0, my0))

            # левая панель: уровень и прогресс ячеек
            boss_alive = any(en["kind"] == "boss" for en in g["enemies"])
            portal_open = g["cells_got"] >= g["cells_need"] and not boss_alive
            # гексагональный бейдж — уровень игрока (визуал v1.3+)
            bpx, bpy = 42, 36
            hpts = [(bpx + math.cos(a) * 18, bpy + math.sin(a) * 18)
                    for a in [math.pi / 2 + i * math.pi / 3 for i in range(6)]]
            pygame.draw.polygon(view, (10, 22, 40), hpts)
            pygame.draw.polygon(view, CYAN, hpts, 2)
            lv = font_mid.render(str(data.get("p_level", 1)), True, CYAN)
            view.blit(lv, lv.get_rect(center=(bpx, bpy)))
            view.blit(font_mid.render(f"УРОВЕНЬ {g['level']}", True, WHITE), (70, 22))
            if portal_open:
                c = GREEN if int(t * 3) % 2 == 0 else WHITE
                view.blit(font_sml.render("ВСЕ ЯЧЕЙКИ СОБРАНЫ", True, c), (26, 50))
            elif boss_alive and g["cells_got"] >= g["cells_need"]:
                view.blit(font_sml.render("УБЕЙ БОССА — ПОРТАЛ ЗАБЛОКИРОВАН",
                                          True, RED), (26, 50))
            else:
                view.blit(font_sml.render(
                    f"ЯЧЕЙКИ: {g['cells_got']} / {g['cells_need']}", True, CYAN),
                    (26, 50))
            need = max(1, g["cells_need"])
            seg = max(6, (240 - (need - 1) * 3) // need)
            for i in range(need):
                pygame.draw.rect(view,
                                 (GREEN if portal_open else CYAN)
                                 if i < g["cells_got"] else (28, 32, 52),
                                 (26 + i * (seg + 3), 76, seg, 10), border_radius=3)
            # полоса здоровья босса (сверху по центру)
            boss = next((en for en in g["enemies"] if en["kind"] == "boss"), None)
            if boss:
                bw, bh = 340, 16
                bx0 = (W - bw) // 2
                frac = max(0.0, boss["hp"] / boss["max_hp"])
                pygame.draw.rect(view, (26, 8, 14), (bx0, 56, bw, bh),
                                 border_radius=4)
                if frac > 0:
                    pygame.draw.rect(view, (255, 60, 50),
                                     (bx0 + 2, 58, int((bw - 4) * frac),
                                      bh - 4), border_radius=3)
                pygame.draw.rect(view, (255, 130, 100), (bx0, 56, bw, bh), 2,
                                 border_radius=4)
                bt = font_sml.render(
                    f"БОСС  {max(0, boss['hp'])} / {boss['max_hp']}", True, WHITE)
                view.blit(bt, bt.get_rect(midbottom=(W // 2, 54)))
            draw_uicon(view, "score", 34, 127, 20,
                       None if _icon_color_ok("score") else DIM)
            view.blit(font_sml.render(f"Счёт: {g['score']}", True, DIM), (50, 118))
            if _icon_color_ok("coin"):
                draw_uicon(view, "coin", 33, 142, 20, None)
            else:
                draw_coin(view, 33, 142, 6)
            view.blit(font_sml.render(f"Кредиты: {g['credits']}", True, YELLOW),
                      (44, 134))

            # баннер «портал открыт» (сверху по центру)
            if portal_open:
                c = GREEN if int(t * 3) % 2 == 0 else WHITE
                txt = font_mid.render("ПОРТАЛ ОТКРЫТ — НАЙДИ ЕГО", True, c)
                view.blit(txt, txt.get_rect(center=(W // 2, 30)))

            # здоровье (слева внизу) — сегментная шкала
            hp_f = max(0.0, g["hp"] / g["max_hp"])
            hc = GREEN if hp_f > 0.5 else (YELLOW if hp_f > 0.25 else RED)
            view.blit(font_sml.render(f"HP  {int(g['hp'])} / {g['max_hp']}", True,
                                      WHITE), (26, H - 68))
            for i in range(10):
                pygame.draw.rect(view, hc if hp_f * 10 > i else (30, 34, 50),
                                 (26 + i * 27, H - 40, 24, 14), border_radius=3)
            # полоса опыта и уровень игрока (v1.2) — под шкалой HP
            pl = data.get("p_level", 1)
            xp_n = xp_need(pl)
            xf = min(1.0, data.get("p_xp", 0) / max(1, xp_n))
            view.blit(font_sml.render(f"УР. {pl}  ·  {data.get('p_xp', 0)}/{xp_n} XP",
                                      True, CYAN), (26, H - 88))
            # шкала опыта как в мок-концепте: скруглённый трек, циан-рамка, светлый филл
            pygame.draw.rect(view, (12, 30, 46), (26, H - 24, 270, 12),
                             border_radius=6)
            if xf > 0:
                pygame.draw.rect(view, (120, 240, 255),
                                 (29, H - 21, int(264 * xf), 6),
                                 border_radius=3)
            pygame.draw.rect(view, (60, 150, 190), (26, H - 24, 270, 12), 2,
                             border_radius=6)
            if g["hurt_t"] > 0:      # белая вспышка рамки при уроне
                pygame.draw.rect(view, WHITE, (22, H - 44, 280, 22), 2,
                                 border_radius=5)

            # патроны (справа внизу) — как в мок-концепте: пуля + крупная цифра
            ac = YELLOW if g["ammo"] > 5 else RED
            if g["ammo"] <= 0 and int(t * 4) % 2 == 0:
                ac = (255, 170, 170)
            view.blit(font_sml.render("ПАТРОНЫ", True, DIM), (W - 150, H - 68))
            if _icon_color_ok("ammo"):
                draw_uicon(view, "ammo", W - 190, H - 32, 42, None)
            else:
                draw_icon(view, "ammo", W - 190, H - 34)
            num = font_num.render(str(g["ammo"]), True, ac)
            view.blit(num, num.get_rect(midleft=(W - 158, H - 32)))
            # индикатор рывка (v1.4)
            dc = g.get("dash_cd", 0.0)
            dtx = font_sml.render("РЫВОК: " + ("готов" if dc <= 0 else f"{dc:.1f}с"),
                                  True, CYAN if dc <= 0 else DIM)
            view.blit(dtx, dtx.get_rect(topright=(W - 26, H - 92)))
            if rg.get("event") == "rain":
                for _ in range(60):
                    rx0 = random.randint(0, W - 2)
                    ry0 = random.randint(0, H - 15)
                    pygame.draw.line(view, (140, 180, 220, 90),
                                     (rx0, ry0), (rx0 - 3, ry0 + 14), 1)
            elif rg.get("event") == "glitch" and int(t * 10) % 3 == 0:
                for _ in range(4):
                    gy0 = random.randint(0, H - 4)
                    pygame.draw.rect(view, (random.randint(0, 200), 230, 255, 60),
                                     (0, gy0, W, random.randint(1, 4)))
            elif rg.get("event") == "blackout":
                view.blit(blk_surf, (0, 0))
            if g.get("lore_t", 0) > 0:
                lp = font_sml.render(
                    LORE[(g["level"] // 5 - 1) % len(LORE)], True, GREEN)
                view.blit(lp, lp.get_rect(center=(W // 2, H - 60)))
            rtx = font_sml.render(f"РЕЛСА: {g.get('rail', 0)}", True,
                                  CYAN if g.get("rail", 0) > 0 else DIM)
            view.blit(rtx, rtx.get_rect(topright=(W - 26, H - 112)))
            mtx = font_sml.render(f"МИНЫ: {g.get('mines', 0)}", True,
                                  ORANGE if g.get("mines", 0) > 0 else DIM)
            view.blit(mtx, mtx.get_rect(topright=(W - 26, H - 132)))
            if data.get("settings", {}).get("reload"):
                rlx = font_sml.render(
                    "ПЕРЕЗАРЯДКА…" if g.get("reloading", 0) > 0
                    else f"МАГ: {g.get('mag', 8)}/8", True, YELLOW)
                view.blit(rlx, rlx.get_rect(topright=(W - 26, H - 152)))
            if g.get("rail_fx", 0) > 0:
                g["rail_fx"] -= dt
                pygame.draw.line(view, (180, 240, 255), (0, H // 2), (W, H // 2), 3)

            # версия игры (под миникартой)
            ver = font_sml.render(f"v{VERSION}", True, (80, 80, 110))
            view.blit(ver, ver.get_rect(topright=(W - 14, my0 + msize + 8)))
            # баннер уровня — с неоновым свечением
            if g["banner_t"] > 0:
                bt = neon_text(font_big, g["banner"], YELLOW, ORANGE)
                bt.set_alpha(min(255, int(g["banner_t"] * 160)))
                view.blit(bt, bt.get_rect(center=(W // 2, H // 2 - 90)))

        # ================= оверлеи =================
        if state == "menu":
            # затемнение фона — лабиринт демо-камеры просвечивает из-под меню
            ov = pygame.Surface((W, H), pygame.SRCALPHA)
            ov.fill((4, 4, 14, 150))
            view.blit(ov, (0, 0))

            title = neon_text(font_title, "NEON LABIRINT", CYAN, MAGENTA)
            view.blit(title, title.get_rect(center=(W // 2, 86)))
            sub = font_mid.render("3D-ШУТЕР В НЕОНОВОМ ЛАБИРИНТЕ", True, MAGENTA)
            view.blit(sub, sub.get_rect(center=(W // 2, 136)))
            if _anticheat_wiped:
                warn = font_mid.render("СОХРАНЕНИЕ СТЁРТО: ОБНАРУЖЕНА ПОДДЕЛКА",
                                       True, RED)
                view.blit(warn, warn.get_rect(center=(W // 2, 162)))

            labels = ["НАЧАТЬ ИГРУ",
                      "ПРОКАЧКА",
                      f"ПОЛНЫЙ ЭКРАН: {'ВКЛ' if fs_on[0] else 'ВЫКЛ'}",
                      f"ЗВУК: {'ВКЛ' if sound_on[0] else 'ВЫКЛ'}",
                      "НАСТРОЙКИ",
                      "РЕКОРДЫ",
                      "ОБНОВЛЕНИЯ",
                      "ВЫХОД"]
            ui = pygame.Surface((W, H), pygame.SRCALPHA)
            menu_rects = []
            pw, ph = 420, 44
            for i, ln in enumerate(labels):
                x = (W - pw) // 2
                y = 170 + i * 52
                sel = (i == menu_sel)
                if sel:
                    r = draw_panel(ui, x, y, pw, ph, fill=(10, 18, 38, 230),
                                   border=(90, 235, 255))
                    # пульсирующий маркер выбора
                    mx2, my2 = x + 24, y + ph // 2
                    pulse = 0.6 + 0.4 * math.sin(t * 6)
                    mc = tuple(int(c * pulse) for c in MAGENTA)
                    pygame.draw.polygon(ui, mc,
                                        [(mx2 - 5, my2 - 7), (mx2 + 7, my2),
                                         (mx2 - 5, my2 + 7)])
                    tx = x + pw // 2 + 10
                else:
                    r = draw_panel(ui, x, y, pw, ph, fill=(8, 10, 22, 175),
                                   border=(58, 64, 96))
                    tx = x + pw // 2
                txt = font_mid.render(ln, True, WHITE if sel else (150, 156, 185))
                ui.blit(txt, txt.get_rect(center=(tx, y + ph // 2)))
                ic = ("btn_play", "btn_upgrade",
                      "fs_on" if fs_on[0] else "fs_off",
                      "snd_on" if sound_on[0] else "snd_off",
                      "settings", "records", "updates", "btn_exit")[i]
                draw_uicon(ui, ic, x + pw - 30, y + ph // 2, 30,
                           None if _icon_color_ok(ic) else
                           (CYAN if sel else (120, 126, 155)))
                menu_rects.append(r)
            view.blit(ui, (0, 0))

            # рекорд и кредиты — панели в нижних углах
            ui2 = pygame.Surface((W, H), pygame.SRCALPHA)
            draw_panel(ui2, 14, H - 66, 220, 50, border=(120, 120, 170))
            draw_panel(ui2, W - 254, H - 66, 240, 50, border=(220, 180, 70))
            view.blit(ui2, (0, 0))
            view.blit(font_sml.render("РЕКОРД", True, DIM), (30, H - 62))
            view.blit(font_mid.render(str(data["hiscore"]), True, WHITE),
                      (30, H - 44))
            draw_coin(view, W - 232, H - 41, 8)
            view.blit(font_sml.render("КРЕДИТЫ", True, DIM), (W - 216, H - 62))
            view.blit(font_mid.render(str(data["credits"]), True, YELLOW),
                      (W - 216, H - 44))

            hint = font_sml.render(
                "W/S — ходьба · A/D — вбок · мышь — обзор · пробел — выстрел",
                True, (95, 100, 130))
            view.blit(hint, hint.get_rect(center=(W // 2, H - 20)))
            ver = font_sml.render(f"v{VERSION}", True, (80, 80, 110))
            view.blit(ver, ver.get_rect(topright=(W - 14, 12)))
        elif state == "updates":
            # экран апдейт-лога (v1.3)
            ov = pygame.Surface((W, H), pygame.SRCALPHA)
            ov.fill((4, 4, 14, 210))
            view.blit(ov, (0, 0))
            title = neon_text(font_mid, "ОБНОВЛЕНИЯ", CYAN, MAGENTA)
            view.blit(title, title.get_rect(center=(W // 2, 42)))
            y = 80
            for ver, date, lines in UPDATE_LOG:
                view.blit(font_mid.render(f"v{ver}  ·  {date}", True, YELLOW),
                          (70, y))
                y += 26
                for ln in lines:
                    view.blit(font_sml.render("•  " + ln, True, (205, 211, 240)),
                              (88, y))
                    y += 19
                y += 8
            tip = font_sml.render("ESC / M — назад в меню", True, DIM)
            view.blit(tip, tip.get_rect(center=(W // 2, H - 22)))

        elif state == "perk":
            # экран выбора перка при повышении (v1.4)
            ov = pygame.Surface((W, H), pygame.SRCALPHA)
            ov.fill((4, 4, 14, 190))
            view.blit(ov, (0, 0))
            title = neon_text(font_mid, "ВЫБЕРИ ПЕРК", CYAN, MAGENTA)
            view.blit(title, title.get_rect(center=(W // 2, 100)))
            sub = font_sml.render(
                f"уровень игрока {data['p_level']} — один из трёх: "
                "1 / 2 / 3 или стрелки + Enter", True, DIM)
            view.blit(sub, sub.get_rect(center=(W // 2, 140)))
            for i, (pid, pname, pdesc) in enumerate(g["perk_offer"]):
                cx0 = 110 + i * 260
                sel = (i == g["perk_sel"])
                draw_panel(view, cx0, 190, 230, 220,
                           fill=(12, 18, 38, 230) if sel else (8, 10, 22, 200),
                           border=CYAN if sel else (58, 64, 96))
                nm = font_mid.render(pname, True, CYAN if sel else WHITE)
                view.blit(nm, nm.get_rect(center=(cx0 + 115, 245)))
                ds = font_sml.render(pdesc, True, (175, 180, 205))
                view.blit(ds, ds.get_rect(center=(cx0 + 115, 290)))
                kb = font_mid.render(f"[{i + 1}]", True, YELLOW)
                view.blit(kb, kb.get_rect(center=(cx0 + 115, 350)))
            tip = font_sml.render("A/D — выбрать, Enter / 1-3 — подтвердить",
                                  True, DIM)
            view.blit(tip, tip.get_rect(center=(W // 2, H - 40)))

        elif state == "settings":
            # экран настроек (v1.4)
            ov = pygame.Surface((W, H), pygame.SRCALPHA)
            ov.fill((4, 4, 14, 200))
            view.blit(ov, (0, 0))
            title = neon_text(font_mid, "НАСТРОЙКИ", CYAN, PURPLE)
            view.blit(title, title.get_rect(center=(W // 2, 90)))
            rows = [
                f"ЧУВСТВИТЕЛЬНОСТЬ МЫШИ: {data['settings']['sens']:.1f}x  (A/D)",
                f"ГРОМКОСТЬ: {int(data['settings']['vol'] * 100)}%  (A/D)",
                f"ТРЯСКА ЭКРАНА: {'ВКЛ' if data['settings']['shake'] else 'ВЫКЛ'}  (A/D)",
                f"СЛОЖНОСТЬ: {data['difficulty'].upper()}  (A/D)",
                f"СГЛАЖИВАНИЕ: {'ВКЛ' if data['settings']['smooth'] else 'ВЫКЛ'}  (A/D)",
                f"ПЕРЕЗАРЯДКА: {'ВКЛ' if data['settings']['reload'] else 'ВЫКЛ'}  (A/D)",
                "НАЗАД В МЕНЮ (Enter)",
            ]
            for i, ln in enumerate(rows):
                sel = (i == settings_sel)
                y0 = 132 + i * 62
                draw_panel(view, (W - 620) // 2, y0, 620, 56,
                           fill=(12, 18, 38, 230) if sel else (8, 10, 22, 200),
                           border=CYAN if sel else (58, 64, 96))
                txt = font_mid.render(ln, True, WHITE if sel else (150, 156, 185))
                view.blit(txt, txt.get_rect(center=(W // 2, y0 + 28)))
            tip = font_sml.render("W/S — строка, A/D — значение, Enter — назад",
                                  True, DIM)
            view.blit(tip, tip.get_rect(center=(W // 2, H - 40)))

        elif state == "records":
            # рекорды и достижения (v1.5)
            ov = pygame.Surface((W, H), pygame.SRCALPHA)
            ov.fill((4, 4, 14, 200))
            view.blit(ov, (0, 0))
            title = neon_text(font_mid, "РЕКОРДЫ", CYAN, MAGENTA)
            view.blit(title, title.get_rect(center=(W // 2, 56)))
            draw_panel(view, 36, 84, 380, 480, fill=(8, 10, 22, 210),
                       border=(58, 64, 96))
            draw_panel(view, 436, 84, 500, 480, fill=(8, 10, 22, 210),
                       border=(58, 64, 96))
            ht = font_sml.render("ЛУЧШИЕ ЗАБЕГИ", True, YELLOW)
            view.blit(ht, ht.get_rect(midleft=(56, 108)))
            for i, r in enumerate(data.get("runs", [])[:10]):
                t = font_sml.render(
                    f"{i + 1}.  {r['s']} очк.   ур. {r['d']}   {r['a']}%",
                    True, (175, 180, 205))
                view.blit(t, t.get_rect(midleft=(56, 134 + i * 22)))
            at = font_sml.render("ДОСТИЖЕНИЯ", True, YELLOW)
            view.blit(at, at.get_rect(midleft=(456, 108)))
            got = set(data.get("ach", []))
            for i, (aid, aname) in enumerate(ACH):
                col, row = i // 15, i % 15
                t = font_sml.render(("+ " if aid in got else "- ") + aname,
                                    True, GREEN if aid in got else (110, 116, 145))
                view.blit(t, t.get_rect(midleft=(456 + col * 245,
                                                 134 + row * 22)))
            tip = font_sml.render("Enter / M — назад", True, DIM)
            view.blit(tip, tip.get_rect(center=(W // 2, H - 22)))

        elif state == "shop":
            ov = pygame.Surface((W, H), pygame.SRCALPHA)
            ov.fill((4, 4, 14, 185))
            view.blit(ov, (0, 0))

            title = neon_text(font_title, "ПРОКАЧКА", CYAN, PURPLE)
            view.blit(title, title.get_rect(center=(W // 2, 62)))

            ui = pygame.Surface((W, H), pygame.SRCALPHA)
            # кредиты — панель справа вверху
            draw_panel(ui, W - 292, 22, 278, 52, border=(220, 180, 70))
            draw_coin(ui, W - 268, 48, 9)
            ui.blit(font_mid.render(f"КРЕДИТЫ: {data['credits']}", True, YELLOW),
                    (W - 250, 34))

            shop_rects = []
            cw, chh = 660, 64
            for i, (key, name, desc) in enumerate(UPGRADES):
                x = (W - cw) // 2
                y = 128 + i * 74
                lvl = data["upgrades"].get(key, 0)
                sel = (i == shop_sel)
                maxed = lvl >= MAX_UPGRADE
                if sel:
                    r = draw_panel(ui, x, y, cw, chh, fill=(12, 18, 38, 230),
                                   border=(90, 235, 255))
                else:
                    r = draw_panel(ui, x, y, cw, chh, fill=(8, 10, 22, 195),
                                   border=(52, 58, 88))
                # иконка прокачки в рамке
                pygame.draw.rect(ui, (16, 18, 34, 255), (x + 12, y + 10, 44, 44),
                                 border_radius=8)
                pygame.draw.rect(ui, (64, 70, 100, 255), (x + 12, y + 10, 44, 44),
                                 2, border_radius=8)
                draw_icon(ui, key, x + 34, y + 32)
                # название и описание
                ui.blit(font_mid.render(name, True, YELLOW if sel else WHITE),
                        (x + 72, y + 8))
                ui.blit(font_sml.render(desc, True, (115, 120, 150)),
                        (x + 72, y + 38))
                # уровень прокачки — сегментная шкала
                for s in range(MAX_UPGRADE):
                    sx = x + 330 + s * 30
                    if s < lvl:
                        pygame.draw.rect(ui, (0, 190, 220, 90),
                                         (sx - 2, y + 24, 28, 16), border_radius=5)
                        pygame.draw.rect(ui, CYAN, (sx, y + 26, 24, 12),
                                         border_radius=4)
                    else:
                        pygame.draw.rect(ui, (30, 34, 54, 255),
                                         (sx, y + 26, 24, 12), border_radius=4)
                # кнопка цены
                bx, by2 = x + cw - 138, y + 15
                if maxed:
                    bcol, tcol, fill2 = PURPLE, PURPLE, (20, 14, 34, 230)
                    cost_s = "МАКС"
                else:
                    cost = upgrade_cost(lvl)
                    cost_s = str(cost)
                    if data["credits"] >= cost:
                        bcol, tcol, fill2 = GREEN, WHITE, (10, 30, 18, 230)
                    else:
                        bcol, tcol, fill2 = (150, 70, 70), (200, 120, 120), (30, 12, 12, 230)
                pygame.draw.rect(ui, fill2, (bx, by2, 122, 34), border_radius=8)
                pygame.draw.rect(ui, (*bcol, 235), (bx, by2, 122, 34), 2,
                                 border_radius=8)
                ct = font_mid.render(cost_s, True, tcol)
                ui.blit(ct, ct.get_rect(center=(bx + 61, by2 + 17)))
                # вспышка при успешной покупке
                if buy_fx[0] > 0 and buy_fx[1] == i:
                    pygame.draw.rect(ui,
                                     (255, 255, 255, int(130 * buy_fx[0] / 0.35)),
                                     (x, y, cw, chh), border_radius=10)
                shop_rects.append(r)
            view.blit(ui, (0, 0))

            hint = font_sml.render(
                "ENTER / клик — купить  ·  ESC / M — назад в меню", True, DIM)
            view.blit(hint, hint.get_rect(center=(W // 2, H - 30)))
            ver = font_sml.render(f"v{VERSION}", True, (80, 80, 110))
            view.blit(ver, ver.get_rect(bottomleft=(14, H - 30)))
        elif state == "play" and paused:
            ov = pygame.Surface((W, H), pygame.SRCALPHA)
            ov.fill((4, 4, 14, 175))
            view.blit(ov, (0, 0))
            txt = neon_text(font_big, "ПАУЗА", WHITE, CYAN)
            view.blit(txt, txt.get_rect(center=(W // 2, H // 2 - 60)))
            ui = pygame.Surface((W, H), pygame.SRCALPHA)
            draw_panel(ui, W // 2 - 230, H // 2 - 10, 460, 128,
                       border=(90, 120, 170))
            draw_panel(ui, W // 2 - 230, H // 2 + 130, 460, 64,
                       fill=(8, 10, 22, 210), border=(58, 64, 96))
            view.blit(ui, (0, 0))
            acc0 = int(100 * g["hits"] / g["shots"]) if g["shots"] else 0
            pst = font_sml.render(
                f"время {int(g['time'] // 60)}:{int(g['time'] % 60):02d}   "
                f"счёт {g['score']}   убийств {g['kills']}   точность {acc0}%",
                True, (175, 180, 205))
            view.blit(pst, pst.get_rect(center=(W // 2, H // 2 + 162)))
            for li, ln in enumerate(["Esc / P — продолжить",
                                     "M — в главное меню",
                                     "R — начать заново"]):
                t2 = font_mid.render(ln, True, (185, 195, 220))
                view.blit(t2, t2.get_rect(center=(W // 2, H // 2 + 16 + li * 34)))
        elif state == "over":
            ov = pygame.Surface((W, H), pygame.SRCALPHA)
            ov.fill((16, 4, 8, 205))
            view.blit(ov, (0, 0))
            txt = neon_text(font_big, "СИСТЕМА ПОВРЕЖДЕНА", RED, (255, 130, 70))
            view.blit(txt, txt.get_rect(center=(W // 2, 130)))
            ui = pygame.Surface((W, H), pygame.SRCALPHA)
            draw_panel(ui, W // 2 - 270, 200, 540, 210, border=(190, 70, 70))
            view.blit(ui, (0, 0))
            t2 = font_mid.render(f"Счёт:  {g['score']}", True, WHITE)
            view.blit(t2, t2.get_rect(center=(W // 2, 236)))
            t2 = font_sml.render(f"Убийств: {g['kills']}    Уровень: {g['level']}",
                                 True, (175, 180, 205))
            view.blit(t2, t2.get_rect(center=(W // 2, 274)))
            # статистика забега (v1.4)
            acc = int(100 * g["hits"] / g["shots"]) if g["shots"] else 0
            t2 = font_sml.render(
                f"Время {int(g['time'] // 60)}:{int(g['time'] % 60):02d}    "
                f"Точность {acc}%    Урон {int(g['dmg_dealt'])}    "
                f"Получено {int(g['dmg_taken'])}", True, (140, 146, 175))
            view.blit(t2, t2.get_rect(center=(W // 2, 392)))
            draw_coin(view, W // 2 - 78, 312, 7)
            t2 = font_mid.render(f"Кредиты:  {data['credits']}", True, YELLOW)
            view.blit(t2, t2.get_rect(midleft=(W // 2 - 62, 312)))
            if g["score"] >= data["hiscore"] and g["score"] > 0:
                t2 = font_mid.render("НОВЫЙ РЕКОРД!", True,
                                     YELLOW if int(t * 3) % 2 == 0 else WHITE)
            else:
                t2 = font_mid.render(f"Рекорд: {data['hiscore']}", True, DIM)
            view.blit(t2, t2.get_rect(center=(W // 2, 362)))
            t2 = font_mid.render("R — заново    Esc — в меню", True, CYAN)
            view.blit(t2, t2.get_rect(center=(W // 2, 470)))

        # ----- CRT-скан-линии: поверх всего изображения -----
        view.blit(scan_surf, (0, 0))

        if _SHOT and frame in (30, 90):
            pygame.image.save(view, f"neon_shot_{frame}.png")
        if (_UI_SHOT or _UI_SHOP or _UI_UPDATES or _UI_SET
                or _UI_REC) and frame in (40, 85):
            pygame.image.save(view, f"neon_ui_{state}_{frame}.png")

        # ----- масштабируем логическую сцену на экран (с чёрными полями) -----
        sw_, sh_ = screen.get_size()
        k = min(sw_ / W, sh_ / H)
        vw, vh = max(1, int(W * k)), max(1, int(H * k))
        screen.fill((0, 0, 0))
        screen.blit(pygame.transform.scale(view, (vw, vh)),
                    ((sw_ - vw) // 2, (sh_ - vh) // 2))

        pygame.display.flip()
        if _TEST:
            t_sum += clock.get_rawtime()
            t_cnt += 1

        # автотест: авто-выход после N кадров
        if _SMOKE and frame == _SMOKE:
            if _TEST and t_cnt:
                print(f"SMOKE: state={state} level={g['level']} score={g['score']} "
                      f"kills={g['kills']} hp={int(g['hp'])} "
                      f"avg_frame={t_sum / t_cnt:.1f}ms")
            pygame.event.post(pygame.event.Event(pygame.QUIT))

    pygame.quit()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        # любая ошибка попадает в crash.log рядом с игрой,
        # а окно не закрывается молча — так можно понять причину вылета
        import traceback
        msg = traceback.format_exc()
        print(msg)
        try:
            with open(os.path.join(data_dir(), "crash.log"), "a",
                      encoding="utf-8") as f:
                f.write(msg + "=" * 50 + "\n")
        except Exception:
            pass
        try:
            input("Игра аварийно завершилась. Нажми Enter для выхода...")
        except Exception:
            pass