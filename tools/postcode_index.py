#!/usr/bin/env python3
"""Checksum-verified Code-Point Open index. GB postcode points, not UK property addresses."""
import argparse
import csv
import gzip
import hashlib
import io
import json
import math
from pathlib import Path
import re
import sqlite3
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
import zipfile

SOURCE = 'https://api.os.uk/downloads/v1/products/CodePointOpen/downloads'
DOWNLOAD = SOURCE + '?area=GB&format=CSV&redirect'
ATTRIBUTION = 'Contains OS data © Crown copyright and database right; Code-Point Open, Open Government Licence v3.0'
PATTERN = re.compile(r'(?:GIR0AA|[A-Z]{1,2}[0-9][A-Z0-9]?[0-9][A-Z]{2})')
MAX_DOWNLOAD = 100_000_000
MAX_EXPANDED = 500_000_000


def normalize(value):
    return ''.join(value.upper().split())


def sha(path, algorithm='sha256'):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, algorithm).hexdigest()


def recipe():
    root = Path(__file__).resolve().parents[1]
    h = hashlib.sha256()
    for rel in ('tools/postcode_index.py', 'tools/search-data-requirements.txt'):
        h.update(rel.encode() + b'\0' + (root/rel).read_bytes())
    return h.hexdigest()


def choose_download(items):
    matches = [x for x in items if x.get('area') == 'GB' and x.get('format') == 'CSV']
    if len(matches) != 1:
        raise ValueError('Expected one official GB CSV download')
    value = matches[0]
    if (value.get('url') != DOWNLOAD or not re.fullmatch('[0-9a-f]{32}', value.get('md5', ''))
            or type(value.get('size')) is not int or not 0 < value['size'] <= MAX_DOWNLOAD):
        raise ValueError('Invalid Code-Point download identity')
    return value


def metadata():
    with urlopen(Request(SOURCE, headers={'User-Agent': 'DriveMate-map-data/1.0'}), timeout=30) as response:
        raw = response.read(1_000_001)
    if len(raw) > 1_000_000:
        raise ValueError('Oversized source metadata')
    return choose_download(json.loads(raw))


def download(info, target):
    stage = target.with_suffix('.downloading')
    try:
        with urlopen(Request(info['url'], headers={'User-Agent': 'DriveMate-map-data/1.0'}), timeout=90) as response, stage.open('wb') as out:
            if urlsplit(response.url).scheme != 'https':
                raise ValueError('Unencrypted postcode redirect')
            size = 0
            while block := response.read(1024*1024):
                size += len(block)
                if size > info['size'] or size > MAX_DOWNLOAD:
                    raise ValueError('Postcode download exceeds advertised size')
                out.write(block)
        if stage.stat().st_size != info['size'] or sha(stage, 'md5') != info['md5']:
            raise ValueError('Postcode source checksum/size mismatch')
        stage.replace(target)
    finally:
        stage.unlink(missing_ok=True)


