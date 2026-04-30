# Telegram Spending Tracker Bot

A multi-user Telegram bot that tracks spending in plain text (Indonesian/English) and logs everything to **each user's own Google Sheet** — with auto-formatted Expenses tab, summary cards, charts, and a monthly budget tracker.

## How it works

1. Each user runs `/sheet <link>` once to register their personal Google Sheet
2. The bot applies an advanced template (Expenses tab + Dashboard tab with charts)
3. User sends a message like `"makan siang warteg 15rb"` — saved immediately
4. Or user uploads a **receipt photo** — bot scans it and shows a review card with Confirm/Edit/Cancel before saving
5. If the message isn't an expense, the bot replies as a spending assistant (budgeting tips, category questions, etc.)
6. New rows land in **that user's own** sheet only
7. Optionally set a **monthly budget** — every transaction reply shows remaining budget with a progress bar and alert when nearly exceeded

---

## Architecture

```
Telegram User -> Bot -> OpenAI Parser -> User's Google Sheet
                  |
                  +-> SQLite (user_id -> spreadsheet_id mapping)
                  +-> SQLite (user_id -> monthly budgets)
```

---

## One-Time Setup (bot owner)

### 1) Install dependencies

```bash
cd "Spending App"
pip3 install --user -r requirements.txt
```

### 2) Telegram Bot
- Message **@BotFather** on Telegram, send `/newbot`, copy the token

