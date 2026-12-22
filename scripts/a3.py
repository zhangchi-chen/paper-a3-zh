#!/usr/bin/env python3
"""Local A3 compositor for page-aligned Chinese reading notes."""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from hashlib import sha256
import io
import json
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory

import pymupdf as pdf


W, H = 420 * 72 / 25.4, 297 * 72 / 25.4
MID, TOP, END = W / 2, 65, H - 40
RAIL, LEFT, RIGHT = MID - 15, MID + 44, W - 26
WIDTH, GAP = RIGHT - LEFT, 16
INK = (.08, .15, .21)
GRAY = (.28, .37, .44)
ACCENT = (.02, .39, .37)
RULE = (.80, .85, .86)
WHITE = (1, 1, 1)
CJK, LATIN, BOLD = (pdf.Font(x) for x in ("china-s", "helv", "hebo"))
HEADING = re.compile(
    r"^(?:Theorem|Lemma|Proposition|Corollary|Definition|Assumption|Conjecture|"
    r"Claim|Remark|Example|Algorithm|Figure|Fig\.?|Table|Equation|Box|Scheme)"
    r"\s+(?:[A-Z]?[.]?\d+(?:\.\d+)*[a-z]?|[A-Z]|[IVXLCDM]+)\b", re.I)
ZH = re.compile(r"[\u3400-\u9fff]")
TOKEN = re.compile(r"\$[^$\n]+\$|[a-zA-Z0-9]+(?:[-.'][a-zA-Z0-9]+)*|[ \t]+|.")
CLOSING = "、，。；：！？”’）》】,.;:!?)]"
OPENING = "“‘（《【(["


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    with path.open("rb") as stream:
        h = sha256()
        for buf in iter(lambda: stream.read(1 << 20), b""):
            h.update(buf)
        return h.hexdigest()


def read_source(path):
    doc = pdf.open(path)
    require(doc.is_pdf and not doc.needs_pass and len(doc), "需要可读取的非空 PDF")
    for page in doc:
        if page.rotation:
            page.remove_rotation()
    return doc


def initialize(src, folder, fingerprint):
    folder.mkdir(parents=True, exist_ok=False)
    pages = []
    flags = pdf.TEXTFLAGS_DICT & ~pdf.TEXT_PRESERVE_IMAGES
    with (folder / "anchors.txt").open("w", encoding="utf-8") as out:
        for p in src:
            n = p.number + 1
            print(f"\n===== {n}   x   y   text =====", file=out)
            found = []
            for block in p.get_text("dict", flags=flags)["blocks"]:
                for line in block.get("lines", []):
                    text = "".join(s["text"] for s in line["spans"]).strip()
                    if not text:
                        continue
                    box = pdf.Rect(line["bbox"])
                    x = box.x0 / p.rect.width
                    y = (box.y0 + box.y1) / (2 * p.rect.height)
                    print(f"{x:.4f} {y:.4f} {text}", file=out)
                    m = HEADING.match(text)
                    if m:
                        found.append(m.group())
            pages.append(dict(page=n, title="", objects=list(dict.fromkeys(found)), notes=[]))
    data = {"sha256": fingerprint, "pages": pages}
    (folder / "notes.json").write_text(json.dumps(data, ensure_ascii=False, indent=2)
                                       + "\n", encoding="utf-8")
    print(f"{len(src)} 页。请对照 PDF 校正 objects 并填写 notes.json。")


def chinese(s):
    return isinstance(s, str) and ZH.search(s)


