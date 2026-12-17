import os, re, time, hmac, uuid
from datetime import datetime, timezone
from functools import wraps
from urllib.parse import urlparse
import requests
from dotenv import load_dotenv
from flask import Flask, render_template, request, redirect, session, url_for, flash
from werkzeug.security import check_password_hash
from vision import read_job

load_dotenv()
app = Flask(__name__)
app.secret_key = os.environ["SECRET_KEY"]
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                  SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE") == "1",
                  PERMANENT_SESSION_LIFETIME=60 * 60 * 24 * 7,
                  MAX_CONTENT_LENGTH=8 * 1024 * 1024)
EXTRA = ("location", "applicants", "posted")
STATUSES = ("saved", "applied", "rejected", "blocked")

SB = os.environ["SUPABASE_URL"].rstrip("/") + "/rest/v1/saved_jobs"
KEY = os.environ.get("SUPABASE_SECRET_KEY") or os.environ["SUPABASE_SERVICE_KEY"]
SB_HEADERS = {"apikey": KEY, "Content-Type": "application/json"}
if not KEY.startswith("sb_"):  # legacy JWT service_role keys also need the Bearer header
    SB_HEADERS["Authorization"] = f"Bearer {KEY}"

_fails = {}  # ip -> (count, first_fail_ts); simple brute-force throttle


def login_required(f):
    @wraps(f)
    def w(*a, **k):
        if not session.get("auth"):
            return redirect(url_for("login"))
        return f(*a, **k)
    return w


@app.before_request
def csrf_check():
    if request.method == "POST":
        tok = session.get("csrf")
        if not tok or not hmac.compare_digest(tok, request.form.get("csrf", "")):
            return "Bad CSRF token", 400


@app.context_processor
def inject_csrf():
    if "csrf" not in session:
        session["csrf"] = os.urandom(16).hex()
    return {"csrf": session["csrf"]}


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        ip = request.remote_addr
        n, t = _fails.get(ip, (0, time.time()))
        if time.time() - t > 600:
            n, t = 0, time.time()
        if n >= 5:
            flash("Too many attempts. Try again in 10 minutes.")
            return render_template("login.html"), 429
        ok_user = hmac.compare_digest(request.form.get("username", ""), os.environ["APP_USERNAME"])
        ok_pw = check_password_hash(os.environ["APP_PASSWORD_HASH"], request.form.get("password", ""))
        if ok_user and ok_pw:
            _fails.pop(ip, None)
            session.clear()
            session.permanent = True
            session["auth"] = True
            return redirect(url_for("index"))
        _fails[ip] = (n + 1, t)
        flash("Invalid credentials")
    return render_template("login.html")


@app.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.route("/")
@login_required
def index():
    return render_index()


def render_index(draft=None):
    q = request.args.get("q", "").strip()
    params = {"select": "*",
              "order": "created_at.desc", "limit": 200 if q else 50}
    if q:
        # strip characters that have meaning inside a PostgREST filter expression
        term = "".join(c for c in q if c not in ",()*%\\:\"")[:100].strip()
        if term:
            params["or"] = f"(title.ilike.*{term}*,company.ilike.*{term}*)"
    r = requests.get(SB, headers=SB_HEADERS, timeout=15, params=params)
    jobs = r.json() if r.ok else []
    if not r.ok:
        flash(f"Couldn't load jobs: {r.text[:200]}")
    return render_template("index.html", jobs=jobs, q=q, draft=draft or {}, statuses=STATUSES)


@app.post("/status")
@login_required
def set_status():
    back = redirect(url_for("index", q=request.form.get("q") or None))
    status = request.form.get("status")
    try:
        job_id = str(uuid.UUID(request.form.get("id", "")))
    except ValueError:
        job_id = None
    if not job_id or status not in STATUSES:
        flash("Invalid status change")
        return back
    now = datetime.now(timezone.utc).isoformat()
    body = {"status": status, "updated_at": now}
    if status == "saved":
        body["applied_at"] = None  # not applied after all
    r = requests.patch(SB, headers={**SB_HEADERS, "Prefer": "return=representation"},
                       params={"id": f"eq.{job_id}"}, json=body, timeout=15)
    if not r.ok or not r.json():
        flash(f"Couldn't update status: {r.text[:200]}")
        return back
    if status == "applied":  # stamp the date only the first time
        requests.patch(SB, headers=SB_HEADERS, params={"id": f"eq.{job_id}", "applied_at": "is.null"},
                       json={"applied_at": now}, timeout=15)
    flash(f"{r.json()[0]['title']}: marked {status}")
    return back


@app.post("/upload")
@login_required
def upload():
    f = request.files.get("screenshot")
    if not f or not f.filename:
        flash("Choose a screenshot first")
        return redirect(url_for("index"))
    try:
        draft = read_job(f.read())  # sent to the model; not saved here
    except Exception:
        app.logger.exception("Screenshot reading failed")
        flash("Couldn't read that screenshot. Use a PNG or JPEG, or try again.")
        return redirect(url_for("index"))
    flash("Check the details below, paste the job URL, then click Add job.")
    return render_index(draft)


def linkedin_id(url):
    m = re.search(r"currentJobId=(\d+)", url) or re.search(r"/jobs/view/(?:[^/?]*-)?(\d{6,})", url)
    return m.group(1) if m else None


@app.post("/add")
@login_required
def add():
    url = request.form.get("url", "").strip()
    title = request.form.get("title", "").strip()
    company = request.form.get("company", "").strip()
    host = urlparse(url).netloc.lower()
    jid = linkedin_id(url) if host == "linkedin.com" or host.endswith(".linkedin.com") else None
    if not jid:
        flash("Enter a LinkedIn job URL (e.g. https://www.linkedin.com/jobs/view/123456789/)")
        return redirect(url_for("index"))
    if not title or not company:
        flash("Title and company are required")
        return redirect(url_for("index"))
    # linkedin_job_id is a generated column (derived from the URL by the database), so don't send it
    job = {"title": title, "company": company,
           "linkedin_job_url": f"https://www.linkedin.com/jobs/view/{jid}/"}
    dup = requests.get(SB, headers=SB_HEADERS, timeout=15,
                       params={"select": "id", "linkedin_job_id": f"eq.{jid}", "limit": 1})
    if dup.ok and dup.json():
        flash(f"Already saved: {job['title']}")
        return redirect(url_for("index"))
    extra = {k: v for k in EXTRA if (v := request.form.get(k, "").strip())}
    post = lambda body: requests.post(SB, headers={**SB_HEADERS, "Prefer": "return=minimal"}, json=body, timeout=15)
    easy = request.form.get("easy_apply")
    if easy in ("yes", "no"):
        extra["easy_apply"] = easy == "yes"
    r = post({**job, **extra})
    skipped = []
    # drop only the columns that don't exist yet (PGRST204), and say which ones
    while not r.ok and "PGRST204" in r.text:
        col = next((c for c in extra if f"'{c}'" in r.text), None)
        if not col:
            break
        skipped.append(col)
        extra.pop(col)
        r = post({**job, **extra})
    if r.ok and skipped:
        flash(f"NOT saved: {', '.join(skipped)}. Run migration.sql in Supabase to add the columns.")
    if r.ok:
            flash("Location, applicants and posted were NOT saved. Run migration.sql in Supabase to add those columns.")
    if r.ok:
        flash(f"Saved: {job['title']} @ {job['company']}")
    elif r.status_code == 409:
        flash("Already saved, skipped.")
    else:
        flash(f"Supabase error: {r.text[:200]}")
    return redirect(url_for("index"))


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8000)
