import csv, io, json, os, sqlite3, re
from contextlib import closing
from functools import wraps
from xml.sax.saxutils import escape
from flask import Flask, Response, abort, render_template, request, redirect, url_for, flash, session
from urllib.parse import urlparse, urljoin
from bs4 import BeautifulSoup
import requests
from werkzeug.security import generate_password_hash, check_password_hash
from analyzer import analyze, check_public, crawl_site, fetch
from ai import suggest

app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY", "change-this-secret-before-deployment")
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = os.getenv("COOKIE_SECURE", "0") == "1"
DB = os.path.join(os.path.dirname(__file__), "seo.db")

def connect():
    con = sqlite3.connect(DB); con.row_factory = sqlite3.Row; return con

def init_db():
    with closing(connect()) as con:
        con.execute("""CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL, role TEXT NOT NULL DEFAULT 'user',
            created TEXT DEFAULT CURRENT_TIMESTAMP)""")
        con.execute("""CREATE TABLE IF NOT EXISTS audits (
            id INTEGER PRIMARY KEY AUTOINCREMENT, url TEXT NOT NULL, score INTEGER NOT NULL,
            created TEXT DEFAULT CURRENT_TIMESTAMP, result_json TEXT NOT NULL, user_id INTEGER)""")
        con.execute("""CREATE TABLE IF NOT EXISTS crawls (
            id INTEGER PRIMARY KEY AUTOINCREMENT, url TEXT NOT NULL,
            created TEXT DEFAULT CURRENT_TIMESTAMP, result_json TEXT NOT NULL, user_id INTEGER)""")
        for table in ("audits", "crawls"):
            columns = {r[1] for r in con.execute(f"PRAGMA table_info({table})")}
            if "user_id" not in columns:
                con.execute(f"ALTER TABLE {table} ADD COLUMN user_id INTEGER")
        con.commit()
init_db()

@app.after_request
def security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    return response

