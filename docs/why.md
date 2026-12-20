# Why Brimyr

<!-- sources: README.md, action.yml, src/brimyr/modes.py, src/brimyr/gate.py,
     .claude/decisions/0002-quality-gate-calls-chargate.md -->

This page explains the choices behind Brimyr: why it gates only the lines a pull request
changed, why it runs your tests instead of asking for a report, and how its two gates
relate to SonarQube and to [Chargate](integrations/chargate.md). For how to use it, start
at the [quickstart](quickstart.md).

## Why patch coverage?

Requiring 80% coverage on a whole legacy codebase is a non-starter; ignoring coverage on
new code lets it rot. [Patch coverage](glossary.md#patch-coverage) splits the difference:
hold *new and changed* lines to a bar, leave the back-catalogue alone.

- **Gate** on what *this PR* changed: actionable, with no legacy-debt noise.
- **Ship** the full coverage to SonarQube, if you use it: the long-run trend, and Sonar's
  own quality gate (not to be confused with Brimyr's net-new quality gate below).

## Coverage is a byproduct of the test run

You run the tests *with instrumentation on* (`pytest --cov`, `jest --coverage`,
`dotnet test --collect`) and that single run emits the coverage file. There is no
separate "measure coverage" pass. Patch-coverage *maths* is well-trodden; what other tools
have in common is that **you bring your own coverage report**: you work out the right test
command for each language and wire it per repo. Across an estate in several languages,
that wiring *is* the project. Brimyr detects the ecosystem and runs the right command, and
polyglot repos produce **one coverage file per language**, merged.

## Three faces, kept separate

- **Blocking: the patch-coverage gate.** The percentage of *changed executable lines* the
  tests covered, diffed against `merge-base(base, head)`. Blocks below the threshold.
  Computed **locally**, with no SonarQube involvement.
- **Report-only by default: the net-new quality gate.** The quality findings *this PR
  introduced*, classified against that same diff. Off unless `quality: 'true'`, and even
  then `quality_fail_on` defaults to `none`: it counts and reports, and blocks only at a
  SARIF level you choose.
- **Non-blocking, and opt-in: one `sonar-scanner` run.** Off unless `sonar_url` and
  `sonar_token` are set. Sonar's native quality analysis plus the coverage file, for
  history and the trend. Sonar derives new-versus-old code itself (its New Code Period);
  you never feed it "net-new".

The two gates share one job, one summary and one PR comment, and the job exits on the
worse of the two.

!!! danger "Broken test run is not 0% coverage"
    If the test run failed, timed out, or produced no coverage, that's an **error (build
    red, exit `2`)**: never reported as "0% patch coverage" that hard-fails the gate.

## Coverage is half of quality assurance

The other half is what the linters say. Brimyr implements none of that classification.
Chargate already owns a finished [net-new](glossary.md#net-new) engine, so Brimyr doesn't
import it, vendor it or re-implement it: it **calls it as a nested step**. A shared
package would buy version skew, lockfile drift and a diamond dependency inside one job,
and a subprocess in its own environment has none of those properties. That's
[ADR 0002](https://github.com/MagmaMoose/brimyr/blob/main/.claude/decisions/0002-quality-gate-calls-chargate.md).
Chargate's own `fail_on` is pinned to `none` there, so it can never set the job's exit
code: it reports, Brimyr decides.

`quality_fail_on` defaults to `none` because MegaLinter's quality half over a mature repo
is far denser than its security half, and a first PR that goes red with hundreds of
findings is how a gate becomes decoration nobody reads. Ship it reporting, measure a
release cycle, then pick a level. See [Quality findings](quality-findings.md).

Brimyr is **quality assurance**; Chargate is **security assurance**. They're twins, not
competitors. The line between them is the **subject**, not the tool.

## Rollout cost is the point

The comparison that matters isn't "which tool computes coverage", it's what it takes to
switch this on across an estate. For eight repos in four languages:

| | SonarQube | Brimyr |
| --- | --- | --- |
| Server to host / licence | a server, or a per-committer plan | none |
| Per repo | a project, a token, a quality gate, workflow YAML | one `uses:` line |
| Per ecosystem | a *different scanner*: `dotnet sonarscanner` for .NET, `mvn sonar:sonar` for Java, the CLI for the rest | detected |
| Producing the coverage report | yours to work out, per language | it runs your tests |
| Per-PR diff coverage | Developer Edition and above | included |

That's also why Brimyr can be provisioned to a whole organisation from one template: see
[Caldrith](integrations/caldrith.md).
