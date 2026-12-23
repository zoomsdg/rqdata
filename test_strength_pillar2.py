import io
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

import pandas as pd
import strength


def bars(changes):
    index = pd.date_range('2026-12-21 09:00', periods=len(changes) + 1, freq='30min')
    close = pd.Series([100] + changes, index=index).cumsum()
    return pd.DataFrame(dict(close=close, high=close + 1, bar_start=index))


class PillarTests(unittest.TestCase):
    def test_download_period(self):
        parser = strength.build_parser()
        for mode in ('--pillar', '--pillar2'):
            args = [mode, '化工', '--freq', '30m']
            self.assertEqual(parser.parse_args(args).download, '5m')
            self.assertEqual(parser.parse_args(args + ['--download', '10m']).download, '10m')

    def test_pair(self):
        for sign in (1, -1):
            data = bars([sign * x for x in [0, -3, 1, -2, 5, -1, 0, 3]])
            hit, = strength.find_big_bars(data, 4, 1, 'opposite', pair=True)
            self.assertEqual((hit['first_body'], hit['body']), (5 * sign, 3 * sign))
            self.assertEqual(len(strength.find_big_bars(data, 3, 1, 'opposite')), 1)

    def test_window_anchored_to_latest(self):
        data = bars([0, -3, 1, -2, 5, -1, 0, 3, 0])
        self.assertFalse(strength.find_big_bars(data, 4, 2, 'opposite', pair=True))

    def test_exclusions(self):
        for tail in ([5, -1, 0, 2], [5, -1, 2], [5, -6],
                     [3, -1, 3], [5, 3, 0]):
            data = bars([-3, 1, -2] + tail)
            self.assertFalse(strength.find_big_bars(data, 3, 1, 'opposite', pair=True), tail)

    def test_mid(self):
        data = bars([1, -2, 1, -10, 1, 1])
        self.assertEqual(len(strength.find_big_bars(data.iloc[:-2], 3, 1)), 1)
        self.assertFalse(strength.find_big_bars(data.iloc[:-1], 3, 1, mid=2))
        self.assertEqual(len(strength.find_big_bars(data.iloc[:-1], 3, 1, mid=1)), 1)
        data.iloc[-1, data.columns.get_loc('high')] = 95
        self.assertEqual(len(strength.find_big_bars(data, 3, 1, mid=2)), 1)
        for high in (96, float('nan')):
            data.iloc[-2, data.columns.get_loc('high')] = high
            self.assertFalse(strength.find_big_bars(data, 3, 1, mid=2))

    def test_pair_mid_only_after_second(self):
        data = bars([0, 0, 0, 3, -1, 2, -5, 1, 0, -4, 1, 0])
        data.iloc[8, data.columns.get_loc('high')] = 110
        hit, = strength.find_big_bars(data, 6, 1, 'opposite', pair=True, mid=2)
        self.assertEqual(hit['i'], 10)
        self.assertFalse(strength.find_big_bars(data, 5, 1, 'opposite', pair=True, mid=2))
        data.iloc[-1, data.columns.get_loc('high')] = 110
        self.assertFalse(strength.find_big_bars(data, 6, 1, 'opposite', pair=True, mid=2))

    def test_cli(self):
        data = bars([0, -3, 1, -2, 5, -1, 0, 3])
        for vs in ('', '--vs opposite', '--vs --opposite'):
            out = io.StringIO()
            with patch.object(strength, '_load_merged', return_value=data), \
                    patch.object(strength, '_load_sent', return_value={}), redirect_stdout(out):
                strength.main(('--pillar2 ru --freq 30m --window 4 --recent 1 --no-mail ' + vs).split())
            self.assertIn('[双大K线涨]', out.getvalue())
