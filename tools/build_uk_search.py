#!/usr/bin/env python3
"""Build DriveMate's offline UK mapped-address/place index from verified OSM.

Search locations are representative map coordinates, never inferred entrances.
No OSM contributor identities are exported. ODbL attribution is retained.
"""
import gzip
import hashlib
import json
import math
from pathlib import Path
import re
import sqlite3
import subprocess
import tempfile
import unicodedata

FORMAT = 'drivemate-uk-search-v1'
ATTRIBUTION = '© OpenStreetMap contributors, ODbL 1.0, https://www.openstreetmap.org/copyright'
MAX_DB = 1_500_000_000
MAX_GZIP = 450_000_000


def normalize(text):
    text = unicodedata.normalize('NFD', text).lower()
    return re.sub('[^a-z0-9]+', ' ', ''.join(c for c in text if not unicodedata.combining(c))).strip()


def location(geometry):
    coords = geometry.get('coordinates', [])
    while coords and isinstance(coords[0], list):
        coords = coords[len(coords) // 2]
    if len(coords) < 2:
        return None
    lon, lat = coords[:2]
    if not all(isinstance(v, (int, float)) and math.isfinite(v) for v in (lat, lon)):
        return None
    return (lat, lon) if 49 <= lat <= 61 and -9 <= lon <= 3 else None


def row(feature):
    tags = feature.get('properties', {})
    point = location(feature.get('geometry') or {})
    if point is None:
        return None
    number = tags.get('addr:housenumber') or tags.get('addr:housename', '')
    street = tags.get('addr:street') or tags.get('addr:place', '')
    postcode = tags.get('addr:postcode', '')
    address = ' '.join(v for v in (number, street) if v)
    name = tags.get('name', '')
    label = address or name or postcode
    if not label or len(label) > 250:
        return None
    # Referenced geometry nodes and unnamed non-address features are omitted.
    if not address and not postcode and not any(k in tags for k in
            ('place', 'highway', 'amenity', 'shop', 'tourism', 'leisure', 'public_transport', 'railway')):
        return None
    city = tags.get('addr:city') or tags.get('addr:town') or tags.get('addr:suburb', '')
    detail = ' · '.join(v for v in (name if address and name != address else '', city, postcode, 'Mapped location') if v)
    tokens = normalize(' '.join((label, name, street, city, postcode)))
    if postcode:
        tokens += ' ' + normalize(postcode).replace(' ', '')
    return (label, detail, *point, tokens)


def build(features, database, source_sha):
    if not re.fullmatch('[0-9a-f]{64}', source_sha):
        raise ValueError('Invalid source SHA-256')
    db = sqlite3.connect(database)
    try:
        db.executescript('''PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF;
          CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
          CREATE TABLE place(id INTEGER PRIMARY KEY,label TEXT NOT NULL,detail TEXT NOT NULL,
            lat REAL NOT NULL,lon REAL NOT NULL,tokens TEXT NOT NULL);
          CREATE VIRTUAL TABLE search USING fts4(tokens,content='place',tokenize=unicode61);
        ''')
        count = 0
        for feature in features:
            item = row(feature)
            if item is not None:
                db.execute('INSERT INTO place(label,detail,lat,lon,tokens) VALUES(?,?,?,?,?)', item)
                count += 1
                if count % 50000 == 0:
                    db.commit()
                    if Path(database).stat().st_size > MAX_DB:
                        raise ValueError('National search database exceeds size budget')
        db.execute('INSERT INTO search(docid,tokens) SELECT id,tokens FROM place')
        db.execute("INSERT INTO search(search) VALUES('optimize')")
        db.executemany('INSERT INTO meta VALUES(?,?)', [('format', FORMAT), ('source_sha256', source_sha),
            ('attribution', ATTRIBUTION), ('coverage', 'United Kingdom: mapped OSM entries; not every address or postcode'), ('rows', str(count))])
        db.commit()
        if db.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
            raise ValueError('Search database integrity failure')
        return count
    finally:
        db.close()


def extract(pbf, source_sha, output):
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='dm-uk-search-') as temp:
        work = Path(temp)
        filtered = work / 'search.osm.pbf'
        subprocess.run(['osmium', 'tags-filter', str(pbf), 'nwr/addr:*', 'n/place', 'nw/highway',
            'nw/amenity', 'nw/shop', 'nw/tourism', 'nw/leisure', 'nw/public_transport', 'nw/railway',
            '-o', str(filtered)], check=True)
        database = work / 'uk-search.sqlite'
        with subprocess.Popen(['osmium', 'export', str(filtered), '-f', 'geojsonseq',
                '-i', 'sparse_file_array'], stdout=subprocess.PIPE) as process:
            def features():
                for line in process.stdout:
                    yield json.loads(line.lstrip(b'\x1e'))
            count = build(features(), database, source_sha)
            if process.wait() != 0:
                raise ValueError('OSM search export failed')
        if database.stat().st_size > MAX_DB:
            raise ValueError('National search database exceeds size budget')
        with sqlite3.connect(database) as db:
            # Geographic evidence, not a claim that OSM contains every household.
            checks = {}
            for name in ('London', 'Edinburgh', 'Cardiff', 'Belfast'):
                checks[name] = db.execute('SELECT count(*) FROM search WHERE tokens MATCH ?',
                    ('"' + normalize(name) + '"',)).fetchone()[0]
            if not all(checks.values()) or count < 100000:
                raise ValueError('National coverage smoke check failed: ' + str(checks))
        digest = hashlib.sha256()
        with database.open('rb') as source, output.open('wb') as target:
            with gzip.GzipFile(fileobj=target, mode='wb', mtime=0) as zipped:
                for block in iter(lambda: source.read(1024 * 1024), b''):
                    digest.update(block)
                    zipped.write(block)
        if output.stat().st_size > MAX_GZIP:
            output.unlink()
            raise ValueError('Compressed search asset exceeds size budget')
        report = {'format': FORMAT, 'source_sha256': source_sha, 'sha256': digest.hexdigest(),
            'bytes': database.stat().st_size, 'gzip_bytes': output.stat().st_size, 'rows': count,
            'attribution': ATTRIBUTION, 'smoke_counts': checks}
        output.with_suffix('.json').write_text(json.dumps(report, sort_keys=True) + '\n')
        print('UK_SEARCH', json.dumps(report), flush=True)
