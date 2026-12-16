import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as Obj
from unittest.mock import Mock
from src.access_policy import Scope, Denied, guarded_answer, self_profile


class GatewayTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "acl.json"
        self.path.write_text('{"grants":{"token:a":["gpu","vpn"]}}')
        self.user = Obj(username="a", auth_method="token")
        self.scope = Scope(self.path, self.user, "test")
        self.rag = Mock()
        self.doc = Obj(parent_id="p", project="gpu", doc_id="d")
        self.rag.retrieve.return_value = None, [self.doc], None

    def test_allowed(self):
        self.assertEqual(self.scope.select(None), ["gpu", "vpn"])
        self.assertEqual(self.scope.select("vpn"), ["vpn"])

    def test_forbidden(self):
        with self.assertRaises(Denied):
            self.scope.select("other")

    def test_no_grant(self):
        self.user.auth_method = "service_key"
        with self.assertRaises(Denied):
            Scope(self.path, self.user, "test").select(None)

    def test_revoked(self):
        self.path.write_text('{"grants":{}}')
        with self.assertRaises(Denied):
            self.scope.check()

    def test_wrong_parent(self):
        with self.assertRaises(Denied):
            self.scope.validate([self.doc], ["vpn"], "parents")

    def test_no_evidence(self):
        self.rag.retrieve.return_value = None, [], "empty"
        guarded_answer(self.rag, "GPU access?", {}, self.scope, str)
        self.assertEqual(self.rag.retrieve.call_count, 2)
        self.rag.generator.generate.assert_not_called()

    def test_output(self):
        self.rag.generator.generate.return_value = "test@example.org"
        self.assertNotIn("@", guarded_answer(self.rag, "GPU", {}, self.scope, str))
        self.assertNotIn("@", self.path.with_suffix(".audit.jsonl").read_text())

    def test_profile(self):
        store = self.path.parent / "profile.json"
        store.write_text(json.dumps({"token:a":{"department":"A","private":"x"},
                                     "token:b":{"department":"B"}}))
        self.assertEqual(self_profile(self.scope, store), {"department":"A"})

    def test_missing(self):
        self.path.unlink()
        with self.assertRaises(OSError):
            self.scope.check()
