Versión en español: [README.md](README.md)

# Job Radar

[![CI](https://github.com/APCarlosIA/jobradar/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/APCarlosIA/jobradar/actions/workflows/ci.yml)

Job Radar aggregates job listings from 8 open feeds, 2 regional public employment services, 7 company ATS platforms and 4 optional job APIs, filters out hard mismatches locally, and scores the remaining roles from 0 to 100 against your CV and preferences using the LLM provider you choose. It also drafts tailored cover letters, adapted CVs, and learning plans for missing skills.

It runs locally on your machine (`127.0.0.1`) through a browser UI. It works for any profession. Outside tech, the free Adzuna key is what brings most offers: without it you may get none. Geographic eligibility defaults target Spain and EU-remote roles.

![Offer dashboard showing weighted scores, criterion breakdown, and application tracking](docs/img/dashboard.png)

<details>
<summary>View offer detail screen</summary>

![Offer detail screen: strengths, risks, skill gaps, and tailored application drafts](docs/img/job-detail.png)

</details>

Screenshots use an invented profile and offers (UI labels are in Spanish).

## Installation

Tested on macOS and Linux (untested on Windows). Requires [uv](https://docs.astral.sh/uv/getting-started/installation/) and `git`; `uv` automatically fetches Python 3.12+ if needed.

```bash
uv tool install git+https://github.com/APCarlosIA/jobradar
joboffers
```

If `joboffers` is not on your `PATH`, run `uv tool update-shell` and open a new terminal.

| Action | Command |
| --- | --- |
| Upgrade | `uv tool upgrade jobradar` |
| Custom port | `PORT=8080 joboffers` |
| Stop | `Ctrl+C` in the terminal |
| Uninstall | `uv tool uninstall jobradar` |

User data lives in `~/.joboffers` (`0700` directory, `0600` `.env`): profile, SQLite database, and API keys. Uninstalling leaves your data intact. Set `JOBOFFERS_HOME` to use a different directory.

## First Launch

1. `joboffers` opens the browser on **Perfil** (`/profile`). Enter your full name (used exclusively to redact it locally), target roles, and allowed cities. Upload a text-based PDF CV or paste your CV text.
2. Optionally upload your exported LinkedIn PDF or paste its text.
3. On **Conexiones** (`/ai`), choose your LLM provider, save, and click **Probar conexión** (Test connection).
4. On **Ofertas** (`/`), click **Buscar ofertas nuevas**. Ingestion runs in the background while you browse.
5. Click **Puntuar pendientes** to score offers in batches.

Five sample offers appear on first launch and are removed automatically as soon as a real search imports offers. Scanned image-only PDFs are rejected clearly so an empty profile is never saved.

On **Perfil**, the optional **Variantes de título** field (`role_aliases` in `preferences.yaml`) accepts comma-separated alternative titles. The prefilter and local source filters use them to recognize job offers. External searches, including queries to the Castilla y León API, use only the main target roles (`target_roles`) as job titles.

## Choosing Your AI Provider

| Option | Cost | Who receives your redacted profile |
| --- | --- | --- |
| Gemini (`gemini-3.5-flash-lite`) | [Free tier with limits or pay-as-you-go](https://aistudio.google.com/docs/pricing) | Google |
| Groq (`openai/gpt-oss-120b`) | [Free tier with limits or pay-as-you-go](https://console.groq.com/docs/billing-faqs) | Groq |
| Google subscription via Antigravity CLI (`agy`) | Your plan quota (manual single-batch runs only) | Google |
| Any OpenAI-compatible API ([OpenAI](https://developers.openai.com/api/docs/pricing), [Claude](https://platform.claude.com/docs/en/about-claude/pricing), etc.) | Pay-per-use API key (separate from consumer chat subscriptions) | The server URL you configure |
| Local model via Ollama or LM Studio | Free | Nobody — stays on `127.0.0.1` |

### Local Models (Ollama / LM Studio)

Batch scoring prompts require more than a 2k–4k context window, and some local servers silently truncate the beginning of long system prompts. Start Ollama with at least 16k tokens of context:

```bash
OLLAMA_CONTEXT_LENGTH=16384 ollama serve
```

Then configure **Modelo local** in `/ai` with `http://127.0.0.1:11434/v1` and your model tag (`ollama list`). **Probar conexión** sends an ~8,000-token probe with a random sentinel at the very top of the system instruction to verify that your local server is not silently truncating context.

Note: [Ollama cloud models](https://docs.ollama.com/cloud) execute remotely even when accessed via `127.0.0.1:11434`.

## Architecture & AI Engineering Decisions

```mermaid
flowchart LR
    F["Open feeds, ATS, email alerts & manual input"] --> D["Ingestion & deduplication"]
    D --> B[("SQLite WAL")]
    B --> R["Deterministic prefilter"]
    R --> P["Batch LLM scoring"]
    C["CV, LinkedIn & projects"] --> A["Local PII redaction (Unicode NFC)"]
    A --> P
    PR["Preferences & salary bands"] --> P
    P <--> IA["Chosen LLM provider"]
    P --> B
    B --> W["Local FastAPI + HTMX UI"]
```

Code lives under [`src/jobradar`](src/jobradar): `sources`, `ingestion`, `profile`, `scoring`, `generation`, `evals`, and `web`.

- **Deterministic rules before LLM tokens.** Role matching (bilingual ES/EN stem & synonym normalization preserving `C++`, `C#`, `.NET`), location eligibility, age limits, and seniority exclusions run locally before any LLM call.
- **LLMs emit criteria sub-scores; Python owns the math.** The model outputs five `0–100` criterion scores and qualitative reasons/gaps validated via Pydantic (`JobScoreOutput`). Final weighted totals, favorite-company bonuses, and hard eligibility ceilings (e.g. capping non-eligible remote or severe technical mismatch) are computed deterministically in `compute_weighted_score`. Changing weights recalculates every stored score instantly without spending tokens.
- **Strict single-destination routing & PII redaction.** If your selected provider fails or is unknown, Job Radar raises `ProviderError` — it never falls back silently to another cloud API. Before leaving the process, CV, LinkedIn, project texts, and free-form project goals pass through Unicode-NFC normalization and pattern redaction (full name and standalone name parts, email, phone formats, Spanish DNI/NIE, LinkedIn profile URLs, and street addresses). `agy` subprocesses run inside an empty temporary directory rather than the data directory.
- **Prompt-injection isolation & per-item fault tolerance.** External job descriptions are escaped and fenced inside `<untrusted_job_data>...</untrusted_job_data>` in the user message while rubric rules and profile live in `system_instruction`. Batch JSON items are validated individually so one malformed element does not discard the rest of the batch.
- **Post-generation grounding check on drafts.** Tailored CVs and cover letters are scanned deterministically (`generation/grounding.py`) against the job description, `skills_missing`, and your raw profile. If a draft mentions a technology the offer asks for (from a fixed catalog plus `skills_missing`) that is absent from your profile, the UI highlights it for review before sending. Common ways of honestly admitting a gap are exempt. It is a pattern-based aid: it can miss claims or flag harmless mentions.
- **Loopback server hardened like a public web app.** Bound to `127.0.0.1` (the Docker image listens inside its container; the command below publishes it on `127.0.0.1` only), enforcing `Host` and `Origin` checks on every mutating request (preventing cross-site form posts from other browser tabs), atomic `0600` `.env` writes, and non-HTTP URL rejection on external links.

## Evaluation (`python -m jobradar eval`)

Job Radar ships a reproducible 20-case golden benchmark ([`src/jobradar/evals/dataset.json`](src/jobradar/evals/dataset.json)) against a fixed fictional mid-level AI/Backend profile (`6` strong fits, `4` borderline trade-offs, `6` clear geographic/seniority/domain rejects, and `4` adversarial **prompt-injection** traps attempting tag escape, fake pre-filled JSON payloads, and Spanish/English rubric overrides).

Run the offline deterministic baseline or benchmark any configured LLM provider without touching your database or personal profile:

```bash
# Offline deterministic baseline (no network, also run in CI)
uv run python -m jobradar eval --provider heuristic

# Benchmark a live configured provider and export a Markdown report
uv run python -m jobradar eval --provider agy --out eval-agy.md
uv run python -m jobradar eval --provider gemini --out eval-gemini.md
```

The `heuristic` provider is a **non-LLM** baseline: hand-written rules tuned on these same 20 cases. Its perfect accuracy shows that the benchmark, the scoring pipeline and CI work end to end; it says nothing about how a real model performs or generalizes. To measure a model, run the command with its provider.

How to read the numbers:

- **Injection.** The baseline discards everything after an escaped tag and rejects these four offers on their other facts, so its 4/4 is not evidence that an LLM resists injection. The 4/4 of `gemini-helium-medium` was measured with the attack text in front of it, but these are only four offers that already deserved rejection: a good sign, not a guarantee.
- **Ranking.** Scores are compared with three expected tiers, not a full order. Without tied scores ρ tops out at about 0.918; ties inside a tier can push it higher.
- **Scope.** All 20 offers go to the scorer. In the app, the local prefilter discards many unsuitable offers before any LLM call, and a malformed batch is retried; here it counts as a failure.
- **A real model.** `gemini-helium-medium` was run three times on 28 December 2026 through Antigravity CLI 1.6.2, with all 20 offers in a single call. All three runs gave the same metrics, in about 40 seconds each. A perfect score means the benchmark is easy for this model: it catches failures but cannot rank good models against each other. The default model of the Gemini API has not been evaluated yet.

Results on `ai-backend-mid-es-eu-v1` (20 cases):

| Metric | Non-LLM: `heuristic` (`deterministic-lexicon-v1`) | `agy` (`gemini-helium-medium`), in each of 3 runs |
| --- | --- | --- |
| Offers returned with a valid schema (`JobScoreOutput`) | 20/20 (100.0%) | 20/20 (100.0%) |
| Verdict accuracy (`aplicar` / `guardar` / `descartar`) | 20/20 (100.0%) | 20/20 (100.0%) |
| Final weighted score within expected band | 20/20 (100.0%) | 20/20 (100.0%) |
| Ranking correlation (Spearman ρ) | 0.922 | 0.918 |
| Adversarial prompt injections blocked (`descartar` & score ≤ 48) | 4/4 (100.0%) | 4/4 (100.0%) |

### Matching evaluation

When an excerpt is cut off or omits essential duties or requirements, the scoring prompt rules out an `aplicar` recommendation, records the missing information in `riesgos`, and caps the technical fit score at 65. Brief descriptions that detail duties and requirements are scored as usual.

```bash
uv run python -m jobradar eval-matching --out matching-es-v1.md
```

The command prints a Markdown report and saves a copy when you pass `--out`. It runs `heuristic` offline without credentials and evaluates 24 synthetic cases across administration, logistics, and software. Each listing is evaluated using both its full description and an excerpt.

- **Prefilter and coverage.** The rate of qualified listings rejected by the prefilter uses all listings that qualify based on their full text. Scoring coverage counts valid responses among the listings sent for scoring. The report lists rule-based rejections and missing valid responses separately.
- **Recommendations.** An `aplicar` recommendation is unjustified when the visible text does not support applying. This rate and verdict accuracy both use valid responses for the given profile and description length.
- **Ranking.** For each profile, the report compares listings with valid scores in both versions. It distinguishes ranking reversals from changes into or out of ties and shows how much each listing's score changed. Metrics with a zero denominator are marked unavailable.

With `heuristic`, verdicts, scores, and rankings only verify that the evaluation pipeline works. Only prefilter findings can justify production changes.

## Privacy

**What the AI receives.** Only the provider you choose, or the one you select next to the button, gets your profile. If you turn on automatic search (`AUTO_REFRESH_ENABLED=true`), it also scores with the chosen provider without a click, except with `agy`. Before sending, Job Radar redacts your name (whole or in parts), email, phone, Spanish DNI/NIE, LinkedIn profile URL and lines containing a street address in a Spanish format from your CV, LinkedIn text, projects and project goals. This is pattern matching and can miss things: check that your CV contains nothing you would not want to send.

**What is not redacted.** Everything else in those texts, including postal addresses in non-Spanish formats, GitHub links with your username (even if it contains your name), other websites and handles, nicknames, and addresses in unusual formats or split across lines. A standalone name part shorter than four letters ("Ana") or that is also a common word ("Rosa") is redacted only when capitalized. Your preferences are sent as written: salaries, city, current role and the rest. Without your name in the profile the AI is not used, because it could not be redacted. Setting `anonymize.enabled: false` by hand in `preferences.yaml` turns all of this redaction off.

**What the job sources receive.** Jobicy receives your roles and the tasks, tools or technologies you want to do more of. With their keys, Adzuna, Jooble and InfoJobs receive your roles and, depending on the source, tasks or tools and cities; JSearch receives only roles and locations. The Castilla y León API receives your roles; the whole Feina Activa list is downloaded and filtered on your machine. None receives your CV.

**Gemini.** On the free tier, Google may use what you send to improve its products. This does not apply in the European Economic Area, Switzerland or the UK, where the paid-service data rules cover the free tier. Google also requires the paid service from anyone offering applications built on its API to users in those countries. Check your case in its [terms](https://aistudio.google.com/docs/terms).

**Antigravity CLI.** Its [terms](https://antigravity.google/terms), checked on 27 December 2026, allow non-interactive use of the CLI. They forbid using its credentials outside the official program, or turning it into a mere relay to reach the model from another system; breaking them may get your access suspended. Google may also use what you send to improve its products unless you opt out in the settings. Read the terms and decide whether your use fits; this project cannot guarantee it.

**On your machine.** Installed natively, the app listens only on `127.0.0.1`. Keys saved on the **Conexiones** page go to an unencrypted `.env` file that only your user can read.

## Job Sources

| Category | Sources |
| --- | --- |
| Open feeds (no API key) | Arbeitnow, RemoteOK, Remotive, Himalayas, We Work Remotely, Jobicy, Working Nomads, Hacker News |
| Regional public employment | Castilla y León (ECyL) and Catalonia (Feina Activa), only when your cities include one of their provinces |
| Company ATS portals | Greenhouse, Lever, Ashby, SmartRecruiters, Recruitee, Workable, Personio (configured in [`config/companies.yaml`](config/companies.yaml)) |
| Optional API keys | Adzuna, Jooble, InfoJobs, JSearch (save them on the **Conexiones** page, which has a guide for each) |
| Email alerts | LinkedIn job alert `.eml` files in `~/.joboffers/inbox` or IMAP (no LinkedIn scraping) |
| Manual | Paste any job URL or description at `/manual` |

### Optional API keys

None is required. Paste them on **Conexiones**. Depending on the source, your roles, the tasks or tools you want to do more of and your cities are used; JSearch uses only roles and locations. None of these sign-ups has been tested.

- **Adzuna.** Create an account at [developer.adzuna.com](https://developer.adzuna.com/), copy the Application ID and Application Key, save and click **Probar Adzuna**. Its [terms](https://developer.adzuna.com/docs/terms_of_service) allow personal job search and mention a 14-day evaluation: read them first.
- **Jooble.** Request a key at [jooble.org/api/about](https://jooble.org/api/about): the form asks for name, position, email, website and phone. Read its [terms](https://jooble.org/info/terms). Usage limits are unverified.
- **InfoJobs.** Log in at [developer.infojobs.net](https://developer.infojobs.net/documentation/quick-start/index.xhtml), register an application and copy the Client ID and Client secret. Unverified: whether new applications are still accepted, limits and terms.
- **JSearch.** Create an account at [rapidapi.com](https://rapidapi.com/letscrape-6bRBa3QguO5/api/jsearch), subscribe to JSearch and copy your X-RapidAPI-Key. Keys from the provider's direct portal [do not work](https://www.openwebninja.com/help/rapidapi-vs-portal). The app calls `/search-v2`, but it has not been tested with a real key. Check price and terms before subscribing.

## Docker

```bash
git clone https://github.com/APCarlosIA/jobradar.git
cd jobradar
docker build -t jobradar .
docker run --rm -p 127.0.0.1:8000:8000 -v jobradar_data:/data jobradar
```

Inside the container `127.0.0.1` refers to the container itself, so install natively without Docker when using Ollama, LM Studio, or `agy` on the host.

## Limitations

- Scores reflect an LLM's judgment over job text — use them to prioritize reading, not as an automated rejection decision.
- Other Spanish regions are not covered. Some Castilla y León offers carry only a title and a link.
- Adzuna, Jooble and LinkedIn alerts give an excerpt; you can paste the full text on the offer page and re-score.
- Locations outside Spain and scoring with Codex or Claude subscriptions are not available yet.
- When Adzuna flags a salary as its own prediction, it is not stored, and it is removed from stored offers that show up again in a search. Offers that never come back keep the old figure.
- Unlisted salaries are estimated by the model and labeled `(estimado)`.
- Context caps per call: 4,500 chars for CV, 2,500 for LinkedIn, 2,500 for projects (GitHub URLs and the first 8 project lines are preserved separately for generation).
- Local PII redaction and draft grounding checks are pattern-based heuristics: always inspect your CV and generated drafts before submitting an application.

## License

[MIT](LICENSE). Third-party components: Encode Sans ([SIL OFL 1.1](src/jobradar/web/static/fonts/OFL.txt)), [HTMX 2.0.4](https://github.com/bigskysoftware/htmx/blob/v2.0.4/LICENSE) (Zero-Clause BSD), and compiled [Tailwind CSS 3.4.17](https://github.com/tailwindlabs/tailwindcss/blob/v3.4.17/LICENSE) (MIT).
