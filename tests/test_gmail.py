import base64
import threading
import tempfile
import unittest
from contextlib import nullcontext
from types import SimpleNamespace as Obj
from unittest.mock import patch, Mock
from pathlib import Path
from urllib.parse import urlparse, parse_qs
from fastapi import FastAPI
from fastapi.testclient import TestClient
from src import gmail as g


@unittest.skipUnless(g.os.name == "nt", "Windows DPAPI")
class MailTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.vault = Path(tmp.name) / "config"
        patcher = patch.object(g, "vault", return_value=self.vault)
        patcher.start()
        self.addCleanup(patcher.stop)
        app = FastAPI()
        self.user = Obj(username="demo", role="admin", auth_method="token")
        self.rag = Mock()
        self.rag.config.max_context_tokens = 4000
        self.rag.generator.generate.return_value = "ok"
        g.install_mail(
            app,
            Obj(lock=threading.Lock(), rag=self.rag),
            lambda: self.user,
            lambda *args: nullcontext(),
        )
        self.c = TestClient(
            app,
            base_url=g.ORIGIN,
            client=("127.0.0.1", 1234),
            headers={"Authorization": "Bearer A"},
        )
        self.addCleanup(self.c.close)
        self.c.post(
            "/v1/mail/client",
            json={
                "web": {
                    "client_id": "demo.apps.googleusercontent.com",
                    "client_secret": "test-only",
                    "redirect_uris": [g.REDIRECT],
                }
            },
        ).raise_for_status()
        assert b"test-only" not in self.vault.read_bytes()

    def start(self):
        query = parse_qs(urlparse(self.c.post("/v1/mail/start").json()["url"]).query)
        self.assertEqual(query["scope"], [g.SCOPE])
        return query["state"][0]

    def test_auth(self):
        self.start()
        self.assertEqual(
            self.c.post("/v1/mail/finish", json={"state": "bad", "code": "fake"}).status_code, 400
        )
        self.assertEqual(self.c.post("/v1/mail/search", json={}).status_code, 409)
        self.user.auth_method = "service_key"
        self.assertEqual(self.c.get("/v1/mail/status").status_code, 403)

    @patch.object(g, "google")
    def test_flow(self, remote):
        encoded = base64.urlsafe_b64encode(
            b"<style>bad</style><p>Demo</p><script>bad</script>"
        ).decode()
        msg = {"payload": {"mimeType": "text/html", "body": {"data": encoded}}}
        remote.side_effect = [
            dict(access_token="tmp", expires_in=3600, scope=g.SCOPE),
            {"messages": [{"id": "ab"}]},
            {"payload": {"headers": [{"name": "Subject", "value": "test"}]}},
            msg,
            msg,
            {},
        ]
        self.c.post(
            "/v1/mail/finish", json={"code": "test", "state": self.start()}
        ).raise_for_status()
        self.assertFalse(
            self.c.get("/v1/mail/status", headers={"Authorization": "Bearer B"}).json()["connected"]
        )
        self.assertEqual(
            self.c.post("/v1/mail/search", json={}).json()["items"][0]["subject"], "test"
        )
        self.assertEqual(self.c.post("/v1/mail/read", json={"id": "ab"}).json()["body"], "Demo")
        self.rag.generator.generate.assert_not_called()
        self.assertEqual(
            self.c.post("/v1/mail/ask", json={"ids": ["ab"], "question": "q"}).json()["answer"],
            "ok",
        )
        self.c.post("/v1/mail/disconnect").raise_for_status()
        self.assertFalse(self.c.get("/v1/mail/status").json()["connected"])
