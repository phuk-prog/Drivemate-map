#!/usr/bin/env python3
"""Publish independent map datasets as immutable, checked candidate Releases."""
import argparse
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

REPO = 'phuk-prog/Drivemate-map'


def gh(*args, missing_ok=False):
    timeout=1800 if args[:2]==('release','upload') else 180
    result = subprocess.run(['gh', *args], capture_output=True, text=True, timeout=timeout)
    if result.returncode:
        if missing_ok and ('HTTP 404' in result.stderr or 'release not found' in result.stderr.lower()):
            return None
        raise RuntimeError('GitHub dataset operation failed; existing release retained')
    return result.stdout


def file_record(path):
    with path.open('rb') as stream:
        digest=hashlib.file_digest(stream,'sha256').hexdigest()
    return dict(name=path.name,bytes=path.stat().st_size,sha256=digest)


class PartWriter:
    """Stream gzip output into release-size parts without a second giant archive."""
    def __init__(self,folder,budget=850_000_000):
        self.folder,self.budget=folder,budget
        self.stream=None;self.records=[];self.size=0

    def write(self,data):
        view=memoryview(data);total=len(view)
        while view:
            if self.stream is None:
                self.path=self.folder/f'map-intelligence.sqlite.gz.part-{len(self.records):03d}'
                self.stream=self.path.open('wb');self.hasher=hashlib.sha256();self.size=0
            chunk=view[:self.budget-self.size]
            self.stream.write(chunk);self.hasher.update(chunk);self.size+=len(chunk);view=view[len(chunk):]
            if self.size==self.budget:self.close_part()
        return total

    def close_part(self):
        if self.stream is not None:
            self.stream.close();self.stream=None
            self.records.append(dict(name=self.path.name,bytes=self.size,sha256=self.hasher.hexdigest()))

    def flush(self):
        if self.stream is not None:self.stream.flush()

    def close(self):self.close_part()


def release(tag):
    if not re.fullmatch(r'(?:map-index-uk|postcodes-gb)-[0-9a-f]{12}-[0-9a-f]{12}',tag):
        raise ValueError('Invalid immutable dataset tag')
    raw=gh('api',f'repos/{REPO}/releases/tags/{tag}',missing_ok=True)
    return json.loads(raw) if raw is not None else None


def published(tag, expected_source=None, expected_recipe=None):
    value=release(tag)
    if value is None or value.get('draft'):
        return False
    assets=value.get('assets',[])
    if not any(a['name']=='dataset-manifest.json' and 0<a['size']<=2_000_000 for a in assets):
        raise ValueError('Published dataset lacks its manifest')
    with tempfile.TemporaryDirectory() as tmp:
        gh('release','download',tag,'--repo',REPO,'--pattern','dataset-manifest.json','--dir',tmp)
        manifest=json.loads((Path(tmp)/'dataset-manifest.json').read_text())
    records=manifest.get('files',[])
    if manifest.get('schema')!=1 or not records or len(records)>100:
        raise ValueError('Invalid published dataset manifest')
    suffix=tag.rsplit('-',2)
    if tag.startswith('postcodes-gb-'):
        if (not manifest.get('sourceMd5','').startswith(suffix[-2])
                or not manifest.get('builderSha256','').startswith(suffix[-1])
                or manifest.get('coverage')!='Great Britain' or manifest.get('rows',0)<1_500_000):
            raise ValueError('Published postcode source/recipe/coverage mismatch')
    else:
        source=manifest.get('source',{})
        if (not source.get('source_sha256','').startswith(suffix[-2])
                or not source.get('recipe_sha256','').startswith(suffix[-1])):
            raise ValueError('Published index source/recipe mismatch')
    actual_source=manifest.get('sourceMd5') if tag.startswith('postcodes-gb-') else manifest.get('source',{}).get('source_sha256')
    actual_recipe=manifest.get('builderSha256') if tag.startswith('postcodes-gb-') else manifest.get('source',{}).get('recipe_sha256')
    if (expected_source is not None and actual_source!=expected_source) or (expected_recipe is not None and actual_recipe!=expected_recipe):
        raise ValueError('Full published source/recipe identity mismatch')
    by_name={a['name']:a for a in assets}
    if len({r['name'] for r in records})!=len(records):raise ValueError('Duplicate dataset assets')
    for row in records:
        if (Path(row['name']).name!=row['name'] or type(row.get('bytes')) is not int or row['bytes']<=0
                or not re.fullmatch('[0-9a-f]{64}',row.get('sha256',''))):
            raise ValueError('Invalid published asset identity')
        remote=by_name.get(row['name'],{})
        if remote.get('size')!=row['bytes'] or remote.get('state')!='uploaded':
            raise ValueError('Published dataset asset is missing or incomplete')
        if remote.get('digest') and remote['digest']!='sha256:'+row['sha256']:
            raise ValueError('Published dataset asset digest mismatch')
    return True


def index_recipe(root=Path(__file__).resolve().parents[1]):
    h=hashlib.sha256()
    for rel in ('tools/build_map_intelligence.py','tools/map_data_release.py','tools/map-index-requirements.txt'):
        h.update(rel.encode()+b'\0'+(root/rel).read_bytes())
    return h.hexdigest()


