#!/usr/bin/env python3
"""Build data/pets.json: adoptable dogs from several shelters, with full records.

Sources
  muttville  scraped live from muttville.org (server-rendered pages)
  sfspca     sfspca.org's public adoption API + profile pages (scraper/sfspca_live.py), written to
             data/sfspca_live/. If the site refuses automated access, the newest hand-made snapshot in
             data/manual/sfspca_snapshot_*/ is used instead. Never work around a bot check.
  manual     snapshots in data/manual/*.json, captured by hand

For every pet we keep:
  - normalized fields the app uses (name, sex, age_months, weight_lbs, size, breed, ...)
  - details: every "label: value" fact found on the pet's page, unmodified
  - story: the full bio paragraphs
  - page_text: the full text of the pet's page (main content), so nothing is lost
  - photo_urls: every photo URL; photos: local copies (up to MAX_PHOTOS) for the app
  - first_seen / last_seen; pets that disappear are moved to data/departed.json

Usage: python scraper/scrape.py --out .
"""
import argparse
import datetime as dt
import hashlib
import io
import json
import pathlib
import re
import sys
import time

import requests
from bs4 import BeautifulSoup
from PIL import Image

UA = "ShelterSwipe/0.2 (adoption aggregator proof of concept; built with Muttville staff)"
PAUSE = 0.6
MAX_PHOTOS = 4
PHOTO_WIDTH = 720
DEBUG_PAGES = 3

SHELTERS = {
    "muttville": {
        "name": "Muttville Senior Dog Rescue",
        "short": "Muttville",
        "url": "https://muttville.org",
        "listing": "https://muttville.org/available_mutts",
        "how_to_adopt": "https://muttville.org/how_to_adopt",
    },
    "sfspca": {
        "name": "San Francisco SPCA",
        "short": "SF SPCA",
        "url": "https://www.sfspca.org",
        "listing": "https://www.sfspca.org/adoptions/dogs/",
        "how_to_adopt": "https://www.sfspca.org/adoptions/#process",
    },
}

session = requests.Session()
session.headers["User-Agent"] = UA
NOW = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def log(*a):
    print(*a, file=sys.stderr, flush=True)


FETCH_ERRORS = []


def get(url, binary=False):
    last = None
    for attempt in range(3):
        try:
            r = session.get(url, timeout=30)
            if r.status_code in (403, 404):
                log(f"  {r.status_code} {url}")
                FETCH_ERRORS.append(f"{r.status_code} {r.headers.get('server', '')} {url}")
                return None
            r.raise_for_status()
            time.sleep(PAUSE)
            return r.content if binary else r.text
        except requests.RequestException as e:
            last = e
            time.sleep(2 * (attempt + 1))
    log(f"  failed {url}: {last}")
    FETCH_ERRORS.append(f"failed {url}: {last}")
    return None


def clean(node):
    return re.sub(r"\s+", " ", node.get_text(" ", strip=True) if hasattr(node, "get_text") else str(node)).strip()


# ---------- shared parsing helpers ----------

SIZE_WORDS = {"xs": "XS", "toy": "XS", "x-small": "XS", "extra small": "XS", "small": "S", "medium": "M",
              "large": "L", "xl": "XL", "x-large": "XL", "extra large": "XL", "extra-large": "XL"}
BOILERPLATE = ("©", "all rights reserved", "tax id", "501(c)", "registered trademark", "recaptcha",
               "privacy policy", "sign up", "newsletter", "cookie")


def parse_age_months(text):
    """'Est. 7 yrs' -> 84, '3 y; 2 m' -> 38, '4 m' -> 4, '2y 7m' -> 31."""
    if not text:
        return None
    t = text.lower()
    y = re.search(r"(\d+(?:\.\d+)?)\s*(?:y|yr|yrs|year|years)\b", t)
    m = re.search(r"(\d+)\s*(?:m|mo|mos|month|months)\b", t)
    if not y and not m:
        return None
    return round(float(y.group(1)) * 12 if y else 0) + (int(m.group(1)) if m else 0)


