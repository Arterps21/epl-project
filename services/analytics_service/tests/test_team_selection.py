"""Regression tests for case-insensitive team analytics."""
import unittest
from unittest.mock import patch

from app import analytics, cache


class FakeResponse:
    def __init__(self, value):
        self.value = value

    def raise_for_status(self):
        pass

    def json(self):
        return self.value


class FakeClient:
    def __init__(self, matches):
        self.matches = matches

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def get(self, url, params):
        if url.endswith('/matches') and not url.endswith('/weather/matches'):
            return FakeResponse(self.matches)
        return FakeResponse([{'match_id': 'home', 'is_rain': True},
                             {'match_id': 'away', 'is_rain': False}])


class TeamSelectionTests(unittest.TestCase):
    def test_cache_key_is_case_insensitive_but_separates_teams(self):
        self.assertEqual(cache.result_key(' Liverpool ', '2017/18'),
                         cache.result_key('lIVERPOOL', '2017/18'))
        self.assertNotEqual(cache.result_key('Arsenal', '2017/18'),
                            cache.result_key('Liverpool', '2017/18'))

    def test_case_insensitive_home_and_away_team(self):
        matches = [
            {'match_id': 'home', 'home_team': 'Liverpool', 'away_team': 'Arsenal',
             'home_goals': 4, 'away_goals': 0, 'home_xg': 2.4, 'away_xg': 0.3},
            {'match_id': 'away', 'home_team': 'Arsenal', 'away_team': 'Liverpool',
             'home_goals': 1, 'away_goals': 3, 'home_xg': 0.7, 'away_xg': 1.8},
        ]
        with patch.object(analytics.httpx, 'Client', return_value=FakeClient(matches)):
            result = analytics.calculate_team_weather('liverpool', '2017/18')
        self.assertEqual(result['team'], 'Liverpool')
        self.assertEqual(result['rain']['avg_goals'], 4)
        self.assertEqual(result['rain']['avg_xg'], 2.4)
        self.assertEqual(result['dry']['avg_goals'], 3)
        self.assertEqual(result['dry']['avg_xg'], 1.8)

    def test_missing_matches_preserves_existing_error_contract(self):
        with patch.object(analytics.httpx, 'Client', return_value=FakeClient([])):
            with self.assertRaisesRegex(ValueError, 'No matches found'):
                analytics.calculate_team_weather('unknown', '2017/18')

    def test_rejects_a_match_without_requested_team(self):
        matches = [{'match_id': 'home', 'home_team': 'Arsenal', 'away_team': 'Chelsea'}]
        with patch.object(analytics.httpx, 'Client', return_value=FakeClient(matches)):
            with self.assertRaisesRegex(ValueError, 'does not contain requested team'):
                analytics.calculate_team_weather('Liverpool', '2017/18')


if __name__ == '__main__':
    unittest.main()
