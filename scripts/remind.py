#!/usr/bin/env python3
"""Напоминания о сроке жизни PAT, которым фабрика создаёт репозитории.

Запускается раз в сутки. Каждое напоминание отправляется один раз — флаги
лежат в state.json, поэтому пропущенный день не приводит к спаму.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import date
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / "state.json"

REMINDERS = (
    (
        10,
        "d10",
        "<b>Слышь, внучок, беда на горизонте.</b> 🕰️\n\n"
        "Токен, которым я репозитории клепаю, истекает через 10 дней. "
        "Поменяй заранее, а не в последнюю ночь, как ты обычно.\n\n"
        "— дядюшка Ляо, цех коммитов",
    ),
    (
        5,
        "d5",
        "<b>Босс, пять дней осталось. Пять!</b> 😤\n\n"
        "Токен сдохнет — и цех встанет, ни одной игры не заведём. "
        "Иди обнови FACTORY_TOKEN, пока я тут не помер на рисовом поле.\n\n"
        "— дядюшка Ляо, цех коммитов",
    ),
    (
        0,
        "d0",
        "<b>Всё, пиздец, токен истёк.</b> 💀\n\n"
        "Репозитории больше не создаются, цех стоит, чай остыл окончательно. "
        "Обнови FACTORY_TOKEN, и я снова начну ворчать по делу.\n\n"
        "— дядюшка Ляо, цех коммитов",
    ),
)


def load_state() -> dict:
    return json.loads(STATE.read_text(encoding="utf-8"))


def save_state(state: dict) -> None:
    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def send(text: str) -> bool:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat:
        print("telegram credentials are missing")
        return False

    try:
        resp = requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            data={
                "chat_id": chat,
                "text": text,
                "parse_mode": "HTML",
                "disable_web_page_preview": "true",
            },
            timeout=20,
        )
    except Exception as exc:  # noqa: BLE001
        print(f"telegram: {exc}")
        return False

    if resp.status_code == 200:
        return True
    print(f"telegram: HTTP {resp.status_code} {resp.text[:200]}")
    return False


def main() -> int:
    state = load_state()
    raw = str(state.get("patExpiresAt") or "").strip()
    if not raw:
        print("patExpiresAt is empty, nothing to remind about")
        return 0

    try:
        expires = date.fromisoformat(raw)
    except ValueError:
        print(f"patExpiresAt is not a date: {raw}")
        return 0

    days_left = (expires - date.today()).days
    print(f"days left: {days_left}")

    flags = state.setdefault("reminders", {})
    for threshold, flag, text in REMINDERS:
        if days_left > threshold or flags.get(flag):
            continue
        if send(text):
            flags[flag] = True
            print(f"reminder {flag} sent")
        else:
            print(f"reminder {flag} failed, will retry tomorrow")

    state["reminders"] = flags
    save_state(state)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
