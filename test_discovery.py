"""Exercise discovery offline without a remote login or a local credential store."""

import json
import sys
import unittest
from unittest.mock import MagicMock, patch

import discovery
import magaya
from test_magaya import PROFILE

LOGIN = "12345.person@magayacloud.com"
BASE = "https://demo.magayacloud.com"
GROUP = {"ok": True, "network_id": 12345, "group_name": BASE}
FEED = b'''<ResourceCollection xmlns="urn:sample"><Publisher><Resources>
<Resource Alias="Unrelated"><ResourceFile URL="other.rdp" FileExtension=".rdp"/></Resource>
<Resource Alias="ExpExpl"><HostingTerminalServers><HostingTerminalServer>
<ResourceFile URL="RDWeb/Feed/cpub-ExpExpl-example.rdp" FileExtension=".rdp"/>
</HostingTerminalServer></HostingTerminalServers></Resource>
</Resources></Publisher></ResourceCollection>'''


def response(body, status=200):
    mock = MagicMock()
    mock.__enter__.return_value = mock
    mock.status_code = status
    mock.iter_content.return_value = [body]
    return mock


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        requests, auth = MagicMock(), MagicMock()
        requests.exceptions.SSLError = ConnectionError
        modules = patch.dict(sys.modules, requests=requests, requests_ntlm=auth)
        modules.start()
        self.addCleanup(modules.stop)
        self.client = requests.Session.return_value.__enter__.return_value
        self.client.cookies.get.return_value = None
        self.client.post.return_value = response(b"sample-ticket-value")
        self.client.get.side_effect = [response(json.dumps(GROUP).encode()),
                                       response(FEED), response(PROFILE.encode("utf-16"))]

    def resolve(self):
        return discovery.discover(LOGIN, "demo", "chain.pem", magaya.parse_profile)

    def test_lookup_sign_in_and_profile(self):
        self.assertEqual(self.resolve(), magaya.parse_profile(PROFILE.encode()))
        self.assertFalse(self.client.trust_env)
        self.assertEqual(self.client.verify, "chain.pem")
        calls = self.client.get.call_args_list
        self.assertEqual(calls[0].args[0], discovery.LOOKUP + "?network_id=12345")
        self.assertEqual(self.client.post.call_count, 1)
        self.assertEqual(self.client.post.call_args.args[0], BASE + discovery.LOGIN)
        self.assertEqual(calls[1].args[0], BASE + discovery.FEED)
        self.assertEqual(calls[2].args[0], BASE + "/RDWeb/Feed/cpub-ExpExpl-example.rdp")
        self.assertEqual(calls[2].kwargs["headers"]["Cookie"], ".ASPXAUTH=sample-ticket-value")
        for call in [*calls, self.client.post.call_args]:
            self.assertFalse(call.kwargs["allow_redirects"])

    def test_invalid_username_or_host_never_authenticates(self):
        for login in ("name", "123.user@example.com", "123.a@magayacloud.com\n", "12/3.name@magayacloud.com"):
            with self.assertRaises(discovery.DiscoveryError):
                discovery.network_id(login)
        for group in ({"availability": False}, {"network_id": "9"},
                      {"group_name": "https://a.magayacloud.com.example"},
                      {"group_name": "https://www.example.com@a.magayacloud.com"},
                      {"group_name": "http://a.magayacloud.com"}, {"group_name": BASE + "/path"}):
            self.client.get.side_effect = [response(json.dumps(GROUP | group).encode())]
            with self.assertRaises(discovery.DiscoveryError):
                self.resolve()
        self.client.post.assert_not_called()

    def test_invalid_ticket_or_password_stops_after_one_login(self):
        for status, body in ((401, b""), (302, b""), (200, b"<html>Sign in</html>")):
            with self.subTest(status=status):
                self.client.reset_mock()
                self.client.get.side_effect = [response(json.dumps(GROUP).encode())]
                self.client.post.return_value = response(body, status)
                with self.assertRaises(discovery.DiscoveryError):
                    self.resolve()
                self.assertEqual(self.client.get.call_count, 1)
                self.assertEqual(self.client.post.call_count, 1)

    def test_cookie_and_bounded_response(self):
        self.client.cookies.get.return_value = "sample-cookie-value"
        self.client.post.return_value = response(b"", 302)
        self.resolve()
        self.assertEqual(self.client.get.call_args.kwargs["headers"]["Cookie"], ".ASPXAUTH=sample-cookie-value")
        with self.assertRaises(discovery.DiscoveryError):
            discovery.read_response(response(b"x" * 100), 99)

    def test_feed_cannot_redirect_or_switch_apps(self):
        for path in (b"//example.com/file", b"https://other.magayacloud.com/a", b"\\other", b""):
            with self.assertRaises(discovery.DiscoveryError):
                discovery.explorer_path(FEED.replace(b"RDWeb/Feed/cpub-ExpExpl-example.rdp", path))
        for xml in (b"<bad", FEED.replace(b"ExpExpl", b"Other"), FEED.replace(b"Unrelated", b"ExpExpl")):
            with self.assertRaises(discovery.DiscoveryError):
                discovery.explorer_path(xml)
        self.client.get.side_effect = [response(json.dumps(GROUP).encode()), response(FEED),
                                       response(PROFILE.replace("||ExpExpl", "||Other").encode())]
        with self.assertRaises(discovery.DiscoveryError):
            self.resolve()
