from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import json
import os
import re
import xml.etree.ElementTree as ET
import requests

BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"].strip()
CHAT_ID = os.environ["TELEGRAM_CHAT_ID"].strip()

# Optional keys (any source without a key is skipped automatically)
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
RAPIDAPI_KEY = os.environ.get("RAPIDAPI_KEY", "").strip()
ADZUNA_APP_ID = os.environ.get("ADZUNA_APP_ID", "").strip()
ADZUNA_APP_KEY = os.environ.get("ADZUNA_APP_KEY", "").strip()
JOOBLE_API_KEY = os.environ.get("JOOBLE_API_KEY", "").strip()

SEEN_FILE = "seen_jobs.json"
MAX_JOB_AGE_DAYS = 7      # Only keep jobs posted/updated within the last 7 days
MIN_FIT_SCORE = 7         # Minimum Gemini fit score (out of 10) to send to Telegram
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; ReactJobAlertBot/1.0)"}

# --- DIRECT COMPANY BOARDS (NO KEY NEEDED) ---

GREENHOUSE_BOARDS = [
    "capco", "schrdinger", "workatbackbase", "quince-careers",
    "emergentlabsinc", "meltplan", "legion", "openfx", "razorpay",
    "postman", "browserstack", "chargebee", "freshworks", "phonepe",
    "rubrik", "databricks", "harness", "twilio", "stripe", "agoda",
    "zscaler", "clevertap", "druva", "icertis", "pubmatic", "innovaccer",
]

LEVER_BOARDS = [
    "cred", "meesho", "groww", "urbancompany", "zepto",
    "slice", "jupiter", "khatabook", "fampay", "newtonschool",
]

ASHBY_BOARDS = [
    "linear", "vercel", "supabase", "retool", "ramp", "deel", "notion",
]

SMARTRECRUITERS_BOARDS = [
    "Visa", "BoschGroup", "ServiceNow", "PublicisSapient",
    "Nielsen", "Sutherland", "Equifax", "Ubisoft", "Eurofins",
]

# --- STRICT PROFILE FILTERING RULES (~2 YOE REACT IN INDIA / INDIA-REMOTE) ---

INCLUDE_TITLE_KEYWORDS = [
    "react", "reactjs", "react.js", "frontend", "front-end", "front end",
    "ui developer", "ui engineer", "web developer",
    "javascript developer", "typescript developer",
]

EXCLUDE_TITLE_KEYWORDS = [
    "senior", "sr.", "sr ", "staff", "principal", "lead",
    "manager", "director", "architect", "distinguished", "head", "vp",
    "intern", "internship", "trainee",
    "react native", "ios", "android", "flutter", "angular", "vue",
    "wordpress", "shopify", "salesforce", "sap",
    "qa", "sdet", "test", "devops", "data", "machine learning", "ai/ml",
    "backend", "back-end", "back end",
]

SENIOR_LEVEL_REGEX = re.compile(r"\b(?:ii|iii|iv|sde-?2|sde-?3|l4|l5)\b", re.IGNORECASE)

# Reject roles explicitly asking for 4+ years of experience
HIGH_EXP_REGEX = re.compile(
    r"\b(?:[4-9]|1[0-5])\s*\+\s*(?:years?|yrs?)\b"
    r"|\b(?:minimum|min\.?|at least|with)\s+(?:[4-9]|1[0-5])\s*(?:years?|yrs?)\b"
    r"|\b(?:[4-9]|1[0-5])\s*(?:-|to|–)\s*(?:[5-9]|1[0-5])\s*(?:years?|yrs?)\b",
    re.IGNORECASE,
)

INDIA_LOCATIONS = [
    "india", "hyderabad", "bengaluru", "bangalore", "pune",
    "chennai", "mumbai", "delhi", "ncr", "gurgaon", "gurugram", "noida",
]

REMOTE_LOCATIONS = ["remote", "anywhere", "worldwide", "apac"]

NON_INDIA_REGION_REGEX = re.compile(
    r"\b(?:us|usa|u\.s\.|united states|uk|u\.k\.|united kingdom|canada|europe|eu|"
    r"emea|latam|americas|north america|australia|germany|france|spain|poland|"
    r"romania|brazil|mexico|philippines|est|pst|cst|mst)\b",
    re.IGNORECASE,
)

