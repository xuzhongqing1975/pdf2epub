#!/usr/bin/env python3
"""PDF -> EPUB for text-layer PDFs produced by calibre / ABBYY.

Why this exists: pdftotext gives usable text, but paragraph breaks, chapter
starts and lost spaces ("decisionmaking") need repair.  This script rebuilds
paragraphs from pdftotext's block geometry, auto-detects parts / chapters /
notes, then lets gluefix.py repair the text layer before pandoc wraps it.

Usage:
  ./pdf2epub.py book.pdf -o book.epub
  ./pdf2epub.py book.pdf -o book.epub --config examples/book.json
  ./pdf2epub.py book.pdf --detect-only          # inspect structure
  ./pdf2epub.py book.pdf --emit-config draft.json
"""
import argparse
import html
import json
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

import gluefix

HERE = Path(__file__).resolve().parent
NS = {'x': 'http://www.w3.org/1999/xhtml'}
PART_RE = re.compile(r'^Part\s+([IVXLC]+)\.?$', re.I)
CHAPTER_RE = re.compile(r'^Chapter\s+([0-9]+|[IVXLC]+|[iIlSsOo]+)$')
PARTNAME_RE = re.compile(r'^(.*?)\s*Chapter\s+([0-9]+|[IVXLC]+|[iIlSsOo]+)$')
BIG = 18.0


class Block:
    __slots__ = ('text', 'h', 'xmax')
    def __init__(self, text, h, xmax):
        self.text, self.h, self.xmax = text, h, xmax


def join_two(a, b):
    if not a:
        return b
    if not b:
        return a
    if a.endswith('-'):
        left = re.search(r'([A-Za-z]+)$', a[:-1])
        right = re.match(r'([A-Za-z]+)', b)
        if left and right:
            no = left.group(1) + right.group(1)
            yes = left.group(1) + '-' + right.group(1)
            if gluefix.dict_ok(no) and not gluefix.dict_ok(yes):
                return a[:-1] + b
        return a + b
    m1 = re.search(r'([A-Za-z]+)$', a)
    m2 = re.match(r'([A-Za-z]+)', b)
    if m1 and m2:
        t, u = m1.group(1), m2.group(1)
        if not gluefix.dict_ok(t) and gluefix.dict_ok(t + u):
            return a + b
    return a + ' ' + b


def parse_pages(path):
    root = ET.parse(path).getroot()
    pages = []
    for p in root.findall('.//x:page', NS):
        blocks = []
        for b in p.findall('.//x:block', NS):
            lines = b.findall('x:line', NS)
            parts, last_xmax, hmax = [], 0.0, 0.0
            for l in lines:
                words = [(w.text or '') for w in l.findall('x:word', NS)]
                parts.append(' '.join(words))
                last_xmax = float(l.get('xMax'))
                hmax = max(hmax, float(l.get('yMax')) - float(l.get('yMin')))
            txt = ''
            for ln in [x for x in parts if x]:
                txt = join_two(txt, ln)
            txt = gluefix.fix_fragments(txt)
            if txt.strip():
                blocks.append(Block(txt.strip(), hmax, last_xmax))
        pages.append(blocks)
    return pages


def single_text(blocks):
    if len(blocks) == 1:
        return blocks[0].text.strip()
    return None


