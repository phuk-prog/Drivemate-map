#!/usr/bin/env python3
"""Refresh separate, expiring public traffic observations. Never infer road legality."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import hashlib
from html import unescape
import json
import math
from pathlib import Path
import re
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
import xml.etree.ElementTree as ET

MAX_BYTES = 8_000_000
MAX_EVENTS = 20_000
TTL = timedelta(minutes=30)
MAX_PROVIDER_AGE = timedelta(hours=6)
HOSTS = {'traffic.wales', 'rss.trafficwatchni.com', 'm.highwaysengland.co.uk'}


def stamp(at):
    return at.astimezone(timezone.utc).isoformat()


def parse_time(value):
    try:
        dt = parsedate_to_datetime(value)
    except (ValueError, TypeError, IndexError):
        dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if dt.tzinfo is None:
        raise ValueError('Traffic timestamp has no timezone')
    return dt.astimezone(timezone.utc)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def text(value):
    return unescape(re.sub('<[^>]*>', ' ', value or '')).strip()[:8000]


def parse_feed(data, source, now):
    if len(data) > MAX_BYTES or b'<!DOCTYPE' in data.upper() or b'<!ENTITY' in data.upper():
        raise ValueError('Unsupported or oversized traffic XML')
    root = ET.fromstring(data)
    channel = root.find('channel') if root.tag == 'rss' else None
    if channel is None:
        raise ValueError('Not an RSS channel')
    updated = channel.findtext('lastBuildDate') or channel.findtext('pubDate')
    if not updated and not source.get('allowUndatedSnapshot'):
        raise ValueError('Provider freshness timestamp missing')
    at = parse_time(updated) if updated else None
    if at is not None and (at > now + timedelta(minutes=5) or now - at > MAX_PROVIDER_AGE):
        raise ValueError('Provider traffic snapshot is stale or future-dated')
    items = channel.findall('item')
    if len(items) > MAX_EVENTS:
        raise ValueError('Traffic event count exceeds bound')
    events = {}
    for item in items:
        title = text(item.findtext('title'))
        if not title:
            raise ValueError('Traffic item lacks title')
        link = item.findtext('link') or ''
        if urlsplit(link).scheme not in ('http', 'https'):
            link = ''
        identity = item.findtext('guid') or link or title
        event = dict(id=digest([source['id'], identity]), title=title,
                     description=text(item.findtext('description')), url=link,
                     providerPublished=item.findtext('pubDate'), position=None,
                     routingAction='none', semantics='Provider report; no inferred closure, speed or lane instruction')
        point = item.findtext('{http://www.georss.org/georss}point')
        if not point:
            lat=item.findtext('{http://www.w3.org/2003/01/geo/wgs84_pos#}lat')
            lon=item.findtext('{http://www.w3.org/2003/01/geo/wgs84_pos#}long')
            if lat is not None and lon is not None:point=lat+' '+lon
        if point:
            lat, lon = map(float, point.split())
            if not all(map(math.isfinite, (lat, lon))) or not 49 <= lat <= 61.5 or not -9 <= lon <= 3:
                raise ValueError('Invalid UK traffic coordinates')
            event['position'] = {'lat': lat, 'lon': lon, 'source': 'provider'}
        old = events.get(event['id'])
        if old is not None and old != event:
            raise ValueError('Conflicting duplicate traffic event')
        events[event['id']] = event
    return sorted(events.values(), key=lambda e: e['id']), stamp(at) if at else None


def fetch(source, previous):
    u = urlsplit(source['url'])
    if u.scheme != 'https' or u.hostname not in HOSTS or u.username or u.password:
        raise ValueError('Unreviewed traffic source')
    headers = {'User-Agent': 'DriveMate-map-data/1.0', 'Accept': 'application/rss+xml, application/xml'}
    for key, header in [('etag', 'If-None-Match'), ('lastModified', 'If-Modified-Since')]:
        value = previous.get(key)
        if isinstance(value, str) and len(value) < 512 and '\n' not in value and '\r' not in value:
            headers[header] = value
    try:
        with urlopen(Request(source['url'], headers=headers), timeout=25) as response:
            if urlsplit(response.url).scheme != 'https' or urlsplit(response.url).hostname not in HOSTS:
                raise ValueError('Unreviewed traffic redirect')
            data = response.read(MAX_BYTES + 1)
            return data, dict(etag=response.headers.get('ETag'), lastModified=response.headers.get('Last-Modified'))
    except HTTPError as err:
        if err.code == 304:
            return None, {k: previous.get(k) for k in ('etag', 'lastModified')}
        raise


def usable_previous(previous, source, now):
    if (previous.get('sourceUrl') != source.get('url')
            or not isinstance(previous.get('events'),list) or len(previous['events'])>MAX_EVENTS
            or previous.get('contentSha256') != digest(previous.get('events', []))):
        return False
    try:
        expiry=parse_time(previous['validUntil']);successful=parse_time(previous['lastSuccessfulAt'])
        if expiry>successful+TTL or expiry>now+TTL or successful>now+timedelta(minutes=5):
            return False
        return (expiry > now and
                (parse_time(previous['providerUpdatedAt']) > now - MAX_PROVIDER_AGE if previous.get('providerUpdatedAt')
                 else source.get('allowUndatedSnapshot') and previous.get('freshnessBasis')=='successful_fetch_only'))
    except (KeyError, ValueError, TypeError):
        return False


def refresh_one(source, previous, now, transport=fetch):
    result = {k: source[k] for k in ('id', 'country', 'provider', 'coverage')}
    result.update(terms=source.get('terms'), checkedAt=stamp(now), events=[], state='unavailable')
    if not source.get('enabled'):
        result['reason'] = source.get('reason', 'Not configured')
        return result
    result['sourceUrl'] = source['url']
    try:
        data, validators = transport(source, previous)
        if data is None:
            if not usable_previous(previous, source, now):
                # An expired cache is never revived solely by a 304.
                data, validators = transport(source, {})
                if data is None:
                    raise ValueError('No valid traffic body after conditional response')
            else:
                data = None
        if data is None:
            events, provider_at = previous['events'], previous['providerUpdatedAt']
        else:
            events, provider_at = parse_feed(data, source, now)
        provider_time = parse_time(provider_at) if provider_at else None
        expiry = min(now + TTL, provider_time + MAX_PROVIDER_AGE) if provider_time else now+TTL
        result.update(state='fresh' if provider_at else 'observed',
                      freshnessBasis='provider_snapshot_time' if provider_at else 'successful_fetch_only',
                      events=events, providerUpdatedAt=provider_at,
                      validUntil=stamp(expiry), lastSuccessfulAt=stamp(now), contentSha256=digest(events), **validators)
    except (OSError, ValueError, TypeError, KeyError, ET.ParseError) as error:
        result['reason'] = 'Upstream unavailable, invalid or stale; not an all-clear'
        result['lastError'] = 'HTTP '+str(error.code) if isinstance(error, HTTPError) else type(error).__name__
        if usable_previous(previous, source, now):
            for key in ('events', 'validUntil', 'providerUpdatedAt', 'lastSuccessfulAt', 'contentSha256', 'freshnessBasis', 'etag', 'lastModified'):
                if key in previous:
                    result[key] = previous[key]
            result['state'] = 'cached'  # Original expiry is retained, never extended on failure.
    return result


def refresh(config, previous, now=None, transport=fetch):
    now = now or datetime.now(timezone.utc)
    if config.get('schema') != 1 or len(config.get('feeds', [])) > 30:
        raise ValueError('Invalid traffic registry')
    ids = [s['id'] for s in config['feeds']]
    if len(set(ids)) != len(ids):
        raise ValueError('Duplicate traffic source')
    old = {f['id']: f for f in previous.get('feeds', [])} if previous.get('schema') == 1 else {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        feeds = list(pool.map(lambda s: refresh_one(s, old.get(s['id'], {}), now, transport), config['feeds']))
    return dict(schema=1, generatedAt=stamp(now), allUkTrafficComplete=False,
                purpose='Expiring observations, kept separate from ODbL static map and routing rules', feeds=feeds)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--config', type=Path, default=Path('config/traffic-sources.json'))
    p.add_argument('--previous', type=Path)
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--require-fresh', action='store_true')
    a = p.parse_args()
    previous = {}
    if a.previous and a.previous.exists():
        if a.previous.stat().st_size > 30_000_000:
            raise ValueError('Traffic cache exceeds bound')
        previous = json.loads(a.previous.read_text())
    report = refresh(json.loads(a.config.read_text()), previous)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    encoded=json.dumps(report, sort_keys=True, separators=(',', ':')) + '\n'
    if len(encoded.encode())>30_000_000:
        raise ValueError('Combined traffic snapshot exceeds bound')
    a.out.write_text(encoded)
    print(json.dumps({f['id']: {'state': f['state'], 'events': len(f['events'])} for f in report['feeds']}))
    if a.require_fresh and not any(f['state'] in ('fresh','observed') for f in report['feeds']):
        raise SystemExit('No current traffic observations; outage state written, never an all-clear')


if __name__ == '__main__':
    main()