NON_INDIA_DESC_PHRASES = [
    "us only", "usa only", "united states only", "must be located in the us",
    "based in the us", "us work authorization", "u.s. citizen",
    "uk only", "eu only", "europe only", "north america only", "latam only",
]

MY_PROFILE = (
    "Associate Software Engineer with ~2 years of experience based in Hyderabad, India. "
    "Core skills: React.js, TypeScript, JavaScript (ES6+), HTML5, CSS3/SCSS, Tailwind CSS, Redux, REST APIs, AG Grid, React Flow, MySQL, OOP. "
    "Built DocChat (RAG document Q&A app with React + Spring Boot). Immediate joiner, targeting 6+ LPA in Hyderabad, Bengaluru, Pune, or India-eligible Remote."
)


def load_seen() -> set:
    if not os.path.exists(SEEN_FILE):
        return set()
    with open(SEEN_FILE, "r", encoding="utf-8") as f:
        return set(json.load(f))


def save_seen(seen: set) -> None:
    with open(SEEN_FILE, "w", encoding="utf-8") as f:
        json.dump(sorted(seen), f, indent=2)


def normalize_id(raw_id: str) -> str:
    if raw_id.startswith("http"):
        return raw_id.split("?")[0].rstrip("/")
    return raw_id.strip()


def clean_html(raw: str) -> str:
    return re.sub(r"<[^>]+>", " ", raw or "").strip()[:2500]


def is_recent(date_val, max_days: int = MAX_JOB_AGE_DAYS, allow_missing: bool = False) -> bool:
    if date_val is None or date_val == "":
        return allow_missing

    dt = None
    try:
        if isinstance(date_val, (int, float)):
            ts = float(date_val)
            if ts > 1e11:  # Convert epoch milliseconds to seconds
                ts /= 1000.0
            dt = datetime.fromtimestamp(ts, tz=timezone.utc)
        elif isinstance(date_val, str):
            s = date_val.strip()
            if s.isdigit():
                ts = float(s)
                if ts > 1e11:
                    ts /= 1000.0
                dt = datetime.fromtimestamp(ts, tz=timezone.utc)
            else:
                try:
                    dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
                except ValueError:
                    try:
                        dt = parsedate_to_datetime(s)
                    except Exception:
                        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
                            try:
                                dt = datetime.strptime(s[:len(fmt)], fmt)
                                break
                            except ValueError:
                                continue
    except Exception:
        return allow_missing

    if dt is None:
        return allow_missing

    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)

    age = datetime.now(timezone.utc) - dt
    return timedelta(days=-1) <= age <= timedelta(days=max_days)


def is_valid_location(location: str, snippet: str) -> bool:
    loc = (location or "").lower()
    desc_head = (snippet or "")[:700].lower()

    has_india = any(k in loc for k in INDIA_LOCATIONS)
    if has_india:
        return True

    has_remote = any(k in loc for k in REMOTE_LOCATIONS)
    if has_remote:
        if NON_INDIA_REGION_REGEX.search(loc):
            return False
        if any(phrase in desc_head for phrase in NON_INDIA_DESC_PHRASES):
            return False
        return True

    return False


def is_match(title: str, location: str, snippet: str = "") -> bool:
    t = (title or "").lower()
    full_text = f"{t} {(snippet or '').lower()}"

    if not any(k in t for k in INCLUDE_TITLE_KEYWORDS):
        return False
    if any(k in t for k in EXCLUDE_TITLE_KEYWORDS):
        return False
    if SENIOR_LEVEL_REGEX.search(t):
        return False
    if "react" not in full_text:
        return False
    if HIGH_EXP_REGEX.search(full_text):
        return False
    if not is_valid_location(location, snippet):
        return False

    return True


