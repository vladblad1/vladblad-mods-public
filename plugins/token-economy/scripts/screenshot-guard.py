#!/usr/bin/env python3
"""Заслон на полноэкранные скриншоты без уменьшения.

Зачем. Скриншот остаётся в переписке до конца сессии и перечитывается каждым следующим
вызовом модели. По нашему замеру за два месяца — 4342 картинки, около 945 млн единиц
расхода на перечитывание. Снимок со scale 0,5 весит вчетверо меньше; zoom — только нужный кусок.

Что отказывает: действие screenshot без scale или со scale больше 0,5 — в инструментах
computer и browser_batch расширения Chrome и встроенного браузера, в app_screenshot и
computer_batch и app_batch управления экраном. zoom, текст страницы, дерево доступности проходят.
Код 2 — отказ, текст причины уходит модели.

Проверка — tests/screenshot-guard-test.py.
"""
import json
import sys

for _stream in (sys.stdin, sys.stdout, sys.stderr):  # Windows: русский текст не должен ронять программу
    try:
        _stream.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass

MAX_SCALE = 0.5


def bad_shot(inp):
    """Действие-скриншот без уменьшения до MAX_SCALE."""
    if not isinstance(inp, dict):
        return False
    if inp.get("action") not in ("screenshot", None) and "action" in inp:
        return False
    scale = inp.get("scale")
    try:
        return scale is None or float(scale) > MAX_SCALE
    except (TypeError, ValueError):
        return True


def check(tool, inp):
    if tool.endswith("__app_screenshot"):
        return bad_shot({"action": "screenshot", **(inp or {})})
    if tool.endswith("__computer"):
        return (inp or {}).get("action") == "screenshot" and bad_shot(inp)
    if tool.endswith(("__browser_batch", "__computer_batch", "__app_batch")):
        for item in (inp or {}).get("actions", []) or []:
            if not isinstance(item, dict):
                continue
            sub = item.get("input", item)
            name = item.get("name", "")
            if name in ("computer", "") and isinstance(sub, dict) \
                    and sub.get("action") == "screenshot" and bad_shot(sub):
                return True
    return False


def main():
    try:
        data = json.load(sys.stdin)
    except Exception:
        return 0
    if check(data.get("tool_name", ""), data.get("tool_input") or {}):
        sys.stderr.write(
            "Скриншот без уменьшения отклонён: он остаётся в переписке и перечитывается каждым "
            "следующим шагом. Сначала read_page, find или get_page_text; снимок нужен — "
            "scale: 0.5 (или меньше), а мелкое место — zoom с region. "
            "Правило — навык token-saving мода token-economy.\n")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
