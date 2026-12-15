#!/usr/bin/env python3
"""Measure the macOS memory footprint of one private narration subprocess tree.
Sample every five seconds. Only track the launched process and its descendants.
No command lines or environment values from other processes are read or logged.
"""
import argparse, ctypes, json, os, signal, subprocess, sys, time

_libproc = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True)
HEAVY_MB = 1024


class Unmeasured(Exception):
    pass


def footprint_mb(pid):
    """Настоящая память процесса в МБ; None — прочитать не удалось."""
    buf = ctypes.create_string_buffer(512)
    ctypes.set_errno(0)
    if _libproc.proc_pid_rusage(pid, 2, buf) != 0:  # RUSAGE_INFO_V2
        return None
    return int.from_bytes(buf.raw[72:80], "little") // 2**20  # ri_phys_footprint


def process_lifecycle(pid, timeout=0.2):
    """Only status/start identity, never command or environment; None proves exit."""
    try:
        result = subprocess.run(
            ["ps", "-p", str(pid), "-o", "pid=,stat=,lstart="],
            capture_output=True, text=True, timeout=timeout,
            env=dict(os.environ, LC_ALL="C"))
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise Unmeasured(f"не удалось проверить состояние процесса {pid}") from exc
    if result.returncode == 1 and not result.stdout.strip() and not result.stderr.strip():
        return None
    fields = result.stdout.strip().split(None, 2)
    if result.returncode or len(fields) != 3 or fields[0] != str(pid):
        raise Unmeasured(f"не удалось подтвердить состояние процесса {pid}")
    return {"status": fields[1], "start": fields[2].strip()}


def sample_footprint_mb(pid, expected_start, diagnostics=None):
    """Retry unreadable rusage at most three times within a 200ms probe budget.

    A successful first read stays on the fast path. After a failed read, only
    proven exit/zombie/changed lstart can stand in for zero; persistent or
    ambiguous live failure stays Unmeasured. lstart is the existing snapshot
    identity (second precision): equal timestamps never prove PID replacement.
    """
    deadline = time.monotonic() + 0.2
    note = {"pid": pid, "expected_start": expected_start.strip(),
            "errors": [], "observations": []}

    def read(attempt):
        ctypes.set_errno(0)
        value = footprint_mb(pid)
        if value is None:
            note["errors"].append({"attempt": attempt, "errno": ctypes.get_errno()})
        return value

    def terminal_state():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise Unmeasured(f"истекло время проверки состояния процесса {pid}")
        current = process_lifecycle(pid, timeout=remaining)
        note["observations"].append(current)
        if current is None:
            return "exited"
        if current["start"] != expected_start.strip():
            return "identity-changed"
        if current["status"].startswith("Z"):
            return "zombie"
        return None

    value = read(1)
    if value is not None:
        return value
    try:
        for attempt in (2, 3):
            terminal = terminal_state()
            if terminal:
                note["resolution"] = terminal
                return 0
            remaining = deadline - time.monotonic()
            if remaining <= 0.025:
                raise Unmeasured(f"истекло время проверки состояния процесса {pid}")
            time.sleep(0.025)
            value = read(attempt)
            if value is not None:
                # Do not attach a retry's measurement to a replacement PID.
                terminal = terminal_state()
                note["resolution"] = terminal or "measured-on-retry"
                return 0 if terminal else value
        terminal = terminal_state()
        if terminal:
            note["resolution"] = terminal
            return 0
        note["resolution"] = "live-unreadable"
        raise Unmeasured(f"не читается память живого процесса {pid}")
    except Unmeasured:
        note.setdefault("resolution", "lifecycle-unconfirmed")
        raise
    finally:
        note["elapsed_ms"] = round((time.monotonic() - (deadline - 0.2)) * 1000, 3)
        if diagnostics is not None:
            diagnostics.append(note)


def snapshot():
    """{pid: (ppid, uid, время запуска)}; время запуска отличает процесс от нового владельца номера."""
    r = subprocess.run(["ps", "-axo", "pid=,ppid=,uid=,lstart="], capture_output=True, text=True,
                       timeout=20, env=dict(os.environ, LC_ALL="C"))
    if r.returncode != 0 or not r.stdout:
        raise Unmeasured(f"ps не ответил: {r.stderr.strip()[:100]}")
    out = {}
    for line in r.stdout.splitlines():
        pid, ppid, uid, start = line.split(None, 3)
        out[int(pid)] = (int(ppid), int(uid), start)
    return out


class Tracker:
    def __init__(self, root):
        self.root = root
        self.own = {}
        self.root_start, self.root_seen, self.root_retired = None, False, False

    def walk(self, snap):
        if not self.root_seen:
            self.root_start = self.own.get(self.root, snap.get(self.root, (0, 0, None))[2])
            self.root_seen = True
        if self.root_start is None or snap.get(self.root, (0, 0, None))[2] != self.root_start:
            self.root_retired = True
        if self.root_retired:
            self.own.pop(self.root, None)
        kids = {}
        for pid, (ppid, _, _) in snap.items():
            kids.setdefault(ppid, []).append(pid)
        for pid, start in list(self.own.items()):
            if snap.get(pid, (0, 0, None))[2] != start:
                del self.own[pid]
        pending = list(self.own)
        if not self.root_retired:
            pending.append(self.root)
        seen = set()
        while pending:
            pid = pending.pop()
            if pid not in seen and pid in snap:
                seen.add(pid)
                self.own[pid] = snap[pid][2]
                pending.extend(kids.get(pid, ()))
        return sorted(self.own)


def alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def cleanup(tr, proc):
    """Убрать своё: TERM, до 5 с ожидания, KILL, проверка. Перед сигналом — та же ли это личность."""
    if not proc:
        return []
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            snap = snapshot()
        except Unmeasured:
            snap = {}
        # Popen уже собрал корень: lstart имеет точность секунды и не доказывает
        # прежнюю личность даже при равенстве, если PID успел использоваться снова.
        if proc.returncode is not None:
            tr.root_retired = True
        tr.walk(snap)
        if proc.pid == tr.root and not tr.root_retired \
                and tr.own.get(proc.pid) == tr.root_start:
            try:
                # Группой можно владеть только через ещё не собранного лидера
                # нашей отдельной сессии; общий Terminal/агент сюда не попадает.
                if os.getpgid(proc.pid) == proc.pid and os.getsid(proc.pid) == proc.pid:
                    os.killpg(proc.pid, sig)
            except (ProcessLookupError, PermissionError):
                pass
        for p, st in tr.own.items():
            if p != os.getpid() and snap.get(p, (0, 0, None))[2] == st:
                try:
                    os.kill(p, sig)
                except ProcessLookupError:
                    pass
        deadline = time.time() + 5
        while time.time() < deadline and (proc.poll() is None
                                          or any(alive(p) for p in tr.own if p != proc.pid)):
            time.sleep(0.2)
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass
    return [p for p in tr.own if alive(p) and p != proc.pid] + ([proc.pid] if proc.poll() is None else [])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=float, default=10)
    ap.add_argument("--limit-gb", type=float, required=True, help="потолок памяти всего дерева")
    ap.add_argument("--max-heavy", type=int, default=1,
                    help="сколько процессов от 1 ГБ может жить одновременно (по умолчанию 1)")
    ap.add_argument("cmd", nargs="*", help="команда после --, если запускать самому")
    a = ap.parse_args()
    if not a.cmd:
        ap.error("Expected a command after --")
    snapshot()  # Confirm permission before starting a worker.
    proc = subprocess.Popen(a.cmd, start_new_session=True)
    root = proc.pid
    tr = Tracker(root)
    peak, heavy_counts, unmeasured, interrupted = 0, [], None, False
    end = time.time() + a.minutes * 60
    try:
        while time.time() < end:
            snap = snapshot()
            if proc and proc.returncode is not None:
                tr.root_retired = True
            pids = tr.walk(snap)
            if proc and proc.poll() is not None:  # корень вышел — его зомби не считаем
                pids = [p for p in pids if p != root]
            if not pids:
                print(f"процесс {root} и все его потомки вышли")
                break
            sizes = []
            for p in pids:
                diagnostics = []
                try:
                    sizes.append(sample_footprint_mb(p, snap[p][2], diagnostics))
                finally:
                    for note in diagnostics:
                        print("memory-lifecycle " + json.dumps(note, ensure_ascii=False), flush=True)
            total = sum(sizes)
            heavy = sum(1 for s in sizes if s >= HEAVY_MB)
            peak = max(peak, total)
            heavy_counts.append(heavy)
            print(f"{time.strftime('%H:%M:%S')} всего {total / 1024:.1f} ГБ, процессов {len(pids)}, "
                  f"тяжёлых {heavy}", flush=True)
            if total / 1024 > a.limit_gb:
                print("память превысила потолок — останавливаю замер")
                break
            time.sleep(5)
    except Unmeasured as e:
        unmeasured = str(e)
    except KeyboardInterrupt:
        interrupted = True
    code_before = proc.poll() if proc else None  # вышла сама до нашей остановки?
    left = cleanup(tr, proc)
    code = proc.returncode if proc else None
    if left:
        print(f"ВНИМАНИЕ: свои процессы не умерли даже после KILL: {left}")
    if unmeasured or interrupted:
        print(f"{unmeasured or 'замер прерван'} — НЕ ИЗМЕРЕНО")
        sys.exit(3)
    if not heavy_counts:
        if code not in (None, 0):
            print(f"команда упала с кодом {code} до первого замера — ПРОВАЛ")
            sys.exit(1)
        print("процесс не найден")
        sys.exit(2)
    too_many = max(heavy_counts) > a.max_heavy
    # Падением считается выход с ошибкой ДО нашей остановки (в том числе чужой SIGTERM).
    crashed = code_before not in (None, 0)
    ok = peak / 1024 <= a.limit_gb and not too_many and not crashed and not left
    print(f"пик {peak / 1024:.1f} ГБ при потолке {a.limit_gb} ГБ; тяжёлых процессов наибольшее "
          f"{max(heavy_counts)} при допуске {a.max_heavy}"
          f"{f'; команда упала с кодом {code_before}' if crashed else ''}"
          f"{'; остались неубитые процессы' if left else ''} — {'ПРОШЁЛ' if ok else 'ПРОВАЛ'}")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