def plan_index(folder):
    from uk_github_releases import existing_manifest
    with tempfile.TemporaryDirectory() as tmp:
        source=existing_manifest(REPO,Path(tmp))
    if source is None:
        raise ValueError('No verified UK source release')
    recipe=index_recipe();tag='map-index-uk-'+source['sha256'][:12]+'-'+recipe[:12]
    folder.mkdir(parents=True,exist_ok=True)
    plan=dict(tag=tag,source_tag=source['tag'],source_sha256=source['sha256'],recipe_sha256=recipe)
    (folder/'plan.json').write_text(json.dumps(plan)+'\n')
    with open(os.environ['GITHUB_OUTPUT'],'a') as out:
        out.write('build='+str(not published(tag,source['sha256'],recipe)).lower()+'\ntag='+tag+'\nsource_tag='+source['tag']+'\nsource_sha256='+source['sha256']+'\n')


def package_index(folder, index):
    plan=json.loads((folder/'plan.json').read_text());coverage=json.loads((index/'coverage.json').read_text())
    if (coverage.get('scope')!='uk' or coverage.get('format')!='drivemate-map-intelligence-v1'
            or sum(r.get('counts',{}).get('ways',0) for r in coverage.get('road_classes',{}).values())<1_000_000):
        raise ValueError('Detailed UK index coverage gate failed; pilot data cannot be labelled national')
    if plan.get('recipe_sha256')!=index_recipe():
        raise ValueError('Index recipe changed after planning')
    if coverage['source_sha256']!=plan['source_sha256'] or coverage['source_tag']!=plan['source_tag']:
        raise ValueError('Index/source identity mismatch')
    actual=file_record(index/'map-intelligence.sqlite')
    if actual['sha256']!=coverage['database_sha256'] or actual['bytes']!=coverage['database_bytes']:
        raise ValueError('Index checksum mismatch')
    writer=PartWriter(folder)
    try:
        with (index/'map-intelligence.sqlite').open('rb') as src, gzip.GzipFile(fileobj=writer,mode='wb',mtime=0) as gz:
            while block:=src.read(1024*1024):gz.write(block)
    finally:writer.close()
    records=writer.records
    (folder/'coverage.json').write_text(json.dumps(coverage,sort_keys=True)+'\n')
    parts=list(records);records.append(file_record(folder/'coverage.json'))
    return dict(schema=1,dataset='OSM detailed map and mapped address index',coverage='United Kingdom',
                source=plan,files=records,roadValidated=False,completePostcodes=False,liveTraffic=False,
                payload=dict(format='SQLite',compression='gzip',parts=parts,
                             uncompressedBytes=actual['bytes'],uncompressedSha256=actual['sha256']),
                licence='ODbL-1.0',attribution=coverage['attribution'])


def publish(folder,tag,manifest):
    if (os.environ.get('GITHUB_REPOSITORY')!=REPO or os.environ.get('GITHUB_REF')!='refs/heads/main'
            or os.environ.get('GITHUB_EVENT_NAME')=='pull_request'):
        raise ValueError('Dataset publication restricted to trusted map main')
    previous=release(tag)
    if previous is not None and not previous.get('draft'):
        raise ValueError('Immutable published dataset already exists; never overwrite')
    for item in manifest['files']:
        if Path(item['name']).name!=item['name'] or file_record(folder/item['name'])!=item:
            raise ValueError('Invalid dataset asset identity')
    path=folder/'dataset-manifest.json';path.write_text(json.dumps(manifest,indent=2)+'\n')
    if previous is None:
        gh('release','create',tag,'--repo',REPO,'--draft','--prerelease','--target',os.environ['GITHUB_SHA'],
           '--title',tag,'--notes','Independent map data candidate; source, coverage, attribution and SHA-256 in dataset-manifest.json. Not road validated. No APKs.')
    paths=[folder/item['name'] for item in manifest['files']]+[path]
    gh('release','upload',tag,'--repo',REPO,*map(str,paths),'--clobber')
    uploaded=release(tag);assets={a['name']:a for a in uploaded['assets']}
    for f in paths:
        record=file_record(f);remote=assets.get(f.name,{})
        if remote.get('size')!=record['bytes'] or remote.get('state')!='uploaded':
            raise ValueError('Incomplete dataset upload; draft retained')
        if remote.get('digest') and remote['digest']!='sha256:'+record['sha256']:
            raise ValueError('Dataset server digest mismatch; draft retained')
    gh('release','edit',tag,'--repo',REPO,'--draft=false')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('mode',choices=('index-plan','index-publish','postcode-publish'))
    p.add_argument('--out',type=Path,required=True);p.add_argument('--index',type=Path)
    p.add_argument('--tag')
    a=p.parse_args()
    if a.mode=='index-plan':plan_index(a.out);return
    if a.mode=='index-publish':
        manifest=package_index(a.out,a.index);tag=manifest['source']['tag']
    else:
        meta=json.loads((a.out/'manifest.json').read_text())
        manifest=dict(meta,files=[file_record(a.out/'manifest.json'),file_record(a.out/'postcodes.sqlite.gz')])
        tag=a.tag
    publish(a.out,tag,manifest)


if __name__=='__main__':main()
