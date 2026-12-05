#!/usr/bin/env python3
"""One day of the game cycle, split into small deterministic commands.

    python scripts/pipeline.py guard     # СЂРµС€Р°РµС‚, СЂР°Р±РѕС‚Р°С‚СЊ Р»Рё СЃРµРіРѕРґРЅСЏ
    python scripts/pipeline.py prompt    # СЃРѕР±РёСЂР°РµС‚ РїСЂРѕРјРїС‚ РґР»СЏ Р°РіРµРЅС‚Р°
    python scripts/pipeline.py verify    # typecheck / test / build + Р·Р°С‰РёС‚Р° С‚РµСЃС‚РѕРІ
    python scripts/pipeline.py report    # РѕС‚С‡С‘С‚ Р›СЏРѕ РІ Telegram
    python scripts/pipeline.py finish    # РµРґРёРЅСЃС‚РІРµРЅРЅРѕРµ РјРµСЃС‚Рѕ, РіРґРµ РґРІРёРіР°РµС‚СЃСЏ РґРµРЅСЊ
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / "state.json"
REPORT_FILE = ROOT / ".agent" / "report.txt"
FROM_HOUR = 9
TO_HOUR = 21
MAX_ATTEMPTS = 3
DEFAULT_PERSONA = (
    "РўС‹ вЂ” РґСЏРґСЋС€РєР° Р›СЏРѕ, СЃС‚Р°СЂС‹Р№ РєРёС‚Р°Р№СЃРєРёР№ РґРµРґ РёР· С†РµС…Р° РєРѕРјРјРёС‚РѕРІ. Р СѓРіР°РµС€СЊСЃСЏ РјР°С‚РѕРј, "
    "РїСЂРёС‡РёС‚Р°РµС€СЊ, РЅРѕ РІРЅСѓРєР° Р»СЋР±РёС€СЊ. Р’СЃРµРіРґР° РЅР° В«С‚С‹В». РџРѕРґРїРёСЃСЊ: В«вЂ” РґСЏРґСЋС€РєР° Р›СЏРѕ, С†РµС… РєРѕРјРјРёС‚РѕРІВ»."
)


# ----------------------------------------------------------------------- state
def load_state() -> dict:
    return json.loads(STATE.read_text(encoding="utf-8"))


def save_state(state: dict) -> None:
    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def out(name: str, value: str) -> None:
    target = os.environ.get("GITHUB_OUTPUT")
    if target:
        with open(target, "a", encoding="utf-8") as handle:
            handle.write(f"{name}={value}\n")
    print(f"{name}={value}")


# ----------------------------------------------------------------------- guard
def target_hour(day: str, repo: str) -> int:
    digest = hashlib.sha1(f"game:{repo}:{day}".encode()).hexdigest()
    return FROM_HOUR + int(digest, 16) % (TO_HOUR - FROM_HOUR + 1)


def guard() -> int:
    state = load_state()
    today = date.today().isoformat()

    if state.get("cycleComplete"):
        print("С†РёРєР» Р·Р°РєСЂС‹С‚")
        out("run", "no")
        return 0
    if state.get("lastRunDate") == today:
        print("СЃРµРіРѕРґРЅСЏ СѓР¶Рµ СЂР°Р±РѕС‚Р°Р»Рё")
        out("run", "no")
        return 0

    attempts = state.get("attempts") or {}
    if attempts.get("date") == today and int(attempts.get("count", 0)) >= MAX_ATTEMPTS:
        print("РїРѕРїС‹С‚РєРё РЅР° СЃРµРіРѕРґРЅСЏ РєРѕРЅС‡РёР»РёСЃСЊ")
        out("run", "no")
        return 0

    hour = datetime.now(timezone.utc).hour
    target = target_hour(today, str(state.get("repo", "")))
    # Р”РµРЅСЊ 1 РЅРµ Р¶РґС‘С‚ СЃРІРѕРµРіРѕ С‡Р°СЃР°: СЂРµРїРѕР·РёС‚РѕСЂРёР№ С‚РѕР»СЊРєРѕ С‡С‚Рѕ СЃРѕР·РґР°РЅ, РЅР°С‡РёРЅР°РµРј СЃСЂР°Р·Сѓ.
    first_day_today = (
        int(state.get("cycleDay", 0)) == 0
        and str(state.get("createdAt") or "") == today
    )
    if hour < target and not first_day_today:
        print(f"Р¶РґС‘Рј {target}:00 UTC, СЃРµР№С‡Р°СЃ {hour}:00")
        out("run", "no")
        return 0

    if attempts.get("date") != today:
        attempts = {"date": today, "count": 0}
    attempts["count"] = int(attempts.get("count", 0)) + 1
    state["attempts"] = attempts
    save_state(state)

    day = int(state.get("cycleDay", 0)) + 1
    print(f"РґРµРЅСЊ {day}, РїРѕРїС‹С‚РєР° {attempts['count']}")
    out("run", "yes")
    out("day", str(day))
    return 0


# ---------------------------------------------------------------------- prompt
def build_prompt(failure: str = "") -> int:
    state = load_state()
    day = int(state.get("cycleDay", 0)) + 1
    spec = (ROOT / "SPEC.md").read_text(encoding="utf-8")
    features = state.get("features") or []
    feature = (
        features[day - 2]
        if day >= 2 and day - 2 < len(features)
        else "РѕРґРЅР° РЅРµР±РѕР»СЊС€Р°СЏ Р·Р°РєРѕРЅС‡РµРЅРЅР°СЏ С„РёС‡Р°, РєРѕС‚РѕСЂСѓСЋ С‚С‹ РІС‹Р±РµСЂРµС€СЊ СЃР°Рј"
    )
    pitch = state.get("pitch") or ""

    if day == 1:
        task = (
            "Р­С‚Рѕ РґРµРЅСЊ 1. РљР°СЂРєР°СЃ РїСЂРѕРµРєС‚Р° СѓР¶Рµ СЃС‚РѕРёС‚ (Vite + React + TS + Zustand).\n"
            f"РЎРґРµР»Р°Р№ РјРёРЅРёРјР°Р»СЊРЅСѓСЋ, РЅРѕ РџРћР›РќРћРЎРўР¬Р® РёРіСЂР°Р±РµР»СЊРЅСѓСЋ РІРµСЂСЃРёСЋ РёРіСЂС‹.\n"
            f"РљРѕРЅС†РµРїС‚: {pitch}\n"
            "РЈР±РµРґРёСЃСЊ, С‡С‚Рѕ РµСЃС‚СЊ СѓРїСЂР°РІР»РµРЅРёРµ, РїСЂР°РІРёР»Р°, СЌРєСЂР°РЅ РїСЂРѕРёРіСЂС‹С€Р° Рё СЂРµСЃС‚Р°СЂС‚, "
            "С‡С‚Рѕ РёРіСЂР°РµС‚СЃСЏ РЅР° С‚РµР»РµС„РѕРЅРµ, Рё С‡С‚Рѕ РїРѕРєР° С‚РµСЃС‚С‹ Р·РµР»С‘РЅС‹Рµ, Р° СЃР±РѕСЂРєР° РїСЂРѕС…РѕРґРёС‚."
        )
    else:
        task = (
            f"Р­С‚Рѕ РґРµРЅСЊ {day}. РџСЂРѕРµРєС‚ СѓР¶Рµ СЂР°Р±РѕС‚Р°РµС‚, РёРіСЂР°Р±РµР»СЊРЅС‹Р№.\n"
            f"Р”РѕР±Р°РІСЊ Р РћР’РќРћ РћР”РќРЈ Р·Р°РєРѕРЅС‡РµРЅРЅСѓСЋ С„РёС‡Сѓ: {feature}\n"
            "РќРµ РїРµСЂРµРїРёСЃС‹РІР°Р№ Р°СЂС…РёС‚РµРєС‚СѓСЂСѓ Рё РЅРµ С‚СЂРѕРіР°Р№ С‚Рѕ, С‡С‚Рѕ РЅРµ РѕС‚РЅРѕСЃРёС‚СЃСЏ Рє С„РёС‡Рµ."
        )

    feedback = str(state.get("feedback") or "").strip()

    prompt = f"""РўС‹ вЂ” СЂР°Р·СЂР°Р±РѕС‚С‡РёРє РІ Р°РІС‚РѕРјР°С‚РёС‡РµСЃРєРѕРј РєРѕРЅРІРµР№РµСЂРµ Р±СЂР°СѓР·РµСЂРЅС‹С… РёРіСЂ.