def evaluate_job_with_gemini(job: dict) -> tuple[int, str]:
    """Returns (fit_score_1_to_10, short_reason). If no API key is set, returns (10, '')."""
    if not GEMINI_API_KEY:
        return 10, ""
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={GEMINI_API_KEY}"
    prompt = (
        f"Candidate: {MY_PROFILE}\n\n"
        f"Job Title: {job['title']} at {job['company']} ({job['location']})\n"
        f"Description snippet: {job.get('snippet', 'N/A')}\n\n"
        "Rate how well this job matches the candidate from 1 to 10.\n"
        "Give a score of 1-4 if ANY of these apply: requires 4+ years experience, requires US/UK/EU location or work authorization, "
        "is primarily backend/Angular/Vue/mobile/WordPress, or is a senior/lead role.\n"
        "Give 7-10 only if it is a realistic ~1-3 YOE React/Frontend role open to candidates in India.\n"
        "Reply in this exact single-line format:\n"
        "SCORE: <number> | REASON: <max 15 words>"
    )
    try:
        resp = requests.post(
            url,
            json={"contents": [{"parts": [{"text": prompt}]}]},
            timeout=15,
        )
        if resp.status_code == 200:
            text = resp.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
            m = re.search(r"SCORE:\s*(\d+)\s*\|\s*REASON:\s*(.+)", text, re.IGNORECASE)
            if m:
                return int(m.group(1)), m.group(2).strip()
    except Exception:
        pass
    return 8, ""


# --- 1 TO 9: PLUG & PLAY SOURCES (NO API KEY NEEDED) ---

def fetch_greenhouse_jobs() -> list[dict]:
    found = []
    for board in GREENHOUSE_BOARDS:
        url = f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true"
        try:
            resp = requests.get(url, headers=HEADERS, timeout=15)
            if resp.status_code != 200:
                continue
            for job in resp.json().get("jobs", []):
                if not is_recent(job.get("updated_at")):
                    continue
                title = job.get("title", "")
                location = job.get("location", {}).get("name", "")
                link = job.get("absolute_url", "")
                snippet = clean_html(job.get("content", ""))
                if link and is_match(title, location, snippet):
                    found.append({
                        "id": normalize_id(link),
                        "company": board.replace("-", " ").title(),
                        "title": title,
                        "location": location,
                        "url": link,
                        "snippet": snippet,
                    })
        except requests.RequestException:
            continue
    return found


def fetch_lever_jobs() -> list[dict]:
    found = []
    for board in LEVER_BOARDS:
        url = f"https://api.lever.co/v0/postings/{board}?mode=json"
        try:
            resp = requests.get(url, headers=HEADERS, timeout=15)
            if resp.status_code != 200:
                continue
            for job in resp.json():
                if not is_recent(job.get("createdAt")):
                    continue
                title = job.get("text", "")
                location = job.get("categories", {}).get("location", "")
                link = job.get("hostedUrl", "")
                snippet = clean_html(job.get("descriptionPlain", ""))
                if link and is_match(title, location, snippet):
                    found.append({
                        "id": normalize_id(link),
                        "company": board.replace("-", " ").title(),
                        "title": title,
                        "location": location,
                        "url": link,
                        "snippet": snippet,
                    })
        except requests.RequestException:
            continue
    return found


def fetch_ashby_jobs() -> list[dict]:
    found = []
    for board in ASHBY_BOARDS:
        url = f"https://api.ashbyhq.com/posting-api/job-board/{board}"
        try:
            resp = requests.get(url, headers=HEADERS, timeout=15)
            if resp.status_code != 200:
                continue
            for job in resp.json().get("jobs", []):
                if not is_recent(job.get("publishedAt")):
                    continue
                title = job.get("title", "")
                location = job.get("location", "")
                if job.get("isRemote"):
                    location = f"{location} (Remote)".strip()
                link = job.get("jobUrl", "")
                snippet = clean_html(job.get("descriptionPlain", ""))
                if link and is_match(title, location, snippet):
                    found.append({
                        "id": normalize_id(link),
                        "company": board.replace("-", " ").title(),
                        "title": title,
                        "location": location,
                        "url": link,
                        "snippet": snippet,
                    })
        except requests.RequestException:
            continue
    return found


