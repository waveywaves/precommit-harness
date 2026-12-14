const severityRanks = Object.freeze({
	notice: 0,
	warning: 1,
	error: 2,
});

export class HarnessError extends Error {
	constructor(message, exitCode = 2) {
		super(message);
		this.name = "HarnessError";
		this.exitCode = exitCode;
	}
}

function isRecord(value) {
	return typeof value === "object" && value !== null && !Array.isArray(value);
}

function parseFinding(value) {
	if (!isRecord(value)) {
		throw new HarnessError("Pi returned an invalid finding.");
	}

	const severity = value.severity;
	const confidence = value.confidence;
	const line = value.line;
	if (typeof severity !== "string" || !Object.hasOwn(severityRanks, severity)) {
		throw new HarnessError("Pi returned an unsupported finding severity.");
	}
	if (!["high", "medium", "low"].includes(confidence)) {
		throw new HarnessError("Pi returned an unsupported confidence.");
	}
	if (line !== undefined && (!Number.isSafeInteger(line) || line < 1)) {
		throw new HarnessError("Pi returned an invalid finding line.");
	}

	const requiredStrings = ["category", "title", "path", "evidence", "recommendation"];
	for (const field of requiredStrings) {
		if (typeof value[field] !== "string" || value[field].trim() === "") {
			throw new HarnessError(`Pi returned an invalid finding ${field}.`);
		}
	}

	return {
		severity,
		confidence,
		category: value.category,
		title: value.title,
		path: value.path,
		...(line === undefined ? {} : { line }),
		evidence: value.evidence,
		recommendation: value.recommendation,
	};
}

function parseReview(value) {
	if (
		!isRecord(value) ||
		typeof value.summary !== "string" ||
		value.summary.trim() === "" ||
		!Array.isArray(value.findings)
	) {
		throw new HarnessError("Pi returned an invalid review result.");
	}
	return {
		summary: value.summary,
		findings: value.findings.map(parseFinding),
	};
}

export function parseReviewEvents(output) {
	let review;
	for (const rawLine of output.split("\n")) {
		const line = rawLine.endsWith("\r") ? rawLine.slice(0, -1) : rawLine;
		if (line === "") {
			continue;
		}

		let event;
		try {
			event = JSON.parse(line);
		} catch (error) {
			if (error instanceof SyntaxError) {
				throw new HarnessError("Pi emitted malformed JSON.");
			}
			throw error;
		}

		if (
			isRecord(event) &&
			event.type === "tool_execution_end" &&
			event.toolName === "report_review" &&
			event.isError === false &&
			isRecord(event.result)
		) {
			review = parseReview(event.result.details);
		}
	}

	if (!review) {
		throw new HarnessError("Pi completed without calling report_review.");
	}
	return review;
}

export function classifyReview(review) {
	const highest = review.findings.reduce(
		(current, finding) => Math.max(current, severityRanks[finding.severity]),
		-1,
	);
	if (highest >= severityRanks.error) {
		return "fail";
	}
	if (highest >= severityRanks.warning) {
		return "warn";
	}
	return "pass";
}

export function shouldFail(decision, threshold) {
	switch (threshold) {
		case "never":
			return false;
		case "error":
			return decision === "fail";
		case "warning":
			return decision === "fail" || decision === "warn";
		default:
			throw new HarnessError("INPUT_FAIL_ON must be never, error, or warning.");
	}
}
