#!/usr/bin/env python3
"""Local, read-only audiobook progress dashboard; Python standard library only."""

import argparse
from datetime import datetime
import json
import math
import re
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit


def read_json(path):
    """A missing or being-replaced state file must not break the display."""
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def positive_number(value):
    try:
        number = float(value)
        return number if math.isfinite(number) and number >= 0 else 0.0
    except (TypeError, ValueError, OverflowError):
        return 0.0


def chapter_events(path):
    """Ignore incomplete final records during an append."""
    found = set()
    try:
        with path.open(encoding="utf-8") as stream:
            for line in stream:
                try:
                    event = json.loads(line)
                    index = event.get("index") if isinstance(event, dict) else None
                    if event.get("type") == "chapter" and type(index) is int:
                        found.add(index)
                except (ValueError, AttributeError):
                    continue
    except OSError:
        pass
    return found


def narration_estimate(root, service, sizes, completed, elapsed, current):
    """Only count finished work. An active part may have started after a long pause."""
    if len(completed) < 3 or current is None:
        return None, ""
    chars = sum(sizes[i] for i in completed)
    if not chars:
        return None, ""
    if not elapsed:
        # Recovery can restore the audio and receipts before the aggregate timer.
        seconds, counted, measured = 0.0, 0, 0
        for i in sorted(completed)[-10:]:
            receipt = read_json(root / "production" / f"clip-{i+1:02d}.json")
            duration = positive_number(receipt.get("seconds"))
            if duration and sizes[i]:
                seconds += duration
                counted += sizes[i]
                measured += 1
        if measured < 3:
            return None, ""
        elapsed = seconds * chars / counted
    now = time.time()
    seconds_per_char = elapsed / chars
    remaining = (sum(sizes) - chars) * seconds_per_char
    if not math.isfinite(remaining) or not 0 < remaining < 365 * 86400:
        return None, ""
    if service.get("status") == "running":
        started = positive_number(service.get("running_since"))
        if not started:
            try:
                started = (root / "service-state.json").stat().st_mtime
            except OSError:
                started = now
        # Never credit more than one part, even if the Mac went to sleep.
        remaining -= min(max(0, now - started), sizes[current-1] * seconds_per_char)
    remaining = max(1, remaining)
    end = datetime.fromtimestamp(now + remaining).astimezone()
    return remaining, end.strftime("%d.%m в %H:%M %Z")


