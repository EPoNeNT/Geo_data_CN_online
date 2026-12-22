import json
import os
from base64 import urlsafe_b64encode
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import requests

from geocaching_auth_state import CookieStateStore
from runtime_utils import create_geocaching_session


class PremiumCookieStateTests(unittest.TestCase):
    def setUp(self):
        root = Path(".runtime/auth-test-tmp").resolve()
        root.mkdir(parents=True, exist_ok=True)
        directory = tempfile.TemporaryDirectory(dir=root)
        self.addCleanup(directory.cleanup)
        self.premium = Path(directory.name) / "premium.enc"
        self.ordinary = Path(directory.name) / "nonpremium.enc"
        self.seed = "gspkauth=initial-ticket"
        self.key = urlsafe_b64encode(b"a" * 32)
        self.expires = int(time.time()) + 3600
        environment = patch.dict(os.environ, {
            "GEOCACHING_COOKIE_STATE_KEY": self.key.decode(),
            "GEOCACHING_COOKIE_STATE_FILE": str(self.ordinary),
            "GEOCACHING_PREMIUM_COOKIE_STATE_FILE": str(self.premium),
        })
        environment.start()
        self.addCleanup(environment.stop)

    def test_premium_loads_server_renewal_without_changing_ordinary_state(self):
        ordinary_store = CookieStateStore(self.ordinary, self.key, self.seed)
        ordinary_store.save("ordinary-renewed", self.expires)

        def serve_renewal(session, method, url, **kwargs):
            self.assertEqual(session.cookies.get("gspkauth"), "initial-ticket")
            response = requests.Response()
            response.url = url
            response.status_code = 200
            response._content = b'{"isAuthenticated":true}'
            for jar in (session.cookies, response.cookies):
                jar.set("gspkauth", "premium-renewed", domain=".geocaching.com", path="/",
                        secure=True, expires=self.expires)
            return response

        with patch.object(requests.Session, "request", serve_renewal):
            with create_geocaching_session(self.seed, profile="premium") as session:
                session.get("https://www.geocaching.com/")
        self.assertNotIn(b"premium-renewed", self.premium.read_bytes())
        with create_geocaching_session(self.seed, profile="premium") as second:
            self.assertEqual(second.auth_state_source, "cache")
            self.assertEqual(second.cookies.get("gspkauth"), "premium-renewed")
        with create_geocaching_session("gspkauth=new-seed", profile="premium") as updated:
            self.assertEqual(updated.auth_state_source, "configured_cookie")
            self.assertEqual(updated.cookies.get("gspkauth"), "new-seed")
        self.assertEqual(ordinary_store.load()["value"], "ordinary-renewed")

    def test_legacy_ordinary_state_cannot_be_used_as_premium_state(self):
        store = CookieStateStore(self.ordinary, self.key, self.seed)
        store.save("legacy-renewed", self.expires)
        payload = json.loads(store._cipher.decrypt(self.ordinary.read_bytes()))
        payload.pop("profile")
        legacy = store._cipher.encrypt(json.dumps(payload).encode())
        self.ordinary.write_bytes(legacy)
        self.premium.write_bytes(legacy)

        with create_geocaching_session(self.seed, profile="premium") as premium:
            self.assertEqual(premium.auth_state_source, "configured_cookie")
        with create_geocaching_session(self.seed, profile="nonpremium") as ordinary:
            self.assertEqual(ordinary.auth_state_source, "cache")
            self.assertEqual(ordinary.cookies.get("gspkauth"), "legacy-renewed")
