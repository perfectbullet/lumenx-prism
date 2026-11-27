import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location('telestyle_analysis', Path(__file__).resolve().parents[1] / 'scripts' / 'analyze_telestyle_evaluation.py')
analysis = importlib.util.module_from_spec(spec); spec.loader.exec_module(analysis)


def test_batch_filter_retains_failed_and_rejected_without_mixing_old_parameters():
    def row(batch, status, review):
        return {'job': {'request': {'context': {'batch': batch}}, 'status': status, 'quality_status': review}}
    good = row(analysis.BATCH, 'succeeded', 'accepted')
    rejected = row(analysis.BATCH, 'succeeded', 'rejected')
    failed = row(analysis.BATCH, 'failed', 'pending_review')
    old = row('old', 'succeeded', 'accepted')
    assert analysis.select_batch([good, old, rejected, failed]) == [good, rejected, failed]
