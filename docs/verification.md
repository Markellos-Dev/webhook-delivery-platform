# Verification record

Verified locally on 2 December 2026 on Windows, using Java 21 / Maven 3.9.11 or Python 3.12 as applicable.

- `pytest -q`, `ruff check .` and `ruff format --check .`: **10 tests passed**, no skipped tests.
- Started the real application process(es), waited for HTTP health, and ran the repository's `scripts/demo.py`: **passed**.
- API documentation was fetched from the running service.
- YAML and JSON configuration files parsed successfully.

Live demo output:

```text
PASS: signed delivery failed twice, backed off and recovered; history persisted
```

Docker is unavailable in the local authoring environment. GitHub Actions is configured to build the container, start the Compose stack and run the same demo; its actual result appears on the repository's Actions page. Oracle runtime execution was not performed locally. AWS templates/workflows are supplied but have not been deployed to an AWS account. Do not describe those paths as deployed or Oracle-tested until you have run them.

Python's test client currently emits an upstream deprecation warning about its HTTPX integration; the test suite passes. This warning is not suppressed.

## Hosted container verification

[GitHub Actions run 46980737160](https://github.com/Markellos-Dev/webhook-delivery-platform/actions/runs/46980737160) passed for application commit `588a64bdf7ae64e45bb96ce40f6df87fb6622fa3`. It ran the automated tests, built the Docker image, started the Compose stack and completed `scripts/demo.py`. This verifies the default demo database/container path, not Oracle or AWS execution.

All three OpenAPI specifications passed `openapi-spec-validator`. All three CloudFormation templates passed `cfn-lint` without errors. These are static checks, not cloud deployment evidence.
