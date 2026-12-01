# Contributing to RAPID

Guidelines for contributing to RAPID (Roman Alerts Promptly from Image Differencing).

## Code of Conduct

The project follows a [Code of Conduct](CODE_OF_CONDUCT.md), which all participants are expected to uphold.

## Reporting Issues

Use the GitHub Issues tracker to report bugs or request features. Search existing issues first to avoid duplicates. Bug reports should include:

- A clear, descriptive title
- Steps to reproduce the issue
- Expected vs. actual behavior
- Your environment (OS, Python version, relevant package versions)

## Submitting Changes

Keep each pull request (PR) focused on one feature or fix.

1. Fork the repository and create a feature branch from `rebuild`; pull requests target `rebuild`.
2. Make your changes in the feature branch.
   - Follow the project's existing style and conventions, including PEP 8 for Python code.
   - Include docstrings for public functions, classes, and modules.
   - Write meaningful commit messages.
   - Update documentation affected by your changes.
3. Write or update tests as appropriate.
4. Ensure all tests pass before submitting.
5. Submit a pull request describing what changed and why. Reference any related issues (e.g., "Fixes #42").

## Review and Acceptance

- Everything lands on `rebuild` by pull request, with every CI check green, by squash or rebase. The pull request names the [rapid_docs](https://roman-rapid.readthedocs.io/en/latest/) page it implements or corrects, and a page that disagrees with the code is corrected first ([AGENTS.md](AGENTS.md), Design authority).
- The author merges their own pull request once the checks are green. Most changes need no approval.
- A change to what the pipeline publishes or stores needs one approval from another member of the team before it merges: the alert schema files (`rapidpipe/science/alerts/schema/`), the database schema (`database/schema.sql`) and the shipped settings (`rapidpipe/settings/`). [`.github/CODEOWNERS`](.github/CODEOWNERS) lists the team as the owners of those paths, so GitHub asks for the review; any one of them other than the author can give it.
- A pull request opened by a coding agent belongs to the person whose agent opened it and follows the same rule: the agent merges it once the checks are green, and on the three paths above the approval comes from a person other than the one who launched the agent. An agent never merges another person's pull request.

Project maintainers may accept or reject any contribution at their discretion.

## Questions

For questions about contributing, open an issue on GitHub or consult the [documentation](https://roman-rapid.readthedocs.io/en/latest/).
