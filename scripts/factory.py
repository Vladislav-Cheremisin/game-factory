#!/usr/bin/env python3
"""Factory: creates a new public game repository and seeds it.

Runs from GitHub Actions on an hourly cron. The heavy lifting is guarded by
``main()``: date window, seeded target hour, attempt counter, active cycle.

Nothing here is allowed to guess silently: every uncertain step logs a line so
the Actions log explains what happened.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from datetime import date, datetime, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
STATE_PATH = ROOT / "state.json"
TEMPLATE = ROOT / "template"

OWNER = os.environ.get("FACTORY_OWNER", "Vladislav-Cheremisin")
AUTHOR_NAME = "Vladislav Cheremisin"
AUTHOR_EMAIL = "90836517+Vladislav-Cheremisin@users.noreply.github.com"
TOKEN = (os.environ.get("FACTORY_TOKEN") or os.environ.get("GH_TOKEN") or "").strip()
DEEPSEEK_KEY = os.environ.get("DEEPSEEK_API_KEY", "").strip()

PROPAGATED_SECRETS = (
    "DEEPSEEK_API_KEY",
    "TELEGRAM_BOT_TOKEN",
    "TELEGRAM_CHAT_ID",
    "PERSONA_LAO",
)

CONCEPT_PROMPT = """Ты придумываешь концепт новой браузерной игры для портфолио разработчика.

Ограничения:
- Только браузер, без бэкенда и без платных сервисов.
- Игра должна быть понятна с первого экрана и играбельна на телефоне.
- Механика простая, но с потенциалом для 6 дней доработок.
- НЕ повторяй игры из списка ниже: ни название, ни жанр, ни механику.

Существующие игры аккаунта:
{existing}

Ответ строго JSON:
{{"slug": "короткое-латинское-имя-через-дефис", "title": "Название игры по-русски",
"genre": "жанр одним словом", "description": "одно предложение для описания репозитория",
"pitch": "2-3 предложения: суть, управление, почему залипательно",
"features": ["фича для дня 2", "фича для дня 3", "фича для дня 4",
             "фича для дня 5", "фича для дня 6", "фича для дня 7"]}}"""


def log(message: str) -> None:
    print(f"[factory] {message}", flush=True)


def run(cmd: list[str], cwd: Path | None = None, check: bool = True) -> subprocess.CompletedProcess:
    result = subprocess.run(cmd, cwd=str(cwd) if cwd else None, capture_output=True, text=True)
    if check and result.returncode != 0:
        stderr = (result.stderr or result.stdout)[-800:]
        raise RuntimeError(f"{cmd[0]} failed: {stderr}")
    return result


def gh(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    return run(["gh", *args], check=check)


def load_state() -> dict:
    return json.loads(STATE_PATH.read_text(encoding="utf-8"))


def refresh_state() -> dict:
    """Перечитать состояние из origin.

    concurrency сериализует запуски, но checkout берёт коммит из момента
    постановки в очередь — то есть состояние до пуша предыдущего запуска.
    Без этого второй запуск видит «активного цикла нет» и создаёт вторую игру.
    """
    result = run(["git", "pull", "--rebase", "--autostash", "origin", "main"], check=False)
    if result.returncode != 0:
        log(f"state refresh failed: {(result.stderr or result.stdout).strip()[:200]}")
    else:
        log("state refreshed from origin")
    return load_state()


def save_state(state: dict) -> None:
    STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def target_hour(day: str, state: dict) -> int:
    lo = int(state["window"]["fromHourUtc"])
    hi = int(state["window"]["toHourUtc"])
    digest = hashlib.sha1(f"game-factory:{day}".encode()).hexdigest()
    return lo + int(digest, 16) % (hi - lo + 1)


def cycle_complete(repo: str) -> bool:
    """Read the game repo's own state — public, so no token needed."""
    url = f"https://raw.githubusercontent.com/{OWNER}/{repo}/main/state.json"
    try:
        resp = requests.get(url, timeout=20)
        if resp.status_code != 200:
            log(f"state of {repo} is not reachable (HTTP {resp.status_code})")
            return False
        data = resp.json()
    except Exception as exc:  # noqa: BLE001
        log(f"state of {repo} unreadable: {exc}")
        return False

    total = int(data.get("cycleDaysTotal", 7))
    day = int(data.get("cycleDay", 0))
    done = bool(data.get("cycleComplete")) or day >= total
    log(f"{repo}: day {day}/{total}, complete={done}")
    return done


def existing_repos() -> list[dict]:
    out = gh("repo", "list", OWNER, "--limit", "100", "--json", "name,description").stdout
    return json.loads(out or "[]")


