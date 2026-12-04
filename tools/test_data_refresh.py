import copy
import csv
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import postcode_index as post
import traffic_refresh as traffic
import map_data_release as data_release
import uk_github_releases as source_sync
from build_map_intelligence import Builder, sha
from map_intelligence_service import Store

ROOT=Path(__file__).resolve().parents[1]
NOW=datetime(2026,12,4,12,tzinfo=timezone.utc)
SOURCE=dict(id='fixture',country='Wales',provider='Test authority',coverage='Partial fixture',
            terms='https://traffic.wales/developers',url='https://traffic.wales/feeds/roadworks/rss.xml',enabled=True)


def rss(at=NOW,body=None):
    body=body if body is not None else '<item><guid>1</guid><title>Test roadworks</title><description>Provider report</description><georss:point>53 -2</georss:point></item>'
    stamp='<pubDate>'+format_datetime(at)+'</pubDate>' if at else ''
    return ('<rss xmlns:georss="http://www.georss.org/georss"><channel>'+stamp+body+'</channel></rss>').encode()


def transport(source,previous):return rss(),{'etag':'"fixture"','lastModified':None}


class TrafficTest(unittest.TestCase):
    def test_provider_time_and_coordinates_are_preserved_without_routing_inferences(self):
        report=traffic.refresh({'schema':1,'feeds':[SOURCE]}, {},NOW,transport)
        feed=report['feeds'][0]
        self.assertEqual(feed['state'],'fresh')
        self.assertFalse(report['allUkTrafficComplete'])
        self.assertEqual(feed['events'][0]['position']['lat'],53)
        self.assertEqual(feed['events'][0]['routingAction'],'none')
        self.assertEqual(feed['validUntil'],traffic.stamp(NOW+traffic.TTL))

    def test_empty_feed_does_not_mean_complete_uk_or_all_clear(self):
        report=traffic.refresh({'schema':1,'feeds':[SOURCE]}, {},NOW,lambda *_:(rss(body=''),{}))
        self.assertEqual(report['feeds'][0]['events'],[])
        self.assertFalse(report['allUkTrafficComplete'])

    def test_missing_provider_time_is_distinguished_from_provider_dated_freshness(self):
        raw=rss(None)
        with self.assertRaises(ValueError):traffic.parse_feed(raw,SOURCE,NOW)
        source=dict(SOURCE,allowUndatedSnapshot=True)
        report=traffic.refresh_one(source,{},NOW,lambda *_:(raw,{}))
        self.assertEqual(report['state'],'observed')
        self.assertIsNone(report['providerUpdatedAt'])
        self.assertEqual(report['freshnessBasis'],'successful_fetch_only')

    def test_bad_future_old_xml_or_coordinates_never_become_live_data(self):
        for raw in (b'<html/>',b'<!DOCTYPE rss><rss/>',rss(NOW+timedelta(days=1)),
                    rss(NOW-timedelta(days=1)),rss(body='<item><title>x</title><georss:point>NaN -2</georss:point></item>')):
            with self.subTest(raw=raw[:30]),self.assertRaises(ValueError):traffic.parse_feed(raw,SOURCE,NOW)

    def test_failure_preserves_original_cache_expiry_and_expired_data_is_removed(self):
        first=traffic.refresh_one(SOURCE,{},NOW,transport)
        def unavailable(*_):raise OSError('offline')
        cached=traffic.refresh_one(SOURCE,first,NOW+timedelta(minutes=5),unavailable)
        self.assertEqual(cached['state'],'cached')
        self.assertEqual(cached['validUntil'],first['validUntil'])
        expired=traffic.refresh_one(SOURCE,first,NOW+timedelta(hours=1),unavailable)
        self.assertEqual(expired['state'],'unavailable')
        self.assertEqual(expired['events'],[])

    def test_corrupt_or_other_source_cache_is_not_reused(self):
        first=traffic.refresh_one(SOURCE,{},NOW,transport)
        for broken in (dict(first,contentSha256='bad'),dict(first,sourceUrl='https://other.test/'),
                       dict(first,validUntil=traffic.stamp(NOW+timedelta(days=1)))):
            self.assertFalse(traffic.usable_previous(broken,SOURCE,NOW))

    def test_304_cannot_revive_an_expired_or_missing_body(self):
        first=traffic.refresh_one(SOURCE,{},NOW,transport);calls=[]
        def conditional(source,previous):
            calls.append(previous)
            return (None,{}) if previous else (rss(NOW+timedelta(hours=1)),{})
        updated=traffic.refresh_one(SOURCE,first,NOW+timedelta(hours=1),conditional)
        self.assertEqual(updated['state'],'fresh')
        self.assertEqual(len(calls),2)
        self.assertEqual(calls[1],{})

    def test_duplicate_event_conflicts_and_unconfigured_sources_are_visible(self):
        with self.assertRaises(ValueError):traffic.parse_feed(rss(body='<item><guid>same</guid><title>a</title></item><item><guid>same</guid><title>b</title></item>'),SOURCE,NOW)
        report=traffic.refresh_one(dict(SOURCE,enabled=False,reason='access needed'),{},NOW,lambda *_:self.fail('Must not fetch'))
        self.assertEqual(report['state'],'unavailable');self.assertEqual(report['reason'],'access needed')