def validate(data, fingerprint, count):
    require(isinstance(data, dict) and data.get("sha256") == fingerprint,
            "PDF 指纹不符，请重新建立页码与译注的对应关系")
    pages = data.get("pages")
    require(isinstance(pages, list) and len(pages) == count, "页数不符")
    for i, p in enumerate(pages, 1):
        tag = f"原页 {i}"
        require(isinstance(p, dict) and type(p.get("page")) is int and p["page"] == i,
                f"{tag} 缺失或次序有误")
        title = p.get("title")
        require(chinese(title) and "\n" not in title and "$" not in title,
                f"{tag} 需要单行中文页题")
        objects = p.get("objects")
        require(isinstance(objects, list) and all(isinstance(s, str) and s.strip()
                                                 for s in objects), f"{tag} 对象清单有误")
        require(len(objects) == len(set(objects)), f"{tag} 请区分同名对象")
        notes = p.get("notes")
        require(isinstance(notes, list) and notes, f"{tag} 缺少译注")
        labels = []
        for j, note in enumerate(notes, 1):
            loc = f"{tag} 译注 {j}"
            require(isinstance(note, dict), f"{loc} 格式有误")
            y = note.get("y")
            require(type(y) in (int, float) and 0 <= y <= 1, f"{loc} 锚点 y 超出范围")
            require(chinese(note.get("title")) and chinese(note.get("body")),
                    f"{loc} 缺少中文小标题或正文")
            label = note.get("label", "")
            require(isinstance(label, str), f"{loc} label 必须为字符串")
            if label:
                labels.append(label)
            if "to" in note:
                require(type(note["to"]) is int and 1 <= note["to"] <= count,
                        f"{loc} 跳转页码有误")
        missing = Counter(objects) - Counter(labels)
        extra = Counter(labels) - Counter(objects)
        require(not missing and not extra,
                f"{tag} 漏注 {list(missing)}，重复或清单外 {list(extra)}")
    return pages


@lru_cache(maxsize=128)
def formula(text, size):
    require(not ZH.search(text), "MathText 公式内含中文，请将中文说明移到公式外并保留原意")
    import matplotlib as mpl
    from matplotlib.mathtext import math_to_image
    from matplotlib.font_manager import FontProperties

    buf = io.BytesIO()
    with mpl.rc_context({"text.usetex": False, "pdf.fonttype": 42,
                         "mathtext.fontset": "stix"}):
        depth = math_to_image(text, buf, format="pdf", prop=FontProperties(size=size))
    return buf.getvalue(), depth


@dataclass
class Piece:
    text: str
    width: float
    up: float
    down: float
    font: pdf.Font | None
    math: bytes | None = None


def piece(t, size, bold=False):
    if t.startswith("$"):
        require(len(t) > 2 and t.endswith("$"), "请用成对的 $ 包围行内公式")
        blob, depth = formula(t, size + 1)
        with pdf.open(stream=blob, filetype="pdf") as f:
            r = f[0].rect
        return Piece(t, r.width + 4, r.height - depth, depth, None, blob)
    font = (BOLD if bold else LATIN) if t.isascii() else CJK
    require(all(font.has_glyph(ord(c)) for c in t), f"字体缺字符 {t!r}，请改用中文或公式")
    return Piece(t, font.text_length(t, fontsize=size), size, .30 * size, font)


@dataclass
class Line:
    parts: list[Piece]
    size: float
    color: tuple
    height: float
    baseline: float


def lines(text, size, color, width, bold=False):
    result = []

    def flush(row):
        while row and row[-1].text == " ":
            row.pop()
        if row:
            base = max(size, max(t.up for t in row))
            depth = max(size * .30, max(t.down for t in row))
            result.append(Line(row, size, color, base + depth + 5, base + 1))

    for para in text.splitlines():
        row = []
        for token in TOKEN.findall(para.strip()):
            item = piece(" " if token.isspace() else token, size, bold)
            require(item.width <= width, f"单项过宽，请拆开 {token[:40]}")
            if sum(t.width for t in row) + item.width > width:
                carry = []
                if len(row) > 1 and (token in CLOSING or row[-1].text in OPENING):
                    carry.append(row.pop())
                flush(row)
                row = carry
                if row and row[0].width + item.width > width:
                    flush(row)
                    row = []
            if row or item.text != " ":
                row.append(item)
        flush(row)
    return result


@dataclass
class Block:
    index: int
    y: float
    rows: list[Line]
    height: float
    target: int | None


