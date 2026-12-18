# Pursuit repository guide

Pursuit is a commitment recovery prototype. It keeps accepted commitments separate from observed disruptions and proposed replacements, and binds approvals to both proposal content and relevant assumptions.

## Layout

- `src/pursuit/`: domain search, recovery approvals, command boundary, persistence, API and Lambda adapters.
- `web/`: static public pages, authenticated pages and recorded synthetic evidence.
- `tests/`: Python regressions, independent fixtures and browser acceptance checks.
- `benchmarks/`: synthetic policy and solver comparisons.
- `aws/`: PowerShell 5.1 packaging and AWS CLI deployment scripts.
- `docs/`: evidence, release limits and recording materials.

## Local checks

Python 3.11 or newer is required. From the repository root:

```powershell
python -m pip install -e .
python -m unittest discover -s tests -p 'test_*.py' -v
python pursuit_audit.py
python pursuit_randomized_tests.py
```

Run the local interface with `python pursuit_web.py --mode local --port 18765`. It uses local state and simulated participant actions; it is not the authenticated AWS application. `web/recorded-demo.html` replays generated static evidence and does not execute fresh commands.

## AWS and credentials

AWS deployment and operational verification use AWS CLI from the operator's PowerShell session. Never commit `auth-config.js`, credentials, tokens, browser state, raw acceptance reports or generated private logs. The public frontend contains only the Cognito public client configuration. Review `aws/README.md` and deployment-script parameters before any AWS operation. Do not provision, update, or delete AWS resources without the project's explicit authorization.