def fetch_smartrecruiters_jobs() -> list[dict]:
    found = []
    for company in SMARTRECRUITERS_BOARDS:
        url = f"https://api.smartrecruiters.com/v1/companies/{company}/postings?limit=100"
        try:
            resp = requests.get(url, headers=HEADERS, timeout=15)
            if resp.status_code != 200:
                continue
            for job in resp.json().get("content", []):
                if not is_recent(job.get("releasedDate")):
                    continue
                title = job.get("name", "")
                loc_obj = job.get("location", {})
                city = loc_obj.get("city", "")
                country = loc_obj.get("country", "")
                if country.lower() == "in":
                    country = "India"
                location = ", ".join(p for p in [city, country] if p)
                if loc_obj.get("remote"):
                    location = f"{location} (Remote)".strip()
                job_id = job.get("id", "")
                link = f"https://jobs.smartrecruiters.com/{company}/{job_id}" if job_id else ""
                if link and is_match(title, location, title):
                    found.append({
                        "id": normalize_id(link),
                        "company": company,
                        "title": title,
                        "location": location,
                        "url": link,
                        "snippet": title,
                    })
        except requests.RequestException:
            continue
    return found


def fetch_jobicy_jobs() -> list[dict]:
    found = []
    url = "https://jobicy.com/api/jobs"
    params = {"count": 50, "industry": "engineering", "tag": "react"}
    try:
        resp = requests.get(url, params=params, headers=HEADERS, timeout=15)
        if resp.status_code != 200:
            return found
        for job in resp.json().get("jobs", []):
            if not is_recent(job.get("pubDate")):
                continue
            title = job.get("jobTitle", "")
            location = job.get("jobGeo", "Anywhere")
            link = job.get("url", "")
            snippet = clean_html(job.get("jobExcerpt", ""))
            if link and is_match(title, location, snippet):
                found.append({
                    "id": normalize_id(link),
                    "company": job.get("companyName", "Unknown"),
                    "title": title,
                    "location": f"{location} (Jobicy)",
                    "url": link,
                    "snippet": snippet,
                })
    except requests.RequestException:
        pass
    return found


def fetch_remotive_jobs() -> list[dict]:
    found = []
    url = "https://remotive.com/api/remote-jobs?category=software-dev&search=react"
    try:
        resp = requests.get(url, headers=HEADERS, timeout=15)
        if resp.status_code != 200:
            return found
        for job in resp.json().get("jobs", []):
            if not is_recent(job.get("publication_date")):
                continue
            title = job.get("title", "")
            location = job.get("candidate_required_location", "Remote")
            link = job.get("url", "")
            snippet = clean_html(job.get("description", ""))
            if link and is_match(title, location, snippet):
                found.append({
                    "id": normalize_id(link),
                    "company": job.get("company_name", "Unknown"),
                    "title": title,
                    "location": f"{location} (Remotive)",
                    "url": link,
                    "snippet": snippet,
                })
    except requests.RequestException:
        pass
    return found


def fetch_remoteok_jobs() -> list[dict]:
    found = []
    url = "https://remoteok.com/api?tag=react"
    try:
        resp = requests.get(url, headers=HEADERS, timeout=15)
        if resp.status_code != 200:
            return found
        for job in resp.json():
            if not isinstance(job, dict) or "position" not in job:
                continue
            if not is_recent(job.get("date") or job.get("epoch")):
                continue
            title = job.get("position", "")
            location = job.get("location") or "Remote"
            link = job.get("apply_url") or job.get("url", "")
            snippet = clean_html(job.get("description", ""))
            if link and is_match(title, location, snippet):
                found.append({
                    "id": normalize_id(link),
                    "company": job.get("company", "Unknown"),
                    "title": title,
                    "location": f"{location} (RemoteOK)",
                    "url": link,
                    "snippet": snippet,
                })
    except requests.RequestException:
        pass
    return found


def fetch_wwr_jobs() -> list[dict]:
    found = []
    feeds = [
        "https://weworkremotely.com/categories/remote-front-end-programming-jobs.rss",
        "https://weworkremotely.com/categories/remote-full-stack-programming-jobs.rss",
    ]
    for feed_url in feeds:
        try:
            resp = requests.get(feed_url, headers=HEADERS, timeout=15)
            if resp.status_code != 200:
                continue
            root = ET.fromstring(resp.text)
            for item in root.findall("./channel/item"):
                if not is_recent(item.findtext("pubDate", "")):
                    continue
                raw_title = item.findtext("title", "")
                link = item.findtext("link", "")
                region = item.findtext("region", "") or "Remote"
                snippet = clean_html(item.findtext("description", ""))
                if ":" in raw_title:
                    company, title = [p.strip() for p in raw_title.split(":", 1)]
                else:
                    company, title = "Unknown", raw_title.strip()
                if link and is_match(title, region, snippet):
                    found.append({
                        "id": normalize_id(link),
                        "company": company,
                        "title": title,
                        "location": f"{region} (WWR)",
                        "url": link,
                        "snippet": snippet,
                    })
        except Exception:
            continue
    return found