class PostcodeTest(unittest.TestCase):
    def build(self,folder,rows,min_rows=1):
        folder=Path(folder);archive=folder/'source.zip';db=folder/'postcodes.sqlite'
        stream=io.StringIO();csv.writer(stream).writerows(rows)
        with zipfile.ZipFile(archive,'w') as z:
            z.writestr('Data/CSV/ab.csv',stream.getvalue())
            z.writestr('Doc/licence.txt','Contains Ordnance Survey data, test fixture.\nContains Royal Mail data, test fixture.\nContains National Statistics data, test fixture.')
        info={'size':archive.stat().st_size,'md5':post.sha(archive,'md5')}
        report=post.build(archive,db,info,project=lambda e,n:(-2,53),min_rows=min_rows)
        return db,report

    def test_round_trip_normalized_prefix_index_and_scope(self):
        with tempfile.TemporaryDirectory() as folder:
            db,report=self.build(folder,[['AB1 2CD',10,400000,300000,'E92000001'],['AB1 2CE',90,0,0,'E92000001']])
            result=post.lookup(db,'ab1 2',1)
            self.assertTrue(result['truncated']);self.assertEqual(result['postcodes'][0]['display'],'AB1 2CD')
            self.assertEqual(report['rows'],2);self.assertEqual(report['locatedRows'],1)
            self.assertIn('Royal Mail',report['attribution'])
            self.assertEqual(report['coverage'],'Great Britain');self.assertFalse(report['completeUkAddresses'])
            with sqlite3.connect(db) as c:
                self.assertIsNone(c.execute("SELECT lat FROM postcode WHERE code='AB12CE'").fetchone()[0])
                plan=c.execute('EXPLAIN QUERY PLAN SELECT code FROM postcode WHERE code>=? AND code<?',('AB','AC')).fetchall()
                self.assertIn('SEARCH',' '.join(str(r) for r in plan))

    def test_checksum_minimum_coverage_duplicates_and_ni_fail_closed(self):
        invalid=[(['BT1 1AA',10,400000,300000,'N92000002'],),
                 (['AB1 2CD',10,400000,300000,'E92000001'],)*2]
        for rows in invalid:
            with tempfile.TemporaryDirectory() as folder,self.assertRaises((ValueError,sqlite3.IntegrityError)):
                self.build(folder,rows)
            self.assertFalse(Path(folder,'postcodes.staged.sqlite').exists())
        with tempfile.TemporaryDirectory() as folder,self.assertRaisesRegex(ValueError,'minimum'):
            self.build(folder,[['AB1 2CD',10,400000,300000,'E92000001']],min_rows=2)
        with tempfile.TemporaryDirectory() as folder:
            archive=Path(folder)/'x.zip';archive.write_bytes(b'wrong')
            with self.assertRaisesRegex(ValueError,'checksum'):
                post.build(archive,Path(folder)/'out.sqlite',{'size':5,'md5':'0'*32},project=lambda *_:(0,0))

    def test_metadata_cannot_choose_another_host_or_an_unbounded_download(self):
        valid=dict(area='GB',format='CSV',url=post.DOWNLOAD,md5='a'*32,size=100)
        self.assertEqual(post.choose_download([valid]),valid)
        for item in (dict(valid,url='https://other.test/secret'),dict(valid,size=post.MAX_DOWNLOAD+1),dict(valid,md5='bad')):
            with self.assertRaises(ValueError):post.choose_download([item])
        with self.assertRaises(ValueError):post.choose_download([valid,valid])


