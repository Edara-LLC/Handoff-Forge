"""Check the receipt-bound startup and its isolation from the original run."""
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]/'src'))

from handoffforge.providers import openrouter
from prototype import experiment as shared
from prototype.reliability_route_check import catalog, recursive


def document(status, **changes):
    route = {'tag': openrouter.ROUTE, 'provider_name': openrouter.PROVIDER, 'model_id': openrouter.MODEL,
             'status': status, 'pricing': {'prompt': '0.00000071', 'completion': '0.00000071'},
             'context_length': 128000, 'max_completion_tokens': 115200,
             'supported_parameters': ['structured_outputs', 'response_format', 'max_tokens', 'top_p', 'temperature']}
    return {'data': {'endpoints': [{**route, **changes}]}}


class StartupTests(unittest.TestCase):
    def test_only_the_exact_status_exception_is_added(self):
        with self.assertRaises(ValueError):
            catalog.validate(document(-2))
        self.assertTrue(catalog.validate(document(-2), permit_degraded=True)['status_exception_applied'])
        self.assertFalse(catalog.validate(document(0), permit_degraded=True)['status_exception_applied'])
        for status in (-5, -1, False, '-2'):
            with self.subTest(status=status), self.assertRaises(ValueError):
                catalog.validate(document(status), permit_degraded=True)
        for changes in ({'provider_name': 'Other'}, {'tag': 'coreweave/other'}, {'model_id': 'other/model'},
                        {'supported_parameters': []}, {'pricing': {'prompt': '0.000001', 'completion': '0.000001'}}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                catalog.validate(document(-2, **changes), permit_degraded=True)

    def test_new_freeze_shares_experimental_controls_and_keeps_original_unused(self):
        before = recursive.original.preflight(recursive.original.EXPERIMENT)
        parent_path = recursive.original.EXPERIMENT/'frozen-private.json'
        parent = shared.read_json(parent_path)
        with patch.object(recursive.engine.controller, 'test_receipt', return_value='fixture'):
            prepared = recursive.frozen_for(recursive.EXPERIMENT)
        differences = {key for key in prepared if prepared[key] != parent.get(key)}
        self.assertEqual(differences, {'experiment', 'sources', 'test_receipt_sha256', 'startup_policy'})
        self.assertEqual(before, recursive.original.preflight(recursive.original.EXPERIMENT))
        self.assertEqual(parent, shared.read_json(parent_path))

    def test_startup_records_the_receipt_bound_exception(self):
        route = catalog.validate(document(-2), permit_degraded=True)
        with (TemporaryDirectory(dir=recursive.REVIEW) as folder,
              patch.object(recursive, 'EXPERIMENT', Path(folder)),
              patch.object(catalog, 'fetch', return_value=route) as fetch):
            self.assertEqual(recursive.engine.openrouter.get_catalog_route(), route)
            fetch.assert_called_once_with(permit_degraded=True)
            check = shared.read_json(Path(folder)/'provider-startup.json')
            self.assertEqual(check['startup_policy'], recursive.verified_smoke())
            self.assertTrue(check['observed']['status_exception_applied'])
        self.assertIs(recursive.original.openrouter, openrouter)
        with self.assertRaises(ValueError):
            openrouter.validate_catalog(document(-2))

    def test_new_execution_fingerprint_is_required_before_startup(self):
        with (patch.object(recursive, 'preflight', return_value={'fingerprint': 'new-frozen'}),
              patch.object(recursive.engine, 'execute', return_value={'status': 'mocked'}) as run):
            with self.assertRaisesRegex(ValueError, 'Exact corrected reliability'):
                recursive.execute(recursive.ORIGINAL_FINGERPRINT)
            run.assert_not_called()
            self.assertEqual(recursive.execute('new-frozen'), {'status': 'mocked'})
            run.assert_called_once_with(recursive.EXPERIMENT, 'new-frozen')


if __name__ == '__main__':
    unittest.main()
