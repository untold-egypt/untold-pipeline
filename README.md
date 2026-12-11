# Untold Egypt - self-hosted pipeline

One word from the owner's phone produces and publishes one Short to the channel. No computer, no card,
no paid service. Everything below runs on free accounts that are his.

## One message, one video

A trigger is read once and turned into a request in `state/pending.json` in the same
step that advances the Telegram offset, before any video work starts. From then on
the request is what matters: every fire retries it until it publishes or gives up
after three attempts and tells him in Arabic. A second fire can never read the same
message again, and a run that dies mid-video does not swallow his request.

`tests/test_pending.py` is the proof: it stubs Telegram, the produce step and the
state directory, and checks the claim, the block on a second message, the retry,
the give-up, and the daily-quota path.

## How it works

1. He sends **فيديو** to his own Telegram bot. A bare word means "next topic from the queue"; the word
   followed by text means "that topic instead".
2. A GitHub Actions job wakes every 15 minutes, polls the bot, and if the trigger is waiting it runs the pipeline.
3. The pipeline: next topic from `series/topics.json` -> script (Gemini) -> fact-check -> real photographs
   from Wikimedia Commons with a licence and a named maker -> narration (Gemini TTS, Charon) -> ffmpeg
   assembly to 1080x1920 -> upload to YouTube as public -> outside check that it is really live -> Telegram
   reply with the link.
4. The job commits `series/topics.json` and `state/` back to the repo, so the next run picks the next topic.

## The fact-check gate

Tested in both directions (`python3 tests/test_factcheck.py`, needs network, no
API key). A verbatim quote from the cited page scores 1.00 and the shot is
kept; a swapped word still scores 0.95; a paraphrase scores about 0.3 and a
fabricated line about 0.2 and both are dropped. The matcher anchors on the
quote's longest word, not its first word, so a model that rewords the opening
of a real sentence is not silently thrown away.

The model is not trusted with the check. Every claim in the script must carry a source URL and a quoted
line, and the pipeline fetches that URL (falling back to the Wayback Machine copy of the same URL when the
site refuses a direct read) and looks for the quoted line on the page. A claim whose page will not load,
whose domain is not on the allowed list, or whose quote is not on the page is dropped, and the shot that
carries it is dropped with it. If fewer than four shots survive, nothing is published and he gets a message
saying so. The result is `factcheck.md` next to every video.

This is stricter than asking a model to check itself, but it is not a guarantee of truth: a source can be
wrong, and a quote can be real but misleading. That limit is stated to the owner.

## What lives where

- `series/untold_egypt.json` - the series config: channel, niche, format, voice and delivery, caption and
  credit style, upload settings, description template, fact-check rules, trigger word.
- `series/topics.json` - the queue. `next_id` is what the next bare **فيديو** will produce.
- `series/published.json` - what is already live on the channel.
- `pipeline/` - the code. `python -m pipeline.run --produce --dry-run` builds a video without uploading.
- `state/` - the Telegram offset, committed so a restart does not replay old messages.

## Who the bot answers

The bot answers exactly one Telegram user: **2127606842** (Omer). This is not a
check that can be forgotten in one place. `pipeline/telegram.py` drops every
update whose `from.id` or `chat.id` is not that number, before any other code
sees it, and it consumes the update so a stranger's message is never replayed.
`send()` refuses any chat that is not him. A stranger who finds the bot gets
silence: no reply, no topic started, no error message. `TELEGRAM_ALLOWED_USER_ID`
overrides the id if it ever has to change.

## Secrets (GitHub repository secrets)

| name | what it is |
| --- | --- |
| `GEMINI_API_KEY` | one AI Studio key, used for the script, the check and the narration |
| `TELEGRAM_BOT_TOKEN` | the bot the owner created with BotFather |
| `TELEGRAM_CHAT_ID` | the owner's chat id, learned from his first message to the bot |
| `YT_CLIENT_ID`, `YT_CLIENT_SECRET` | the OAuth client for the channel |
| `YT_REFRESH_TOKEN` | issued once against the channel, non-expiring only while the OAuth app is published |

## Limits worth knowing

- Free tier on the AI Studio key: text 15 requests a minute and 500 a day; TTS 3 a minute and **10 a day**.
  A video uses one text call per shot plus one per claim, and one TTS call per shot. Ten TTS calls a day is
  the real ceiling: one video a day, comfortably.
- Google Search grounding is not available on the free project (it answers 429), which is why the
  fact-check fetches pages itself instead of asking the model to search.
- YouTube Data API default quota: 100 `videos.insert` calls a day, separate from the 10,000 unit pool.
- Uploads from an unverified API project are not forced private; Google's upload guide says so explicitly.
  The OAuth consent screen does have to be published (not left on "Testing") or the refresh token dies
  after 7 days.
- The workflow needs a repo commit at least every 60 days or GitHub disables the schedule; the state commit
  does that on every run.

## If something breaks

The bot replies "Stopped, nothing published: <reason>" and the job fails. Nothing is published on a failure
path: the upload is the last step, and a video that cannot be verified public is reported, not announced.
