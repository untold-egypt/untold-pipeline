# Handover: how this channel is produced

Written 11 December 2026 for whoever runs the pipeline next. Read this before touching anything.

The channel is Untold Egypt, `https://www.youtube.com/@untold_egypt_history` (`UClvl6LagJiqtYFNQZ2LZLaA`).
Owner: Omer Suleiman. He is blind and uses TalkBack on Android, so every message the bot sends him is
Egyptian Arabic, and nothing user-facing should assume he can see a screen.

## The one rule that outranks everything

Every topic and every piece of information must be completely real. If a topic cannot yield enough real,
checkable material, drop it and move to the next one. Never publish a thin video to keep a schedule.
This rule beats volume, always. The fact gate below is what enforces it, and the gate is not to be loosened
to make numbers look better.

## Where things live

- Pipeline repo: `https://github.com/untold-egypt/untold-pipeline` (public, branch `main`)
- Policy site and privacy page: `https://untold-egypt.github.io/`
- Local working copy used tonight: `/downloads/untold-pipeline` (secrets and state are gitignored)
- Repo secrets, names only: `GEMINI_API_KEY`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`,
  `YT_CLIENT_ID`, `YT_CLIENT_SECRET`, `YT_REFRESH_TOKEN`. `YOUTUBE_API_KEY` is deliberately unset:
  publishing is verified with oEmbed instead, so no extra quota is spent.
- The Gemini key for local runs is the file `/tmp/aistudio_key`; the Google AI Studio key itself is also in
  the user's vault as "Google AI Studio API key (Untold Egypt)". The YouTube refresh token is in the vault as
  "YouTube refresh token (Untold Egypt)" and is proven to survive a cold start.

Never put a key, token or client secret in a message, a todo, a commit, a log or a chat channel. Read it from
the vault or from a file.

## How one video is made

The workflow is `.github/workflows/produce.yml` on GitHub Actions. It is dispatched manually or by a caller.

The `schedule` cron does fire here, but at GitHub's own throttled pace, not the five minutes the expression
asks for: on 11 December there were six schedule runs, between 04:10 and 12:49 UTC, roughly every one and
three quarter hours. A fire can also die on a transient network error (one did, on the Telegram claim step,
with a connection reset); the claim ledger means nothing is lost, the next fire reads the same message again.
Because the timing is that loose, a precise publish slot cannot rely on the cron: dispatch explicitly.

Inputs:

- `mode`: `poll` (read his Telegram trigger), `produce` (build the next queued topic), `publish`
  (put an already reviewed video live)
- `publish`: `yes` or `no`. Use `no` to build a video for review without uploading it.
- `run_id`: only for `mode=publish`; the run whose video artifact should go up
- `topic`: optional for `mode=produce`. Plain text picks a one-off topic; `Title | Wikipedia article`
  pins the exact article, which is how you stop the resolver picking the wrong page.

What a produce run does, in order (`pipeline/run.py`):

1. Picks the topic from `series/topics.json` (the one named by `next_id`, else the first queued one).
2. `pipeline/script.py: source_sentences` fetches the topic's Wikipedia article and cuts it into numbered
   sentences. If the topic has an `article` field, that article is used outright. Otherwise it searches.
   Definitions ("also known as"), broken run-ons and method sentences ("x-ray fluorescence analysis shows")
   are dropped: they are unlistenable when spoken.
3. `script.pick_hook` asks the model for the single strangest concrete fact in the list, with three candidate
   spoken versions. The code takes the first candidate that is a clean sentence: no percentages, no
   "proves", "is believed", "indicative of", and it must name the subject. That line becomes shot one, fixed
   in code, quoting its source sentence word for word.
4. The script model writes 8 to 10 shots, each on a different numbered sentence, 15 to 22 words per shot.
   Numbers from the opening belong in shot two.
5. `script.factcheck` is the gate. Every claim must carry a source URL and a quote; the pipeline fetches that
   page and looks for the quote. A quote that does not match is repaired once by asking the model to copy a
   real sentence out of the fetched page, then re-checked. A claim that still fails, or whose quote does not
   support it, is dropped together with its shot. Fewer than four surviving shots means nothing is published.
6. Images come from Wikimedia Commons (`pipeline/images.py`). Candidates are ranked by how many of the
   query's own words the file title and description name, and a shot whose query nothing on the page
   matches loses its image and is dropped. That ranking is not cosmetic: on 11 December the first
   Commons hit that passed licence and width gave a video called "Cats in Ancient Egypt" six shots and
   not one cat, including an amulet of the god Nefertem over a line about cat-head amulets. Narration
   comes from Edge TTS
   (`pipeline/narration.py`, voice en-US-AndrewNeural, rate -12%), with Gemini PCM as a logged fallback.
   Rendering is `pipeline/render.py` (ffmpeg, 1080x1920).
7. Tags are built per video (series tags plus the topic's own words). The description opens with that video's
   own first spoken line and its scene captions, then the sources block.
8. If the run was told not to publish, it stops here and the workflow keeps `final.mp4`, `narration.wav`,
   `factcheck.md`, `sources.md`, `script_en.txt`, `script_ar.txt`, `title.txt`, `description.txt` and
   `topic_id.txt` as an artifact named `video-<run_id>`.

## How to publish with the review step

1. Dispatch `mode=produce` with `publish=no`.
2. Read the run log for the line `first line: ...` and the built duration. Download the artifact and listen to
   `narration.wav` before it goes anywhere (`tools read` transcribes it). Read `factcheck.md`.
3. If it is good, dispatch `mode=publish` with `run_id` set to that build's run id. Watch the frames, not
   only the words: the description lists the scenes that survived, so a section it promises is a section
   that is really in the cut. That uploads the artifact
   and then marks the topic published in `series/topics.json` and advances `next_id`.
4. Verify from outside: `https://www.youtube.com/oembed?url=https://www.youtube.com/watch?v=<id>&format=json`
   returning 200 with the right title is the proof it is public. Studio state is not proof.

