from datetime import datetime, timezone
import unittest
from unittest.mock import patch

from app import scheduling as plans


class TaskScheduleTests(unittest.TestCase):
    clock = '2026-10-14T01:00:00+00:00'

    def test_daily_weekly_and_cron_share_preview_and_latest_semantics(self):
        for kind, config in [('daily', {'time':'09:00'}), ('weekly', {'time':'09:00','weekdays':[3]}), ('monthly', {'time':'09:00','day':14}), ('cron', {'expression':'0 9 * * WED'})]:
            result = plans.preview_plan_times(kind, config, '2026-10-14T00:59:00+00:00')
            self.assertEqual(result['times'][0], self.clock)
            self.assertEqual(len(result['times']), 5)
            self.assertEqual(plans.latest_slot(kind, config, datetime(2026,10,14,1,0,tzinfo=timezone.utc)), self.clock)

    def test_month_end_preview_and_latest_slot_share_calendar_boundaries(self):
        config = {'day': 'last', 'time': '09:00'}
        preview = plans.preview_plan_times('monthly', config, '2027-01-31T01:00:00+00:00')
        self.assertEqual(preview['trigger_config'], config)
        self.assertEqual(preview['times'], [f'2027-{date}T01:00:00+00:00'
            for date in ('02-28', '03-31', '04-30', '05-31', '06-30')])
        cases = [
            ('2027-03-01T00:00:00+00:00', '2027-02-28T01:00:00+00:00'),
            ('2028-03-01T00:00:00+00:00', '2028-02-29T01:00:00+00:00'),
            ('2027-02-28T01:00:00+00:00', '2027-02-28T01:00:00+00:00'),
            ('2027-02-28T00:59:59+00:00', '2027-01-31T01:00:00+00:00'),
            ('2027-01-01T00:00:00+00:00', '2026-12-31T01:00:00+00:00'),
        ]
        for now, expected in cases:
            with self.subTest(now=now):
                self.assertEqual(plans.latest_slot('monthly', config, now), expected)

    def test_monthly_previous_point_crosses_missing_month_and_year(self):
        self.assertEqual(plans.latest_slot('monthly', {'day':31,'time':'09:00'},
            '2027-03-01T00:00:00+00:00'), '2027-01-31T01:00:00+00:00')
        self.assertEqual(plans.latest_slot('monthly', {'day':1,'time':'09:00'},
            '2027-01-01T00:00:00+00:00'), '2026-12-01T01:00:00+00:00')

    def test_preview_captures_one_clock_baseline_when_after_is_omitted(self):
        with patch.object(plans, '_plan_time', wraps=plans._plan_time) as clock:
            result = plans.preview_plan_times('daily', {'time':'09:00'})
        self.assertEqual(sum(call.args == (None,) for call in clock.call_args_list), 1)
        self.assertGreater(result['times'][0], result['after'])