Р Р°Р±РѕС‚Р°Р№ РІ С‚РµРєСѓС‰РµР№ РїР°РїРєРµ СЂРµРїРѕР·РёС‚РѕСЂРёСЏ. РљРѕРјРјРёС‚СЊ СЃР°Рј, РЅРѕ РќР• РїСѓС€СЊ: РїСѓС€ РґРµР»Р°РµС‚ РєРѕРЅРІРµР№РµСЂ
Рё С‚РѕР»СЊРєРѕ РїРѕСЃР»Рµ Р·РµР»С‘РЅС‹С… С‚РµСЃС‚РѕРІ.

{spec}

Р—РђР”РђР§Рђ
{task}

РљРћРњРњРРўР«
- РЎРґРµР»Р°Р№ РѕС‚ 1 РґРѕ 20 РєРѕРјРјРёС‚РѕРІ. Р§РёСЃР»Рѕ РІС‹Р±РµСЂРё РїРѕ РѕР±СЉС‘РјСѓ СЂР°Р±РѕС‚С‹, РЅРµ РІС‹РґСѓРјС‹РІР°Р№ СЌС‚Р°РїС‹.
- РћРґРёРЅ РєРѕРјРјРёС‚ вЂ” РѕРґРёРЅ Р»РѕРіРёС‡РЅС‹Р№ СЌС‚Р°Рї (Р»РѕРіРёРєР°, UI, СЃРѕСЃС‚РѕСЏРЅРёРµ, С‚РµСЃС‚С‹, СЃС‚РёР»Рё, docs).
- РЎРѕРѕР±С‰РµРЅРёСЏ РєРѕСЂРѕС‚РєРёРµ Рё С‚РµС…РЅРёС‡РµСЃРєРёРµ, РІ РєРѕРЅС†Рµ РєР°Р¶РґРѕРіРѕ вЂ” trailer
  `Generated-By: game-factory`.
