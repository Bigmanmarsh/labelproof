# Bug hunt: user stories

Run 14–15 Dec 2026, using the same method as our earlier builds. Each story is a whole journey, walked end to end, with things deliberately going wrong, because bugs hide where steps join up.

How each story was checked:

- **Live**: against the hosted engines (HydraDB 0.5.0 on Hugging Face), through the real page.
- **API**: direct calls to the live engine with hostile or odd input.
- **Code**: read through where a browser can't easily fake it.

## The stories

| # | Story | What could go wrong |
|---|---|---|
| 1 | **Judge with 2 minutes**: opens the site, clicks the examples | dead ends, slow or broken engine, nothing to try |
| 2 | **First-time patient**: brand names, lowercase, typos | wrong medicine matched, misspelling treated as "safe" |
| 3 | **Returning visitor**: comes back days later | engines asleep, spinner forever |
| 4 | **Impatient**: asks again before the first answer arrives | an old answer shown under a new question |
| 5 | **Odd input**: empty, 2 letters, 20,000 letters, broken JSON, bad dates | crashes, raw error objects on screen |
| 6 | **Outage**: one engine down, both down, an engine returns errors | site dead, wrong message |
| 7 | **Phone**: every tab at 375 px | sideways scroll, unreadable results |
| 8 | **Messy medicine list**: 1 item, 11 items, duplicates, medicines we don't hold | false "no interactions" reassurance |
| 9 | **Time traveller**: "read the label as it was on" with past, future and invalid dates | today's change note mixed into an old answer |
| 10 | **Attacker**: injected HTML, forged headers, junk requests, path tricks, leaked keys | script runs, rate limit dodged, daily budget burned, secrets exposed |

## Findings

| # | Story | Found | Should be | Severity | Status |
|---|---|---|---|---|---|
| F1 | 6 Outage | Every request hung: the health check counted the whole graph (~1 min on HydraDB), and the graph client takes one call at a time, so our own monitor queued every question behind it | Health answers instantly | High (dead site) | **Fixed** (9b62bf0) |
| F2 | 6 Outage | Main engine failed to start: "No @spaces.GPU function detected during startup", because downloading the code took longer than Hugging Face waits | Starts every time | High | **Fixed**: the GPU stub is declared before the download (a3d5a15) |
| F3 | 2 First-time patient | "aspirin" in the medicine list matched a different product (carisoprodol and aspirin) | Exact names only; never swap a medicine | High (wrong safety answer) | **Fixed** (cf133c1) |
| F4 | 8 Messy list | Medicines we don't hold (e.g. warfarin) were skipped silently, and the page still said "none of these labels names another medicine" | Say plainly which medicines were not checked | High (false reassurance) | **Fixed**: yellow "Not checked" box (cf133c1) |
| F5 | 2 First-time patient | A misspelled deferral medicine ("Plavicks" for Plavix, a 14-day wait) showed a green "Not on the list" | Unrecognised names are never shown as safe | High (could donate when they shouldn't) | **Fixed**: "Name not recognised, check the spelling" |
| F6 | 10 Attacker | Rate limit keyed on the first X-Forwarded-For entry, which the client can forge: 32 requests with rotating fake addresses all went through (same address: blocked at 31) | Use the entry the host's proxy adds | High (limit bypass) | **Fixed**: last entry used |
| F7 | 10 Attacker | Every POST, even invalid ones that cost nothing, counted toward the 3,000/day budget, so junk requests could switch off live answers for everyone | Only answered questions count | High (denial of service) | **Fixed**: only successful /api/ask calls count |
| F8 | 4 Impatient | A slow earlier answer could arrive after a newer one and replace it, so the answer on screen belonged to a different question | Only the newest request draws | High (wrong answer shown) | **Fixed**: per-tab request counter; tested live with two questions fired back to back |
| F9 | 5 Odd input | Server validation errors are lists of objects; the page would show "[object Object]" | Plain sentence | Medium | **Fixed**: errors turned into plain messages |
| F10 | 5 Odd input | An input error (e.g. a 2-letter question) was treated as "engine down": the page tried the other engine, then said "the live engine is waking up" | Show the input problem directly | Medium | **Fixed**: 4xx errors are final; short input checked before sending |
| F11 | 6 Outage | A one-off server error (500) from one engine was shown to the user instead of trying the other engine | Fail over on any server error | Medium | **Fixed** (ccf2893) |
| F12 | 6 Outage | "What changed" had no loading message and no error handling: on a failure nothing happened | Loading state and a plain error | Medium | **Fixed** |
| F13 | 8 Messy list | More than 10 medicines produced a raw validation error | Plain limit message | Low | **Fixed** |
| F14 | 3 Returning visitor | Free Spaces sleep after 48 h idle; waking means a ~15 min rebuild | Engines stay awake through judging | Medium | **Fixed**: keep-awake ping every 6 h (.github/workflows/keep-awake.yml); recorded answers cover the gap |

Stories with no new bugs:

- **5 Odd input (server)**: empty, too short, 20,000 characters, broken JSON, invalid dates, 500-item lists and non-list bodies are all refused with 4xx; none reach the model.
- **9 Time traveller**: a 2025 date answers from the 2022 orlistat label ("Yes, contraindicated") with no 2026 change note mixed in; 1900 says no label was in force; 2099 uses today's label.
- **10 Attacker (page)**: HTML/script typed into every box renders as plain text (nothing executed); path traversal and /.env return 404; no keys anywhere in the git history.
- **7 Phone**: no horizontal scroll at 375 px, including the new warning boxes.
- **1 Judge**: every example button has a recorded answer (950 in total), so the site answers even with both engines down.
