import unittest
from unittest.mock import patch
from urllib.error import URLError

import localllm_panel as panel


class MarketplaceTests(unittest.TestCase):
    def setUp(self):
        panel._market_cache.clear()

    def test_failure_is_retried_and_empty_search_is_success(self):
        with patch.object(panel, 'fetch_page', side_effect=[URLError('offline'), '<div data-result-count="0"></div>']):
            failed = panel.search_market('missing')
            empty = panel.search_market('missing')
        self.assertFalse(failed['ok'])
        self.assertEqual(failed['retry_after'], 0)
        self.assertTrue(empty['ok'])
        self.assertEqual(empty['results'], [])
        self.assertFalse(empty['stale'])

    def test_stale_result_survives_failure_then_recovers(self):
        page = '<li><a class="model" href="/library/llama"><h2>llama</h2></a></li>'
        with patch.object(panel.time, 'time', side_effect=[0, panel.MARKET_TTL + 1, panel.MARKET_TTL + 2, panel.MARKET_TTL + 2]), \
             patch.object(panel, 'fetch_page', side_effect=[page, URLError('offline'), page]):
            first = panel.market_library('popular')
            stale = panel.market_library('popular')
            fresh = panel.market_library('popular')
        self.assertEqual(first['results'][0]['name'], 'llama')
        self.assertTrue(stale['ok'])
        self.assertTrue(stale['stale'])
        self.assertTrue(stale['cached'])
        self.assertIn('offline', stale['message'])
        self.assertEqual(stale['results'], first['results'])
        self.assertFalse(fresh['stale'])
        self.assertFalse(fresh['cached'])

    def test_unparseable_response_does_not_replace_tags(self):
        tag_page = ('<div class="group px-4 py-3"><a href="/library/llama:latest" '
                    'class="group-hover:underline">latest</a></div>')
        with patch.object(panel.time, 'time', side_effect=[0, panel.MARKET_TTL + 1]), \
             patch.object(panel, 'fetch_page', side_effect=[tag_page, '<html>changed</html>']), \
             patch.object(panel, 'fits_gpu', return_value={'level': 'unknown'}):
            original = panel.market_tags('llama')
            stale = panel.market_tags('llama')
        self.assertTrue(stale['stale'])
        self.assertEqual(stale['tags'], original['tags'])
        self.assertIn('Could not parse', stale['message'])

    def test_cache_keys_are_independent(self):
        page = '<li><a href="/library/model"><h2>model</h2></a></li>'
        with patch.object(panel, 'fetch_page', side_effect=[page, URLError('offline')]):
            self.assertTrue(panel.market_library('popular')['ok'])
            self.assertFalse(panel.market_library('newest')['ok'])

    def test_explicit_refresh_bypasses_fresh_cache(self):
        page = '<li><a href="/library/model"><h2>model</h2></a></li>'
        with patch.object(panel, 'fetch_page', side_effect=[page, URLError('offline')]) as fetch:
            self.assertFalse(panel.market_library('popular')['cached'])
            self.assertFalse(panel.market_library('popular')['stale'])
            self.assertTrue(panel.market_library('popular', refresh=True)['stale'])
        self.assertEqual(fetch.call_count, 2)

    def test_tag_size_range_uses_upper_bound_and_identifies_cloud(self):
        page = (
            '<div class="group px-4 py-3"><a href="/library/gemma4:latest" '
            'class="group-hover:underline">latest</a><div class="hidden md:flex">'
            '<p class="col-span-2">6.6GB - 9.5GB</p><p class="col-span-2">128K</p></div></div>'
            '<div class="group px-4 py-3"><a href="/library/gemma4:cloud" '
            'class="group-hover:underline">cloud</a><p class="col-span-2">Low Usage</p></div>'
        )
        local, cloud = panel.parse_tags(page, 'gemma4')
        self.assertEqual((local['size'], local['size_bytes'], local['context']), ('6.6GB – 9.5GB', 9_500_000_000, '128K'))
        self.assertFalse(local['is_cloud'])
        self.assertIsNone(cloud['size_bytes'])
        self.assertTrue(cloud['is_cloud'])


if __name__ == '__main__':
    unittest.main()
