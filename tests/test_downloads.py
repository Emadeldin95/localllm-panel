import http.client
import io
import threading
import unittest
from unittest.mock import patch

import localllm_panel as panel


class DownloadsTests(unittest.TestCase):
    def setUp(self):
        self.save = self.enterContext(patch.object(panel, 'save_json'))
        self.enterContext(patch.object(panel, 'log_activity'))
        self.enterContext(patch.object(threading.Thread, 'start'))
        self.queue = panel.Downloads(restore=False)

    def test_snapshot_keeps_all_active_jobs_and_recent_history(self):
        active = self.queue.add('active:1')
        for i in range(25):
            finished = self.queue.add(f'finished:{i}')
            finished.status = 'done'
        queued = [self.queue.add(f'queued:{i}').id for i in range(24)]
        snapshot = self.queue.snapshot()
        self.assertEqual([j['id'] for j in snapshot if j['status'] == 'queued'], [active.id, *queued])
        self.assertEqual(sum(j['status'] == 'done' for j in snapshot), 20)

    def test_default_tag_and_case_cannot_be_queued_twice(self):
        first = self.queue.add('Tiny')
        with self.assertRaisesRegex(panel.PanelError, 'already queued'):
            self.queue.add('tiny:latest')
        self.queue.cancel(first.id)
        self.assertEqual(self.queue.add('tiny:latest').status, 'queued')

    def test_restore_keeps_retry_budget_and_deadline(self):
        stored = {'jobs': [
            {'model': 'tiny', 'status': 'queued', 'failures': 2, 'not_before': 1040},
            {'model': 'legacy', 'status': 'running'},
        ]}
        with patch.object(panel, 'load_json', return_value=stored), patch.object(panel.time, 'time', return_value=1000):
            jobs = panel.Downloads().snapshot()
        self.assertEqual((jobs[0]['failures'], jobs[0]['retry_in_s']), (2, 40))
        self.assertEqual((jobs[1]['status'], jobs[1]['failures']), ('queued', 0))

    def test_cancellation_is_removed_from_restart_queue(self):
        job = self.queue.add('tiny')
        job.status = 'running'
        job.resp = io.BytesIO()
        with patch.object(panel.threading, 'Thread') as thread:
            self.queue.cancel(job.id)
        thread.assert_called_once_with(target=panel.close_pull_stream, args=(job.resp,), daemon=True)
        thread.return_value.start.assert_called_once_with()
        self.assertFalse(job.resp.closed)
        self.assertTrue(self.queue.snapshot()[0]['cancel_requested'])
        self.save.assert_called_with('downloads.json', {'jobs': [], 'history': []})

    def test_completed_and_failed_jobs_survive_restart_without_rerunning(self):
        completed = self.queue.add('tiny')
        completed.status = 'done'
        completed.finished = 1024
        completed.layers['weights'] = {'total': 20, 'completed': 20}
        failed = self.queue.add('other')
        failed.status = 'error'
        failed.message = 'manifest not found'
        self.queue.add('tiny:latest')
        payload = self.save.call_args.args[1]
        with patch.object(panel, 'load_json', return_value=payload):
            jobs = panel.Downloads().snapshot()
        self.assertEqual([(j['model'], j['status']) for j in jobs],
                         [('tiny', 'done'), ('other', 'error'), ('tiny:latest', 'queued')])
        self.assertEqual((jobs[0]['finished'], jobs[0]['total'], jobs[0]['completed']), (1024, 20, 20))
        self.assertEqual(jobs[1]['message'], 'manifest not found')

    def test_pull_stream_tracks_progress_and_ignores_non_object_lines(self):
        job = self.queue.add('tiny')
        job.status = 'running'
        stream = io.BytesIO(b'[]\n{"digest":"sha256:layer","total":9,"completed":20}\n{"status":"success"}\n')
        with patch.object(panel, 'oll_stream', return_value=stream), patch.object(panel, 'record_digest') as record:
            self.queue._run(job)
        self.assertEqual((job.status, job.progress()), ('done', 9))
        record.assert_called_once_with('tiny', 'sha256:layer')

    def test_truncated_http_stream_is_retryable(self):
        job = self.queue.add('tiny')
        job.status = 'running'

        class TruncatedStream:
            def __iter__(self):
                raise http.client.IncompleteRead(b'', 3)

            def close(self):
                pass

        with patch.object(panel, 'oll_stream', return_value=TruncatedStream()):
            self.queue._run(job)
        self.assertEqual(job.status, 'error')
        self.assertTrue(job.retryable)
