#!/usr/bin/env python3
"""Import requested IMSIT groups and rebuild the local teacher/room catalogs."""
import argparse
import copy
import datetime as dt
import http.cookiejar
import json
import re
import time
import hashlib
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = 'https://rasp.imsit.ru/'


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def slugify(value):
    chars = dict(zip('абвгдеёжзийклмнопрстуфхцчшщъыьэюя',
                     ['a','b','v','g','d','e','e','zh','z','i','y','k','l','m','n','o','p','r','s','t','u','f','h','ts','ch','sh','sch','','y','','e','yu','ya']))
    return re.sub(r'[^a-z0-9]+', '-', ''.join(chars.get(c, c) for c in value.lower())).strip('-')


class ScheduleParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.date = None
        self.lessons = []
        self.stack = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = attrs.get('class', '').split()
        in_desktop = any('date-lessons' in item[1] for item in self.stack)
        if tag not in {'area','base','br','col','embed','hr','img','input','link','meta','param','source','track','wbr'}:
            self.stack.append((tag, classes))
        if 'calendar-date-cell' in classes:
            self.date = attrs['data-date']
        # Desktop cards contain every lesson once; mobile cards repeat them.
        if not in_desktop or 'calendar-event' not in classes or 'lesson-card' not in classes:
            return
        time = attrs['data-time']
        match = re.fullmatch(r'(\d{2})[:.](\d{2})(?:\s*[-–—]\s*(\d{2})[:.](\d{2}))?', time)
        if not self.date or not match:
            raise ValueError(f'Invalid lesson date/time: {self.date}, {time}')
        start = f'{match[1]}:{match[2]}'
        end = f'{match[3]}:{match[4]}' if match[3] else ''
        lesson = {'date': self.date, 'week': int(attrs['data-week']),
                  'start': start, 'end': end, 'time': f'{start}-{end}' if end else start}
        for field, source in [('subject','subject'), ('type','type'), ('room','room'),
                              ('roomUrl','room-url'), ('teacher','teacher'),
                              ('groups','group'), ('status','status'), ('comment','comment')]:
            lesson[field] = attrs.get('data-' + source, '').strip()
        self.lessons.append(lesson)

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break


def fetch_page(opener, url):
    for attempt in range(5):
        try:
            with opener.open(url, timeout=60) as response:
                html = response.read().decode('utf-8')
            redirect = re.search(r"window.location.href\s*=\s*'([^']+)'", html)
            if not redirect:
                return html
            target = urllib.parse.urljoin(SOURCE, redirect[1])
            if urllib.parse.urlparse(target).hostname != 'rasp.imsit.ru':
                raise ValueError('Unexpected redirect')
            with opener.open(target, timeout=60) as response:
                response.read()
        except (OSError, TimeoutError):
            if attempt == 4:
                raise
        time.sleep(attempt + 1)
    raise ValueError(f'No page received: {url}')


class GroupListParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.in_groups = False
        self.found = False
        self.names = set()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'datalist' and attrs.get('id') == 'group-list':
            self.in_groups = self.found = True
        if tag == 'option' and self.in_groups and attrs.get('value'):
            self.names.add(attrs['value'].strip())

    def handle_endtag(self, tag):
        if tag == 'datalist':
            self.in_groups = False


def discover_groups(opener, prefix):
    groups = []
    catalogs = []
    for form in ['очная', 'очно-заочная', 'заочная']:
        url = SOURCE + '?' + urllib.parse.urlencode({'page':'search', 'mode':'student', 'study_form':form})
        html = fetch_page(opener, url)
        parsed = GroupListParser()
        parsed.feed(html)
        if not parsed.found:
            raise ValueError(f'Missing group catalog for {form}')
        names = sorted(name for name in parsed.names if name.startswith(prefix))
        groups.extend({'name':name, 'studyForm':form} for name in names)
        catalogs.append({'studyForm':form, 'sourceUrl':url, 'groups':names})
        print(f'Catalog {form}: {len(names)} groups starting with {prefix}', flush=True)
    if len({g['name'] for g in groups}) != len(groups):
        raise ValueError('Duplicate group name across study forms')
    return groups, catalogs


