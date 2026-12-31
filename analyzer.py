"""Safe, educational SEO checks and same-domain crawler."""
import ipaddress, re, socket, sys, time, unicodedata
from collections import Counter, deque
from urllib.parse import urlparse, urljoin, urldefrag
from urllib.robotparser import RobotFileParser
import requests
from bs4 import BeautifulSoup

HEADERS = {"User-Agent": "SmartSEO-Audit/3.1"}
ROBOTS_AGENT = "SmartSEO-Audit"
TIMEOUT = (5, 12)
MAX_BYTES = 2 * 1024 * 1024
STOP_WORDS = set("""the and for with that this from your have are was were you our their they them into about which when what where how why can will would should could not but all any its has had his her she him who use using used page website site more most very also than then there here""".split())

# Letters and digits of any language. Vowel signs (as in Hindi) are combining marks, which \w leaves out.
_MARKS = "".join(c for c in map(chr, range(0x300, sys.maxunicode + 1)) if unicodedata.category(c)[0] == "M")
WORD_RE = re.compile(r"[^\W_][\w'\u200c\u200d" + _MARKS + r"-]*")

def _public_host(host):
    try:
        addresses = {x[4][0] for x in socket.getaddrinfo(host, None)}
    except socket.gaierror as exc:
        raise ValueError("The domain could not be resolved.") from exc
    if not addresses or any(not ipaddress.ip_address(addr).is_global for addr in addresses):
        raise ValueError("Private, local, or non-public network addresses are not allowed.")

def check_public(url):
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname or p.username or p.password:
        raise ValueError("Enter a valid public http or https URL.")
    _public_host(p.hostname)

def fetch(url, hops=4):
    current = url
    for _ in range(hops + 1):
        check_public(current)
        with requests.get(current, headers=HEADERS, timeout=TIMEOUT, allow_redirects=False, stream=True) as r:
            if r.is_redirect:
                loc = r.headers.get("location")
                if not loc: return r
                current = urljoin(current, loc)
                continue
            length = r.headers.get("content-length")
            if length and int(length) > MAX_BYTES:
                raise ValueError("The page is larger than the 2 MB audit limit.")
            data = bytearray()
            for chunk in r.iter_content(16384):
                data.extend(chunk)
                if len(data) > MAX_BYTES:
                    raise ValueError("The page is larger than the 2 MB audit limit.")
            r._content = bytes(data); r._content_consumed = True
            return r
    raise ValueError("Too many redirects.")

def decode_html(r):
    """Use the server's charset, then UTF-8; otherwise let BeautifulSoup read the page's own charset tag."""
    declared = re.search(r"charset=[\"']?([\w-]+)", r.headers.get("content-type", ""), re.I)
    for encoding in ([declared.group(1)] if declared else []) + ["utf-8-sig"]:
        try: return r.content.decode(encoding)
        except (LookupError, UnicodeDecodeError): pass
    return r.content

def link_has_name(a):
    """A link is descriptive if it has text, a label, or an image with alt text."""
    return bool(a.get_text(" ", strip=True) or a.get("aria-label") or a.get("aria-labelledby") or a.get("title")
                or any((i.get("alt") or "").strip() for i in a.find_all("img")))

