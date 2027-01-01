# Hosting Status Window on PythonAnywhere (free plan)

A step-by-step guide for a beginner. Local commands use **Windows PowerShell**.
Server commands run in a **Bash console** on PythonAnywhere.

The examples assume the PythonAnywhere account `statuswindow`, which gives the
address `https://statuswindow.pythonanywhere.com`. If your account name differs,
swap it everywhere.

> Your app login stays `MostOddUser`. That is a Status Window user, stored in the
> database. It is separate from the PythonAnywhere account name. You move it to
> the server with the data steps in section 9.

## 0. Free plan limits to know

- One web app, at `yourname.pythonanywhere.com`. No custom domain on the free plan.
- The app is switched off if you do not extend it. Every month, open the **Web**
  tab and click **Run until 3 months from today**. Calendar it.
- SQLite only (no MySQL on free). The code supports this with `DB_ENGINE=sqlite`.
- Outbound internet from the server is limited to an allowlist. Groq (`api.groq.com`) and Brevo (`api.brevo.com`) must be on that list if you use live AI or password-reset email. SMTP is not usable on the free plan.

## 1. Create the account (the owner does this)

1. Sign up at <https://www.pythonanywhere.com> and choose **Create a Beginner account**.
2. Confirm the email, then log in. Do not enter payment details.

## 2. Get the code (Bash console)

In PythonAnywhere open **Consoles** > **Bash**, then:

```bash
git clone --branch django-rewrite https://github.com/PhumelelaM7/Status-Window.git
cd Status-Window
```

If the branch with this guide is not merged yet, clone the branch that contains
it instead (for example `--branch pa-pwa-prep`).

## 3. Virtualenv and packages

Django 6.1 needs Python 3.12 or newer. Use the newest Python PythonAnywhere offers
(3.13 is fine) and use the same version in the **Web** tab later.

```bash
mkvirtualenv statuswindow --python=python3.13
cd ~/Status-Window
grep -v -i mysqlclient requirements.txt > /tmp/req-server.txt
pip install -r /tmp/req-server.txt
```

Why the `grep`: `requirements.txt` lists `mysqlclient`, which is only needed for
MySQL/MariaDB and can fail to build on the free plan. With `DB_ENGINE=sqlite`
the app never imports it, so skip it. (If you later use a MySQL database, run
`pip install mysqlclient` as well.)

If `python3.13` is not found, run `ls /usr/bin/python3*` and use a version
that is 3.12 or newer.

## 4. Settings: the .env file on the server

```bash
cd ~/Status-Window
cp .env.example .env
python -c "from django.core.management.utils import get_random_secret_key as g; print(g())"
nano .env
```

Paste the printed key into `DJANGO_SECRET_KEY=`. Set these values:

```ini
DJANGO_SECRET_KEY=<the long random string you just generated>
DJANGO_DEBUG=False
DJANGO_ALLOWED_HOSTS=statuswindow.pythonanywhere.com
DJANGO_CSRF_TRUSTED_ORIGINS=https://statuswindow.pythonanywhere.com
DB_ENGINE=sqlite
DB_PATH=/home/statuswindow/Status-Window/db.sqlite3
DJANGO_TRUSTED_PROXY=True
DJANGO_SECURE_SSL_REDIRECT=True
DJANGO_SECURE_HSTS_SECONDS=31536000
DJANGO_SECURE_HSTS_INCLUDE_SUBDOMAINS=False
SENSEI_DAILY_GROQ_LIMIT=25
SENSEI_GROQ_TOKENS_PER_MINUTE=7000
SENSEI_ANON_GLOBAL_DAILY_LIMIT=200
# Password reset and other mail. Leave BREVO_API_KEY empty to print mail to the log.
# BREVO_API_KEY=your-brevo-api-key
# DEFAULT_FROM_EMAIL=noreply@your-verified-sender
```

Save with Ctrl+O, Enter, Ctrl+X. The `.env` file is ignored by git. Never commit it.

## 5. Create the database and collect static files

```bash
cd ~/Status-Window
python manage.py migrate
python manage.py collectstatic --noinput
python manage.py move_goal_proofs
python manage.py purge_sensei_logs
python manage.py createsuperuser   # skip if you will load your data in section 9
```

`migrate` adds consent fields and, only when no two accounts share an email, a case-insensitive unique index on email. If duplicates exist, migrate prints them and leaves the rows in place.

`collectstatic` copies CSS, JS and icons into `staticfiles/`. The app serves them
itself through WhiteNoise, so you do **not** need a Static files mapping for
`/static/`.

Goal-proof images are private. They live in `PRIVATE_MEDIA_ROOT`
(`private_media/` in the project folder) and are streamed only to the owner
through a login-required view. WhiteNoise does not serve that folder, and you
must **not** add a public Static files mapping for proofs.

