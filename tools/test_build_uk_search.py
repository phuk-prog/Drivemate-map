import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
try:
    from .build_uk_search import build, row, normalize
except ImportError:
    from build_uk_search import build, row, normalize


def feature(name, postcode, lat, lon):
    return {'properties': {'addr:housenumber': '12', 'addr:street': name, 'addr:postcode': postcode},
            'geometry': {'type': 'Point', 'coordinates': [lon, lat]}}


class UkSearchTest(unittest.TestCase):
    def test_real_sqlite_prefix_queries_in_all_four_nations(self):
        # Synthetic public fixture values: evidence of scope/query semantics, not source completeness.
        fixtures = [('London Road', 'SW1A 1AA', 51.5, -.12), ('Edinburgh Road', 'EH1 1YZ', 55.95, -3.19),
                    ('Cardiff Road', 'CF10 1AA', 51.48, -3.18), ('Belfast Road', 'BT1 1AA', 54.6, -5.93)]
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'search.db'
            self.assertEqual(4, build((feature(*f) for f in fixtures), path, 'a' * 64))
            with sqlite3.connect(path) as db:
                for street, postcode, lat, lon in fixtures:
                    for query in (normalize(street.split()[0]), normalize(postcode).replace(' ', '')):
                        result = db.execute('SELECT p.lat,p.lon FROM search JOIN place p ON p.id=search.docid WHERE search.tokens MATCH ?', ('"' + query + '"*',)).fetchall()
                        self.assertEqual([(lat, lon)], result)
                self.assertEqual([], db.execute('SELECT docid FROM search WHERE tokens MATCH ?', ('"noexistent"*',)).fetchall())

    def test_geometry_and_labels_are_bounded(self):
        self.assertIsNone(row(feature('Outside', '', 20, 2)))
        self.assertIsNone(row({'properties': {'name': 'Unnamed building'}, 'geometry': {'coordinates': [0, 51]}}))
        item = row(feature('Stryd Églwys', 'LL1 1AA', 53, -4))
        self.assertIn('stryd eglwys', item[-1])
        self.assertNotIn('entrance', item[1])

    def test_bad_source_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(ValueError):
                build([], Path(temp) / 'x', '../unverified')
