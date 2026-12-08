# Phase 1 pipeline review

Reviewed the Phase 1 main branch at `bc70ece`. The items below are assigned in HANDOFF.md.

| Priority | Finding | Reproduction or consequence |
| --- | --- | --- |
| High | Alert delivery and database acknowledgement are separate in `run.py`. | Terminate the process after Telegram accepts the send and before `mark_notified`. Another run selects and sends it again. The database also has no claim to coordinate a local run with Actions. |
| High | Arbeitsagentur stores listings even if detail retrieval fails or exhausts the cap, then skips details for known IDs. | A short listing may score and alert before required car, language, or hours information is fetched. Later runs cannot repair it through the normal ingestion path. |
| High | Canonical dedupe is first arrival by title and company, before matching. | Two generic supermarket listings in different towns can share a key. The farther listing can become canonical and prevent a suitable later listing from being scored. Preserve the agreed key for sends and select a suitable canonical listing before delivery. |
| Medium | Notification failure can look healthy. | If Telegram returns a valid rejection, `notify.send` returns an empty list. The runner reports zero delivered and exits successfully. A Telegram-only health message cannot notify you when the Telegram credentials themselves fail. |
| Medium | Short-term cloud verification is an external acceptance check. | Confirm GitHub repository privacy, scheduled runner health and Telegram delivery from actual workflow runs. Run the independent failure notification check too. |

The offline Python fixture suite exercises collector parsers and pipeline reruns. This review also checks the web CI command, which runs the unit tests only. Add the build or typecheck to CI so server actions and App Router routes are checked on each merge.