class DetailedSearchTest(unittest.TestCase):
    def test_unknown_tags_and_mapped_address_postcodes_are_preserved_and_searchable(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'index.sqlite';b=Builder(path)
            b.add('w',1,1,{'highway':'primary'},[(10,53,-2),(11,53.01,-2)])
            b.add('n',2,1,{'addr:housenumber':'10','addr:street':'Fixture Road','addr:postcode':'ZZ0 0ZZ','unknown:new':'kept'},[(2,53,-2)])
            b.add('n',3,1,{'unknown:only':'retained'},[(3,53,-2)])
            report=b.finish('fixture','a'*64,'pilot');store=Store(path)
            result=store.search('zz0 0zz')['features']
            self.assertEqual(result[0]['osm_id'],2);self.assertEqual(result[0]['postcode'],'ZZ00ZZ')
            self.assertEqual(store.search('10 Fixture')['features'][0]['osm_id'],2)
            self.assertEqual(store.get('n',3)['tags']['unknown:only'],'retained')
            self.assertEqual(report['features']['mapped_postcode'],1)


class SourceEfficiencyTest(unittest.TestCase):
    def test_unchanged_source_needs_no_osmium_or_big_disk(self):
        previous={'source_md5':'a'*32,'tag':'uk-map-20261204T000000Z-'+'b'*12}
        with patch.dict(os.environ,GH_REPO='owner/repo',GH_TOKEN='synthetic'), \
             patch.object(source_sync.shutil,'which',side_effect=lambda name:'/bin/gh' if name=='gh' else None), \
             patch.object(source_sync,'existing_manifest',return_value=previous), \
             patch.object(source_sync,'get_geofabrik_md5',return_value='a'*32), \
             patch.object(source_sync.shutil,'disk_usage',side_effect=AssertionError('No disk scan for unchanged source')), \
             patch.object(source_sync,'download_source',side_effect=AssertionError('No giant download')), \
             patch.object(source_sync,'github_outputs') as output:
            source_sync.main();output.assert_called_once_with(previous['tag'],False)

    def test_changed_source_probe_does_not_download_or_publish(self):
        with tempfile.TemporaryDirectory() as folder:
            output=Path(folder)/'output'
            with patch.dict(os.environ,GH_REPO='owner/repo',GH_TOKEN='synthetic',GITHUB_OUTPUT=str(output)), \
                 patch.object(source_sync.shutil,'which',return_value='/bin/gh'), \
                 patch.object(source_sync,'existing_manifest',return_value=None), \
                 patch.object(source_sync,'get_geofabrik_md5',return_value='a'*32), \
                 patch.object(source_sync,'download_source',side_effect=AssertionError('No download in probe')):
                source_sync.main(check_only=True)
            self.assertEqual(output.read_text(),'needs_source=true\n')


class PublicationTest(unittest.TestCase):
    def test_streamed_gzip_parts_round_trip_without_an_intermediate_archive(self):
        import gzip
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);writer=data_release.PartWriter(root,budget=25)
            data=bytes(range(256))*40
            with gzip.GzipFile(fileobj=writer,mode='wb',mtime=0) as gz:gz.write(data)
            writer.close()
            compressed=b''.join((root/r['name']).read_bytes() for r in writer.records)
            self.assertEqual(gzip.decompress(compressed),data)
            self.assertTrue(all(r['bytes']<=25 for r in writer.records))
            for record in writer.records:self.assertEqual(record,data_release.file_record(root/record['name']))

    def test_pilot_cannot_be_published_as_a_uk_dataset(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);(root/'plan.json').write_text('{}')
            (root/'coverage.json').write_text(json.dumps({'scope':'pilot','format':'drivemate-map-intelligence-v1'}))
            with self.assertRaisesRegex(ValueError,'pilot data'):
                data_release.package_index(root,root)

    def test_missing_published_assets_cannot_count_as_current(self):
        release={'draft':False,'assets':[{'name':'dataset-manifest.json','size':100}]}
        def fake(*args,**kwargs):
            dest=Path(args[args.index('--dir')+1]);(dest/'dataset-manifest.json').write_text(json.dumps({'schema':1,'sourceMd5':'a'*32,'builderSha256':'b'*64,'coverage':'Great Britain','rows':1_700_000,'files':[{'name':'missing.gz','bytes':3,'sha256':'a'*64}]}))
        with patch.object(data_release,'release',return_value=release),patch.object(data_release,'gh',side_effect=fake):
            with self.assertRaisesRegex(ValueError,'missing or incomplete'):data_release.published('postcodes-gb-'+'a'*12+'-'+'b'*12)

    def test_upload_failure_keeps_draft_and_never_publishes(self):
        with tempfile.TemporaryDirectory() as folder:
            folder=Path(folder);file=folder/'data.gz';file.write_bytes(b'data')
            calls=[]
            def fake(*args,**kwargs):calls.append(args);return ''
            with patch.dict(os.environ,GITHUB_REPOSITORY=data_release.REPO,GITHUB_REF='refs/heads/main',GITHUB_EVENT_NAME='schedule',GITHUB_SHA='a'*40), \
                 patch.object(data_release,'release',side_effect=[None,{'assets':[]}]),patch.object(data_release,'gh',side_effect=fake):
                with self.assertRaisesRegex(ValueError,'Incomplete dataset upload'):
                    data_release.publish(folder,'postcodes-gb-'+'a'*12+'-'+'b'*12,{'schema':1,'files':[data_release.file_record(file)]})
            self.assertFalse(any(call[:2]==('release','edit') for call in calls))

    def test_wrong_repository_and_pr_cannot_publish(self):
        with patch.dict(os.environ,GITHUB_REPOSITORY=data_release.REPO,GITHUB_REF='refs/heads/main',GITHUB_EVENT_NAME='pull_request'):
            with self.assertRaisesRegex(ValueError,'restricted'):data_release.publish(Path('.'),'invalid',{})


