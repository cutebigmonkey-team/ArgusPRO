import unittest
from unittest.mock import patch

import server
from test_instagram_public import CARD, POST, PROFILE, STAMP, page, request, serving


class SyncRetentionTest(unittest.TestCase):
    def test_many_sync_runs_do_not_create_inaccessible_datasets(self):
        with patch.object(server, '_RUNS', {}), patch.object(server, '_DATASETS', {}):
            with patch.object(server, '_fetch', side_effect=serving((page(CARD), PROFILE))) as fetch:
                body = {'startUrls': [PROFILE], 'includeComments': True}
                for _ in range(30):
                    code, response = request('do_POST', '/v2/acts/argus-instagram-public/run-sync-get-dataset-items', body)
                    self.assertEqual(code, 201)
                    self.assertEqual(response[0]['url'], POST)
                    self.assertEqual(response[0]['timestamp'], STAMP)
                    self.assertEqual(response[0]['comments'][0]['id'], '123')
                self.assertEqual([call.args[0] for call in fetch.call_args_list].count(PROFILE), 30)
                self.assertEqual(server._RUNS, {})
                self.assertEqual(server._DATASETS, {})
                code, run = request('do_POST', '/v2/acts/argus-instagram-public/runs', body)
                self.assertEqual(code, 201)
                ds = run['data']['defaultDatasetId']
                self.assertEqual(request('do_GET','/v2/datasets/' + ds + '/items'), (200, server._DATASETS[ds]))
