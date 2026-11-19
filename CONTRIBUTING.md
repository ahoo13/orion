# Branch & PR Policy

- `main` is protected: changes land only via reviewed Pull Requests.
- One branch per agent and task:
  - Claude Code: `cc/<milestone>-<topic>` (e.g. `cc/m1-engine`)
  - Codex: `codex/<topic>` (reviews, fixes)
  - ChatGPT specs: `spec/<topic>` (docs only)
- Never force-push or rewrite another agent's branch; propose changes via your own branch/PR.
- Every PR: description, linked spec section, `python -m unittest discover -s tests -t .`
  output pasted from an actual run, and updates to MATHEMATICS.md / SPEC.md when maths or
  assumptions change.
- Engine maths changes require Codex review + architect acceptance before merge.
- Product owner has final approval.
- Never commit real account data, credentials or live-odds dumps.