def status_snapshot(root):
    service = read_json(root / "service-state.json")
    render = read_json(root / "production/render-state.json")
    plan = read_json(root / "render-plan.json")
    samples = plan.get("samples") is True
    verification = read_json(root / "production/verification-state.json")
    chapters = plan.get("chapters", [])
    if not isinstance(chapters, list):
        chapters = []
    portions = not samples and any(isinstance(ch, dict) and ch.get("continuation") is True
                                   for ch in chapters)
    headings = [str(ch.get("title") or "") for ch in chapters if isinstance(ch, dict)
                and ch.get("continuation") is not True]
    main_count = sum(bool(re.match(r"^Глава\s+\d", title, re.I)) for title in headings)
    sizes = []
    for chapter in chapters:
        spans = chapter.get("spans", []) if isinstance(chapter, dict) else []
        sizes.append(sum(len(span.get("text", "")) for span in spans
                         if isinstance(span, dict) and isinstance(span.get("text"), str)))
    total = len(chapters) or int(positive_number(render.get("expected")))
    indices = render.get("chapter_indices", [])
    if not isinstance(indices, list):
        indices = []
    completed = {index for index in indices if type(index) is int}
    completed.update(chapter_events(root / "production/events.jsonl"))
    completed = {index for index in completed if 0 <= index < total}
    done_chars = sum(sizes[index] for index in completed if index < len(sizes))
    total_chars = sum(sizes)
    raw_progress = 100 * done_chars / total_chars if total_chars else 0
    state = str(service.get("status", "preparing"))
    stage = str(service.get("stage", ""))
    finished = state == "finished"
    interrupted = state in {"interrupted", "error", "failed", "stopped", "paused", "needs-attention"}
    rendered = render.get("status") in {"book-rendered-not-audited", "rendered-not-audited", "rendered", "finished"}
    waiting = state == "waiting"
    checking = (rendered or state in {"book-rendered-not-audited", "awaiting-agent-review", "auditing"}
                or stage in {"verification", "checking", "audit", "transcribing", "проверка", "review"}
                or verification.get("stage") == "awaiting-agent-review"
                or (total_chars > 0 and len(completed) == total))
    if finished:
        label = "Готово"
    elif waiting:
        label = "Пауза"
    elif state == "needs-attention":
        label = "Нужна проверка"
    elif interrupted:
        label = "Прервано"
    elif state == "assembling":
        label = "Сборка"
    elif checking:
        label = "Проверка"
    elif not service or state in {"preparing", "starting"}:
        label = "Подготовка"
    else:
        label = "Озвучка"
    elapsed = positive_number(service.get("active_elapsed_s"))
    current = next((index + 1 for index in range(total) if index not in completed), None)
    title_index = (current - 1) if current else None
    if state == "auditing" and completed:
        title_index = max(completed)
    current_title = ""
    if title_index is not None and 0 <= title_index < len(chapters) and isinstance(chapters[title_index], dict):
        current_title = str(chapters[title_index].get("title") or "")
    eta = None
    eta_local = ""
    if samples:
        eta_label = ""
    elif waiting:
        eta_label = "Ожидание"
    elif interrupted:
        eta_label = "Работа остановлена"
    elif state == "assembling":
        eta_label = "Собираю книгу"
    elif state == "awaiting-agent-review":
        eta_label = "Ожидает проверки"
    elif portions and not finished and current and (not checking or state == "auditing"):
        eta, eta_local = narration_estimate(root, service, sizes, completed, elapsed, current)
        eta_label = "Уточняю по первым частям"
    elif finished or checking:
        eta_label = "Озвучка завершена"
    elif done_chars >= 5000 and elapsed > 0 and total_chars:
        eta = max(0, (total_chars - done_chars) * elapsed / done_chars)
    else:
        eta_label = "Уточняю по первым главам"
    if eta is not None:
        minutes = max(1, math.ceil(eta / 60))
        hours, minutes = divmod(minutes, 60)
        eta_label = f"≈ {hours} ч {minutes} мин" if hours else f"≈ {minutes} мин"
    return {
        "samples": samples,
        "portions": portions,
        "main_chapters": main_count,
        "other_sections": len(headings)-main_count,
        "current_title": current_title,
        "note": str(service.get("note") or "")[:500],
        "title": plan.get("title") if isinstance(plan.get("title"), str) else "",
        "stage": label,
        "status": state,
        "finished": finished,
        "checking": checking,
        "progress_percent": 100 if finished or (portions and total == len(completed)) else min(99.9, round(raw_progress, 1)),
        "chapters_done": len(completed),
        "chapters_total": total,
        "current_chapter": None if checking or finished or waiting or interrupted or state == "assembling" else current,
        "completed_characters": done_chars,
        "total_characters": total_chars,
        "active_elapsed_s": elapsed,
        "eta_seconds": eta,
        "eta_label": eta_label,
        "eta_local": eta_local,
        "eta_preliminary": eta is None and not (samples or finished or checking or waiting or interrupted or state == "assembling"),
        "verification_done": int(positive_number(verification.get("chapters_transcribed"))),
        "verification_total": int(positive_number(verification.get("chapters_total", total))),
        "recovery_enabled": service.get("recovery_enabled") is True,
        "error": str(service.get("error") or ("Работа остановлена. Требуется устранить ошибку перед продолжением." if state == "needs-attention" and not service.get("note") else ""))[:500],
    }