def parse_weight_lbs(text):
    """'24 lbs; 4 oz' -> 24.25, '15 lbs' -> 15.0."""
    if not text:
        return None
    lb = re.search(r"(\d+(?:\.\d+)?)\s*(?:lbs?|pounds)\b", text, re.I)
    oz = re.search(r"(\d+(?:\.\d+)?)\s*oz\b", text, re.I)
    if not lb and not oz:
        return None
    return round((float(lb.group(1)) if lb else 0) + (float(oz.group(1)) / 16 if oz else 0), 2)


def size_from_weight(w):
    if w is None:
        return None
    # Muttville's bands: XS under 6 lbs, S 6-20, M 20-50, L 50-90, XL over 90
    return "XS" if w < 6 else "S" if w < 20 else "M" if w < 50 else "L" if w < 90 else "XL"


def extract_details(root):
    """Every 'label: value' fact on the page, as found."""
    details = {}

    def put(k, v):
        k, v = k.strip().rstrip(":").strip(), v.strip()
        if 0 < len(k) <= 40 and v and k not in details:
            details[k] = v

    for dl in root.find_all("dl"):
        for dt_ in dl.find_all("dt"):
            dd = dt_.find_next_sibling("dd")
            if dd:
                put(clean(dt_), clean(dd))
    for tr in root.find_all("tr"):
        cells = tr.find_all(["th", "td"])
        if len(cells) == 2:
            put(clean(cells[0]), clean(cells[1]))
    for el in root.find_all(["li", "p", "span", "div"]):
        if el.find(["li", "p", "div", "ul"]):
            continue
        m = re.match(r"^([A-Z][A-Za-z0-9 /&'()-]{1,38}):\s*(.{1,200})$", clean(el))
        if m:
            put(m.group(1), m.group(2))
    return details


def main_root(soup):
    root = soup.find("main") or soup.body or soup
    for t in root(["script", "style", "noscript", "nav", "footer", "form", "svg", "iframe"]):
        t.decompose()
    return root


def story_paragraphs(root, min_len=60):
    paras = []
    for p in root.find_all(["p", "div"]):
        if p.name == "div" and p.find(["p", "div"]):
            continue
        t = clean(p)
        if len(t) < min_len or any(b in t.lower() for b in BOILERPLATE):
            continue
        if t not in paras:
            paras.append(t)
    return paras


def meta(soup, key):
    tag = soup.find("meta", attrs={"property": key}) or soup.find("meta", attrs={"name": key})
    return (tag.get("content") or "").strip() if tag else ""


# ---------- Muttville ----------

MV_BASE = "https://muttville.org"
MV_HREF = re.compile(r"^(?:https?://(?:www\.)?muttville\.org)?/mutt/([a-z0-9-]+?-\d+)/?(?:[?#].*)?$", re.I)
MV_PHOTO = re.compile(
    r"https://muttville-media[^\"'\s)<>]*?/images/mutts/[^\"'\s)<>]*?/(\d+)-(\d+)-(?:med|lg|sm|xs|thumb|xl)\.jpe?g", re.I)


def mv_slug(href):
    m = MV_HREF.match((href or "").strip())
    return m.group(1).lower() if m else None


def mv_card_text(a, slug):
    node = a
    for _ in range(6):
        p = node.parent
        if p is None or p.name in ("body", "html"):
            break
        if {mv_slug(x.get("href")) for x in p.find_all("a", href=True)} - {None, slug}:
            break
        node = p
    return clean(node)


SIZE_IN_PARENS = re.compile(r"\(\s*(toy|x-?small|extra small|small|medium|large|x-?large|extra[- ]large|xs|xl)\s*\)", re.I)


