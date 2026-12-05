"""SF SPCA adoptable dogs from sfspca.org's public adoption API and profile pages.

Adapted from Nick's sfspca_scraper/scrape.py (the one he ran by hand to make data/manual/sfspca_snapshot_*):
- the roster comes from the public JSON endpoint the adoptions page itself uses
- each dog's public profile page gives name, age, sex, weight, breed, story and photo URLs

Rules (from the project): plain, identified, rate-limited GET requests only. We respect robots.txt and
never work around a bot check. If the site refuses (robots.txt, 403/429, or a Cloudflare challenge page),
we stop and the caller keeps the last good data.

Writes data/sfspca_live/dogs.json in the same shape as a manual snapshot's dogs.json (no HTML, no photos;
photos are downloaded later by scrape.py like every other shelter's).
"""
import datetime as dt
import json
import re
import time
import urllib.robotparser
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

BASE = "https://www.sfspca.org"
API = BASE + "/wp-json/sfspca/v1/adoption"
PARAMS = {"per_page": 18, "page": 1, "orderby": "rand", "order": "ASC",
          "ignored-terms[sfspca-adoption-species][]": 55, "ignored-terms[sfspca-adoption-site][]": 59}
ID_RE = re.compile(r"/sfspca-adoption/(\d+)/?$")
UA = "DoggieDate/0.3 (adoption aggregator proof of concept; built with Muttville staff)"
DELAY = 1.0


class Refused(Exception):
    """The site said no. Stop, don't retry harder."""


def dog_id(url):
    m = ID_RE.search(urlparse(url or "").path)
    return m.group(1) if m else None


def clean(s):
    return " ".join((s or "").split())


def is_banner(s):
    return clean(s).lower().startswith("our adoptions center")


class Client:
    def __init__(self, log):
        self.log = log
        self.s = requests.Session()
        self.s.headers.update({"User-Agent": UA, "Accept": "*/*"})
        self.robots = urllib.robotparser.RobotFileParser()
        try:
            r = self.s.get(BASE + "/robots.txt", timeout=(10, 20))
            self._check(r)
            self.robots.parse(r.text.splitlines() if r.ok else [])
        except Refused:
            raise
        except Exception as e:  # unreachable robots.txt: treat as no rules, like most crawlers
            self.log(f"sfspca: robots.txt unavailable ({e})")
            self.robots.parse([])

    def _check(self, r):
        challenge = r.headers.get("cf-mitigated") == "challenge" or (
            r.status_code in (403, 503) and ("Just a moment" in r.text[:4000] or "cf-chl" in r.text[:8000]))
        if challenge:
            raise Refused(f"Cloudflare challenge on {r.url}")
        if r.status_code in (401, 403, 429):
            raise Refused(f"HTTP {r.status_code} on {r.url}")

    def get(self, url, **kw):
        if not self.robots.can_fetch(UA, url):
            raise Refused(f"robots.txt disallows {url}")
        time.sleep(DELAY)
        for attempt in range(3):
            r = self.s.get(url, timeout=(10, 35), **kw)
            self._check(r)
            if r.status_code in (500, 502, 503, 504) and attempt < 2:
                time.sleep(4 * (attempt + 1))
                continue
            r.raise_for_status()
            return r


def roster(data):
    out = {}
    for x in data.get("resultSet", []):
        i = dog_id(x.get("url"))
        if i:
            out[i] = {"dog_id": i, "profile_url": x.get("url"), "wordpress_id": x.get("id", "")}
    for x in data.get("items", []):
        i = dog_id(x.get("permalink"))
        if not i:
            continue
        d = out.setdefault(i, {"dog_id": i, "profile_url": x.get("permalink")})
        parts = (x.get("statsLabel") or "").split(",")
        d.update(name=x.get("title", ""), thumbnail_url=x.get("thumb", ""),
                 age=parts[0].strip() if parts else "", gender=parts[1].strip() if len(parts) > 1 else "",
                 weight=parts[2].strip() if len(parts) > 2 else "")
    return out


