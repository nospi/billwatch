# Publish the public website

This guide is for the maintainer who runs the public billwatch website. Readers do not need it.

The website is static. A scheduled job on one machine fetches from APH, builds the site with `billwatch site`, and uploads it to Cloudflare Pages. Cloudflare serves it. There is no server to maintain and nothing for an attacker to log in to.

## Where the job runs

The job must run on a network that the APH firewall does not block. A home internet connection works. GitHub Actions runners do not (the ParlInfo feed and documents return 403). The machine needs only Docker.

Do not run the job on a computer that holds sensitive work. A home server, for example a Mac mini, is a good choice.

## One-time setup

1. **Cloudflare account.** Use a separate Cloudflare account for billwatch (in the dashboard: Add account). Do not use an account that also holds business sites: a Pages token gives access to every Pages project in its account.
2. **API token.** In the billwatch account: My Profile → API Tokens → Create Token → Custom token. Permission: Account → Cloudflare Pages → Edit. Account resources: Include → the billwatch account only. Copy the token.
3. **Account ID.** On the account's home page in the dashboard, copy the Account ID.
4. **Get billwatch on the publishing machine:**
    ```bash
    git clone https://github.com/nospi/billwatch.git
    cd billwatch
    ```
5. **Create `.env`** in that folder (it is git-ignored). Keep it readable only by you (`chmod 600 .env`):
    ```
    CLOUDFLARE_API_TOKEN=<token>
    CLOUDFLARE_ACCOUNT_ID=<account id>
    PAGES_PROJECT=billwatch-au
    # Optional: count visits with Cloudflare Web Analytics. Leave out to turn analytics off.
    BILLWATCH_CF_ANALYTICS=auto
    ```
    A `pages.dev` site cannot use **Add a site** on the Web Analytics page. Use the Pages switch instead: go to **Workers & Pages**, select the project, open **Metrics**, and select **Enable** under Web Analytics. Cloudflare then adds the beacon to each page when it serves it. Set `BILLWATCH_CF_ANALYTICS=auto` so the Content-Security-Policy allows `static.cloudflareinsights.com` and `cloudflareinsights.com`. Without it, the policy blocks the beacon and nothing is counted. For a site on your own domain, you can instead add a site manually and set `BILLWATCH_CF_ANALYTICS=<site token>`; billwatch then adds the beacon itself. In both cases the About page tells visitors that we count visits.
6. **Create the Pages project** (once):
    ```bash
    docker compose --profile publish run --rm deploy sh -c 'npx --yes wrangler@4 pages project create "$PAGES_PROJECT" --production-branch main'
    ```
7. **First publish:**
    ```bash
    ./scripts/publish.sh
    ```
    The site is at `https://billwatch-au.pages.dev` (or the name you chose).

## Schedule it

Twice a day is enough. One run sends a few hundred requests to APH, one per second.

**macOS or Linux with cron** (`crontab -e`). Docker must be running (on macOS, set Docker Desktop to start at login):

```
PATH=/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin
0 6,18 * * * cd "$HOME/billwatch" && ./scripts/publish.sh >> "$HOME/billwatch-publish.log" 2>&1
```

Check the log after the first scheduled run.

## Update billwatch on the publishing machine

```bash
cd ~/billwatch && git pull && docker compose pull
```

## What gets published

- A page per bill, the open deadlines, the bills amended to add flagged powers, a page per flag, search (Pagefind), Atom feeds, and JSON under `/api/`.
- Every page shows the APH attribution (CC BY-NC-ND 4.0) and the billwatch disclaimer. Do not add ads, paid features or business branding: the APH licence allows non-commercial use only.
- `_headers` sets a strict Content-Security-Policy and other security headers. Pages have no inline scripts. Keep it that way.

## A new database snapshot

After a good run, you can publish a fresh snapshot for self-hosters:

```bash
docker compose run --rm -v "$PWD/dist:/out" billwatch snapshot --out /out
gh release create v<version> dist/billwatch.db.gz dist/billwatch.db.gz.sha256 dist/manifest.json
```
