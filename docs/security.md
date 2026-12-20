# Security

<!-- sources: action.yml, src/brimyr/http.py, src/brimyr/broker_client.py,
     src/brimyr/github_comment.py, src/brimyr/sonar.py, pyproject.toml -->

What Brimyr can reach when it runs, how it handles the tokens you give it, and how to
report a vulnerability. Brimyr checks coverage and code quality; scanning your code for
security findings is [Chargate](integrations/chargate.md)'s job.

## It runs the pull request's code

Brimyr exists to run your tests, so it executes the pull request's own test code, and
whatever that code imports, on the runner. Anything the job can reach, that code can reach.

- Trigger it on `pull_request`. For a pull request from a fork, GitHub gives that event a
  read-only token and no repository secrets.
- Don't trigger it on `pull_request_target` unless you control who can open pull requests.
  That event runs with the base repository's write token and secrets in scope.
- Give the job only the permissions it uses:

  ```yaml
  permissions:
    contents: read
    pull-requests: write   # only if pr_comment is true
    id-token: write        # only if token_broker_url is set
  ```

## How it handles credentials

| Credential | How it's passed | What protects it |
| --- | --- | --- |
| `sonar_token` | In the `SONAR_TOKEN` environment variable | Never put on a command line, so it can't show up in a process listing. |
| `github_token` | In the `GITHUB_TOKEN` environment variable | Used to find and update the one PR comment, and handed to the nested Chargate step when `quality` is on. |
| The `Brimyr[bot]` token | Minted by the broker per run | Short-lived, scoped to the one repository with `pull_requests: write`, and never printed, logged, written to a step output or put in the job summary. |
| The Actions OIDC token | Sent to the broker only | Not logged on failure: a broker error logs the exception's class name or a code from a fixed list, nothing taken from the request. |

Both HTTP clients (the PR comment and the broker) drop `Authorization`, `Cookie`,
`Proxy-Authorization` and `WWW-Authenticate` when a redirect moves to a different scheme,
host or port, so a misconfigured `token_broker_url` or GitHub Enterprise API URL can't
hand your token to another host.

Every action input reaches the CLI through an environment variable, never pasted into the
shell script, so an input value can't inject shell commands.

## What it installs

The CLI has no runtime dependencies. The action installs it into a virtual environment
of its own and calls it by absolute path. When `quality` is on, the nested Chargate step
installs Chargate into the job's Python, which also has no runtime dependencies. Brimyr
installs test tooling only into the run (for example `pytest-cov` through `uv run
--with`), never into your lockfile. See [Dependency provisioning](provisioning.md).

## The token broker

The broker is an optional AWS Lambda service. It checks the OIDC token's signature, issuer,
audience (`brimyr`) and that its `repository` claim matches the repository asked for, then
mints a GitHub App installation token for that one repository. If anything fails, Brimyr
comments with the job token instead. The full flow is on
[PR comment](pr-comment.md#authoring-as-brimyrbot), and the runbook is in
[`broker/README.md`](https://github.com/MagmaMoose/brimyr/blob/main/broker/README.md).

## Report a vulnerability

Report it privately through
[GitHub security advisories](https://github.com/MagmaMoose/brimyr/security/advisories/new).
Please don't open a public issue for it.