def analyze_html(html, url):
    soup = BeautifulSoup(html, "html.parser")
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    meta = soup.find("meta", attrs={"name": re.compile("^description$", re.I)})
    desc = (meta.get("content") or "").strip() if meta else ""
    h1 = [h.get_text(" ", strip=True) for h in soup.find_all("h1")]
    imgs = soup.find_all("img")
    no_alt = sum(1 for i in imgs if i.get("alt") is None or not i.get("alt", "").strip())
    missing_dimensions = sum(1 for i in imgs if not i.get("width") or not i.get("height"))
    lazy_images = sum(1 for i in imgs if i.get("loading", "").lower() == "lazy")
    parsed = urlparse(url)
    links = [urljoin(url, a["href"]) for a in soup.find_all("a", href=True)]
    web_links = [urldefrag(x)[0] for x in links if urlparse(x).scheme in ("http", "https")]
    internal_urls = list(dict.fromkeys(x for x in web_links if urlparse(x).netloc.lower() == parsed.netloc.lower()))
    internal = len(internal_urls); external = len(web_links) - internal
    canonical = soup.find("link", rel=lambda x: x and "canonical" in x)
    viewport = soup.find("meta", attrs={"name": re.compile("^viewport$", re.I)})
    og = soup.find("meta", property="og:title")
    lang = soup.html.get("lang") if soup.html else None
    robots_meta = soup.find("meta", attrs={"name": re.compile("^robots$", re.I)})
    twitter_card = soup.find("meta", attrs={"name": re.compile("^twitter:card$", re.I)})
    hreflang = soup.find("link", rel=lambda x: x and "alternate" in x, hreflang=True)
    og_description = soup.find("meta", property="og:description")
    charset = soup.find("meta", charset=True) or soup.find("meta", attrs={"http-equiv": re.compile("content-type", re.I)})
    nofollow_links = sum(1 for a in soup.find_all("a", href=True) if "nofollow" in (a.get("rel") or []))
    robots_noindex = bool(robots_meta and "noindex" in robots_meta.get("content", "").lower())
    schema = bool(soup.find_all("script", attrs={"type": re.compile("ld\\+json", re.I)}))
    links_named = all(link_has_name(a) for a in soup.find_all("a", href=True))
    for t in soup(["script", "style", "noscript", "svg"]): t.decompose()
    text = soup.get_text(" ", strip=True)
    words_list = WORD_RE.findall(text.lower())
    words = len(words_list)
    keywords = [{"word": w, "count": n} for w, n in Counter(x for x in words_list if len(x) > 3 and x not in STOP_WORDS).most_common(10)]
    checks = [
        ("Title length", 30 <= len(title) <= 60, 10, f"{len(title)} characters; recommended range is 30–60."),
        ("Meta description", 70 <= len(desc) <= 160, 10, f"{len(desc)} characters; recommended range is 70–160."),
        ("Single H1", len(h1) == 1, 8, f"Found {len(h1)} H1 headings; use one descriptive H1."),
        ("Image alt text", no_alt == 0, 7, f"{no_alt} of {len(imgs)} images have missing or empty alt text."),
        ("Content length", words >= 300, 7, f"Found {words} visible words; add useful content where appropriate."),
        ("HTTPS", parsed.scheme == "https", 8, "Serve the page over HTTPS."),
        ("Mobile viewport", bool(viewport), 7, "Add a responsive viewport meta tag."),
        ("Canonical URL", bool(canonical), 6, "Add a canonical link when appropriate."),
        ("Open Graph title", bool(og), 4, "Add og:title for social sharing."),
        ("HTML language", bool(lang), 4, "Set the lang attribute on the html element."),
        ("Internal links", internal >= 3, 5, f"Found {internal} internal links; add useful contextual links."),
        ("Heading structure", bool(soup.find(["h2", "h3"])), 4, "Use subheadings to organize long-form content."),
        ("Favicon", bool(soup.find("link", rel=lambda x: x and "icon" in x)), 2, "Add a favicon."),
        ("Robots indexability", not robots_noindex, 5, "The page contains a noindex directive; verify this is intentional."),
        ("Structured data", schema, 4, "Consider adding relevant JSON-LD structured data."),
        ("Social image", bool(soup.find("meta", property="og:image")), 3, "Add an og:image for social previews."),
        ("Descriptive links", links_named, 3, "Some links have no text, aria-label or image alt text."),
        ("Favicon and metadata", bool(title and desc), 3, "Add a useful title and meta description."),
        ("Twitter card", bool(twitter_card), 2, "Add twitter:card metadata for richer social previews."),
        ("Open Graph description", bool(og_description), 2, "Add og:description to improve social link previews."),
        ("Character encoding", bool(charset), 2, "Declare the document character encoding, preferably UTF-8."),
        ("Hreflang annotations", bool(hreflang), 1, "Add hreflang only if the site has localized language or regional versions."),
    ]
    return {"url": url, "title": title, "description": desc, "h1": h1, "words": words,
            "images": len(imgs), "missing_alt": no_alt, "missing_dimensions": missing_dimensions,
            "lazy_images": lazy_images, "internal_links": internal,
            "external_links": external, "internal_urls": internal_urls[:100],
            "keywords": keywords, "text": text[:2500], "nofollow_links": nofollow_links,
            "title_length": len(title), "description_length": len(desc),
            "keyword_density": [{"word": x["word"], "count": x["count"], "density": round(x["count"] * 100 / max(words, 1), 2)} for x in keywords],
            "score": min(100, sum(points for _, ok, points, _ in checks if ok)),
            "checks": [{"name": n, "ok": ok, "advice": advice, "points": pts} for n, ok, pts, advice in checks]}

