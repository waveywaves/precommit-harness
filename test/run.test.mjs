import assert from "node:assert/strict";
import test from "node:test";

import { buildProviderEnvironment } from "../src/run.mjs";
import { classifyReview, parseReviewEvents, shouldFail } from "../src/review.mjs";

test("parses Pi JSONL and applies the configured threshold", () => {
	const event = {
		type: "tool_execution_end",
		toolName: "report_review",
		isError: false,
		result: {
			details: {
				summary: "One architectural issue found.",
				findings: [
					{
						severity: "warning",
						confidence: "high",
						category: "architecture",
						title: "Layer boundary bypassed",
						path: "src/api/orders.ts",
						line: 12,
						evidence: "The API module imports persistence directly.",
						recommendation: "Call the service layer instead.",
					},
				],
			},
		},
	};

	const review = parseReviewEvents(`${JSON.stringify({ type: "agent_start" })}\n${JSON.stringify(event)}\n`);
	assert.equal(classifyReview(review), "warn");
	assert.equal(shouldFail("warn", "never"), false);
	assert.equal(shouldFail("warn", "warning"), true);
	assert.equal(review.findings[0]?.path, "src/api/orders.ts");
});

test("maps the OpenRouter secret without forwarding the Action input name", () => {
	const environment = buildProviderEnvironment(
		"openrouter/anthropic/claude-sonnet-4.6",
		"test-openrouter-key",
		{ INPUT_OPENROUTER_API_KEY: "test-openrouter-key", PATH: "/usr/bin" },
	);

	assert.equal(environment.OPENROUTER_API_KEY, "test-openrouter-key");
	assert.equal(environment.INPUT_OPENROUTER_API_KEY, undefined);
	assert.throws(
		() => buildProviderEnvironment("openrouter/anthropic/claude-sonnet-4.6", "", {}),
		/OpenRouter models require/,
	);
});
