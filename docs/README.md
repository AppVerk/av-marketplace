# Documentation

## Getting Started

- [Installation & Optional Tools](installation.md) — How to install the marketplace and configure optional analysis tools
- [Oh My Pi (OMP)](oh-my-pi.md) — Installing and updating the OMP edition, recommended models per role, and the Advisor
- [Shared configuration](configuration.md) — `.av/` files, targets, services, sources, stores, trust and the plugin-table registry

## Plugin Guides

- [Code Review](plugins/code-review.md) — Security, architecture, and code quality analysis
- [Commit](plugins/commit.md) — Conventional Commits message generation
- [Delivery](plugins/delivery.md) — Plan format, automatic routing, task delivery, reviews, QA on testable changes, resuming, and debug runs for bugs; starts from Superpowers, plan mode or a Delivery command
- [Frontend Developer](plugins/frontend-developer.md) — TypeScript + React best practices, TDD, modern tooling patterns
- [PHP Developer](plugins/php-developer.md) — PHP best practices, TDD, Symfony, Doctrine, DDD patterns
- [Python Developer](plugins/python-developer.md) — Python best practices, TDD, Django, Celery, FastAPI, async patterns
- [Plan Review](plugins/plan-review.md) — Oh My Pi only; a second model reviews every plan-mode plan before approval
- [QA](plugins/qa.md) — Automated QA testing: code-change analysis, FE/BE plans, configured users, tester registration and cleanup, Playwright + API/store execution, code-review-compatible reports
- [QA configuration](plugins/qa/configuration.md) — Policy, users, registered accounts, cleanup, State Checks and examples
- [QA changelog](plugins/qa/changelog.md): User-visible release changes and historical compatibility
- [Security Pipeline](plugins/security-pipeline.md) — CI/CD security scanning setup (Semgrep SAST + TruffleHog)
- [Simple Language](plugins/simple-language.md) — Scannable, plain-language replies and documents, active from session start
- [Superutils](plugins/superutils.md) — Bounded spec triage: lens panel, challengers for criticals, approve-gated fix batches, verification of applied edits
- [Web Auditor](plugins/web-auditor.md) — Comprehensive web audit: security, SEO, performance, compliance

## Contributing

- [Contributing Guide](contributing.md) — Plugin architecture, creating new plugins, code standards
- [Writing extensions](extensions.md) — Plugins in your own repository and marketplace that build on an av-marketplace plugin, such as QA desktop drivers