def detect_structure(pages):
    n = len(pages)
    s = {
        'parts': [], 'part_name_pages': [], 'chapter_markers': [],
        'chapters': [], 'front_sections': [], 'skip_pages': [],
        'copyright_page': None, 'copyright_skip': 0,
        'notes': None, 'index': None, 'skip_from': None,
    }
    pending_part = None
    first_struct = None
    for i, bl in enumerate(pages, 1):
        t = single_text(bl)
        if not t:
            continue
        if PART_RE.match(t) and bl[0].h >= 13:
            pending_part = (i, t.rstrip('.'))
            first_struct = first_struct or i
            continue
        m = PARTNAME_RE.match(t)
        if m and m.group(1).strip():
            if pending_part:
                s['parts'].append({'page': pending_part[0], 'label': pending_part[1],
                                   'name': m.group(1).strip()})
                pending_part = None
            else:
                s['parts'].append({'page': i, 'label': '', 'name': m.group(1).strip()})
            s['part_name_pages'].append(i)
            s['chapter_markers'].append(i)
            first_struct = first_struct or i
            continue
        if CHAPTER_RE.match(t) and 13 <= bl[0].h <= 17:
            if pending_part:
                s['parts'].append({'page': pending_part[0], 'label': pending_part[1], 'name': ''})
                pending_part = None
            s['chapter_markers'].append(i)
            first_struct = first_struct or i
            continue

    if pending_part:
        s['parts'].append({'page': pending_part[0], 'label': pending_part[1], 'name': ''})

    for num, p in enumerate(sorted(s['chapter_markers']), 1):
        title, title_page = None, None
        bigs = [b for b in pages[p - 1] if b.h >= BIG]
        if bigs:
            title, title_page = bigs[0].text.strip(), p
        else:
            for j in range(p + 1, min(p + 4, n + 1)):
                bigs = [b for b in pages[j - 1] if b.h >= BIG]
                if bigs:
                    title, title_page = bigs[0].text.strip(), j
                    break
        if title:
            s['chapters'].append({'page': title_page, 'number': num, 'title': title})

    first = first_struct or n + 1
    for i in range(1, first):
        bl = pages[i - 1]
        if not bl:
            continue
        if any('Copyright' in b.text for b in bl) and s['copyright_page'] is None:
            s['copyright_page'] = i
            continue
        if bl[0].h >= BIG:
            t = bl[0].text.strip()
            if t.upper() == 'CONTENTS':
                s['skip_pages'].append(i)
            else:
                s['front_sections'].append({'page': i, 'title': t})

    notes_start = index_start = None
    for i, bl in enumerate(pages, 1):
        if not bl or bl[0].h < 13:
            continue
        u = bl[0].text.strip().upper()
        if u == 'NOTES' and notes_start is None:
            notes_start = i
        elif u == 'INDEX' and index_start is None:
            index_start = i

    toc_start = None
    for i in range(n, 0, -1):
        bl = pages[i - 1]
        if bl and bl[0].h >= BIG and bl[0].text.strip().lower() == 'table of contents':
            toc_start = i
        else:
            break
    if toc_start:
        s['skip_from'] = toc_start
    if notes_start:
        s['notes'] = {'start': notes_start,
                      'end': (index_start - 1) if index_start else (toc_start - 1 if toc_start else n)}
    if index_start:
        s['index'] = {'start': index_start, 'end': (toc_start - 1) if toc_start else n}

    s['skip_pages'] = sorted(set(s['skip_pages']) | set(s['part_name_pages'])
                             | set(s['chapter_markers']) | {1})
    return s


def build_html(pages, s, title, author):
    out = []
    state = {'idx': None, 'block': None}

    def h(level, text):
        out.append(f'<h{level}>{html.escape(text, quote=False)}</h{level}>')
        state['idx'] = state['block'] = None

    def para(text):
        out.append(f'<p>{html.escape(text, quote=False)}</p>')
        state['idx'] = len(out) - 1
        state['block'] = Block(text, 0, 0)

    def feed(b):
        if b.h >= 13:
            return
        letters = [c for c in b.text if c.isalpha()]
        if letters and all(c.isupper() for c in letters) and len(b.text) < 80:
            h(2 if b.h >= 8 else 3, b.text)
            return
        if state['idx'] is not None and state['block'] is not None:
            prev = state['block']
            t = prev.text.rstrip()
            ends_term = t.endswith(('.', '!', '?', '"', '\u201d', '\u2019', "'", ')'))
            if not (ends_term and prev.xmax < 480):
                merged = gluefix.fix_fragments(
                    join_two(html.unescape(out[state['idx']][3:-4]), b.text))
                out[state['idx']] = f'<p>{html.escape(merged, quote=False)}</p>'
                state['block'] = Block(merged, 0, b.xmax)
                return
        para(b.text)
        state['block'].xmax = b.xmax

    front = {x['page']: x['title'] for x in s['front_sections']}
    parts = {x['page']: x for x in s['parts']}
    chapters = {x['page']: x for x in s['chapters']}
    skip = set(s['skip_pages'])
    notes = s['notes']
    index = s['index']
    skip_from = s['skip_from']

    for i, bl in enumerate(pages, 1):
        if i in skip or (skip_from and i >= skip_from):
            continue
        if not bl:
            continue
        if i == s['copyright_page']:
            h(1, 'Copyright')
            for b in bl[s.get('copyright_skip', 0):]:
                feed(b)
            continue
        if i in front:
            h(1, front[i])
            for b in bl:
                feed(b)
            continue
        if i in parts:
            p = parts[i]
            label = (p['label'] + ': ' if p['label'] else '') + p['name']
            h(1, label.strip(': '))
            continue
        if i in chapters:
            c = chapters[i]
            h(1, f"Chapter {c['number']}: {c['title']}")
            for b in bl:
                feed(b)
            continue
        if notes and notes['start'] <= i <= notes['end']:
            if i == notes['start']:
                h(1, 'Notes')
                for b in bl[1:]:
                    if b.h <= 6 and len(b.text) < 40:
                        h(3, b.text)
                    else:
                        feed(b)
            else:
                for b in bl:
                    feed(b)
            continue
        if index and index['start'] <= i <= index['end']:
            continue
        for b in bl:
            feed(b)

    return ('<!DOCTYPE html><html><head><meta charset="utf-8">'
            f'<title>{html.escape(title, quote=False)}</title></head><body>\n'
            + '\n'.join(out) + '\n</body></html>\n')


