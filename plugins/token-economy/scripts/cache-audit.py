"""Read local usage counters and compare private request prefixes on demand."""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8")
except (AttributeError, ValueError):
    pass


def moment(value):
    if not isinstance(value, str):
        raise ValueError
    date = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if date.utcoffset() is None:
        raise ValueError
    return date.astimezone(timezone.utc)


def count(value):
    if type(value) is not int or value < 0:
        raise ValueError
    return value


def identifier(value):
    if not isinstance(value, str) or not value:
        raise ValueError
    return value


def counters(usage, claude=False):
    total = count(usage["input_tokens"])
    output = count(usage["output_tokens"])
    if claude:
        read = count(usage["cache_read_input_tokens"])
        write = count(usage["cache_creation_input_tokens"])
        total += read + write
    else:
        read = count(usage["cached_input_tokens"])
        write = count(usage.get("cache_write_input_tokens", 0))
    if not total or read + write > total:
        raise ValueError
    return total, read, write, output


def legacy_events(snapshots, thread, warnings):
    """A replayed/cumulative snapshot is not another model call."""
    previous = (0, 0, 0, 0)
    for when, info in snapshots:
        try:
            current = counters(info["total_token_usage"])
            old = previous
            previous = current
            if old == current:
                continue
            latest = counters(info["last_token_usage"])
            if tuple(a - b for a, b in zip(current, old)) != latest:
                warnings["inherited_or_incomplete_snapshot"] += 1
                continue
            yield ("legacy", thread, current), when, thread, "", latest
        except (KeyError, ValueError, TypeError):
            warnings["invalid_snapshot"] += 1


def claude_stream(item, fallback):
    session = identifier(item.get("sessionId") or fallback)
    agent = item.get("agentId")
    return session + "/" + identifier(agent) if agent else session


def parse_file(path, warnings, compact):
    records, snapshots = [], []
    mirrored = set()
    thread = str(path)
    modern = None
    model = ""
    with path.open("rb") as stream:
        for line in stream:
            try:
                item = json.loads(line)
                kind = item.get("type")
                data = item.get("payload") or {}
                if kind == "session_meta":
                    thread = identifier(data.get("id") or data.get("thread_id"))
                elif kind == "turn_context":
                    model = str(data.get("model") or "")
                elif kind == "token_usage_record":
                    when = moment(item["timestamp"])
                    tid = identifier(data.get("thread_id") or data.get("session_id") or thread)
                    if thread == str(path):
                        thread = tid
                    key = ("codex", identifier(data["response_id"]))
                    values = counters(data["usage"])
                    records.append((key, when, tid, str(data.get("model") or model), values))
                    if modern is None or when < modern:
                        modern = when
                    if data.get("thread_token_usage"):
                        mirrored.add((counters(data["thread_token_usage"]), values))
                elif kind == "assistant":
                    msg = item["message"]
                    if msg.get("model") == "<synthetic>":
                        continue
                    if not msg.get("usage"):
                        warnings["missing_claude_usage"] += 1
                        continue
                    key = ("claude", identifier(item.get("requestId") or msg.get("id")))
                    records.append((key, moment(item["timestamp"]),
                                    claude_stream(item, thread),
                                    str(msg.get("model") or ""), counters(msg["usage"], True)))
                elif kind == "event_msg" and data.get("type") == "token_count":
                    if data.get("info"):
                        snapshots.append((moment(item["timestamp"]), data["info"]))
                elif (kind == "compacted" or
                      (kind == "event_msg" and data.get("type") == "context_compacted") or
                      (kind == "system" and item.get("subtype") == "compact_boundary")):
                    source = (claude_stream(item, thread) if kind == "system"
                              else identifier(data.get("thread_id") or thread))
                    compact[source].add(moment(item["timestamp"]))
            except (KeyError, ValueError, TypeError, AttributeError, OverflowError, RecursionError):
                warnings["malformed_or_missing_usage"] += 1
    # A resumed conversation can cross the transition to response records.
    # From that point snapshots mirror those records, sometimes many times.
    if modern is not None:
        snapshots = [(t, info) for t, info in snapshots if t < modern]
    if snapshots:
        warnings["legacy_snapshot_files"] += 1
        for event in legacy_events(snapshots, thread, warnings):
            # Exports may place a snapshot before its corresponding record.
            # Require both cumulative and per-call totals to match.
            if (event[0][2], event[-1]) not in mirrored:
                records.append(event)
    return records


