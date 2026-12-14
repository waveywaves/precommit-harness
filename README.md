# precommit-harness

Run a read-only Pi code review through OpenRouter in GitHub Actions. The Action
reviews an exact Git commit range, lets Pi inspect related repository files,
and returns a structured decision and findings.

## Usage

Create:

- A repository variable named `OPENROUTER_MODEL` containing a full Pi model
  identifier, such as `openrouter/anthropic/claude-sonnet-4.6`.
- A repository secret named `OPENROUTER_API_KEY`.

```yaml
name: Pi review

on:
  pull_request:

permissions:
  contents: read

jobs:
  review:
    name: Pi review
    if: github.event.pull_request.head.repo.full_name == github.repository
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          fetch-depth: 0
          persist-credentials: false
          ref: ${{ github.event.pull_request.head.sha }}

      - uses: waveywaves/precommit-harness@v1
        id: review
        with:
          model: ${{ vars.OPENROUTER_MODEL }}
          openrouter-api-key: ${{ secrets.OPENROUTER_API_KEY }}
          base: ${{ github.event.pull_request.base.sha }}
          head: ${{ github.event.pull_request.head.sha }}
          fail-on: never
```

The same workflow is available at
[`examples/pi-review.yml`](examples/pi-review.yml).

## Inputs

| Input | Required | Default | Purpose |
| --- | --- | --- | --- |
| `model` | yes | | Pi provider/model identifier |
| `openrouter-api-key` | for OpenRouter | | OpenRouter credential |
| `base` | yes | | Base Git revision |
| `head` | no | `HEAD` | Head Git revision |
| `prompt` | no | code-quality review | Additional review guidance |
| `fail-on` | no | `never` | `never`, `error`, or `warning` |
| `pi-version` | no | `1.10.0` | Pi package version |
| `timeout-seconds` | no | `300` | Pi execution deadline |
| `max-diff-bytes` | no | `200000` | Maximum diff sent to Pi |

## Outputs

- `decision`: `pass`, `warn`, or `fail`
- `result`: minified JSON containing the summary and findings

The Action also writes a table to the GitHub step summary.

## Security model

- Pi receives only the selected Git diff on standard input.
- The OpenRouter secret is forwarded to Pi as `OPENROUTER_API_KEY` and is never
  printed or included in Action outputs.
- Pi can use only `read`, `grep`, `find`, `ls`, and the terminating
  `report_review` tool.
- Project extensions, skills, prompt templates, context files, writes, edits,
  and shell execution are disabled.
- Repository content is treated as untrusted data by the review policy.
- AI findings are non-blocking by default. Set `fail-on` only after calibrating
  the review for your repository.

Do not use `pull_request_target` to run this Action against untrusted pull
request code with repository secrets.

Other Pi providers remain supported. Omit `openrouter-api-key`, choose that
provider's model identifier, and pass its credential through the provider's
standard environment variable.

## Development

```bash
npm run check
```

## License

MIT
