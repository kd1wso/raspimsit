#!/usr/bin/env python3
"""Import requested IMSIT groups and rebuild the local teacher/room catalogs."""
import argparse
import copy
import datetime as dt
import http.cookiejar
import json
import re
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
        match = re.fullmatch(r'(\d{2}:\d{2})\s*[-–—]\s*(\d{2}:\d{2})', time)
        if not self.date or not match:
            raise ValueError(f'Invalid lesson date/time: {self.date}, {time}')
        lesson = {'date': self.date, 'week': int(attrs['data-week']),
                  'start': match[1], 'end': match[2], 'time': time}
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


def fetch_schedule(opener, url):
    for attempt in range(5):
        with opener.open(url, timeout=40) as response:
            html = response.read().decode('utf-8')
        if 'class="lesson-card calendar-event"' in html:
            return html
        redirect = re.search(r"window.location.href\s*=\s*'([^']+)'", html)
        if redirect:
            target = urllib.parse.urljoin(SOURCE, redirect[1])
            if urllib.parse.urlparse(target).hostname != 'rasp.imsit.ru':
                raise ValueError('Unexpected redirect')
            with opener.open(target, timeout=40) as response:
                response.read()
            # Request the original group URL again: the check may drop query fields.
    raise ValueError(f'No schedule received: {url}')


def stats(lessons):
    dates = sorted({lesson['date'] for lesson in lessons})
    return {'lessons': len(lessons), 'days': len(dates),
            'subjects': len({lesson['subject'] for lesson in lessons}),
            'firstLesson': dates[0], 'lastLesson': dates[-1]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('groups', nargs='+')
    args = parser.parse_args()
    index = json.loads((ROOT / 'data/index.json').read_text())
    payloads = {str(path.relative_to(ROOT)): json.loads(path.read_text())
                for path in (ROOT / 'data/groups').glob('*.json')}
    original_default = (ROOT / 'data/groups/25-spo-oibas-02.json').read_bytes()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    opener.addheaders = [('User-Agent', 'Mozilla/5.0')]
    now = dt.datetime.now(dt.timezone.utc).isoformat(timespec='milliseconds').replace('+00:00','Z')
    for name in args.groups:
        if name == '25-СПО-ОИБАС-02':
            raise ValueError('Group 02 has manual corrections; import other groups separately.')
        url = SOURCE + '?' + urllib.parse.urlencode({'page':'schedule','mode':'student','study_form':'очная','group':name,'show':1})
        html = fetch_schedule(opener, url)
        parsed = ScheduleParser()
        parsed.feed(html)
        lessons = parsed.lessons
        advertised = re.search(r'(\d+)\s+занятий\s*</', html)
        assert advertised and int(advertised[1]) == len(lessons), 'Incomplete schedule'
        assert lessons and all(lesson['groups'] == name for lesson in lessons), 'Wrong group'
        assert len({encode(lesson) for lesson in lessons}) == len(lessons), 'Duplicate lesson cards'
        bounds = re.search(r'Календарь занятий\s*·\s*(\d{2}\.\d{2}\.\d{4})\s*—\s*(\d{2}\.\d{2}\.\d{4})', html)
        assert bounds, 'Missing calendar range'
        start, end = [dt.datetime.strptime(value, '%d.%m.%Y').date() for value in bounds.groups()]
        week_one = start - dt.timedelta(days=start.weekday())
        assert all(start.isoformat() <= lesson['date'] <= end.isoformat() for lesson in lessons)
        slug = slugify(name)
        payloads[f'data/groups/{slug}.json'] = {
            'version':1, 'entity':{'type':'group','name':name,'slug':slug,'studyForm':'очная'},
            'source':SOURCE, 'sourceUrl':url, 'scrapedAt':now,
            'range':{'start':start.isoformat(),'end':end.isoformat(),'weekOneStart':week_one.isoformat()},
            'stats':stats(lessons), 'lessons':lessons}
        print(f'{name}: {len(lessons)} lessons, {len({l["teacher"] for l in lessons if l["teacher"]})} teachers', flush=True)

    groups = sorted(payloads.values(), key=lambda data: data['entity']['name'])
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
        for name in names:
            slug = old.get(name) or slugify(name)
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
