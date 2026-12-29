# Free Game Blog & Telegram Automation

[🇹🇷 Türkçe](README.md) · 🇬🇧 English

Finds **free games** on the Epic Games Store, Steam and GOG from the stores' own data, prepares a **bilingual (English + Turkish) draft post** on Blogger, and once you publish the post, shares it **in English on your Telegram channel**. Everything runs on GitHub Actions: no server, no cost.

Live example: blog [freesteamkeyalma.blogspot.com](https://freesteamkeyalma.blogspot.com/) · Telegram [t.me/freegamedealsdaily](https://t.me/freegamedealsdaily)

## How it works

```
 Epic / Steam / GOG          Blogger                         Telegram channel
 (official store data)       (draft → you publish)           (English post)
        │                           │                              ▲
        ▼                           ▼                              │
 daily-check.yml ──draft──▶   Drafts ──you click "Publish"──▶ telegram-share.yml
 (05:30, 11:30, 19:30)                                        (every 2 hours)
```

1. **`Ücretsiz oyunları kontrol et`** (`.github/workflows/daily-check.yml`) scans the stores 3 times a day, 05:30, 11:30 and 19:30 Turkey time (started by the Telegram workflow at those times) and creates a Blogger **draft** for a new game. It never publishes anything itself and drafts every Epic and GOG game it finds; for Steam it creates at most `steam_max_drafts_per_run` drafts per run and the rest follow on later runs.
2. **You** review the draft in Blogger and publish it.
3. **`Blog yazılarını Telegram'da paylaş`** (`.github/workflows/telegram-share.yml`) reads the blog's **published** posts every 2 hours (01:30, 03:30 … 23:30 Turkey time; triggered by cron-job.org, see below) and sends any post not shared yet to the channel. Drafts are never shared. When a timed offer has less than 24 hours left, it posts one "last chance" reminder in the channel (as a reply to the original post).

If a workflow fails, the bot sends a private message with the run link to the user in the `TELEGRAM_ADMIN_CHAT_ID` secret (that user must send `/start` to the bot once).

Two state files prevent duplicates; the workflows commit them to the repository:

- `data/seen.json`: offers already drafted, daily translation usage and translation failures.
- `data/telegram_sent.json`: blog posts already sent to Telegram (created by the first Telegram run).

## Sources

Only first-party store data is used: no aggregators such as GamerPower, no giveaway or key sites.

| Source | What is read | Notes |
| --- | --- | --- |
| **Epic Games Store** (`epic`) | Free games / promotions service (Turkey region) | Full games only (no DLC, demos or bundles), active, with an end date and a verified price of 0. |
| **Steam** (`steam`) | Free-to-Play catalogue (Turkey) + app details API | Free games released within the last `steam_recent_release_days` (10) days; the search stops at the first older result. No review-count requirement. Prologues, desktop pets, idle/colouring apps and utilities are filtered out. |
| **GOG** (`gog`) | The giveaway banner on the gog.com home page (`GIVEAWAY_SECTION`), with 100%-off catalogue games as a fallback | GOG giveaways keep their normal price in the catalogue, so the home-page section is read. It also provides the end date. |

These store APIs are not documented contracts. If a store changes, that source adds a note to the run summary while the others keep working; `dry_run` shows which part broke.

Prime Gaming, PlayStation, itch.io, Ubisoft, EA, Humble, Fanatical and Game Pass are intentionally not included: there is no public first-party data, or the offer needs a subscription.

## Blog post

- One post, two languages: **🇬🇧 English · 🇹🇷 Türkçe** jump links at the top, the English section (`#en`) first, the Turkish section (`#tr`) below.
- The cover image comes only from the store's own image host, with alt text.
- Offer type, end date, genre, language support, system requirements (when available), store link and "how to claim" steps. Nothing that is not in the source is added.
- A short store description (up to 500 bytes) that is not Turkish is translated to Turkish with the free **MyMemory** service; if the store only has Turkish text, it is translated to English. Only public store text is sent. The anonymous limit of 5,000 characters a day is tracked in `data/seen.json`. A game whose translation fails verification 3 times is skipped.
- Labels are added automatically (store, genre, "Ücretsiz Oyun", "Süreli Kampanya"/"Süresiz Ücretsiz").
- A hidden `.fgd-meta` block in the post carries data for Telegram (price, store, end date, English description).
- The Blogger API cannot fill the "Search Description" field; a 150-character suggestion is shown in the Actions run summary to paste manually if you want.

## Telegram message

Each published post is sent to the channel **in English only**, as one message:

- The cover image with a store-logo badge (Steam, Epic Games, GOG; logos in `assets/store-logos/`).
- Title and store, **Price:** ~~regular price~~ ➔ FREE, **Platform**, **Availability** (end date or "Free to Play"), a short English description.
- A **🎁 Claim Free Game** button that opens the blog post.

The first run only records the posts already live, so the channel is not flooded with old posts. At most 5 messages are sent per run.

## Setup (for your own blog and channel)

You need a GitHub account, a Blogger blog, a Google Cloud project, a Telegram channel, and Python 3.11+ on your computer (only to create the OAuth token once).

### 1. Copy the repository

1. **Fork** this repository (or copy it). GitHub Actions is free for public repositories.
2. For a clean start, set `data/seen.json` to `{"seen": {}}` and delete `data/telegram_sent.json` if it exists. Otherwise games this blog already handled count as "seen" for you too.
3. Edit `config.json` (see [Settings](#settings-configjson)). At minimum, set `telegram_chat_id` to your channel.

### 2. Blogger API and OAuth

1. In the [Google Cloud Console](https://console.cloud.google.com/), create a project and enable **Blogger API v3** under **APIs & Services → Library**.
2. Configure the **OAuth consent screen** (External; add your own Google account as a test user).
3. **Credentials → Create credentials → OAuth client ID → Desktop app.** Note the Client ID and Client secret.
4. Create the refresh token on your computer:

   ```bash
   python -m venv .venv
   source .venv/bin/activate          # Windows: .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   export GOOGLE_CLIENT_ID="..."       # Windows: $env:GOOGLE_CLIENT_ID="..."
   export GOOGLE_CLIENT_SECRET="..."
   python scripts/oauth_setup.py
   ```

   A Google consent page opens in your browser; approve it with the account that owns the blog. The printed value is your `GOOGLE_REFRESH_TOKEN`. The script writes nothing to disk.
5. **Blog ID:** the number in the Blogger dashboard URL (e.g. `https://www.blogger.com/blog/posts/1234567890123456789`).

> While the OAuth consent screen is in "Testing", Google may expire the refresh token after 7 days. For long-term use, set it to "In production" (no verification is needed for your own account; you only see an "unverified app" warning).

### 3. Telegram bot and channel

1. Send `/newbot` to [@BotFather](https://t.me/BotFather) and pick a name and username. The **bot token** it gives you is `TELEGRAM_BOT_TOKEN`.
2. Create your channel (a public channel has an address like `@yourchannel`).
3. Channel → **Administrators → Add admin** → pick the bot and give it at least **Post messages** (edit/delete optional).
4. Set `telegram_chat_id` in `config.json` to `"@yourchannel"`. For a private channel use its numeric ID starting with `-100…`.

### 4. GitHub secrets

In the repository: **Settings → Secrets and variables → Actions → New repository secret**:

| Secret | Where from | Used by |
| --- | --- | --- |
| `BLOGGER_BLOG_ID` | Blogger dashboard URL | both workflows |
| `GOOGLE_CLIENT_ID` | Google Cloud OAuth client | both workflows |
| `GOOGLE_CLIENT_SECRET` | Google Cloud OAuth client | both workflows |
| `GOOGLE_REFRESH_TOKEN` | output of `scripts/oauth_setup.py` | both workflows |
| `TELEGRAM_BOT_TOKEN` | @BotFather | Telegram sharing |
| `TELEGRAM_ADMIN_CHAT_ID` | Your own Telegram user id (a number) | Optional: failure alerts |

**Never put a token, password or secret in the repository, an issue, a chat or a screenshot.** The code is public; only GitHub Secrets hold the values.

### 5. Enable the workflows and test

1. **Settings → Actions → General → Workflow permissions:** choose **Read and write permissions** (so the state files can be committed).
2. Enable the workflows in the **Actions** tab. Scheduled workflows are disabled in forks by default.
3. **Actions → Ücretsiz oyunları kontrol et → Run workflow → dry_run**: lists the offers found and writes nothing.
4. Run it again without dry_run and check **Blogger → Drafts**.
5. **Actions → Blog yazılarını Telegram'da paylaş → Run workflow** for the first run (records existing posts). To see the format, run it with **test_latest** to send the newest post to the channel once.

From then on, all you do is review and publish the drafts in Blogger; they reach the channel within 2 hours.

### Scheduler: cron-job.org

GitHub's own schedule can run hours late or not at all, so the free [cron-job.org](https://cron-job.org) starts the Telegram workflow every 2 hours; the 05:30, 11:30 and 19:30 calls also start the store scan.

1. GitHub → Settings → Developer settings → **Fine-grained personal access tokens** → new token: only this repository, permission **Actions: Read and write**.
2. New cron-job.org job: every 2 hours at half past odd hours (`30 1,3,5,7,9,11,13,15,17,19,21,23 * * *`), time zone Europe/Istanbul.
   - URL: `https://api.github.com/repos/<owner>/<repo>/actions/workflows/telegram-share.yml/dispatches`
   - Method **POST**, body `{"ref":"main"}`
   - Headers: `Accept: application/vnd.github+json`, `X-GitHub-Api-Version: 2022-11-28`, `Authorization: Bearer <token>`
3. A successful request returns **204** and a `workflow_dispatch` run appears in the Actions tab.

## Settings (`config.json`)

| Key | Default | Meaning |
| --- | --- | --- |
| `enabled_sources` | `["epic", "gog", "steam"]` | Sources to scan. |
| `publishing_enabled` | `true` | `false` turns draft creation off (scanning still runs). |
| `draft_only` | `true` | Safety lock; the program refuses to run unless it is `true`. Posts are always drafts. |
| `steam_max_drafts_per_run` | `5` | Maximum Steam drafts per run (no limit for Epic and GOG). |
| `steam_fallback_enabled` | `true` | When a scan finds no new game at all, one Steam game is drafted anyway: first the most-reviewed free-to-play game from the last 30 days that is still below the review threshold, otherwise a popular free-to-play game never posted before. The F2P tag, Latin-title and junk filters still apply. |
| `steam_fallback_min_reviews` | `10` | Minimum reviews for a fallback game picked from new releases. |
| `campaign_safety_hours` | `2` | Offers ending sooner than this are not drafted. |
| `steam_recent_release_days` | `10` | Maximum age of Steam F2P games, in days. |
| `timezone` | `Europe/Istanbul` | Time zone for dates in the blog post. |
| `telegram_enabled` | `true` | `false` makes the Telegram workflow send nothing. |
| `telegram_chat_id` | `@freegamedealsdaily` | Channel username (`@channel`) or numeric ID. |

## Approval from the admin panel

Games approved in the **Blog** tab of the admin panel are published by `.github/workflows/panel-publish.yml` (`src/panel_publish.py`): the bot's waiting draft if there is one, otherwise a post written from the panel's data. Telegram/Facebook sharing starts right after. Telegram, the Turkish Page and the English Page can each be left out; the choice is kept in the post's hidden data block (`data-channels`). A game whose post is already live is never published twice. Results go to `data/panel_posts.json`. Publishing by hand in Blogger still works as before.

Posts written by hand in the same tab (**Özel gönderi**: picture, Turkish/English text, optional vote) are shared by `.github/workflows/panel-post.yml` (`src/panel_post.py`). They do not go on the blog. Telegram gets a real poll; the Facebook API offers no poll for Page posts, so there the options become a numbered list and people vote in the comments. A place never gets the same post twice; results go to `data/panel_custom.json`.

## Manual run options

| Workflow | Option | What it does |
| --- | --- | --- |
| Ücretsiz oyunları kontrol et | `dry_run` | No Blogger writes, no translation, `seen.json` unchanged; lists the offers found. |
| Blog yazılarını Telegram'da paylaş | `dry_run` | Sends nothing, state unchanged; lists the messages it would send. |
| Blog yazılarını Telegram'da paylaş | `test_latest` | Sends the newest published post to the channel once, without recording it (format check). |

Locally: `python -m src.pipeline --dry-run` and `python -m src.telegram_share --dry-run` (with the matching environment variables set).

## Tests

Offline unit tests run before every draft run:

```bash
python -m unittest discover -s tests -t .
```

They use sample store responses and cannot prove the live endpoints are unchanged; use `dry_run` for that.

## Adding a store

1. Create `src/sources/<name>.py` with `fetch(seen, problems, config) -> list[Offer]` and call `register(Source(...))` at the end. The rules are at the top of `src/sources/registry.py`: first-party data only, verified zero price, no DLC/demos/bundles, and on failure add a note to `problems` and return an empty list.
2. Import the module in `src/sources/__init__.py`.
3. Add its key to `enabled_sources` in `config.json`.
4. Add tests with sample responses to `tests/test_sources.py`; check live behaviour with `dry_run`.
5. Optionally add the store to `src/store_badge.py` and its logo to `assets/store-logos/` for the Telegram badge.

## Project layout

```
.github/workflows/daily-check.yml     3 times a day: scan stores, create Blogger drafts
.github/workflows/telegram-share.yml  Every 2 hours: send published posts to the channel
src/pipeline.py                       Scanning, filters, translation, bilingual post, Blogger draft
src/sources/                          Store sources (epic.py, steam.py, gog.py, registry.py)
src/telegram_share.py                 Read live posts from Blogger and send them to Telegram
src/store_badge.py                    Store-logo badge on the cover image
assets/store-logos/                   Badge logos (source and licence: KAYNAK.txt)
scripts/oauth_setup.py                Create the Blogger refresh token once
scripts/build_blogger_theme.py        Theme CSS tool specific to this blog (optional)
themes/gamer-seo-overrides.css        This blog's dark "gaming" theme CSS (optional)
data/                                 Duplicate-prevention state (updated by the workflows)
tests/                                Unit tests
requirements.txt / requirements.lock  Dependencies (Actions installs the hash-pinned lock file)
```

### Blogger theme (optional)

`scripts/build_blogger_theme.py` adds `themes/gamer-seo-overrides.css` to a theme XML exported from Blogger and moves some gadgets. It checks this blog's AdSense and gadget IDs, so **it produces no output for another theme**; adapt `PUBLISHER` and `REQUIRED_AD_MARKERS` at the top of the script, or ignore these two files. The rest of the automation does not depend on them.

## Troubleshooting

- **"No new eligible game":** nothing new passes the filters right now; that is normal.
- **Blogger 401/403 or `invalid_grant`:** check the secret names; the refresh token may have expired. Create a new one with `scripts/oauth_setup.py` and update the secret.
- **Telegram "chat not found" / "not enough rights":** check `telegram_chat_id` and that the bot is a channel admin allowed to post.
- **Post published but not in the channel:** the workflow runs every 2 hours via cron-job.org; check that the job's last response is 204. The **first** Telegram run only records existing posts. Use `test_latest` to try it manually.
- **State file cannot be committed:** set Workflow permissions to "Read and write".
- **Scheduled workflow does not run:** check it is not disabled in the Actions tab. GitHub disables schedules in repositories with no activity for 60 days.
- **A game's translation keeps failing:** after 3 attempts it is marked `skipped` in `seen.json` so it does not block the queue; write that post by hand if you like.

## Licence

The code is released under the [MIT License](LICENSE). Store names, logos and game images belong to their owners; logos are used only to show which store a game is on.
