# ADR 0002: TMDB text never reaches an LLM or embedding model

Status: accepted (2026-12-08). Decided by the owner after reviewing the TMDB terms (see `config/sources.yaml`).

## Context
The TMDB terms prohibit feeding TMDB content to AI/ML models or LLMs and building datasets for that purpose.
They also restrict derivatives and require re-fetching cached data within 6 months.

## Decision
- TMDB supplies catalogue, availability (JustWatch), languages, release dates, ratings/vote counts and keywords
  for filtering and deterministic scoring only.
- TMDB overview, keywords, reviews and taglines are never sent to an LLM, never embedded, and never used to
  build fingerprints.
- LLM and embedding inputs come only from Wikipedia plots (CC BY-SA, attributed), Wikidata (CC0), the owner's
  own notes and taste interview. Titles without such evidence get no fingerprint or written explanation and
  the UI says so.
- TMDB-derived catalogue fields are refreshed within 6 months; raw payloads expire after 30 days.
- The web footer shows the TMDB disclaimer and logo (less prominent than VBinge) and a JustWatch credit.
- YouTube counts are not used in scores (YouTube terms); buzz uses Wikipedia pageviews.

## Consequences
M6 evidence and M8 fingerprints depend on Wikipedia/Wikidata being enabled, so those sources must be reviewed
before M6. Coverage will be lower than the original plan; this is shown, not hidden.
