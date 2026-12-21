#!/usr/bin/env python3
"""Build wrapped.html, a story-card recap of one developer year.

Usage: python3 wrapped.py --data DIR/data.json [--story DIR/story.json] --out DIR/wrapped.html

Reads only data.json (written by collect.py) and the optional story.json (schema in story.schema.md).
Python 3 standard library only. No network.
Computed cards come from data.json. Story cards come from story.json and appear only when it has their section.
A card without data is left out.
"""
import argparse
import fnmatch
import hashlib
import html
import json
import math
import re
import statistics
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta


def E(s):
    # Data text can hold links. The page must not hold a link scheme, so the scheme goes.
    return html.escape(re.sub(r'(?i)https?://', '', str(s)))


# ---------- story.json validation ----------
ICON_NAMES = ('arm', 'small_arm', 'industrial_arm', 'dual_arm', 'humanoid', 'mobile', 'sim', 'camera')


def S(n, req=True, word=None, fmt=None):
    return {'t': 's', 'n': n, 'req': req, 'word': word, 'fmt': fmt}


def L(item, mx, mn=0, req=True):
    return {'t': 'l', 'item': item, 'mx': mx, 'mn': mn, 'req': req}


def O(fields, req=True):
    return {'t': 'o', 'f': fields, 'req': req}


# Limits come from the layout at 1280x800 and 390x844. story.schema.md states the same limits.
STORY = O({
    'person': S(60, req=False),
    'title': S(14, req=False, word=10),
    'title_accent': S(14, req=False, word=10),
    'chapters': L(O({'title': S(28, word=14), 'bullets': L(S(110), 3), 'mrs': L(S(300), 6)}), 4, req=False),
    'streams': L(O({'name': S(32), 'patterns': L(S(120), 40, mn=1)}), 12, req=False),
    'streams_note': S(110, req=False),
    'platforms': L(O({'name': S(16), 'note': S(26), 'first': S(10, fmt='date'), 'icon': S(20, fmt='icon')}), 8, req=False),
    'first_times': L(O({'when': S(6), 'text': S(60), 'evidence': S(60, req=False)}), 9, req=False),
    'milestones': L(O({'date': S(10, fmt='date_or_empty'), 'text': S(70)}), 9, req=False),
    'struggles': L(O({'title': S(32), 'text': S(240)}), 3, req=False),
    'faster': L(O({'lead': S(40), 'text': S(160, req=False)}), 4, req=False),
    'next_year': L(O({'lead': S(60), 'text': S(140, req=False)}), 3, req=False),
    'developer_type': O({'name': S(24, word=12), 'line': S(120), 'chips': L(S(70), 3), 'badge': L(S(18), 5, mn=1)}, req=False),
}, req=False)


def check(v, spec, path, errs):
    t = spec['t']
    if t == 's':
        if not isinstance(v, str):
            return errs.append(f'{path}: must be a string, got {type(v).__name__}')
        if spec['req'] and spec['fmt'] != 'date_or_empty' and not v.strip():
            errs.append(f'{path}: text is blank. Write a text or remove the item')
        if len(v) > spec['n']:
            errs.append(f'{path}: text has {len(v)} characters, the limit is {spec["n"]}')
        if spec['word'] and any(len(w) > spec['word'] for w in v.split()):
            errs.append(f'{path}: a word is longer than {spec["word"]} characters')
        if ';' in v:
            errs.append(f'{path}: semicolon found. Write two sentences')
        if re.search(r'(?i)https?://', v):
            errs.append(f'{path}: a link is not allowed')
        if spec['fmt'] in ('date', 'date_or_empty') and not (v == '' and spec['fmt'] == 'date_or_empty'):
            try:
                date.fromisoformat(v)
            except ValueError:
                errs.append(f'{path}: must be a date YYYY-MM-DD' + (' or ""' if spec['fmt'] == 'date_or_empty' else ''))
        if spec['fmt'] == 'icon' and v not in ICON_NAMES:
            errs.append(f'{path}: unknown icon "{v}". Use one of: {", ".join(ICON_NAMES)}')
    elif t == 'l':
        if not isinstance(v, list):
            return errs.append(f'{path}: must be a list, got {type(v).__name__}')
        if len(v) > spec['mx']:
            errs.append(f'{path}: {len(v)} items, the limit is {spec["mx"]}')
        if len(v) < spec['mn']:
            errs.append(f'{path}: needs at least {spec["mn"]} item(s)')
        for i, x in enumerate(v):
            check(x, spec['item'], f'{path}[{i}]', errs)
    else:
        if not isinstance(v, dict):
            return errs.append(f'{path}: must be an object, got {type(v).__name__}')
        for key in v:
            if key not in spec['f']:
                errs.append(f'{path or "story.json"}: unknown key "{key}". Allowed: {", ".join(spec["f"])}')
        for key, sub in spec['f'].items():
            if key in v:
                check(v[key], sub, f'{path}.{key}' if path else key, errs)
            elif sub['req']:
                errs.append(f'{path or "story.json"}: missing key "{key}"')


def validate_story(story, D):
    errs = []
    check(story, STORY, '', errs)
    if not errs:
        titles = {m['title'].strip() for m in D['mrs']['items']}
        for i, c in enumerate(story.get('chapters', [])):
            for j, t in enumerate(c['mrs']):
                if t.strip() not in titles:
                    errs.append(f'chapters[{i}].mrs[{j}]: no MR or PR with the title "{t}" in data.json. Copy the title exactly')
        nq = len(periods(D))
        if len(story.get('chapters', [])) > nq:
            errs.append(f'chapters: {len(story["chapters"])} chapters, but data.json has {nq} period(s) with months. '
                        + (f'Write at most {nq} chapter(s)' if nq else 'Remove the chapters'))
    return errs


def periods(D):
    """The quarters that have months. A short range has empty quarters, and a chapter needs months."""
    return [q for q in D['quarters'] if q['months']]


# ---------- html helpers ----------
def n(v, dec=0):
    """Count-up number. The final value is in the text, the script only animates it."""
    v = float(v)  # a hand-edited data.json can hold a string here
    return f'<span class="n" data-n="{v:.{dec}f}" data-d="{dec}">{v:,.{dec}f}</span>'


def k(v):
    v = float(v)
    if v < 1000:
        return f'{v:,.0f}'
    return f'{v / 1000:.1f}k' if v < 100000 else f'{v / 1000:.0f}k'


def card(i, theme, body, kick='', motif='', attrs=''):
    kk = f'<p class="kick rv">{E(kick)}</p>' if kick else ''
    bg = f'<div class="bg" aria-hidden="true">{motif}</div>' if motif else ''
    return f'<section id="c{i}" class="{theme}"{attrs}>{bg}<div class="in">{kk}{body}</div></section>'


def words(text, j0=0):
    """Each word in a mask, so that the word can slide in."""
    return ' '.join(f'<span class="w"><span style="--j:{j}">{E(w)}</span></span>' for j, w in enumerate(text.split(), j0))


def kt(text, cls=''):
    return f'<h2 class="kt {cls}">{words(text)}</h2>'


def chips(items, cls='chips rv'):
    return f'<div class="{cls}">' + ''.join(f'<span style="--k:{j}">{t}</span>' for j, t in enumerate(items)) + '</div>'


def bold_numbers(s):
    return re.sub(r'\d[\d.,]*k?', lambda m: f'<b>{m[0]}</b>', E(s))


def marq(titles):
    """Ticker of MR titles. Without the anim class it is a static wrap of chips."""
    one = ''.join(f'<span style="--k:{j}">{E(t)}</span>' for j, t in enumerate(titles))
    return f'<div class="marq rv"><div class="mt"><div class="chips">{one}</div><div class="chips dup" aria-hidden="true">{one}</div></div></div>'


def hbars(rows, fmt=str):
    maxv = max(v for _, v in rows) or 1
    return '<div class="hbars">' + ''.join(
        f'<div class="hb rv"><span class="hl">{label}</span><span class="track"><span class="fill" '
        f'style="width:{max(1.5, 100 * v / maxv):.1f}%"></span></span><span class="hv">{fmt(v)}</span></div>' for label, v in rows) + '</div>'


def vbars(rows):
    maxv = max(v for _, v in rows) or 1
    cols = [f'<div class="vc" title="{E(label)}: {v:,}"><span class="vv">{v:,}</span><span class="vt"><span class="vf" '
            f'style="height:{max(1.5, 100 * v / maxv):.1f}%;--k:{i}"></span></span><span class="vl">{E(label)}</span></div>'
            for i, (label, v) in enumerate(rows)]
    return f'<div class="vbars rv" style="--cols:{len(rows)}">' + ''.join(cols) + '</div>'


def heat_svg(days, start, end, lab):
    """Calendar heat map: one column for each week, Monday on top, levels by quartiles of the active days."""
    totals = {d: sum(v.values()) for d, v in days.items()}
    nonzero = sorted(x for x in totals.values() if x)
    q = statistics.quantiles(nonzero, n=4, method='inclusive') if len(nonzero) >= 2 else [max(nonzero, default=1)] * 3
    cell, gap, left, top = 11, 3, 32, 18
    step = cell + gap
    first_monday = start - timedelta(days=start.weekday())
    ncols = (end - first_monday).days // 7 + 1
    width, height = left + ncols * step, top + 7 * step
    parts = [f'<text x="{left - 6}" y="{top + i * step + cell - 2}" text-anchor="end">{name}</text>'
             for i, name in ((0, 'Mon'), (2, 'Wed'), (4, 'Fri'))]
    month_cols = []
    for col in range(ncols):
        for r in range(7):
            d = first_monday + timedelta(days=col * 7 + r)
            if start <= d <= end and (d.day == 1 or d == start):
                month_cols.append((col, d))
                break
    for i, (col, d) in enumerate(month_cols):
        # Skip a partial first month when the next label is too close.
        if i == 0 and d.day != 1 and len(month_cols) > 1 and month_cols[1][0] - col < 3:
            continue
        parts.append(f'<text x="{left + col * step}" y="{top - 6}">{d:%b}</text>')
    for d, v in sorted(days.items()):
        delta = (d - first_monday).days
        lv = 0 if not totals[d] else 1 + sum(totals[d] > t for t in q)
        split = ', '.join(f'{lab(s)} {c}' for s, c in v.items() if c)
        tip = f'{d:%a} {d.isoformat()}: {totals[d]}' + (f' ({split})' if split else '')
        parts.append(f'<rect class="l{lv}" style="--c:{delta // 7}" x="{left + delta // 7 * step}" y="{top + delta % 7 * step}" '
                     f'width="{cell}" height="{cell}" rx="2"><title>{E(tip)}</title></rect>')
    # A short range gives few columns: the max width keeps the cells at a sane size.
    return f'<svg class="heat" viewBox="0 0 {width} {height}" style="max-width:{width * 2.6:.0f}px">' + ''.join(parts) + '</svg>'


def polar(hrs, unit='events'):
    """24-hour polar bar chart: 00 at the top, clockwise, the peak hour highlighted."""
    c, r0, r1 = 230, 66, 196
    mx = max(hrs)
    peak = hrs.index(mx)

    def p(r, deg):
        a = math.radians(deg)
        return f'{c + r * math.sin(a):.1f} {c - r * math.cos(a):.1f}'
    out = [f'<circle class="pg" cx="{c}" cy="{c}" r="{r0 + (r1 - r0) * f:.1f}"/>' for f in (.25, .5, .75, 1)]
    wedges = []
    for h, v in enumerate(hrs):
        a0, a1, r = h * 15 + 1.6, h * 15 + 13.4, r0 + (r1 - r0) * v / mx
        wedges.append(f'<path class="pw{" pk" if h == peak else ""}" style="--k:{h}" d="M{p(r0, a0)}L{p(r, a0)}A{r:.1f} {r:.1f} 0 0 1 {p(r, a1)}'
                      f'L{p(r0, a1)}A{r0} {r0} 0 0 0 {p(r0, a0)}Z"><title>{h:02d}:00: {v} {unit}</title></path>')
    assert len(wedges) == 24 and wedges[peak].startswith('<path class="pw pk"')
    for h in (0, 6, 12, 18):
        x, y = p(r1 + 20, h * 15).split()
        out.append(f'<text class="pl" x="{x}" y="{y}">{h:02d}</text>')
    out.append(f'<text class="pc" x="{c}" y="{c - 4}">{peak}:00</text><text class="ps" x="{c}" y="{c + 24}">{hrs[peak]} {unit}</text>')
    return (f'<svg class="polar rv" viewBox="0 0 {2 * c} {2 * c}" role="img" aria-label="{unit.capitalize()} by hour of the day">'
            + ''.join(out[:4]) + ''.join(wedges) + ''.join(out[4:]) + '</svg>')