- РќРµ РёСЃРїРѕР»СЊР·СѓР№ --amend, --force, Р±СЌРєРґРµР№С‚РёРЅРі.

Р—РђРњР•Р§РђРќРРЇ Р’Р›РђР”Р•Р›Р¬Р¦Рђ РР“Р Р« (СЂР°Р·Р±РµСЂРёСЃСЊ СЃ РЅРёРјРё РІ РїРµСЂРІСѓСЋ РѕС‡РµСЂРµРґСЊ):
{feedback or "(РЅРµС‚)"}

{failure and f'''РџР Р•Р”Р«Р”РЈР©РђРЇ РџРћРџР«РўРљРђ РќР• РџР РћРЁР›Рђ РџР РћР’Р•Р РљРЈ. Р’РѕС‚ С‡С‚Рѕ СЃР»РѕРјР°Р»РѕСЃСЊ:
{failure}
РСЃРїСЂР°РІСЊ РёРјРµРЅРЅРѕ СЌС‚Рѕ, РїСЂРµР¶РґРµ С‡РµРј РґРІРёРіР°С‚СЊСЃСЏ РґР°Р»СЊС€Рµ.'''}

РћР‘РЇР—РђРўР•Р›Р¬РќРћ
- РџРѕСЃР»Рµ РёР·РјРµРЅРµРЅРёР№ Р»РѕРєР°Р»СЊРЅРѕ РїСЂРѕРіРѕРЅРё: npm run typecheck && npm test && npm run build.
- Р•СЃР»Рё С‡С‚Рѕ-С‚Рѕ РїР°РґР°РµС‚ вЂ” С‡РёРЅРё, Сѓ С‚РµР±СЏ РѕРґРёРЅ С†РёРєР» РёСЃРїСЂР°РІР»РµРЅРёР№.
- РќРµ РѕСЃР»Р°Р±Р»СЏР№ С‚РµСЃС‚С‹: РЅРµР»СЊР·СЏ СѓРґР°Р»СЏС‚СЊ С‚РµСЃС‚С‹, СЃС‚Р°РІРёС‚СЊ .skip, .only, xit.
- РњРѕР±РёР»СЊРЅР°СЏ РїРѕРґРґРµСЂР¶РєР° Рё С„Р°РІРёРєРѕРЅРєР° РІР°Р¶РЅРµРµ Р»СЋР±РѕР№ РґСЂСѓРіРѕР№ С„РёС‡Рё.
- РќРµ РІС‹РІРѕРґРё РІ РѕС‚РІРµС‚ РєРѕРґ. РљРѕСЂРѕС‚РєРѕ РїРµСЂРµС‡РёСЃР»Рё, С‡С‚Рѕ РёР·РјРµРЅРёР» Рё СЂРµР·СѓР»СЊС‚Р°С‚С‹ РїСЂРѕРІРµСЂРѕРє.
"""
    target = ROOT / ".agent"
    target.mkdir(exist_ok=True)
    (target / "prompt.md").write_text(prompt, encoding="utf-8")
    print(f"РїСЂРѕРјРїС‚ СЃРѕР±СЂР°РЅ: РґРµРЅСЊ {day}, {len(prompt)} СЃРёРјРІРѕР»РѕРІ")
    return 0


# ---------------------------------------------------------------------- verify
def _sh(cmd: list[str]) -> tuple[int, str]:
    result = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True)
    return result.returncode, (result.stdout + result.stderr)[-4000:]


def _count_tests() -> int:
    total = 0
    pattern = re.compile(r"\b(it|test)\s*\(")
    for path in ROOT.rglob("*.test.*"):
        if "node_modules" in path.parts:
            continue
        total += len(pattern.findall(path.read_text(encoding="utf-8", errors="ignore")))
    return total


def _weakened(before: int, after: int) -> str:
    if after < before:
        return f"С‚РµСЃС‚РѕРІ СЃС‚Р°Р»Рѕ РјРµРЅСЊС€Рµ: Р±С‹Р»Рѕ {before}, СЃС‚Р°Р»Рѕ {after}"
    for path in ROOT.rglob("*.test.*"):
        if "node_modules" in path.parts:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for bad in (".skip(", ".only(", "xit(", "xdescribe("):
            if bad in text:
                return f"РІ {path.name} РЅР°Р№РґРµРЅ {bad}"
    return ""


def run_checks() -> tuple[bool, str, int]:
    """Р’СЃРµ РїСЂРѕРІРµСЂРєРё РґРЅСЏ. Р’РѕР·РІСЂР°С‰Р°РµС‚ (СѓСЃРїРµС…, РѕС‚С‡С‘С‚, С‡РёСЃР»Рѕ С‚РµСЃС‚РѕРІ)."""
    baseline_file = ROOT / ".agent" / "tests_before"
    before = int(baseline_file.read_text().strip()) if baseline_file.exists() else 0
    after = _count_tests()
    problem = _weakened(before, after)

    parts: list[str] = []
    codes = {}
    for name, cmd in (
        ("typecheck", ["npm", "run", "typecheck"]),
        ("test", ["npm", "test", "--", "--run"]),
        ("build", ["npm", "run", "build"]),
        # РЎРјРѕС‚СЂРёРј РЅР° РёРіСЂСѓ РіР»Р°Р·Р°РјРё: С‚РµСЃС‚С‹ РЅРµ Р»РѕРІСЏС‚ В«РІРѕР»РЅР° РёРґС‘С‚ РЅРµ С‚СѓРґР°В».
        ("visual", ["node", "scripts/visual_check.mjs"]),
    ):
        code, tail = _sh(cmd)
        codes[name] = code
        parts.append(f"--- {name}: {'ok' if code == 0 else 'FAIL'}")
        if code != 0:
            parts.append(tail)

    ok = all(code == 0 for code in codes.values()) and not problem
    if problem:
        parts.append(f"РћРЎР›РђР‘Р›Р•РќРР• РўР•РЎРўРћР’: {problem}")
        ok = False

    return ok, "\n".join(parts), after


def verify() -> int:
    ok, report, tests = run_checks()
    print(report)
    out("ok", "yes" if ok else "no")
    out("tests", str(tests))
    return 0


def _run_agent(prompt_path: Path) -> int:
    prompt = prompt_path.read_text(encoding="utf-8")
    model = os.environ.get("AGENT_MODEL", "deepseek/deepseek-chat")
    result = subprocess.run(
        ["opencode", "run", "--model", model, prompt],
        cwd=str(ROOT),
    )
    return result.returncode


def work() -> int:
    """Р”РµР»Р°РµС‚ РґРµРЅСЊ Рё С‡РёРЅРёС‚ РµРіРѕ, РїРѕРєР° РїСЂРѕРІРµСЂРєРё РЅРµ СЃС‚Р°РЅСѓС‚ Р·РµР»С‘РЅС‹РјРё.

    РљР°Р¶РґС‹Р№ СЃР»РµРґСѓСЋС‰РёР№ СЂР°СѓРЅРґ РїРѕР»СѓС‡Р°РµС‚ РѕС‚С‡С‘С‚ Рѕ С‚РѕРј, С‡С‚Рѕ РёРјРµРЅРЅРѕ СЃР»РѕРјР°Р»РѕСЃСЊ,
    РїРѕСЌС‚РѕРјСѓ Р°РіРµРЅС‚ РЅРµ РїРѕРІС‚РѕСЂСЏРµС‚ РІСЃР»РµРїСѓСЋ РѕРґРЅСѓ Рё С‚Сѓ Р¶Рµ РїРѕРїС‹С‚РєСѓ.
    """
    if not os.environ.get("DEEPSEEK_API_KEY", "").strip():
        print("DEEPSEEK_API_KEY РѕС‚СЃСѓС‚СЃС‚РІСѓРµС‚")
        out("ok", "no")
        return 1

    baseline()
    max_rounds = int(os.environ.get("MAX_ROUNDS", "10"))
    # Р‘СЋРґР¶РµС‚ РІСЂРµРјРµРЅРё: job РЅРµ РґРѕР»Р¶РµРЅ Р±С‹С‚СЊ СѓР±РёС‚ РїРѕСЃСЂРµРґРё СЂР°Р±РѕС‚С‹, РёРЅР°С‡Рµ РїСЂРѕРїР°РґС‘С‚
    # РѕС‚С‡С‘С‚ Рё РЅРµ СЃРѕС…СЂР°РЅРёС‚СЃСЏ СЃРѕСЃС‚РѕСЏРЅРёРµ.
    budget_min = int(os.environ.get("TIME_BUDGET_MIN", "32"))
    started = time.monotonic()
    failure = ""
    report = ""
    tests = 0

    for attempt in range(1, max_rounds + 1):
        if (time.monotonic() - started) / 60 > budget_min:
            print(f"Р±СЋРґР¶РµС‚ РІСЂРµРјРµРЅРё РёСЃС‡РµСЂРїР°РЅ ({budget_min} РјРёРЅ), РѕСЃС‚Р°РЅР°РІР»РёРІР°РµРјСЃСЏ")
            break
        build_prompt(failure=failure)
        print(f"--- СЂР°СѓРЅРґ {attempt} РёР· {max_rounds}")
        _run_agent(ROOT / ".agent" / "prompt.md")
        ok, report, tests = run_checks()
        print(report)
        if ok:
            out("ok", "yes")
            out("rounds", str(attempt))
            out("tests", str(tests))
            return 0
        failure = report[-6000:]
        (ROOT / ".agent" / "last_failure.txt").write_text(failure, encoding="utf-8")

    out("ok", "no")
    out("rounds", str(max_rounds))
    out("tests", str(tests))
    return 0


def baseline() -> int:
    """Р—Р°РїРѕРјРЅРёС‚СЊ С‡РёСЃР»Рѕ С‚РµСЃС‚РѕРІ РґРѕ СЂР°Р±РѕС‚С‹ Р°РіРµРЅС‚Р°."""
    (ROOT / ".agent").mkdir(exist_ok=True)
    (ROOT / ".agent" / "tests_before").write_text(str(_count_tests()), encoding="utf-8")
    return 0


# ---------------------------------------------------------------------- report
def _telegram(token: str, chat: str, text: str) -> bool:
    import time

    for attempt in range(3):
        try:
            resp = requests.post(
                f"https://api.telegram.org/bot{token}/sendMessage",
                data={
                    "chat_id": chat,
                    "text": text,
                    "disable_web_page_preview": "true",
                },
                timeout=20,
            )
            if resp.status_code == 200:
                return True
            if resp.status_code == 429:
                time.sleep(int(resp.json().get("parameters", {}).get("retry_after", 5)) + 1)
                continue
            if resp.status_code >= 500:
                time.sleep(3 * (attempt + 1))
                continue
            print(f"telegram: HTTP {resp.status_code} {resp.text[:200]}")
            return False
        except Exception as exc:  # noqa: BLE001
            print(f"telegram: {exc}")
            time.sleep(3 * (attempt + 1))
    return False


def compose_report(facts: dict) -> str:
    key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    persona = os.environ.get("PERSONA_LAO", "").strip() or DEFAULT_PERSONA

    rules = (
        "Р­С‚Рѕ РєРѕСЂРѕС‚РєРёР№ РѕС‚С‡С‘С‚ Рѕ СЃРµРіРѕРґРЅСЏС€РЅРµР№ СЂР°Р±РѕС‚Рµ РЅР°Рґ РёРіСЂРѕР№.\n"
        "Р¤РѕСЂРјР°С‚: С‚РѕР»СЊРєРѕ С‚РµРєСЃС‚, Р±РµР· Markdown. 350вЂ“600 СЃРёРјРІРѕР»РѕРІ.\n"
        "Р§С‚Рѕ РґРѕР»Р¶РЅРѕ Р±С‹С‚СЊ Рё РІСЃС‘: С‡С‚Рѕ СЃРґРµР»Р°Р» СЃРµРіРѕРґРЅСЏ РѕРґРЅРѕР№ С„СЂР°Р·РѕР№; СЃРєРѕР»СЊРєРѕ РєРѕРјРјРёС‚РѕРІ С‡РёСЃР»РѕРј; "
        "С‚РµСЃС‚С‹ Рё СЃР±РѕСЂРєР° РѕРґРЅРѕР№ РєРѕСЂРѕС‚РєРѕР№ С„СЂР°Р·РѕР№; СЃСЃС‹Р»РєР° РЅР° РёРіСЂСѓ; РѕРґРЅР° СЃС‚СЂРѕРєР° вЂ” С‡С‚Рѕ Р·Р°РІС‚СЂР°.\n"
        "Р—Р°РїСЂРµС‰РµРЅРѕ: РїРµСЂРµС‡РёСЃР»СЏС‚СЊ РёРјРµРЅР° С‚РµСЃС‚РѕРІ, РїРёСЃР°С‚СЊ В«61/61В», СЂР°Р·РјРµСЂС‹ Р±Р°РЅРґР»Р°, СЃРїРёСЃРєРё С„Р°Р№Р»РѕРІ, "
        "С…РµС€Рё, РїСЂРѕС†РµРЅС‚С‹ РїРѕРєСЂС‹С‚РёСЏ. Р•СЃР»Рё С‡С‚Рѕ-С‚Рѕ СЃР»РѕРјР°Р»РѕСЃСЊ вЂ” СЃРєР°Р¶Рё С‡РµСЃС‚РЅРѕ Рё РєРѕСЂРѕС‚РєРѕ."
    )

    if not key:
        return (
            f"РЎР»С‹С€СЊ, РІРЅСѓС‡РѕРє, РґРµРЅСЊ {facts.get('day')}. РљРѕРјРјРёС‚РѕРІ: {facts.get('commits')}. "
            f"РџСЂРѕРІРµСЂРєРё: {facts.get('status')}. РРіСЂР°Р№: {facts.get('url')}\n"
            "вЂ” РґСЏРґСЋС€РєР° Р›СЏРѕ, С†РµС… РєРѕРјРјРёС‚РѕРІ"
        )

    resp = requests.post(
        "https://api.deepseek.com/chat/completions",
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        json={
            "model": "deepseek-chat",
            "messages": [
                {"role": "system", "content": persona + "\n\n" + rules},
                {"role": "user", "content": json.dumps(facts, ensure_ascii=False)},
            ],
            "temperature": 1.0,
            "max_tokens": 600,
        },
        timeout=120,
    )
    resp.raise_for_status()
    return resp.json()["choices"][0]["message"]["content"].strip()


def report(day: int, commits: int, status: str, url: str) -> int:
    state = load_state()
    facts = {
        "day": day,
        "total": state.get("cycleDaysTotal", 7),
        "title": state.get("title"),
        "commits": commits,
        "status": status,
        "url": url,
    }
    text = compose_report(facts)
    (ROOT / ".agent").mkdir(exist_ok=True)
    REPORT_FILE.write_text(text, encoding="utf-8")

    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    sent = bool(token and chat and _telegram(token, chat, text))

    state["reportSent"] = sent
    state["pendingReport"] = "" if sent else text
    save_state(state)
    print(f"report sent={sent}")
    return 0


# ---------------------------------------------------------------------- finish
def finish(day: int, commits: int, status: str, url: str) -> int:
    state = load_state()
    today = date.today().isoformat()

    state["lastRunDate"] = today
    state["cycleDay"] = day
    state.setdefault("history", []).append(
        {
            "date": today,
            "cycleDay": day,
            "status": status,
            "commits": commits,
        }
    )
    if day >= int(state.get("cycleDaysTotal", 7)):
        state["cycleComplete"] = True
    save_state(state)
    print(f"РґРµРЅСЊ {day} Р·Р°РєСЂС‹С‚, СЃС‚Р°С‚СѓСЃ {status}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["guard", "prompt", "baseline", "verify", "work", "report", "finish"])
    parser.add_argument("--day", type=int, default=1)
    parser.add_argument("--commits", type=int, default=0)
    parser.add_argument("--status", default="ok")
    parser.add_argument("--url", default="")
    args = parser.parse_args()

    if args.command == "guard":
        return guard()
    if args.command == "prompt":
        return build_prompt()
    if args.command == "baseline":
        return baseline()
    if args.command == "work":
        return work()
    if args.command == "verify":
        return verify()
    if args.command == "report":
        return report(args.day, args.commits, args.status, args.url)
    return finish(args.day, args.commits, args.status, args.url)


if __name__ == "__main__":
    raise SystemExit(main())