def parse_profile(html, url, name=""):
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup.select("script,style,header,footer,nav,noscript"):
        tag.decompose()
    h = soup.find("h1", string=lambda x: x and clean(x).lower() == name.lower()) if name and not is_banner(name) else None
    if not h:
        h = next((x for x in soup.find_all("h1") if clean(x.get_text()) and not is_banner(x.get_text())), None)
    if not h:
        raise ValueError("no profile heading")
    name = clean(h.get_text(" ", strip=True))
    chunks, paragraphs = [], []
    for el in h.next_elements:
        if getattr(el, "name", None) in ("h1", "h2", "h3") and re.search(
                r"how to adopt|adoption requirements|not ready to adopt", el.get_text(" ", strip=True), re.I):
            break
        if getattr(el, "name", None) == "p":
            t = clean(el.get_text(" ", strip=True))
            if t:
                paragraphs.append(t)
        if isinstance(el, str):
            t = clean(el)
            if t:
                chunks.append(t)
    text = "\n".join(chunks)
    fields = {}
    for label in ("Age", "Gender", "Weight", "Breed"):
        m = re.search(r"(?:^|\n)" + label + r"\s*[:：]?\s*(.*?)(?=\n(?:Age|Gender|Weight|Breed|All Tags)(?:\b|\n)|$)", text, re.S | re.I)
        if m:
            fields[label.lower()] = clean(m.group(1))
    if "age" in fields:
        m = re.search(r"(\d+\s*(?:years?|months?|weeks?)(?:\s+\d+\s*(?:months?|weeks?))?\s+old)", fields["age"], re.I)
        if m:
            fields["age"] = m.group(1)
    narrative = []
    for p in paragraphs:
        if re.match(r"^(Age|Gender|Weight|Breed|All Tags)\b", p, re.I):
            break
        if p.lower() in ("meet me online", "meet me in person") or is_banner(p):
            continue
        narrative.append(p)
    photos = []
    for img in soup.find_all("img"):
        alt = img.get("alt", "")
        a = img.find_parent("a")
        if not (re.search(r"photo\s*\d+", alt, re.I) and name.lower() in alt.lower()):
            continue
        for cand in (a.get("href") if a else None, img.get("data-src"), img.get("src")):
            if cand:
                u = urljoin(url, cand)
                if urlparse(u).scheme == "https" and re.search(r"\.(jpe?g|png|webp)(?:$|\?)", u, re.I):
                    if u not in photos:
                        photos.append(u)
                    break
    return dict(name=name, **fields, first_paragraph_original=narrative[0] if narrative else "",
                additional_profile_text="\n\n".join(narrative[1:]), photo_urls=photos)


def fetch(out, log=print):
    """Returns the number of dogs written, or None if the site refused or the data looks incomplete."""
    dest = out / "data" / "sfspca_live"
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    try:
        c = Client(log)
        data = c.get(API, params=PARAMS).json()
        dogs = roster(data)
        expected = data.get("total", (data.get("pagination") or {}).get("results"))
        if not dogs:
            log("sfspca: API returned no recognizable roster; keeping last good data")
            return None
        log(f"sfspca: roster {len(dogs)} dogs (site says {expected})")
        if isinstance(expected, int) and len(dogs) < 0.8 * expected:
            log("sfspca: roster looks incomplete; keeping last good data")
            return None
        rows, failed = [], 0
        for i, d in dogs.items():
            d = dict(d)
            url = f"{BASE}/sfspca-adoption/{i}/"
            d.update(profile_url=url, retrieved_date=stamp, profile_status="failed")
            try:
                r = c.get(url)
                if dog_id(r.url) != i:
                    raise ValueError("redirected away from profile")
                p = parse_profile(r.text, url, d.get("name", ""))
                d.update({k: v for k, v in p.items() if v})
                d["profile_status"] = "ok" if all(p.get(k) for k in ("name", "age", "gender", "weight", "breed")) else "partial"
            except Refused:
                raise
            except Exception as e:
                failed += 1
                log(f"sfspca: profile {i}: {e}")
            urls = [u for u in d.get("photo_urls") or [] if isinstance(u, str)]
            if d.get("thumbnail_url") and d["thumbnail_url"] not in urls:
                urls.append(d["thumbnail_url"])
            d["photo_urls"] = urls
            if is_banner(d.get("name", "")):
                d["name"] = ""
            rows.append(d)
        if failed > len(rows) / 2:
            log(f"sfspca: {failed} of {len(rows)} profiles failed; keeping last good data")
            return None
    except Refused as e:
        log(f"sfspca: stopped, site refused automated access ({e}); keeping last good data")
        return None
    except Exception as e:
        log(f"sfspca: live fetch failed ({e}); keeping last good data")
        return None
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "dogs.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    (dest / "report.json").write_text(json.dumps({
        "retrieved": stamp, "source": "live API", "expected_roster_count": expected, "records": len(rows),
        "complete_profiles": sum(r["profile_status"] == "ok" for r in rows),
        "failed_profiles": sum(r["profile_status"] == "failed" for r in rows)}, indent=1), encoding="utf-8")
    log(f"sfspca: wrote {len(rows)} dogs to data/sfspca_live/dogs.json")
    return len(rows)