def starburst(points=14, ro=100, ri=82):
    pts = []
    for j in range(points * 2):
        r, a = (ro if j % 2 == 0 else ri), math.pi * j / points
        pts.append(f'{100 + r * math.sin(a):.1f},{100 - r * math.cos(a):.1f}')
    return ' '.join(pts)


# ---------- motifs (decorative background layers, aria-hidden) ----------
BLOBS = '<i class="blob b1"></i><i class="blob b2"></i><i class="blob b3"></i>'
RINGS = ('<svg class="rings" viewBox="-100 -100 200 200">'
         + ''.join(f'<circle r="{r}"{" class=dash" if j % 2 else ""}/>' for j, r in enumerate((22, 38, 54, 70, 86, 99))) + '</svg>')
STRIPES = '<i class="stripes"></i>'
DOTS = '<i class="dots"></i>'
GRID = '<i class="grid"></i>'
RAYS = '<i class="rays"></i>'
SPEED = '<i class="speed">' + '<b></b>' * 7 + '</i>'
STAR = f'<svg class="star" viewBox="0 0 200 200"><polygon points="{starburst(12, 100, 70)}"/></svg>'


def ticker(text):
    return '<div class="tick"><span>' + E(f'{text} ✦ ') * 4 + '</span></div>'


def ghost(t):
    return f'<span class="ghost">{E(t)}</span>'


def badge(ring_words):
    ring = ' ✦ '.join(ring_words) + ' ✦'
    return ('<svg class="badge rv" viewBox="0 0 200 200" aria-hidden="true"><defs><path id="bpath" d="M100 100m-80 0a80 80 0 1 1 160 0a80 80 0 1 1-160 0"/></defs>'
            f'<g class="spin"><polygon class="bs" points="{starburst(18, 99, 92)}"/>'
            f'<text class="bt"><textPath href="#bpath" textLength="500" lengthAdjust="spacing">{E(ring)}</textPath></text></g>'
            '<circle class="bc" cx="100" cy="100" r="54"/>'
            '<g transform="translate(66 64) scale(1.06)" class="bi"><g fill="none" stroke="currentColor" stroke-width="5" stroke-linecap="round" stroke-linejoin="round">'
            '<path d="M12 56h30M20 56v-8h14v8M27 48V34l15-14 10 6"/><path d="M52 26l5 7M52 26l7-3"/></g>'
            '<circle cx="27" cy="34" r="4.5" fill="currentColor"/><circle cx="42" cy="20" r="4.5" fill="currentColor"/></g></svg>')


def ico(paths, dots_=''):
    return (f'<svg class="ico" viewBox="0 0 64 64" aria-hidden="true"><g fill="none" stroke="currentColor" stroke-width="4.5" '
            f'stroke-linecap="round" stroke-linejoin="round">{paths}</g>{dots_}</svg>')


def dots(*xy, r=4):
    return ''.join(f'<circle cx="{x}" cy="{y}" r="{r}"/>' for x, y in xy)


ICONS = {  # the fixed icon set for the platforms card
    'mobile': ico('<rect x="14" y="20" width="36" height="28" rx="8"/><path d="M32 20v-8M24 56l2-8M40 56l-2-8M8 32v6M56 32v6"/>',
                  dots((32, 10), (25, 33), (39, 33), r=3.5)),
    'sim': ico('<rect x="6" y="6" width="52" height="52" rx="6" stroke-dasharray="7 6"/><path d="M18 50h20M28 50V38l10-10 8 6"/>',
               dots((28, 38), (38, 28), r=3.5)),
    'dual_arm': ico('<path d="M24 56h16M32 56V38M32 38l-10-12-12 6M32 38l10-12 12 6M10 32v7M54 32v7"/>', dots((32, 38), (22, 26), (42, 26))),
    'arm': ico('<path d="M12 56h30M20 56v-8h14v8M27 48V34l15-14 10 6"/><path d="M52 26l5 7M52 26l7-3"/>', dots((27, 34), (42, 20), r=4.5)),
    'humanoid': ico('<circle cx="32" cy="12" r="6"/><path d="M22 24h20v18H22zM22 27l-9 11 3 11M42 27l9 11-3 11M27 42v14M37 42v14"/>'),
    'small_arm': ico('<path d="M14 56h22M24 56V44l12-12 12 6M48 38v8"/><circle cx="24" cy="44" r="6"/><circle cx="36" cy="32" r="6"/>'),
    'industrial_arm': ico('<path d="M8 57h34M14 57v-7h22v7M20 50V40h10v10M25 40L40 16l15 9M55 25v9" stroke-width="6"/>', dots((25, 40), (40, 16), r=3)),
    'camera': ico('<rect x="8" y="20" width="48" height="32" rx="6"/><path d="M22 20l4-8h12l4 8"/><circle cx="32" cy="36" r="9"/>'),
}
assert set(ICONS) == set(ICON_NAMES)
THEMES = ['t-blue', 't-orange', 't-teal', 't-pink']
DAYS7 = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']


def month_name(m, fmt='%b'):
    return datetime.strptime(m, '%Y-%m').strftime(fmt)


def month_range(ms):
    a, b = datetime.strptime(ms[0], '%Y-%m'), datetime.strptime(ms[-1], '%Y-%m')
    if a.year != b.year:
        return f'{a:%b %Y} – {b:%b %Y}'
    return f'{a:%b} – {b:%b %Y}' if a != b else f'{a:%b %Y}'


def pct(v, total):
    return '<1%' if 100 * v / total < 0.5 else f'{100 * v / total:.0f}%'


def lab(s):
    return 'GitHub' if s == 'github' else s


def commit_chain(cm):
    """From all commits with the person's name to the counted commits. A term that is 0 is left out."""
    if not cm.get('items'):
        return ''
    named, total = len(cm['items']), int(cm['total'])
    merge, squash = int(cm.get('merge_commits_left_out', 0)), int(cm.get('squash_only_groups_left_out', 0))
    auto = int(cm.get('auto_left_out') or 0)
    copies = named - merge - squash - auto - total
    if copies < 0 or named == total:
        return ''
    terms = [f'{v:,} {t}' for v, t in ((merge, 'merge commits'), (copies, 'copies (rebase or a second host)'),
                                       (squash, 'automatic squash commits'), (auto, 'pre-commit updates')) if v]
    terms = ', '.join(terms[:-1]) + ' and ' + terms[-1] if len(terms) > 1 else terms[0]
    return f'{named:,} commits with your name. Without {terms}: {total:,}.'


assert commit_chain({'items': [0] * 1189, 'total': 792, 'merge_commits_left_out': 144, 'squash_only_groups_left_out': 82}) == (
    '1,189 commits with your name. Without 144 merge commits, 171 copies (rebase or a second host) and 82 automatic squash commits: 792.')
assert commit_chain({'items': [0] * 10, 'total': 8, 'merge_commits_left_out': 2}) == '10 commits with your name. Without 2 merge commits: 8.'
assert commit_chain({'items': [0] * 12, 'total': 8, 'merge_commits_left_out': 2, 'auto_left_out': 1}) == (
    '12 commits with your name. Without 2 merge commits, 1 copies (rebase or a second host) and 1 pre-commit updates: 8.')


def median_hour(hrs):
    half, c = sum(hrs) / 2, 0
    for h, v in enumerate(hrs):
        c += v
        if c >= half:
            return h


def coder_type(h):
    # 00:00 to 04:59 is the end of a late night, not an early morning.
    if 5 <= h < 9:
        return 'Early bird'
    return 'Morning coder' if 9 <= h < 12 else 'Midday coder' if 12 <= h < 15 else 'Afternoon coder' if 15 <= h < 19 else 'Night owl'


assert median_hour([0] * 9 + [5, 1] + [0] * 13) == 9 and median_hour([0] * 13 + [1, 1, 1] + [0] * 8) == 14
assert [coder_type(h) for h in (2, 6, 10, 13, 16, 20)] == ['Night owl', 'Early bird', 'Morning coder', 'Midday coder', 'Afternoon coder', 'Night owl']


def stream_of(p, streams):
    """The name of the first work stream with a pattern that matches the project path. None when no stream matches."""
    return next((s['name'] for s in streams if any(fnmatch.fnmatch(p['project'], pat) for pat in s['patterns'])), None)


def day_rank(D, streams):
    """Streams (story) or repos (no story) by the number of different dates of their projects. None for old data without dates.
    Projects without a work stream do not take a rank. Their dates are in the group None at the end."""
    items = D['projects']['items']
    if not items or not all(isinstance(p.get('dates'), list) for p in items):
        return None
    groups = defaultdict(set)
    for p in items:
        key = stream_of(p, streams) if streams else p['project'].split('/')[-1]
        groups[key].update(str(d)[:10] for d in p['dates'])
    return sorted(((s, sorted(ds)) for s, ds in groups.items() if ds and s is not None), key=lambda x: (-len(x[1]), x[0])) + (
        [(None, sorted(groups[None]))] if groups.get(None) else [])


assert day_rank({'projects': {'items': [{'project': 'a/x', 'dates': ['2031-01-02']}, {'project': 'b/x', 'dates': ['2031-01-02', '2031-01-03']},
                                        {'project': 'c/y', 'dates': ['2031-01-05']}]}}, None) == [('x', ['2031-01-02', '2031-01-03']), ('y', ['2031-01-05'])]
assert day_rank({'projects': {'items': [{'project': 'a/x', 'dates': ['2031-01-02', '2031-01-04']}, {'project': 'b/y', 'dates': ['2031-01-03']}]}},
                [{'name': 'Y', 'patterns': ['b/*']}]) == [('Y', ['2031-01-03']), (None, ['2031-01-02', '2031-01-04'])]


def quiz_choices(ranked):
    """The first rank and three of the ranks 2 to 6, in an order from a hash of the names, so that the build is repeatable."""
    def hk(s):
        return hashlib.md5(s.encode('utf-8')).hexdigest()
    choices = sorted([ranked[0][0]] + sorted((s for s, _ in ranked[1:6]), key=hk)[:3], key=hk)
    return choices, choices.index(ranked[0][0])


def pair_tiles(pair, mrw):
    """Small tiles on the agents card from prompts.pair. Empty for old data."""
    if not isinstance(pair, dict):
        return ''
    one = {'MRs': 'MR', 'PRs': 'PR'}.get(mrw, 'MR or PR')
    t = []
    if pair.get('per_merged_mr') is not None:
        t.append((f'{float(pair["per_merged_mr"]):.1f}', f'prompts for each merged {one}'))
    if int(pair.get('streak_days') or 0):
        t.append((n(int(pair['streak_days'])), 'days in a row with prompts'))
    if pair.get('top_hour') is not None:
        t.append((f'{int(pair["top_hour"]):02d}:00', 'busiest prompt hour'))
    return (f'<div class="tiles mini" style="--tc:{len(t)}">' + ''.join(f'<div class="tile rv"><div class="mid">{v}</div><p>{x}</p></div>' for v, x in t)
            + '</div>') if t else ''


MEM_ORDER = ('most_commits', 'longest_day', 'latest_night', 'most_merged', 'most_prompts', 'earliest_morning')


def memorable(D, mrw):
    """Up to 4 entries of the 'Days to remember' card: (date, value, unit, sentence, title)."""
    by = {x.get('kind'): x for x in D.get('memorable') or [] if isinstance(x, dict) and x.get('date')}
    out = []
    for kd in MEM_ORDER:
        x = by.get(kd)
        if not x or (kd in ('latest_night', 'earliest_morning') and not x.get('time')) or (kd not in ('latest_night', 'earliest_morning') and x.get('value') is None):
            continue
        d = date.fromisoformat(str(x['date'])[:10])
        if kd in ('latest_night', 'earliest_morning'):
            val, unit = str(x['time'])[:5], ''
        elif kd == 'longest_day':
            val, unit = f'{float(x["value"]):.1f} h', 'from first to last commit'
        else:
            val, unit = f'{int(x["value"]):,}', {'most_commits': 'commits', 'most_merged': f'{mrw} merged', 'most_prompts': 'prompts'}[kd]
        sentence = {'most_commits': 'Your day with the most commits.', 'longest_day': 'Your longest day of commits.',
                    'latest_night': 'Your latest commit of a night.', 'earliest_morning': 'Your earliest commit of a morning.',
                    'most_merged': f'Your day with the most {mrw} merged.', 'most_prompts': 'Your day with the most prompts.'}[kd]
        t = str((x.get('titles') or [''])[0] or '')
        out.append((f'{d:%a} {d.day} {d:%b}', val, unit, sentence, t if len(t) <= 70 else t[:69].rstrip() + '…'))
    return out[:4]


