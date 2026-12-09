import importlib.util
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location('import_groups', Path(__file__).resolve().parents[1] / 'scripts/import-groups.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class ImportTests(unittest.TestCase):
    def test_desktop_dates_and_fields_survive_mobile_duplicates(self):
        card = '''<div class="lesson-card calendar-event" data-time="13:10-14:40"
          data-subject="История &amp; культура" data-type="л" data-room="1-301"
          data-room-url="" data-teacher="Ильенко Е.А." data-group="25-СПО-ОИБАС-01"
          data-week="1" data-status="" data-comment="Изменено"><br></div>'''
        html = f'''<div class="calendar-date-cell" data-date="2026-09-01">
          <div class="date-lessons">{card}</div></div>
          <div class="mobile-detail-lessons">{card}</div>
          <div class="calendar-date-cell" data-date="2026-09-02">
          <div class="date-lessons">{card}</div></div>'''
        parser = module.ScheduleParser()
        parser.feed(html)
        self.assertEqual([lesson['date'] for lesson in parser.lessons], ['2026-09-01', '2026-09-02'])
        self.assertEqual(parser.lessons[0], {
            'date':'2026-09-01', 'week':1, 'start':'13:10', 'end':'14:40', 'time':'13:10-14:40',
            'subject':'История & культура', 'type':'л', 'room':'1-301', 'roomUrl':'',
            'teacher':'Ильенко Е.А.', 'groups':'25-СПО-ОИБАС-01', 'status':'', 'comment':'Изменено'})

    def test_malformed_time_is_rejected(self):
        parser = module.ScheduleParser()
        with self.assertRaises(ValueError):
            parser.feed('<div class="calendar-date-cell" data-date="2026-09-01"><div class="date-lessons"><div class="lesson-card calendar-event" data-time="unknown">')


if __name__ == '__main__':
    unittest.main()
