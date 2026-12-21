# Research Intelligence Agent

*Designed and Developed by Kumaravel S*

This tool checks your **Scopus**, **Google Scholar** (and optionally **Researgence**) profiles **every morning at 10 AM** and:

- **emails you the same day whenever something changes**: a paper added or removed (and on which platforms it is *not yet* listed), citations up or down per paper, h-index / i10-index changes. No change, no email.
- sends a **full weekly report every Friday**: everything that changed in the week, with an Excel file (weekly summary, papers added/removed with dates, citation changes by date, totals by day, all publications with the date each was first found on each platform)
- keeps a **private online dashboard**: the counts for each platform and one simple table showing, for every paper, whether it is listed on Scopus, Google Scholar and Researgence and the date it was first found there
- records **dates only** (no clock times): papers already on a profile on the first day are marked "(start)"

It runs on GitHub's computers, so **your laptop does not need to be on**. Setup takes about 1–2 hours the first time. Follow the parts in order.

---

## What you need

| Item | Cost | Used for |
|---|---|---|
| Windows laptop with internet | – | One-time setup |
| Python 3.12 (python.org) | Free | Running the agent |
| Git (git-scm.com) | Free | Uploading to GitHub |
| Elsevier developer key (dev.elsevier.com) | Free | Reading Scopus |
| SerpAPI key (serpapi.com) | Free plan is usually enough for weekly use | Reading Google Scholar |
| Gmail account with an App Password | Free | Sending the email |
| GitHub account (github.com) | Free | Running every week automatically |
| Streamlit Community Cloud (share.streamlit.io) | Free | The online dashboard |

---

## Part A: Set up your laptop

1. **Install Python.** Download Python 3.12 from **python.org/downloads**. During installation **tick "Add python.exe to PATH"**.
2. **Install Git** from **git-scm.com/download/win** with the default options.
3. **Unzip** this folder to `C:\RIA`, so that you have `C:\RIA\Research_Intelligence_Agent` with `run_daily.py` inside it.
4. **Open Command Prompt** (Windows key → type `cmd` → Enter) and type:
   ```
   cd C:\RIA\Research_Intelligence_Agent
   pip install -r requirements.txt
   ```
   Wait until it says **Successfully installed**. Keep this window open; all commands below are typed here.

> If `pip` or `python` is "not recognized", reinstall Python with "Add to PATH" ticked, or use `python -m pip install -r requirements.txt`.

## Part B: Try the demo (made-up data, no keys needed)

```
python run_daily.py --demo --no-email
start reports\demo
```
Open `RIA_Report_latest.xlsx` to see a sample report. To see the sample dashboard:
```
set RIA_DB=data\ria_demo.db
python -m streamlit run dashboard\app.py
```
Open **http://localhost:8501** in Chrome. Press **Ctrl + C** to stop it, then **close this Command Prompt and open a new one** (this clears the demo setting).

## Part C: Collect your IDs and keys

Keep them in Notepad. **Never share the keys or paste them in chats or screenshots.**