def plan(p):
    sheets = [[]]
    used = 0
    for j, note in enumerate(p["notes"], 1):
        try:
            label = note.get("label")
            head = (label + "   " if label else "") + note["title"]
            rows = lines(head, 14, ACCENT, WIDTH, True)
            rows.extend(lines(note["body"], 12.5, INK, WIDTH))
            if "to" in note:
                rows.extend(lines("参见原页 " + str(note["to"]), 10, ACCENT, WIDTH))
            height = sum(line.height for line in rows)
            require(height <= END - TOP, "单条过长，请在推理转折处另写一条续注")
            if used + height > END - TOP:
                sheets.append([])
                used = 0
            sheets[-1].append(Block(j, note["y"], rows, height, note.get("to")))
            used += height + GAP
        except Exception as err:
            raise ValueError(f"原页 {p['page']} 译注 {j} 排版失败，{err}") from err
    return sheets


class Canvas:
    def __init__(self, page):
        self.page = page
        self.writers = {}

    def draw(self, x, y, line):
        base = y + line.baseline
        if line.color not in self.writers:
            self.writers[line.color] = pdf.TextWriter(self.page.rect)
        writer = self.writers[line.color]
        pending = []
        font = None
        start = x
        for part in line.parts:
            if pending and part.font is not font:
                writer.append((start, base), "".join(pending), font=font, fontsize=line.size)
                pending.clear()
            if part.math:
                r = pdf.Rect(x + 2, base - part.up, x + part.width - 2, base + part.down)
                with pdf.open(stream=part.math, filetype="pdf") as math_doc:
                    self.page.show_pdf_page(r, math_doc, 0)
            else:
                if not pending:
                    start, font = x, part.font
                pending.append(part.text)
            x += part.width
        if pending:
            writer.append((start, base), "".join(pending), font=font, fontsize=line.size)
        return y + line.height

    def label(self, x, y, text, size, color, width, center=False):
        rows = lines(text, size, color, width, bold=True)
        require(len(rows) == 1, f"请缩短标题 {text}")
        if center:
            x -= sum(t.width for t in rows[0].parts) / 2
        self.draw(x, y, rows[0])

    def badge(self, x, y, number):
        self.page.draw_circle((x, y), 9, color=None, fill=ACCENT)
        self.label(x, y - 5.7, str(number), 9 if number < 100 else 7, WHITE, 16, True)

    def finish(self):
        for color, writer in self.writers.items():
            writer.write_text(self.page, color=color)


def fit(rect):
    scale = min((RAIL - 24) / rect.width, (H - 16) / rect.height)
    w, h = rect.width * scale, rect.height * scale
    x, y = (RAIL - 6 - w) / 2, (H - h) / 2
    return pdf.Rect(x, y, x + w, y + h)


def draw_sheet(src, page, p, blocks, part, parts, first):
    i = p["page"] - 1
    original = src[i]
    box = fit(original.rect)
    if original.get_contents():
        page.show_pdf_page(box, src, i)
    page.draw_line((MID, 14), (MID, H - 14), color=RULE, width=.8)
    page.draw_line((MID + 20, 49), (RIGHT, 49), color=RULE, width=.8)
    page.draw_line((MID + 20, END + 8), (RIGHT, END + 8), color=RULE, width=.6)
    canvas = Canvas(page)
    canvas.label(MID + 20, 15, f"原页 {i + 1}", 12, ACCENT, 98)
    canvas.label(MID + 118, 12, p["title"], 17, INK, RIGHT - MID - 118)
    footer = f"中文译注    /    第 {part} 张，共 {parts} 张" if parts > 1 else "中文译注"
    canvas.label(MID + 20, END + 14, footer, 10, GRAY, 250)
    canvas.label(RIGHT - 70, END + 14, f"{page.number + 1:03d}", 10, GRAY, 70)
    # Sort only the gutter markers. Notes follow the supplied reading order.
    low = 16
    for k, block in enumerate(sorted(blocks, key=lambda b: b.y)):
        high = H - 16 - 22 * (len(blocks) - k - 1)
        pos = max(low, min(high, box.y0 + block.y * box.height))
        canvas.badge(RAIL, pos, block.index)
        low = pos + 22
    y = TOP
    remain = sum(b.height for b in blocks) + GAP * (len(blocks) - 1)
    for b in blocks:
        y = max(y, min(END - remain, box.y0 + b.y * box.height - 9))
        canvas.badge(MID + 24, y + 9, b.index)
        for line in b.rows:
            y = canvas.draw(LEFT, y, line)
        if b.target:
            page.insert_link(dict(kind=pdf.LINK_GOTO, page=first[b.target - 1],
                                  **{"from": pdf.Rect(LEFT, y - b.rows[-1].height, LEFT + 120, y)}))
        remain -= b.height + GAP
        y += GAP
    canvas.finish()
    # Transfer only internal jumps. Do not import interactive actions.
    transform = original.rect.torect(box)
    for link in original.get_links():
        dest = link.get("page", -1)
        if link["kind"] == pdf.LINK_GOTO and 0 <= dest < len(src):
            area = (link["from"] & original.rect) * transform
            if not area.is_empty:
                jump = {"kind": pdf.LINK_GOTO, "from": area, "page": first[dest]}
                point = link.get("to")
                target = src[dest].rect
                if isinstance(point, pdf.Point) and point in target:
                    jump["to"] = point * target.torect(fit(target))
                page.insert_link(jump)


