# Repository Guidelines

## Project Structure & Module Organization

The repository currently has no source tree, tests, assets, or Git metadata. Keep future application code in clearly named top-level directories such as `src/`, `tests/`, and `assets/`. Group modules by responsibility, and place shared test fixtures under `tests/fixtures/` rather than alongside production code.

## Build, Test, and Development Commands

No build system or runtime has been established yet. When adding one, document the canonical setup, local run, and test commands in this file and expose them through the project’s standard manifest (for example, `pyproject.toml`, `package.json`, or a `Makefile`). Run the documented checks from the repository root.

## Coding Style & Naming Conventions

Follow the formatter and linter adopted by the chosen language ecosystem; keep configuration checked into the repository so local and CI results agree. Use descriptive names that reflect a module’s purpose, and avoid abbreviations unless they are standard in the domain. Keep functions focused and document non-obvious behavior at its point of use.

## Testing Guidelines

There is no test framework or coverage target yet. Add tests with new behavior and bug fixes, mirror source module paths in the test tree, and use names that state the behavior under test (for example, `test_<behavior>` in Python or `<module>.test.*` in JavaScript). Record the command contributors should run before submitting changes.

## Commit & Pull Request Guidelines

No Git history is available to establish commit conventions. Write concise, imperative commit subjects, such as `Add input validation`. Pull requests should describe the change and its motivation, list relevant tests or explain why none were run, link related issues when applicable, and include screenshots for user-facing visual changes.

## Security & Configuration

Keep credentials and machine-specific settings out of source control. Provide safe example configuration with placeholder values when configuration is introduced, and document required environment variables alongside the feature that uses them.