def pdf_meta(path):
    title = author = None
    try:
        info = subprocess.run(['pdfinfo', str(path)], capture_output=True, text=True).stdout
        for line in info.splitlines():
            if line.startswith('Title:'):
                title = line.split(':', 1)[1].strip()
            elif line.startswith('Author:'):
                author = line.split(':', 1)[1].strip()
    except FileNotFoundError:
        pass
    return title, author


def main():
    ap = argparse.ArgumentParser(description='Convert a text-layer PDF to EPUB.')
    ap.add_argument('pdf')
    ap.add_argument('-o', '--output')
    ap.add_argument('--config', help='JSON structure overrides')
    ap.add_argument('--workdir', help='keep intermediate files here')
    ap.add_argument('--title')
    ap.add_argument('--author')
    ap.add_argument('--lang', default='en')
    ap.add_argument('--detect-only', action='store_true')
    ap.add_argument('--emit-config', help='write detected structure as JSON')
    ap.add_argument('--no-gluefix', action='store_true')
    args = ap.parse_args()

    pdf = Path(args.pdf).expanduser().resolve()
    if not pdf.exists():
        sys.exit(f'not found: {pdf}')
    if not args.detect_only and not args.output:
        sys.exit('need -o/--output')

    work = Path(args.workdir).expanduser() if args.workdir else Path(tempfile.mkdtemp(prefix='pdf2epub-'))
    work.mkdir(parents=True, exist_ok=True)
    bbox = work / 'bbox.html'
    subprocess.run(['pdftotext', '-bbox-layout', str(pdf), str(bbox)], check=True)

    pages = parse_pages(bbox)
    s = detect_structure(pages)
    if args.config:
        override = json.loads(Path(args.config).read_text(encoding='utf-8'))
        for k, v in override.items():
            if k in ('title', 'author', 'lang'):
                continue
            s[k] = v

    print(f'pages: {len(pages)}')
    for p in s['parts']:
        print(f"  part  p{p['page']}: {p['label']} {p['name']}".rstrip())
    for c in s['chapters']:
        print(f"  ch{c['number']:<2}  p{c['page']}: {c['title']}")
    if s['notes']:
        print(f"  notes p{s['notes']['start']}-{s['notes']['end']}")
    if s['index']:
        print(f"  index p{s['index']['start']}-{s['index']['end']}")
    if s['front_sections']:
        print('  front: ' + ', '.join(f"p{x['page']} {x['title']}" for x in s['front_sections']))

    if args.emit_config:
        cfg = dict(s)
        t, a = pdf_meta(pdf)
        cfg['title'] = args.title or t or pdf.stem
        cfg['author'] = args.author or a or ''
        cfg['lang'] = args.lang
        Path(args.emit_config).write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding='utf-8')
        print(f'wrote {args.emit_config}')
    if args.detect_only:
        return

    t, a = pdf_meta(pdf)
    title = args.title or t or pdf.stem
    author = args.author or a or ''

    doc = build_html(pages, s, title, author)
    (work / 'book.html').write_text(doc, encoding='utf-8')
    if not args.no_gluefix:
        doc = gluefix.fix_html(doc, work, verbose=True)
        (work / 'book.fixed.html').write_text(doc, encoding='utf-8')

    out = Path(args.output).expanduser()
    cmd = ['pandoc', str(work / ('book.fixed.html' if not args.no_gluefix else 'book.html')),
           '-f', 'html', '-t', 'epub3', '-o', str(out),
           '--metadata', f'title={title}', '--metadata', f'author={author}',
           '--metadata', f'lang={args.lang}', '--toc', '--toc-depth=2', '--split-level=1']
    subprocess.run(cmd, check=True)
    print(f'wrote {out}')


if __name__ == '__main__':
    main()
