from unittest import TestCase
from continuous_runtime import _timed_pipeline


class PipelineTimingTests(TestCase):
    def invoke(self, action):
        events = []
        times = iter((100.0, 101.625))
        with _timed_pipeline(lambda event, **meta: events.append((event, meta)),
                             'post_drive_publish', clock=lambda: next(times)):
            action()
        return events

    def test_tracks_phase_elapsed_without_content(self):
        self.assertEqual(self.invoke(lambda: None), [('pipeline_phase_finished',
            {'phase': 'post_drive_publish', 'elapsed_ms': 1625, 'status': 'ok'})])

    def test_preserves_exception_and_omits_error_text(self):
        events = []
        error = ValueError('private driver detail')
        times = iter((10.0, 10.25))
        with self.assertRaises(ValueError) as raised:
            with _timed_pipeline(lambda _, **fields: events.append(fields),
                                 'comment_maintenance', clock=lambda: next(times)):
                raise error
        self.assertIs(raised.exception, error)
        self.assertEqual(events, [{'phase': 'comment_maintenance', 'elapsed_ms': 250,
                                  'status': 'error', 'error_type': 'ValueError'}])
