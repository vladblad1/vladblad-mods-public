#!/usr/bin/env python3
"""Prepare a reviewable narration plan from local UTF-8 TXT or simple XHTML EPUB."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import posixpath
import re
import runpy
from urllib.parse import unquote, urlsplit
import xml.etree.ElementTree as ET
import zipfile

MIB = 1024**2
BLOCKS = set("address article aside blockquote br caption dd div dl dt figcaption figure "
             "footer h1 h2 h3 h4 h5 h6 header hr li main ol p pre section table tbody "
             "td th thead tr ul".split())
MEDIA = {"img", "image", "svg", "audio", "video", "object", "math", "canvas", "iframe"}
Budget = runpy.run_path(str(Path(__file__).with_name("spoken-book-budget.py")))["Budget"]


def local(node):
    return node.tag.rsplit("}", 1)[-1]


def normalize(text):
    return " ".join(text.split())


def member(base, href):
    link = urlsplit(href)
    path = posixpath.normpath(posixpath.join(posixpath.dirname(base), unquote(link.path)))
    if (link.scheme or link.netloc or not link.path or link.query or link.fragment
            or path.startswith(("../", "/")) or path == ".." or "\\" in path or "\0" in path):
        raise ValueError("Expected an archive-local file")
    return path


def paragraphs(body, warnings):
    """Preserve inline markup, direct text and tails, with breaks around blocks."""
    parts = []

    def visit(node, depth):
        if depth > 96:
            raise ValueError("Excessive XHTML nesting")
        tag = local(node).lower()
        if tag in {"script", "style"}:
            warnings.add("Script and style content was excluded.")
            return
        if tag in MEDIA:
            warnings.add("Media was not converted. Review images, figures and formulas separately.")
            parts.append(" ")
        if tag == "table":
            warnings.add("Table text is in document order. Review row and column meanings.")
        if tag in BLOCKS:
            parts.append("\n")
        if node.text:
            parts.append(node.text)
        for child in node:
            visit(child, depth + 1)
            if child.tail:
                parts.append(child.tail)
        if tag in BLOCKS:
            parts.append("\n")

    visit(body, 0)
    return [p for line in "".join(parts).splitlines() if (p := normalize(line))]


def epub_sections(data, warnings):
    """Read only container, package and ordered spine documents, never extract files."""
    warnings.add("Check section order, navigation, notes and hidden text. CSS is not applied.")
    remaining = 10 * MIB
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        names = archive.namelist()
        if len(names) > 10000 or len(set(names)) != len(names):
            raise ValueError("Too many EPUB members or duplicate names")

        def xml(path):
            nonlocal remaining
            item = archive.getinfo(path)
            if (item.compress_type not in (zipfile.ZIP_DEFLATED, zipfile.ZIP_STORED)
                    or item.file_size > min(remaining, 5 * MIB) or item.flag_bits & 1):
                raise ValueError("Oversized or unsupported EPUB member")
            remaining -= item.file_size
            content = archive.read(item).decode("utf-8-sig")
            if "\0" in content or re.search(r"<!ENTITY|<!DOCTYPE(?!\s+html\s*>)", content, re.I):
                raise ValueError("Use UTF-8 XML without entity declarations or custom DTDs")
            return ET.fromstring(content)

        roots = xml("META-INF/container.xml").findall(".//{*}rootfile")
        if len(roots) != 1:
            raise ValueError("Expected exactly one EPUB package")
        package = member("", roots[0].attrib["full-path"])
        opf = xml(package)
        entries = opf.findall("{*}manifest/{*}item")
        items = {item.attrib["id"]: item for item in entries}
        spine = opf.findall("{*}spine/{*}itemref")
        if len(items) != len(entries) or not 0 < len(spine) <= 2000:
            raise ValueError("Duplicate manifest IDs or unsupported spine size")
        seen = set()
        for number, ref in enumerate(spine, 1):
            entry = items[ref.attrib["idref"]]
            path = member(package, entry.attrib["href"])
            if path in seen or entry.get("media-type") != "application/xhtml+xml":
                raise ValueError("Only unique XHTML spine documents are supported")
            seen.add(path)
            page = xml(path)
            bodies = page.findall("{*}body")
            if len(bodies) != 1:
                raise ValueError("Expected one XHTML body")
            lines = paragraphs(bodies[0], warnings)
            if not lines:
                warnings.add(f"Spine item {number} has no readable body text and was omitted.")
                continue
            first = lines[0]
            title = first if len(first) <= 150 else f"Раздел {number}"
            yield title, lines


def text_sections(text, title):
    lines = []
    for line in text.splitlines():
        line = normalize(line)
        if not line:
            continue
        if len(line) <= 150 and re.match(r"Глава\s+\d+\b", line, re.I):
            if lines:
                yield title, lines
            title, lines = line, []
        if len(lines) >= 80000:
            raise ValueError("Too many lines in one section")
        lines.append(line)
    if lines:
        yield title, lines


def phrases(line):
    """Prefer sentence endings and never cut words or discard punctuation."""
    start = 0
    while start < len(line):
        end = min(start + 220, len(line))
        if end < len(line):
            end = line.rfind(" ", start, end + 1)
            if end <= start:
                raise ValueError("A word exceeds 220 characters. Prepare a shorter reading.")
            endings = list(re.finditer(r"""[.!?…]["'»”’)]*(?= |$)""", line[start:end]))
            if endings:
                end = start + endings[-1].end()
        if line[start] == "(":
            raise ValueError("A phrase starts with '(' and may trigger voice controls. Prepare plain spoken prose.")
        yield line[start:end]
        start = end + 1