def fetch_themuse_jobs() -> list[dict]:
    found = []
    url = "https://www.themuse.com/api/public/jobs"
    for page in [1, 2]:
        params = [
            ("category", "Software Engineering"),
            ("level", "Entry Level"),
            ("level", "Mid Level"),
            ("page", page),
        ]
        try:
            resp = requests.get(url, params=params, headers=HEADERS, timeout=15)
            if resp.status_code != 200:
                continue
            for job in resp.json().get("results", []):
                if not is_recent(job.get("publication_date")):
                    continue
                title = job.get("name", "")
                locs = [l.get("name", "") for l in job.get("locations", [])]
                location = ", ".join(locs) if locs else ""
                link = job.get("refs", {}).get("landing_page", "")
                company = job.get("company", {}).get("name", "Unknown")
                snippet = clean_html(job.get("contents", ""))
                if link and is_match(title, location, snippet):
                    found.append({
                        "id": normalize_id(link),
                        "company": company,
                        "title": title,
                        "location": f"{location} (The Muse)",
                        "url": link,
                        "snippet": snippet,
                    })
        except requests.RequestException:
            continue
    return found


# --- 10 TO 12: OPTIONAL AGGREGATORS ---

def fetch_jsearch_jobs() -> list[dict]:
    if not RAPIDAPI_KEY:
        return []
    found = []
    url = "https://jsearch.p.rapidapi.com/search"
    headers = {
        "X-RapidAPI-Key": RAPIDAPI_KEY,
        "X-RapidAPI-Host": "jsearch.p.rapidapi.com",
    }
    queries = [
        "React developer in Hyderabad",
        "React developer in Bangalore",
        "React developer in Pune",
        "Frontend React developer remote India",
    ]
    for q in queries:
        params = {"query": q, "page": "1", "num_pages": "1", "date_posted": "3days"}
        try:
            resp = requests.get(url, headers=headers, params=params, timeout=15)
            if resp.status_code != 200:
                continue
            for job in resp.json().get("data", []):
                if not is_recent(job.get("job_posted_at_timestamp"), allow_missing=True):
                    continue
                title = job.get("job_title", "")
                city = job.get("job_city", "")
                country = job.get("job_country", "")
                location = ", ".join(p for p in [city, country] if p) or "India"
                if job.get("job_is_remote"):
                    location = f"{location} (Remote)"
                link = job.get("job_apply_link", "")
                company = job.get("employer_name", "Unknown")
                snippet = clean_html(job.get("job_description", ""))
                if link and is_match(title, location, snippet):
                    found.append({
                        "id": normalize_id(job.get("job_id") or link),
                        "company": company,
                        "title": title,
                        "location": f"{location} (Google Jobs)",
                        "url": link,
                        "snippet": snippet,
                    })
        except requests.RequestException:
            continue
    return found


def fetch_adzuna_jobs() -> list[dict]:
    if not (ADZUNA_APP_ID and ADZUNA_APP_KEY):
        return []
    found = []
    for city in ["Hyderabad", "Bangalore", "Pune"]:
        url = "https://api.adzuna.com/v1/api/jobs/in/search/1"
        params = {
            "app_id": ADZUNA_APP_ID,
            "app_key": ADZUNA_APP_KEY,
            "results_per_page": 20,
            "what": "react developer",
            "where": city,
            "max_days_old": 5,
            "sort_by": "date",
        }
        try:
            resp = requests.get(url, params=params, timeout=15)
            if resp.status_code != 200:
                continue
            for job in resp.json().get("results", []):
                if not is_recent(job.get("created"), allow_missing=True):
                    continue
                title = job.get("title", "")
                location = job.get("location", {}).get("display_name", city)
                link = job.get("redirect_url", "")
                company = job.get("company", {}).get("display_name", "Unknown")
                snippet = clean_html(job.get("description", ""))
                if link and is_match(title, location, snippet):
                    found.append({
                        "id": str(job.get("id", normalize_id(link))),
                        "company": company,
                        "title": title,
                        "location": f"{location} (Adzuna)",
                        "url": link,
                        "snippet": snippet,
                    })
        except requests.RequestException:
            continue
    return found


