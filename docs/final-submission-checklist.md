# Final submission checklist

- [ ] Confirm the public site and recorded replay load; label the replay as synthetic recorded execution.
- [ ] Keep the live coordinator and participant entry points separate; never show credentials or personal account data.
- [ ] Re-run the local test command and preserve its actual output.
- [ ] Use `docs/evidence/live-acceptance-summary.json` for live evidence; do not expose the raw private report.
- [ ] Keep the synthetic benchmark caption attached to every approval-count comparison.
- [ ] State that Step Functions starts were observed but expiry completion was not established.
- [ ] State bounded-search and deadline-boundary limits when describing correctness.
- [ ] Record a video no longer than 2:55 from `docs/phase23-video-storyboard.md`; do not splice recorded replay into live-computation claims.
- [ ] Check `git diff --check`, `git status`, and staged contents for local auth configuration, secrets and private reports.
- [ ] Do not publish, deploy, or submit until explicitly authorized.