def markdown(pages):
    for p in pages:
        yield f"## 原页 {p['page']}　{p['title']}\n"
        for j, n in enumerate(p["notes"], 1):
            head = "　".join(t for t in (n.get("label"), n["title"]) if t)
            yield f"### {j}　{head}\n"
            yield n["body"] + "\n"
            if "to" in n:
                yield f"参见原页 {n['to']}\n"


def verify(path, total, pages):
    with pdf.open(path) as checked:
        require(len(checked) == total and len(checked.get_toc()) == len(pages), "页数或目录异常")
        for p in checked:
            require(abs(p.rect.width - W) < .1 and abs(p.rect.height - H) < .1, "纸型异常")
            text = p.get_text(clip=pdf.Rect(MID, TOP - 8, W, END + 8))
            require(chinese(text), f"译注页 {p.number + 1} 未读到中文")
            for link in p.get_links():
                require(link["kind"] == pdf.LINK_GOTO and 0 <= link.get("page", -1) < total,
                        f"译注页 {p.number + 1} 链接异常")


def render(src, folder, fingerprint, output):
    require(not output.exists(), "请选择尚不存在的输出目录")
    data = json.loads((folder / "notes.json").read_text(encoding="utf-8-sig"))
    pages = validate(data, fingerprint, len(src))
    plans = [plan(p) for p in pages]
    first, total = [], 0
    for sheets in plans:
        first.append(total)
        total += len(sheets)
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as tmp:
        path = Path(tmp) / "reading-a3-zh.pdf"
        with pdf.open() as doc:
            for _ in range(total):
                doc.new_page(width=W, height=H)
            toc = []
            for i, (p, sheets) in enumerate(zip(pages, plans)):
                toc.append([1, f"{i + 1}   {p['title']}", first[i] + 1])
                for j, blocks in enumerate(sheets):
                    draw_sheet(src, doc[first[i] + j], p, blocks, j + 1, len(sheets), first)
            doc.set_toc(toc)
            doc.subset_fonts()
            doc.save(path, garbage=3, deflate=True)
        verify(path, total, pages)
        output.mkdir()
        path.replace(output / path.name)
    (output / "notes.md").write_text("\n".join(markdown(pages)), encoding="utf-8")
    notes = sum(len(p["notes"]) for p in pages)
    objects = sum(len(p["objects"]) for p in pages)
    print(f"原文 {len(src)} 页，译注 {notes} 条，已登记对象 {objects} 个，A3 共 {total} 页。")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("init", "render"):
        sub = commands.add_parser(command)
        sub.add_argument("pdf", type=Path)
        sub.add_argument("work", type=Path)
        if command == "render":
            sub.add_argument("output", type=Path)
    args = parser.parse_args()
    fingerprint = digest(args.pdf)
    with read_source(args.pdf) as src:
        if args.command == "init":
            initialize(src, args.work, fingerprint)
        else:
            render(src, args.work, fingerprint, args.output)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, RuntimeError, ImportError) as error:
        sys.exit(str(error))
