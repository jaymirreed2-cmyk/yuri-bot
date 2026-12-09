# Yuri bot (v1)

On-demand Yuri GIFs for Femboy Order. No AI anywhere — GIF submissions
+ embeds only. Separate bot from the main Kumie bot: its own token, its
own process.

## Commands (slash only)

| Command | What it does |
| --- | --- |
| `/yuri` | Serve a random approved GIF from the library as an embed. |
| `/yuri-kiss` | Kiss a member with a random GIF from the library's `kiss` category. |
| `/submit` | Submit a GIF (attachment or URL) for the library. |

`/submit` takes exactly one of `attachment` / `url`. With approval-first
(the default), the GIF lands in a private staff review queue as a card
with **Approve** / **Deny** buttons. Approved → posted as an embed to the
public feed channel, credited to the submitter, and added to the library.
Denied → file deleted, no public trace.

## Quickstart

```bash
python3 -m venv venv
venv/bin/pip install -r requirements.txt
cp .env.example .env   # fill in the token + channel IDs
venv/bin/python bot.py
```

The bot logs `Logged in as …` and the library size on startup. Slash
commands sync to `GUILD_ID` when set (instant), otherwise globally
(can take up to an hour to appear).

For development / tests:

```bash
venv/bin/pip install -r requirements-dev.txt
venv/bin/python -m pytest tests/ -q
```

## Config

| Variable | Required | What it is |
| --- | --- | --- |
| `DISCORD_TOKEN` | yes | Bot token (Developer Portal → Secure Vault, never chat) |
| `FEED_CHANNEL_ID` | yes | Public channel approved GIFs post to |
| `REVIEW_CHANNEL_ID` | yes | Private staff channel for review cards |
| `GUILD_ID` | no | Guild for instant command sync |
| `SUBMISSIONS_CHANNEL_ID` | no | If set, `/submit` only works in that channel in-guild |
| `YURI_TAG_ROLE_ID` | no | Config hook only — tag perk undecided, no behavior in v1 |
| `APPROVAL_REQUIRED` | no | `true` (default) = review queue; `false` = straight to feed |
| `YURI_DATA_DIR` | no | Data dir, default `data` |
| `YURI_SEED_FILE` | no | Seed file, default `seed_library.json` |

Both install contexts are enabled day one: guild installs and user
installs (`allowed_contexts` guild + DM + group DM, `allowed_installs`
guild + user). Member cache is OFF; the bot uses the `guilds` intent
only.

## Seeding the library

`seed_library.json` holds the seed list in the current shape:

```json
{"gifs": [{"url": "https://…/kiss.gif", "category": "kiss"}, …]}
```

The v1 `{"urls": [...]}` shape still works — those entries get
category `"general"`. Each URL is fetched through the DNS-pinned
intake path, validated with Pillow, and stored as a library file with
its category. Duplicates are skipped. Categories are free-form
strings; the commands use them to filter — `/yuri-kiss` serves only
`kiss` rows, `/yuri` serves everything. Approved `/submit`
submissions land in `general` (no category picker in v1).

The library is stocked (36 GIFs: 16 kiss, 14 hug, 6 general, all
from Tenor, each viewed and curated SFW). Run the seeder to
(re)stock after editing the file:

```bash
venv/bin/python seed.py
```

## Submission safety (reused from the main bot's meme intake)

- **Pillow normalization**: known formats preserved (GIFs keep their
  animation); anything else Pillow reads converts to PNG.
- **20 MB cap** on submissions (attachments and URL fetches alike).
- **Videos rejected**: video containers (FLI/MPEG/PDF) and
  `video/*` attachments are refused; the encoded bytes, not the
  extension or MIME type, decide what a file is.
- **URL fetches DNS-pinned**: `url_pins.py` is the main bot's
  `meme_submission_urls.py` — public IPs only, private/loopback
  destinations rejected, redirects re-pinned hop by hop (max 3).
- **Decompression-bomb guard** + per-frame pixel cap + 500-frame cap.

## Review queue

- Staff = anyone with **Manage Messages** in the review guild. The
  review channel itself should be staff-only; the permission check is
  the second gate.
- Review cards are persistent views: buttons keep working across bot
  restarts. Which submission a button acts on is recovered from the
  review message id.
- Approving posts the GIF to the feed and marks the card decided
  (green). Denying deletes the file and marks the card decided (red).

## Straight posting (the one-line flip)

Set `APPROVAL_REQUIRED=false` in `.env` and `/submit` skips the queue:
same intake validation, then straight into the library + feed post.
No code change needed.

## Data layout

```
data/
  yuri.sqlite3          # library + submissions tables
  media/
    pending/            # not-yet-reviewed submission files
    library/            # approved GIFs, named <sha256>.<ext>
```

## What's NOT in v1 (separate later bot)

Bot B — Yuri interactions (`/hug`, counters, `/couple`, `/confess`)
— is a separate bot that will share this library. (This bot's
`/yuri-kiss` is a one-shot kiss GIF; Bot B's `/yurikiss` is the
deeper RP interaction with reply-button chains — different command,
different bot.) The meme bot is also separate. The Yuri-tag perk is
an open decision with only a config hook (`YURI_TAG_ROLE_ID`) here.

## Still needed from Kumie

See `~/workspace/goals/yuri-bot-activation-and-announcement-auto-publish/files/yuri-bot-v1-build-note.md`.
