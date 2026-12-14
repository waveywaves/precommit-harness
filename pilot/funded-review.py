"""Explain numeric evidence on a private provider route; attach PR locations only on GitHub."""

import json
import os
import html
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, Request, build_opener

PENDING = "glm-budget-pending"
MODEL = "z-ai/glm-5.3-flash"
ENDPOINT = "fireworks/spot/flex"


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def api(url, key, method="GET", data=None, *, timeout=30):
    headers = {"Content-Type": "application/json", "User-Agent": "harness-funded-review"}
    if key:
        headers["Authorization"] = "Bearer " + key
    req = Request(url, method=method, headers=headers,
                  data=None if data is None else json.dumps(data).encode())
    with build_opener(NoRedirect()).open(req, timeout=timeout) as response:
        raw = response.read()
        return json.loads(raw) if raw else None


def eligible(pr, repo, sha):
    return (pr["state"] == "open" and not pr["draft"] and pr["head"]["sha"] == sha
            and (pr["head"]["repo"] or {}).get("full_name") == repo
            and pr["user"]["login"] != "dependabot[bot]")


def private_route():
    rows = api("https://openrouter.ai/api/v1/endpoints/zdr", None)["data"]
    return any(r.get("model_id") == MODEL and r.get("tag") == ENDPOINT
               and r.get("provider_name") == "Fireworks" and r.get("safety_retention") is False for r in rows)


def count(value):
    if type(value) is not int or not 0 <= value <= 2**53 - 1:
        raise ValueError("Invalid measurement; nothing sent")
    return value


def infer(packet, key):
    # Build an allowlist, not a redacted copy: future packet fields are private by default.
    score = packet["nestingScore"]
    metrics = {k: {c: count(score[k][c]) for c in ("within", "total")}
               for k in ("matchedBase", "matchedHead", "unmatchedHead")}
    metrics["depth_limit_exclusive"] = count(score["deepAt"])
    metrics["eligible_files"] = count(packet["eligibleChangedTsFiles"])
    metrics["findings"] = [{"before": None if f["before"] is None else count(f["before"]),
                            "after": count(f["after"])} for f in packet["nestingFindings"][:3]]
    request = {"model": MODEL, "provider": {"only": [ENDPOINT], "allow_fallbacks": False,
               "zdr": True, "data_collection": "deny"}, "max_tokens": 2048,
               "messages": [{"role": "system", "content": "Explain these code nesting measurements in a brief PR comment. "
                             "Compare the same changed functions before and after. Zero total means not scored. "
                             "Number any supplied findings in order. You have not seen the code: do not infer bugs, "
                             "intent, file names or causes. Do not recommend unnecessary refactoring."},
                            {"role": "user", "content": json.dumps(metrics, separators=(",", ":"))}]}
    try:
        # Flex inference can queue before the first response byte. Do not retry
        # a timeout here: the provider may already have processed the request.
        answer = api("https://openrouter.ai/api/v1/chat/completions", key, "POST", request, timeout=240)
    except HTTPError as error:
        if error.code == 402:
            return None
        raise
    choice = answer["choices"][0]
    content = choice["message"]["content"]
    if choice["finish_reason"] != "stop" or not isinstance(content, str) or not content.strip():
        raise ValueError("Incomplete GLM explanation; nothing posted")
    lines = [content.strip()]
    for i, f in enumerate(packet["nestingFindings"][:3], 1):
        lines.append(f"{i}. <code>{html.escape(f['path'])}:{count(f['line'])}</code> · <code>{html.escape(f['name'])}</code>")
    return "\n\n".join(lines)


def main():
    repo = os.environ["GITHUB_REPOSITORY"]
    number = int(os.environ["PR_NUMBER"])
    packet = json.loads(os.environ["PACKET"])
    sha = os.environ["HEAD_SHA"]
    if packet["schema"] != "harness-pr-evidence/v1" or packet["head"] != sha or packet["base"] != os.environ["BASE_SHA"]:
        raise ValueError("Evidence revision mismatch")
    token = os.environ["GH_TOKEN"]
    root = f"https://api.github.com/repos/{repo}"
    issue = f"{root}/issues/{number}"
    def current():
        return api(f"{root}/pulls/{number}", token)
    pr = current()
    if not eligible(pr, repo, sha):
        return "Skipped: obsolete or ineligible PR"
    labels = {x["name"] for x in pr["labels"]}
    def clear_pending():
        if PENDING in labels:
            api(issue + "/labels/" + quote(PENDING), token, "DELETE")
    marker = f"<!-- wiza-glm-review:v1:{sha} -->"
    page = 1
    while True:
        comments = api(f"{issue}/comments?per_page=100&page={page}", token)
        if any(c["user"]["login"] == "github-actions[bot]" and c["body"].startswith(marker + "\n") for c in comments):
            clear_pending()
            return "Already reviewed this head; no model call"
        if len(comments) < 100:
            break
        page += 1
    key = os.environ["OPENROUTER_API_KEY"]
    if not key:
        raise ValueError("OPENROUTER_API_KEY is not configured")
    try:
        remaining = api("https://openrouter.ai/api/v1/key", key)["data"]["limit_remaining"]
    except HTTPError as error:
        if error.code != 402:
            raise
        remaining = 0
    # null = no per-key limit, NOT an unlimited funded account. Inference can still return 402.
    content = None
    if remaining is None or remaining > 0:
        if not private_route():
            return "Skipped: approved strict-ZDR endpoint not verified; no model call"
        content = infer(packet, key)
    if not eligible(current(), repo, sha):
        return "Skipped: PR changed during review"
    if content is None:
        if PENDING not in labels:
            api(issue + "/labels", token, "POST", {"labels": [PENDING]})
        return "Deferred for OpenRouter credit; no GLM comment posted. Scheduled retry pending."
    api(issue + "/comments", token, "POST", {"body": f"{marker}\n### GLM review · `{sha[:12]}`\n\n{content}"})
    clear_pending()
    return "Published GLM review for " + sha[:12]


if __name__ == "__main__":
    print(main())
