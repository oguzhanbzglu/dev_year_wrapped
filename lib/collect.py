#!/usr/bin/env python3
"""Collect one developer year from GitLab, GitHub, local git and the Claude Code prompt history.

Writes DIR/data.json and DIR/digest.md. Python 3 standard library only.
External commands: git, glab, gh. Network: GET requests through `glab api` and `gh api`
(search with -X GET, read-only GraphQL). Every reply is cached in DIR/cache/, so a second run
makes no request. Delete DIR/cache/ to fetch again.

data.json schema (all dates in the local time zone of the machine):
  meta        range, tz, hosts_used, hosts_skipped [{host, reason}], github {login}|null,
              sources {name: used bool}, identities {known, matched [{name, email(masked), count}]},
              generated, auto_keywords [str], dropped_push_events {host: {not_own, duplicate_sha, lookup_failed}},
              network_requests, fails [str]
  days        {YYYY-MM-DD: {source: count}}, source = each GitLab host and "github"
  totals      contributions, by_source, active_days, longest_streak {days, end},
              busiest_day {date, count, by_source, top_repo}
  mrs         items [{kind gitlab_mr|github_pr, host, project, iid, title, state opened|merged|closed,
              created, ended, days_open, notes, squash}], totals {opened, merged, closed_without_merge,
              still_open, reviewed, reviewed_by_kind, median_days_to_merge}, slowest [10 items],
              closed_without_merge [items], open_over_95_days {count, by_quarter}, reviewed [items]
  commits     total, by_month, by_project, in_mr_lists, repos, by_source, merge_commits_left_out,
              squash_only_groups_left_out, items [{sha, date, title, parents, projects, hosts, sources,
              merge, squash_commit, counted}] (one record for each own SHA, counted = part of total)
  lines       added, deleted (without assets), added_all, deleted_all (with assets), asset_extensions, asset_paths,
              by_month {month: {added, deleted, added_all, deleted_all, commits}},
              by_extension [{ext, total, q1..q4}]
  projects    items [{host, project, events, active_days, est_days, first, last}],
              repos [{repo, events, hosts}]
  clock       hours [24 counts], weekdays [7 counts, Monday first], weekend_active_days
  records     most_notes_mr, longest_wait_merge, most_pushes_branch_day, top_month_lines,
              median_month_lines, longest_mr_title, first_words
  quarters    [{label, months, commits, lines_added, mrs_opened, mrs_reviewed, prompts, mr_titles}]
  prompts     null without history, else total, skipped_personal, by_month, by_project, topics,
              struggle_phrases, busiest_day, slash_commands, struggle_samples {month: [str]}
  struggle    fix_titles_by_month {month: [fix, all]}, fix_samples [str], top_branch_days [items]
  first_seen  {keyword: {first, total, by_month}}
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import time
import unicodedata
import urllib.parse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta

FIX_RE = re.compile(r'fix|revert|wip|try|debug|hack|workaround|again|temp', re.I)
STRUGGLE_RE = re.compile(r"still|again|not work|doesn.?t work|didn.?t work|broken|crash|stuck|wrong|why|error|fail", re.I)
PERSONAL_RE = re.compile(r'bank|expense|salary|rent|tax|visa|family|insurance|invest|flight|doctor', re.I)
MERGE_RE = re.compile(r'^Merge (branch|remote-tracking|pull request|tag)', re.I)
ASSET = ('.obj', '.stl', '.dae', '.usd', '.usda', '.jsonl', '.ply', '.pcd', '.png', '.svg', '.lock', '.csv')
ASSET_DIRS = ('node_modules', 'dist', 'build', 'vendor', 'third_party')
ASSET_NAMES = ('.min.js', '.min.css', '.map', 'package-lock.json', 'yarn.lock')
SKIP_DIRS = {'install', 'build', '.cache', 'site-packages', 'node_modules'}
NOT_COUNTED = {'deleted', 'joined', 'left', 'imported'}
KW = ['moveit', 'ikfast', 'urdf', 'xacro', 'ros2_control', 'controller', 'hardware_interface', 'behavior', 'bt', 'perception',
      'yolo', 'camera', 'calibration', 'handeye', 'force', 'admittance', 'impedance', 'mpc', 'trajectory', 'planner', 'docker',
      'ci', 'pre-commit', 'launch', 'gui', 'qt', 'agent', 'llm', 'skill', 'test', 'gtest', 'pytest', 'franka', 'dobot', 'kuka',
      'ur', 'rebot', 'can', 'ethercat', 'ctrlx', 'realsense', 'depthai', 'octomap', 'pointcloud']
# Short or ambiguous keywords get their own pattern. Other words match at a word start.
SPECIAL = {'bt': r'(?<![a-z])bt(?![a-z])|behavior.?tree', 'ci': r'(?<![a-z])ci(?![a-z])|gitlab-ci',
           'ur': r'(?-i:\bUR\d*e?\b)|ur[0-9]+e?(?![a-z])|universal.?robot',
           'can': r'(?-i:\bCAN\b)|socketcan|can[0-9](?![a-z])|can.?bus', 'qt': r'(?<![a-z])qt|pyqt', 'test': r'(?<![a-z])tests?(?![a-z])',
           'agent': r'(?<![a-z])agents?(?![a-z])', 'skill': r'(?<![a-z])skills?(?![a-z])', 'handeye': r'hand.?eye', 'pre-commit': r'pre.?commit',
           'force': r'(?<![a-z])force', 'gui': r'(?<![a-z])gui', 'mpc': r'(?<![a-z])mpcc?(?![a-z])', 'llm': r'(?<![a-z])llms?(?![a-z])'}
KWRE = {k: re.compile(SPECIAL.get(k, r'(?<![a-z])' + re.escape(k)), re.I) for k in KW}
# Common English and git words that are never a topic.
STOP = set('''add adds added adding fix fixes fixed fixing update updates updated updating merge merged merging branch branches
with from into this that these those then than when what where which while will would should could have been were they them
their there here also only some more most other just make makes made used uses using use set sets new old for and the not
remove removed removes removing change changes changed changing move moved rename renamed refactor refactored cleanup clean
initial init first last version bump revert reverts reverted master main develop feature feat chore docs readme wip tmp temp
file files code line lines work works working does done after before over under about each both same like need needs want
again back down left right part parts name names list default support supported option options value values
correct check checks small minor typo format style draft based able enable enabled disable disabled
real repo repos commit commits index start setup config configs configuration document documents time edit issue issues
auto method group item items request requests pull push step steps
'''.split())

CACHE = ''
REQUESTS = []
FAILS = []
MATCHED = []  # identities with the full e-mail, for the terminal only


# ---------- helpers ----------
def fold(s):
    s = unicodedata.normalize('NFKD', str(s or '')).translate({0x131: 'i', 0x142: 'l', 0xF8: 'o', 0x111: 'd', 0xDF: 'ss'})
    return ''.join(c for c in s if not unicodedata.combining(c)).lower()


def local(iso):
    return datetime.fromisoformat(iso.replace('Z', '+00:00')).astimezone()


def mon(d):
    return d.strftime('%Y-%m')


def short(s, n=140):
    return ' '.join(str(s or '').split())[:n]


def med(xs):
    return round(statistics.median(xs), 1) if xs else None


def mask(email):
    return '***@' + email.split('@')[-1] if '@' in email else '***'


def rkey(name):
    # Names that differ only by case or by - against _ are one repo.
    return name.lower().replace('-', '_')


def kws(text):
    return [k for k, r in KWRE.items() if r.search(text)]


def is_asset(p):
    # numstat shows a rename as "a/{x => y}/f" or "x => y". Check the new path.
    p = p.lower()
    new = re.sub(r'\{[^{}]*=> ([^{}]*)\}', r'\1', p).split(' => ')[-1].replace('//', '/').strip()
    return new.endswith(ASSET + ASSET_NAMES) or any(d in ASSET_DIRS for d in new.split('/')[:-1])


def auto_keywords(texts, n=30):
    # Words of 4 or more letters that occur 8 times or more and that the fixed list does not cover.
    cnt = Counter(t for s in texts for t in re.split(r'[^a-z0-9]+', fold(s)) if len(t) >= 4 and not t.isdigit() and t not in STOP)
    out = []
    for w, c in cnt.most_common():
        # A word matches at a word start, so "robot" already covers "robots".
        if c >= 8 and len(out) < n and not kws(w) and not any(w.startswith(x) for x in out):
            out.append(w)
    return out


def cache_file(host, path):
    k = re.sub(r'[^A-Za-z0-9]+', '_', host + '_' + path)
    if len(k) > 200:
        k = k[:180] + '_' + hashlib.sha1(k.encode()).hexdigest()[:12]
    return os.path.join(CACHE, k + '.json')


def is_err(d):
    return isinstance(d, dict) and ('_error' in d or 'error' in d)


def errmsg(d):
    return short(d.get('_error') or d.get('error') or d.get('message') or d, 160) if isinstance(d, dict) else short(d, 160)


def run_cached(host, path, cmd):
    # Failures are cached too, so that a second run makes no request.
    f = cache_file(host, path)
    if os.path.exists(f):
        with open(f) as fh:
            return json.load(fh)
    REQUESTS.append(host)
    for attempt in (0, 1):
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        except (OSError, subprocess.TimeoutExpired) as e:
            d = {'_error': short(e, 200)}
            break
        if r.returncode == 0:
            try:
                d = json.loads(r.stdout)
            except json.JSONDecodeError as e:
                d = {'_error': f'no JSON: {e}'}
            break
        d = {'_error': short(r.stderr or r.stdout, 200)}
        if attempt == 0 and 'rate limit' in d['_error'].lower():
            time.sleep(61)
            continue
        break
    with open(f, 'w') as fh:
        json.dump(d, fh)
    return d


def gl(host, path):
    return run_cached(host, path, ['glab', 'api', '--hostname', host, path])


def gh(*args):
    return run_cached('github.com', ' '.join(args), ['gh', 'api', *args])


def paged(host, path, cap=100):
    out = []
    for page in range(1, cap + 1):
        d = gl(host, f'{path}&per_page=100&page={page}')
        if not isinstance(d, list):
            raise RuntimeError(errmsg(d))
        out += d
        if len(d) < 100:
            return out
    raise RuntimeError(f'more than {cap} pages')


def pmap(fn, items):
    with ThreadPoolExecutor(8) as ex:
        return list(ex.map(fn, items))


# ---------- identity ----------
class Identity:
    def __init__(self, exclude=()):
        self.emails, self.logins, self.names = set(), set(), set()
        self.exclude = [fold(x) for x in exclude if x]
        self.matched = Counter()

    def add(self, emails=(), logins=(), names=()):
        self.emails |= {fold(e) for e in emails if e and '@' in e}
        self.logins |= {fold(x) for x in logins if x}
        self.names |= {n.strip() for n in names if n and n.strip()}

    def pairs(self):
        out = set()
        for n in self.names:
            t = [x for x in re.split(r'[^a-z0-9]+', fold(n)) if x]
            if len(t) >= 2:
                out.add((t[0], t[-1]))
        return out

    def excluded(self, name, email):
        return any(x in fold(name) or x in fold(email) for x in self.exclude)

    def own(self, name, email, count=True):
        name, email = name or '', email or ''
        e, n = fold(email), fold(name)
        if self.excluded(name, email):
            return False
        lp = e.split('@')[0]
        nt = [t for t in re.split(r'[^a-z0-9]+', n) if t]
        toks = set(nt) | set(re.split(r'[^a-z0-9]+', lp))
        flat = lambda s: re.sub(r'[^a-z0-9]+', '', s)
        # A login matches only as a whole: the local part, the local part after a GitHub "12345+" prefix,
        # the whole name without separators, or one whole token of the name or the local part.
        ok = e in self.emails or any(len(x) >= 3 and (x == lp or x == re.sub(r'^\d+\+', '', lp) or flat(x) == flat(n) or x in toks)
                                     for x in self.logins) \
            or any(a in nt and b in nt for a, b in self.pairs())
        if ok and count:
            self.matched[(name, email)] += 1
        return ok

    def author_tokens(self):
        # Spellings for the GitLab `author=` filter: name tokens as written, folded, and folded with a capital.
        toks = set()
        for n in self.names:
            for t in (n.split()[0], n.split()[-1]) if len(n.split()) >= 2 else ():
                f = fold(t)
                toks |= {t, f, f[:1].upper() + f[1:]}
        for x in self.logins:
            if not any(fold(t) in x for t in toks):
                toks.add(x)
        return sorted(t for t in toks if len(t) >= 3)


# ---------- detection ----------
def glab_config_hosts():
    base = os.environ.get('GLAB_CONFIG_DIR') or os.path.join(os.environ.get('XDG_CONFIG_HOME') or os.path.expanduser('~/.config'), 'glab-cli')
    try:
        lines = open(os.path.join(base, 'config.yml')).read().splitlines()
    except OSError:
        lines = []
    hosts, inside, indent = [], False, None
    for line in lines:
        if re.match(r'^hosts:\s*$', line):
            inside = True
        elif inside and line.strip() and not line[0].isspace():
            inside = False
        elif inside:
            m = re.match(r'^(\s+)([A-Za-z0-9.\-:]+):\s*$', line)
            if m and (indent is None or m.group(1) == indent):
                indent = m.group(1)
                hosts.append(m.group(2))
    if not hosts and shutil.which('glab'):
        hosts = status_hosts()
    return list(dict.fromkeys(hosts))


def status_hosts(text=None):
    # The config file can be in another place. `glab auth status` knows it. Some versions print to stderr.
    # Only host names leave this function. The `user` request later tests each host.
    if text is None:
        try:
            r = subprocess.run(['glab', 'auth', 'status'], capture_output=True, text=True, timeout=60)
            text = r.stdout + '\n' + r.stderr
        except (OSError, subprocess.TimeoutExpired):
            return []
    hosts = []
    for line in text.splitlines():
        m = re.match(r'([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+(?::\d+)?)\s*$', line) or re.search(r'Logged in to ([A-Za-z0-9.\-:]+[A-Za-z0-9])', line)
        if m:
            hosts.append(m.group(1))
    return list(dict.fromkeys(hosts))


def detect(args, ident):
    used, skipped, users = [], [], {}
    hosts = args.hosts.split(',') if args.hosts else glab_config_hosts()
    if not shutil.which('glab'):
        skipped += [{'host': h, 'reason': 'glab is not installed'} for h in hosts] or [{'host': 'GitLab', 'reason': 'glab is not installed'}]
    else:
        if not hosts:
            skipped.append({'host': 'GitLab', 'reason': 'no host in the glab config (run `glab auth login --hostname <host>`)'})
        for h in hosts:
            u = gl(h, 'user')
            if not isinstance(u, dict) or is_err(u) or 'username' not in u:
                skipped.append({'host': h, 'reason': errmsg(u)})
                continue
            used.append(h)
            users[h] = u
            ident.add([u.get('email'), u.get('public_email'), u.get('commit_email')], [u['username']], [u.get('name')])
    github = None
    if args.no_github:
        skipped.append({'host': 'github.com', 'reason': '--no-github'})
    elif not shutil.which('gh'):
        skipped.append({'host': 'github.com', 'reason': 'gh is not installed'})
    else:
        u = gh('user')
        if is_err(u) or 'login' not in u:
            skipped.append({'host': 'github.com', 'reason': errmsg(u)})
        else:
            github = u['login']
            ident.add([u.get('email'), f'{u.get("id")}+{github}@users.noreply.github.com', f'{github}@users.noreply.github.com'],
                      [github], [u.get('name')])
    for key in ('user.name', 'user.email'):
        v = subprocess.run(['git', 'config', '--global', key], capture_output=True, text=True).stdout.strip()
        if key == 'user.email':
            ident.add(emails=[v])
        elif ' ' in v:
            ident.add(names=[v])
        else:
            ident.add(logins=[v])
    if args.name:
        ident.add(names=[args.name])
    return used, skipped, users, github


# ---------- commits ----------
class Commits:
    def __init__(self, ident, start, end):
        self.ident, self.start, self.end = ident, start, end
        self.c = {}

    def add(self, sha, d, title, parents, name, email, host, proj, src, files=None, force=False):
        if not (force or self.ident.own(name, email)) or self.ident.excluded(name, email):
            return
        dd = local(d)
        if not self.start <= dd.date() <= self.end:
            return
        if force:
            self.ident.matched[(name, email or '')] += 1
        r = self.c.setdefault(sha, {'sha': sha, 'date': dd.isoformat(), 'title': title, 'parents': parents,
                                    'hosts': set(), 'projects': set(), 'sources': set(), 'files': None})
        r['hosts'].add(host)
        r['projects'].add(proj)
        r['sources'].add(src)
        if parents is not None and r['parents'] is None:
            r['parents'] = parents
        if files is not None and r['files'] is None:
            r['files'] = files


def find_repos(root, depth=5):
    repos = []
    root = os.path.abspath(root)
    for dirpath, dirnames, filenames in os.walk(root):
        level = dirpath[len(root):].count(os.sep)
        if '.git' in dirnames or '.git' in filenames:
            repos.append(dirpath)
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and d != '.git'] if level < depth - 1 else []
    return sorted(repos)


def origin(repo):
    u = subprocess.run(['git', '-C', repo, 'remote', 'get-url', 'origin'], capture_output=True, text=True).stdout.strip()
    m = re.search(r'(?:@|//)(?:[^@/]*@)?([^/:]+)[:/](.+?)(?:\.git)?/?$', u)
    return (m.group(1), m.group(2)) if m else ('none', os.path.basename(repo))


def scan_local(C, root, since):
    repos = find_repos(root)
    fmt = '--pretty=format:@@%H%x1f%P%x1f%aI%x1f%an%x1f%ae%x1f%s'
    for repo in repos:
        h, p = origin(repo)
        for src, extra in (('local', ['--all', '--numstat']), ('reflog', ['--all', '--reflog'])):
            try:
                o = subprocess.run(['git', '-C', repo, 'log', *extra, f'--since={since}', fmt], capture_output=True, text=True, timeout=90)
            except subprocess.TimeoutExpired:
                FAILS.append(f'git log timeout ({src}): {repo}')
                continue
            cur = None
            for line in o.stdout.splitlines():
                if line.startswith('@@'):
                    if cur:
                        C.add(*cur[:9], files=cur[9] if src == 'local' else None)
                    f = line[2:].split('\x1f')
                    cur = (f[0], f[2], f[5], len(f[1].split()), f[3], f[4], 'local:' + h, p, src, []) if len(f) == 6 else None
                elif cur and line.count('\t') >= 2:
                    a, d, path = line.split('\t', 2)
                    cur[9].append((int(a) if a.isdigit() else 0, int(d) if d.isdigit() else 0, path))
            if cur:
                C.add(*cur[:9], files=cur[9] if src == 'local' else None)
    return len(repos)


def gitlab_commits(C, host, pids, pname, tokens, start, end_excl):
    q = f'repository/commits?all=true&since={start}T00:00:00Z&until={end_excl}T00:00:00Z'

    def win(pid, extra, a, b):
        # GitLab bug: with all=true, page 2 can return page 1 again. So read page 1 only and halve the window while it is full.
        d = gl(host, f'projects/{pid}/repository/commits?all=true&since={a}Z&until={b}Z&per_page=100&page=1{extra}')
        if not isinstance(d, list):
            raise RuntimeError(errmsg(d))
        if len(d) < 100:
            return d
        x, y = datetime.fromisoformat(a), datetime.fromisoformat(b)
        if y - x < timedelta(hours=1):
            FAILS.append(f'{host} project {pid}{extra}: 100+ commits in one hour at {a}, rest lost')
            return d
        m = (x + (y - x) / 2).replace(microsecond=0).isoformat()
        return win(pid, extra, a, m) + win(pid, extra, m, b)

    def one(pid):
        cs = []
        try:
            for t in tokens:
                cs += win(pid, '&author=' + urllib.parse.quote(t), f'{start}T00:00:00', f'{end_excl}T00:00:00')
            first = gl(host, f'projects/{pid}/{q}&per_page=100&page=1')  # catches spellings that author= misses
            cs += first if isinstance(first, list) else []
        except RuntimeError as e:
            FAILS.append(f'{host} commits {pname.get(pid, pid)}: {e}')
        return pid, cs

    for pid, cs in pmap(one, sorted(pids)):
        for c in cs:
            C.add(c['id'], c['authored_date'], c['title'], len(c.get('parent_ids') or []) or None,
                  c['author_name'], c['author_email'], host, pname.get(pid, f'id:{pid}'), 'server')


def mr_commit_lists(C, host, mrs, sq):
    def one(m):
        try:
            return m, paged(host, f'projects/{m["project_id"]}/merge_requests/{m["iid"]}/commits?x=1')
        except RuntimeError as e:
            FAILS.append(f'{host} MR commits {m["_p"]}!{m["iid"]}: {e}')
            return m, []
    for m, cs in pmap(one, mrs):
        if m.get('squash_commit_sha') in sq:
            sq[m['squash_commit_sha']] = [c['id'] for c in cs]
        for c in cs:
            C.add(c['id'], c['authored_date'], c['title'], len(c.get('parent_ids') or []) or None,
                  c['author_name'], c['author_email'], host, m['_p'], 'mr')


def github_search(kind, q):
    items, total = [], None
    for page in range(1, 11):
        d = gh('-X', 'GET', f'search/{kind}', '-f', f'q={q}', '-f', 'per_page=100', '-f', f'page={page}')
        if is_err(d) or 'items' not in d:
            FAILS.append(f'github search/{kind} page {page}: {errmsg(d)}')
            break
        total = d.get('total_count')
        items += d['items']
        if len(d['items']) < 100:
            break
    return items, total


# ---------- main collection ----------
def collect(args):
    today = datetime.now().astimezone().date()
    end = date.fromisoformat(args.to) if args.to else today
    start = date.fromisoformat(args.frm) if args.frm else end - timedelta(days=364)
    now = datetime.now().astimezone()
    ident = Identity(args.exclude_identity)
    used, skipped, users, login = detect(args, ident)
    for s in skipped:
        print(f'skip {s["host"]}: {s["reason"]}')
    C = Commits(ident, start, end)
    nrepos = scan_local(C, args.scan_root, (start - timedelta(days=60)).isoformat())
    if not used and not login and not C.c:
        sys.exit('No data source works and no own local commit was found.\n'
                 'Log in to your GitLab with `glab auth login --hostname <host>` and/or to GitHub with `gh auth login`,\n'
                 'or set --scan-root to the folder with your git clones, or check --name.')

    after = (start - timedelta(days=2)).isoformat()
    before = f'&before={(end + timedelta(days=2)).isoformat()}' if end < today else ''
    mr_after = f'{(start - timedelta(days=1)).isoformat()}T00:00:00Z'
    mr_before = f'&created_before={(end + timedelta(days=2)).isoformat()}T00:00:00Z' if end < today else ''
    in_range = lambda dt: start <= dt.date() <= end

    events, mrs, reviewed, sq = [], [], [], {}  # sq: squash commit SHA of an own squash-merged MR -> its source SHAs
    for h in used:
        me = users[h]['username']
        try:
            ev = paged(h, f'events?after={after}{before}')
        except RuntimeError as e:
            FAILS.append(f'{h} events: {e}')
            ev = []
        try:
            own = paged(h, f'merge_requests?scope=all&author_username={me}&created_after={mr_after}{mr_before}')
        except RuntimeError as e:
            FAILS.append(f'{h} own MRs: {e}')
            own = []
        try:
            rv = paged(h, f'merge_requests?scope=all&reviewer_username={me}&created_after={mr_after}{mr_before}')
        except RuntimeError as e:
            FAILS.append(f'{h} reviewed MRs: {e}')
            rv = []
        ev = [e for e in ev if in_range(local(e['created_at']))]
        own = [m for m in own if in_range(local(m['created_at']))]
        pids = sorted({e['project_id'] for e in ev if e.get('project_id')} | {m['project_id'] for m in own})
        pname = {}
        for pid, d in zip(pids, pmap(lambda p: gl(h, f'projects/{p}'), pids)):
            pname[pid] = d.get('path_with_namespace') if isinstance(d, dict) and not is_err(d) else f'id:{pid}'
        for e in ev:
            e['_h'], e['_d'], e['_p'] = h, local(e['created_at']), pname.get(e.get('project_id'), '-')
        events += ev
        for m in own:
            m['_p'] = m.get('references', {}).get('full', '').split('!')[0] or pname.get(m['project_id'], f'id:{m["project_id"]}')
            if m.get('squash') and m['state'] == 'merged' and m.get('squash_commit_sha'):
                sq[m['squash_commit_sha']] = []
            mrs.append(mr_item('gitlab_mr', h, m['_p'], m['iid'], m['title'], m['state'], m['created_at'],
                               m.get('merged_at') or m.get('closed_at'), m.get('user_notes_count', 0), m.get('squash'), now))
        for m in rv:
            if m.get('author', {}).get('username') != me and in_range(local(m['created_at'])):
                reviewed.append({'kind': 'gitlab_mr', 'host': h, 'project': m.get('references', {}).get('full', '').split('!')[0],
                                 'title': m['title'], 'created': local(m['created_at']).isoformat()})
        gitlab_commits(C, h, pids, pname, ident.author_tokens(), start, end + timedelta(days=1))
        mr_commit_lists(C, h, own, sq)

    calendar = Counter()
    gh_meta = None
    if login:
        q = f'author:{login} type:pr created:{start}..{end}'
        for it in github_search('issues', q)[0]:
            repo = '/'.join(it['repository_url'].split('/')[-2:])
            merged = (it.get('pull_request') or {}).get('merged_at')
            state = 'merged' if merged else 'opened' if it['state'] == 'open' else 'closed'
            mrs.append(mr_item('github_pr', 'github.com', repo, it['number'], it['title'], state, it['created_at'],
                               merged or it.get('closed_at'), it.get('comments', 0), None, now))
        for it in github_search('issues', f'reviewed-by:{login} -author:{login} type:pr created:{start}..{end}')[0]:
            reviewed.append({'kind': 'github_pr', 'host': 'github.com', 'project': '/'.join(it['repository_url'].split('/')[-2:]),
                             'title': it['title'], 'created': local(it['created_at']).isoformat()})
        items, total = github_search('commits', f'author:{login} author-date:{start}..{end}')
        for i in items:
            c = i['commit']
            C.add(i['sha'], c['author']['date'], c['message'].split('\n')[0], len(i.get('parents') or []) or None,
                  c['author']['name'], c['author']['email'], 'github.com', i['repository']['full_name'], 'github', force=True)
        s = start
        while s <= end:  # the calendar query takes at most one year
            e = min(end, s + timedelta(days=364))
            d = gh('graphql', '-f', 'query=query{viewer{contributionsCollection(from:"%sT00:00:00Z",to:"%sT23:59:59Z")'
                   '{contributionCalendar{totalContributions weeks{contributionDays{date contributionCount}}}}}}' % (s, e))
            try:
                for w in d['data']['viewer']['contributionsCollection']['contributionCalendar']['weeks']:
                    for x in w['contributionDays']:
                        if s <= date.fromisoformat(x['date']) <= e:
                            calendar[x['date']] += x['contributionCount']
            except (KeyError, TypeError):
                FAILS.append(f'github calendar {s}..{e}: {errmsg(d)}')
            s = e + timedelta(days=1)
        gh_meta = {'login': login, 'commit_search_total': total, 'commit_search_read': len(items)}

    return build(args, start, end, now, ident, used, skipped, gh_meta, C, events, mrs, reviewed, sq, calendar, nrepos)



def mr_item(kind, host, project, iid, title, state, created, ended, notes, squash, now):
    c = local(created)
    e = local(ended) if ended and state != 'opened' else None
    return {'kind': kind, 'host': host, 'project': project, 'iid': iid, 'title': title, 'state': state,
            'created': c.isoformat(), 'ended': e.isoformat() if e else None,
            'days_open': round(((e or now) - c).total_seconds() / 86400, 1), 'notes': notes or 0, 'squash': squash}


def head_is_own(C, ident, own_shas, e):
    sha = (e.get('push_data') or {}).get('commit_to')
    if not sha:
        return 'lookup_failed'
    if sha in own_shas:
        return 'own'
    d = gl(e['_h'], f'projects/{e["project_id"]}/repository/commits/{sha}')
    if not isinstance(d, dict) or is_err(d) or 'author_email' not in d:
        return 'lookup_failed'
    return 'own' if ident.own(d['author_name'], d['author_email'], count=False) else 'not_own'


def build(args, start, end, now, ident, used, skipped, gh_meta, C, events, mrs, reviewed, sq, calendar, nrepos):
    months = []
    m = date(start.year, start.month, 1)
    while m <= end:
        months.append(m.strftime('%Y-%m'))
        m = date(m.year + m.month // 12, m.month % 12 + 1, 1)
    sizes = [len(months) // 4 + (1 if i < len(months) % 4 else 0) for i in range(4)]
    periods = [months[sum(sizes[:i]):sum(sizes[:i + 1])] for i in range(4)]
    assert sum(len(p) for p in periods) == len(months)
    qof = {mm: i for i, p in enumerate(periods) for mm in p}

    # commits: no merges, one per (author second, title), without groups made only of automatic squash commits
    allc = list(C.c.values())
    for c in allc:
        c['merge'] = (c['parents'] or 0) > 1 or (c['parents'] is None and bool(MERGE_RE.match(c['title'])))
    groups = defaultdict(list)
    for c in allc:
        if not c['merge']:
            groups[(c['date'][:19], c['title'].strip())].append(c)
    real = {k: g for k, g in groups.items() if not all(c['sha'] in sq for c in g)}
    own_shas = set(C.c) | set(sq)

    # events: own pushes only, one count per head SHA, deleted/joined/left/imported out
    events = sorted([e for e in events if e['action_name'] not in NOT_COUNTED], key=lambda e: e['_d'])
    pushes = [e for e in events if e['action_name'].startswith('pushed') and e.get('push_data')]
    verdict = dict(zip(map(id, pushes), pmap(lambda e: head_is_own(C, ident, own_shas, e), pushes)))
    dropped = {h: Counter({'not_own': 0, 'duplicate_sha': 0, 'lookup_failed': 0}) for h in used}
    counted, heads = [], set()
    for e in events:
        if id(e) in verdict:
            v = verdict[id(e)]
            if v != 'own':
                dropped[e['_h']][v] += 1
                continue
            sha = e['push_data']['commit_to']
            if sha in heads:
                dropped[e['_h']]['duplicate_sha'] += 1
                continue
            heads.add(sha)
        counted.append(e)
    cpush = [e for e in counted if e['action_name'].startswith('pushed') and e.get('push_data')]

    # days
    srcs = used + (['github'] if gh_meta else [])
    days = {}
    d = start
    while d <= end:
        days[d.isoformat()] = {s: 0 for s in srcs}
        d += timedelta(days=1)
    for e in counted:
        days[e['_d'].date().isoformat()][e['_h']] += 1
    for k, n in calendar.items():
        if k in days:
            days[k]['github'] += n
    tot = {k: sum(v.values()) for k, v in days.items()}
    streak = best = 0
    best_end = None
    for k in sorted(tot):
        streak = streak + 1 if tot[k] else 0
        if streak > best:
            best, best_end = streak, k
    busiest = max(sorted(tot), key=lambda k: tot[k]) if tot else None
    brepo = Counter(e['_p'].split('/')[-1] for e in counted if e['_d'].date().isoformat() == busiest).most_common(1)
    totals = {'contributions': sum(tot.values()), 'by_source': {s: sum(v[s] for v in days.values()) for s in srcs},
              'active_days': sum(1 for n in tot.values() if n), 'longest_streak': {'days': best, 'end': best_end},
              'busiest_day': {'date': busiest, 'count': tot.get(busiest, 0), 'by_source': days.get(busiest),
                              'top_repo': brepo[0][0] if brepo else None}}
    assert totals['contributions'] == sum(totals['by_source'].values())

    # MRs and PRs
    mrs.sort(key=lambda r: r['created'])
    mg = [r for r in mrs if r['state'] == 'merged']
    long_open = [r for r in mrs if r['days_open'] > 95]
    mrs_sec = {
        'items': mrs,
        'totals': {'opened': len(mrs), 'merged': len(mg), 'closed_without_merge': sum(r['state'] == 'closed' for r in mrs),
                   'still_open': sum(r['state'] == 'opened' for r in mrs), 'reviewed': len(reviewed),
                   'reviewed_by_kind': dict(Counter(r['kind'] for r in reviewed)),
                   'by_kind': dict(Counter(r['kind'] for r in mrs)),
                   'median_days_to_merge': med([r['days_open'] for r in mg]),
                   'median_days_to_merge_by_host': {h: med([r['days_open'] for r in mg if r['host'] == h]) for h in sorted({r['host'] for r in mg})}},
        'slowest': sorted([r for r in mrs if r['state'] in ('merged', 'opened')], key=lambda r: -r['days_open'])[:10],
        'closed_without_merge': [r for r in mrs if r['state'] == 'closed'],
        'open_over_95_days': {'count': len(long_open), 'by_quarter': dict(Counter(f'Q{qof[r["created"][:7]] + 1}' for r in long_open if r['created'][:7] in qof))},
        'reviewed': reviewed}

    # commits section
    def gproj(g):
        cnt = Counter(p for c in g for p in c['projects'])
        return max(sorted(cnt), key=cnt.get)  # sorted: a tie goes to the first path, not to the random set order
    cm = Counter(k[0][:7] for k in real)
    bp, bpn = Counter(), {}  # the first spelling in date order is the display name
    for _, g in sorted(real.items()):
        p = gproj(g)
        bpn.setdefault(rkey(p), p)
        bp[rkey(p)] += 1
    commits = {'total': len(real), 'by_month': dict(sorted(cm.items())),
               'by_project': {bpn[x]: v for x, v in bp.most_common()},
               'in_mr_lists': sum(any('mr' in c['sources'] for c in g) for g in real.values()),
               'repos': len({rkey(p.split('/')[-1]) for g in real.values() for c in g for p in c['projects']}),
               'by_source': dict(Counter(s for g in real.values() for s in set().union(*(c['sources'] for c in g))).most_common()),
               'unique_shas_no_merge': sum(len(g) for g in groups.values()),
               'merge_commits_left_out': sum(c['merge'] for c in allc),
               'squash_only_groups_left_out': len(groups) - len(real),
               'items': [{'sha': c['sha'], 'date': c['date'], 'title': c['title'], 'parents': c['parents'], 'projects': sorted(c['projects']),
                          'hosts': sorted(c['hosts']), 'sources': sorted(c['sources']), 'merge': c['merge'], 'squash_commit': c['sha'] in sq,
                          'counted': not c['merge'] and (c['date'][:19], c['title'].strip()) in real} for c in sorted(allc, key=lambda c: c['date'])]}

    # lines from local numstat, one commit per group. A squash commit counts only when no source commit of its MR has numstat.
    lm = defaultdict(Counter)
    ext = defaultdict(Counter)
    for k, g in groups.items():
        files = next((c['files'] for c in g if c['files'] is not None), None)
        if files is None or k not in real and any(C.c.get(x, {}).get('files') is not None for c in g for x in sq.get(c['sha'], [])):
            continue
        mm = k[0][:7]
        lm[mm]['commits'] += 1
        for a, dl, p in files:
            asset = is_asset(p)
            lm[mm]['added_all'] += a
            lm[mm]['deleted_all'] += dl
            if not asset:
                lm[mm]['added'] += a
                lm[mm]['deleted'] += dl
            x = os.path.splitext(p.split('=>')[-1].strip(' }'))[1].lower() or os.path.basename(p)
            ext[x][f'q{qof.get(mm, 0) + 1}'] += a + dl
    lines = {k: sum(v[k] for v in lm.values()) for k in ('added', 'deleted', 'added_all', 'deleted_all')}
    lines.update({'asset_extensions': list(ASSET), 'asset_paths': [d + '/' for d in ASSET_DIRS] + list(ASSET_NAMES), 'by_month': {mm: dict(v) for mm, v in sorted(lm.items())},
                  'by_extension': [{'ext': x, 'total': sum(c.values()), **{f'q{i}': c[f'q{i}'] for i in range(1, 5)}}
                                   for x, c in sorted(ext.items(), key=lambda x: -sum(x[1].values()))[:25]]})

    # projects
    byday = defaultdict(Counter)
    for e in counted:
        byday[e['_d'].date()][(e['_h'], e['_p'])] += 1
    est = Counter()
    for c in byday.values():
        n = sum(c.values())
        for p, k in c.items():
            est[p] += k / n
    pev = defaultdict(list)
    for e in counted:
        pev[(e['_h'], e['_p'])].append(e['_d'].date())
    rep, rh, rname = Counter(), defaultdict(set), {}
    for e in counted:
        r = e['_p'].split('/')[-1]
        rname.setdefault(rkey(r), r)
        rep[rkey(r)] += 1
        rh[rkey(r)].add(e['_h'])
    projects = {'items': [{'host': h, 'project': p, 'events': len(ds), 'active_days': len(set(ds)), 'est_days': round(est[(h, p)], 2),
                           'first': min(ds).isoformat(), 'last': max(ds).isoformat()}
                          for (h, p), ds in sorted(pev.items(), key=lambda x: -est[x[0]])],
                'repos': [{'repo': rname[r], 'events': n, 'hosts': sorted(rh[r])} for r, n in rep.most_common()]}

    clock = {'hours': [sum(1 for e in counted if e['_d'].hour == h) for h in range(24)],
             'weekdays': [sum(1 for e in counted if e['_d'].weekday() == i) for i in range(7)],
             'weekend_active_days': sum(1 for k, n in tot.items() if n and date.fromisoformat(k).weekday() >= 5)}

    # records
    bd = Counter((e['_h'], e['_p'], e['push_data'].get('ref'), e['_d'].date().isoformat()) for e in cpush)
    added = {mm: v['added'] for mm, v in lm.items()}
    top_notes = max(mrs, key=lambda r: r['notes'], default=None)
    slow = max(mg, key=lambda r: r['days_open'], default=None)
    longest = max(mrs, key=lambda r: len(r['title']), default=None)
    pick = lambda r: {k: r[k] for k in ('kind', 'host', 'project', 'title', 'notes', 'days_open', 'created')} if r else None
    records = {'most_notes_mr': pick(top_notes), 'longest_wait_merge': pick(slow),
               'most_pushes_branch_day': [{'host': h, 'project': p, 'ref': r, 'date': dd, 'pushes': n} for (h, p, r, dd), n in bd.most_common(1)],
               'top_month_lines': max(added.items(), key=lambda x: x[1]) if added else None,
               'median_month_lines': med(list(added.values())),
               'longest_mr_title': {'title': longest['title'], 'chars': len(longest['title'])} if longest else None,
               'first_words': Counter(r['title'].split()[0].split('/')[0].capitalize() for r in mrs if r['title'].split()).most_common(5)}

    # topic words of this person, added to the fixed list for first_seen and the prompt topics
    pnames = {p.split('/')[-1] for _, p in pev} | {p.split('/')[-1] for p in bpn.values()}
    auto = auto_keywords([r['title'] for r in mrs] + [k[1] for k in real] + sorted(pnames))
    KWRE.update({w: re.compile(r'(?<![a-z])' + re.escape(w), re.I) for w in auto})

    # prompts
    prompts = None if args.no_prompts else load_prompts(args, start, end)

    quarters = []
    for i, p in enumerate(periods):
        quarters.append({'label': f'Q{i + 1}', 'months': p, 'commits': sum(cm[mm] for mm in p),
                         'lines_added': sum(lm[mm]['added'] for mm in p),
                         'mrs_opened': sum(r['created'][:7] in p for r in mrs),
                         'mrs_reviewed': sum(r['created'][:7] in p for r in reviewed),
                         'prompts': sum(prompts['by_month'].get(mm, {}).get('prompts', 0) for mm in p) if prompts else None,
                         'mr_titles': [r['title'] for r in mrs if r['created'][:7] in p]})

    titles = [(e['_d'], e['push_data']['commit_title']) for e in cpush if e['push_data'].get('commit_title')]
    tm, fm = Counter(mon(d) for d, _ in titles), Counter(mon(d) for d, s in titles if FIX_RE.search(s))
    fx = [f'{d.date()} {short(s)}' for d, s in titles if FIX_RE.search(s)]
    struggle = {'fix_titles_by_month': {mm: [fm[mm], tm[mm]] for mm in sorted(tm)},
                'fix_samples': fx[::max(1, len(fx) // 25)][:25],
                'top_branch_days': [{'host': h, 'project': p, 'ref': r, 'date': dd, 'pushes': n} for (h, p, r, dd), n in bd.most_common(15)]}

    first, kwm = {}, defaultdict(Counter)
    for k, g in sorted(real.items()):
        files = next((c['files'] for c in g if c['files']), [])
        for w in set(kws(k[1] + ' ' + ' '.join(p for _, _, p in files))):
            first.setdefault(w, k[0][:10])
            kwm[w][k[0][:7]] += 1
    first_seen = {w: {'first': first[w], 'total': sum(kwm[w].values()), 'by_month': dict(sorted(kwm[w].items()))}
                  for w in sorted(first, key=first.get)}

    masked = Counter()
    for (nm, e), c in ident.matched.items():
        masked[(nm, mask(e))] += c
    MATCHED[:] = [{'name': nm, 'email': e or '-', 'count': c} for (nm, e), c in ident.matched.most_common()]
    sources = {**{f'gitlab:{h}': True for h in used}, **{f'gitlab:{s["host"]}': False for s in skipped if s['host'] != 'github.com'},
               'github': bool(gh_meta), 'local_git': nrepos > 0, 'prompts': prompts is not None}
    meta = {'range': {'from': start.isoformat(), 'to': end.isoformat()}, 'tz': str(now.tzinfo),
            'hosts_used': used, 'hosts_skipped': skipped, 'github': gh_meta, 'sources': sources, 'local_repos_scanned': nrepos,
            'identities': {'known': {'names': sorted(ident.names), 'logins': sorted(ident.logins),
                                     'emails': sorted(mask(e) for e in ident.emails)},
                           'matched': [{'name': n, 'email': e, 'count': k} for (n, e), k in masked.most_common()]},
            'generated': now.isoformat(timespec='seconds'), 'auto_keywords': auto,
            'dropped_push_events': {h: dict(c) for h, c in dropped.items()},
            'network_requests': len(REQUESTS), 'fails': FAILS}
    return {'meta': meta, 'days': days, 'totals': totals, 'mrs': mrs_sec, 'commits': commits, 'lines': lines,
            'projects': projects, 'clock': clock, 'records': records, 'quarters': quarters, 'prompts': prompts,
            'struggle': struggle, 'first_seen': first_seen}


def load_prompts(args, start, end):
    path = os.path.expanduser('~/.claude/history.jsonl')
    if not os.path.exists(path):
        return None
    ps, skipped = [], 0
    for line in open(path, encoding='utf-8', errors='replace'):
        try:
            x = json.loads(line)
        except json.JSONDecodeError:
            continue
        txt, proj = x.get('display') or '', x.get('project') or ''
        if any(p.lower() in proj.lower() for p in args.exclude_path) or PERSONAL_RE.search(txt):
            skipped += 1
            continue
        d = datetime.fromtimestamp(x.get('timestamp', 0) / 1000).astimezone()
        if start <= d.date() <= end:
            ps.append({'d': d, 't': txt, 'p': '/'.join(proj.rstrip('/').split('/')[-3:])})
    bym = defaultdict(list)
    for p in ps:
        bym[mon(p['d'])].append(p)
    byp = defaultdict(list)
    for p in ps:
        byp[p['p']].append(p['d'].date())
    first, kwm = {}, defaultdict(Counter)
    for p in sorted(ps, key=lambda p: p['d']):
        for k in kws(p['t']):
            first.setdefault(k, p['d'].date().isoformat())
            kwm[k][mon(p['d'])] += 1
    sl = defaultdict(Counter)
    for p in ps:
        if p['t'].startswith('/'):
            sl[p['t'].split()[0][:40]][mon(p['d'])] += 1
    pday = Counter(p['d'].date().isoformat() for p in ps).most_common(1)
    samples = {}
    for mm, x in sorted(bym.items()):
        s = [p for p in x if STRUGGLE_RE.search(p['t']) and not p['t'].startswith('/')]
        samples[mm] = [f'{p["d"].date()} {p["p"].split("/")[-1]}: {short(p["t"])}' for p in s[::max(1, len(s) // 8)][:8]]
    return {'total': len(ps), 'skipped_personal': skipped,
            'by_month': {mm: {'prompts': len(x), 'active_days': len({p['d'].date() for p in x}), 'projects': len({p['p'] for p in x}),
                              'median_len': med([len(p['t']) for p in x]), 'struggle': sum(1 for p in x if STRUGGLE_RE.search(p['t']))}
                         for mm, x in sorted(bym.items())},
            'by_project': [{'project': k, 'prompts': len(v), 'first': min(v).isoformat(), 'last': max(v).isoformat()}
                           for k, v in sorted(byp.items(), key=lambda x: -len(x[1]))[:40]],
            'topics': {k: {'first': first[k], 'total': sum(kwm[k].values()), 'by_month': dict(sorted(kwm[k].items()))}
                       for k in sorted(first, key=first.get)},
            'struggle_phrases': dict(Counter(m.lower() for p in ps for m in STRUGGLE_RE.findall(p['t'])).most_common()),
            'busiest_day': {'date': pday[0][0], 'prompts': pday[0][1]} if pday else None,
            'slash_commands': [{'command': c, 'total': sum(v.values()), 'by_month': dict(sorted(v.items()))}
                               for c, v in sorted(sl.items(), key=lambda x: -sum(x[1].values()))[:30]],
            'struggle_samples': samples}


# ---------- digest ----------
def digest(D):
    M, T = D['meta'], D['totals']
    L = [f'# Developer year {M["range"]["from"]} .. {M["range"]["to"]} ({M["tz"]})', '',
         '- Sources used: ' + (', '.join(k for k, v in M['sources'].items() if v) or 'none'),
         '- Sources missing: ' + (', '.join([f'{s["host"]} ({s["reason"]})' for s in M['hosts_skipped']]
                                            + ([] if M['sources']['prompts'] else ['prompt history'])) or 'none'),
         f'- Local repos scanned: {M["local_repos_scanned"]}. Network requests in this run: {M["network_requests"]}.', '']

    def tab(head, rows):
        L.append('| ' + ' | '.join(head) + ' |')
        L.append('|' + '---|' * len(head))
        L.extend('| ' + ' | '.join(str(x) for x in r) + ' |' for r in rows)
        L.append('')
    b = T['busiest_day']
    L += ['## Totals', f'- Contributions {T["contributions"]} ({", ".join(f"{k} {v}" for k, v in T["by_source"].items())}). '
          f'Active days {T["active_days"]}. Longest streak {T["longest_streak"]["days"]} days (ends {T["longest_streak"]["end"]}).',
          f'- Busiest day {b["date"]}: {b["count"]} {b["by_source"]}, top repo {b["top_repo"]}.',
          f'- Commits {D["commits"]["total"]} in {D["commits"]["repos"]} repos, {D["commits"]["in_mr_lists"]} of them in MR commit lists. '
          f'Lines +{D["lines"]["added"]} -{D["lines"]["deleted"]} without assets (+{D["lines"]["added_all"]} -{D["lines"]["deleted_all"]} with).',
          f'- MRs/PRs: {D["mrs"]["totals"]}',
          f'- Dropped push events: {M["dropped_push_events"]}', '']
    mt = defaultdict(Counter)
    for k, v in D['days'].items():
        mt[k[:7]]['contrib'] += sum(v.values())
        mt[k[:7]]['active'] += 1 if sum(v.values()) else 0
    for r in D['mrs']['items']:
        mt[r['created'][:7]]['mrs'] += 1
        mt[r['created'][:7]]['merged'] += r['state'] == 'merged'
    for r in D['mrs']['reviewed']:
        mt[r['created'][:7]]['reviewed'] += 1
    pm = (D['prompts'] or {}).get('by_month', {})
    L.append('## Months')
    tab(['month', 'contrib', 'active days', 'commits', 'lines +', 'lines -', 'MRs', 'merged', 'reviewed', 'prompts', 'struggle prompts'],
        [[m, mt[m]['contrib'], mt[m]['active'], D['commits']['by_month'].get(m, 0), D['lines']['by_month'].get(m, {}).get('added', 0),
          D['lines']['by_month'].get(m, {}).get('deleted', 0), mt[m]['mrs'], mt[m]['merged'], mt[m]['reviewed'],
          pm.get(m, {}).get('prompts', '-'), pm.get(m, {}).get('struggle', '-')] for m in sorted(mt)])
    L.append('## Quarters')
    tab(['quarter', 'months', 'commits', 'lines +', 'MRs', 'reviewed', 'prompts'],
        [[q['label'], f'{q["months"][0]}..{q["months"][-1]}' if q['months'] else '-', q['commits'], q['lines_added'], q['mrs_opened'],
          q['mrs_reviewed'], q['prompts']] for q in D['quarters']])
    L.append('## Projects (top 25 by estimated days)')
    tab(['host', 'project', 'events', 'active days', 'est. days', 'first', 'last'],
        [[p['host'], p['project'], p['events'], p['active_days'], p['est_days'], p['first'], p['last']] for p in D['projects']['items'][:25]])
    rest = D['projects']['items'][25:]
    if rest:
        L.append(f'- Other projects ({len(rest)}, path events): ' + ', '.join(f'{p["project"]} {p["events"]}' for p in rest))
    L.append('- Top repos (merged over hosts): ' + ', '.join(f'{r["repo"]} {r["events"]}' for r in D['projects']['repos'][:10]))
    L.append('- Commits by project: ' + ', '.join(f'{k} {v}' for k, v in list(D['commits']['by_project'].items())[:12]))
    L.append(f'- Clock (hours 0..23): {D["clock"]["hours"]}. Weekdays Mon..Sun: {D["clock"]["weekdays"]}. Weekend active days: {D["clock"]["weekend_active_days"]}.')
    L.append('- File extensions (lines + and -): ' + ', '.join(f'{e["ext"]} {e["total"]}' for e in D['lines']['by_extension'][:12]))
    L += ['', '## MRs and PRs (created | kind | project | state | days open | notes | title)']
    L += [f'- {r["created"][:10]} | {r["kind"]} | {r["project"]} | {r["state"]} | {r["days_open"]} | {r["notes"]} | "{r["title"]}"'
          for r in D['mrs']['items']]
    L += ['', '- Slowest (merged or open): ' + '; '.join(f'{r["days_open"]} d {r["state"]} {r["project"].split("/")[-1]} "{r["title"]}"' for r in D['mrs']['slowest'])]
    L += ['- Closed without merge: ' + '; '.join(f'{r["created"][:10]} {r["project"].split("/")[-1]} "{r["title"]}" {r["days_open"]} d' for r in D['mrs']['closed_without_merge'])]
    L += [f'- Open for more than 95 days (merged, closed and still open MRs and PRs together): {D["mrs"]["open_over_95_days"]}', '', '## Records']
    L += [f'- {k}: {json.dumps(v, ensure_ascii=False)}' for k, v in D['records'].items()]
    S = D['struggle']
    L += ['', '## Struggle', '- Fix-like push titles by month (fix/all): ' + ' '.join(f'{m}:{a}/{b}' for m, (a, b) in S['fix_titles_by_month'].items())]
    L += ['- Top branch-days: ' + '; '.join(f'{x["pushes"]} {x["date"]} {x["project"].split("/")[-1]} {short(x["ref"], 50)}' for x in S['top_branch_days'])]
    L += [f'  - {s}' for s in S['fix_samples']]
    L += ['', '## First seen (commit titles and file paths): ' + ', '.join(f'{k} {v["first"]} ({v["total"]})' for k, v in D['first_seen'].items())]
    P = D['prompts']
    if P:
        L += ['', f'## Prompts: {P["total"]} (skipped as personal {P["skipped_personal"]}), busiest day {P["busiest_day"]}']
        tab(['month', 'prompts', 'active days', 'projects', 'median len', 'struggle'],
            [[m, v['prompts'], v['active_days'], v['projects'], v['median_len'], v['struggle']] for m, v in P['by_month'].items()])
        L.append('- Projects (last 3 path parts): ' + ', '.join(f'{p["project"]} {p["prompts"]}' for p in P['by_project'][:15]))
        L.append('- Topics: ' + ', '.join(f'{k} {v["total"]} (from {v["first"]})' for k, v in P['topics'].items()))
        L.append('- Struggle phrases: ' + ', '.join(f'{k} {v}' for k, v in list(P['struggle_phrases'].items())[:12]))
        L.append('- Slash commands: ' + ', '.join(f'{c["command"]} {c["total"]}' for c in P['slash_commands'][:15]))
        for m, s in P['struggle_samples'].items():
            L.append(f'### {m}')
            L += [f'- {x}' for x in s]
    L += ['', '## Identities that matched (check that they are all you)'] + [f'- {x["name"]} | {x["email"]} | {x["count"]}' for x in M['identities']['matched']]
    L += ['', '## Failures', f'- {len(M["fails"])} failed request(s). Their data is missing.'] + [f'- {x}' for x in M['fails']]
    return '\n'.join(L) + '\n'


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--out', required=True)
    ap.add_argument('--from', dest='frm')
    ap.add_argument('--to')
    ap.add_argument('--hosts', help='comma-separated GitLab hosts, default: every host in the glab config that works')
    ap.add_argument('--no-github', action='store_true')
    ap.add_argument('--no-prompts', action='store_true')
    ap.add_argument('--scan-root', default=os.path.expanduser('~'))
    ap.add_argument('--exclude-path', action='append', default=[], help='leave prompts of project paths with this text out')
    ap.add_argument('--name', help='your full name as in your commits, "First Last"')
    ap.add_argument('--exclude-identity', action='append', default=[], help='an author whose name or e-mail has this text is never you')
    args = ap.parse_args()
    global CACHE
    CACHE = os.path.join(args.out, 'cache')
    os.makedirs(CACHE, exist_ok=True)
    assert fold('ĞğÜüŞşİıÇçÖö') == 'gguussiiccoo'
    t0 = time.time()
    D = collect(args)
    with open(os.path.join(args.out, 'data.json'), 'w') as f:
        json.dump(D, f, indent=1, default=str)
    with open(os.path.join(args.out, 'digest.md'), 'w') as f:
        f.write(digest(D))
    print('Identities that matched (check that they are all you). The files show the e-mails masked:')
    for x in MATCHED:
        print(f'  {x["name"]} | {x["email"]} | {x["count"]}')
    print(f'Sources: {D["meta"]["sources"]}')
    if FAILS:
        print(f'{len(FAILS)} failures, see meta.fails')
    print(f'Wrote {args.out}/data.json and digest.md. Network requests: {len(REQUESTS)}. Time: {time.time() - t0:.0f} s')


if __name__ == '__main__':
    main()