def fetch_schedule(opener, url):
    html = fetch_page(opener, url)
    if 'class="lesson-card calendar-event"' not in html and not re.search(r'0\s+занятий\s*</', html):
        raise ValueError(f'No schedule received: {url}')
    return html


def stats(lessons):
    dates = sorted({lesson['date'] for lesson in lessons})
    return {'lessons': len(lessons), 'days': len(dates),
            'subjects': len({lesson['subject'] for lesson in lessons}),
            'firstLesson': dates[0] if dates else None, 'lastLesson': dates[-1] if dates else None}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('groups', nargs='*')
    parser.add_argument('--prefix', help='Import all matching groups in all study forms')
    parser.add_argument('--cache-dir', type=Path, help='Cache successfully validated group payloads for this import')
    args = parser.parse_args()
    index = json.loads((ROOT / 'data/index.json').read_text())
    payloads = {str(path.relative_to(ROOT)): json.loads(path.read_text())
                for path in (ROOT / 'data/groups').glob('*.json')}
    original_default = (ROOT / 'data/groups/25-spo-oibas-02.json').read_bytes()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    opener.addheaders = [('User-Agent', 'Mozilla/5.0')]
    now = dt.datetime.now(dt.timezone.utc).isoformat(timespec='milliseconds').replace('+00:00','Z')
    if args.prefix:
        requested, catalogs = discover_groups(opener, args.prefix)
        index['groupCatalog'] = {'prefix':args.prefix, 'checkedAt':now, 'sources':catalogs}
    else:
        requested = [{'name':name, 'studyForm':'очная'} for name in args.groups]
    if not requested:
        raise ValueError('No groups requested or discovered')
    if args.cache_dir:
        args.cache_dir.mkdir(parents=True, exist_ok=True)
    for item in requested:
        name, form = item['name'], item['studyForm']
        if name == '25-СПО-ОИБАС-02':
            print(f'{name}: preserved manual corrections', flush=True)
            continue
        url = SOURCE + '?' + urllib.parse.urlencode({'page':'schedule','mode':'student','study_form':form,'group':name,'show':1})
        slug = slugify(name)
        cache = args.cache_dir / (slug + '.json') if args.cache_dir else None
        if cache and cache.is_file():
            cached = json.loads(cache.read_text())
            if cached['entity']['name'] != name or cached['entity']['studyForm'] != form:
                raise ValueError('Wrong cached group')
            payloads[f'data/groups/{slug}.json'] = cached
            print(f'{name}: {len(cached["lessons"])} lessons (cached)', flush=True)
            continue
        html = fetch_schedule(opener, url)
        parsed = ScheduleParser()
        parsed.feed(html)
        lessons = parsed.lessons
        advertised = re.search(r'(\d+)\s+занятий\s*</', html)
        assert advertised and int(advertised[1]) == len(lessons), 'Incomplete schedule'
        assert all(lesson['groups'] == name for lesson in lessons), 'Wrong group'
        assert len({encode(lesson) for lesson in lessons}) == len(lessons), 'Duplicate lesson cards'
        bounds = re.search(r'Календарь занятий\s*·\s*(\d{2}\.\d{2}\.\d{4})\s*—\s*(\d{2}\.\d{2}\.\d{4})', html)
        assert bounds, 'Missing calendar range'
        start, end = [dt.datetime.strptime(value, '%d.%m.%Y').date() for value in bounds.groups()]
        week_one = start - dt.timedelta(days=start.weekday())
        assert all(start.isoformat() <= lesson['date'] <= end.isoformat() for lesson in lessons)
        slug = slugify(name)
        payloads[f'data/groups/{slug}.json'] = {
            'version':1, 'entity':{'type':'group','name':name,'slug':slug,'studyForm':form},
            'source':SOURCE, 'sourceUrl':url, 'scrapedAt':now,
            'range':{'start':start.isoformat(),'end':end.isoformat(),'weekOneStart':week_one.isoformat()},
            'stats':stats(lessons), 'lessons':lessons}
        if cache:
            cache.write_text(encode(payloads[f'data/groups/{slug}.json']))
        print(f'{name}: {len(lessons)} lessons, {len({l["teacher"] for l in lessons if l["teacher"]})} teachers', flush=True)

    groups = sorted(payloads.values(), key=lambda data: data['entity']['name'])
    if args.prefix:
        expected = {(g['name'],g['studyForm']) for g in requested}
        actual = {(g['entity']['name'],g['entity']['studyForm']) for g in groups}
        if expected != actual:
            raise ValueError(f'Imported groups differ from current catalog: {expected ^ actual}')
    all_lessons = [lesson for group in groups for lesson in group['lessons']]
    entities = {'groups':[], 'teachers':[], 'rooms':[]}
    for group in groups:
        entity = group['entity']
        entities['groups'].append({'name':entity['name'],'slug':entity['slug'],
            'file':f'groups/{entity["slug"]}.json','scraped':True,
            'lessonCount':len(group['lessons']),'days':group['stats']['days'],
            'updatedAt':group['scrapedAt'],'studyForm':entity['studyForm']})
    for mode, field, entity_type in [('teachers','teacher','teacher'),('rooms','room','room')]:
        old = {entry['name']:entry['slug'] for entry in index['entities'][mode]}
        names = sorted({lesson[field] for lesson in all_lessons} - {'', '—', '-'})
        used_slugs = set()
        for name in names:
            slug = old.get(name) or slugify(name)
            if not slug or slug in used_slugs:
                slug = (slug or entity_type) + '-' + hashlib.sha256(name.encode()).hexdigest()[:8]
            if slug in used_slugs:
                raise ValueError('Slug collision')
            used_slugs.add(slug)
            lessons = [copy.deepcopy(lesson) for lesson in all_lessons if lesson[field] == name]
            file = f'{mode}/{slug}.json'
            payloads['data/' + file] = {'version':1,'entity':{'type':entity_type,'name':name,'slug':slug,'studyForm':''},
                'source':SOURCE,'sourceUrl':SOURCE+'?'+urllib.parse.urlencode({'page':'schedule','mode':entity_type,field:name,'show':1}),
                'scrapedAt':now,'range':copy.deepcopy(index['semester']),'stats':stats(lessons),'lessons':lessons}
            entities[mode].append({'name':name,'slug':slug,'file':file,'scraped':True,
                'lessonCount':len(lessons),'days':stats(lessons)['days'],'updatedAt':now})
    index.update(generatedAt=now, entities=entities,
                 studyForms=sorted({g['entity']['studyForm'] for g in groups}),
                 counts={mode:{'total':len(entries),'scraped':len(entries)} for mode,entries in entities.items()})
    payloads['data/index.json'] = index
    offline = ROOT / 'rasp-imsit-offline.html'
    lines = offline.read_text().splitlines(keepends=True)
    positions = [i for i,line in enumerate(lines) if line.startswith('const __RASP_DATA__ = ')]
    assert len(positions) == 1
    lines[positions[0]] = 'const __RASP_DATA__ = ' + encode(dict(sorted(payloads.items()))) + ';\n'
    for path, data in payloads.items():
        if path == 'data/groups/25-spo-oibas-02.json':
            continue
        (ROOT / path).write_text(encode(data))
    offline.write_text(''.join(lines))
    assert (ROOT / 'data/groups/25-spo-oibas-02.json').read_bytes() == original_default
    print('Catalog:', {mode:len(entries) for mode,entries in entities.items()}, flush=True)


if __name__ == '__main__':
    main()
