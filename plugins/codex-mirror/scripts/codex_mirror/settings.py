#!/usr/bin/env python3
"""Файл настроек зеркала `settings.json`: необязателен; испорченное поле заменяется умолчанием и строкой человеку."""
from dataclasses import dataclass, field
import json
from pathlib import Path

from codex_mirror import platform

FILE_NAME = "settings.json"


@dataclass
class Settings:
    always_projects: list[Path] = field(default_factory=list)  # проекты, которые зеркалятся всегда
    conflict_report: str = "chat"         # "chat" или команда, которой уходят строки о правке с двух сторон
    codex_model: str | None = None        # модель помощников Codex; нет — ключа `model` в помощниках нет
    adapter_policy: Path | None = None    # личная политика переходника проверок (стадия Б)
    problems: list[str] = field(default_factory=list)  # строки о неверных полях


def _path(text: str) -> Path:
    path = Path(text)
    if path.parts and path.parts[0] == "~":
        return platform.home().joinpath(*path.parts[1:])
    return path


def load(config_dir: Path) -> Settings:
    """Прочитать `config_dir/settings.json`. Нет файла — умолчания без строк."""
    path = config_dir / FILE_NAME
    result = Settings()

    def problem(what: str) -> None:
        result.problems.append(f"файл настроек {path}: {what}")

    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return result
    except (OSError, UnicodeDecodeError) as error:
        problem(f"не читается ({error}) — беру умолчания")
        return result
    try:
        data = json.loads(text)
    except ValueError as error:
        problem(f"не JSON ({error}) — беру умолчания")
        return result
    if not isinstance(data, dict):
        problem("ожидался объект {…} — беру умолчания")
        return result

    if "always_projects" in data:
        value = data["always_projects"]
        if isinstance(value, list) and all(isinstance(item, str) and item.strip() for item in value):
            result.always_projects = [_path(item) for item in value]
        else:
            problem("always_projects должен быть списком путей-строк — поле не учтено")
    if "conflict_report" in data:
        value = data["conflict_report"]
        if isinstance(value, str) and value.strip():
            result.conflict_report = value.strip()
        else:
            problem('conflict_report должен быть "chat" или командой-строкой — сообщаю в чат')
    if "codex_model" in data:
        value = data["codex_model"]
        if value is None or (isinstance(value, str) and value.strip()):
            result.codex_model = value.strip() if value else None
        else:
            problem("codex_model должен быть строкой — модель помощникам не пишу")
    if "adapter_policy" in data:
        value = data["adapter_policy"]
        if value is None or (isinstance(value, str) and value.strip()):
            result.adapter_policy = _path(value) if value else None
        else:
            problem("adapter_policy должен быть путём-строкой — переходник работает без политики")
    return result
