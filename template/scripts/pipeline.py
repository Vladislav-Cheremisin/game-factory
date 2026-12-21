#!/usr/bin/env python3
"""One day of the game cycle, split into small deterministic commands.

    python scripts/pipeline.py guard     # решает, работать ли сегодня
    python scripts/pipeline.py prompt    # собирает промпт для агента
    python scripts/pipeline.py verify    # typecheck / test / build + защита тестов
    python scripts/pipeline.py report    # отчёт Ляо в Telegram
    python scripts/pipeline.py finish    # единственное место, где двигается день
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
    "Ты — дядюшка Ляо, старый китайский дед из цеха коммитов. Ругаешься матом, "
    "причитаешь, но внука любишь. Всегда на «ты». Подпись: «— дядюшка Ляо, цех коммитов»."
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
        print("цикл закрыт")
        out("run", "no")
        return 0
    if state.get("lastRunDate") == today:
        print("сегодня уже работали")
        out("run", "no")
        return 0

    attempts = state.get("attempts") or {}
    if attempts.get("date") == today and int(attempts.get("count", 0)) >= MAX_ATTEMPTS:
        print("попытки на сегодня кончились")
        out("run", "no")
        return 0

    hour = datetime.now(timezone.utc).hour
    target = target_hour(today, str(state.get("repo", "")))
    # День 1 не ждёт своего часа: репозиторий только что создан, начинаем сразу.
    first_day_today = (
        int(state.get("cycleDay", 0)) == 0
        and str(state.get("createdAt") or "") == today
    )
    # Ручной внеплановый запуск (например, по замечаниям владельца) не ждёт часа.
    force = os.environ.get("FORCE_RUN", "").strip().lower() in ("1", "true", "yes")
    if hour < target and not first_day_today and not force:
        print(f"ждём {target}:00 UTC, сейчас {hour}:00")
        out("run", "no")
        return 0

    if attempts.get("date") != today:
        attempts = {"date": today, "count": 0}
    attempts["count"] = int(attempts.get("count", 0)) + 1
    state["attempts"] = attempts
    save_state(state)

    day = int(state.get("cycleDay", 0)) + 1
    print(f"день {day}, попытка {attempts['count']}")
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
        else "одна небольшая законченная фича, которую ты выберешь сам"
    )
    pitch = state.get("pitch") or ""

    if day == 1:
        task = (
            "Это день 1. Каркас проекта уже стоит (Vite + React + TS + Zustand).\n"
            f"Сделай минимальную, но ПОЛНОСТЬЮ играбельную версию игры.\n"
            f"Концепт: {pitch}\n"
            "Убедись, что есть управление, правила, экран проигрыша и рестарт, "
            "что играется на телефоне, и что пока тесты зелёные, а сборка проходит."
        )
    else:
        task = (
            f"Это день {day}. Проект уже работает, играбельный.\n"
            f"Добавь РОВНО ОДНУ законченную фичу: {feature}\n"
            "Не переписывай архитектуру и не трогай то, что не относится к фиче."
        )

    feedback = str(state.get("feedback") or "").strip()
    if feedback:
        # Замечания владельца важнее плановой фичи дня: в них может быть
        # несколько пунктов, и чинить нужно все, а не ровно один.
        task = (
            f"Это день {day}. Главная задача на сегодня — замечания владельца игры (ниже).\n"
            "Исправь все пункты замечаний, даже если их несколько, и добавь тесты или "
            "проверки, которые ловят эти проблемы. Не переписывай архитектуру и не трогай "
            "то, что не относится к замечаниям."
        )

    prompt = f"""Ты — разработчик в автоматическом конвейере браузерных игр.
Работай в текущей папке репозитория. Коммить сам, но НЕ пушь: пуш делает конвейер
и только после зелёных тестов.

{spec}

ЗАДАЧА
{task}

КОММИТЫ
- Сделай от 1 до 20 коммитов. Число выбери по объёму работы, не выдумывай этапы.
- Один коммит — один логичный этап (логика, UI, состояние, тесты, стили, docs).
- Сообщения короткие и технические, в конце каждого — trailer
  `Generated-By: game-factory`.
- Не используй --amend, --force, бэкдейтинг.

ЗАМЕЧАНИЯ ВЛАДЕЛЬЦА ИГРЫ (разберись с ними в первую очередь):
{feedback or "(нет)"}

{failure and f'''ПРЕДЫДУЩАЯ ПОПЫТКА НЕ ПРОШЛА ПРОВЕРКУ. Вот что сломалось:
{failure}
Исправь именно это, прежде чем двигаться дальше.'''}

