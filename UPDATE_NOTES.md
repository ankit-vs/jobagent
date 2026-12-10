# jobagent M3 v0.8.2 (applies over v0.8.1)

From your v0.8.1 run (verify 29/29). See CHANGELOG.md for details.
- `--learn` now notices edits you made to answers the agent had filled from a saved answer, and offers to replace the saved answer.
- `agent answers show KEY` / `show --full` print the saved text.
- Saved expected pay for a job's country is offered on the salary question (multi-country jobs are still asked).
- `resume-text import`: .docx support, no crash on non-UTF-8 text, per-reader failure reasons.

Added: none. Deleted: none. Modified: see MANIFEST.json. **New dependency: pypdf (in pyproject.toml): run `pip install -e .` after unzipping.** No migration.
PDF text extraction with pypdf is tested here on a real PDF. Not verified here: macOS PDFKit and live Chrome behaviour (yours to check).
