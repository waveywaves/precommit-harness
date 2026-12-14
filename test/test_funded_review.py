import importlib.util
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch
from urllib.error import HTTPError


spec = importlib.util.spec_from_file_location("funded", Path(__file__).resolve().parents[1] / "pilot/funded-review.py")
funded = importlib.util.module_from_spec(spec)
spec.loader.exec_module(funded)


class FundedReviewTest(unittest.TestCase):
    def test_deferred_then_funded_then_duplicate(self):
        sha, repo = "a" * 40, "example/project"
        pr = {"state": "open", "draft": False, "head": {"sha": sha, "repo": {"full_name": repo}},
              "user": {"login": "author"}, "labels": []}
        comments, balance, strict = [], 0, None

        def api(url, _, method="GET", data=None):
            if "/pulls/" in url:
                return pr
            if url.endswith("/key"):
                return {"data": {"limit_remaining": balance}}
            if url.endswith("/endpoints/zdr"):
                return {"data": [{"model_id": funded.MODEL, "tag": funded.ENDPOINT,
                                  "provider_name": "Fireworks", "safety_retention": strict}]}
            if "comments?" in url:
                return comments
            if method == "POST" and url.endswith("/labels"):
                pr["labels"] = [{"name": data["labels"][0]}]
            elif method == "DELETE":
                pr["labels"] = []
            elif method == "POST" and url.endswith("/comments"):
                comments.append({**data, "user": {"login": "github-actions[bot]"}})
            else:
                self.fail((url, method))

        env = {"GITHUB_REPOSITORY": repo, "PR_NUMBER": "42", "HEAD_SHA": sha,
               "BASE_SHA": "b" * 40, "OPENROUTER_API_KEY": "fixture", "GH_TOKEN": "fixture",
               "PACKET": json.dumps({"schema": "harness-pr-evidence/v1", "head": sha, "base": "b" * 40})}
        with patch.dict(os.environ, env), patch.object(funded, "api", side_effect=api), \
                patch.object(funded, "infer", side_effect=[None, "Useful explanation"]) as model:
            self.assertIn("Deferred", funded.main())
            model.assert_not_called()
            balance = None  # Uncapped inference key; account can still reject it.
            for strict in (None, True, "false"):
                self.assertIn("Skipped", funded.main())
            model.assert_not_called()
            strict = False
            self.assertIn("Deferred", funded.main())
            self.assertEqual(pr["labels"], [{"name": funded.PENDING}])
            self.assertEqual(comments, [])
            self.assertIn("Published", funded.main())
            self.assertEqual(pr["labels"], [])
            self.assertIn("Useful explanation", comments[0]["body"])
            self.assertIn("Already reviewed", funded.main())
            self.assertEqual((model.call_count, len(comments)), (2, 1))

    def test_wire_payload_omits_code_and_requires_private_provider(self):
        group = {"within": 1, "total": 2}
        packet = {"eligibleChangedTsFiles": 3, "private": "secret-sentinel",
                  "nestingScore": {"deepAt": 3, **dict.fromkeys(("matchedHead", "matchedBase", "unmatchedHead"), group)},
                  "nestingFindings": [{"path": "secret-sentinel.ts", "line": 42, "name": "secret-sentinel",
                                       "before": None, "after": 3}]}
        with patch.object(funded, "api", return_value={"choices": [
                {"finish_reason": "stop", "message": {"content": "Check finding 1."}}]}) as wire:
            posted = funded.infer(packet, "fixture")
            url, _, method, payload = wire.call_args.args
            self.assertEqual(wire.call_args.kwargs["timeout"], 240)
            self.assertEqual((url, method), ("https://openrouter.ai/api/v1/chat/completions", "POST"))
            self.assertEqual(payload["provider"], {"only": ["fireworks/spot/flex"], "allow_fallbacks": False,
                                                  "zdr": True, "data_collection": "deny"})
            self.assertNotIn("secret-sentinel", json.dumps(payload))
            self.assertIn("secret-sentinel.ts:42", posted)
        for status in (401, 402):
            with patch.object(funded, "api", side_effect=HTTPError("", status, "", {}, None)):
                if status == 402:
                    self.assertIsNone(funded.infer(packet, "fixture"))
                else:
                    with self.assertRaises(HTTPError):
                        funded.infer(packet, "fixture")