def site_files(root):
    """Fetch robots.txt and sitemap.xml once per site."""
    found = {}
    for name in ("robots.txt", "sitemap.xml"):
        try:
            r = fetch(urljoin(root, name))
            found[name] = r.text if r.status_code == 200 else None
        except (requests.RequestException, ValueError, OSError): found[name] = None
    return found

def analyze(url, site_cache=None):
    if "://" not in url: url = "https://" + url.strip()
    site_cache = {} if site_cache is None else site_cache
    start = time.time()
    r = fetch(url); r.raise_for_status()
    html = decode_html(r)
    ctype = r.headers.get("content-type", "")
    if "html" not in ctype.lower() and not r.content.lstrip().lower().startswith((b"<!doctype html", b"<html")):
        raise ValueError("The URL did not return an HTML page.")
    result = analyze_html(html, r.url)
    result["status_code"] = r.status_code
    result["seconds"] = round(time.time() - start, 2)
    root = f"{urlparse(r.url).scheme}://{urlparse(r.url).netloc}/"
    if root not in site_cache: site_cache[root] = site_files(root)
    for name, body in site_cache[root].items():
        result["checks"].append({"name": name, "ok": body is not None, "advice": f"Make sure /{name} exists and is accessible.", "points": 0})
    return result

def crawl_site(start_url, limit=20):
    """Crawl same-domain HTML pages, obeying robots.txt. The start page is always audited."""
    limit = max(1, min(int(limit), 30))
    site_cache = {}
    first = analyze(start_url, site_cache)
    origin = urlparse(first["url"]); host = origin.netloc.lower()
    robots = RobotFileParser()
    robots.parse((site_cache[f"{origin.scheme}://{origin.netloc}/"]["robots.txt"] or "").splitlines())
    queue = deque([first["url"]]); seen = set(); final_urls = set(); pages = []; errors = []
    # Redirects and failures do not use up the page limit, but total attempts stay bounded.
    while queue and len(pages) < limit and len(seen) < limit * 3:
        current = queue.popleft()
        if current in seen: continue
        seen.add(current)
        if current in final_urls: continue
        if current != first["url"] and not robots.can_fetch(ROBOTS_AGENT, current):
            errors.append({"url": current, "error": "Skipped: blocked by robots.txt."}); continue
        try:
            page = first if current == first["url"] else analyze(current, site_cache)
            if page["url"] in final_urls: continue
            if urlparse(page["url"]).netloc.lower() != host:
                errors.append({"url": current, "error": "Skipped: redirects to another domain."}); continue
            final_urls.add(page["url"])
            pages.append({"url": page["url"], "title": page["title"], "score": page["score"],
                          "words": page["words"], "issues": sum(not c["ok"] for c in page["checks"]),
                          "missing_alt": page["missing_alt"]})
            for link in page.get("internal_urls", []):
                if link not in seen and len(queue) < 100: queue.append(link)
        except (requests.RequestException, ValueError, OSError) as exc:
            errors.append({"url": current, "error": str(exc)[:180]})
    return {"start_url": first["url"], "pages": pages, "errors": errors,
            "crawled": len(pages), "average_score": round(sum(p["score"] for p in pages)/len(pages)) if pages else 0,
            "total_issues": sum(p["issues"] for p in pages)}