def mv_facts(h1):
    """The short block under the dog's name: 'Female / 15 lbs (small) / Est. age: 7 yrs / Location: ... / Status: ...'."""
    p = h1.find_next_sibling("p") if h1 else None
    if not p:
        return {}
    facts, notes = {}, []
    # get_text("\n") puts a line break between text pieces, i.e. at each <br>; works across bs4 versions
    for ln in (re.sub(r"\s+", " ", x).strip() for x in p.get_text("\n").split("\n")):
        if not ln:
            continue
        if re.fullmatch(r"(?i)male|female", ln):
            facts["Sex"] = ln.title()
        elif re.search(r"\d\s*(?:lbs?|pounds)\b", ln, re.I) and ":" not in ln:
            facts["Weight"] = ln
        elif ":" in ln:
            k, v = ln.split(":", 1)
            facts[k.strip()] = v.strip()
        else:
            notes.append(ln)
    if notes:
        facts["Notes"] = "; ".join(notes)
    return facts


def mv_filtered_slugs(field, value):
    html = get(f"{SHELTERS['muttville']['listing']}?filter%5B{field}%5D%5B%5D={value}")
    if not html:
        return None
    soup = BeautifulSoup(html, "html.parser")
    return {s for s in (mv_slug(a["href"]) for a in soup.find_all("a", href=True)) if s}


def scrape_muttville(out, limit=0):
    html = get(SHELTERS["muttville"]["listing"])
    if not html:
        log("muttville: listing unavailable")
        return None
    (out / "debug" / "muttville-list.html").write_text(html)
    soup = BeautifulSoup(html, "html.parser")
    listing, seen = [], set()
    for a in soup.find_all("a", href=True):
        slug = mv_slug(a["href"])
        if slug and slug not in seen:
            seen.add(slug)
            text = mv_card_text(a, slug)
            listing.append({"slug": slug, "list_name": clean(a), "card_text": text,
                            "hospice": "hospice" in text.lower()})
    log(f"muttville: {len(listing)} dogs listed")
    if len(listing) < 5:
        log("muttville: too few dogs parsed; layout may have changed")
        return None
    if limit:
        listing = listing[:limit]

    cat_friendly = {}
    for value in ("Yes", "No", "Unknown"):
        for slug in mv_filtered_slugs("cat_friendly", value) or ():
            cat_friendly[slug] = value

    pets = []
    for i, item in enumerate(listing):
        url = f"{MV_BASE}/mutt/{item['slug']}"
        page = get(url)
        if not page:
            continue
        if i < DEBUG_PAGES:
            (out / "debug" / f"muttville-{item['slug']}.html").write_text(page)
        psoup = BeautifulSoup(page, "html.parser")
        md = meta(psoup, "description") or meta(psoup, "og:description")
        og_title = meta(psoup, "og:title")

        photo_urls, keys = [], set()
        for m in MV_PHOTO.finditer(page):
            if (m.group(1), m.group(2)) not in keys:
                keys.add((m.group(1), m.group(2)))
                base = re.sub(r"-(?:med|lg|sm|xs|thumb|xl)\.(jpe?g)$", "", m.group(0), flags=re.I)
                photo_urls.append(base + "-lg.jpg")

        root = main_root(psoup)
        h1 = root.find("h1")
        name = clean(h1) if h1 else (og_title.split("|")[0].strip() or item["list_name"])
        facts = mv_facts(h1)
        lines = [ln for ln in root.get_text("\n", strip=True).split("\n") if ln.strip()]

        # Breed is the first part of the page description: "Pug | Female | 15 lbs (small) | Status: ..."
        breed = None
        first_part = (md or "").split(" | ")[0].strip()
        if first_part and " | " in (md or "") and not re.search(r"(?i)^(male|female)$|lbs|status:", first_part):
            breed = first_part
        details = {}
        if breed:
            details["Breed"] = breed
        details.update(facts)
        if item["slug"] in cat_friendly:
            details["Cat friendly"] = cat_friendly[item["slug"]]
        if item["hospice"]:
            details["Program"] = "Hospice"
        for k, v in extract_details(root).items():
            details.setdefault(k, v)

        article = root.select_one(".article-content")
        story = [t for t in (clean(p) for p in article.find_all("p")) if t] if article else []
        if not story:
            facts_line = clean(h1.find_next_sibling("p")) if h1 and h1.find_next_sibling("p") else ""
            story = [t for t in story_paragraphs(root) if t != facts_line]

        weight_text = facts.get("Weight")
        weight = parse_weight_lbs(weight_text)
        size_m = SIZE_IN_PARENS.search(weight_text or "")
        age_text = facts.get("Est. age") or facts.get("Age")
        tags = ["Hospice"] if item["hospice"] else []

        pets.append({
            "uid": f"muttville:{item['slug']}",
            "source": "muttville",
            "source_id": item["slug"],
            "species": "dog",
            "name": name,
            "url": url,
            "sex": facts.get("Sex"),
            "age_text": (f"Est. {age_text}" if facts.get("Est. age") else age_text),
            "age_months": parse_age_months(age_text),
            "weight_text": weight_text,
            "weight_lbs": weight,
            "size": SIZE_WORDS.get(size_m.group(1).lower(), size_from_weight(weight)) if size_m else size_from_weight(weight),
            "breed": breed,
            "location": facts.get("Location"),
            "status": facts.get("Status"),
            "cat_friendly": cat_friendly.get(item["slug"]),
            "tags": tags,
            "story": story,
            "details": details,
            "listing_card_text": item["card_text"],
            "meta": {"og_title": og_title, "description": md},
            "page_text": "\n".join(lines)[:20000],
            "photo_urls": photo_urls,
        })
        log(f"  {i + 1:>2}/{len(listing)} {item['slug']}: {len(photo_urls)} photos, "
            f"{len(details)} facts, story {sum(map(len, pets[-1]['story']))} chars")
    return pets


