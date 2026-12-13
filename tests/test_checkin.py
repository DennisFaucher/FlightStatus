import unittest

import alerts
import checkin


class CheckinPolicyTests(unittest.TestCase):
    def test_uses_operating_carrier_and_icao_alias(self):
        rule = checkin.policy_for(
            {"operator_icao": "RYR", "ident_iata": "BA123"}
        )
        self.assertEqual(rule.carrier_code, "FR")
        self.assertEqual(rule.hours_before, 72)

    def test_variable_windows_use_the_standard_no_seat_window(self):
        self.assertEqual(checkin.policy_for({"operator_iata": "FR"}).hours_before, 72)
        self.assertEqual(checkin.policy_for({"operator_iata": "W6"}).hours_before, 24)

    def test_lufthansa_group_carriers_keep_their_own_windows(self):
        self.assertEqual(checkin.policy_for({"operator_iata": "LH"}).hours_before, 30)
        self.assertEqual(checkin.policy_for({"operator_iata": "OS"}).hours_before, 47)
        self.assertEqual(checkin.policy_for({"operator_iata": "LX"}).hours_before, 24)

    def test_europe_and_transatlantic_air_lingus_windows(self):
        europe = checkin.policy_for({
            "operator_iata": "EI",
            "origin": {"country": "GB"},
            "destination": {"country": "IE"},
        })
        transatlantic = checkin.policy_for({
            "operator_iata": "EI",
            "origin": {"country": "US"},
            "destination": {"country": "IE"},
        })
        self.assertEqual(europe.hours_before, 48)
        self.assertEqual(transatlantic.hours_before, 24)

    def test_us_exceptions_are_applied(self):
        self.assertEqual(
            checkin.policy_for({
                "operator_iata": "KL",
                "origin": {"country": "NL"},
                "destination": {"country": "US"},
            }).hours_before,
            24,
        )
        self.assertEqual(
            checkin.policy_for({
                "operator_iata": "AY",
                "origin": {"country": "FI"},
                "destination": {"country": "US"},
            }).hours_before,
            24,
        )

    def test_unknown_operating_carrier_uses_fallback_not_marketing_carrier(self):
        rule = checkin.policy_for({
            "operator_iata": "ZZ",
            "ident_iata": "BA123",
        })
        self.assertEqual(rule.carrier_code, "ZZ")
        self.assertEqual(rule.hours_before, 24)
        self.assertFalse(rule.url)

    def test_policy_windows_render_as_days(self):
        self.assertEqual(checkin.format_window(24), "1 day")
        self.assertEqual(checkin.format_window(72), "3 days")
        self.assertEqual(checkin.format_window(30 * 24), "30 days")

    def test_reminder_email_includes_window_caveat_and_carrier_link(self):
        rule = checkin.policy_for({"operator_iata": "FR"})
        subject, text, html = alerts.render_checkin_reminder(
            {"ident": "FR123", "date": "2026-12-20"},
            {
                "ident": "FR123",
                "origin": {"iata": "DUB", "timezone": "Europe/Dublin"},
                "destination": {"iata": "STN"},
                "scheduled_out": "2026-12-20T09:00:00+00:00",
            },
            rule,
            "2026-12-17T09:00:00+00:00",
        )
        self.assertIn("Check-in opens", subject)
        self.assertIn("3 days before departure", text)
        self.assertIn("reserved seat can open check-in 60 days ahead", text)
        self.assertIn("ryanair.com", html)


if __name__ == "__main__":
    unittest.main()
