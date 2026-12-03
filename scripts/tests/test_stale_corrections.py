# -*- coding: utf-8 -*-
"""失效的區間修正項（上游移除目標）只略過並警示；澎湖時制黃燈欄名兩版與版控備援。"""
import contextlib
import importlib.util
import io
import json
import os
import tempfile
import unittest
from unittest import mock

import fetch
import publish
from common import paths
from signals import build_timing, sources


def load_builder():
    p = os.path.join(paths.VENDOR, '資料', '測速', '建置.py')
    spec = importlib.util.spec_from_file_location('vendor_speed_build', p)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class StaleCorrectionTest(unittest.TestCase):
    def apply(self, items):
        m = load_builder()
        with tempfile.TemporaryDirectory() as d:
            m.CORRECTIONS = os.path.join(d, 'c.json')
            with open(m.CORRECTIONS, 'w', encoding='utf-8') as f:
                json.dump(dict(items=items), f)
            out = [dict(id='a', lat=1.0, lon=2.0, city='x', limit_kmh=50, sources=['s'], status='active')]
            stats = {}
            with contextlib.redirect_stdout(io.StringIO()):
                out, pending, _ = m.apply_corrections(out, {'a'}, stats)
        return out, pending, stats

    def test_missing_target_skipped_valid_ones_still_applied(self):
        out, pending, st = self.apply([
            dict(action='update', id='gone', set=dict(conf='unverified')),
            dict(action='retire', id='gone2'),
            dict(action='merge', id='a', into='gone3'),
            {'action': 'add', 'id': 'new', 'from': 'gone4', 'set': {}},
            {'action': 'pending', 'id': 'p', 'from': 'gone5', 'set': {}},
            dict(action='update', id='a', set=dict(limit_kmh=60)),
        ])
        self.assertEqual([(o['id'], o['limit_kmh'], o['status']) for o in out], [('a', 60, 'active')])
        self.assertEqual(pending, [])
        self.assertEqual([s['missing'] for s in st['corrections_skipped']],
                         [['gone'], ['gone2'], ['gone3'], ['gone4'], ['gone5']])
        self.assertEqual([c['id'] for c in st['corrections']], ['a'])

    def test_too_many_missing_still_fails(self):
        with self.assertRaises(KeyError):
            self.apply([dict(action='retire', id='g%d' % i) for i in range(6)])

    def test_many_items_on_one_lost_id_pass(self):
        _, _, st = self.apply([{'action': 'add', 'id': 'n%d' % i, 'from': 'gone', 'set': {}} for i in range(8)])
        self.assertEqual(len(st['corrections_skipped']), 8)

    def test_typo_in_field_still_fails(self):
        with self.assertRaises(KeyError):
            self.apply([dict(action='update', id='a', set=dict(nope=1))])

    def test_publish_warns(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, 's.json')
            with open(p, 'w', encoding='utf-8') as f:
                json.dump(dict(corrections_skipped=[dict(action='update', id='gone', missing=['gone'])]), f)
            report, buf = dict(warnings=[]), io.StringIO()
            with contextlib.redirect_stdout(buf):
                publish.warn_stale_corrections(p, report)
        self.assertEqual(len(report['warnings']), 1)
        self.assertIn('::warning title=', buf.getvalue())


class PenghuTimingTest(unittest.TestCase):
    def test_both_yellow_column_names(self):
        for col in ('時制_黃燈_數量_', '時制（黃燈）（數量）'):
            text = '編號,位置路口名稱,緯度,經度 ,週期,綠燈時制,%s\n1,甲路口,23.5,119.6,100,50.2,5\n' % col
            with tempfile.TemporaryDirectory() as d:
                p = os.path.join(d, 'p.csv')
                with open(p, 'w', encoding='utf-8') as f:
                    f.write(text)
                doc, _ = build_timing.build_penghu(p, '')
            self.assertEqual(doc['junctions'][0]['p'][0]['r'], [45, 75], col)

    def test_download_failure_falls_back_to_versioned_copy(self):
        # 兩個使用澎湖複本的群組：下載失敗且無舊檔 → 複本真的寫進 raw、步驟成功並警告
        for group, table in (('timing', sources.TIMING_SOURCES), ('signals', sources.GOV_SIGNAL_SOURCES)):
            s = next(s for s in table if s['key'] == 'penghu')
            with tempfile.TemporaryDirectory() as d:
                def failed(dataset_id, dest, **kw):
                    return dict(dataset=dataset_id, file=os.path.basename(dest), status='failed', reason='逾時')
                buf = io.StringIO()
                with mock.patch.object(fetch, 'targets', lambda g: [dict(s, dir=d)]),                         mock.patch.object(fetch.datagov, 'fetch_dataset', failed),                         mock.patch.dict(os.environ, {'GITHUB_STEP_SUMMARY': ''}),                         contextlib.redirect_stdout(buf):
                    code = fetch.main([group, '--report', os.path.join(d, 'r.json')])
                self.assertEqual(code, 0, group)
                self.assertIn('改用版控複本', buf.getvalue())
                with open(os.path.join(d, s['file']), 'rb') as a,                         open(os.path.join(paths.ROOT, s['static_path'], s['file']), 'rb') as b:
                    self.assertEqual(a.read(), b.read())


if __name__ == '__main__':
    unittest.main()