# ---------- manual snapshots ----------

def sfspca_rows(path):
    """SF SPCA roster export: dog_id, wordpress_id, profile_url, name, age, gender, weight, thumbnail_url."""
    import csv
    captured = (re.search(r"\d{4}-\d{2}-\d{2}", path.name) or [None])[0]
    for r in csv.DictReader(path.open(newline="", encoding="utf-8-sig")):
        r = {k.strip(): (v or "").strip() for k, v in r.items() if k}
        if not r.get("dog_id"):
            continue
        yield {
            "uid": f"sfspca:{r['dog_id']}",
            "source": "sfspca",
            "source_id": r["dog_id"],
            "name": r.get("name") or None,
            "url": r.get("profile_url") or f"https://www.sfspca.org/sfspca-adoption/{r['dog_id']}/",
            "sex": r.get("gender") or None,
            "age_text": r.get("age") or None,
            "weight_text": r.get("weight") or None,
            "breed": None,
            "location": None,
            "details": {k: v for k, v in r.items() if v},
            "photo_urls": [r["thumbnail_url"]] if r.get("thumbnail_url") else [],
            "capture": {"method": "manual export from sfspca.org", "file": f"data/manual/{path.name}", "date": captured},
        }


def humanize_age(text):
    """'1 y 6 m' -> '1 year 6 months', '3 m' -> '3 months'. Longer forms pass through."""
    t = (text or "").strip()
    m = re.fullmatch(r"(?:(\d+)\s*y)?\s*;?\s*(?:(\d+)\s*m)?", t)
    if not t or not m or not (m.group(1) or m.group(2)):
        return t or None
    parts = []
    for n, unit in ((m.group(1), "year"), (m.group(2), "month")):
        if n:
            parts.append(f"{n} {unit}{'' if n == '1' else 's'}")
    return " ".join(parts)


