import unittest
import threading
from tempfile import TemporaryDirectory
from pathlib import Path
from unittest.mock import Mock, patch
from types import SimpleNamespace as Obj
from fastapi.testclient import TestClient
import server


class Routes(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        policy = Path(temp.name) / "policy.json"
        policy.write_text('{"grants":{"token:a":["vpn"]}}')
        rag = object.__new__(server.LabRAGService)
        rag.sqlite = Mock()
        rag.sqlite.get_all_documents.return_value = {"1":{"project":"vpn"}, "2":{"project":"gpu"}}
        rag.sqlite.list_distinct_filters.return_value = {"projects":["vpn","gpu"]}
        rag.config = Obj(enable_query_rewrite=False)
        rag.analyzer = Mock()
        rag.analyzer.analyze.side_effect = lambda query, explicit_filters, **kw: Obj(
            original_query=query, filters=explicit_filters.copy(), matched_terms=[], search_queries=[query])
        rag.searcher = Mock()
        rag.searcher.search.return_value = []
        self.rag = rag
        for target in (patch.object(server.settings, "access_policy", policy),
                       patch.object(server, "state", Obj(lock=threading.Lock(), rag=rag)),
                       patch.dict(server.app.dependency_overrides, {
                           server.require_user: lambda: Obj(username="a", auth_method="token")})):
            target.start()
            self.addCleanup(target.stop)
        self.client = TestClient(server.app)
        self.addCleanup(self.client.close)

    def test_lists(self):
        self.assertEqual(self.client.get("/v1/documents").json()["count"], 1)
        self.assertNotIn("/gpu", self.client.get("/v1/models").text)

    def test_retrieve(self):
        result = self.client.post("/v1/retrieve", json={"query":"x"})
        self.assertTrue(result.json()["refused"])
        self.assertEqual(self.rag.searcher.search.call_args.kwargs["filters"]["project"], ["vpn"])

    def test_deny(self):
        r = self.client.post("/v1/retrieve", json={"query":"x","project":"gpu"})
        self.assertEqual(r.status_code, 403)
        self.rag.searcher.search.assert_not_called()

    def test_chat(self):
        for stream in [True, False]:
            r = self.client.post("/v1/chat/completions", json={
                "messages":[{"role":"user","content":"VPN"}],"stream":stream})
            self.assertEqual(r.status_code, 200)
            self.assertIn("[DONE]" if stream else "授權文件", r.text)
