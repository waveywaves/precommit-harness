import { spawnSync } from "node:child_process";
import { appendFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

import { classifyReview, HarnessError, parseReviewEvents, shouldFail } from "./review.mjs";

function parsePositiveInteger(name, value) {
	const parsed = Number.parseInt(value, 10);
	if (!Number.isSafeInteger(parsed) || parsed <= 0) {
		throw new HarnessError(`${name} must be a positive integer.`);
	}
	return parsed;
}

function requireEnvironment(name) {
	const value = process.env[name]?.trim();
	if (!value) {
		throw new HarnessError(`${name} is required.`);
	}
	return value;
}

export function buildProviderEnvironment(model, inputOpenRouterApiKey, environment) {
	const providerEnvironment = { ...environment };
	delete providerEnvironment.INPUT_OPENROUTER_API_KEY;
	if (!model.startsWith("openrouter/")) {
		return providerEnvironment;
	}

	const apiKey = inputOpenRouterApiKey?.trim() || environment.OPENROUTER_API_KEY?.trim();
	if (!apiKey) {
		throw new HarnessError(
			"OpenRouter models require the openrouter-api-key input or OPENROUTER_API_KEY environment variable.",
		);
	}
	providerEnvironment.OPENROUTER_API_KEY = apiKey;
	return providerEnvironment;
}

function runGitDiff(base, head, maxBuffer) {
	const result = spawnSync("git", ["diff", "--find-renames", "--unified=80", `${base}...${head}`], {
		cwd: process.env.GITHUB_WORKSPACE ?? process.cwd(),
		encoding: "utf8",
		maxBuffer,
	});
	if (result.error) {
		throw new HarnessError(`Unable to run git diff: ${result.error.message}`);
	}
	if (result.status !== 0) {
		throw new HarnessError(result.stderr.trim() || "git diff failed.");
	}
	return result.stdout;
}

function runPi({ actionPath, diff, model, prompt, timeoutMilliseconds, maxBuffer, environment }) {
	const result = spawnSync(
		"pi",
		[
			"--mode",
			"json",
			"--no-session",
			"--no-extensions",
			"--no-skills",
			"--no-prompt-templates",
			"--no-context-files",
			"--no-approve",
			"--extension",
			join(actionPath, "src", "extension.ts"),
			"--tools",
			"read,grep,find,ls,report_review",
			"--model",
			model,
			prompt,
		],
		{
			cwd: process.env.GITHUB_WORKSPACE ?? process.cwd(),
			encoding: "utf8",
			env: {
				...environment,
				PI_SKIP_VERSION_CHECK: "1",
				PI_TELEMETRY: "0",
			},
			input: diff,
			maxBuffer,
			timeout: timeoutMilliseconds,
		},
	);

	if (result.stderr) {
		process.stderr.write(result.stderr);
	}
	if (result.error) {
		throw new HarnessError(`Unable to run Pi: ${result.error.message}`);
	}
	if (result.status !== 0) {
		throw new HarnessError(`Pi exited with status ${result.status}.`);
	}
	return result.stdout;
}

function writeOutput(name, value) {
	const outputPath = process.env.GITHUB_OUTPUT;
	if (outputPath) {
		appendFileSync(outputPath, `${name}=${value}\n`);
	}
}

function writeSummary(review, decision, base, head) {
	const summaryPath = process.env.GITHUB_STEP_SUMMARY;
	if (!summaryPath) {
		return;
	}

	const rows = review.findings.map((finding) => {
		const location = finding.line ? `${finding.path}:${finding.line}` : finding.path;
		return `| ${finding.severity} | ${escapeTableCell(location)} | ${escapeTableCell(finding.title)} | ${escapeTableCell(finding.recommendation)} |`;
	});
	const findings =
		rows.length === 0
			? "\nNo findings.\n"
			: `\n| Severity | Location | Finding | Recommendation |\n| --- | --- | --- | --- |\n${rows.join("\n")}\n`;

	appendFileSync(
		summaryPath,
		`## Pi pre-commit review\n\n**Decision:** ${decision}\n\n**Range:** \`${base}...${head}\`\n\n${review.summary}\n${findings}`,
	);
}

function escapeTableCell(value) {
	return value.replaceAll("\\", "\\\\").replaceAll("|", "\\|").replaceAll("\r", "").replaceAll("\n", "<br>");
}

async function main() {
	const model = requireEnvironment("INPUT_MODEL");
	const providerEnvironment = buildProviderEnvironment(
		model,
		process.env.INPUT_OPENROUTER_API_KEY,
		process.env,
	);
	const base = requireEnvironment("INPUT_BASE");
	const head = process.env.INPUT_HEAD?.trim() || "HEAD";
	const prompt = process.env.INPUT_PROMPT?.trim() || "Review the supplied change.";
	const threshold = process.env.INPUT_FAIL_ON?.trim() || "never";
	const timeoutSeconds = parsePositiveInteger(
		"INPUT_TIMEOUT_SECONDS",
		process.env.INPUT_TIMEOUT_SECONDS ?? "300",
	);
	const maxDiffBytes = parsePositiveInteger(
		"INPUT_MAX_DIFF_BYTES",
		process.env.INPUT_MAX_DIFF_BYTES ?? "200000",
	);
	const maxBuffer = Math.max(maxDiffBytes * 4, 1_000_000);
	const diff = runGitDiff(base, head, maxBuffer);

	if (Buffer.byteLength(diff, "utf8") > maxDiffBytes) {
		throw new HarnessError(`Diff exceeds INPUT_MAX_DIFF_BYTES (${maxDiffBytes}).`);
	}

	const review =
		diff === ""
			? { summary: "No changes were found in the requested range.", findings: [] }
			: parseReviewEvents(
					runPi({
						actionPath: requireEnvironment("GITHUB_ACTION_PATH"),
						diff,
						model,
						prompt,
						timeoutMilliseconds: timeoutSeconds * 1000,
						maxBuffer,
						environment: providerEnvironment,
					}),
				);
	const decision = classifyReview(review);
	const result = JSON.stringify({ decision, ...review });

	console.log(`${decision.toUpperCase()}: ${review.summary}`);
	for (const finding of review.findings) {
		const location = finding.line ? `${finding.path}:${finding.line}` : finding.path;
		console.log(`${finding.severity.toUpperCase()} ${location} ${finding.title}`);
		console.log(`  ${finding.evidence}`);
		console.log(`  Recommendation: ${finding.recommendation}`);
	}

	writeOutput("decision", decision);
	writeOutput("result", result);
	writeSummary(review, decision, base, head);
	if (shouldFail(decision, threshold)) {
		throw new HarnessError(`Review decision ${decision} reached fail-on threshold ${threshold}.`, 1);
	}
}

const executedPath = process.argv[1];
if (executedPath && import.meta.url === pathToFileURL(executedPath).href) {
	main().catch((error) => {
		// no-excuse-ok: catch
		if (error instanceof HarnessError) {
			console.error(`precommit-harness: ${error.message}`);
			process.exitCode = error.exitCode;
			return;
		}
		throw error;
	});
}