def sfspca_profiles(out):
    """Richer SF SPCA export (newest data/manual/sfspca_dogs_*.csv), plus extra photo URLs from
    sfspca_photos_*.csv. Returns {dog_id: {"row": {...}, "photo_urls": [...], "file": name}}."""
    import csv
    d = out / "data" / "manual"
    dogs = sorted(d.glob("sfspca_dogs_*.csv"))
    photos = sorted(d.glob("sfspca_photos_*.csv"))
    prof = {}
    if dogs:
        for r in csv.DictReader(dogs[-1].open(newline="", encoding="utf-8-sig")):
            r = {k.strip(): (v or "").strip() for k, v in r.items() if k and k.strip()}
            if not r.get("dog_id"):
                continue
            try:
                urls = json.loads(r.get("photo_urls") or "[]")
            except ValueError:
                urls = []
            prof[r["dog_id"]] = {"row": r, "photo_urls": [u for u in urls if isinstance(u, str)], "file": dogs[-1].name}
    bios = sorted(d.glob("sfspca_bios_*.csv"))
    if bios:  # hand-edited bios that focus on the dog; override the export's paraphrases
        for r in csv.DictReader(bios[-1].open(newline="", encoding="utf-8-sig")):
            dog = (r.get("dog_id") or "").strip()
            paras = [(r.get(k) or "").strip() for k in sorted(r) if k and k.startswith("bio_")]
            if dog in prof and any(paras):
                prof[dog]["bio"] = [x for x in paras if x]
                prof[dog]["bio_file"] = bios[-1].name
    if photos:
        for r in csv.DictReader(photos[-1].open(newline="", encoding="utf-8-sig")):
            dog, url = (r.get("dog_id") or "").strip(), (r.get("photo_url") or "").strip()
            if dog in prof and url and url not in prof[dog]["photo_urls"]:
                prof[dog]["photo_urls"].append(url)
    return prof


def enrich_sfspca(p, info):
    """Overlay the richer profile export on a roster record. Every column is kept in details."""
    r = info["row"]
    p["name"] = r.get("name") or p.get("name")
    p["sex"] = r.get("gender") or p.get("sex")
    p["age_text"] = humanize_age(r.get("har_age") or p.get("age_text") or r.get("age"))
    p["age_months"] = parse_age_months(r.get("age")) or parse_age_months(p.get("age_text"))
    p["weight_text"] = r.get("weight") or p.get("weight_text")
    p["weight_lbs"] = parse_weight_lbs(r.get("weight")) or parse_weight_lbs(p.get("weight_text"))
    p["size"] = size_from_weight(p["weight_lbs"])
    p["breed"] = r.get("breed") or p.get("breed")
    story = [s for s in (r.get("first_paragraph_paraphrase"), r.get("additional_profile_notes")) if s]
    if not story and r.get("description_summary"):
        story = [r["description_summary"]]
    p["story"] = info.get("bio") or story or p.get("story") or []
    p["details"] = {**p.get("details", {}), **{k: v for k, v in r.items() if v}}
    urls = list(p.get("photo_urls") or [])
    for u in info["photo_urls"] + ([r["thumbnail_url"]] if r.get("thumbnail_url") else []):
        if u not in urls:
            urls.append(u)
    p["photo_urls"] = urls
    if r.get("profile_url"):
        p["url"] = r["profile_url"]
    p.setdefault("capture", {})["profile_file"] = f"data/manual/{info['file']}"
    if info.get("bio_file"):
        p["capture"]["bio_file"] = f"data/manual/{info['bio_file']}"
    return p


