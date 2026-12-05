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

    def test_compaction_retains_distinct_addresses(self):
        street = {'properties': {'name': 'Example Road', 'highway': 'residential'},
                  'geometry': {'type': 'Point', 'coordinates': [-2.1, 53.4]}}
        postcode = {'properties': {'addr:postcode': 'ZZ1 1ZZ'},
                    'geometry': {'type': 'Point', 'coordinates': [-2.1, 53.4]}}
        first = feature('Example Road', 'ZZ1 1ZZ', 53.4, -2.1)
        second = feature('Example Road', 'ZZ1 1ZZ', 53.4002, -2.1)
        second['properties']['addr:housenumber'] = '14'
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'search.db'
            self.assertEqual(4, build([street, street, postcode, postcode, first, second], path, 'a' * 64))
            with sqlite3.connect(path) as db:
                self.assertEqual(2, db.execute("SELECT count(*) FROM place WHERE label IN ('12 Example Road','14 Example Road')").fetchone()[0])
                self.assertEqual(4, len(db.execute("SELECT docid FROM search WHERE tokens MATCH ?", ('example* OR zz11zz*',)).fetchall()))
                self.assertNotIn('tokens', [r[1] for r in db.execute('PRAGMA table_info(place)')])

    def test_addr_place_is_not_coalesced_as_a_postcode(self):
        rows = [{'properties': {'addr:place': 'Common Village', 'addr:postcode': code},
                 'geometry': {'coordinates': [lon, 53.4]}} for code, lon in [('ZZ1 1AA', -2.1), ('ZZ2 1AA', -3.1)]]
        with tempfile.TemporaryDirectory() as temp:
            self.assertEqual(2, build(rows, Path(temp) / 'search.db', 'a' * 64))

    def test_bad_source_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(ValueError):
                build([], Path(temp) / 'x', '../unverified')
