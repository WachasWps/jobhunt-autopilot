# profile.json reference

`profile.json` is the only place the automation learns anything about you. Copy `profile.example.json`, replace every value, and run:

```bash
python3 autopilot/candidate.py --check
```

Golden rule: **write nothing you could not defend in an interview.** The writer only ever copies or recombines what is here. It never adds a skill, a number or a company.

## Identity

| Field | Used for |
|---|---|
| `name.first`, `name.last` | Form fields, email signature fallback, the From name in Gmail. |
| `email` | The Gmail account that sends and is scanned for replies. Must match your app password. |
| `phone`, `phone_country` | Easy Apply phone and country-code fields. Leave `phone` empty to have those forms discarded instead. |
| `city`, `country` | "Current city" and "country" answers, and the location line in emails. |
| `home_city_key` | Which key in `search_locations` is your city: on-site or hybrid there is fine, elsewhere is a relocation. |
| `links.linkedin`, `links.github`, `links.portfolio` | Form fields and the end of DMs. |
| `headline` | The rare "headline" form field. |

## Current job

| Field | Used for |
|---|---|
| `current_job.line` | One sentence appended to experienced-mode emails, e.g. "Right now I'm a software engineer at X." Removed in fresher mode. Leave empty if you are not employed. |
| `current_job.employer_regex` | Posts mentioning your employer are never messaged. |
| `current_job.confidential_regex` | Customer or partner names you must never mention. A draft containing one is held. |

## Experience and education (Easy Apply answers)

| Field | Used for |
|---|---|
| `experience.years_total` | "Total years of experience" in experienced mode, and the cut-off for titles like "5+ Yrs" (more than years_total + 1 is skipped). |
| `experience.years_split` | `[years, months]` for forms with two dropdowns. |
| `experience.fulltime_since` | `YYYY-MM`. In fresher mode, total experience is the full-time months since this date. |
| `experience.skills` | `[regex, years]` pairs for "How many years of X?". A skill that matches nothing is answered **0**, never inflated. |
| `education.grad_year`, `cgpa`, `backlogs`, `has_masters` | The matching form questions. Leave `cgpa` empty to have those forms discarded. |
| `availability.notice_days` | Notice period questions. `0` means immediate joiner. |
| `availability.drivers_license`, `night_shift` | Yes/no questions. |
| `work_authorization.countries`, `needs_sponsorship` | "Authorized to work in X?" and sponsorship questions. |
| `compensation.current` | Current CTC, only for required numeric fields. Leave empty to skip. |
| `compensation.expected_min/max/default` | Your band. When a job posts a range, the answer is the top of the overlap; if they pay above your band, their minimum. |
| `pitch.experienced`, `pitch.fresher` | Free-text boxes ("Why should we hire you?", "Anything else?"). Two or three sentences. |

## Domains: what you built, per kind of role

`domains` is an ordered list. Each job is matched to the **first** domain whose `match` regex hits the title, and that domain's text goes into the email. Put specific domains first and your broadest one (e.g. full stack / backend) last.

```json
{
  "key": "ai",
  "label": "AI / LLM",
  "match": "\\bllm|genai|\\bai\\b|\\brag\\b",
  "facts": "At Beacon AI I built the retrieval layer for a support assistant ...",
  "short_fact": "the retrieval layer and eval set for a support assistant at Beacon AI",
  "hook": "built rag retrieval in production",
  "resume": "resumes/ai.pdf"
}
```

- `facts`: two sentences, specific, with what you built and the result. Start with "At Company" if you want fresher mode to turn it into "As an intern at Company".
- `short_fact`: a noun phrase for 300-character LinkedIn notes.
- `hook`: lowercase, goes into the subject line: `backend engineer role, <hook>`.
- `resume`: the PDF attached to emails for this domain.

`not_my_stack` is a regex of titles you should never be sent to (e.g. Java, iOS, QA). Anything matching becomes "other" and is dropped.

## Messages

| Field | Used for |
|---|---|
| `messages.cta` | The question that ends every email. |
| `messages.signature` | The last lines of every email (`\n` for line breaks). |
| `messages.location.remote/home/other` | The location sentence. `{city}` is your city, `{target}` the job's city. |
| `messages.dm_who_experienced`, `dm_who_fresher` | The "who I am" sentence in LinkedIn notes. `{short_fact}` is replaced. |
| `fresher.intro`, `fresher.extra`, `fresher.intern_prefix`, `fresher.hook` | Fresher-mode emails. |

## Where to look

- `search_locations`: keys you can tick in the dashboard. `remote` uses `linkedin_location` as the country for LinkedIn's remote filter. Other keys are cities: `label`, the exact `linkedin_location` LinkedIn suggests, and a `regex` to spot the city in post text.
- `social_search.linkedin_posts`, `social_search.x`, `social_search.reddit`: search queries for hiring posts. Four LinkedIn queries are rotated per run.

## Optional

- `llm_facts`: the fact list the optional local model may use.
- `llm_rules`: extra rules appended to the local model's system prompt.
- `lint.overclaims`: `[regex, reason]` pairs for phrases that overstate your work. A draft containing one is held.
- `lint.project_owners`: `[{"project": regex, "company": "Acme", "company_regex": "acme"}]` flags a sentence that credits a project to the wrong employer.