1. **Scopus Author ID:** scopus.com → *Authors* → search your name → open your profile. The number after `authorId=` in the address bar.
2. **Institution's Scopus ID:** scopus.com → *Organizations* → search your institution → the number after `afid=` (or after `/organization/`). For Dayananda Sagar University it is `60105126`.
3. **Elsevier API key:** dev.elsevier.com → *I want an API Key* → sign in → *Create API Key* (label `RIA`, website: your institution's site) → copy the key.
4. **Institutional token (recommended):** email your university library asking for a *Scopus API institutional token (insttoken)* for your key. Without it, Scopus shares only the paper list off campus; the agent then **counts** papers, citations and h-index itself (marked "counted" on the dashboard).
5. **Google Scholar ID:** open your Scholar profile → the code after `user=` in the address bar (12 characters).
6. **SerpAPI key:** sign up at serpapi.com → *Dashboard* → copy *Your Private API Key*.
7. **Gmail App Password:** myaccount.google.com → *Security* → turn on *2-Step Verification* → search *App passwords* → create one named `RIA` → copy the 16 letters (remove spaces). Use a personal Gmail; university accounts often block this.

## Part D: Fill in your settings

1. Make your own copies of the two settings files:
   ```
   copy config.example.yaml config.yaml
   copy .env.example .env
   ```
2. **config.yaml**: `notepad config.yaml`. Fill in your name, `display_name`, name variants, department, institution, email, Scopus `author_id` and `profile_url`, institution ID, Scholar `author_id` and `profile_url`. Save (Ctrl + S).
3. **.env** (secret keys): `notepad .env`. Paste each value right after the `=` with no spaces or quotes:
   ```
   ELSEVIER_API_KEY=your-elsevier-key
   ELSEVIER_INSTTOKEN=            (leave empty until the library sends it)
   SERPAPI_KEY=your-serpapi-key
   SMTP_HOST=smtp.gmail.com
   SMTP_PORT=587
   SMTP_USER=yourname@gmail.com
   SMTP_PASS=your16letterapppassword
   MAIL_FROM=yourname@gmail.com
   MAIL_TO=yourname@gmail.com
   ```
   Delete any comment text after `=` on empty lines. Save and close.

## Part E: First real run on your laptop

1. Check everything is ready:
   ```
   python run_daily.py --check
   ```
   Scopus, Google Scholar and Email should all say **ready**.
2. First run (saves today's numbers as the starting point):
   ```
   python run_daily.py --no-email
   ```
   Look for `"overall": "Success"`.
3. See your dashboard: `python -m streamlit run dashboard\app.py` → **http://localhost:8501** (Ctrl + C to stop).
4. Test the email: `python run_daily.py --resend` → check your Gmail (also Spam / All Mail).

## Part F: Run it automatically every day (GitHub)

1. Create an account at **github.com**. Click **+ → New repository**, name it `ria`, choose **Private**, do not add a README, click **Create repository**.
2. Upload the agent (replace `YOUR-USERNAME`):
   ```
   git config --global user.name "Your Name"
   git config --global user.email "yourname@gmail.com"
   git init
   git add .
   git status --short | findstr env
   ```
   The last command must show **only** `.env.example`. If it shows `.env`, stop: your keys would be uploaded.
   ```
   git commit -m "First version"
   git branch -M main
   git remote add origin https://github.com/YOUR-USERNAME/ria.git
   git push -u origin main
   ```
   When the GitHub sign-in window appears, prefer **Sign in with a code** (then enter the code at github.com/login/device and click Authorize). "LF will be replaced by CRLF" warnings are harmless.
3. **Add your keys as Secrets:** repository → **Settings → Secrets and variables → Actions → New repository secret**. Add each line of your `.env` as its own secret (same name, value after `=`): `ELSEVIER_API_KEY`, `SERPAPI_KEY`, `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASS`, `MAIL_FROM`, `MAIL_TO`, `RESEARGENCE_USERNAME`, `RESEARGENCE_PASSWORD` (and `ELSEVIER_INSTTOKEN` when you have it).
4. **Allow saving results:** **Settings → Actions → General → Workflow permissions → Read and write permissions → Save**.
5. **Test:** **Actions** tab → **RIA monitoring** → **Run workflow**. After 2–3 minutes you should see a green tick and receive the email.

From now on it checks **every day at 10 AM** by itself: an email arrives only on days with changes, and the full report every Friday.

## Part G: Private online dashboard (open it on your phone)

1. Go to **share.streamlit.io** → **Continue with GitHub** → **Authorize**.
2. Give Streamlit access to private repositories: profile picture → **Settings → Linked accounts → GitHub** → allow private repositories (or use the "grant access" link it shows when creating the app).
3. **Create app → Deploy a public app from GitHub**:
   - Repository: `YOUR-USERNAME/ria` · Branch: `main` · Main file path: `dashboard/app.py`
   - App URL: something short, e.g. `yourname-research`
   - **Advanced settings**: Python 3.12, and in **Secrets**: `DASHBOARD_PASSWORD = "choose-a-strong-password"`
   - **Deploy** (first start takes 2–5 minutes).
4. Make it private: app **Settings → Sharing → Only specific people** → add your email.
5. Put the link in the email: in `config.yaml` set `dashboard_url: "https://yourname-research.streamlit.app"`, then send the change to GitHub (see *Updating later*).

### Optional: "Refresh now" button on the dashboard

The button starts a new check immediately and shows the new numbers when it finishes (2–4 minutes).
1. GitHub → your picture → **Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token**. Name `RIA refresh`, expiry 1 year, **Only select repositories → ria**, permissions **Actions: Read and write** and **Contents: Read-only** → **Generate** → copy the token.
2. Streamlit app → **Settings → Secrets**, add:
   ```
   GITHUB_TOKEN = "the-token-you-copied"
   GITHUB_REPO = "YOUR-USERNAME/ria"
   ```

## Part H: Your photo and journal quartiles (optional)

**Photo:** save a square photo of yourself as `assets\photo.jpg` (about 200 × 200 pixels). It appears in a circle next to your name. Without it, the dashboard shows your initials.

**Quartiles (Q1–Q4):** these come from SJR (scimagojr.com).
1. Open **scimagojr.com/journalrank.php** → click **Download data** (above the table, right side). A file like `scimagojr 2024.csv` downloads.
2. Move it into the `data\sjr` folder.
3. Send it to GitHub (see "Updating later" below).

Replace the file once a year when SCImago publishes new rankings (around May–June). Conference papers, book chapters and patents show "–". To set a quartile by hand, add to `config.yaml`:
```
quartiles:
  Journal Name: Q1
```

## Changing how often it runs

On GitHub open `.github/workflows/daily.yml` → pencil ✏️ → change the `cron` line (keep the spaces in front) → **Commit changes**. Also update `schedule_label` in `config.yaml`. The weekly report day is `weekly_report_day` in `config.yaml` (default `"Friday"`).

| Schedule (10 AM India time) | cron line |
|---|---|
| Every day (default) | `"30 4 * * *"` |
| Every Monday | `"30 4 * * 1"` |
| Monday and Thursday | `"30 4 * * 1,4"` |
| Every weekday | `"30 4 * * 1-5"` |

## Updating later (after editing files on your laptop)

GitHub saves new data after every check, so always take its latest copy first:
```
cd C:\RIA\Research_Intelligence_Agent
git checkout -- data reports
git pull
git add .
git commit -m "Describe your change"
git push
```

## Troubleshooting

| Problem | Fix |
|---|---|
| `'streamlit' is not recognized` | Use `python -m streamlit run dashboard\app.py` |
| Dashboard shows made-up papers | The demo setting is still active: type `set RIA_DB=` or open a new Command Prompt |
| Scopus `HTTP 401` / `reauthorization required` | Check the Elsevier key; off campus you need the institutional token (totals are then "counted") |
| Email not received | Check Spam and All Mail; check the Gmail App Password (16 letters, no spaces); run `python run_daily.py --resend` |
| GitHub run shows ❌ | Click the run → **monitor** → read the red lines. A broken `daily.yml` (wrong spaces) shows the file name instead of "RIA monitoring" |
| GitHub sign-in page "can't be reached" | Run `git push` again and choose **Sign in with a code** |
| Streamlit "This repository does not exist" | Give Streamlit access to private repositories (Part G, step 2) |

## Good to know

- **Nothing is changed on Scopus or Google Scholar.** The agent only reads; fixes are always done by you, using the links on the dashboard.
- **Missing** means a paper was not found in a successful check; it is reported as removed only after repeated checks. **Not retrieved** means a platform could not be read that day (shown as such, never as zero).
- Scopus and Google Scholar citations are counted differently and are never added together.
- Keep the GitHub repository **Private**. Never upload `.env`. If a key is ever shared by mistake, delete it and create a new one, then update `.env` and the GitHub Secret.
- **Researgence** is checked daily by signing in with your Researgence username and password (`researgence: mode: "browser"`, GitHub Secrets `RESEARGENCE_USERNAME` and `RESEARGENCE_PASSWORD`). Use this only with your institution's approval of automated login. It reads your full profile (all publications and patents) and reports new or missing records and patent stage changes. It never gets around a CAPTCHA or OTP: if one appears, or the password is wrong, the email says "reauthorization required". After `pip install -r requirements.txt`, also run `python -m playwright install chromium` once. Set `profile_id` in `config.yaml` to the number at the end of your Researgence "My Profile" link. The older `mode: "export"` (reading an Excel/CSV file from `data/researgence_inbox`) still works.
- Run the automated tests with `pytest -q`.

---
*Research Intelligence Agent · Designed and Developed by Kumaravel S*
