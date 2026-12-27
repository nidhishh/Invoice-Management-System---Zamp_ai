"""Explicit live checks. Never substitute local results for provider results."""
import os, sys, subprocess
from pathlib import Path
from dotenv import load_dotenv

# Resolve repo root so .env, samples/, src/, and scripts/ all work from scripts/.
ROOT = Path(__file__).resolve().parent.parent
for entry in (str(ROOT / 'src'), str(ROOT / 'scripts'), str(ROOT)):
    if entry not in sys.path:
        sys.path.insert(0, entry)
load_dotenv(ROOT/'.env',interpolate=False)

def vision():
    from zamp_ap import reader
    import evaluate
    if not os.getenv('GEMINI_API_KEY'): raise RuntimeError('GEMINI_API_KEY missing')
    if not reader.find_tesseract(): raise RuntimeError('Tesseract missing')
    if os.getenv('OCR_ONLY')=='1': raise RuntimeError('OCR_ONLY is enabled')
    for name,expected,rows in [('42','47200',2),('45-unfamiliar','14160',1),('46-scan','9440',1)]:
        raw=(ROOT/f'samples/INV-{name}.pdf').read_bytes()
        result=reader.verify(reader.model(raw,1), reader.independent(raw))
        _,mismatches=evaluate.score(next(c for c in evaluate.cases if c[0]==name),result)
        if mismatches: raise RuntimeError(f'{name} mismatched fields {mismatches}')
        evidence=result['evidence']
        missing=[k for k,v in evidence.items() if not (v['verified'] and v['box'])
                 and not (name.startswith('45') and k=='1.po' and not v['value'])]
        if missing or result['count']!=rows or result['components'] or evidence['invoice']['value']!='INV-'+name[:2] or reader.Decimal(evidence['gross']['value'])!=reader.Decimal(expected):
            raise RuntimeError(f'{name} needs review. Unverified fields {missing}')
        print(f'{name} verified with Gemini and independent evidence')

    # A known mixed-document bundle must be held even when both pages have evidence.
    import io
    from pypdf import PdfWriter
    combined=PdfWriter()
    for name in ('42','46-scan'): combined.append(str(ROOT/f'samples/INV-{name}.pdf'))
    stream=io.BytesIO()
    combined.write(stream)
    raw=stream.getvalue()
    result=reader.verify(reader.model(raw,2),reader.independent(raw))
    if not result['components']: raise RuntimeError('Mixed invoices were not flagged')
    print('Mixed digital and scanned invoices held for review')

def postgres():
    url=os.getenv('AP_TEST_DATABASE_URL')
    if not url or url==os.getenv('DATABASE_URL'): raise RuntimeError('Set AP_TEST_DATABASE_URL to a separate test database')
    import psycopg
    with psycopg.connect(url,connect_timeout=8) as db:
        if any(db.execute("SELECT to_regclass('spaces'),to_regclass('documents')").fetchone()):
            raise RuntimeError('Use an empty disposable test database')
    env=dict(os.environ,AP_RUN_PG_TESTS='1')
    # Use tests.* dotted paths after moving tests into tests/.
    subprocess.run([sys.executable,'-m','unittest','-v','tests.test_flow.Flow.test_end_to_end','tests.test_flow.Flow.test_contention',
        'tests.test_flow.Flow.test_concurrent','tests.test_flow.Flow.test_rollback','tests.test_integrations.Integration.test_email_correction',
        'tests.test_integrations.Integration.test_advance_post_and_replay','tests.test_integrations.Integration.test_inbox_to_posting','tests.test_integrations.Integration.test_advance_fixture_rolls_back','tests.test_integrations.Integration.test_hosted_checklist','tests.test_integrations.Integration.test_preloaded_gmail'],check=True,env=env,cwd=str(ROOT))

if __name__=='__main__':
    failed=False
    for name,fn in [('Gemini',vision),('PostgreSQL',postgres)]:
        try:
            fn()
            print(name,'PASS')
        except Exception as exc:
            failed=True
            print(name,'UNVERIFIED',str(exc) if isinstance(exc,RuntimeError) else type(exc).__name__)
    sys.exit(int(failed))