### 3) Google Service Account
- [Google Cloud Console](https://console.cloud.google.com) -> create project
- Enable **Google Sheets API** + **Google Drive API**
- Create a **Service Account** -> download JSON key
- Save it as `service_account.json` in the project root

### 4) OpenAI
- Get an API key at [platform.openai.com](https://platform.openai.com)
- Add a small credit (~$5)

### 5) Configure `.env`

```bash
cp .env.example .env
```

Fill in:

```env
TELEGRAM_BOT_TOKEN=...
OPENAI_API_KEY=sk-...
GOOGLE_SERVICE_ACCOUNT_FILE=service_account.json
GOOGLE_SHEET_NAME=Expenses
ALLOWED_USER_IDS=         # comma-separated Telegram user IDs (optional)
ENFORCE_ALLOWLIST=        # unset = enforce only when ALLOWED_USER_IDS is set; false = public bot for everyone; true = always enforce list
```

### 6) Run

```bash
python3 main.py
```

---

## Per-User Setup (each user)

After the bot is running, every Telegram user does this **once**:

1. Send `/start` to the bot — it shows the service account email to share with
2. Create a blank Google Sheet ([sheets.new](https://sheets.new))
3. Click **Share** -> paste the service account email -> set as **Editor**
4. Send the bot: `/sheet <link to your sheet>`
5. The bot validates access, applies the template (Expenses + Dashboard tabs + charts), and you're done!

Then start logging:

```
makan siang warteg 15rb
grab home 45k
groceries kemarin 120k
```

---

## Bot Commands

| Command / Input | Description |
|---|---|
| Free text | Logs a spending entry immediately |
| Photo upload | Scans receipt, shows review card before saving |
| Non-expense message | AI spending assistant replies |
| `/start` | Welcome + setup instructions |
| `/sheet <link>` | Register or change your spreadsheet |
| `/mysheet` | Show your active spreadsheet |
| `/summary` | Spending breakdown for current month |
| `/summary 3 2026` | Specific month |
| `/last` | Last 5 expenses |
| `/last 10` | Last 10 expenses |
| `/delete` | Delete most recent entry |
| `/budget` | Show current month budget status |
| `/budget set 2000000` | Set overall monthly budget (supports `2jt`, `500rb`, etc.) |
| `/budget set makanan 500000` | Set per-category budget |
| `/budget clear` | Remove all budgets |
| `/budget clear makanan` | Remove a specific category budget |
| `/categories` | List spending categories |
| `/help` | Usage instructions |

## Receipt Upload Flow

1. Take a photo of any receipt and send it to the bot
2. The bot scans it using GPT-4o Vision and extracts:
   - Date, merchant, total amount, category, description
   - Confidence level (high/medium/low)
3. A review card appears with three buttons:
   - **Confirm** — saves the entry to your spreadsheet
   - **Edit** — lets you change any field before saving
   - **Cancel** — discards the draft
4. If you tap Edit, choose which field to change (amount/category/date/description)
   - Category → shown as inline buttons
   - Amount → type new value (supports 45k, 15rb, 1jt, or plain numbers)
   - Date → type in YYYY-MM-DD format
   - Description → type new text
5. After editing, the review card refreshes with the updated values
6. Tap Confirm when ready — nothing is ever saved without your approval

**Note:** Draft review expires after 10 minutes of inactivity.

## Monthly Budget Tracker

Set a monthly budget and every transaction confirmation will show your remaining budget automatically.

### Setting a budget

```
/budget set 2000000        → Rp 2.000.000 overall monthly budget
/budget set makanan 500000 → Rp 500.000 budget for Makanan only
/budget                    → Show full budget status for this month
/budget clear              → Remove all budgets
```

Shorthand amounts are supported: `2jt`, `500rb`, `1.5jt`, `200k`.

### What it looks like after each transaction

**Normal (< 80% used)**
```
──────────────
💰 Budget April: Rp 2.000.000
[████░░░░░░░░] 32% · Sisa Rp 1.350.000
```

**Warning (≥ 80% used)**
```
──────────────
⚠️ Budget April hampir habis!
[████████░░░░] 83% · Sisa Rp 340.000
```

**Over budget (≥ 100%)**
```
──────────────
🚨 Budget April sudah terlewati!
[████████████] 108% · Lebih Rp 160.000
```

If a per-category budget is set for the current expense's category, it is shown below the overall bar:
```
🏷 Budget Makanan: Sisa Rp 120.000 (60% terpakai)
```

- Budget resets automatically each month (no manual reset needed)
- If no budget is set, nothing extra is shown — completely opt-in
- Budgets are stored per-user in `user_config.db`

---

## AI Spending Assistant

When your message is not recognized as an expense, the bot replies as an AI spending assistant:
- Budgeting tips
- Category explanations
- Questions about your spending habits
- Help understanding the bot

The assistant only responds to spending/money-related topics and will steer other topics back.

---

## What the Template Looks Like

### Expenses tab
- Bold dark-blue header (frozen) with auto-filter
- Date column formatted as `yyyy-mm-dd`
- Amount formatted as `Rp 1.234.567`
- Category column has a dropdown (Makanan, Transport, Belanja, ...)
- Optimized column widths

### Dashboard tab
- Title banner
- Summary cards: Total Spent, Transactions, Daily Average
- Category Breakdown table (live formulas)
- Pie chart: Category Distribution
- Column chart: Spending Trend by Date

The dashboard updates automatically as new rows are added (uses `SUMIFS`/`COUNTIFS`).

---

## Spending Categories

`Makanan` · `Transport` · `Belanja` · `Hiburan` · `Kesehatan` · `Tagihan` · `Lainnya`

---

## Data Storage

- User → sheet mapping and monthly budgets are stored in `user_config.db` (SQLite, auto-created on first run)
- Each user's expenses live only in their own Google Sheet (the bot never co-mingles data)

---

## Security Notes

- `.env`, `service_account.json`, and `user_config.db` are gitignored
- **Access control:** Leave `ALLOWED_USER_IDS` empty and omit `ENFORCE_ALLOWLIST` (or set `ENFORCE_ALLOWLIST=false`) to allow **any** Telegram user. Set `ALLOWED_USER_IDS` to a comma-separated list of numeric IDs to restrict who can use the bot; by default the list is enforced whenever it is non-empty. Use `ENFORCE_ALLOWLIST=true` to always enforce the list (even if you temporarily clear the env value while keeping code defaults), or `ENFORCE_ALLOWLIST=false` for a **public** bot while keeping IDs in `.env` for reference only.
- The service account only has access to sheets users explicitly share with it

---

## Deployment (optional)

To run 24/7 without your laptop, deploy to:
- [Railway](https://railway.app) — easiest, auto-deploy from GitHub
- [Render](https://render.com) — has free tier
- Oracle Cloud Free Tier — most reliable free option

Set the start command to `python3 main.py` and add all `.env` variables in the platform's settings.
