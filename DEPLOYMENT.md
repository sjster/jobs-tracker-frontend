# Deploying Job Saver on a Raspberry Pi (LAN only)

Job Saver is a small Flask app. You log in, add a LinkedIn job (URL, title, company), and it is saved to the
`saved_jobs` table in Supabase. You can search saved jobs by title or company.

This guide serves it on your home network only. The steps have not been run on a Pi yet, so check each one as you go.

## Running on a Mac (chosen setup)

Use `./deploy.sh`. It installs a copy to `~/job-saver`, runs it with `launchd` on your LAN address (port 5055),
and restarts it if it crashes. Run it again after any code or `.env` change. `./deploy.sh status`, `logs`, `stop`
and `uninstall` manage it. The sections below describe the Raspberry Pi alternative.

- The service starts when **you log in**, not at boot. After a power cut, someone has to log in (or enable
  automatic login).
- It keeps the Mac awake only while on mains power. A closed laptop lid still puts it to sleep.
- Give the Mac a DHCP reservation in your router. If its address changes, run `./deploy.sh` again.
- If macOS asks whether to allow incoming connections for Python, allow it.
- Do not add a router port-forward, and turn off UPnP.

## 1. What you need

- A Raspberry Pi on your home network (Raspberry Pi OS, Python 3.10 or newer)
- The Supabase project URL and a **secret key** (`sb_secret_...`) from Project Settings → API Keys
- A `saved_jobs` table in that project (it already exists). Run `migration.sql` once to add the location,
  applicants and posted columns

## 2. Copy the project to the Pi

Run this from the project folder on your computer. It leaves out local-only files:

```bash
rsync -av \
  --exclude .venv --exclude .git --exclude __pycache__ --exclude .initial_password \
  ./ \
  pi@<pi-address>:~/job-saver/
```

This copies `.env` too. It holds the Supabase secret key, so copy it only over SSH, as above. Then lock it down on the Pi:

```bash
chmod 600 ~/job-saver/.env
```

## 3. Install and configure

On the Pi:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh   # install uv, then open a new shell
cd ~/job-saver
uv sync
```

Edit `.env`. Every value must be set:

| Variable | What it is |
|---|---|
| `SUPABASE_URL` | Your project URL, `https://<ref>.supabase.co` |
| `SUPABASE_SECRET_KEY` | The `sb_secret_...` key. Server side only, never put it in the browser |
| `APP_USERNAME` | Login username |
| `APP_PASSWORD_HASH` | A hash of your password (not the password itself). Keep it in single quotes |
| `SECRET_KEY` | A random string that signs login cookies |
| `OPENCODE_GO_API_KEY` | OpenCode Go key. Screenshots are sent to OpenCode Go (model `mimo-v2.6-flash`) to be read, so the Pi needs internet access |
| `COOKIE_SECURE` | `0` while you serve plain HTTP. If this is `1` without HTTPS, you cannot log in |

Generate the hash and secret key if you need new ones:

```bash
uv run python -c "from werkzeug.security import generate_password_hash as g; print(g('yourpassword'))"
uv run python -c "import secrets; print(secrets.token_hex(32))"
```

Restart the app after editing `.env`. Changing `SECRET_KEY` logs out everyone who is currently signed in.

## 4. Run it, bound to the LAN address only

Find the Pi's address and give it a fixed one in your router (a DHCP reservation), so it does not change:

```bash
hostname -I        # for example 192.168.1.50
```

Start the app on that address:

```bash
uv run gunicorn -w 2 --timeout 90 -b 192.168.1.50:8000 app:app
```

Open `http://192.168.1.50:8000` from any device on your network.

Binding to the LAN address is stricter than `0.0.0.0`. `0.0.0.0` listens on every interface the Pi has,
including a VPN or an IPv6 address.

## 5. Start it automatically at boot (systemd)

Create `/etc/systemd/system/job-saver.service`. Change the user, folder and address to match yours:

```ini
[Unit]
Description=Job Saver
After=network-online.target
Wants=network-online.target

[Service]
User=pi
WorkingDirectory=/home/pi/job-saver
ExecStart=/home/pi/job-saver/.venv/bin/gunicorn -w 2 --timeout 90 -b 192.168.1.50:8000 app:app
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
```