def pick_concept(existing: list[dict]) -> dict:
    listing = "\n".join(
        f"- {repo['name']}: {repo.get('description') or '—'}" for repo in existing
    )
    resp = requests.post(
        "https://api.deepseek.com/chat/completions",
        headers={"Authorization": f"Bearer {DEEPSEEK_KEY}", "Content-Type": "application/json"},
        json={
            "model": "deepseek-chat",
            "messages": [
                {"role": "user", "content": CONCEPT_PROMPT.format(existing=listing)}
            ],
            "temperature": 1.1,
            "max_tokens": 900,
            "response_format": {"type": "json_object"},
        },
        timeout=120,
    )
    resp.raise_for_status()
    raw = resp.json()["choices"][0]["message"]["content"]
    concept = json.loads(raw)
    log(f"concept: {concept.get('slug')} / {concept.get('title')}")
    return concept


def unique_slug(concept: dict, taken: set[str]) -> str:
    base = re.sub(r"[^a-z0-9-]+", "-", str(concept.get("slug", "")).lower()).strip("-")
    base = re.sub(r"-{2,}", "-", base) or "browser-game"
    slug = base
    counter = 2
    while slug in taken or len(slug) < 3:
        slug = f"{base}-{counter}"
        counter += 1
    return slug[:40]


def scaffold(app_dir: Path, slug: str) -> None:
    log("scaffolding vite + react + ts")
    # npx --yes убирает интерактивное подтверждение, а относительный путь —
    # единственный вариант, который create-vite стабильно понимает в CI.
    run(
        ["npx", "--yes", "create-vite@latest", "app", "--template", "react-ts"],
        cwd=app_dir.parent,
    )
    if not app_dir.exists():
        raise RuntimeError(f"create-vite did not produce {app_dir}")
    run(["npm", "install"], cwd=app_dir)
    run(["npm", "install", "zustand"], cwd=app_dir)
    prepare_project(app_dir, slug)


