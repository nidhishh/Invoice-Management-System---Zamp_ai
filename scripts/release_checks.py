"""Offline CLI runner for the 6 release regression checks.

Runtime readiness evidence stays inside src/zamp_ap/release_checks.py; this script
only boots the unittest runner against tests/ for release verification.
"""
import sys
import unittest
from pathlib import Path

# Resolve repo root and ensure both <repo>/src and <repo> (for tests/) are importable.
ROOT = Path(__file__).resolve().parent.parent
for entry in (str(ROOT / 'src'), str(ROOT)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

if __name__ == '__main__':
    # Offline release checks exercise HTTP routes with temporary storage.
    # Live Google and PostgreSQL evidence remains separate in scripts/verify_live.py.
    suite = unittest.defaultTestLoader.loadTestsFromNames([
        'tests.test_flow.WorkerFlow',
        'tests.test_flow.Flow.test_legacy_upload_missing_mail',
        'tests.test_integrations.Integration.test_live_model_request_contract',
        'tests.test_integrations.Integration.test_hosted_checklist',
    ])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(0 if result.wasSuccessful() and not result.skipped else 1)
