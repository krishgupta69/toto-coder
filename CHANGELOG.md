# Changelog

All notable changes to TOTO Coder. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Added

- `toto` command line tool. `toto scan` shows this device's hardware and suggests a role and model size (`--json` for the raw report). The other commands say which day they arrive.
- Settings from `toto.toml` or `TOTO_*` environment variables, with every option explained in `toto.example.toml`.
- CI on Windows, macOS and Linux, plus ruff and a gitleaks secret scan before every commit.