On the **Web** tab, **remove** any existing Static files mapping:

- URL: `/media/`
- Directory: `/home/statuswindow/Status-Window/media/`

Create the private folder if it is missing:

```bash
mkdir -p /home/statuswindow/Status-Window/private_media
python manage.py move_goal_proofs
```

`move_goal_proofs` is safe to run more than once. Without it, older proof files
left under `media/goal_proofs/` will 404 for their owners.

## 6. Create the web app (Web tab)

1. Open the **Web** tab, then **Add a new web app**. Click Next.
2. Choose **Manual configuration** (not Django). Choose the same Python version as in step 3.
3. Under **Virtualenv**, enter `/home/statuswindow/.virtualenvs/statuswindow`.
4. Under **Code**, set **Source code** to `/home/statuswindow/Status-Window`.
5. Click the **WSGI configuration file** link and replace everything in it with:

```python
import os
import sys

path = '/home/statuswindow/Status-Window'
if path not in sys.path:
    sys.path.insert(0, path)

os.environ['DJANGO_SETTINGS_MODULE'] = 'config.settings'

# Read the .env file (secret key, hosts, database) before Django starts.
from dotenv import load_dotenv
load_dotenv(os.path.join(path, '.env'))

from django.core.wsgi import get_wsgi_application
application = get_wsgi_application()
```

6. Save, go back to the **Web** tab, switch **Force HTTPS** on, then click the green **Reload** button.
7. Open `https://statuswindow.pythonanywhere.com`. You should see the login page.

If you see an error, open the **Error log** link on the Web tab. A message about
`DJANGO_SECRET_KEY` means the `.env` file was not found. Check the `path` line above.

## 7. Keep it alive

On the Web tab click **Run until 3 months from today** now, and again each month.

## 8. Updating the app later

```bash
cd ~/Status-Window
git pull
pip install -r /tmp/req-server.txt   # only when requirements.txt changed
python manage.py migrate
python manage.py collectstatic --noinput
python manage.py move_goal_proofs
python manage.py purge_sensei_logs
mkdir -p private_media
```

Then click **Reload** on the Web tab.

## 9. Move your data from the laptop (keeps MostOddUser)

Your quests and the `MostOddUser` account live in the laptop's database. Copy them over
with a dump. **The dump file contains your personal data and password hashes. Never commit
it to git and delete it after use.**

On the laptop, in PowerShell:

```powershell
cd C:\dev\status-window
C:\dev\status-window-venv\Scripts\Activate.ps1
$env:DJANGO_SETTINGS_MODULE = "config.settings_local"
python manage.py dumpdata --natural-foreign --natural-primary -e contenttypes -e auth.permission -e sessions --indent 2 --output status_window_dump.json
```

