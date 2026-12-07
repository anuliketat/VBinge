# Source register review checklist (M2 exit gate)

The machine-readable register is `config/sources.yaml`. A source is usable only when its entry has no `TODO`,
`reviewed_by` and `reviewed_at` are set, and `enabled: true`. Adapters raise `SourceDisabled` otherwise.

The `DRAFT` text could not be checked against the live terms from the build environment. For each source,
open the terms link, correct the fields, then set `reviewed_by`, `reviewed_at`, `enabled`.

| Source | Terms to read | Notes |
|---|---|---|
| tmdb | https://www.themoviedb.org/api-terms-of-use | Needs the attribution + JustWatch credit in the UI (M4). Confirm caching and AI-processing wording. |
| wikipedia | https://foundation.wikimedia.org/wiki/Policy:Terms_of_Use , https://api.wikimedia.org/wiki/Rate_limits | Needs `WIKIMEDIA_CONTACT`. CC BY-SA attribution with revision link. |
| wikidata | https://www.wikidata.org/wiki/Wikidata:Licensing | CC0. Needs `WIKIMEDIA_CONTACT`. |
| imdb_datasets | https://developer.imdb.com/non-commercial-datasets/ | Personal use only. Enable last; optional. |
| youtube | https://developers.google.com/youtube/terms/api-services-terms-of-service | Needs `YOUTUBE_API_KEY` (not needed until M8/M9). |
| watchmode | https://api.watchmode.com/ | Stub only; leave disabled. |

Enable only what you have read. Sources left disabled simply stay off; nothing else depends on them until M6+.