class WorkflowContractTest(unittest.TestCase):
    def test_failure_memory_keeps_feed_and_postcode_diagnostics_distinct(self):
        from ci_failure_learning import classify
        self.assertEqual(classify('Refresh official traffic observations with bounded expiry')[0],'traffic-freshness')
        self.assertEqual(classify('Build GB postcode lookup')[0],'postcode-coverage')
        source=(ROOT/'.github/workflows/ci-failure-learning.yml').read_text()
        self.assertIn('Refresh postcode and traffic datasets',source)
        self.assertIn('Refresh detailed UK map and search index',source)

    def test_refresh_rates_and_publication_guards_are_explicit(self):
        text=(ROOT/'.github/workflows/continuous-map-details.yml').read_text()
        self.assertIn("'7,22,37,52 * * * *'",text)
        self.assertIn("'19 5 * * *'",text);self.assertIn("'29 */6 * * *'",text)
        self.assertIn("steps.plan.outputs.build == 'true'",text)
        self.assertIn("github.event_name != 'pull_request'",text)
        self.assertIn('--require-fresh',text)
        for path in (ROOT/'.github/workflows/continuous-map-details.yml',ROOT/'.github/workflows/map-index-refresh.yml'):
            for line in path.read_text().splitlines():
                if 'uses:' in line:self.assertRegex(line,r'@[0-9a-f]{40}\s*$')
        index=(ROOT/'.github/workflows/map-index-refresh.yml').read_text()
        self.assertIn("github.event.workflow_run.conclusion == 'success'",index)
        self.assertIn("needs.plan.outputs.build == 'true'",index)