def sfspca_snapshot(out):
    """Complete SF SPCA dataset (newest data/manual/sfspca_snapshot_*/dogs.json). When present it is the
    authoritative SF SPCA list. Names, dog-focused bios and compatibility come from sfspca_bios_*.csv;
    older exports only fill in photo URLs for dogs the snapshot has no photos for."""
    import csv
    d = out / "data" / "manual"
    snaps = sorted(x for x in d.glob("sfspca_snapshot_*") if (x / "dogs.json").exists())
    live = out / "data" / "sfspca_live"
    live_stamp = json.loads((live / "report.json").read_text()).get("retrieved", "") if (live / "report.json").exists() else ""
    # Use the live fetch when it's newer than the newest hand-made snapshot (folder names carry the UTC stamp).
    use_live = bool(live_stamp) and (not snaps or live_stamp > snaps[-1].name.split("_")[-1])
    if not snaps and not use_live:
        return None
    snap = live if use_live else snaps[-1]
    manual_snap = snaps[-1] if snaps else None
    bios = {}
    bio_files = sorted(d.glob("sfspca_bios_*.csv"))
    if bio_files:
        for r in csv.DictReader(bio_files[-1].open(newline="", encoding="utf-8-sig")):
            r = {k.strip(): (v or "").strip() for k, v in r.items() if k}
            if r.get("dog_id"):
                bios[r["dog_id"]] = r
    older = sfspca_profiles(out)
    rows = []
    for r in json.loads((snap / "dogs.json").read_text()):
        dog = str(r.get("dog_id") or "").strip()
        if not dog:
            continue
        b = bios.get(dog, {})
        name = b.get("name") or r.get("name") or ""
        if len(name) > 40:  # some records carry the site banner instead of the dog's name
            name = None
        story = [b[k] for k in sorted(b) if k.startswith("bio_") and b[k]]
        if not story:  # no hand-written bio yet: the shelter's text, minus fees and adoption logistics
            story = dog_only_story([r.get("first_paragraph_original")] + (r.get("additional_profile_text") or "").split("\n\n"))
        urls = [u for u in (r.get("photo_urls") or []) if isinstance(u, str)]
        if r.get("thumbnail_url") and r["thumbnail_url"] not in urls:
            urls.insert(0, r["thumbnail_url"])
        if not urls and dog in older:
            urls = list(older[dog]["photo_urls"]) + ([older[dog]["row"]["thumbnail_url"]] if older[dog]["row"].get("thumbnail_url") else [])
        local = []
        if manual_snap and (manual_snap / "photos.csv").exists():
            for pr in csv.DictReader((manual_snap / "photos.csv").open(newline="", encoding="utf-8-sig")):
                if pr.get("dog_id") == dog and pr.get("status") == "ok" and (manual_snap / pr["local_path"]).exists():
                    local.append(manual_snap / pr["local_path"])
        details = {"Age": r.get("age"), "Sex": r.get("gender"), "Weight": r.get("weight"), "Breed": r.get("breed")}
        p = {
            "uid": f"sfspca:{dog}", "source": "sfspca", "source_id": dog, "species": "dog",
            "name": name, "url": r.get("profile_url") or f"https://www.sfspca.org/sfspca-adoption/{dog}/",
            "sex": r.get("gender") or None,
            "age_text": re.sub(r"\s+old$", "", r.get("age") or "") or None,
            "age_months": parse_age_months(r.get("age")),
            "weight_text": r.get("weight") or None,
            "weight_lbs": parse_weight_lbs(r.get("weight")),
            "breed": (lambda b: b.title() if b.islower() else b)(r.get("breed") or "") or None, "location": None,
            "story": story,
            "details": {k: v for k, v in details.items() if v},
            "photo_urls": urls,
            "_local_photos": (local or None) if (not use_live or not urls) else [],  # [] = use the live URLs
            "_fallback_photos": local,  # used if the live photo URLs can't be downloaded
            "capture": {"method": "sfspca.org public adoption API" if use_live else "SF SPCA dataset snapshot",
                        "file": "data/sfspca_live/dogs.json" if use_live else f"data/manual/{snap.name}/dogs.json",
                        "date": r.get("retrieved_date")},
        }
        p["size"] = size_from_weight(p["weight_lbs"])
        for col, key in (("cats", "cat_friendly"), ("dogs", "dog_friendly"), ("kids", "kid_friendly")):
            if b.get(col) in ("Yes", "No"):
                p[key] = b[col]
        if (b.get("kid_min_age") or "").isdigit():
            p["kid_min_age"] = int(b["kid_min_age"])
        if b:
            p["capture"]["bio_file"] = f"data/manual/{bio_files[-1].name}"
        rows.append(p)
    log(f"sfspca: {len(rows)} dogs from {'live fetch' if use_live else snap.name}"
        f" ({sum(1 for x in rows if x['capture'].get('bio_file'))} with hand-written bios)")
    return snap.name, rows