def build(archive, database, info, *, project=None, min_rows=1_500_000):
    if archive.stat().st_size != info['size'] or sha(archive, 'md5') != info['md5']:
        raise ValueError('Postcode source checksum/size mismatch')
    if database.exists():
        raise ValueError('Fresh postcode output required')
    if project is None:
        from pyproj import Transformer
        project = Transformer.from_crs('EPSG:27700', 'EPSG:4326', always_xy=True).transform
    stage = database.with_suffix('.staged.sqlite')
    stage.unlink(missing_ok=True)
    db = sqlite3.connect(stage)
    try:
        db.executescript('''PRAGMA journal_mode=DELETE; PRAGMA synchronous=OFF;
            CREATE TABLE postcode(code TEXT PRIMARY KEY,display TEXT NOT NULL,
            easting INTEGER,northing INTEGER,lat REAL,lon REAL,quality INTEGER NOT NULL);
            CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);''')
        count, located, pending = 0, 0, []
        with zipfile.ZipFile(archive) as z:
            notices=[x for x in z.infolist() if x.filename.lower()=='doc/licence.txt']
            if len(notices)!=1 or notices[0].file_size>20_000:
                raise ValueError('Official postcode licence notice missing or oversized')
            licence_text=z.read(notices[0]).decode('cp1252')
            attribution='\n'.join(line.strip() for line in licence_text.splitlines() if line.strip().startswith('Contains '))
            if not all(name in attribution for name in ('Ordnance Survey','Royal Mail','National Statistics')):
                raise ValueError('Required postcode attribution notices missing')
            members = [x for x in z.infolist() if x.filename.lower().endswith('.csv') and '/csv/' in ('/'+x.filename.lower())]
            if not members or sum(x.file_size for x in members) > MAX_EXPANDED:
                raise ValueError('Invalid postcode archive budget/layout')
            for member in sorted(members, key=lambda x: x.filename):
                with z.open(member) as raw, io.TextIOWrapper(raw, encoding='utf-8-sig', newline='') as stream:
                    for row in csv.reader(stream):
                        if not row:
                            continue
                        code = normalize(row[0])
                        if not PATTERN.fullmatch(code) or code.startswith('BT') or len(row) < 5:
                            raise ValueError('Unexpected postcode or non-GB record')
                        quality, east, north = map(int, row[1:4])
                        if row[4] not in ('E92000001', 'S92000003', 'W92000004'):
                            raise ValueError('Unexpected postcode country identity')
                        lat = lon = None
                        if quality != 90 and east > 0 and north > 0:
                            lon, lat = project(east, north)
                            if not all(map(math.isfinite, (lat, lon))) or not 49 <= lat <= 61.5 or not -9 <= lon <= 3:
                                raise ValueError('Invalid postcode coordinates')
                            located += 1
                        pending.append((code, code[:-3]+' '+code[-3:], east, north, lat, lon, quality))
                        count += 1
                        if count > 2_500_000:
                            raise ValueError('Unexpected postcode count')
                        if len(pending) >= 10_000:
                            db.executemany('INSERT INTO postcode VALUES (?,?,?,?,?,?,?)', pending); pending.clear()
            db.executemany('INSERT INTO postcode VALUES (?,?,?,?,?,?,?)', pending)
        if count < min_rows:
            raise ValueError('Postcode coverage below minimum')
        doc = dict(schema=1, dataset='Code-Point Open', coverage='Great Britain',
                   northernIreland='Not included: separate licensed source required for authoritative BT coverage',
                   completeUkAddresses=False, locationMeaning='Representative postcode point; not a property or guaranteed entrance',
                   coordinateReference='Original EPSG:27700 grid coordinates retained; EPSG:4326 derived with pinned pyproj/PROJ',
                   sourceUrl=SOURCE, sourceMd5=info['md5'], sourceSha256=sha(archive),
                   builderSha256=recipe(), rows=count, locatedRows=located, attribution=attribution,
                   originalLicenceNotice=licence_text,
                   licence='OGL-3.0', licenceUrl='https://www.ordnancesurvey.co.uk/products/code-point-open')
        db.executemany('INSERT INTO meta VALUES (?,?)', [(k, json.dumps(v)) for k,v in doc.items()])
        db.commit()
        if db.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
            raise ValueError('Postcode SQLite integrity failure')
        db.close(); stage.replace(database)
        doc.update(databaseBytes=database.stat().st_size, databaseSha256=sha(database))
        return doc
    except Exception:
        db.close(); stage.unlink(missing_ok=True); raise


def lookup(database, query, limit=20):
    key = normalize(query)
    if not re.fullmatch('[A-Z0-9]{2,7}', key) or not 1 <= limit <= 50:
        raise ValueError('Invalid bounded postcode lookup')
    with sqlite3.connect(database.resolve().as_uri()+'?mode=ro', uri=True) as db:
        db.row_factory = sqlite3.Row
        rows = db.execute('SELECT * FROM postcode WHERE code>=? AND code<? ORDER BY code LIMIT ?',
                          (key, key+'\uffff', limit+1)).fetchall()
    return dict(postcodes=[dict(r) for r in rows[:limit]], truncated=len(rows)>limit,
                coverage='Great Britain', locationMeaning='Postcode representative point, not a house or entrance')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('mode', choices=('plan','build','lookup'))
    p.add_argument('--out', type=Path, default=Path('postcode-out'))
    p.add_argument('--metadata', type=Path)
    p.add_argument('--previous', type=Path)
    p.add_argument('--archive', type=Path)
    p.add_argument('--query')
    a = p.parse_args(); a.out.mkdir(parents=True,exist_ok=True)
    if a.mode == 'lookup':
        print(json.dumps(lookup(a.out/'postcodes.sqlite',a.query))); return
    if a.mode == 'plan':
        info = metadata(); (a.out/'download.json').write_text(json.dumps(info)+'\n')
        from map_data_release import published
        tag='postcodes-gb-'+info['md5'][:12]+'-'+recipe()[:12]
        changed = not published(tag,info['md5'],recipe())
        import os
        if os.environ.get('GITHUB_OUTPUT'):
            with open(os.environ['GITHUB_OUTPUT'],'a') as f:
                f.write('build='+str(changed).lower()+'\ntag='+tag+'\n')
        print('Postcode rebuild required:',changed); return
    info = choose_download([json.loads((a.metadata or a.out/'download.json').read_text())])
    archive = a.archive or a.out/'codepoint.zip'
    if not archive.exists(): download(info,archive)
    doc=build(archive,a.out/'postcodes.sqlite',info)
    with (a.out/'postcodes.sqlite').open('rb') as src, (a.out/'postcodes.sqlite.gz').open('wb') as dst:
        with gzip.GzipFile(fileobj=dst,mode='wb',mtime=0) as gz:
            while chunk:=src.read(1024*1024):gz.write(chunk)
    doc.update(archiveBytes=(a.out/'postcodes.sqlite.gz').stat().st_size,archiveSha256=sha(a.out/'postcodes.sqlite.gz'))
    (a.out/'manifest.json').write_text(json.dumps(doc,indent=2)+'\n')
    print('Indexed',doc['rows'],'GB postcodes')


if __name__ == '__main__':
    main()
