# Draventis

<!-- sources: action.yml -->

[Draventis](https://docs.magmamoose.com/draventis/) runs scheduled dynamic security scans
(OWASP ZAP and Nuclei) against deployed sites and imports the findings into DefectDojo.
It works on running services after deployment; Brimyr works on a pull request before
merge. The one link between them runs one way: Brimyr gates Draventis's own pull requests.

The counterpart page is
[Draventis: Brimyr integration](https://docs.magmamoose.com/draventis/integrations/brimyr/).

## Brimyr gates Draventis

Draventis's repository runs Brimyr from the
[Caldrith-provisioned template](index.md#what-every-consumer-gets): a `brimyr` check on
every pull request, with `pr_comment: 'true'` and the `Brimyr[bot]` byline. Draventis is a
Python project with `pyproject.toml` and `uv.lock` at the root, so Brimyr
[provisions](../provisioning.md) its test dependencies with `uv run`, runs `pytest --cov`
and gates the coverage of the changed lines. No input in the template is specific to
Draventis.

## What doesn't cross

- Brimyr doesn't read Draventis's findings, and Draventis doesn't scan anything Brimyr
  produces. Draventis scans whatever targets its deployment lists; nothing in either
  repository's code names a Brimyr service as one.
- Draventis's DAST findings go to DefectDojo, not to Brimyr's quality gate. Brimyr's
  quality half reports lint findings on a diff, which DAST findings never are.

## When one side is missing or fails

- A red `brimyr` check on a Draventis pull request means Draventis's changed lines aren't
  covered well enough, or its tests didn't run. The check's summary says which. Draventis's
  maintainers fix it like any other failing check.
- Draventis's scans don't depend on Brimyr in any way.