FEE_RE = re.compile(r"adoption fee|fee (?:has been|is) |sponsor|% off|percent off|orientation|quiz|discount|"
                    r"adoptions? (?:center|process)|appointment|apply|application|visit us|come meet|meet me (?:online|in person)", re.I)


def dog_only_story(paragraphs):
    """Shelter text with sentences about fees, sponsorships, classes and the adoption process removed."""
    out = []
    for para in paragraphs:
        para = " ".join((para or "").split())
        if not para:
            continue
        keep = [x for x in re.split(r"(?<=[.!?])\s+", para) if x and not FEE_RE.search(x)]
        if keep:
            out.append(" ".join(keep))
    return out


def load_manual(out):
    pets = []
    files = sorted((out / "data" / "manual").glob("*.json"))
    rosters = sorted((out / "data" / "manual").glob("sfspca_roster_*.csv"))
    batches = [(f.name, (lambda d: d["pets"] if isinstance(d, dict) else d)(json.loads(f.read_text()))) for f in files]
    snap = sfspca_snapshot(out)
    if snap:  # complete dataset replaces the roster and profile exports
        batches.append(snap)
    elif rosters:  # newest export wins
        rows = list(sfspca_rows(rosters[-1]))
        prof = sfspca_profiles(out)
        seen = {p["source_id"] for p in rows}
        for p in rows:
            if p["source_id"] in prof:
                enrich_sfspca(p, prof[p["source_id"]])
        for dog, info in prof.items():  # dogs only in the profile export
            if dog not in seen:
                rows.append(enrich_sfspca({"uid": f"sfspca:{dog}", "source": "sfspca", "source_id": dog, "location": None,
                                           "details": {}, "photo_urls": [], "capture": {"method": "manual export from sfspca.org"}}, info))
        if prof:
            log(f"manual: enriched SF SPCA records from {len(prof)} profiles")
        batches.append((rosters[-1].name, rows))
    for fname, items in batches:
        log(f"manual: {len(items)} pets from {fname}")
        for p in items:
            p.setdefault("species", "dog")
            p.setdefault("tags", [])
            p.setdefault("details", {})
            p.setdefault("story", [])
            p.setdefault("photo_urls", [])
            if p.get("age_months") is None:
                p["age_months"] = parse_age_months(p.get("age_text") or p["details"].get("Age"))
            if p.get("weight_lbs") is None:
                p["weight_lbs"] = parse_weight_lbs(p.get("weight_text") or p["details"].get("Weight"))
            if not p.get("size"):
                p["size"] = size_from_weight(p.get("weight_lbs"))
            pets.append(p)
    return pets


# ---------- photos, history, output ----------