ОБЯЗАТЕЛЬНО
- После изменений локально прогони: npm run typecheck && npm test && npm run build.
- Если что-то падает — чини, у тебя один цикл исправлений.
- Не ослабляй тесты: нельзя удалять тесты, ставить .skip, .only, xit.
- Мобильная поддержка и фавиконка важнее любой другой фичи.
- Не выводи в ответ код. Коротко перечисли, что изменил и результаты проверок.
"""
    target = ROOT / ".agent"
    target.mkdir(exist_ok=True)
    (target / "prompt.md").write_text(prompt, encoding="utf-8")
    print(f"промпт собран: день {day}, {len(prompt)} символов")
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
        return f"тестов стало меньше: было {before}, стало {after}"
    for path in ROOT.rglob("*.test.*"):
        if "node_modules" in path.parts:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for bad in (".skip(", ".only(", "xit(", "xdescribe("):
            if bad in text:
                return f"в {path.name} найден {bad}"
    return ""


def run_checks() -> tuple[bool, str, int]:
    """Все проверки дня. Возвращает (успех, отчёт, число тестов)."""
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
        # Смотрим на игру глазами: тесты не ловят «волна идёт не туда».
        ("visual", ["node", "scripts/visual_check.mjs"]),
    ):
        code, tail = _sh(cmd)
        codes[name] = code
        parts.append(f"--- {name}: {'ok' if code == 0 else 'FAIL'}")
        if code != 0:
            parts.append(tail)

    ok = all(code == 0 for code in codes.values()) and not problem
    if problem:
        parts.append(f"ОСЛАБЛЕНИЕ ТЕСТОВ: {problem}")
        ok = False

    return ok, "\n".join(parts), after


def verify() -> int:
    ok, report, tests = run_checks()
    print(report)
    out("ok", "yes" if ok else "no")
    out("tests", str(tests))
    return 0


def _tree_fingerprint() -> str:
    """Отпечаток рабочей копии: HEAD + все изменения + неотслеживаемые файлы."""
    digest = hashlib.sha1()
    for cmd in (
        ["git", "rev-parse", "HEAD"],
        ["git", "diff", "HEAD"],
        ["git", "status", "--porcelain"],
    ):
        result = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True)
        digest.update((result.stdout or "").encode("utf-8", errors="replace"))
    return digest.hexdigest()


def _run_agent(prompt_path: Path) -> int:
    prompt = prompt_path.read_text(encoding="utf-8")
    model = os.environ.get("AGENT_MODEL", "deepseek/deepseek-chat")
    # --auto: в CI некому подтверждать запросы разрешений (например, на /tmp),
    # иначе OpenCode молча отклоняет их, агент падает и не меняет код.
    result = subprocess.run(
        ["opencode", "run", "--auto", "--model", model, prompt],
        cwd=str(ROOT),
    )
    return result.returncode


def work() -> int:
    """Делает день и чинит его, пока проверки не станут зелёными.

    Каждый следующий раунд получает отчёт о том, что именно сломалось,
    поэтому агент не повторяет вслепую одну и ту же попытку.
    """
    if not os.environ.get("DEEPSEEK_API_KEY", "").strip():
        print("DEEPSEEK_API_KEY отсутствует")
        out("ok", "no")
        return 1

    baseline()
    max_rounds = int(os.environ.get("MAX_ROUNDS", "10"))
    # Бюджет времени: job не должен быть убит посреди работы, иначе пропадёт
    # отчёт и не сохранится состояние.
    budget_min = int(os.environ.get("TIME_BUDGET_MIN", "32"))
    started = time.monotonic()
    failure = ""
    report = ""
    tests = 0

    for attempt in range(1, max_rounds + 1):
        if (time.monotonic() - started) / 60 > budget_min:
            print(f"бюджет времени исчерпан ({budget_min} мин), останавливаемся")
            break
        build_prompt(failure=failure)
        print(f"--- раунд {attempt} из {max_rounds}")
        before = _tree_fingerprint()
        code = _run_agent(ROOT / ".agent" / "prompt.md")
        after = _tree_fingerprint()
        if after == before:
            # Агент мог упасть (например, отказ в разрешении) — зелёные тесты
            # на старом коде не должны закрывать день.
            failure = (
                f"Раунд {attempt}: агент завершился с кодом {code} и не изменил "
                "ни одного файла. Проверь доступ к инструментам и обязательно "
                "исправь замечания в коде."
            )
            print(failure)
            (ROOT / ".agent" / "last_failure.txt").write_text(failure, encoding="utf-8")
            continue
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
    """Запомнить число тестов до работы агента."""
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
        "Это короткий отчёт о сегодняшней работе над игрой.\n"
        "Формат: только текст, без Markdown. 350–600 символов.\n"
        "Обязательно скажи, ЧТО ИМЕННО изменилось сегодня: назови конкретную фичу "
        "или исправление своими словами, опираясь на список changes.\n"
        "Дальше: сколько коммитов числом; тесты и сборка одной короткой фразой; "
        "ссылка на игру; одна строка — что завтра.\n"
        "Запрещено: общие фразы вроде «улучшил геймплей» или «волна бьёт в такт» "
        "без конкретики; имена тестов, размеры бандла, списки файлов, хеши.\n"
        "Если что-то сломалось — скажи честно и коротко."
    )

    if not key:
        return (
            f"Слышь, внучок, день {facts.get('day')}. Коммитов: {facts.get('commits')}. "
            f"Проверки: {facts.get('status')}. Играй: {facts.get('url')}\n"
            "— дядюшка Ляо, цех коммитов"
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


def _recent_changes(limit: int = 12) -> list[str]:
    """Темы коммитов — чтобы отчёт называл конкретику, а не общие слова."""
    result = subprocess.run(
        ["git", "log", "--format=%s", f"-n{limit}"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
    )
    lines = [line.strip() for line in (result.stdout or "").splitlines() if line.strip()]
    return [line for line in lines if not line.startswith("state:")]


def report(day: int, commits: int, status: str, url: str) -> int:
    state = load_state()
    facts = {
        "day": day,
        "total": state.get("cycleDaysTotal", 7),
        "title": state.get("title"),
        "commits": commits,
        "status": status,
        "url": url,
        "changes": _recent_changes(),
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
    # Успешный день закрывает замечания владельца, иначе они повторяются
    # в промпте каждый следующий день.
    if status == "ok" and state.get("feedback"):
        state["feedback"] = ""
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
    print(f"день {day} закрыт, статус {status}")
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
