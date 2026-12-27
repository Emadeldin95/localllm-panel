import unittest
from unittest.mock import Mock, patch
from urllib.request import Request

import localllm_panel as panel


class SetupTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(panel.CFG, {'ollama': panel.DEFAULT_OLLAMA_URL}))
        self.enterContext(patch.object(panel, '_install_state', {'phase': 'idle'}))

    def test_install_requires_explicit_confirmation(self):
        with patch.object(panel.threading, 'Thread') as worker:
            for value in (False, None, 'true', 1):
                with self.assertRaisesRegex(panel.PanelError, 'Confirm'):
                    panel.act_ollama_install({'confirm': value})
        worker.assert_not_called()

    def test_install_is_single_flight_and_skips_an_existing_installation(self):
        with patch.object(panel.os, 'name', 'nt'), patch.object(panel, 'ollama_up_now', return_value=False), \
             patch.object(panel, 'ollama_launcher', side_effect=[['existing'], None, None]), \
             patch.object(panel.threading, 'Thread') as worker:
            with self.assertRaisesRegex(panel.PanelError, 'already available'):
                panel.act_ollama_install({'confirm': True})
            self.assertTrue(panel.act_ollama_install({'confirm': True})['ok'])
            with self.assertRaisesRegex(panel.PanelError, 'already in progress'):
                panel.act_ollama_install({'confirm': True})
        worker.assert_called_once_with(target=panel.run_windows_installer, daemon=True)

    def test_rejects_nonofficial_or_nonhttps_installer_redirects(self):
        redirect = panel.InstallerRedirect()
        for target in ('http://ollama.com/file', 'https://another.example/file', 'https://ollama.com@another.example/file'):
            with self.subTest(target=target), self.assertRaisesRegex(panel.PanelError, 'outside'):
                redirect.redirect_request(Request(panel.WINDOWS_INSTALLER), None, 302, '', {}, target)

    def test_only_a_verified_installer_is_launched(self):
        with patch.object(panel, 'download_windows_installer'), \
             patch.object(panel, 'verify_windows_installer', side_effect=panel.PanelError('bad signature')), \
             patch.object(panel.subprocess, 'Popen') as launch:
            panel.run_windows_installer()
        launch.assert_not_called()
        self.assertEqual(panel.install_state(), {'phase': 'error', 'message': 'bad signature'})

    def test_interactive_installer_only_runs_after_verification(self):
        calls = Mock()
        calls.launch.return_value.wait.return_value = 0
        with patch.object(panel, 'download_windows_installer', calls.download), \
             patch.object(panel, 'verify_windows_installer', calls.verify), \
             patch.object(panel, 'ollama_up_now', return_value=False), \
             patch.object(panel, 'ollama_launcher', return_value=None), \
             patch.object(panel.subprocess, 'Popen', calls.launch):
            panel.run_windows_installer()
        self.assertEqual([call[0] for call in calls.mock_calls], ['download', 'verify', 'launch', 'launch().wait'])
        self.assertEqual(len(calls.launch.call_args.args[0]), 1)
        self.assertEqual(panel.install_state()['phase'], 'finished')

    def test_connection_rejects_invalid_url_without_probing(self):
        with patch.object(panel, 'oll') as probe:
            for url in ('file:///tmp/test', 'http://user:pass@localhost:11434', 'http://localhost:11434/api', 'http://localhost:0'):
                with self.subTest(url=url), self.assertRaises(panel.PanelError):
                    panel.act_ollama_connection({'url': url})
        probe.assert_not_called()

    def test_connection_only_saves_a_verified_endpoint_without_active_downloads(self):
        with patch.object(panel.threading.Thread, 'start'), patch.object(panel, 'save_json') as save, \
             patch.object(panel, 'oll', return_value=(200, {'version': '0.40.26'})) as probe:
            downloads = panel.Downloads(restore=False)
            with patch.object(panel, 'DOWNLOADS', downloads):
                downloads.add('tiny')
                with self.assertRaisesRegex(panel.PanelError, 'active downloads'):
                    panel.act_ollama_connection({'url': 'http://127.0.0.1:11435/'})
                self.assertEqual(panel.CFG['ollama'], panel.DEFAULT_OLLAMA_URL)
                downloads.cancel(1)
                self.assertTrue(panel.act_ollama_connection({'url': 'http://127.0.0.1:11435/'})['ok'])
        self.assertEqual(panel.CFG['ollama'], 'http://127.0.0.1:11435')
        probe.assert_called_with('GET', '/api/version', timeout=4, endpoint='http://127.0.0.1:11435')
        save.assert_called_with('connection.json', {'url': 'http://127.0.0.1:11435'})

    def test_disconnected_status_distinguishes_missing_stopped_and_custom_servers(self):
        with patch.object(panel.os, 'name', 'nt'), patch.object(panel, 'DOWNLOADS') as queue, \
             patch.object(panel, 'guard_state', return_value={'active': False}), \
             patch.object(panel, 'gpu_info', return_value={}), patch.object(panel, 'noprune_state', return_value={}), \
             patch.object(panel, 'oll', side_effect=panel.OllamaDown('test')), \
             patch.object(panel, 'ollama_launcher', side_effect=[None, (['test'], 'test'), (['test'], 'test')]):
            queue.snapshot.return_value = []
            missing = panel.status()['ollama']
            stopped = panel.status()['ollama']
            panel.CFG['ollama'] = 'http://127.0.0.1:11435'
            custom = panel.status()['ollama']
        self.assertTrue(missing['can_install'])
        self.assertTrue(stopped['can_start'])
        self.assertFalse(stopped['can_install'])
        self.assertTrue(custom['custom'])
        self.assertFalse(custom['can_start'] or custom['can_install'])
