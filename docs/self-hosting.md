# Run billwatch safely on your own server

This guide is for technical users who want their own copy of billwatch. If you only want to read the reports, use the public website when it is available (see the README). You do not need to install anything for that.

## Rule 1: keep billwatch away from sensitive work

Do not install billwatch, or any other tool you do not need, on a computer that holds sensitive work: client files, privileged legal material, sources, or confidential correspondence. Any program you run can read everything your user account can read. This applies to billwatch, to its dependencies, and to AI assistants that can run commands.

billwatch is open source, connects only to `aph.gov.au` and `github.com`, and stores only public parliamentary data. That makes it low risk, but not zero risk. A software supply chain can be attacked. The safe choice is to run it somewhere that has nothing to lose.

Good places to run billwatch, in order:

1. **A cheap VPS (virtual private server)** that you use only for this. Cost: about AUD 5 to 10 a month.
2. **A separate computer at home**, for example a Mac mini or a Raspberry Pi that does not hold work files.
3. **A container on your own computer**, as a last option, and only with the hardened settings below. A container reduces the risk; it does not remove it.

## What the container already does

The `docker-compose.yml` in this repository runs billwatch:

- as a user without root rights (user ID 10001);
- with a read-only filesystem, except the data volume and a small `/tmp`;
- with all Linux capabilities removed and privilege escalation blocked;
- with limits on memory (512 MB) and processes (128);
- with no open network ports. Nothing can connect to it from outside.

Its data is in a named Docker volume, `billwatch-data`. On the first start it downloads the latest published snapshot of the database from GitHub (about 25 MB) and checks its SHA-256 checksum.

## Option A: a VPS

These steps use Ubuntu 24.04. Any provider is fine. A provider with a Sydney or Melbourne data centre keeps your traffic in Australia.

1. Create the smallest VPS with Ubuntu 24.04 (1 CPU and 1 GB of memory is enough). Add your SSH public key when you create it. Do not use password login.
2. Log in: `ssh root@<server-address>`
3. Update the server and turn on automatic security updates:
    ```bash
    apt update && apt -y upgrade
    apt -y install unattended-upgrades ufw
    dpkg-reconfigure -plow unattended-upgrades
    ```
4. Block all incoming connections except SSH:
    ```bash
    ufw default deny incoming
    ufw default allow outgoing
    ufw allow OpenSSH
    ufw enable
    ```
5. Turn off SSH password login: in `/etc/ssh/sshd_config` set `PasswordAuthentication no`, then run `systemctl restart ssh`.
6. Install Docker: `curl -fsSL https://get.docker.com | sh`
7. Get billwatch and start the scheduled updates:
    ```bash
    git clone https://github.com/nospi/billwatch.git
    cd billwatch
    docker compose --profile auto up -d
    ```
    This seeds the database, then runs `billwatch fetch` every 24 hours.
8. Use it from your own computer over SSH. Nothing is installed on your computer:
    ```bash
    ssh root@<server-address> "cd billwatch && docker compose run --rm billwatch deadlines"
    ssh root@<server-address> "cd billwatch && docker compose run --rm billwatch show r7454 --markdown" > r7454.md
    ```

To upgrade later: `cd billwatch && git pull && docker compose pull && docker compose --profile auto up -d`.

## Option B: a separate computer at home

Install Docker Desktop (macOS, Windows) or Docker Engine (Linux) on that computer, then do step 7 and step 8 above. Use SSH from your work computer, or a remote desktop, so that you do not copy files between the two computers.

A home internet connection is not blocked by the Parliament website. Some cloud networks are: the APH firewall blocks GitHub Actions runners, for example. If `billwatch fetch` reports "firewall blocked the request", try a different provider or a home connection.

## Scheduled updates without the watch service

If you prefer cron to the `watch` service, add this line with `crontab -e` (it runs at 6 am every day):

```
0 6 * * * cd /root/billwatch && docker compose run --rm billwatch fetch >> /var/log/billwatch.log 2>&1
```

## AI assistants

An AI assistant that can run commands has the same access as any other program. Run it on the billwatch server, not on a computer with client files. Point it at `AGENTS.md`. If you use an assistant on your work computer, give it only the reports (for example the Markdown from `show --markdown`), not shell access.

## Your data and privacy

- billwatch sends no data about you to anyone. It downloads public pages from aph.gov.au and the snapshot from github.com.
- The Parliament website and your network provider can see that your server downloads bills. The requests contain the word "billwatch".
- The database holds only public parliamentary material, plus which bills you marked as read.

## Snapshots

Anyone can make a snapshot of their database with `billwatch snapshot`. It writes `billwatch.db.gz`, a `.sha256` file and a manifest. A new copy can start from it with `billwatch seed --url <address of billwatch.db.gz>`. Only seed from a source you trust: a snapshot contains the flags and reports that your copy will show.
