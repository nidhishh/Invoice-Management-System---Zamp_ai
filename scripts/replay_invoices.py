"""Offline replay of content-addressed Gemini readings against fresh PDF/OCR evidence.

Run from a project virtual environment:
python -I -S scripts/replay_invoices.py WORKBOOK PDF_DIRECTORY CACHE_DIRECTORY
Each optional cache entry is SHA256(pdf bytes).ai containing JSON [header, rows, components].
Results are JSON lines in processing order. No expected outcomes enter the pipeline.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch


def block_network(event, args):
    if event in ('socket.connect', 'socket.getaddrinfo', 'socket.sendto', 'smtplib.send'):
        raise PermissionError('Network disabled during replay')


def cached_model(cache):
    def read(raw, count, deadline=None):
        path = cache / (hashlib.sha256(raw).hexdigest() + '.ai')
        return json.loads(path.read_text(encoding='utf-8'))
    return read


def summary(index, cached, run):
    evidence = run.get('evidence', {})
    failed = [c['name'] for c in run.get('checks', []) if not c['ok']]
    ready = run['status'] == 'Ready'
    for stage in run.get('stages', []):
        if stage['status'] == 'failed':
            failed.append(stage['name'] + ': ' + stage['summary'])
    return dict(index=index, source='Gemini cache' if cached else run.get('reader', 'Offline'),
                status=run['status'], verified=[k for k, f in evidence.items() if f['verified']],
                unresolved=[k for k in evidence if any(name.startswith('Reading ') and
                            name.split()[-1] == k for name in failed)],
                blockers=failed, payable_paise=run.get('due_paise') if ready else None,
                allocations=len(run.get('alloc', [])), owner=run.get('case', {}).get('target'))


def replay(args):
    from zamp_ap import app, agent, intake, reader, sheet_agent, sources
    files = sorted(args.pdfs.glob('*.pdf'))
    if not files or not args.cache.is_dir():
        raise ValueError('Expected PDF files and a cache directory')
    data, _ = sheet_agent.ingest({args.workbook.name: args.workbook.read_bytes()}, [])
    sid = os.urandom(16).hex()
    with app.workspace(sid) as (state, _):
        sources.install(state, data, args.workbook.name)
    # Cache hits use the dual-reader path. Investigation always uses local rules.
    investigate = agent.investigate

    def offline_agent(run, token, pending, raw, issue, model=False):
        return investigate(run, token, pending, raw, issue, model=False)

    failures = 0
    with patch.object(agent, 'investigate', offline_agent), patch.object(reader, 'model', cached_model(args.cache)):
        for index, pdf in enumerate(files, 1):
            raw = pdf.read_bytes()
            cached = (args.cache / (hashlib.sha256(raw).hexdigest() + '.ai')).is_file()
            with app.workspace(sid) as (state, query):
                rid = intake.create(sid, state, query, pdf.name, raw)
            with patch.object(app, 'gemini_enabled', return_value=cached):
                app.process(sid, rid, 1)
            with app.workspace(sid) as (state, _):
                if state['posted'] or state.get('applied'):
                    raise RuntimeError('Unexpected posting')
                result = summary(index, cached, state['runs'][rid])
            print(json.dumps(result), flush=True)
            failures += result['status'] in ('Failed', 'Processing')
    return int(bool(failures))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('workbook', 'pdfs', 'cache'):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    sys.addaudithook(block_network)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
    if sys.flags.no_site:
        import site
        sys.path.extend(site.getsitepackages([str(Path(sys.executable).parents[1])]))
    with tempfile.TemporaryDirectory() as tmp:
        allowed = ('PATH', 'SYSTEMROOT', 'WINDIR', 'TEMP', 'TMP', 'TESSDATA_PREFIX')
        env = {key: os.environ[key] for key in allowed if key in os.environ}
        env.update(AP_TESTING='1', AP_DB=str(Path(tmp) / 'replay.sqlite'), OCR_ONLY='1',
                   SESSION_SECRET=os.urandom(32).hex(), OTEL_SDK_DISABLED='true',
                   AP_REQUIRE_HUMAN_APPROVAL='1')
        with patch.dict(os.environ, env, clear=True):
            return replay(args)


if __name__ == '__main__':
    sys.exit(main())
