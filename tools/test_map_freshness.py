"""Network-free regression checks for refresh checkpoints and publication metadata."""
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import map_catalog
import map_refresh_guard
import uk_region_packs as uk

class FreshnessTests(unittest.TestCase):
    def test_interruption_checkpoints_progress_and_resume_builds_only_remaining_cell(self):
        with tempfile.TemporaryDirectory() as d:
            folder=Path(d);args,entry,_,path=self.fixture(folder)
            path.unlink();args.resume=False;args.pbf='unused';args.hints=None
            cells=uk.shard_cells(0,16)[:2]
            def extract(source,parts,output):
                output.mkdir(parents=True,exist_ok=True)
                result={rid:output/(rid+'.pbf') for rid,_ in parts}
                for clip in result.values():clip.write_bytes(b'fixture')
                return result
            def plan(rid,box,clip,*unused):return [(rid,box,clip)]
            with patch.object(uk,'shard_cells',return_value=cells),patch.object(uk,'multi_extract',side_effect=extract),patch.object(uk,'plan',side_effect=plan):
                with patch.object(uk,'build_leaf',side_effect=[('ok',entry),RuntimeError('interrupted')]):
                    with self.assertRaisesRegex(RuntimeError,'interrupted'):uk.build(args)
                checkpoint=json.loads(path.read_text())
                self.assertFalse(checkpoint['complete']);self.assertEqual(checkpoint['entries'],[entry])
                args.resume=True
                with patch.object(uk,'build_leaf',return_value=('noroads',None)) as build:
                    uk.build(args)
                    self.assertEqual(build.call_count,1)
                    self.assertEqual(build.call_args.args[0],cells[1][0])
                final=json.loads(path.read_text())
                self.assertTrue(final['complete']);self.assertEqual(final['entries'],[entry])
                self.assertEqual(final['noRoads'],[cells[1][0]])

    def fixture(self, folder):
        rid=uk.shard_cells(0,16)[0][0]
        args=SimpleNamespace(resume=True,shard=0,shards=16,source_sha256='a'*64,source_tag='uk-source',tag='dmregion-uk-test',out=str(folder))
        raw=json.dumps({'region_id':rid,'parent_source_sha256':args.source_sha256}).encode()
        pack=folder/(rid+'.zip')
        with zipfile.ZipFile(pack,'w') as z:z.writestr('manifest.json',raw)
        entry={'id':rid,'asset':pack.name,'tag':args.tag,'parentSourceSha256':args.source_sha256,'bytes':pack.stat().st_size,
               'sha256':hashlib.sha256(pack.read_bytes()).hexdigest(),'manifestSha256':hashlib.sha256(raw).hexdigest()}
        report={'sourceSha256':args.source_sha256,'tag':args.tag,'shard':0,'shards':16,'builderSha256':uk.builder_fingerprint(),
                'entries':[entry],'noRoads':[],'splitLeaves':[],'failures':[{'id':'retry-me'}],'complete':False}
        path=folder/'shard-00.json';path.write_text(json.dumps(report))
        return args,entry,report,path

    def test_resume_accepts_verified_completed_pack_from_partial_checkpoint(self):
        with tempfile.TemporaryDirectory() as d:
            args,entry,_,_=self.fixture(Path(d))
            entries,empty,hints=uk.resume_checkpoint(Path(d),args)
            self.assertEqual(entries,{entry['id']:entry});self.assertFalse(empty|hints)
            args.resume=False
            self.assertEqual(uk.resume_checkpoint(Path(d),args),({},set(),set()))

    def test_resume_rejects_changed_identity_missing_or_tampered_pack(self):
        for change in ('sourceSha256','builderSha256','shards','missing','tamper','manifest','path'):
            with self.subTest(change=change),tempfile.TemporaryDirectory() as d:
                folder=Path(d);args,entry,report,path=self.fixture(folder)
                if change in ('sourceSha256','builderSha256'):report[change]='e'*64
                elif change=='shards':report[change]=8
                elif change=='missing':(folder/entry['asset']).unlink()
                elif change=='tamper':(folder/entry['asset']).write_bytes(b'x'*entry['bytes'])
                elif change=='manifest':entry['manifestSha256']='f'*64
                else:entry['id']='../../escape'
                path.write_text(json.dumps(report))
                with self.assertRaises(ValueError):uk.resume_checkpoint(folder,args)

    def test_partial_checkpoint_cannot_pass_publication_guard(self):
        with tempfile.TemporaryDirectory() as d:
            _,_,report,path=self.fixture(Path(d))
            report['failures']=[];path.write_text(json.dumps(report))
            with self.assertRaisesRegex(ValueError,'not a complete'):map_refresh_guard.checked_reports(Path(d),[0])
            args=SimpleNamespace(entries=d)
            with self.assertRaisesRegex(ValueError,'incomplete'):map_catalog.build(args)
            report['complete']=True;path.write_text(json.dumps(report))
            self.assertEqual(map_refresh_guard.checked_reports(Path(d),[0]),1)

    def test_errors_keep_first_cause_and_classify_memory_from_full_output(self):
        with tempfile.TemporaryDirectory() as d:
            args=SimpleNamespace(source_tag='s',source_sha256='a'*64,tag='t',out=d)
            for code,error,state in ((1,'disk full\n'+'trace\n'*1000,'failed'),(-11,'segmentation fault','failed'),
                                     (-9,'killed','memory'),(1,'x'*1000+'MemoryError'+'x'*1000,'memory'),(1,'Routable graph empty','noroads')):
                with self.subTest(code=code,state=state),patch.object(uk.subprocess,'run',return_value=SimpleNamespace(returncode=code,stderr=error)):
                    actual,detail=uk.build_leaf('uk-00-00',(0,0,.5,.3),Path(d)/'clip',Path(d),args)
                    self.assertEqual(actual,state)
                    if detail:self.assertLessEqual(len(detail),1603)
                    if error.startswith('disk full'):self.assertTrue(detail.startswith('disk full'))

    def test_source_timestamp_is_optional_but_must_be_actual_utc_datetime(self):
        # Existing catalog fixture; no signature or network needed for schema validation.
        from test_map_catalog import MapCatalogTest, entry
        with tempfile.TemporaryDirectory() as d:
            cat=json.loads(MapCatalogTest().build(d,[entry('uk-01-01')]).read_text())
            map_catalog.check(cat)
            cat['source']['timestamp']='2026-12-03T21:42:00Z';map_catalog.check(cat)
            for bad in ('2026-12-03','2026-99-03T21:42:00Z','2026-12-03T21:42:00+00:00','$(echo bad)',42):
                cat['source']['timestamp']=bad
                with self.assertRaises(ValueError):map_catalog.check(cat)