def fetch_jooble_jobs() -> list[dict]:
    if not JOOBLE_API_KEY:
        return []
    found = []
    url = f"https://in.jooble.org/api/{JOOBLE_API_KEY}"
    cutoff_date = (datetime.now(timezone.utc) - timedelta(days=MAX_JOB_AGE_DAYS)).strftime("%Y-%m-%d")
    for city in ["Hyderabad", "Bangalore", "Pune", "Remote"]:
        try:
            resp = requests.post(
                url,
                json={
                    "keywords": "react frontend developer",
                    "location": city,
                    "datecreatedfrom": cutoff_date,
                },
                timeout=15,
            )
            if resp.status_code != 200:
                continue
            for job in resp.json().get("jobs", []):
                if not is_recent(job.get("updated"), allow_missing=True):
                    continue
                title = job.get("title", "")
                location = job.get("location") or city
                link = job.get("link", "")
                company = job.get("company") or "Unknown"
                snippet = clean_html(job.get("snippet", ""))
                if link and is_match(title, location, snippet):
                    found.append({
                        "id": str(job.get("id", normalize_id(link))),
                        "company": company,
                        "title": title,
                        "location": f"{location} (Jooble)",
                        "url": link,
                        "snippet": snippet,
                    })
        except requests.RequestException:
            continue
    return found


# --- TELEGRAM DELIVERY ---

def send_telegram(message: str) -> None:
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    resp = requests.post(
        url,
        json={
            "chat_id": CHAT_ID,
            "text": message,
            "disable_web_page_preview": True,
        },
        timeout=15,
    )
    print("Telegram response:", resp.status_code, resp.text)
    resp.raise_for_status()


def main() -> None:
    seen = load_seen()
    all_jobs = (
        fetch_jsearch_jobs()
        + fetch_adzuna_jobs()
        + fetch_jooble_jobs()
        + fetch_greenhouse_jobs()
        + fetch_lever_jobs()
        + fetch_ashby_jobs()
        + fetch_smartrecruiters_jobs()
        + fetch_jobicy_jobs()
        + fetch_remotive_jobs()
        + fetch_remoteok_jobs()
        + fetch_wwr_jobs()
        + fetch_themuse_jobs()
    )

    candidates = []
    batch_ids = set()
    for job in all_jobs:
        if job["id"] not in seen and job["id"] not in batch_ids:
            candidates.append(job)
            batch_ids.add(job["id"])

    matched_jobs = []
    for job in candidates[:35]:
        score, reason = evaluate_job_with_gemini(job)
        seen.add(job["id"])  # Cache both accepted and rejected jobs so we don't re-check them
        if score >= MIN_FIT_SCORE:
            job["fit_line"] = f"Fit: {score}/10 — {reason}" if reason else ""
            matched_jobs.append(job)

    if not matched_jobs:
        save_seen(seen)
        send_telegram("Daily check complete — 0 fresh matching React/Frontend jobs today.")
        print("No fresh matching jobs found today.")
        return

    to_send = matched_jobs[:20]
    header = f"Fresh React/Frontend Jobs ({len(to_send)}):\n"
    current_chunk = [header]
    current_len = len(header)

    for job in to_send:
        entry = f"• {job['title']} — {job['company']} ({job['location']})"
        if job.get("fit_line"):
            entry += f"\n  {job['fit_line']}"
        entry += f"\n  {job['url']}"

        if current_len + len(entry) + 2 > 3600:
            send_telegram("\n\n".join(current_chunk))
            current_chunk = [entry]
            current_len = len(entry)
        else:
            current_chunk.append(entry)
            current_len += len(entry) + 2

    if current_chunk:
        send_telegram("\n\n".join(current_chunk))

    save_seen(seen)
    print(f"Sent {len(to_send)} fresh matching jobs to Telegram.")


if __name__ == "__main__":
    main()