def manual_photo_files(out, pet):
    d = out / "data" / "manual" / "photos"
    if not d.exists() or pet["source"] == "muttville":
        return []
    sid = str(pet["source_id"])
    return sorted(f for f in d.iterdir()
                  if f.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp") and re.match(rf"^{re.escape(sid)}(?:\D|$)", f.stem))


def download_photos(out, pet, keep):
    files = []
    local = pet.pop("_local_photos", None)
    if local is None:
        local = manual_photo_files(out, pet)
    sources = local or pet.get("photo_urls", [])
    for n, src in enumerate(sources[:MAX_PHOTOS], start=1):
        url = src if isinstance(src, str) else None
        stem = re.sub(r"[^a-z0-9-]+", "-", pet["uid"].lower())
        name = f"photos/{stem}-{n}.jpg"
        path = out / name
        if not url or not path.exists():  # local files are re-rendered so a newer export replaces old photos
            data = src.read_bytes() if not url else get(url, binary=True)
            if not data and url and url.endswith("-lg.jpg"):
                data = get(url[:-7] + "-med.jpg", binary=True)
            if not data:
                continue
            try:
                img = Image.open(io.BytesIO(data)).convert("RGB")
            except Exception as e:  # not an image (e.g. a bot-check page)
                log(f"  not an image: {url} ({e})")
                continue
            if img.width > PHOTO_WIDTH:
                img = img.resize((PHOTO_WIDTH, round(img.height * PHOTO_WIDTH / img.width)), Image.LANCZOS)
            buf = io.BytesIO()
            img.save(buf, "JPEG", quality=80, optimize=True, progressive=True)
            path.write_bytes(buf.getvalue())
        files.append(name)
        keep.add(path.name)
    fallback = pet.pop("_fallback_photos", None)
    if not files and fallback is not None:
        fallback = fallback or manual_photo_files(out, pet)
    if not files and fallback:
        pet["_local_photos"] = fallback
        return download_photos(out, pet, keep)
    pet["photos"] = files


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=".")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--no-sfspca", action="store_true", help="skip the live SF SPCA fetch (use the saved data)")
    args = ap.parse_args()
    out = pathlib.Path(args.out)
    for d in ("data/manual", "photos", "debug"):
        (out / d).mkdir(parents=True, exist_ok=True)

    prev_path = out / "data" / "pets.json"
    prev = json.loads(prev_path.read_text()) if prev_path.exists() else {"pets": []}
    prev_by_uid = {p["uid"]: p for p in prev.get("pets", [])}

    muttville = scrape_muttville(out, args.limit)
    if not args.limit and not args.no_sfspca:
        import sfspca_live  # same folder
        sfspca_live.fetch(out, log)
    if muttville is None:  # keep the last good Muttville data rather than dropping it
        muttville = [p for p in prev.get("pets", []) if p["source"] == "muttville"]
    pets = muttville + load_manual(out)

    keep = set()
    for p in pets:
        old = prev_by_uid.get(p["uid"], {})
        p["first_seen"] = old.get("first_seen") or p.get("first_seen") or NOW
        p["last_seen"] = NOW if p["source"] == "muttville" else p.get("last_seen") or NOW
        p["record_hash"] = hashlib.sha1(json.dumps(
            {k: p.get(k) for k in ("name", "details", "story", "photo_urls")}, sort_keys=True).encode()).hexdigest()[:12]
        download_photos(out, p, keep)

    if not args.limit:
        for f in (out / "photos").glob("*.jpg"):
            if f.name not in keep:
                f.unlink()

    # Pets that were listed last run and are gone now: likely adopted. Keep their record.
    now_uids = {p["uid"] for p in pets}
    departed_path = out / "data" / "departed.json"
    departed = json.loads(departed_path.read_text()) if departed_path.exists() else []
    for uid, p in prev_by_uid.items():
        if uid not in now_uids and not args.limit:
            rec = {k: v for k, v in p.items() if k not in ("photos", "page_text")}
            rec["departed_seen"] = NOW
            departed.append(rec)
            log(f"departed: {uid}")
    departed_path.write_text(json.dumps(departed, indent=1, ensure_ascii=False))

    (out / "debug" / "fetch-errors.txt").write_text("\n".join(FETCH_ERRORS) + "\n")

    used = sorted({p["source"] for p in pets})
    payload = {"updated": NOW, "shelters": {k: SHELTERS[k] for k in used}, "count": len(pets), "pets": pets}
    prev_path.write_text(json.dumps(payload, indent=1, ensure_ascii=False))
    log(f"wrote {len(pets)} pets: " + ", ".join(f"{s} {sum(p['source'] == s for p in pets)}" for s in used))


if __name__ == "__main__":
    main()
