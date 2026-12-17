# Job Saver

A small password-protected web app for tracking job applications in a Supabase `saved_jobs` table.

- Upload a screenshot of a job posting; a multimodal model (MiMo v2.6 Flash on OpenCode Go) pre-fills the form
- Or type the details in, with the LinkedIn job URL (duplicates are skipped)
- Search by title or company, and change a job's status
- Light and dark themes

## Requirements

- [uv](https://docs.astral.sh/uv/)
- A Supabase project with a `saved_jobs` table (`title`, `company`, `linkedin_job_url`, a generated
  `linkedin_job_id`, `status`, `applied_at`, `created_at`, `updated_at`), plus its secret key
- An OpenCode Go API key (for reading screenshots)

`migration.sql` adds extra columns and a trigger to an existing table; it does not create the table.

## Setup

1. Run `migration.sql` in the Supabase SQL editor.
2. `cp .env.example .env` and fill it in.
3. `uv sync && uv run python app.py`, then open `http://localhost:8000`.

To keep it running on your local network, use `./deploy.sh` on a Mac, or see `DEPLOYMENT.md`.

Screenshots are sent to the model provider to be read. Do not expose the app to the internet.
