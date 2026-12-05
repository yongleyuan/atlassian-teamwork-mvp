# Changelog

All notable changes are documented here. Format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow SemVer
(`0.x` = pre-release MVP, one minor version per implementation part).

## [0.1.0] — Part 01: Foundation
### Added
- Repository layout, `.gitignore` covering secrets/dumps/logs, documented `.env.example`.
- Conda environment (`backend/environment.yml`) and `Makefile` shortcuts.
- Typed settings with production safety checks (no placeholder secrets, HTTPS, secure cookies).
- Log redaction filter for tokens, auth codes, client secrets, bearer headers.
- `/health/live` probe; API docs hidden in production.
- Git workflow guide and UAT framework with Part 01 checklist.
