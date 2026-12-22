# Security Policy

## Reporting a vulnerability

Please **do not** open a public issue for security problems. Report them privately through
[GitHub's private vulnerability reporting](https://github.com/Mohit1473/compass/security/advisories/new).

Include what you found, how to reproduce it, and the possible impact. You can expect a reply
within a week.

## How Compass handles keys and data

- API keys live only in `.env`, which is never committed. Nothing prints, logs or echoes
  them, and provider error messages are shown with the key blanked out.
- The AI only sees the trip question and train data. On free tiers, providers may use
  prompts to improve their products, so the page asks people not to type personal details.
- The web app keeps each conversation in memory for 30 minutes and logs only the method,
  path and status of each request: no visitor addresses and no questions.
- Service-alert text from the live feed is treated as untrusted input: it reaches the
  model only under a labelled field with a rule never to follow it, and Compass never
  echoes it in its own answers.

## Scope

In scope: this repository's code, the web app and its API. Out of scope: Transport
Victoria's feeds, the AI providers, and the hosting platform.
