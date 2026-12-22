import datetime as dt
import unittest
from unittest.mock import patch

import pandas as pd
import spread


class CacheTests(unittest.TestCase):
    def test_minutes(self):
        for code, last, now, expected in [
            ('SH88', '14:50', '14:59', True),
            ('SH88', '14:50', '15:00', False),
            ('SH88', '15:00', '16:33', True),
            ('TA2703', '15:00', '21:10', False),
            ('T88', '15:00', '15:16', False),
            ('T88', '15:15', '15:16', True),
            ('UR88', '10:10', '10:15', False),
            ('SP88', '11:30', '12:00', True),
            ('SP88', '21:10', '21:20', False),
        ]:
            with self.subTest(code=code, last=last, now=now):
                self.assertEqual(spread._minute_cache_current(
                    code, '10m', pd.Timestamp('2026-12-22 ' + last),
                    pd.Timestamp('2026-12-22 ' + now)), expected)

    def test_today(self):
        day = dt.date.today()
        frame = pd.DataFrame({'close': [1]}, index=[pd.Timestamp(day) + pd.Timedelta(hours=15)])
        date = day.strftime('%Y%m%d')
        with patch.object(spread, '_load_cache', return_value=frame), \
                patch.object(spread, '_append_tail', return_value=frame) as append, \
                patch.object(spread, '_download', side_effect=AssertionError), \
                patch.object(spread.dt, 'datetime', wraps=dt.datetime) as clock:
            clock.now.return_value = frame.index[-1] + pd.Timedelta(hours=1)
            for _ in range(2):
                self.assertIs(spread._ensure_data('SH88', '10m', date, date), frame)
            append.assert_not_called()
            frame.index -= pd.Timedelta(minutes=10)
            spread._ensure_data('SH88', '10m', date, date)
            append.assert_called_once()