def prepare_project(app_dir: Path, slug: str) -> None:
    """Make the scaffold satisfy the pipeline: typecheck / test / build."""
    # GitHub Pages отдаёт проект из подкаталога /<repo>/, поэтому base обязателен.
    # Без него ассеты грузятся с /assets/... и игра показывает белый экран.
    (app_dir / "vite.config.ts").write_text(
        "import react from '@vitejs/plugin-react'\n"
        "import { defineConfig } from 'vite'\n"
        "\n"
        "export default defineConfig({\n"
        f"  base: '/{slug}/',\n"
        "  plugins: [react()],\n"
        "})\n",
        encoding="utf-8",
    )
    run(
        ["npm", "install", "-D", "vitest", "jsdom", "@testing-library/react",
         "@testing-library/jest-dom", "playwright-core"],
        cwd=app_dir,
    )

    package_path = app_dir / "package.json"
    package = json.loads(package_path.read_text(encoding="utf-8"))
    package.setdefault("scripts", {})
    package["scripts"]["typecheck"] = "tsc -b"
    package["scripts"]["test"] = "vitest run"
    package["scripts"]["build"] = "tsc -b && vite build"
    package_path.write_text(
        json.dumps(package, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    (app_dir / "vitest.config.ts").write_text(
        "import { defineConfig } from 'vitest/config';\n\n"
        "export default defineConfig({\n"
        "  test: { environment: 'jsdom', globals: true },\n"
        "});\n",
        encoding="utf-8",
    )
    (app_dir / "src" / "smoke.test.ts").write_text(
        "import { describe, expect, it } from 'vitest';\n\n"
        "describe('smoke', () => {\n"
        "  it('keeps the build sane', () => {\n"
        "    expect(1 + 1).toBe(2);\n"
        "  });\n"
        "});\n",
        encoding="utf-8",
    )
    log("project prepared: scripts typecheck/test/build, vitest, smoke test")


def copy_tree(src: Path, dst: Path) -> None:
    dst.mkdir(parents=True, exist_ok=True)
    for item in src.iterdir():
        target = dst / item.name
        if item.is_dir():
            if item.name in ("node_modules", ".git", "dist"):
                continue
            copy_tree(item, target)
        else:
            shutil.copy2(item, target)


def commit_and_push(repo_dir: Path, message: str) -> None:
    run(["git", "config", "user.name", AUTHOR_NAME], cwd=repo_dir)
    run(["git", "config", "user.email", AUTHOR_EMAIL], cwd=repo_dir)
    run(["git", "add", "-A"], cwd=repo_dir)
    run(["git", "commit", "-m", message], cwd=repo_dir)
    run(["git", "push", "-u", "origin", "HEAD:main"], cwd=repo_dir)


def set_secrets(slug: str) -> None:
    for name in PROPAGATED_SECRETS:
        value = os.environ.get(name, "").strip()
        if not value:
            log(f"secret {name} is empty, skipped")
            continue
        gh("secret", "set", name, "--repo", f"{OWNER}/{slug}", "--body", value)
        log(f"secret {name} set")


def enable_pages(slug: str) -> None:
    base = f"repos/{OWNER}/{slug}/pages"
    created = gh("api", base, "-X", "POST", "-f", "build_type=workflow", check=False)
    if created.returncode == 0:
        log("pages enabled")
        return
    log(f"pages POST failed, trying PUT: {created.stderr.strip()[:200]}")
    gh("api", base, "-X", "PUT", "-f", "build_type=workflow", check=False)


def create_game(state: dict, concept: dict, slug: str) -> None:
    description = str(concept.get("description") or "")[:300]
    gh("repo", "create", f"{OWNER}/{slug}", "--public", "--description", description)
    log(f"repository {OWNER}/{slug} created")

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        app_dir = tmp_path / "app"
        repo_dir = tmp_path / "repo"

        scaffold(app_dir, slug)

        shutil.copytree(app_dir, repo_dir)
        copy_tree(TEMPLATE, repo_dir)

        state_file = repo_dir / "state.json"
        meta = json.loads(state_file.read_text(encoding="utf-8"))
        meta.update(
            {
                "cycleDay": 0,
                "cycleDaysTotal": 7,
                "cycleComplete": False,
                "repo": slug,
                "title": concept.get("title"),
                "genre": concept.get("genre"),
                "pitch": concept.get("pitch"),
                "features": concept.get("features", []),
                "createdAt": date.today().isoformat(),
                "lastRunDate": "",
                "attempts": {"date": "", "count": 0},
                "history": [],
            }
        )
        state_file.write_text(
            json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

        readme = repo_dir / "README.md"
        readme.write_text(
            f"# {concept.get('title') or slug}\n\n"
            f"{concept.get('pitch') or description}\n\n"
            "Игра разрабатывается и дорабатывается автоматически.\n"
            f"Демо: https://{OWNER.lower()}.github.io/{slug}/\n",
            encoding="utf-8",
        )

        run(["git", "init", "-b", "main"], cwd=repo_dir)
        run(
            ["git", "remote", "add", "origin", f"https://github.com/{OWNER}/{slug}.git"],
            cwd=repo_dir,
        )
        commit_and_push(repo_dir, "chore: scaffold game project")

    set_secrets(slug)
    enable_pages(slug)

    state["repos"].append(
        {
            "name": slug,
            "title": concept.get("title"),
            "genre": concept.get("genre"),
            "url": f"https://github.com/{OWNER}/{slug}",
            "pagesUrl": f"https://{OWNER.lower()}.github.io/{slug}/",
            "createdAt": date.today().isoformat(),
        }
    )
    state["activeRepo"] = slug
    state["activeSince"] = date.today().isoformat()
    save_state(state)
    log(f"cycle started: {slug}")

    # Первый день игры стартует сразу, не дожидаясь следующего часа.
    ping_game(slug)


def ping_game(repo: str) -> None:
    """Игровой репозиторий тоже не может полагаться на schedule.

    Фабрика уже просыпается каждый час, поэтому она же и будит daily.yml
    активной игры. Внутри у игры свой guard, так что лишние пинги стоят секунды.
    """
    result = gh("workflow", "run", "daily.yml", "--repo", f"{OWNER}/{repo}", check=False)
    if result.returncode == 0:
        log(f"pinged {repo}/daily.yml")
    else:
        log(f"ping {repo} failed: {(result.stderr or result.stdout).strip()[:200]}")


def main() -> int:
    state = refresh_state()
    today = date.today().isoformat()

    if not TOKEN:
        log("FACTORY_TOKEN is missing, nothing to do")
        return 0
    if not DEEPSEEK_KEY:
        log("DEEPSEEK_API_KEY is missing, nothing to do")
        return 0

    # Активный цикл важнее создания нового: пока игра идёт, мы её будим.
    active = state.get("activeRepo")
    if active:
        if not cycle_complete(active):
            ping_game(active)
            return 0
        log(f"cycle {active} finished")
        state["activeRepo"] = None
        save_state(state)

    if today < state.get("startDate", today):
        log(f"before start date {state.get('startDate')}")
        return 0

    if state.get("mode") == "maintenance_only":
        log("maintenance_only: creation is disabled")
        return 0

    attempts = state.get("attempts") or {}
    if attempts.get("date") != today:
        attempts = {"date": today, "count": 0}
        state["attempts"] = attempts
    if int(attempts.get("count", 0)) >= 3:
        log("daily attempt limit reached")
        return 0

    hour = datetime.now(timezone.utc).hour
    if hour < target_hour(today, state):
        log(f"waiting for hour {target_hour(today, state)} UTC, now {hour}")
        return 0

    existing = existing_repos()
    concept = pick_concept(existing)
    taken = {repo["name"].lower() for repo in existing}
    slug = unique_slug(concept, taken)

    attempts["count"] = int(attempts.get("count", 0)) + 1
    state["attempts"] = attempts
    save_state(state)

    create_game(state, concept, slug)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
