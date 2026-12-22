# Security policy

## Reporting a vulnerability

Do not open a public issue for a vulnerability, leaked credential or exposed dataset. Use the private vulnerability reporting form in the repository's Security tab on GitHub. If that form is unavailable, contact the maintainer privately through their GitHub profile.

Include the affected package, a short reproduction, and the impact you expect. Do not include real passwords, API keys or private papers in the report.

## Scope

This policy covers the Python packages, database migrations, command-line tools and GitHub workflows in this repository. Data accuracy problems, such as a wrong affinity value or a missing source, are regular issues unless they expose a security flaw.

## Credentials

MNEME reads PostgreSQL credentials from `MNEME_*` environment variables. Keep local `.env` files out of commits and logs. The repository's `.gitignore` excludes `.env` and runtime data.
