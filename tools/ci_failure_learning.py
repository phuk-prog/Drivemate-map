#!/usr/bin/env python3
"""Compare bounded, privacy-safe failure metadata; never modify assertions or retry CI."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile


def api(path):
    return json.loads(subprocess.check_output(['gh', 'api', path, '--paginate', '--slurp'], text=True, timeout=90))


def fingerprint(workflow, job, step):
    return hashlib.sha256(json.dumps([workflow, job, step], separators=(',', ':')).encode()).hexdigest()[:24]


def classify(step):
    name = step.lower()
    if 'traffic' in name:
        return 'traffic-freshness', 'Inspect per-provider status and original expiry; never renew stale traffic or treat outages as clear roads.'
    if 'postcode' in name:
        return 'postcode-coverage', 'Check official source checksum, country scope, row-count floor and coordinate quality; preserve licensing boundaries.'
    if 'cleanup' in name or 'expir' in name:
        return 'artifact-retention', 'Check repository guards, Actions deletion permissions and server timestamps; preserve the expiry policy.'
    if 'sign' in name or 'certificate' in name or 'obsolete' in name:
        return 'release-identity', 'Check protected environment, version and certificate; preserve signing checks.'
    if 'dependenc' in name or 'wrapper' in name:
        return 'dependency-integrity', 'Inspect lock/security evidence; reproduce drift before rebuilding.'
    if 'map' in name or 'fixture' in name:
        return 'pinned-data', 'Verify exact pinned assets and digests; never substitute latest.'
    if 'replay' in name or 'emulator' in name or 'soak' in name:
        return 'device-acceptance', 'Inspect retained instrumentation and screenshots; add a regression for the confirmed cause.'
    return 'test-or-build', 'Reproduce the first causal error with the smallest check and add a regression.'


def review(workflow_id, run_id, attempt, sha, jobs, previous):
    failures = []
    for job in jobs:
        if job.get('conclusion') not in ('failure', 'timed_out'):
            continue
        steps = [s for s in job.get('steps', []) if s.get('conclusion') in ('failure', 'timed_out')]
        if not steps:
            steps = [{'name': 'Job setup or runner'}]
        for step in steps:
            key = fingerprint(workflow_id, job['name'], step['name'])
            prior_runs = {p['source_run'] for p in previous if p.get('schema') == 1
                          for f in p.get('failures', []) if f.get('fingerprint') == key}
            category, action = classify(step['name'])
            failures.append({'fingerprint': key, 'job_id': job['id'], 'category': category,
                             'occurrences_in_retained_runs': len(prior_runs | {run_id}),
                             'recurring_stage': bool(prior_runs - {run_id}),
                             'next_action': action})
    return {'schema': 1, 'source_run': run_id, 'attempt': attempt, 'commit': sha,
            'workflow_id': workflow_id, 'failures': failures,
            'limits': 'Stage recurrence is not a root-cause diagnosis. History is bounded to 30 retained reviews / 90 days. No raw logs, locations, secrets or automatic test edits.'}


def main():
    repo = os.environ['GITHUB_REPOSITORY']
    event = json.loads(Path(os.environ['GITHUB_EVENT_PATH']).read_text())['workflow_run']
    run_id, attempt = event['id'], event['run_attempt']
    # Always execute this repository's default-branch code. Treat prior artifacts as JSON data only.
    jobs = [j for p in api(f'repos/{repo}/actions/runs/{run_id}/attempts/{attempt}/jobs?per_page=100') for j in p['jobs']]
    artifacts = [a for p in api(f'repos/{repo}/actions/artifacts?name=ci-failure-review&per_page=100') for a in p['artifacts']]
    history, unavailable = [], 0
    for artifact in sorted(artifacts, key=lambda a: a['id'], reverse=True)[:30]:
        source = artifact.get('workflow_run') or {}
        if artifact.get('expired') or artifact.get('size_in_bytes', 10**9) > 1000000:
            unavailable += 1
            continue
        try:
            previous_run = api(f"repos/{repo}/actions/runs/{source['id']}")[0]
            if (previous_run.get('path') != '.github/workflows/ci-failure-learning.yml'
                    or previous_run.get('event') != 'workflow_run'
                    or previous_run.get('head_branch') != 'main'
                    or previous_run.get('conclusion') != 'success'):
                raise ValueError('Untrusted review origin')
            with tempfile.TemporaryDirectory() as folder:
                subprocess.run(['gh', 'run', 'download', str(source['id']), '--repo', repo,
                                '--name', 'ci-failure-review', '--dir', folder],
                               check=True, timeout=45, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                path = Path(folder) / 'ci-failure-review.json'
                if path.is_symlink() or path.stat().st_size > 1000000:
                    raise ValueError('Invalid history size')
                item = json.loads(path.read_text())
                if not isinstance(item, dict) or item.get('schema') != 1 or not isinstance(item.get('failures'), list):
                    raise ValueError('Unsupported history schema')
                if not isinstance(item.get('source_run'), int) or any(not isinstance(f, dict) for f in item['failures']):
                    raise ValueError('Invalid history entries')
                history.append(item)
        except (OSError, ValueError, KeyError, subprocess.SubprocessError):
            unavailable += 1
    report = review(event['workflow_id'], run_id, attempt, event['head_sha'], jobs, history)
    report['history_reviews_loaded'] = len(history)
    report['history_reviews_unavailable'] = unavailable
    Path('ci-failure-review.json').write_text(json.dumps(report, indent=2)+'\n')
    summary = [f'\n## Failure review: run {run_id}, attempt {attempt}', report['limits'],
               f'Prior reviews loaded: {len(history)}; unavailable: {unavailable}.']
    for failure in report['failures']:
        summary.append(f"- `{failure['fingerprint']}`: {failure['occurrences_in_retained_runs']} retained run(s); {failure['next_action']}")
    summary.append('Before a fixing PR merges, record the confirmed cause, regression test and focused validation in its description. Repeated stages require investigation, not blind reruns.')
    with open(os.environ['GITHUB_STEP_SUMMARY'], 'a') as out:
        out.write('\n'.join(summary)+'\n')


if __name__ == '__main__':
    main()

