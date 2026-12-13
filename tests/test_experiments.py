import pytest
from ir4cad.experiments import select_ids, wilson, digest, analytic_inputs, ROOT
from ir4cad.experiment_report import describe, property_pass, failure_category
from ir4cad.schema import CADDocument
from ir4cad.io import read_json


def test_sampling_is_fixed_disjoint_and_not_based_on_success():
    split = {'test': ['0000/00000001','0100/100000001','0000/00000002','0101/100001500'],
             'validation': ['0001/00001000','0102/100003000']}
    a, n = select_ids(split, 'test', 'manual', 1, 20261207)
    assert n == 2 and a == select_ids(split, 'test', 'manual', 1, 20261207)[0]
    assert all(int(x.split('/')[0]) >= 100 for x in a)
    assert not set(a) & set(select_ids(split, 'validation', 'manual', 1, 20261207)[0])
    with pytest.raises(ValueError):
        select_ids(split, 'test', 'manual', 3, 42)


def test_wilson_keeps_uncertainty_at_extremes():
    assert wilson(0, 10)[1] > .2
    assert wilson(10, 10)[0] < .8
    assert wilson(5, 10)[0] < .5 < wilson(5, 10)[1]
    assert wilson(0, 0) is None
    with pytest.raises(ValueError):
        wilson(11, 10)


def test_fingerprint_canonical_and_sensitive():
    assert digest({'a': 1, 'b': 2}) == digest({'b': 2, 'a': 1})
    assert digest({'a': 1}) != digest({'a': 2})


def test_analytic_suite_contains_independent_expectations(tmp_path):
    samples = analytic_inputs(tmp_path)
    assert len(samples) == 26
    transformed = [r for r in samples if r['id'].startswith('block_s')]
    assert len(transformed) == 18
    for r in transformed:
        doc = CADDocument.load(ROOT / r['sequence']['path'])
        assert doc.source['expected']['volume'] > 0


def test_report_statistics_and_strict_missing_metric():
    assert describe([1, 2, 3])['median'] == 2
    assert describe([])['n'] == 0
    assert not property_pass(None, {'volume_relative_error': 1e-6})
    assert not property_pass({'valid': True, 'solid_count_match': True}, {'volume_relative_error': 1e-6})
    assert failure_category('', {'reason': 'only explicit OffsetLimit', 'source_command': 'Ext'}) == 'unsupported_feature_limits'


def test_reference_failure_is_not_claimed_as_evaluated(tmp_path, monkeypatch):
    import ir4cad.pipeline as mod
    def fake_backend(doc, backend, output, **kwargs):
        return {'backend': backend, 'status': 'ok', 'geometry': {'valid': True}, 'stl': 'missing.stl'}
    monkeypatch.setattr(mod, 'run_backend', fake_backend)
    summary = mod.pipeline(ROOT / 'examples/block.ir.json', tmp_path, reference='not_a_reference.stl', seed=7)
    assert summary['status'] == 'ok'
    assert not summary['ground_truth_evaluated']
    assert summary['evaluation_errors'][0]['type'] == 'external_reference'
    assert read_json(tmp_path / 'summary.json')['settings']['seed'] == 7