def report(files, start=None, end=None, ids=None):
    warnings = Counter()
    compact = defaultdict(set)
    rows = {}
    duplicates = 0
    conflicts = set()
    for name in files:
        try:
            file = Path(name)
            if not file.is_file():
                raise OSError
            events = parse_file(file.resolve(), warnings, compact)
        except (OSError, RuntimeError, ValueError):
            warnings["unreadable_file"] += 1
            continue
        if not events:
            warnings["files_without_records"] += 1
        for key, when, thread, model, values in events:
            if key in rows:
                duplicates += 1
                if rows[key][-1] != values:
                    conflicts.add(key)
                if rows[key][0] <= when:
                    continue
            rows[key] = (when, key[0], thread, model, values)
    for key in conflicts:
        del rows[key]
        warnings["conflicting_request_ids_excluded"] += 1
    rows = {k: v for k, v in rows.items()
            if (not start or v[0] >= start) and (not end or v[0] < end)}
    if ids is not None:
        ids.update(rows)

    previous = {}
    providers = Counter()
    models = set()
    total = read = write = output = nearby = zero = after = other_input = 0
    for when, provider, thread, model, values in sorted(rows.values()):
        inp, cached, written, out = values
        total += inp
        read += cached
        write += written
        output += out
        providers[provider] += 1
        models.add((provider, model))
        stream = (provider, thread)
        if stream in previous:
            last, last_model = previous[stream]
            if (when - last).total_seconds() < 300 and model == last_model:
                nearby += 1
                if not cached:
                    zero += 1
                    if any(last < mark <= when for mark in compact[thread]):
                        after += 1
                    else:
                        other_input += inp
        previous[stream] = (when, model)
    result = dict(requests=len(rows), streams=len(previous), sources=providers,
                  input=total, read=read, write=write, uncached=total-read, output=output,
                  read_pct=round(100 * read / total, 4) if total else None,
                  nearby=nearby, zero_read=zero, after_compaction=after,
                  other_zero_read=zero-after, other_zero_read_input=other_input,
                  duplicates=duplicates, warnings=warnings)
    return result, models


def compare(before, after, start=None, end=None):
    left, right = set(), set()
    old, old_models = report(before, start, end, left)
    new, new_models = report(after, start, end, right)
    warnings = []
    result = dict(before=old, after=new, warnings=warnings)
    if not old["requests"] or not new["requests"]:
        warnings.append("no_data")
    elif left & right:
        warnings.append("overlapping_requests")
    elif old_models != new_models or len(old_models) != 1:
        warnings.append("different_or_mixed_models")
    else:
        if any(not name for _, name in old_models):
            warnings.append("unknown_model")
        if old["requests"] != new["requests"]:
            warnings.append("different_request_counts")
        for k in ("input", "uncached", "read", "write", "output"):
            delta = old[k] / old["requests"] - new[k] / new["requests"]
            result[k + "_per_request_reduction"] = round(delta, 4)
    return result


def prefix(a, b):
    texts = []
    for path in (Path(a), Path(b)):
        if not path.is_file():
            raise ValueError
        texts.append(path.read_bytes().decode("utf-8"))
    n = 0
    for x, y in zip(*texts):
        if x != y:
            break
        n += 1
    return dict(common_chars=n, common_bytes=len(texts[0][:n].encode("utf-8")),
                identical=texts[0] == texts[1], lengths=list(map(len, texts)))


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError


def main():
    parser = Parser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    usage = commands.add_parser("usage")
    usage.add_argument("files", nargs="+")
    diff = commands.add_parser("compare")
    for command in (usage, diff):
        command.add_argument("--start", type=moment, help="Inclusive ISO timestamp with UTC offset")
        command.add_argument("--end", type=moment, help="Exclusive ISO timestamp with UTC offset")
    diff.add_argument("--before", nargs="+", required=True)
    diff.add_argument("--after", nargs="+", required=True)
    commands.add_parser("prefix").add_argument("files", nargs=2)
    try:
        args = parser.parse_args()
        if args.action == "prefix":
            result = prefix(*args.files)
        elif args.start and args.end and args.start >= args.end:
            raise ValueError
        elif args.action == "compare":
            result = compare(args.before, args.after, args.start, args.end)
        else:
            result, _ = report(args.files, args.start, args.end)
    except (OSError, ValueError, OverflowError):
        print('{"error":"invalid_arguments_or_unreadable_input"}')
        return 2
    print(json.dumps(result, sort_keys=True))
    blocked = {"no_data", "overlapping_requests"}
    return 2 if result.get("requests") == 0 or blocked.intersection(result.get("warnings", ())) else 0


if __name__ == "__main__":
    sys.exit(main())
