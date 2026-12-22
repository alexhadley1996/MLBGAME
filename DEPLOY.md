# Putting MLBGAME online

About 20 minutes. You'll make two free accounts: **Supabase** (the database
that holds accounts, saved cards and uploads) and **Render** (runs the site).
Both can sign you in with your GitHub account.

## 1. Database (Supabase)

1. Go to supabase.com and sign in with GitHub.
2. Click **New project**. Name it `mlbgame`, pick a region near you (East US),
   and create a **database password**. Save that password somewhere; you need
   it in step 4.
3. Wait a minute or two for the project to finish setting up.
4. Click **Connect** at the top of the project. Find the connection string
   labeled **Session pooler** (it works with Render; the "direct" one may not).
   Copy it, and replace `[YOUR-PASSWORD]` with the password from step 2.
   Keep this string handy; it starts with `postgresql://`.

## 2. The site (Render)

1. Go to render.com and sign in with GitHub. Allow it to see the
   `MLBGAME` repository.
2. Click **New**, then **Blueprint**, and pick `MLBGAME`. Render finds the
   `render.yaml` file and shows one web service called `mlbgame`.
3. It asks for two values:
   * **DATABASE_URL**: paste the Supabase string from step 1.4.
   * **SETUP_CODE**: make up a phrase (for example `opening-day-1997`). You use
     it once, to create your own account.
4. Click **Apply**. The first build takes a few minutes. When it says
   **Live**, your site's address is at the top (something like
   `mlbgame.onrender.com`).

## 3. First visit

1. Open the address. You'll land on **Set up MLBGAME**.
2. Enter your setup code, a username and a password. That account is the admin.
3. Open **Accounts** and add your brothers. Send each of them their username
   and password.

## 4. FanGraphs data (optional, but worth it)

On the **FanGraphs uploads** page, upload CSV exports from your membership:

* **Guts, Park Factors** for each season you'll build cards from. Without
  them, cards are built as if every park were neutral.
* **Guts, wOBA and FIP constants**: built in for 1871-2026 (data/fg_constants.csv); upload only for newer seasons.
* **Batting and Pitching leaderboards** (Advanced and Batted Ball tabs) for
  wRC+, FIP-, ERA- and infield hits. Pre-2015 batted-ball mixes come from
  Baseball Reference automatically (1988–2014); a FanGraphs Batted Ball
  upload still overrides that if you want FanGraphs' numbers. In the export
  settings, include the **MLBAMID** column.

## What to expect

* **The site naps.** Free Render sites go to sleep after 15 minutes without
  visitors; the next visit takes about a minute to wake it up.
* **Supabase pauses after a week of no use.** If the site can't reach the
  database, open your Supabase project and click **Restore**.
* **The first card from a new season is slow** (up to a minute or two): the
  site downloads that season's league data and is deliberately slow with
  Baseball Reference. After that it's cached and fast.
* **Baseball Reference is on for cards by default.** After a deploy, open
  **Diagnostics** as the admin: the Baseball Reference (`curl_cffi`) check
  always runs and says whether cards currently use it. If that check starts
  failing (for example 403), set `BREF_ENABLED=0` in Render and redeploy so
  cards keep building without B-Ref.
* **First live run.** The data connectors were written without being able to
  reach the stats sites, so a few details may need adjusting. If a card shows
  a note like "Baseball Reference unavailable", copy the note (or the error
  from Render's **Logs** tab) and send it over.

## Updating the site

Render redeploys automatically whenever new code is pushed to the branch it
is watching. Nothing to do on your end.
