import importlib.util
import json
import os
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch


spec = importlib.util.spec_from_file_location("funded", Path(__file__).resolve().parents[1] / "pilot/funded-review.py")
funded = importlib.util.module_from_spec(spec)
spec.loader.exec_module(funded)


class FundedReviewTest(unittest.TestCase):
    def test_deferred_then_funded_then_duplicate(self):
        sha, repo = "a" * 40, "example/project"
        pr = {"state": "open", "draft": False, "head": {"sha": sha, "repo": {"full_name": repo}},
              "user": {"login": "author"}, "labels": []}
        comments, balance = [], 0

        def api(url, _, method="GET", data=None):
            if "/pulls/" in url:
                return pr
            if url.endswith("/key"):
                return {"data": {"limit_remaining": balance}}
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

        env = {"STRICT_ZDR": "true", "GITHUB_REPOSITORY": repo, "PR_NUMBER": "42", "HEAD_SHA": sha,
               "BASE_SHA": "b" * 40, "OPENROUTER_API_KEY": "fixture", "GH_TOKEN": "fixture",
               "PACKET": json.dumps({"schema": "harness-pr-evidence/v1", "head": sha, "base": "b" * 40})}
        with patch.dict(os.environ, env), patch.object(funded, "api", side_effect=api), \
                patch.object(funded, "infer", side_effect=[None, "Useful explanation"]) as model:
            self.assertIn("Deferred", funded.main())
            model.assert_not_called()
            balance = None  # Uncapped inference key; account can still reject it.
            self.assertIn("Deferred", funded.main())
            self.assertEqual(pr["labels"], [{"name": funded.PENDING}])
            self.assertEqual(comments, [])
            self.assertIn("Published", funded.main())
            self.assertEqual(pr["labels"], [])
            self.assertIn("Useful explanation", comments[0]["body"])
            self.assertIn("Already reviewed", funded.main())
            self.assertEqual((model.call_count, len(comments)), (2, 1))

    def test_only_billing_errors_defer(self):
        with patch.dict(os.environ, {"GH_TOKEN": "fixture"}):
            for code in [402, 401]:
                log = f'Error during LLM inference: litellm.APIError: OpenrouterException - {{"error":{{"code":{code}}}}}'
                result = subprocess.CompletedProcess([], 1, b"", log.encode())
                with patch.object(subprocess, "run", return_value=result):
                    if code == 402:
                        self.assertIsNone(funded.infer("x/y", 42, {}, "fixture"))
                    else:
                        with self.assertRaises(RuntimeError):
                            funded.infer("x/y", 42, {}, "fixture")