def build(source, title):
    epub = source.suffix.lower() == ".epub"
    if not source.is_file() or source.suffix.lower() not in (".txt", ".epub"):
        raise ValueError("Expected a regular .txt or .epub file")
    limit = (48 if epub else 5) * MIB
    with source.open("rb") as file:
        data = file.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Input exceeds the size limit")
    title = normalize(source.stem if title is None else title)
    if not title or len(title) > 220:
        raise ValueError("Provide a title of 1 to 220 characters")
    warnings = set()
    if epub:
        sections = epub_sections(data, warnings)
    else:
        if b"\0" in data:
            raise ValueError("Expected plain UTF-8 text")
        sections = text_sections(data.decode("utf-8-sig"), title)

    chapters = []
    for heading, lines in sections:
        spans, size, more = [], 0, False
        for line in lines:
            for phrase in phrases(line):
                if not spans or len(spans) == 40 or size + len(phrase) > 4200:
                    if len(chapters) >= 2000:
                        raise ValueError("Too many portions. Prepare a smaller volume.")
                    spans, size = [], 0
                    chapters.append(dict(title=heading, continuation=more,
                                         voice="voxcpm2:saved", spans=spans))
                    more = True
                spans.append({"text": phrase})
                size += len(phrase)
    if not chapters:
        raise ValueError("No readable text")
    return dict(title=title, language="ru", format="m4b", seed=42, samples=False,
                chapters=chapters, warnings=sorted(warnings))


def prepare(source, name, title=None):
    if not re.fullmatch("[a-z0-9][a-z0-9-]{0,63}", name):
        raise ValueError("Use 1–64 lowercase letters, digits and hyphens, no leading hyphen")
    plan = build(source, title)
    payload = json.dumps(plan, ensure_ascii=False, sort_keys=True).encode()
    state = b'{"chapter_indices":[]}'
    cache = Path.home().resolve() / "Library/Caches/book-narrator"
    if cache.resolve() != cache:
        raise ValueError("Symlinks in the cache path are unsupported")
    cache.mkdir(parents=True, exist_ok=True, mode=0o700)
    root = cache / name
    with Budget(cache) as budget:
        required = len(payload) + len(state)
        budget.check(required, text=required)
        root.mkdir(mode=0o700)
        (root / "production").mkdir(mode=0o700)
        budget.write(root / "production/render-state.json", state)
        budget.write(root / "render-plan.json", payload)
    return dict(root=str(root), plan_hash=hashlib.sha256(payload).hexdigest(),
                sections=sum(not c["continuation"] for c in plan["chapters"]),
                portions=len(plan["chapters"]), warnings=plan["warnings"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("--name", required=True)
    parser.add_argument("--title")
    args = parser.parse_args()
    os.umask(0o077)
    try:
        print(json.dumps(prepare(args.input, args.name, args.title), ensure_ascii=False))
    except (ValueError, OSError, KeyError, ET.ParseError, zipfile.BadZipFile) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
