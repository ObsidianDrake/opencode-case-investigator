from html.parser import HTMLParser
from pathlib import Path
from unittest.mock import patch
from .fixture import ServiceFixture


class HomeAssets(HTMLParser):
    def __init__(self):
        super().__init__()
        self.paths = set()
        self.icons = set()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        for key in ("src", "href"):
            path = attrs.get(key) or ""
            if path.startswith("./assets/"):
                self.paths.add(path)
        if tag == "link" and "icon" in attrs.get("rel", "").lower().split():
            self.icons.add(attrs.get("href", ""))


class AuthTests(ServiceFixture):
    @patch("time.time")
    def test_login_idle_timeout(self, clock):
        clock.return_value = 1700000000
        self.user()
        with self.client.session_transaction(path=self.prefix + "/") as cookie:
            cookie.permanent = True
        for idle_hours in (2, 11):
            clock.return_value += idle_hours * 3600
            self.assertEqual(self.api("GET", "me").status_code, 200)
        clock.return_value += 11 * 3600
        probe = self.api("GET", "session-status")
        self.assertEqual(probe.json, {"id": 1})
        self.assertNotIn("Set-Cookie", probe.headers)
        listed = self.api("GET", "session-status?include=cases")
        self.assertEqual(listed.json, {"id": 1, "cases": []})
        self.assertNotIn("Set-Cookie", listed.headers)
        clock.return_value += 3601
        self.assertEqual(self.api("GET", "session-status").status_code, 401)
        self.assertEqual(self.api("GET", "me").status_code, 401)

    def test_home_assets(self):
        assets = HomeAssets()
        with self.client.get(self.prefix + "/") as page:
            self.assertEqual(page.status_code, 200)
            assets.feed(page.get_data(as_text=True))
        self.assertTrue(assets.icons, "Missing homepage favicon")
        self.assertLessEqual(assets.icons, assets.paths)
        self.assertTrue({".css", ".js"}.issubset({Path(path).suffix for path in assets.paths}))
        for path in assets.paths:
            with self.client.get(self.prefix + "/" + path[2:]) as response:
                self.assertEqual(response.status_code, 200, path)
                if path in assets.icons:
                    self.assertTrue(response.mimetype.startswith("image/"), path)

    def test_routes_and_roles(self):
        self.assertEqual(self.client.get(self.prefix).status_code,302)
        self.assertEqual(self.api("GET","cases").status_code,401)
        self.mapping()
        self.user()
        self.assertEqual(self.api("GET","programs").json,[{"name":"demo"}])
        self.assertEqual(self.api("DELETE","programs/demo").status_code,403)
        self.assertEqual(self.client.post(self.prefix+"/api/logout").status_code,403)

    @patch("investigator.upstream.remote")
    def test_login_returns_to_shared_case(self, remote):
        self.assertEqual(self.api("GET", "cases/42").status_code, 401)
        case_key = "ses_df8a123ABC"
        self.client.get(self.prefix + "/auth/login?case=" + case_key)
        with self.client.session_transaction(path=self.prefix+"/") as session:
            state = session["state"]
        remote.side_effect = [{"access_token":"test"}, {"id":2, "login":"bob", "email":"bob@internal.invalid"}]
        result = self.client.get(self.prefix+"/auth/callback", query_string={"code":"test", "state":state})
        self.assertEqual(result.location, self.prefix+"/?case=" + case_key)
        self.assertNotIn("reminders", self.api("GET", "me").json)
        self.assertEqual(self.api("GET", "me?include=feedback-reminders").json["reminders"], [])
        self.assertNotIn("reminders", self.api("GET", "me?include=feedback-reminders").json)

    @patch("investigator.upstream.remote")
    def test_external_denied_even_if_admin(self,remote):
        self.client.get(self.prefix+"/auth/login")
        with self.client.session_transaction(path=self.prefix+"/") as s:
            state = s["state"]
        remote.side_effect = [{"access_token":"test"},{"id":1,"login":"vendor","email":"demo_guest@internal.invalid","is_admin":True}]
        self.assertEqual(self.client.get(self.prefix+"/auth/callback",query_string=dict(code="code",state=state)).status_code,403)
