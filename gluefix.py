#!/usr/bin/env python3
"""Repair PDF text-layer damage: glued words, dropped letters, broken hyphens.

The PDF text layer produced by calibre/ABBYY often loses spaces at line breaks,
so "decision making" becomes "decisionmaking".  This module finds tokens the
system spell checker rejects and tries (a) its spelling suggestions, then
(b) a dictionary-driven split into two or three real words.
"""
import difflib
import os
import re
import subprocess
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOKEN_RE = re.compile(r"(?<!['\u2019\-])[A-Za-z]{8,}")
DICT_FILES = ('/usr/share/dict/web2', '/usr/share/dict/web2a', '/usr/share/dict/propernames')

_SHORT = '''all and the for not but with from that this his her its our their was were has have had
are been will would can could may might must shall should who what when where which how why if so no up out
off on in to of or as at by is it be do we he she they you i a an more than then them some any one two new old
own only also such very well even most much many both each other into over under about after before between
through during against'''
SHORT_OK = set(_SHORT.split())


def _load_words():
    words = set()
    for fn in DICT_FILES:
        try:
            with open(fn, encoding='utf-8', errors='ignore') as f:
                words |= {w.strip().lower() for w in f if w.strip()}
        except OSError:
            pass
    return words


WORDS = _load_words()


def dict_ok(w):
    w = w.lower()
    if w in WORDS:
        return True
    for suf, rep in (('ing', ''), ('ies', 'y'), ('ied', 'y'), ('es', ''),
                     ('ed', ''), ('ly', ''), ('ment', ''), ('ness', ''),
                     ('tion', ''), ('s', '')):
        if len(w) - len(suf) >= 3 and w.endswith(suf):
            st = w[:-len(suf)] + rep
            if st in WORDS or st + 'e' in WORDS:
                return True
            if len(st) > 2 and st[-1] == st[-2] and st[:-1] in WORDS:
                return True
    return False


FRAG_RE = re.compile(r'\b([A-Za-z]{1,6}) ([a-z][A-Za-z]+)\b')


def fix_fragments(text):
    """Merge a word split by a lost hyphen inside a line, e.g. 'uni versities'."""
    def repl(m):
        a, b = m.group(1), m.group(2)
        if not dict_ok(a) and dict_ok(a + b):
            return a + b
        return m.group(0)
    prev = None
    while prev != text:
        prev = text
        text = FRAG_RE.sub(repl, text)
    return text


def ensure_tools(workdir):
    """Compile the two tiny Swift helpers on first use (macOS only)."""
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    bins = {}
    for name in ('spell', 'guess'):
        src = HERE / 'swift' / f'{name}.swift'
        out = workdir / f'{name}bin'
        if not out.exists() or out.stat().st_mtime < src.stat().st_mtime:
            subprocess.run(['swiftc', '-O', str(src), '-o', str(out)], check=True)
        bins[name] = str(out)
    return bins


def _run(cmd, words):
    if not words:
        return {}
    p = subprocess.run(cmd, input='\n'.join(words), text=True, capture_output=True)
    out = {}
    for line in p.stdout.splitlines():
        if '\t' in line:
            k, v = line.split('\t', 1)
            out[k] = v
    return out


def fix_html(html, workdir, verbose=False):
    bins = ensure_tools(workdir)
    parts = re.split(r'(<[^>]+>)', html)
    freq = Counter(w.lower() for seg in parts if not seg.startswith('<')
                   for w in re.findall(r'[A-Za-z]+', seg))
    tokens = set()
    for seg in parts:
        if not seg.startswith('<'):
            tokens.update(TOKEN_RE.findall(seg))

    whole = _run([bins['spell']], sorted(tokens))
    bad = {t for t in tokens if whole.get(t) == '0' and not dict_ok(t)}
    if not bad:
        return html
    guesses = _run([bins['guess']], sorted(bad))

    words_to_check, all_guesses = set(), {}
    for t in bad:
        gs = [x for x in (guesses.get(t, '') or '').split('|') if x]
        all_guesses[t] = gs
        for g in gs:
            words_to_check.update(w for w in re.split(r'[\s\-]+', g) if w)
        n = len(t)
        for i in range(2, n - 1):
            words_to_check.add(t[:i])
            for j in range(i + 2, n):
                words_to_check.add(t[i:j])
                words_to_check.add(t[j:])
        for i in range(4, n - 3):
            if t[i].isupper() and t[i - 1].islower():
                words_to_check.add(t[:i])
                words_to_check.add(t[i:])

    need = sorted(w for w in words_to_check if not dict_ok(w))
    sp = _run([bins['spell']], need)

    def ok(w):
        return dict_ok(w) or sp.get(w) == '1'

    def freq_ok(w):
        return w.lower() in SHORT_OK or freq[w.lower()] >= 1

    def segment(tok):
        n = len(tok)
        for i in range(4, n - 3):
            if tok[i].isupper() and tok[i - 1].islower():
                a, b = tok[:i], tok[i:]
                if a[:1].isupper() and b[:1].isupper() and ok(a) and ok(b) \
                        and freq_ok(a) and freq_ok(b):
                    return (a, b)
        best = None
        for i in range(2, n - 1):
            for j in (None,) + tuple(range(i + 2, n)):
                ps = (tok[:i], tok[i:]) if j is None else (tok[:i], tok[i:j], tok[j:])
                if any(len(p) < 4 and p.lower() not in SHORT_OK for p in ps):
                    continue
                if not all(ok(p) and freq_ok(p) for p in ps):
                    continue
                score = sum(min(freq[p.lower()], 500) for p in ps)
                key = (len(ps), -score)
                if best is None or key < best[0]:
                    best = (key, ps)
        return best[1] if best else None

    fix = {}
    for t in bad:
        cands = []
        for g in all_guesses.get(t, []):
            g2 = re.sub(r'[\u2010\-]+', ' ', g).strip()
            ws = g2.split()
            if not ws or not all(ok(w) and freq_ok(w) for w in ws):
                continue
            r = difflib.SequenceMatcher(None, t.lower(), g2.lower()).ratio()
            if r < 0.85 or (len(ws) == 1 and abs(len(g2) - len(t)) > 1):
                continue
            if len(ws) == 1 and t.lower().startswith(g2.lower()):
                continue
            score = r + (0.02 if g2[:1].lower() == t[:1].lower() else 0) + (0.01 if len(ws) > 1 else 0)
            cands.append((score, g2))
        if cands:
            fix[t] = max(cands)[1]
            continue
        seg = segment(t)
        if seg:
            fix[t] = ' '.join(seg)

    for i, seg in enumerate(parts):
        if not seg.startswith('<'):
            parts[i] = TOKEN_RE.sub(lambda m: fix.get(m.group(0), m.group(0)), seg)

    if verbose:
        print(f'[gluefix] tokens={len(tokens)} bad={len(bad)} fixed={len(fix)}')
    return ''.join(parts)


if __name__ == '__main__':
    import sys
    src, dst = sys.argv[1], sys.argv[2]
    Path(dst).write_text(fix_html(Path(src).read_text(encoding='utf-8'), '/tmp', verbose=True),
                         encoding='utf-8')