Then:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now job-saver
sudo systemctl status job-saver        # should say "active (running)"
journalctl -u job-saver -f             # live logs
```

After changing code or `.env`, run `sudo systemctl restart job-saver`.

## 6. Firewall: allow only your home network

This allows only your home network to reach port 8000. Change `192.168.1.0/24` to match your network.

```bash
sudo apt install ufw
sudo ufw default deny incoming
sudo ufw allow from 192.168.1.0/24 to any port 22      # keep SSH working
sudo ufw allow from 192.168.1.0/24 to any port 8000
sudo ufw enable
```

Add the SSH rule **before** `enable`, or you can lock yourself out.

## 7. Keep it off the internet at the router

- Do **not** add a port-forward for port 8000.
- Turn off UPnP on the router, because it lets devices open ports on their own.
- Do not put the app behind a public tunnel (ngrok, Cloudflare Tunnel, and similar).

Home routers block inbound connections by default, so with the steps above nothing outside can reach it.

## 8. Check it

- From a phone with Wi-Fi turned **off**, try `http://<your-public-IP>:8000`. It should fail. Find the public IP by
  searching "what is my IP" on a computer on your network.
- From a device on your Wi-Fi, `http://<pi-address>:8000` should show the login page.
- Log in, add a job, and confirm it appears in the Supabase `saved_jobs` table and in the search.

## 9. Things to know

- **Plain HTTP.** Your password crosses your Wi-Fi unencrypted. That is fine at home. If you have guests, keep them
  on a separate guest network that cannot see the Pi.
- **Anyone on your LAN can reach the login page.** The password is what protects it.
- **Login attempts are limited** to 5 failures per IP every 10 minutes. The count is kept in memory, so it resets
  when the app restarts, and each of the 2 workers counts separately.
- **Secrets.** `.env` is git-ignored. Do not commit it or paste its contents anywhere.
- **Duplicates.** A job already in the table (matched by its LinkedIn job ID) is skipped with an "Already saved" message.
- **Apply links** (`apply_url`) are not filled in. LinkedIn does not expose them without a login.

## 10. Troubleshooting

| Problem | Likely cause |
|---|---|
| Cannot log in | Wrong password, or `COOKIE_SECURE=1` while serving HTTP |
| Page will not load from another device | App bound to `127.0.0.1`, wrong address, or the firewall is blocking it |
| "Supabase error" after adding a job | Wrong or revoked `SUPABASE_SECRET_KEY`, or the `saved_jobs` columns changed |
| Jobs list empty or an error on load | Same key problem, or the table name or permissions changed |
| Service will not start | Run `journalctl -u job-saver -n 50` and check that `.env` is in the working folder |

## 11. Resilience

None of these changes have been made or tested yet. The service file in section 5 already uses `Restart=always`.

### The app crashes or the Pi reboots
- Use `Restart=always` and `RestartSec=3` in the service file (section 5). Gunicorn also restarts a worker that dies.
- Make sure the service starts at boot: `sudo systemctl enable job-saver`.
- Turn on the hardware watchdog, so the Pi reboots itself if it freezes. Set `RuntimeWatchdogSec=15` in
  `/etc/systemd/system.conf`, then reboot.

### SD card corruption
This is the most common reason a Pi stops working.
- Use a good-quality SD card, or better, boot from a small SSD.
- Stop logs from writing constantly. Set `Storage=volatile` in `/etc/systemd/journald.conf` to keep them in memory,
  or install `log2ram`. Logs are then lost on reboot.
- Power cuts are what usually corrupt cards. Use a reliable power supply, or a small UPS.
- Keep an image of the SD card once the Pi is working.

### Your data
- Jobs are stored in Supabase, not on the Pi, so a dead Pi loses no jobs. Replacing it means repeating sections 2 to 6.
- Check Supabase's backup policy for your plan. Free projects have no point-in-time recovery. Consider exporting
  `saved_jobs` to a CSV on a schedule.
- Keep a copy of `.env` in your password manager. It is the one thing that is not in the repo.
- Commit the project to git, so the code is also recoverable.

### Supabase
- Free-tier projects **pause after about a week of inactivity**. Until you restore the project in the Supabase
  dashboard, the app shows errors. Using it regularly prevents this. Check your plan's rules.
- Requests to Supabase time out after 15 seconds and the app shows an error message, so a Supabase outage does not
  hang the app.

### Knowing when it is down
- The app has **no health-check page yet**. A `/health` endpoint that checks the app can reach Supabase would be
  the thing to add.
- Run a small monitor on another device, for example Uptime Kuma, to alert you when the page stops responding.

### Keeping it healthy
- Turn on security updates: `sudo apt install unattended-upgrades`.
- Keep the DHCP reservation (section 4), so the Pi's address does not change.
- Before each update, copy the working folder as a backup, so you can roll back.