HTML = """<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Озвучка книги</title><style>
:root{color-scheme:dark;font-family:system-ui,-apple-system,BlinkMacSystemFont,sans-serif;background:#0d1119;color:#eff4fc}
*{box-sizing:border-box}body{margin:0;min-height:100vh;display:grid;place-items:center;padding:24px;background:radial-gradient(ellipse at 50% 5%,#1c2940,transparent 65%)}
main{width:min(100%,640px);background:#141c29;border:1px solid #2c394e;border-radius:28px;padding:32px;box-shadow:0 24px 90px #0005}
header{display:flex;align-items:center;justify-content:space-between;gap:14px}h1{font-size:18px;margin:0;font-weight:600}.badge{border:1px solid #426a62;border-radius:99px;padding:6px 12px;color:#a5e7cf;font-size:12px;white-space:nowrap}
nav{display:flex;gap:5px;margin:25px 0 30px;background:#0d1420;border-radius:12px;padding:5px;width:fit-content}button{font:inherit;font-size:12px;border:0;color:#a4b2c8;border-radius:9px;background:transparent;padding:8px 12px;cursor:pointer}button[aria-pressed=true]{background:#2c3d56;color:white}button:focus-visible{outline:2px solid #9ce1cb;outline-offset:3px}
.eyebrow{color:#a4b2c8;font-size:13px;margin:0 0 8px}.eta{font-size:clamp(32px,7vw,50px);font-weight:650;letter-spacing:-1.8px;line-height:1.15;margin:0}.hint{color:#93a4bd;font-size:12px;margin:12px 0 28px;line-height:1.5}
.progress-row{display:flex;justify-content:space-between;gap:16px;font-size:14px;margin-bottom:12px}.percent{color:#a5e7cf;font-variant-numeric:tabular-nums}.track{height:9px;border-radius:10px;background:#283448;overflow:hidden}.fill{height:100%;width:0;background:linear-gradient(90deg,#71b7d6,#a5e7cf);transition:width .7s;border-radius:10px}.current{color:#a4b2c8;font-size:13px;margin:14px 0 25px}
.notice{border-left:2px solid #d5b979;background:#c8a1560a;color:#d6c8a9;font-size:13px;line-height:1.6;padding:12px 15px;border-radius:0 8px 8px 0}.details{display:none;margin:22px 0 0;border-top:1px solid #2c394e;padding-top:12px}.details p{display:flex;justify-content:space-between;color:#a4b2c8;font-size:13px;gap:20px}.details strong{color:#e0e9f6;font-weight:500;text-align:right}.error{color:#f5bdba;white-space:pre-wrap;font-size:13px;line-height:1.5}.footer{font-size:11px;color:#8293ac;line-height:1.7;margin:24px 0 0}.connection{color:#edc18e;font-size:12px;min-height:17px;margin-top:10px}
main[data-view=details] .details{display:block}main[data-view=large]{width:min(100%,900px)}main[data-view=large] .eta{font-size:clamp(40px,9vw,80px)}main[data-view=large] .progress-row{font-size:20px}main[data-view=large] .track{height:14px}
main .eta.words{font-size:clamp(25px,5vw,38px);letter-spacing:-1px;text-wrap:balance}main[data-view=large] .eta.words{font-size:clamp(32px,7vw,62px)}.hint,.notice,.error{overflow-wrap:anywhere}
@media(max-width:480px){body{padding:12px}main{padding:24px 20px;border-radius:22px}header{align-items:flex-start}h1{font-size:16px}.badge{font-size:11px;padding:5px 9px}}
</style></head><body><main data-view="brief">
<header><h1 id="heading">Озвучка</h1><span class="badge" id="stage">Подготовка</span></header>
<p id="book-title" style="overflow-wrap:anywhere" hidden></p>
<p id="book-scope" class="eyebrow" hidden></p>
<nav aria-label="Вид страницы"><button data-view="brief" aria-pressed="true">Кратко</button><button data-view="details" aria-pressed="false">Подробно</button><button data-view="large" aria-pressed="false">Крупно</button></nav>
<p class="eyebrow" id="eta-title"></p><p class="eta" id="eta">—</p>
<p class="hint" id="hint"></p>
<div class="progress-row"><span id="chapters"></span><span class="percent" id="percent">0%</span></div>
<div class="track" role="progressbar" aria-label="Объём озвученного текста" aria-valuemin="0" aria-valuemax="100" aria-valuenow="0"><div class="fill"></div></div>
<p class="current" id="current">Подготовка к озвучке</p>
<div class="notice" id="notice" hidden></div>
<div class="details"><p>Объём готового текста<strong id="characters">—</strong></p><p>Активное время работы<strong id="elapsed">—</strong></p><p><span id="verification-label">Проверка</span><strong id="verification">—</strong></p><p>Как считаем<strong id="method"></strong></p></div>
<p class="error" id="error" hidden></p><p class="footer" id="footer">Book Narrator · на этом Mac</p><div class="connection" id="connection" role="status"></div>
</main><script>
const $=id=>document.getElementById(id), main=document.querySelector('main');
for(const button of document.querySelectorAll('nav button'))button.addEventListener('click',()=>{main.dataset.view=button.dataset.view;for(const item of document.querySelectorAll('nav button'))item.setAttribute('aria-pressed',String(item===button));});
const fmt=new Intl.NumberFormat('ru-RU');
function paint(s){
 const units=s.samples?'проб':s.portions?'частей':'глав';
 const waiting=s.status==='waiting', stopped=s.stage==='Прервано'||s.status==='needs-attention';
 const assembling=s.status==='assembling', review=s.status==='awaiting-agent-review';
 const auditing=s.status==='auditing';
 $('heading').textContent=document.querySelector('title').textContent=s.samples?'Сравнение голосов':'Озвучка книги';
 $('book-title').textContent=s.title;$('book-title').hidden=!s.title;
 $('book-scope').hidden=s.samples||!s.main_chapters;
 $('book-scope').textContent='Основных глав · '+s.main_chapters+(s.other_sections?'  ·  Дополнительных разделов · '+s.other_sections:'');
 $('verification-label').textContent='Проверка '+units;
 $('method').textContent='По символам текста готовых '+units;
 $('stage').textContent=s.stage;$('eta').textContent=s.eta_label;
 $('eta').classList.toggle('words',!s.samples&&s.eta_seconds===null);
 if(s.samples){
 $('eta-title').textContent='Готово проб';
 $('eta').textContent=`${s.chapters_done} из ${s.chapters_total}`;
 $('hint').textContent='';
 $('chapters').textContent='Озвучено текста';
 }else if(s.portions||waiting||stopped||assembling||review||auditing){
 $('chapters').textContent=`Озвучено ${units} · ${s.chapters_done} из ${s.chapters_total}`;
 $('eta-title').textContent='До конца озвучки текста';
 $('hint').textContent=s.eta_local?'Ориентировочно '+s.eta_local+'. Без пауз, проверки и сборки.':'Оценка появится после первых трёх частей.';
 if(waiting||stopped){
  $('eta-title').textContent=waiting?'Озвучка на паузе':'Нужна проверка';
  $('hint').textContent=s.note||(waiting?'После паузы расчёт времени обновится.':'Время продолжения пока неизвестно.');
 }else if(s.finished){
  $('eta-title').textContent='Книга готова';$('hint').textContent='Озвучка, сборка и проверка завершены.';
 }else if(assembling||review){
  $('eta-title').textContent='Весь текст озвучен';
  $('hint').textContent=assembling?'Соединяю готовые части в один файл с главами.':'Файл собран. Осталось проверить отмеченные места.';
 }else if(s.checking&&s.chapters_done===s.chapters_total){
  $('eta-title').textContent='Весь текст озвучен';$('eta').textContent='Проверяю запись';
  $('hint').textContent='Срок проверки пока неизвестен.';
 }
 }else{
 $('eta-title').textContent=s.stage==='Прервано'?'Работа остановлена':s.finished?'Книга готова':s.checking?'Озвучка готова · идёт проверка':'До конца озвучки';
 $('hint').textContent=s.stage==='Прервано'?'Нужно устранить причину остановки. Оценка относится к активному времени работы.':s.finished?'Все этапы завершены.':s.checking?'Оставшееся время проверки пока неизвестно.':s.eta_preliminary?'Предварительная оценка. Уточняется по готовому объёму текста.':'Оценка по скорости обработки текста. При сне Mac ожидание увеличится.';
 $('chapters').textContent=`Готово ${s.chapters_done} из ${s.chapters_total} глав`;
 }
 $('percent').textContent=fmt.format(s.progress_percent)+'%';document.querySelector('.fill').style.width=s.progress_percent+'%';document.querySelector('.track').setAttribute('aria-valuenow',s.progress_percent);
 const checked=`Проверено ${units} · ${s.verification_done} из ${s.verification_total}`;
 $('current').textContent=s.finished?'Озвучка и проверка завершены':waiting||stopped||assembling||s.checking?checked:s.stage==='Подготовка'?'Подготовка к озвучке':s.current_chapter?`Текущая ${s.samples?'проба':s.portions?'часть':'глава'} № ${s.current_chapter}`:'Ожидание следующего этапа';
 if(!s.samples&&s.current_title&&!s.finished&&!assembling&&!review)$('current').textContent+=' · '+s.current_title;
 $('notice').hidden=s.finished||s.samples||waiting||stopped||assembling||review;
 $('notice').textContent=s.portions?(auditing?'Идёт проверка очередной части.':'Проверяю запись по ходу озвучки. '+checked+'.'):'Проверка каждой части идёт по ходу озвучки.';
 $('characters').textContent=fmt.format(s.completed_characters)+' / '+fmt.format(s.total_characters)+' символов';
 const mins=Math.floor(s.active_elapsed_s/60);$('elapsed').textContent=Math.floor(mins/60)+' ч '+mins%60+' мин';$('verification').textContent=s.verification_done+' / '+s.verification_total;
 $('error').hidden=!s.error;$('error').textContent=s.error;$('footer').textContent='Book Narrator · на этом Mac'+(s.recovery_enabled?' · восстановление после сбоя':'');$('connection').textContent='';
}
async function refresh(){try{const response=await fetch('/status',{cache:'no-store'});if(!response.ok)throw Error('status');paint(await response.json());}catch(error){$('connection').textContent='Нет связи с локальной службой. Показаны последние данные.';}finally{setTimeout(refresh,2000);}}refresh();
</script></body></html>"""


def make_handler(root):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}":
                self.send_error(403)
                return
            path = urlsplit(self.path).path
            if path == "/":
                body = HTML.encode("utf-8")
                content_type = "text/html; charset=utf-8"
            elif path == "/status":
                body = json.dumps(status_snapshot(root), ensure_ascii=False).encode("utf-8")
                content_type = "application/json; charset=utf-8"
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format_string, *args):
            pass
    return Handler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--port", type=int, default=8769)
    args = parser.parse_args()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(args.root))
    print(f"Dashboard: http://127.0.0.1:{server.server_port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