def check_data(D):
    """Internal consistency of data.json. The page stops on a broken data set, not on a personal value."""
    days, tot = D['days'], D['totals']
    for s, v in tot['by_source'].items():
        assert sum(x.get(s, 0) for x in days.values()) == v, f'day sum of {s} is not {v}'
    assert sum(tot['by_source'].values()) == tot['contributions'], 'source sums do not add up to the contributions'
    assert sum(1 for x in days.values() if sum(x.values())) == tot['active_days'], 'active days do not match the days'


# ---------- page ----------
def build(D, story):
    st = story or {}
    rng = D['meta']['range']
    start, end = date.fromisoformat(rng['from']), date.fromisoformat(rng['to'])
    ndays = (end - start).days + 1
    year = str(end.year)
    t1, t2 = st.get('title', f'Your {year}'), st.get('title_accent', 'in code')
    tot, mr = D['totals'], D['mrs']
    mt = mr['totals']
    kinds = set(mt.get('by_kind', {}))
    mrw = 'MRs and PRs' if len(kinds) > 1 else 'PRs' if kinds == {'github_pr'} else 'MRs'
    sources = D['meta']['sources']
    hours, wds = [int(x) for x in D['clock']['hours']], [int(x) for x in D['clock']['weekdays']]
    P = D.get('prompts')
    lines = D['lines']
    cards = []
    add = cards.append

    used = [lab(s.split(':', 1)[1]) if s.startswith('gitlab:') else {'github': 'GitHub', 'local_git': 'local git', 'prompts': 'prompt history'}.get(s, s)
            for s, ok in sources.items() if ok]
    add(('t-ink', f'<h1 class="cover kt">{words(t1)}<br><em>{words(t2, len(t1.split()))}</em></h1>'
         f'<p class="sub rv">{start:%d %b %Y} – {end:%d %b %Y}</p>'
         f'<p class="sub rv">{NO_ACTIVITY if no_activity(D) else f"{len(used)} sources. {ndays} days."}</p>'
         + ('' if no_activity(D) or int(tot['active_days']) >= 14 else
            f'<p class="sub rv">Short range: {int(tot["active_days"])} active days. Some cards are left out.</p>')
         + '<p class="hint rv">Tap, swipe or scroll ↓</p>', '',
         BLOBS + ticker(f'{year} {t2.upper()}')))

    if tot['contributions']:
        bs = tot['by_source']
        add(('t-lime', f'<div class="two"><div class="rv"><div class="big">{n(tot["active_days"])}</div><p class="lbl">active days</p></div>'
             f'<div class="rv"><div class="big">{n(tot["contributions"])}</div><p class="lbl">contributions</p></div></div>'
             '<p class="line rv">' + ' · '.join(f'{E(lab(s))} <b>{int(v):,}</b>' for s, v in bs.items() if v) + '</p>'
             f'<p class="small rv">You showed up on {100 * tot["active_days"] / ndays:.0f}% of the {ndays} days.</p>'
             '<p class="note rv">An active day has one or more counted events on any host. A day with only local commits is not active.</p>',
             'The big number', RINGS))

        days = {date.fromisoformat(d): v for d, v in D['days'].items()}
        b = tot['busiest_day']
        split = ', '.join(f'{E(lab(s))} {int(c)}' for s, c in b['by_source'].items() if c)
        top_repo = f'<p class="note rv">Top repo that day: {E(b["top_repo"])}.</p>' if b.get('top_repo') else ''
        add(('t-ink', kt('The year at a glance')
             + f'<div class="heatwrap">{heat_svg(days, start, end, lab)}</div>'
             '<div class="legend rv">Less ' + ''.join(f'<i class="l{i}"></i>' for i in range(5)) + ' More</div>'
             f'<div class="two rv"><div><div class="mid">{n(tot["longest_streak"]["days"])} days</div><p class="lbl">longest streak</p></div>'
             f'<div><div class="mid">{n(b["count"])}</div><p class="lbl">busiest day: {date.fromisoformat(b["date"]):%a %d %b} ({split})</p></div></div>'
             + top_repo, 'Your heat map', DOTS))

    cm = D['commits']
    tiles = [(mt['opened'], f'{mrw} opened'), (mt['merged'], f'{mrw} merged'), (mt['reviewed'], f'{mrw} reviewed'),
             (cm['total'], 'commits'), (cm['repos'], 'repos with commits'), (len(st.get('platforms', [])), 'platforms')]
    tiles = [(v, t) for v, t in tiles if v]
    if tiles or lines['added']:
        wide = (f'<div class="tile wide rv"><div class="mid"><span class="plus">+{n(lines["added"])}</span> / <span>−{n(lines["deleted"])}</span></div>'
                '<p>lines of code, without meshes, data and generated files</p></div>') if lines['added'] else ''
        note = ' '.join(x for x in (commit_chain(cm), f'{n(cm["in_mr_lists"])} of the {n(cm["total"])} commits were in {mrw}.'
                                    if cm.get('in_mr_lists') else '',
                                    f'{int(mr["review_requests"]):,} review requests.' if int(mr.get('review_requests') or 0) > 0 else '') if x)
        note = f'<p class="note rv late">{note}</p>' if note else ''
        # 4 tiles go 2 x 2, so that no row holds one tile alone. On a phone (2 columns) an odd last tile takes the full row.
        tc = 2 if len(tiles) == 4 else max(1, min(3, len(tiles)))
        add(('t-purple', kt('By the numbers') + f'<div class="tiles" style="--tc:{tc}">'
             + ''.join(f'<div class="tile rv{" m2" if j == len(tiles) - 1 and j % 2 == 0 else ""}"><div class="mid">{n(v)}</div><p>{t}</p></div>'
                       for j, (v, t) in enumerate(tiles))
             + wide + '</div>' + note, 'Your year in totals', BLOBS + ghost(year)))

    def rank_order(i):  # rank 5 first, a beat before rank 1
        return 6 if i == 1 else 6 - i

    # work streams: the story names them, the data gives the estimated days
    streams = []
    if st.get('streams') and D['projects']['items']:
        sd = Counter()
        for p in D['projects']['items']:
            sd[stream_of(p, st['streams'])] += p.get('est_days', 0)
        streams = [(s, v) for s, v in sd.most_common() if v > 0 and s is not None]
    stot = sum(v for _, v in streams) + (sd[None] if streams else 0)
    # new data: rank by the active days of the projects. Old data without dates keeps the estimate below.
    # Projects without a work stream ("Other") take no rank. They show at the end of the "Also" line.
    ranked = day_rank(D, st.get('streams'))
    other = []
    if ranked and ranked[-1][0] is None:
        other = ranked.pop()[1]
        if len(other) > (len(ranked[4][1]) if len(ranked) >= 5 else 0):
            big = sorted((p for p in D['projects']['items'] if stream_of(p, st['streams']) is None), key=lambda p: (-len(p['dates']), p['project']))
            print(f'Warning: {len(other)} active days are in projects without a work stream. Add patterns for them. '
                  'Largest: ' + ', '.join(f'{p["project"]} {len(p["dates"])}' for p in big[:5]))
    dword = 'stream' if st.get('streams') else 'project'
    if ranked and st.get('streams'):
        # The agent checks the developer type with these shares. The sum holds all streams and "Other".
        dsum = sum(len(ds) for _, ds in ranked) + len(other)
        print('Work stream ranking (active days, share of the sum of all stream days and Other):')
        for sname, sdays in ranked + [('Other', other)]:
            print(f'  {sname}: {len(sdays)} days, {100 * len(sdays) / dsum:.1f} %')
    snote = f'<p class="note rv late">{E(st["streams_note"])}</p>' if st.get('streams_note') else ''
    if snote and ranked and re.search(r'(?i)estimat', st['streams_note']):
        # The ranking uses active days. A note about the old event estimate would be wrong on this card.
        print('Note: streams_note is not shown. It names an estimate, and the ranking uses active days.')
        snote = ''
    if ranked and len(ranked) >= 4 and len(ranked[0][1]) > len(ranked[1][1]):
        choices, ans = quiz_choices(ranked)
        add(('t-blue', kt('Which project had your most active days?')
             + f'<div class="quiz" data-a="{ans}">'
             + ''.join(f'<button class="qc rv" type="button"><i>{j}</i><span>{E(s)}</span></button>' for j, s in enumerate(choices, 1))
             + '</div><p class="qr" aria-live="polite"></p>', 'Quiz time', GRID))
    if ranked:
        top5, more = ranked[:5], ranked[5:]
        cap = 12 if st.get('streams') else 6  # a story has at most 12 streams, so the card shows every stream
        also = [f'{E(s)} {len(ds)}' for s, ds in more[:cap]] + ([f'{len(more) - cap} more'] if len(more) > cap else []) + ([f'Other {len(other)}'] if other else [])
        also = f'<p class="also rv late">Also: {" · ".join(also)}</p>' if also else ''
        add(('t-pink', kt('Your top projects')
             + ''.join(f'<div class="rank rv r{i}" style="--i:{rank_order(i)}"><span class="ri">{i}</span><span class="rn">{E(s)}'
                       f'<span class="track"><span class="fill" style="width:{100 * len(ds) / len(top5[0][1]):.1f}%"></span></span></span>'
                       f'<span class="rs">{len(ds)}<small>active days</small></span></div>'
                       for i, (s, ds) in enumerate(top5, 1)) + also + snote + f'<p class="note rv late">{DAYS_NOTE.format(dword)}</p>',
             'Projects by active days', STRIPES))
        months, m_ = [], date(start.year, start.month, 1)
        while m_ <= end:
            months.append(f'{m_:%Y-%m}')
            m_ = (m_ + timedelta(days=32)).replace(day=1)
        cnt = [[sum(1 for d in ds if d.startswith(mo)) for mo in months] for _, ds in top5]
        mx = max(max(r) for r in cnt) or 1
        per_month = Counter(mo for _, ds in ranked for mo in {d[:7] for d in ds})
        last_first, last_name = max((ds[0], s) for s, ds in top5)
        if len(months) >= 4 and last_first[:7] > months[len(months) // 2]:
            lsent = f'<b>{E(last_name)}</b> started in {date.fromisoformat(last_first):%B}.'
        else:
            bm, bc = max(per_month.items(), key=lambda x: (x[1], x[0]))
            lsent = f'{month_name(bm, "%B %Y")} had the most projects at once: <b>{bc}</b> with active days.'
        # A range that starts in the middle of a month has the same month name twice. Then both get the year.
        mlab = {mo: month_name(mo) + (month_name(mo, " %y") if [month_name(x) for x in months].count(month_name(mo)) > 1 else '') for mo in months}
        add(('t-ink', kt('Your year, project by project') + f'<div class="lanes" style="--m:{len(months)}"><span></span>'
             + ''.join(f'<span class="lm" data-s="{month_name(mo)[0]}">{mlab[mo]}</span>' for mo in months)
             + ''.join(f'<span class="ln rv" title="{E(s)}">{E(s)}</span>'
                       + ''.join(f'<i class="l{0 if not v else min(4, 1 + int(4 * v / (mx + 1e-9)))}" style="--c:{j}" '
                                 f'title="{E(s)}, {month_name(mo, "%b %Y")}: {v} active days"></i>' for j, (mo, v) in enumerate(zip(months, row)))
                       for (s, _), row in zip(top5, cnt)) + '</div>'
             '<div class="legend rv">Fewer days ' + ''.join(f'<i class="l{i}"></i>' for i in range(5)) + ' More days</div>'
             f'<p class="line rv">{lsent}</p>', 'Year lanes', DOTS))
    elif stot:
        top5 = streams[:5]
        also = [f'{E(s)} {pct(v, stot)}' for s, v in streams[5:]] + ([f'Other {pct(sd[None], stot)}'] if sd[None] > 0 else [])
        also = f'<p class="also rv late">Also: {" · ".join(also)}</p>' if also else ''
        add(('t-pink', kt('Your top projects')
             + ''.join(f'<div class="rank rv r{i}" style="--i:{rank_order(i)}"><span class="ri">{i}</span><span class="rn">{E(s)}'
                       f'<span class="track"><span class="fill" style="width:{100 * v / top5[0][1]:.1f}%"></span></span></span>'
                       f'<span class="rs">{pct(v, stot)}<small>{v:.0f} est. days</small></span></div>'
                       for i, (s, v) in enumerate(top5, 1)) + also + snote + f'<p class="note rv late">{SHARE_NOTE}</p>',
             'Like top artists, but work streams', STRIPES))

    # top repos by events, else by commits when no GitLab host was used
    repos = [(r['repo'], int(r['events']), ' + '.join(E(lab(h)) for h in r['hosts'])) for r in D['projects']['repos'][:5]]
    unit, rnote = 'events', ('<p class="note rv late">The same repo on several hosts counts as one.</p>'
                             if any(len(r['hosts']) > 1 for r in D['projects']['repos']) else '')
    if not repos and cm.get('by_project'):
        byname = Counter()
        for p, c in cm['by_project'].items():
            byname[p.split('/')[-1]] += int(c)
        repos, unit, rnote = [(r, c, '') for r, c in byname.most_common(5)], 'commits', '<p class="note rv late">Ranked by commits. No GitLab events were found.</p>'
    if repos:
        add(('t-orange', kt('Your top repos')
             + ''.join(f'<div class="rank rv r{i}" style="--i:{rank_order(i)}"><span class="ri">{i}</span><span class="rn one" title="{E(name)}">{E(name)}'
                       f'<small>{h}</small></span><span class="rs">{c:,}<small>{unit}</small></span></div>'
                       for i, (name, c, h) in enumerate(repos, 1)) + rnote, 'Most played', RINGS))

    exts = [x for x in lines['by_extension'] if x['ext'] not in lines.get('asset_extensions', []) and x['total']][:8]
    if exts:
        qs = D['quarters']
        ql = E(qs[0]['label']), E(qs[-1]['label'])
        mover = max(exts, key=lambda x: abs(x['q4'] - x['q1']))
        sentence = ''
        # A range under 4 months has empty quarters, so the Q1 to Q4 compare means nothing there.
        if sum(len(q['months']) for q in qs) >= 4 and mover['q1'] > 0 and mover['q4'] > 0 and mover['q4'] != mover['q1']:
            sentence = (f'<p class="line rv">The largest change: <b>{E(mover["ext"])}</b> went from <b>{k(mover["q1"])}</b> lines changed '
                        f'in {ql[0]} to <b>{k(mover["q4"])}</b> in {ql[1]}.</p>')
        add(('t-teal', kt('Your top genres') + hbars([(E(x['ext']), x['total']) for x in exts], fmt=k)
             + sentence + '<p class="note rv">Lines changed (+ and −) by file type, local git.</p>', 'File types', ghost(exts[0]['ext'])))

    pfirst = min((m for m, v in P['by_month'].items() if v.get('prompts')), default=None) if P else None
    for i, (c, q) in enumerate(zip(st.get('chapters', []), periods(D)), 1):
        stats = [(q['commits'], 'commits'), (q['lines_added'], 'lines added'), (q['mrs_opened'], f'{mrw} opened'),
                 (q['mrs_reviewed'], f'{mrw} reviewed')]
        if P and pfirst and q['months'] and q['months'][-1] < pfirst:  # the quarter ends before the prompt history starts
            stats.append((None, f'prompts, history starts in {month_name(pfirst, "%B %Y")}'))
        elif P:
            stats.append((q['prompts'] or 0, 'prompts'))
        add((THEMES[(i - 1) % 4], f'<p class="kick rv">Chapter {i} of {len(st["chapters"])} · {month_range(q["months"])}</p>{kt(c["title"])}'
             '<div class="stats" style="--sc:' + str(len(stats)) + '">'
             + ''.join(f'<div class="rv"><b>{"–" if v is None else k(v) if v >= 10000 else n(v)}</b><span>{t}</span></div>' for v, t in stats) + '</div>'
             '<ul class="notes">' + ''.join(f'<li class="rv">{E(s)}</li>' for s in c['bullets']) + '</ul>'
             + (marq(c['mrs']) if c['mrs'] else ''), '', BLOBS + ghost(f'0{i}')))

    if st.get('platforms'):
        pl = st['platforms']
        add(('t-blue', kt('Platforms of the year') + '<div class="robots">'
             + ''.join(f'<div class="robot rv"><div class="rb">{ICONS[r["icon"]]}<b>{E(r["name"])}</b><span>{E(r["note"])}</span><small>since {E(r["first"])}</small></div></div>'
                       for r in pl) + '</div>', f'{len(pl)} platforms', GRID))

    if st.get('first_times'):
        add(('t-cream', kt('First times') + '<ol class="tl">'
             + ''.join(f'<li class="rv"><b>{E(f["when"])}</b><span>{E(f["text"])}' + (f'<small>{E(f["evidence"])}</small>' if f.get('evidence') else '') + '</span></li>'
                       for f in st['first_times']) + '</ol>', 'What you learned', STRIPES))

    # new data: the clock uses the commit times when 20 commits or more have an hour, else the GitLab events
    ch = [int(x) for x in D['clock'].get('commit_hours') or []]
    cclock = len(ch) == 24 and sum(ch) >= 20
    if cclock:
        hours_ = ch
        cg = D['clock'].get('commit_grid')
        wds_ = [sum(int(x) for x in r) for r in cg] if cg and len(cg) == 7 else wds
    else:
        hours_, wds_ = hours, wds
    if sum(hours_):
        peak = max(range(24), key=lambda h: hours_[h])
        wpeak = max(range(7), key=lambda i: wds_[i])
        top3 = sorted(range(24), key=lambda h: -hours_[h])[:3]
        # Top three hours within 20 percent of each other: one hour would be a false winner, so name the range.
        head = (f'{min(top3)}:00 to {max(top3) + 1}:00 is your time' if hours_[top3[2]] >= 0.8 * hours_[top3[0]]
                else f'{peak}:00 was your hour')
        if cclock:
            med = median_hour(ch)
            info = ('<p class="line rv">Busiest hours: ' + ' · '.join(f'<b>{h:02d}:00</b> {ch[h]}' for h in top3)
                    + f'. {DAYS7[wpeak]} was your strongest day.</p>'
                    f'<p class="line rv">Your median commit hour is {med:02d}:00. That makes you a <b>{coder_type(med)}</b>.</p>')
            cnote = 'Commit times in your local time zone. It is not your working time.'
        else:
            info = (f'<p class="line rv"><b>{hours[peak]}</b> GitLab events started between {peak}:00 and {peak + 1}:00. '
                    f'{DAYS7[wpeak]} was your strongest day.</p>')
            cnote = 'Times of pushes, comments and MRs on GitLab. Not the time when you wrote the code.'
        add(('t-ink t-clock' + (' t-cmt' if cclock else ''), f'<div class="clock"><div class="polwrap">{polar(hours_, "commits" if cclock else "events")}</div><div>'
             + kt(head) + info
             + hbars(list(zip(DAYS7, wds_)))
             + f'<p class="line rv"><b>{int(D["clock"]["weekend_active_days"])}</b> weekend days with activity, all sources.</p>'
             f'<p class="note rv">{cnote}</p></div></div>', 'When you wrote commits' if cclock else 'Your clock', RINGS))

    R = D['records']
    recs = []
    if tot['longest_streak']['days']:
        recs.append((f'{tot["longest_streak"]["days"]} days', 'longest streak'))
    word = {'gitlab_mr': 'MR', 'github_pr': 'PR'}
    if R.get('most_notes_mr') and R['most_notes_mr']['notes']:
        x = R['most_notes_mr']
        recs.append((f'{int(x["notes"])} notes', f'most discussed {word[x["kind"]]}: “{x["title"]}”'))
    if R.get('longest_wait_merge'):
        x = R['longest_wait_merge']
        recs.append((f'{float(x["days_open"]):g} days', f'longest wait before merge: “{x["title"]}”'))
    if mt.get('median_days_to_merge') is not None:
        recs.append((f'{float(mt["median_days_to_merge"]):g} d', 'median time to merge, all hosts'))
    if R.get('most_pushes_branch_day'):
        x = R['most_pushes_branch_day'][0]
        recs.append((f'{int(x["pushes"])} pushes', f'one branch, one day: {x["ref"]}, {date.fromisoformat(x["date"]):%d %b}'))
    if R.get('top_month_lines'):
        m_, v_ = R['top_month_lines']
        recs.append((k(v_), f'lines added in {month_name(m_, "%B %Y")}. Median month: {k(R["median_month_lines"])}'))
    if R.get('longest_mr_title'):
        x = R['longest_mr_title']
        recs.append((f'{int(x["chars"])} chars', f'longest title: “{x["title"]}”'))
    if R.get('first_words'):
        fw = R['first_words']
        recs.append((f'“{fw[0][0]}”', f'favourite first word: {int(fw[0][1])} of {int(mt["opened"])} titles. Then '
                     + ', '.join(f'{w} {int(c)}' for w, c in fw[1:4]) + '.'))
    if recs:
        add(('t-lime', kt('Records') + '<div class="recs">'
             + ''.join(f'<div class="rec rv"><b>{E(a)}</b><span>{E(t_)}</span></div>' for a, t_ in recs[:8]) + '</div>', 'Personal bests', STAR))

    mem = memorable(D, mrw)
    if len(mem) >= 2:
        add(('t-orange', kt('Days to remember') + '<div class="mem">'
             + ''.join(f'<div class="md rv"><p class="mdd">{E(d_)}</p><b>{E(v_)}' + (f' <small>{E(u_)}</small>' if u_ else '') + '</b>'
                       f'<p>{E(s_)}</p>' + (f'<q>{E(t_)}</q>' if t_ else '') + '</div>' for d_, v_, u_, s_, t_ in mem)
             + '</div>', 'The highlights', GRID))

    if P and P['total']:
        pm = [(m, int(v['prompts'])) for m, v in sorted(P['by_month'].items())]
        first = next(m for m, v in pm if v)
        pmon = [(month_name(m), v) for m, v in pm if m >= first]
        topics = sorted(P['topics'].items(), key=lambda x: -x[1]['total'])[:8]
        strug = sum(v.get('struggle', 0) for v in P['by_month'].values())
        phr = [w for w, _ in sorted(P.get('struggle_phrases', {}).items(), key=lambda x: -x[1])[:2]]
        bd = P.get('busiest_day') or {}
        cmd = P['slash_commands'][0] if P.get('slash_commands') else None
        txt = (f'Most used command: <code>{E(cmd["command"])}</code> ({int(cmd["total"])}). ' if cmd else '')
        if strug and phr:
            txt += f'About 1 in {round(P["total"] / strug)} prompts used a problem word such as “{E(phr[0])}”' + (f' or “{E(phr[1])}”' if len(phr) > 1 else '') + '.'
        add(('t-purple', kt('You and your agents')
             + f'<div class="two"><div class="rv"><div class="mid">{n(P["total"])}</div><p class="lbl">work prompts since {month_name(first, "%B %Y")}</p></div>'
             + (f'<div class="rv"><div class="mid">{n(bd["prompts"])}</div><p class="lbl">on {date.fromisoformat(bd["date"]):%d %b}, your busiest prompt day</p></div>' if bd else '')
             + '</div>' + pair_tiles(P.get('pair'), mrw) + vbars(pmon)
             + (chips([f'{E(t)} <b>{int(v["total"])}</b>' for t, v in topics]) if topics else '')
             + (f'<p class="line rv">{txt}</p>' if txt else ''), 'Prompts by month', BLOBS))

    if st.get('struggles'):
        add(('t-red', kt('Where it hurt') + '<div class="cols3">'
             + ''.join(f'<div class="blk rv"><h3>{E(x["title"])}</h3><p>{bold_numbers(x["text"])}</p></div>' for x in st['struggles'])
             + '</div>', 'The hard parts', STRIPES))

    def items(xs):
        return ''.join(f'<li class="rv"><b>{E(x["lead"])}</b>' + (f' {E(x["text"])}' if x.get('text') else '') + '</li>' for x in xs)
    if st.get('faster'):
        add(('t-teal t-speed', kt('What made you faster') + f'<ol class="fast">{items(st["faster"])}</ol>', 'Your pace', SPEED))

    if st.get('milestones'):
        add(('t-blue', kt('Milestones') + '<ol class="tl ms">'
             + ''.join(f'<li class="rv"><b>{E(m["date"][5:]) if m["date"] else "–"}</b><span>{E(m["text"])}{"" if m["date"] else "<small>date not recorded</small>"}</span></li>'
                       for m in st['milestones']) + '</ol>', 'The road', DOTS))

    dt = st.get('developer_type')
    if dt:
        w = dt['name'].split()
        head = (f'{E(" ".join(w[:-1]))}<br>' if len(w) > 1 else '') + f'<em>{E(w[-1])}</em>'
        add(('t-pink', f'<div class="dtype"><div><p class="kick rv">Your developer type is…</p>'
             f'<h1 class="cover slam" style="--f:{0.62 * max(len(x) for x in w):.2f}">{head}</h1>'
             f'<p class="line rv late2">{E(dt["line"])}</p>'
             + (chips([bold_numbers(c) for c in dt['chips']], 'chips big-chips rv late2') if dt['chips'] else '')
             + f'</div>{badge(dt["badge"])}</div>', '', RAYS, ' data-confetti="1600"'))

    if st.get('next_year'):
        add(('t-lime', kt(f'For {end.year + 1}') + f'<ol class="fast">{items(st["next_year"])}</ol>', 'Next year', ghost(str(end.year + 1))))

    # summary poster: work streams when the story has them, else top repos
    top = ([(s, f'{len(ds)} d') for s, ds in ranked[:5]] if ranked else
           [(s, pct(v, stot)) for s, v in streams[:5]] if stot else [(r, f'{c:,}') for r, c, _ in repos])
    nums = [(tot['active_days'], 'active days'), (tot['contributions'], 'contributions'), (mt['opened'], f'{mrw} opened'),
            (mt['merged'], f'{mrw} merged'), (cm['total'], 'commits'), (cm['repos'], 'repos')]
    nums = [(v, t) for v, t in nums if v][:4]
    foot = (len(st['platforms']), 'platforms') if st.get('platforms') else (int(cm['repos']), 'repos') if cm['repos'] else None
    poster = ('<div class="poster rv"><i class="pb1"></i><i class="pb2"></i>'
              f'<p class="pt">{E(t1)}<br><em>{E(t2)}</em></p>'
              '<div class="pn">' + ''.join(f'<div><b>{n(v)}</b><span>{t}</span></div>' for v, t in nums) + '</div>'
              + (f'<p class="ph">{"Top projects by active days" if ranked else "Top work streams" if stot else "Top repos"}</p><ol class="p5">'
                 + ''.join(f'<li><i>{j}</i><span>{E(s)}</span><b>{v}</b></li>' for j, (s, v) in enumerate(top, 1)) + '</ol>' if top else '')
              + (f'<p class="pnote">{DAYS_NOTE.format(dword)}</p>' if ranked else f'<p class="pnote">{SHARE_NOTE}</p>' if stot or (top and unit == 'events') else '')
              + '<div class="pf">' + (f'<div><b>{foot[0]}</b><span>{foot[1]}</span></div>' if foot else '<div></div>')
              + (f'<div><span>Developer type</span><b>{E(dt["name"])}</b></div>' if dt else '') + '</div></div>')
    if nums:
        add(('t-ink t-poster', poster, '', BLOBS + RAYS, ' data-confetti="900"'))

    add(('t-cream', kt('How this was counted', 'small-h') + '<ul class="foot rv">' + ''.join(f'<li>{x}</li>' for x in footnotes(D, used, bool(sum(hours_)) and ('commits' if cclock else 'events'), dword if ranked else '')) + '</ul>',
         'Footnotes', DOTS))

    sections = ''.join(card(i, *c) for i, c in enumerate(cards, 1))
    segs = '<i><b></b></i>' * len(cards)
    assert sections.count('<section ') == len(cards) == segs.count('<i>'), 'card count and segment count differ'
    page = (PAGE.replace('{{TITLE}}', E(f'{t1} {t2}')).replace('{{CARDS}}', sections)
            .replace('{{N}}', str(len(cards))).replace('{{SEGS}}', segs))
    assert not re.search(r'(?i)https?://', page), 'the page holds a link scheme'
    # Data text is escaped: markup from data.json must not reach the page.
    assert page.count('<script') == PAGE.count('<script'), 'the page holds a script tag from the data'
    return page, len(cards)


SHARE_NOTE = 'Share of your counted events, by repository. It is not working time. Work on a shared library for one product counts for the library.'
DAYS_NOTE = 'A day with a counted event or a commit counts once in a {0}. One day can count for several {0}s. It is not working time.'


def footnotes(D, used, clock, ranked=''):
    m, cm, lines = D['meta'], D['commits'], D['lines']
    out = [E('Sources: ' + ', '.join(used) + '.')]
    skipped = m.get('hosts_skipped', [])
    nologin = [f'{s["host"]} ({s["reason"]})' for s in skipped if str(s['reason']).startswith('401')]
    other = [f'{s["host"]} ({s["reason"]})' for s in skipped if not str(s['reason']).startswith('401')]
    if nologin:
        out.append(E('Host without login, skipped: ' + ', '.join(nologin) + '. Your other hosts were used.'))
    if other:
        out.append(E('Host skipped: ' + ', '.join(other) + '.'))
    missing = [name for s, name in (('local_git', 'local git'), ('prompts', 'prompt history')) if not m['sources'].get(s)]
    if missing:
        out.append(E('Not used: ' + ', '.join(missing) + '.'))
    out.append('Contributions are your own GitLab events (without branch deletes) and your GitHub contributions. '
               'A push counts only when you wrote its head commit. One pushed commit counts once.')
    drop = [f'{h}: ' + ', '.join(f'{v[key]} {t}' for key, t in (('not_own', 'not your own'), ('duplicate_sha', 'repeated'), ('lookup_failed', 'failed lookup' + ('' if v.get('lookup_failed') == 1 else 's')))
                                 if v.get(key))
            for h, v in m.get('dropped_push_events', {}).items() if sum(v.values())]
    if drop:
        out.append(E('Pushes left out: ' + '. '.join(drop) + '.'))
    left = [f'{v} {t}' for v, t in ((cm.get('merge_commits_left_out', 0), 'merge commits'), (cm.get('squash_only_groups_left_out', 0), 'automatic squash commits')) if v]
    out.append(E('Each commit counts once, also when it is on several hosts or branches.' + (f' {" and ".join(left)} do not count.' if left else '')))
    if int(cm.get('auto_left_out') or 0) > 0:
        out.append(f'{int(cm["auto_left_out"]):,} automatic commits (pre-commit updates) do not count.')
    if ranked:
        out.append('Top projects: ' + DAYS_NOTE.format(ranked))
    elif D['projects']['items']:
        out.append('Project time share is an estimate from the share of events on each active day, not from hours.')
    if lines['added']:
        out.append(E('Lines of code come from the local clones only. They leave out ' + ' '.join(lines.get('asset_extensions', []))
                       + (' and ' + ' '.join(lines['asset_paths']) if lines.get('asset_paths') else '') + '.'))
    if clock == 'commits':
        out.append(E(f'The clock uses the author times of {sum(int(x) for x in D["clock"]["commit_hours"]):,} counted commits, in your local time zone.'))
    elif clock:
        out.append(E(f'The clock uses {sum(D["clock"]["hours"]):,} GitLab events in the time zone {m["tz"]}. GitHub has no hours.'))
    if m.get('fails'):
        out.append('1 API request failed. Its data is missing.' if len(m['fails']) == 1 else f'{len(m["fails"])} API requests failed. Their data is missing.')
    out.append('Uncommitted work is not counted.')
    return out


PAGE = r'''<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{{TITLE}}</title>
<style>
:root{--ink:#14101f;--paper:#f6f1e7;--lime:#c6f432}
*{box-sizing:border-box}
html{scroll-snap-type:y mandatory}
body{margin:0;font-family:system-ui,-apple-system,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif;color:var(--ink);background:var(--ink);-webkit-tap-highlight-color:transparent}
section{min-height:100vh;scroll-snap-align:start;display:flex;align-items:center;padding:clamp(2.2rem,4.5vw,3.6rem) clamp(1.25rem,6vw,6rem);position:relative;overflow:hidden;isolation:isolate}
.in{max-width:1120px;width:100%;margin:0 auto;position:relative}
.t-ink{background:#14101f;color:#f6f1e7;--acc:#c6f432;--m1:#5b22d6;--m2:#ff4f9a;--m3:#2442e8}
.t-lime{background:#c6f432;color:#14101f;--acc:#14101f;--m1:#f4ff9a;--m2:#16c9a6;--m3:#8fe000}
.t-pink{background:#ff4f9a;color:#14101f;--acc:#14101f;--m1:#ffb3d3;--m2:#ff7a1a;--m3:#ffd1e5}
.t-blue{background:#2442e8;color:#fff;--acc:#c6f432;--m1:#5b22d6;--m2:#16c9a6;--m3:#5b78ff}
.t-orange{background:#ff7a1a;color:#14101f;--acc:#14101f;--m1:#ffd23f;--m2:#ff4f9a;--m3:#ffb36b}
.t-teal{background:#16c9a6;color:#14101f;--acc:#14101f;--m1:#c6f432;--m2:#8ff0da;--m3:#2442e8}
.t-purple{background:#5b22d6;color:#fff;--acc:#c6f432;--m1:#ff4f9a;--m2:#2442e8;--m3:#9a6bff}
.t-cream{background:#f6f1e7;color:#14101f;--acc:#5b22d6;--m1:#c6f432;--m2:#ffb3d3;--m3:#8ff0da}
.t-red{background:#cf1d37;color:#fff;--acc:#fff;--m1:#14101f;--m2:#ff7a1a;--m3:#8a0f22}
/* ---- background motifs ---- */
.bg{position:absolute;inset:0;pointer-events:none;overflow:hidden;z-index:-1}
.blob{position:absolute;width:62vmax;height:62vmax;border-radius:50%;background:radial-gradient(closest-side,var(--c),transparent);opacity:.55}
.b1{--c:var(--m1);left:-22vmax;top:-26vmax}.b2{--c:var(--m2);right:-26vmax;bottom:-30vmax}.b3{--c:var(--m3);right:6vmax;top:-34vmax;width:44vmax;height:44vmax;opacity:.4}
.t-ink .blob{opacity:.42}
.rings{position:absolute;width:105vmax;height:105vmax;right:-38vmax;top:50%;margin-top:-52.5vmax;fill:none;stroke:currentColor;stroke-width:.5;opacity:.2}
.rings .dash{stroke-dasharray:1.5 4;stroke-width:1.6}
.t-clock .rings{right:auto;left:-62vmax}
.stripes{position:absolute;top:0;bottom:0;right:0;width:55%;-webkit-mask-image:linear-gradient(90deg,transparent,#000 70%);mask-image:linear-gradient(90deg,transparent,#000 70%);opacity:.1}
.stripes::before{content:"";position:absolute;inset:0 0 0 -60px;background:repeating-linear-gradient(-45deg,currentColor 0 12px,transparent 12px 34px)}
.dots{position:absolute;inset:0;-webkit-mask-image:radial-gradient(circle at 85% 25%,#000,transparent 65%);mask-image:radial-gradient(circle at 85% 25%,#000,transparent 65%)}
.dots::before{content:"";position:absolute;inset:-26px;background:radial-gradient(circle,currentColor 1.6px,transparent 2.2px) 0 0/26px 26px;opacity:.3}
.grid{position:absolute;inset:0;-webkit-mask-image:radial-gradient(circle at 80% 70%,#000,transparent 70%);mask-image:radial-gradient(circle at 80% 70%,#000,transparent 70%)}
.grid::before{content:"";position:absolute;inset:-48px;background:linear-gradient(currentColor 1px,transparent 1px) 0 0/48px 48px,linear-gradient(90deg,currentColor 1px,transparent 1px) 0 0/48px 48px;opacity:.16}
.rays{position:absolute;width:190vmax;height:190vmax;left:50%;top:50%;margin:-95vmax 0 0 -95vmax;border-radius:50%;background:repeating-conic-gradient(currentColor 0 4deg,transparent 4deg 15deg);opacity:.09;-webkit-mask-image:radial-gradient(closest-side,#000 20%,transparent);mask-image:radial-gradient(closest-side,#000 20%,transparent)}
.t-pink .rays{color:#fff;opacity:.2}
.t-cream .dots::before{opacity:.14}
.speed{position:absolute;top:0;bottom:0;right:0;width:22%;overflow:hidden}
.speed b{position:absolute;left:0;height:3px;width:14vw;border-radius:3px;background:currentColor;opacity:.16;transform:translateX(9vw)}
.speed b:nth-child(1){top:12%}.speed b:nth-child(2){top:27%;width:9vw}.speed b:nth-child(3){top:41%}.speed b:nth-child(4){top:56%;width:18vw}
.speed b:nth-child(5){top:70%}.speed b:nth-child(6){top:83%;width:7vw}.speed b:nth-child(7){top:93%;width:12vw}
.star{position:absolute;width:52vmax;right:-14vmax;bottom:-16vmax;fill:currentColor;opacity:.08}
.ghost{position:absolute;right:-.02em;bottom:-.14em;font-size:clamp(10rem,44vh,30rem);font-weight:900;line-height:.8;letter-spacing:-.06em;-webkit-text-fill-color:transparent;-webkit-text-stroke:2px currentColor;opacity:.2;white-space:nowrap}
.tick{position:absolute;left:0;bottom:12vh;transform:rotate(-4deg);white-space:nowrap;font-size:clamp(5rem,20vh,12rem);font-weight:900;letter-spacing:-.04em;color:transparent;-webkit-text-stroke:2px var(--lime);opacity:.3}
.tick span{display:inline-block}
#grain{position:fixed;inset:0;width:100%;height:100%;pointer-events:none;z-index:7;opacity:.1;will-change:transform}
/* ---- type ---- */
.kick{font-size:.85rem;letter-spacing:.22em;text-transform:uppercase;font-weight:800;margin:0 0 .5rem;opacity:.85}
h1,h2,h3{font-weight:900;letter-spacing:-.035em;margin:0 0 .3em;line-height:.95}
h2{font-size:clamp(2.4rem,6.4vw,5.2rem)}
h3{font-size:clamp(1.35rem,2.2vw,1.7rem);letter-spacing:-.01em}
.small-h{font-size:clamp(1.9rem,4.4vw,3.4rem)}
.cover{font-size:clamp(3.6rem,13vw,10.5rem);line-height:.9}
.cover em{font-style:normal;color:var(--acc)}
.w{display:inline-block;overflow:hidden;vertical-align:top;padding:0 .02em .1em;margin:0 -.02em -.1em}
.w>span{display:inline-block}
.big{font-size:clamp(4.2rem,15.5vw,11.5rem);font-weight:900;line-height:.92;letter-spacing:-.06em}
.mid{font-size:clamp(2.4rem,6.4vw,4.8rem);font-weight:900;line-height:.95;letter-spacing:-.04em}
.lbl{font-size:clamp(1.05rem,2.2vw,1.5rem);font-weight:700;margin:.55rem 0 0}
.sub{font-size:clamp(1.15rem,2.6vw,1.8rem);font-weight:700;margin:.6rem 0 0}
.hint{margin-top:2.6rem;font-weight:800;letter-spacing:.2em;text-transform:uppercase}
.line{font-size:clamp(1.05rem,2vw,1.4rem);font-weight:600;line-height:1.4;margin:1rem 0 0;max-width:62ch}
.small,.note{font-size:1rem;line-height:1.4;margin:.8rem 0 0;opacity:.9;max-width:72ch}
.note{font-size:.9rem}
.two{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,280px),1fr));gap:1.5rem 3rem;margin-top:.5rem}
.plus{color:var(--acc)}
/* ---- blocks ---- */
.tiles{display:grid;grid-template-columns:repeat(var(--tc,3),1fr);gap:1rem}
.tile{background:rgba(255,255,255,.12);border-radius:22px;padding:1.2rem 1.4rem;border:1px solid rgba(255,255,255,.14)}
.tile p{margin:.4rem 0 0;font-weight:700;font-size:1.05rem}
.tile.wide{grid-column:1/-1}
.track{display:block;height:12px;background:rgba(20,16,31,.15);border-radius:6px;overflow:hidden;margin-top:.35rem}
.t-ink .track,.t-blue .track,.t-purple .track,.t-red .track{background:rgba(255,255,255,.16)}
.fill{display:block;height:100%;background:currentColor;border-radius:6px;transform-origin:left}
.rank{display:grid;grid-template-columns:3.6rem 1fr auto;align-items:center;gap:1rem;padding:.6rem 0;border-bottom:2px solid rgba(20,16,31,.15)}
.ri{font-size:clamp(2rem,4.4vw,3.2rem);font-weight:900;letter-spacing:-.04em}
.rn{font-size:clamp(1.1rem,2.6vw,1.75rem);font-weight:800;min-width:0;overflow-wrap:anywhere}
.rn small,.rs small{display:block;font-size:.82rem;font-weight:600;opacity:.85}
.rn.one,.rn.one small{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.rs{font-size:clamp(1.4rem,3.2vw,2.2rem);font-weight:900;text-align:right}
.r1 .ri{font-size:clamp(2.6rem,6vw,4.4rem)}.r1 .rn{font-size:clamp(1.3rem,3.2vw,2.3rem)}.r1 .rs{font-size:clamp(1.7rem,4vw,2.8rem)}
.also{font-weight:700;margin:.9rem 0 0;line-height:1.45}
.hbars{margin-top:.6rem}
.hb{display:grid;grid-template-columns:4.6rem 1fr 4.6rem;align-items:center;gap:.8rem;margin:.38rem 0;font-weight:800;font-size:1.1rem}
.hb .track{margin:0;height:22px;border-radius:11px}.hb .fill{border-radius:11px}.hv{text-align:right}
.vbars{display:grid;grid-template-columns:repeat(var(--cols),1fr);gap:6px;height:200px;margin:1rem 0 .6rem}
.vc{display:flex;flex-direction:column;align-items:center;min-width:0}
.vt{flex:1;width:100%;display:flex;align-items:flex-end}
.vf{display:block;width:100%;background:var(--acc);border-radius:6px 6px 0 0;transform-origin:bottom}
.vv{font-size:.8rem;font-weight:800;margin-bottom:2px}.vl{font-size:.78rem;font-weight:700;height:1.1em;margin-top:3px}
.stats{display:grid;grid-template-columns:repeat(var(--sc,5),1fr);gap:.7rem;margin:.6rem 0 1.1rem}
.stats div{background:rgba(255,255,255,.16);border-radius:16px;padding:.85rem 1rem}
.t-orange .stats div,.t-teal .stats div,.t-pink .stats div,.t-lime .stats div{background:rgba(20,16,31,.1)}
.stats b{display:block;font-size:clamp(1.7rem,4.4vw,3.3rem);font-weight:900;letter-spacing:-.04em;line-height:1.05}
.stats div>span{font-weight:700;font-size:.9rem}
.notes{margin:0 0 1rem;padding-left:1.2rem;font-size:clamp(1.05rem,2vw,1.35rem);font-weight:600;line-height:1.4}
.notes li{margin:.15rem 0}
.chips{display:flex;flex-wrap:wrap;gap:.5rem;margin-top:.6rem}
.chips span{border:2px solid currentColor;border-radius:999px;padding:.35rem .9rem;font-weight:700;font-size:.95rem;white-space:nowrap;max-width:100%;overflow:hidden;text-overflow:ellipsis}
.big-chips span{font-size:1.1rem;white-space:normal}
.dup{display:none}
.robots{display:grid;grid-template-columns:repeat(4,1fr);gap:1rem}
.rb{background:rgba(255,255,255,.14);border:1px solid rgba(255,255,255,.18);border-radius:22px;padding:1.1rem 1.2rem;display:flex;flex-direction:column;gap:.2rem;height:100%;transition:transform .35s cubic-bezier(.2,.9,.3,1.3),background .3s}
.robot:hover .rb{transform:translateY(-8px) rotate(-2deg);background:rgba(255,255,255,.22)}
.rb b{font-size:1.5rem}.rb span{font-weight:600;font-size:1.05rem}.rb small{opacity:.9;font-weight:600}
.ico{width:64px;height:64px;color:#c6f432;fill:#c6f432;margin-bottom:.3rem}
.tl{list-style:none;padding:0;margin:0;position:relative}
.tl::before{content:"";position:absolute;left:0;top:0;bottom:0;width:4px;border-radius:2px;background:var(--acc);transform-origin:top}
.tl li{display:grid;grid-template-columns:4.6rem 1fr;gap:.8rem;padding:.42rem 0 .42rem 1.3rem;position:relative}
.tl li::before{content:"";position:absolute;left:-6px;top:.85rem;width:16px;height:16px;border-radius:50%;background:var(--acc)}
.tl b{font-size:1.3rem;font-weight:900}.tl span{font-size:clamp(1.05rem,2.2vw,1.45rem);font-weight:700}
.tl small{display:block;font-size:.85rem;font-weight:600;opacity:.75}
.ms li{padding:.62rem 0 .62rem 1.3rem}.ms li::before{top:1.05rem}.ms b{font-size:1.45rem}.ms span{font-size:clamp(1.1rem,2.5vw,1.7rem)}
.recs{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,300px),1fr));gap:.8rem}
.rec{background:rgba(20,16,31,.08);border-radius:18px;padding:.85rem 1.1rem}
.rec b{display:block;font-size:clamp(1.6rem,3.4vw,2.5rem);font-weight:900;letter-spacing:-.03em;line-height:1.1}
.rec span{font-weight:600;font-size:.95rem;line-height:1.3;display:block;margin-top:.15rem}
.cols3{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,280px),1fr));gap:1.1rem;margin-top:.4rem}
.blk{background:rgba(20,16,31,.24);border-radius:22px;padding:1.4rem}
.blk p{font-size:1.28rem;line-height:1.45;margin:0;font-weight:400}
q{font-style:italic;font-weight:800}
.fast{font-size:clamp(1.15rem,2.5vw,1.8rem);line-height:1.38;font-weight:500;padding-left:1.6rem}
.fast b{font-weight:900}
.t-speed .fast{max-width:74%}
.fast li{margin:.7rem 0}
.foot{font-size:1.1rem;line-height:1.5;padding-left:1.1rem}
.foot li{margin:.4rem 0}
code{font-family:ui-monospace,Menlo,Consolas,monospace;font-weight:800}
.heatwrap{margin-top:.6rem}
.heat{width:100%;height:auto;display:block;overflow:visible}
.heat text{fill:#f6f1e7;font-size:10px;font-weight:700}
.heat .l0,.legend .l0,.lanes .l0{fill:rgba(246,241,231,.1);background:rgba(246,241,231,.1)}
.heat .l1,.legend .l1,.lanes .l1{fill:#4d6611;background:#4d6611}
.heat .l2,.legend .l2,.lanes .l2{fill:#7ea51a;background:#7ea51a}
.heat .l3,.legend .l3,.lanes .l3{fill:#aad425;background:#aad425}
.heat .l4,.legend .l4,.lanes .l4{fill:#dcff4d;background:#dcff4d}
.legend{display:flex;gap:4px;align-items:center;justify-content:flex-end;font-size:.8rem;font-weight:700;margin:.4rem 0 1rem}
.legend i{width:12px;height:12px;border-radius:2px;display:inline-block}
/* quiz */
.quiz{display:grid;grid-template-columns:1fr 1fr;gap:.9rem;margin-top:1.2rem}
.qc{display:flex;align-items:center;gap:.9rem;min-height:4.6rem;padding:.8rem 1.1rem;border:3px solid currentColor;border-radius:22px;background:rgba(255,255,255,.1);color:inherit;font-family:inherit;font-size:clamp(1.1rem,2.4vw,1.6rem);font-weight:800;line-height:1.2;text-align:left;cursor:pointer;overflow-wrap:anywhere;transition:background .25s,transform .25s}
.qc:hover{background:rgba(255,255,255,.22)}
.qc:focus-visible{outline:3px solid #c6f432;outline-offset:3px}
.qc i{flex:none;display:grid;place-items:center;width:2.2em;height:2.2em;border-radius:50%;border:3px solid currentColor;font-style:normal;font-size:.8em}
.qc.ok{background:#c6f432;border-color:#c6f432;color:#14101f;animation:pop .5s cubic-bezier(.3,1.7,.5,1)}
.qc.no{background:#cf1d37;border-color:#cf1d37;color:#fff;animation:shake .45s}
.quiz.done .qc:not(.ok):not(.no){opacity:.4}
.qr{min-height:1.3em;font-size:clamp(1.5rem,3.4vw,2.6rem);font-weight:900;letter-spacing:-.02em;margin:1.1rem 0 0}
/* year lanes */
.lanes{display:grid;grid-template-columns:fit-content(18rem) repeat(var(--m),minmax(0,1fr));gap:5px;align-items:center;margin-top:1rem}
.lm{font-size:.8rem;font-weight:800;text-align:center;opacity:.8}
.ln{font-weight:800;font-size:clamp(.95rem,1.6vw,1.2rem);line-height:1.15;padding-right:.6rem;min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.lanes>i{display:block;height:clamp(1.8rem,7vh,3.4rem);border-radius:6px}
/* days to remember */
.mem{display:grid;grid-template-columns:1fr 1fr;gap:.9rem;margin-top:.6rem}
.md{background:rgba(20,16,31,.1);border-radius:22px;padding:1rem 1.2rem}
.md p{margin:.3rem 0 0;font-weight:700;font-size:1rem;line-height:1.3}
.md .mdd{margin:0;font-size:.85rem;letter-spacing:.16em;text-transform:uppercase;font-weight:800}
.md b{display:block;font-size:clamp(2.2rem,4.6vw,3.6rem);font-weight:900;letter-spacing:-.04em;line-height:1.02;margin-top:.2rem}
.md b small{font-size:.38em;letter-spacing:0}
.md q{display:block;margin-top:.45rem;font-size:.92rem;line-height:1.3;font-weight:700;opacity:.85}
/* agents: small tiles */
.tiles.mini{grid-template-columns:repeat(var(--tc),1fr);gap:.7rem;margin-top:1rem}
.mini .tile{padding:.6rem .9rem;border-radius:16px}
.mini .mid{font-size:clamp(1.6rem,3.4vw,2.6rem)}
.mini .tile p{font-size:.9rem;margin-top:.2rem}
/* share poster mode: ?poster=1 */
.pmode #segs,.pmode #ctl{display:none}
.pmode section{padding:0;min-height:100vh}
.pmode .poster{height:min(100vh,calc(100vw*16/9));border-radius:0;box-shadow:none;padding:8cqw 7cqw 7cqw}
/* clock */
.clock{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1.15fr);gap:clamp(1.5rem,4vw,4rem);align-items:center}
.polar{width:100%;max-height:78vh;display:block;overflow:visible}
.pg{fill:none;stroke:rgba(246,241,231,.16);stroke-dasharray:2 5}
.pw{fill:rgba(246,241,231,.6)}.pw.pk{fill:#c6f432}
.pl{fill:#f6f1e7;font-size:15px;font-weight:800;text-anchor:middle;dominant-baseline:middle;opacity:.8}
.pc{fill:#c6f432;font-size:38px;font-weight:900;text-anchor:middle;letter-spacing:-1px}
.ps{fill:#f6f1e7;font-size:14px;font-weight:700;text-anchor:middle}
/* developer type */
.dtype{display:grid;grid-template-columns:1fr minmax(180px,330px);gap:2rem;align-items:center}
.dtype .cover{font-size:min(10rem,12vw,calc(56vw / var(--f,6)))}
.badge{width:100%;display:block;overflow:visible}
.bs{fill:#14101f}.bt{fill:#ff4f9a;font-size:15.5px;font-weight:900;letter-spacing:.5px}
.bc{fill:#c6f432}.bi{color:#14101f}
/* summary poster */
.t-poster .in{display:flex;justify-content:center}
.poster{container-type:inline-size;position:relative;overflow:hidden;height:min(86vh,calc((100vw - 2.5rem)*16/9));aspect-ratio:9/16;border-radius:28px;padding:1.7rem 1.6rem 1.4rem;display:flex;flex-direction:column;background:linear-gradient(160deg,#5b22d6,#14101f 55%,#2442e8);color:#f6f1e7;box-shadow:0 30px 80px rgba(0,0,0,.5),0 0 0 2px rgba(246,241,231,.18)}
.pb1,.pb2{position:absolute;border-radius:50%;width:90cqw;height:90cqw;pointer-events:none}
.pb1{background:radial-gradient(closest-side,rgba(255,79,154,.55),transparent);right:-40cqw;top:-30cqw}
.pb2{background:radial-gradient(closest-side,rgba(198,244,50,.35),transparent);left:-45cqw;bottom:-35cqw}
.poster>:not(i){position:relative}
.pt{font-size:15cqw;font-weight:900;line-height:.92;letter-spacing:-.04em;margin:0}
.pt em{font-style:normal;color:#c6f432}
.pn{display:grid;grid-template-columns:1fr 1fr;gap:6cqw 5cqw;margin:8cqw 0 8cqw}
.pn b{display:block;font-size:15.5cqw;font-weight:900;letter-spacing:-.05em;line-height:1}
.pn div>span{font-size:4.2cqw;font-weight:700;opacity:.85}
.ph{font-size:3.8cqw;font-weight:800;letter-spacing:.2em;text-transform:uppercase;margin:0 0 2cqw;color:#c6f432}
.p5{list-style:none;margin:0;padding:0}
.p5 li{display:grid;grid-template-columns:7cqw 1fr auto;align-items:baseline;gap:2cqw;font-size:5.3cqw;font-weight:800;padding:2.3cqw 0;border-bottom:1px solid rgba(246,241,231,.18)}
.p5 i{font-style:normal;color:#ff4f9a;font-weight:900}
.pnote{font-size:3.1cqw;font-weight:600;line-height:1.3;margin:2.4cqw 0 0;opacity:.8}
.pf{margin-top:auto;display:grid;grid-template-columns:auto 1fr;gap:6cqw;align-items:end}
.pf b{display:block;font-size:13cqw;font-weight:900;letter-spacing:-.03em;line-height:1}
.pf span{font-size:4cqw;font-weight:700;opacity:.85}
.pf div+div b{color:#c6f432;font-size:9cqw}
.cf{position:absolute;inset:0;width:100%;height:100%;pointer-events:none;z-index:5}
/* ---- story controls ---- */
#segs{position:fixed;top:0;left:0;right:0;display:flex;gap:3px;padding:9px 12px;z-index:9;pointer-events:none;mix-blend-mode:difference}
#segs i{flex:1;height:4px;border-radius:2px;background:rgba(255,255,255,.3);overflow:hidden}
#segs b{display:block;height:100%;background:#fff;transform:scaleX(0);transform-origin:left}
#segs .done b,#segs .cur b{transform:none}
.play #segs .cur b{animation:seg 9s linear both}
#ctl{position:fixed;right:14px;bottom:14px;z-index:9;display:flex;gap:6px}
#ctl>*{background:#14101f;color:#f6f1e7;border:2px solid #f6f1e7;border-radius:999px;padding:.3rem .8rem;font:800 .85rem/1.2 system-ui,sans-serif}
#play{cursor:pointer;min-width:2.6rem}
#play:focus-visible{outline:3px solid #c6f432;outline-offset:2px}
/* ---- motion: only when the script has set .anim ---- */
.anim .rv{opacity:0;transform:translateY(28px);transition:opacity .6s ease,transform .75s cubic-bezier(.2,.8,.2,1);transition-delay:calc(var(--i,0)*80ms + .35s)}
.anim .seen .rv{opacity:1;transform:none}
.anim .w>span{transform:translateY(108%) rotate(5deg);transition:transform .8s cubic-bezier(.2,.9,.2,1) calc(var(--j)*90ms + .05s)}
.anim .cover .w>span{transform:translateY(108%) scale(1.4)}
.anim .seen .w>span,.anim .seen .cover .w>span{transform:none}
.anim .fill{transform:scaleX(0);transition:transform 1.1s cubic-bezier(.2,.8,.2,1) calc(var(--i,0)*80ms + .55s)}
.anim .vf{transform:scaleY(0);transition:transform .9s cubic-bezier(.2,.9,.3,1.15) calc(var(--k,0)*55ms + .6s)}
.anim .seen .fill{transform:scaleX(1)}.anim .seen .vf{transform:scaleY(1)}
.anim .tile.rv{transform:perspective(800px) rotateX(-85deg);transform-origin:50% 0}
.anim .robot.rv{transform:translateY(50px) rotate(-5deg) scale(.9)}
.anim .rec.rv{transform:scale(.8)}
.anim .blk.rv{transform:translateY(50px) rotate(3deg)}
.anim .fast li.rv{transform:translateX(-60px)}
.anim .poster.rv{transform:translateY(70px) scale(.88) rotate(-4deg);transition-duration:.6s,1.1s}
.anim .seen .tile.rv,.anim .seen .robot.rv,.anim .seen .rec.rv,.anim .seen .blk.rv,.anim .seen .fast li.rv,.anim .seen .poster.rv{transform:none}
.anim .chips span{opacity:0;transform:scale(.3);transition:opacity .3s,transform .55s cubic-bezier(.3,1.7,.5,1);transition-delay:calc(var(--i,0)*80ms + var(--k,0)*70ms + .5s)}
.anim .seen .chips span{opacity:1;transform:none}
.anim .rank.rv{transform:translateX(-70px);transition-delay:calc(var(--i)*.5s + .3s)}
.anim .rank .fill{transition-delay:calc(var(--i)*.5s + .55s)}
.anim .r1.rv{transform:scale(1.35);transition-timing-function:ease,cubic-bezier(.2,1.4,.4,1);transition-duration:.5s,.9s}
.anim .seen .rank.rv{transform:none}
.anim .late{transition-delay:3.8s}
.anim .late2{transition-delay:2.2s}
.anim .tl::before{transform:scaleY(0);transition:transform 1.7s cubic-bezier(.5,0,.2,1) .35s}
.anim .seen .tl::before{transform:none}
.anim .tl li.rv{transform:translateX(-30px);transition-delay:calc(var(--i)*150ms + .2s)}
.anim .seen .tl li.rv{transform:none}
.anim .heat rect{opacity:0;transform:scale(.1);transform-box:fill-box;transform-origin:center;transition:opacity .35s,transform .5s cubic-bezier(.3,1.6,.5,1);transition-delay:calc(var(--c)*30ms + .4s)}
.anim .seen .heat rect{opacity:1;transform:none}
.anim .pw{transform:scale(0);transform-box:view-box;transform-origin:center;transition:transform .9s cubic-bezier(.2,.9,.3,1.25) calc(var(--k)*55ms + .5s)}
.anim .seen .pw{transform:none}
.anim .slam{opacity:0}
.anim .seen .slam{animation:slam 1s cubic-bezier(.2,.9,.3,1.1) 1.1s both}
.anim .badge.rv{transform:scale(.2) rotate(-140deg);transition-delay:1.6s;transition-duration:.4s,1.1s}
.anim .seen .badge.rv{transform:none}
.anim .qc.rv{transform:scale(.6) rotate(-4deg);transition-timing-function:ease,cubic-bezier(.3,1.6,.5,1)}
.anim .md.rv{transform:translateY(60px) rotate(-3deg)}
.anim .seen .qc.rv,.anim .seen .md.rv{transform:none}
.anim .lanes>i{opacity:0;transform:scaleY(.15);transition:opacity .3s,transform .55s cubic-bezier(.3,1.6,.5,1);transition-delay:calc(var(--c)*140ms + .7s)}
.anim .seen .lanes>i{opacity:1;transform:none}
/* ambient loops */
.anim .blob{animation:drift 24s ease-in-out infinite alternate}
.anim .b2{animation-duration:30s;animation-direction:alternate-reverse}.anim .b3{animation-duration:19s}
.anim .rings circle{animation:spin 70s linear infinite}.anim .rings .dash{animation-duration:45s;animation-direction:reverse}
.anim .stripes::before{animation:slide 4s linear infinite}
.anim .dots::before{animation:pan 14s linear infinite}
.anim .grid::before{animation:pan2 20s linear infinite}
.anim .rays{animation:spin 90s linear infinite}
.anim .speed b{animation:zoom 3.4s linear infinite}
.anim .speed b:nth-child(2n){animation-duration:2.6s;animation-delay:-1.3s}.anim .speed b:nth-child(3n){animation-duration:4.1s;animation-delay:-2.2s}
.anim .star{animation:spin 50s linear infinite}
.anim .ghost{animation:float 9s ease-in-out infinite alternate}
.anim .tick span{animation:mq 38s linear infinite}
.anim .spin{transform-box:view-box;transform-origin:center;animation:spin 22s linear infinite}
.anim .marq{overflow:hidden;-webkit-mask-image:linear-gradient(90deg,transparent,#000 6%,#000 94%,transparent);mask-image:linear-gradient(90deg,transparent,#000 6%,#000 94%,transparent)}
.anim .marq .mt{display:flex;width:max-content;animation:mq 46s linear infinite}
.anim .marq .chips{flex-wrap:nowrap;padding-right:.5rem;margin-top:.3rem}
.anim .marq .chips span{max-width:none}
.anim .marq .dup{display:flex}
.anim section:not(.on) *,.anim section:not(.on) ::before{animation-play-state:paused!important}
@keyframes drift{to{transform:translate(9vmax,7vmax) scale(1.18)}}
@keyframes spin{to{transform:rotate(360deg)}}
@keyframes slide{to{transform:translateX(48.08px)}}
@keyframes pan{to{transform:translate(26px,26px)}}
@keyframes pan2{to{transform:translate(48px,-48px)}}
@keyframes zoom{from{transform:translateX(-100%)}to{transform:translateX(24vw)}}
@keyframes float{to{transform:translateY(-4vh) rotate(-2deg)}}
@keyframes mq{to{transform:translateX(-50%)}}
@keyframes seg{from{transform:scaleX(0)}to{transform:none}}
@keyframes pop{50%{transform:scale(1.07)}}
@keyframes shake{25%{transform:translateX(-8px)}75%{transform:translateX(8px)}}
@keyframes slam{0%{opacity:0;transform:scale(2.6) rotate(-8deg)}55%{opacity:1;transform:scale(.93) rotate(1deg)}75%{transform:scale(1.03)}100%{opacity:1;transform:none}}
@media (max-width:820px){
 .clock,.dtype{grid-template-columns:1fr}
 .polwrap{max-width:420px;width:100%;margin:0 auto}
 .badge{order:-1;width:130px}
 .dtype{gap:.8rem}
 .dtype .cover{font-size:min(7rem,calc(78vw / var(--f,6)))}
 .robots{grid-template-columns:repeat(2,1fr)}
 .speed{display:none}
 .t-speed .fast{max-width:none}
}
@media (max-width:640px){
 .stats{grid-template-columns:repeat(2,1fr)}
 .tiles{grid-template-columns:repeat(2,1fr)}
 .tile.m2{grid-column:1/-1}
 .rank{grid-template-columns:2.4rem 1fr auto;gap:.6rem}
 .hb{grid-template-columns:3.6rem 1fr 3.6rem;font-size:1rem}
 .vbars{height:140px}
 .ico{width:44px;height:44px}
 .polwrap{max-width:270px}
 section{padding-bottom:3.8rem}
 .quiz{grid-template-columns:1fr;gap:.6rem}
 .qc{min-height:3.6rem;padding:.55rem .9rem}
 .lanes{grid-template-columns:repeat(var(--m),minmax(0,1fr));gap:3px}
 .lanes>span:first-child{display:none}
 .ln{grid-column:1/-1;margin-top:.4rem;font-size:.95rem}
 .lm{font-size:0}.lm::after{content:attr(data-s);font-size:.72rem}
 .lanes>i{height:1.5rem;border-radius:4px}
 .mem{grid-template-columns:1fr;gap:.6rem}.md{padding:.7rem .9rem;border-radius:16px}.md b{font-size:2rem}.md q{font-size:.85rem}
 .mini .tile{padding:.5rem .6rem}.mini .tile p{font-size:.78rem}
 .foot{font-size:.86rem;line-height:1.32;max-height:calc(100vh - 10rem);overflow-y:auto;overscroll-behavior:contain}
 .foot li{margin:.22rem 0}
 .t-cmt .polwrap{max-width:215px}.t-cmt .line{margin-top:.55rem}.t-cmt .hb{margin:.28rem 0}
 .kick{font-size:.74rem;letter-spacing:.1em}
 /* dense cards: smaller text, and a scroll inside the card as the last resort */
 .robots{gap:.5rem}.rb{padding:.55rem .7rem;border-radius:14px;gap:0}.ico{width:30px;height:30px;margin-bottom:.1rem}
 .rb b{font-size:1.02rem}.rb span{font-size:.8rem;line-height:1.25}.rb small{font-size:.72rem}
 .recs{grid-template-columns:1fr 1fr;gap:.45rem}.rec{padding:.5rem .65rem;border-radius:12px}
 .rec b{font-size:1.25rem}.rec span{font-size:.76rem;line-height:1.25;overflow-wrap:anywhere}
 .cols3{gap:.55rem}.blk{padding:.75rem .9rem;border-radius:14px}.blk h3{font-size:1.08rem}.blk p{font-size:.88rem;line-height:1.35}
 .robots,.recs,.cols3{max-height:calc(100vh - 9.5rem);overflow-y:auto;overscroll-behavior:contain}
 .marq .chips{gap:.35rem}.marq .chips span{font-size:.8rem;line-height:1.2;padding:.22rem .65rem}
 .marq{max-height:8.3rem;overflow-y:auto;overscroll-behavior:contain}
 .tile{padding:.85rem 1rem}
 .anim .marq{max-height:none}
}
@media (prefers-reduced-motion:reduce){*,*::before,*::after{animation:none!important;transition:none!important}}
</style>
</head>
<body>
<svg id="grain" aria-hidden="true"><filter id="gf"><feTurbulence type="fractalNoise" baseFrequency=".8" numOctaves="2" stitchTiles="stitch"/><feColorMatrix type="saturate" values="0"/></filter><rect width="100%" height="100%" filter="url(#gf)"/></svg>
<div id="segs" aria-hidden="true">{{SEGS}}</div>
{{CARDS}}
<div id="ctl"><button id="play" type="button" aria-label="Play" aria-pressed="false" hidden>►</button><div id="prog" aria-live="polite">1 / {{N}}</div></div>
<script>
(function(){
  var q=new URLSearchParams(location.search),one=q.get('card'),start=+q.get('start')||1;
  var root=document.documentElement,cards=[].slice.call(document.querySelectorAll('section')),N=cards.length,cur=-1,timer=0;
  var segs=[].slice.call(document.querySelectorAll('#segs i')),prog=document.getElementById('prog'),pb=document.getElementById('play');
  var still=!!one||matchMedia('(prefers-reduced-motion: reduce)').matches;
  function show(i){
    if(i===cur)return;cur=i;prog.textContent=(i+1)+' / '+N;
    segs.forEach(function(s,k){s.className=k<i?'done':k===i?'cur':'';});
    cards.forEach(function(c,k){c.classList.toggle('on',k===i);});
    clearTimeout(timer);if(root.classList.contains('play'))timer=setTimeout(function(){step(1);},9000);
  }
  // share poster: only the poster, no controls. safe=1 removes project names, so that the image holds no client name.
  var pc=document.querySelector('section.t-poster');
  if(q.get('poster')&&pc){
    root.classList.add('pmode');cards.forEach(function(c){if(c!==pc)c.remove();});
    if(q.get('safe'))[].forEach.call(pc.querySelectorAll('.p5 span'),function(s,k){s.textContent='Project '+(k+1);});
    return;
  }
  if(one){cards.forEach(function(c,i){if(c.id!=='c'+one)c.style.display='none';else show(i);});return;}
  pb.hidden=false;
  // quiz: a tap on a choice marks the answer and stays on the card
  function answer(qz,k){
    if(qz.classList.contains('done'))return;
    var bs=qz.querySelectorAll('.qc'),a=+qz.dataset.a;if(!bs[k])return;
    qz.classList.add('done');bs[a].classList.add('ok');if(k!==a)bs[k].classList.add('no');
    qz.nextElementSibling.textContent=k===a?'Yes.':'It was '+bs[a].querySelector('span').textContent+'.';
  }
  [].forEach.call(document.querySelectorAll('.quiz'),function(qz){
    [].forEach.call(qz.querySelectorAll('.qc'),function(b,k){b.addEventListener('click',function(){answer(qz,k);});});
  });
  function go(i){i=Math.max(0,Math.min(N-1,i));cards[i].scrollIntoView({behavior:still?'auto':'smooth'});show(i);}
  function step(d){if(d>0&&cur===N-1)return setPlay(false);go(cur+d);}
  function setPlay(on){
    root.classList.toggle('play',on);pb.textContent=on?'❚❚':'►';
    pb.setAttribute('aria-pressed',on);pb.setAttribute('aria-label',on?'Pause':'Play');
    var c=cur;cur=-1;show(c);
  }
  pb.addEventListener('click',function(){setPlay(!root.classList.contains('play'));});
  // story navigation: right 2/3 forward, left 1/3 back, keys, horizontal swipe; plain scrolling stays
  document.addEventListener('click',function(e){
    if(e.target.closest('a,button,.chips,.marq')||String(getSelection()))return;
    step(e.clientX<innerWidth/3?-1:1);
  });
  addEventListener('keydown',function(e){
    var qz=cards[cur]&&cards[cur].querySelector('.quiz');
    if(qz&&/^[1-4]$/.test(e.key)&&!(e.altKey||e.ctrlKey||e.metaKey)){e.preventDefault();return answer(qz,+e.key-1);}
    if(e.altKey||e.ctrlKey||e.metaKey||(e.target.closest&&e.target.closest('button:not(.qc),a')))return;
    var d={ArrowRight:1,ArrowDown:1,PageDown:1,' ':e.shiftKey?-1:1,ArrowLeft:-1,ArrowUp:-1,PageUp:-1}[e.key];
    if(d){e.preventDefault();step(d);}
  });
  var tx=0,ty=0;
  addEventListener('touchstart',function(e){tx=e.touches[0].clientX;ty=e.touches[0].clientY;},{passive:true});
  addEventListener('touchend',function(e){
    var dx=e.changedTouches[0].clientX-tx,dy=e.changedTouches[0].clientY-ty;
    if(Math.abs(dx)>50&&Math.abs(dx)>1.5*Math.abs(dy))step(dx<0?1:-1);
  },{passive:true});
  // stagger index for each reveal element of a card, unless the page set one
  cards.forEach(function(c){[].forEach.call(c.querySelectorAll('.rv'),function(el,k){if(!el.style.getPropertyValue('--i'))el.style.setProperty('--i',k);});});
  if(!still)root.classList.add('anim');
  function count(el){
    var to=parseFloat(el.dataset.n),d=+el.dataset.d,t0=null,end=el.textContent,done=0;
    function f(t){if(done)return;t0=t0||t;var p=Math.min(1,(t-t0)/1300),v=to*(1-Math.pow(1-p,3));
      el.textContent=v.toLocaleString('en-US',{minimumFractionDigits:d,maximumFractionDigits:d});if(p<1)requestAnimationFrame(f);}
    requestAnimationFrame(f);
    setTimeout(function(){done=1;el.textContent=end;},1500);  // final value even when frames are throttled
  }
  function burst(c){
    var cv=document.createElement('canvas'),x=cv.getContext('2d'),w=cv.width=c.clientWidth,h=cv.height=c.clientHeight,P=[],t0=performance.now();
    var cols=['#c6f432','#ff4f9a','#5b22d6','#ff7a1a','#16c9a6','#2442e8','#f6f1e7','#cf1d37'];
    cv.className='cf';c.appendChild(cv);
    for(var k=0;k<170;k++){var a=Math.random()*Math.PI*2,s=5+Math.random()*11;
      P.push({x:w/2,y:h*.42,vx:Math.cos(a)*s,vy:Math.sin(a)*s-7,r:Math.random()*6,vr:Math.random()*.4-.2,c:cols[k%cols.length],s:7+Math.random()*7});}
    (function f(t){
      x.clearRect(0,0,w,h);
      P.forEach(function(p){p.vy+=.28;p.vx*=.985;p.x+=p.vx;p.y+=p.vy;p.r+=p.vr;
        x.save();x.translate(p.x,p.y);x.rotate(p.r);x.fillStyle=p.c;x.fillRect(-p.s/2,-p.s/4,p.s,p.s/2);x.restore();});
      if(cv.parentNode)requestAnimationFrame(f);
    })(t0);
    setTimeout(function(){cv.remove();},4200);
  }
  var io=new IntersectionObserver(function(es){es.forEach(function(e){
    if(!e.isIntersecting)return;var c=e.target;show(cards.indexOf(c));
    if(still||c.classList.contains('seen'))return;c.classList.add('seen');
    [].forEach.call(c.querySelectorAll('.n'),function(el){setTimeout(count,350,el);});
    if(c.dataset.confetti)setTimeout(burst,+c.dataset.confetti,c);
  });},{threshold:.5});
  if(start>1&&cards[start-1])cards[start-1].scrollIntoView();
  cards.forEach(function(c){io.observe(c);});
})();
</script>
</body>
</html>
'''


NO_ACTIVITY = 'No activity found in this range. Check the date range and the identities.'


def no_activity(D):
    return not D['totals']['contributions'] and not D['commits']['total']


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--data', required=True, help='data.json from collect.py')
    ap.add_argument('--story', help='story.json, see story.schema.md')
    ap.add_argument('--out', required=True, help='output HTML file')
    a = ap.parse_args()
    with open(a.data, encoding='utf-8') as f:
        D = json.load(f)
    check_data(D)
    story = None
    if a.story:
        try:
            with open(a.story, encoding='utf-8') as f:
                story = json.load(f)
        except (OSError, json.JSONDecodeError) as e:
            sys.exit(f'story.json: cannot read: {e}')
        errs = validate_story(story, D)
        if errs:
            sys.exit('story.json is not valid:\n' + '\n'.join(f'- {e}' for e in errs))
    page, ncards = build(D, story)
    with open(a.out, 'w', encoding='utf-8') as f:
        f.write(page)
    if no_activity(D):
        print(NO_ACTIVITY)
    print(f'Wrote {a.out} with {ncards} cards.')


if __name__ == '__main__':
    main()