(Use `--output`, not `>`. PowerShell's `>` writes a file Django cannot read.)

Then:

1. In PythonAnywhere open the **Files** tab, go to `/home/statuswindow/Status-Window/`
   and use **Upload a file** to upload `status_window_dump.json`.
2. In the Bash console:

```bash
cd ~/Status-Window
python manage.py migrate
python manage.py loaddata status_window_dump.json
rm status_window_dump.json
```

3. Delete `status_window_dump.json` from `C:\dev\status-window` on the laptop too.
4. Log in at your site as `MostOddUser` with your usual password.

`.gitignore` already blocks `status_window_dump*.json`, `*.sqlite3`, `.env`, `staticfiles/`, `media/` and `private_media/`.

## 10. Test on your phone

The app is an installable PWA (home screen app). Browsers only allow the install and
the service worker on **HTTPS** or on `localhost`. A plain `http://192.168.x.x` address
on your Wi-Fi does not count.

**Best test: the real site over HTTPS.** Once deployed, open
`https://statuswindow.pythonanywhere.com` on the phone.

- **Android (Chrome):** menu (three dots) > **Install app** or **Add to Home screen**.
- **iPhone (Safari):** Share button > **Add to Home Screen**.

Then open it from the home screen. It should open full screen with the Thoth icon
and the dark System Window look. Switch the phone to airplane mode and open it
again: you should see the "You are offline" page, not a browser error.

**On the laptop (localhost counts as secure):** run the app, open
`http://localhost:8000` in Chrome, press F12 > **Application** tab:

- **Manifest**: name, icons and "Installable" should show without errors.
- **Service workers**: `sw.js` should show **activated and running**.
- Tick **Offline** under Service workers and reload: you get the offline page.

**On home Wi-Fi without HTTPS (limited):** run
`python manage.py runserver 0.0.0.0:8000` with your `ALLOWED_HOSTS` including the
laptop's LAN address, and open `http://<laptop-ip>:8000` on the phone. The site works,
but Android and iPhone will not offer a full install and the service worker will not
register. To test the install on Android anyway, in Chrome open
`chrome://flags/#unsafely-treat-insecure-origin-as-secure`, enter
`http://<laptop-ip>:8000`, set it to **Enabled**, and relaunch Chrome. Only do this on
your own phone for testing, then set it back to Default.

## 11. Swapping the icons

The icons are in `static/icons/` (`icon-192.png`, `icon-512.png`, `icon-maskable-512.png`,
`apple-touch-icon.png`, `favicon.ico`). Replace the files, keeping the same names and sizes,
run `collectstatic`, and reload. Phones can cache the home screen icon: remove and
re-add the app to see a new one.

## 12. Settings reference

All settings come from environment variables (see `.env.example`):

| Variable | Meaning | Default |
|---|---|---|
| `DJANGO_SECRET_KEY` | Secret key. Required when `DJANGO_DEBUG` is off | none (app stops with a clear error) |
| `DJANGO_DEBUG` | `True` only on your own computer | `False` |
| `DJANGO_ALLOWED_HOSTS` | Comma-separated host names | empty |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | Comma-separated origins with `https://` | empty |
| `DJANGO_SECURE_SSL_REDIRECT` | Redirect http to https in Django | `True` when DEBUG is False |
| `DJANGO_SECURE_HSTS_SECONDS` | HSTS lifetime | `31536000` when DEBUG is False |
| `DJANGO_SECURE_HSTS_INCLUDE_SUBDOMAINS` | Send HSTS to subdomains | `False` |
| `DJANGO_SECURE_PROXY_SSL_HEADER` | Proxy header that means HTTPS | `HTTP_X_FORWARDED_PROTO,https` |
| `DJANGO_TRUSTED_PROXY` | Trust `X-Real-IP` or the last `X-Forwarded-For` hop | `False` (set `True` on PythonAnywhere) |
| `DJANGO_EMAIL_BACKEND` | Optional email backend override | Brevo when `BREVO_API_KEY` is set, otherwise console |
| `BREVO_API_KEY` | Brevo HTTP API key. Empty keeps the console backend | empty |
| `DEFAULT_FROM_EMAIL` | From address for Brevo mail. Sender name is Status Window | empty |
| `BREVO_FAIL_SILENTLY` | If True, a Brevo failure is logged and the page still loads | `True` |
| `DB_ENGINE` | `mysql` or `sqlite` | `mysql` |
| `DB_PATH` | SQLite file | `db.sqlite3` in the project folder |
| `PRIVATE_MEDIA_ROOT` | Private folder for goal proof images | `private_media/` in the project folder |
| `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT` | MySQL/MariaDB only | see `.env.example` |
| `GROQ_API_KEY` | Groq Free key for Mitoshi Sensei. Empty uses the offline fallback | empty |
| `GROQ_MODEL` | Groq chat model | `llama-3.3-70b-versatile` |
| `SENSEI_DAILY_TURN_LIMIT` | Per-user Sensei chat turns per day | `15` |
| `SENSEI_DAILY_GROQ_LIMIT` | Per-user Groq calls per day, all kinds | `25` |
| `SENSEI_GROQ_TOKENS_PER_MINUTE` | Global estimated Groq tokens per minute | `7000` |
| `SENSEI_ANON_GLOBAL_DAILY_LIMIT` | Site-wide anonymous AI turns per day | `200` |

Client IP for anonymous caps and form rate limits uses `REMOTE_ADDR` unless
`DJANGO_TRUSTED_PROXY=True`. On PythonAnywhere set that flag so the app uses
`X-Real-IP` when present, otherwise the **last** `X-Forwarded-For` entry. The
first `X-Forwarded-For` value can be spoofed and is never trusted.

Password reset mail needs `BREVO_API_KEY` and `DEFAULT_FROM_EMAIL`. The sender address must be verified in Brevo. On PythonAnywhere, allow outbound HTTPS to `api.brevo.com`. SMTP will not work on the free plan.

If migrate reports duplicate emails, do not delete rows automatically. Resolve the duplicates, then run migrate again if you want the database unique index. Until then, signup and profile forms still reject a taken email.

CSRF: keep `DJANGO_CSRF_TRUSTED_ORIGINS=https://statuswindow.pythonanywhere.com`. HTML pages that contain forms are sent with `Cache-Control: no-store`. If a hunter sees "This form expired", they should refresh and submit again.

On your own computer, keep `DJANGO_DEBUG=True` (and a `DJANGO_SECRET_KEY`) in your local
`.env`. With DEBUG on, secure cookies and the production checks are off, so local
`http://` logins keep working.