def csv_response(header, rows, filename):
    """CSV with a BOM so Excel reads UTF-8, and cells that look like formulas made safe."""
    def safe(v): return "'" + v if isinstance(v, str) and v.lstrip().startswith(("=", "+", "-", "@")) else v
    out = io.StringIO(); w = csv.writer(out); w.writerow(header)
    w.writerows([safe(v) for v in row] for row in rows)
    return Response("\ufeff" + out.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename={filename}"})

def recent_history(user_id):
    with closing(connect()) as con:
        return con.execute("SELECT id, url, score, created FROM audits WHERE user_id=? ORDER BY id DESC LIMIT 12", (user_id,)).fetchall()

def login_required(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        if not session.get("user_id"):
            return redirect(url_for("login", next=request.path))
        return fn(*args, **kwargs)
    return wrapped

@app.route("/register", methods=["GET", "POST"])
def register():
    error = None
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        if not re.fullmatch(r"[A-Za-z0-9_.-]{3,32}", username):
            error = "Username must be 3–32 characters (letters, numbers, dot, underscore or hyphen)."
        elif len(password) < 10:
            error = "Use a password with at least 10 characters."
        else:
            try:
                with closing(connect()) as con:
                    role = "admin" if con.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0 else "user"
                    cur = con.execute("INSERT INTO users(username,password_hash,role) VALUES(?,?,?)",
                                      (username, generate_password_hash(password), role))
                    con.commit(); session.clear(); session["user_id"] = cur.lastrowid
                    session["username"] = username; session["role"] = role
                return redirect(url_for("home"))
            except sqlite3.IntegrityError:
                error = "That username is already registered."
    return render_template("auth.html", mode="register", error=error)

@app.route("/login", methods=["GET", "POST"])
def login():
    error = None
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        with closing(connect()) as con:
            user = con.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
        if user and check_password_hash(user["password_hash"], password):
            session.clear(); session["user_id"] = user["id"]; session["username"] = user["username"]; session["role"] = user["role"]
            destination = request.args.get("next", "")
            if not destination.startswith("/") or destination.startswith("//"):
                destination = url_for("home")
            return redirect(destination)
        error = "Invalid username or password."
    return render_template("auth.html", mode="login", error=error)

@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("login"))

@app.route("/", methods=["GET", "POST"])
@login_required
def home():
    results, errors = [], []
    if request.method == "POST":
        urls = list(dict.fromkeys(x.strip() for x in request.form.get("urls", "").splitlines() if x.strip()))[:5]
        if not urls: flash("Enter at least one website URL.")
        for target in urls:
            try:
                page = analyze(target); page["ai"] = suggest(page)
                with closing(connect()) as con:
                    cur = con.execute("INSERT INTO audits (url, score, result_json, user_id) VALUES (?, ?, ?, ?)",
                                      (page["url"], page["score"], json.dumps(page), session["user_id"]))
                    page["audit_id"] = cur.lastrowid; con.commit()
                results.append(page)
            except (requests.RequestException, ValueError, OSError) as exc: errors.append(f"{target}: {str(exc)}")
    with closing(connect()) as con:
        crawls = con.execute("SELECT id,url,created FROM crawls WHERE user_id=? ORDER BY id DESC LIMIT 5", (session["user_id"],)).fetchall()
        audit_total = con.execute("SELECT COUNT(*) FROM audits WHERE user_id=?", (session["user_id"],)).fetchone()[0]
        crawl_total = con.execute("SELECT COUNT(*) FROM crawls WHERE user_id=?", (session["user_id"],)).fetchone()[0]
    return render_template("index.html", results=results, errors=errors, history=recent_history(session["user_id"]), crawls=crawls,
                           audit_total=audit_total, crawl_total=crawl_total)

@app.route("/crawl", methods=["POST"])
@login_required
def crawl():
    target = request.form.get("crawl_url", "").strip()
    try:
        result = crawl_site(target, request.form.get("limit", 20))
        with closing(connect()) as con:
            cur = con.execute("INSERT INTO crawls (url,result_json,user_id) VALUES (?,?,?)", (result["start_url"], json.dumps(result), session["user_id"]))
            crawl_id = cur.lastrowid; con.commit()
        return redirect(url_for("crawl_result", crawl_id=crawl_id))
    except (requests.RequestException, ValueError, OSError) as exc:
        flash(f"Crawl failed: {exc}"); return redirect(url_for("home"))

@app.route("/crawl/<int:crawl_id>")
@login_required
def crawl_result(crawl_id):
    with closing(connect()) as con:
        row = con.execute("SELECT * FROM crawls WHERE id=? AND user_id=?", (crawl_id, session["user_id"])).fetchone()
    if not row: abort(404)
    return render_template("crawl.html", crawl=json.loads(row["result_json"]), crawl_id=crawl_id)

@app.route("/crawl/<int:crawl_id>.csv")
@login_required
def crawl_csv(crawl_id):
    with closing(connect()) as con:
        row = con.execute("SELECT result_json FROM crawls WHERE id=? AND user_id=?", (crawl_id, session["user_id"])).fetchone()
    if not row: abort(404)
    pages = json.loads(row["result_json"])["pages"]
    return csv_response(["URL","Title","SEO score","Words","Issues","Missing image alt"],
        [[p["url"],p["title"],p["score"],p["words"],p["issues"],p["missing_alt"]] for p in pages], "smartseo-crawl.csv")

@app.route("/pagespeed", methods=["POST"])
@login_required
def pagespeed():
    target = request.form.get("speed_url", "").strip()
    if not target:
        return render_template(
            "pagespeed.html", url="", scores={}, vitals={}, strategy="mobile",
            error="Enter a website URL, for example https://example.com."
        ), 400

    if "://" not in target:
        target = "https://" + target

    strategy = "desktop" if request.form.get("strategy") == "desktop" else "mobile"

    def failed(message, status=502):
        return render_template(
            "pagespeed.html", url=target, scores={}, vitals={},
            strategy=strategy, error=message
        ), status

    # The PageSpeed Insights API requires an API key for authenticated quota.
    # Support both common environment-variable names for easier deployment.
    api_key = (os.getenv("PAGESPEED_API_KEY") or
               os.getenv("GOOGLE_PAGESPEED_API_KEY") or "").strip()
    if not api_key:
        return failed(
            "Google PageSpeed API key is not configured. Create a key, enable "
            "the PageSpeed Insights API in Google Cloud, then add it as "
            "PAGESPEED_API_KEY in your hosting environment and restart/redeploy.",
            503
        )

    try:
        check_public(target)

        params = [
            ("url", target),
            ("strategy", strategy),
            ("key", api_key),
            ("category", "PERFORMANCE"),
            ("category", "SEO"),
            ("category", "ACCESSIBILITY"),
            ("category", "BEST_PRACTICES"),
        ]
        response = requests.get(
            "https://www.googleapis.com/pagespeedonline/v5/runPagespeed",
            params=params,
            timeout=(15, 120),
            headers={"Accept": "application/json", "User-Agent": "SmartSEO-Pro/4.0"}
        )

        try:
            data = response.json()
        except ValueError:
            data = {}

        if not response.ok:
            api_error = data.get("error", {}) if isinstance(data, dict) else {}
            api_message = api_error.get("message", "") if isinstance(api_error, dict) else ""
            api_status = api_error.get("status", "") if isinstance(api_error, dict) else ""

            if response.status_code == 429:
                return failed(
                    "Google PageSpeed quota exceeded. Wait and try again, or "
                    "check the API quota in Google Cloud Console."
                )
            if response.status_code in (400, 403):
                detail = api_message or "Google rejected the request."
                return failed(
                    f"Google PageSpeed returned HTTP {response.status_code}"
                    f"{' (' + api_status + ')' if api_status else ''}: {detail} "
                    "Check that the PageSpeed Insights API is enabled and that "
                    "the API key is valid and not restricted incorrectly."
                )
            if response.status_code == 404:
                return failed("Google PageSpeed could not analyze this URL. Check that the page is publicly accessible.")
            detail = api_message or "Please try again later."
            return failed(f"Google PageSpeed returned HTTP {response.status_code}: {detail}")

        lighthouse = data.get("lighthouseResult")
        if not isinstance(lighthouse, dict):
            return failed("Google returned a response without Lighthouse results. Try another public page.")

        categories = lighthouse.get("categories", {})
        metrics = lighthouse.get("audits", {})
        summary = {
            key: round(value.get("score") * 100)
            if isinstance(value, dict) and value.get("score") is not None else None
            for key, value in categories.items()
        }
        metric_ids = (
            "largest-contentful-paint",
            "cumulative-layout-shift",
            "total-blocking-time",
            "first-contentful-paint",
            "speed-index",
        )
        vitals = {
            key: metrics.get(key, {}).get("displayValue", "—")
            for key in metric_ids
        }

        return render_template(
            "pagespeed.html", url=target, scores=summary,
            vitals=vitals, strategy=strategy, error=None
        )

    except ValueError as exc:
        return failed(str(exc), 400)
    except requests.Timeout:
        return failed("Google PageSpeed took too long to analyze this page. Try again; some pages take over a minute.")
    except requests.RequestException:
        return failed("Could not connect to Google's PageSpeed service. Check the server's internet connection and try again.")



@app.route("/export.xlsx")
@login_required
def export_xlsx():
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill, Alignment
    except ImportError:
        abort(500, "Install openpyxl to export Excel reports.")
    with closing(connect()) as con:
        rows = con.execute("SELECT url,score,created FROM audits WHERE user_id=? ORDER BY id DESC", (session["user_id"],)).fetchall()
    wb = Workbook(); ws = wb.active; ws.title = "SEO Audit History"
    ws.append(["Website URL", "SEO Score", "Created (UTC)"])
    for row in rows: ws.append(list(row))
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="172554")
    ws.freeze_panes = "A2"; ws.auto_filter.ref = ws.dimensions
    ws.column_dimensions["A"].width = 58; ws.column_dimensions["B"].width = 16; ws.column_dimensions["C"].width = 24
    buf = io.BytesIO(); wb.save(buf); buf.seek(0)
    return Response(buf.getvalue(), mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": "attachment; filename=smartseo-audits.xlsx"})

@app.route("/broken-links", methods=["GET", "POST"])
@login_required
def broken_links():
    result = None; error = None; target = ""
    if request.method == "POST":
        target = request.form.get("link_url", "").strip()
        try:
            page = analyze(target)
            links = list(dict.fromkeys(page.get("internal_urls", [])))[:25]
            checked = []
            for link in links:
                try:
                    r = fetch(link)
                    checked.append({"url": link, "status": r.status_code, "ok": r.status_code < 400})
                except (requests.RequestException, ValueError, OSError) as exc:
                    checked.append({"url": link, "status": "Error", "ok": False, "error": str(exc)[:120]})
            result = {"checked": checked, "broken": sum(not x["ok"] for x in checked), "total": len(checked)}
        except (requests.RequestException, ValueError, OSError) as exc:
            error = str(exc)
    return render_template("broken_links.html", result=result, error=error, target=target)

@app.route("/compare", methods=["GET", "POST"])
@login_required
def compare_sites():
    results = []; errors = []
    if request.method == "POST":
        urls = list(dict.fromkeys(x.strip() for x in request.form.get("compare_urls", "").splitlines() if x.strip()))[:3]
        for target in urls:
            try:
                page = analyze(target)
                results.append({"url": page["url"], "score": page["score"], "title": page["title"],
                                "words": page["words"], "images": page["images"], "missing_alt": page["missing_alt"],
                                "internal_links": page["internal_links"], "checks_passed": sum(c["ok"] for c in page["checks"]),
                                "checks_total": len(page["checks"])})
            except (requests.RequestException, ValueError, OSError) as exc:
                errors.append(f"{target}: {str(exc)}")
    return render_template("compare.html", results=results, errors=errors)

@app.route("/tools", methods=["GET", "POST"])
@login_required
def tools_page():
    result = None
    error = None
    target = ""
    if request.method == "POST":
        target = request.form.get("tool_url", "").strip()
        if "://" not in target:
            target = "https://" + target
        try:
            check_public(target)
            response = fetch(target)
            response.raise_for_status()
            headers = {k: v for k, v in response.headers.items() if k.lower() in {
                "content-type", "content-length", "cache-control", "last-modified", "etag",
                "server", "content-encoding", "strict-transport-security", "x-robots-tag"}}
            html = response.text if "html" in response.headers.get("content-type", "").lower() else ""
            soup = BeautifulSoup(html, "html.parser") if html else BeautifulSoup("", "html.parser")
            canonical = soup.find("link", rel=lambda x: x and "canonical" in x)
            robots_meta = soup.find("meta", attrs={"name": re.compile("^robots$", re.I)})
            robots_url = urljoin(f"{urlparse(response.url).scheme}://{urlparse(response.url).netloc}/", "robots.txt")
            sitemap_url = urljoin(f"{urlparse(response.url).scheme}://{urlparse(response.url).netloc}/", "sitemap.xml")
            robots_text = ""
            sitemap_locations = []
            try:
                rr = fetch(robots_url)
                if rr.status_code == 200:
                    robots_text = rr.text[:12000]
                    for line in robots_text.splitlines():
                        if line.lower().startswith("sitemap:"):
                            sitemap_locations.append(line.split(":", 1)[1].strip())
            except (requests.RequestException, ValueError, OSError):
                pass
            if not sitemap_locations:
                sitemap_locations = [sitemap_url]
            sitemap_entries = []
            sitemap_errors = []
            for sm_url in sitemap_locations[:3]:
                try:
                    sm = fetch(sm_url)
                    if sm.status_code == 200:
                        xml = BeautifulSoup(sm.content, "xml")
                        sitemap_entries.extend(x.get_text(strip=True) for x in xml.find_all("loc")[:100])
                except (requests.RequestException, ValueError, OSError):
                    sitemap_errors.append(sm_url)
            result = {"final_url": response.url, "status": response.status_code, "headers": headers,
                      "canonical": urljoin(response.url, canonical.get("href")) if canonical and canonical.get("href") else "Not found",
                      "robots_meta": robots_meta.get("content", "") if robots_meta else "No robots meta tag",
                      "x_robots": response.headers.get("X-Robots-Tag", "Not supplied"),
                      "robots_url": robots_url, "robots_text": robots_text,
                      "sitemap_entries": list(dict.fromkeys(sitemap_entries))[:100], "sitemap_errors": sitemap_errors}
        except (requests.RequestException, ValueError, OSError) as exc:
            error = str(exc)
    return render_template("tools.html", result=result, error=error, target=target)

@app.route("/export.csv")
@login_required
def export():
    with closing(connect()) as con: rows=con.execute("SELECT url,score,created FROM audits WHERE user_id=? ORDER BY id DESC", (session["user_id"],)).fetchall()
    return csv_response(["URL","SEO score","Created (UTC)"], [tuple(r) for r in rows], "smartseo-audits.csv")

@app.route("/report/<int:audit_id>.pdf")
@login_required
def report(audit_id):
    try:
        from reportlab.lib.pagesizes import A4
        from reportlab.lib import colors
        from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
        from reportlab.lib.units import mm
        from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
    except ImportError: abort(500,"Install reportlab to export PDF reports.")
    with closing(connect()) as con: row=con.execute("SELECT result_json FROM audits WHERE id=? AND user_id=?",(audit_id, session["user_id"])).fetchone()
    if not row: abort(404)
    data=json.loads(row["result_json"]); buf=io.BytesIO()
    doc=SimpleDocTemplate(buf,pagesize=A4,rightMargin=18*mm,leftMargin=18*mm,topMargin=16*mm,bottomMargin=16*mm)
    styles=getSampleStyleSheet(); styles.add(ParagraphStyle(name="Small",parent=styles["BodyText"],fontSize=8,leading=11))
    styles.add(ParagraphStyle(name="TableHead",parent=styles["Small"],textColor=colors.white,fontName="Helvetica-Bold"))
    # Page text is untrusted: escape it, and use the bundled font for Hindi/Devanagari.
    page_text=" ".join((data["url"],data["title"],data["description"]))
    if any("\u0900"<=ch<="\u097f" for ch in page_text):
        pdfmetrics.registerFont(TTFont("Devanagari",os.path.join(os.path.dirname(os.path.abspath(__file__)),"fonts","NotoSansDevanagari-Regular.ttf"),shapable=True))
        for name in ("BodyText","Heading2"): styles[name].fontName="Devanagari"; styles[name].shaping=1
    story=[Paragraph("SmartSEO Website Audit Report",styles["Title"]),Spacer(1,6*mm),
      Paragraph(escape(data["url"]),styles["Heading2"]),Paragraph(f"SEO score: <b>{data['score']}/100</b>",styles["Heading1"]),
      Paragraph(f"Title: {escape(data['title'] or 'Missing')}",styles["BodyText"]),
      Paragraph(f"Meta description: {escape(data['description'] or 'Missing')}",styles["BodyText"]),
      Paragraph(f"Visible words: {data['words']} | Images: {data['images']} | Missing alt: {data['missing_alt']}",styles["BodyText"]),Spacer(1,5*mm)]
    rows=[["Check","Status","Recommendation"]]+[[x["name"],"Pass" if x["ok"] else "Review","Passed" if x["ok"] else x["advice"]] for x in data["checks"]]
    table=Table([[Paragraph(escape(str(c)),styles["Small" if i else "TableHead"]) for c in r] for i,r in enumerate(rows)],colWidths=[43*mm,20*mm,105*mm],repeatRows=1)
    table.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),colors.HexColor("#172554")),("TEXTCOLOR",(0,0),(-1,0),colors.white),("GRID",(0,0),(-1,-1),.35,colors.HexColor("#CBD5E1")),("VALIGN",(0,0),(-1,-1),"TOP"),("ROWBACKGROUNDS",(0,1),(-1,-1),[colors.white,colors.HexColor("#F1F5F9")]),("PADDING",(0,0),(-1,-1),6)]))
    story.append(table); doc.build(story); buf.seek(0)
    return Response(buf.getvalue(),mimetype="application/pdf",headers={"Content-Disposition":f"attachment; filename=smartseo-report-{audit_id}.pdf"})

@app.errorhandler(413)
def too_large(_): return "Request too large. Keep the URL list under 16 KB.",413

if __name__=="__main__": app.run(host="127.0.0.1",port=int(os.getenv("PORT",5000)),debug=False)