Never publish a cut you have not heard. The ear is the only quality check this channel has.

## The queue

`series/topics.json`. Each topic has `id`, `title_en`, `angle`, `anchor`, `status`, `used`, and optionally
`article` (the exact Wikipedia title). `next_id` names what the next produce run takes.

Add topics with `article` filled in. Without it the search can resolve several different topics to the same
page, which is how the channel once ended up with four videos from one village.

Deferred topics stay in the file with `status: deferred` and `used: true` so they are skipped but not lost.

## Standing rules

- Facts only, and every sentence traceable to a numbered source sentence. The gate is not negotiable.
- A thin topic is dropped, not padded.
- One video a day, published between 18:00 and 20:00 Cairo. No bursts: YouTube's daily upload cap for this
  channel was reached after nine uploads in a day, and a run of near-identical uploads is the shape the
  duplicate filters act on.
- Every message the bot sends Omer is Egyptian Arabic, including failures (`messages_ar` in
  `series/untold_egypt.json`).
- Never solve or bypass a captcha. If one blocks a step, stop and report it.
- Do not re-enable the Apps Script five-minute trigger in his Google account. Its `GH_TOKEN` script property
  was deleted on 11 December; if the trigger is ever switched back on, a fresh token has to be put in then.
  Drive production by dispatching the workflow.
- Titles use the name people search (Tutankhamun, not Tutankhaten). `script.common_names` enforces the map.

## Known issues and gotchas

<<<<<<< Updated upstream
- **YouTube upload cap.** `uploadLimitExceeded` ("The user has exceeded the number of videos they may
  upload") is a rolling 24-hour limit per channel, counted across desktop, mobile and the API. Measured on
  this channel on 11 December: **ten uploads in a rolling 24 hours**. The channel reached ten and the first
  slot freed at about 01:40 the next morning, so it is a rolling window, not a midnight-Pacific reset. Do not
  retry in a tight loop; try once, and if it refuses, try again at the next slot. Verification would raise the
  ceiling, but the owner decided not to verify: at one video a day the cap is not binding.
- **The image picker does not check the subject.** `pipeline/images.py` takes the first Wikimedia Commons hit
  that passes licence and width, so a video about cats can come back with no cats in it. The 11 December cats
  build had six shots and not one cat, including a Nefertem amulet over a line about cat-head amulets. This is
  being fixed by the durable publisher; do not duplicate the fix, but check the images in the artifact before
  publishing anything.
- **No reliable clock.** The cron fires, but at unpredictable intervals of up to a couple of hours, so it
  cannot hold an 18:00-20:00 slot. Either a durable publisher dispatches at the slot time, or the slot slips.
=======
- **YouTube upload cap: ten in a rolling 24 hours.** `uploadLimitExceeded` ("The user has exceeded the
  number of videos they may upload") is counted across desktop, mobile and the API, and it is **not** a
  midnight reset: on 11 December ten uploads went through and the eleventh was refused at 05:38 UTC and
  again at 08:05 UTC, the second one after midnight Pacific. `state/published_log.json` is the ledger,
  written the moment an upload returns an id, and `pipeline/quota.py` makes a run stop before it builds
  anything when the last 24 hours already hold ten. The first ten entries were backfilled from
  `series/topics.json` and the channel, so their times are close but not exact. Verification would raise
  the ceiling but the owner decided not to verify: at one video a day the cap is not binding.
- **The cron does fire, irregularly.** The `schedule` block in `produce.yml` is real: five schedule runs
  fired on 11 December (05:56, 07:47, 09:34, 11:15 and 12:49 UTC), roughly every one to two hours, and
  not at the five-minute cadence the cron asks for. So his Telegram word is answered on its own, but a
  run cannot be relied on to start at a chosen clock time. The 18:00 slot is still dispatched by hand;
  if nothing dispatches it, nothing publishes at 18:00.
>>>>>>> Stashed changes
- **Thin articles make short videos.** A short article can pass the gate with four or five shots and land
  around 35 seconds. That is acceptable; padding it would break the first rule.
- **Two-repo copy.** The local copy is at `/downloads/untold-pipeline`. The remote is the source of truth;
  fetch and rebase before pushing.

## Tests

`tests/test_pending.py` covers the claim/retry ledger. It needs no network and no test runner.
Run it before changing `run.py`, and expect `all checks passed`:

    python3 tests/test_pending.py
