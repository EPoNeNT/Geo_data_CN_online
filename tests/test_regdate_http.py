import unittest

import requests

import crawl_user_regdates as regdates


class FakeResponse:
    def __init__(self, body="", status_code=200, url="https://www.geocaching.com/seek/nearest.aspx"):
        self.status_code = status_code
        self.url = url
        self.closed = False
        self.body = body.encode("utf-8") if isinstance(body, str) else body

    def iter_content(self, chunk_size=8192):
        yield self.body

    def close(self):
        self.closed = True


class FakeSession:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = []
        self.responses = []

    def get(self, url, timeout, stream):
        self.calls.append((url, timeout, stream))
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        self.responses.append(outcome)
        return outcome


class RegdateHttpTests(unittest.TestCase):
    def test_find_count_distinguishes_unknown_and_explicit_zero(self):
        self.assertIsNone(regdates.parse_find_count("<div>profile-stats no count</div>"))
        self.assertEqual(regdates.parse_find_count('<div class="profile-stats">0 finds</div>'), 0)
        self.assertEqual(regdates.parse_find_count('<div class="profile-stats">1,234 finds</div>'), 1234)

    def test_first_find_country_maps_us_state_and_closes_response(self):
        response = FakeResponse('<span class="small">by X | GC123 | California</span>')
        session = FakeSession([response])
        result = regdates.fetch_first_find_country(session, "A+B", 7)
        self.assertEqual(result, "United States")
        self.assertTrue(response.closed)
        self.assertIn("ul=A%252BB", session.calls[0][0])

    def test_private_is_returned_only_for_explicit_private_page(self):
        response = FakeResponse("<div>This content is private</div>")
        session = FakeSession([response])
        self.assertEqual(regdates.fetch_first_find_country(session, "user", 5), "private")
        self.assertTrue(response.closed)

    def test_unknown_page_and_transient_error_retry(self):
        unknown = FakeResponse("unrecognized page")
        good = FakeResponse('<span class="small">by X | GC123 | Texas</span>')
        session = FakeSession([unknown, requests.Timeout("temporary"), good])
        result = regdates.fetch_first_find_country(session, "user", 5, max_retries=3)
        self.assertEqual(result, "United States")
        self.assertEqual(len(session.calls), 3)
        self.assertTrue(unknown.closed)
        self.assertTrue(good.closed)

    def test_login_page_raises_without_retry(self):
        response = FakeResponse("login", url="https://www.geocaching.com/account/signin")
        session = FakeSession([response])
        with self.assertRaises(regdates.RegistrationAuthError):
            regdates.fetch_first_find_country(session, "user", 5, max_retries=3)
        self.assertEqual(len(session.calls), 1)
        self.assertTrue(response.closed)

    def test_http_retry_then_success(self):
        session = FakeSession([FakeResponse(status_code=503),
                               FakeResponse('<span class="small">by X | GC123 | Osaka, Japan</span>')])
        self.assertEqual(regdates.fetch_first_find_country(session, "user", 5), "Japan")
        self.assertTrue(all(r.closed for r in session.responses))

    def test_throttle_does_not_trigger_immediate_retry(self):
        session = FakeSession([FakeResponse(status_code=429)])
        self.assertIsNone(regdates.fetch_first_find_country(session, "user", 5))
        self.assertEqual(len(session.calls), 1)


if __name__ == "__main__":
    unittest.main()
