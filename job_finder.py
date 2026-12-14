import json
import os
import re
import xml.etree.ElementTree as ET
import requests

BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"].strip()
CHAT_ID = os.environ["TELEGRAM_CHAT_ID"].strip()

# Optional keys (the script skips any source whose key isn't set)
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
RAPIDAPI_KEY = os.environ.get("RAPIDAPI_KEY", "").strip()       # For JSearch (Google for Jobs)
ADZUNA_APP_ID = os.environ.get("ADZUNA_APP_ID", "").strip()     # For Adzuna India
ADZUNA_APP_KEY = os.environ.get("ADZUNA_APP_KEY", "").strip()
JOOBLE_API_KEY = os.environ.get("JOOBLE_API_KEY", "").strip()   # For Jooble India

SEEN_FILE = "seen_jobs.json"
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

# --- FILTERING RULES ---

INCLUDE_KEYWORDS = [
    "react", "frontend", "front-end", "front end",
    "ui developer", "ui engineer", "full stack", "fullstack",
]

EXCLUDE_KEYWORDS = [
    "senior", "sr.", "sr ", "staff", "principal", "lead",
    "manager", "director", "architect", "distinguished",
    "intern", "iii", "l5", "java ", ".net", "php", "wordpress",
]

LOCATION_KEYWORDS = [
    "india", "hyderabad", "bengaluru", "bangalore", "pune",
    "remote", "anywhere", "apac", "worldwide", "global",
]

MY_PROFILE = (
    "Associate Software Engineer (~2 years experience). "
    "Core skills: React.js, TypeScript, JavaScript (ES6+), HTML5, CSS3/SCSS, Tailwind CSS, Redux, REST APIs, AG Grid, React Flow, MySQL, OOP. "
    "Built DocChat (RAG document Q&A app with React + Spring Boot). Immediate joiner, targeting 6+ LPA."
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


def is_match(title: str, location: str) -> bool:
    t = title.lower()
    loc = location.lower()
    has_role = any(k in t for k in INCLUDE_KEYWORDS)
    is_too_senior = any(k in t for k in EXCLUDE_KEYWORDS)
    has_location = any(k in loc for k in LOCATION_KEYWORDS)
    return has_role and not is_too_senior and has_location


def clean_html(raw: str) -> str:
    return re.sub(r"<[^>]+>", " ", raw or "")[:2000]


def score_job_with_gemini(job: dict) -> str:
    if not GEMINI_API_KEY:
        return ""
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={GEMINI_API_KEY}"
    prompt = (
        f"Candidate: {MY_PROFILE}\n\n"
        f"Job Title: {job['title']} at {job['company']} ({job['location']})\n"
        f"Description snippet: {job.get('snippet', 'N/A')}\n\n"
        "Give a fit score out of 10 and ONE short sentence (max 15 words) explaining why. "
        "Format exactly as: Fit: X/10 — <reason>"
    )
    try:
        resp = requests.post(
            url,
            json={"contents": [{"parts": [{"text": prompt}]}]},
            timeout=15,
        )
        if resp.status_code == 200:
            data = resp.json()
            return data["candidates"][0]["content"]["parts"][0]["text"].strip()
    except Exception:
        pass
    return ""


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
                title = job.get("title", "")
                location = job.get("location", {}).get("name", "")
                link = job.get("absolute_url", "")
                if link and is_match(title, location):
                    found.append({
                        "id": normalize_id(link),
                        "company": board.replace("-", " ").title(),
                        "title": title,
                        "location": location,
                        "url": link,
                        "snippet": clean_html(job.get("content", "")),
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
                title = job.get("text", "")
                location = job.get("categories", {}).get("location", "")
                link = job.get("hostedUrl", "")
                if link and is_match(title, location):
                    found.append({
                        "id": normalize_id(link),
                        "company": board.replace("-", " ").title(),
                        "title": title,
                        "location": location,
                        "url": link,
                        "snippet": clean_html(job.get("descriptionPlain", "")),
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
                title = job.get("title", "")
                location = job.get("location", "")
                if job.get("isRemote"):
                    location = f"{location} (Remote)".strip()
                link = job.get("jobUrl", "")
                if link and is_match(title, location):
                    found.append({
                        "id": normalize_id(link),
                        "company": board.replace("-", " ").title(),
                        "title": title,
                        "location": location,
                        "url": link,
                        "snippet": clean_html(job.get("descriptionPlain", "")),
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
                if link and is_match(title, location):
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
            title = job.get("jobTitle", "")
            location = job.get("jobGeo", "Anywhere")
            link = job.get("url", "")
            if link and is_match(title, location):
                found.append({
                    "id": normalize_id(link),
                    "company": job.get("companyName", "Unknown"),
                    "title": title,
                    "location": f"{location} (Jobicy)",
                    "url": link,
                    "snippet": clean_html(job.get("jobExcerpt", "")),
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
            title = job.get("title", "")
            location = job.get("candidate_required_location", "Remote")
            link = job.get("url", "")
            if link and is_match(title, location):
                found.append({
                    "id": normalize_id(link),
                    "company": job.get("company_name", "Unknown"),
                    "title": title,
                    "location": f"{location} (Remotive)",
                    "url": link,
                    "snippet": clean_html(job.get("description", "")),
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
            title = job.get("position", "")
            location = job.get("location") or "Remote"
            link = job.get("apply_url") or job.get("url", "")
            if link and is_match(title, location):
                found.append({
                    "id": normalize_id(link),
                    "company": job.get("company", "Unknown"),
                    "title": title,
                    "location": f"{location} (RemoteOK)",
                    "url": link,
                    "snippet": clean_html(job.get("description", "")),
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
                raw_title = item.findtext("title", "")
                link = item.findtext("link", "")
                region = item.findtext("region", "") or "Remote"
                desc = item.findtext("description", "")
                if ":" in raw_title:
                    company, title = [p.strip() for p in raw_title.split(":", 1)]
                else:
                    company, title = "Unknown", raw_title.strip()
                if link and is_match(title, region):
                    found.append({
                        "id": normalize_id(link),
                        "company": company,
                        "title": title,
                        "location": f"{region} (WWR)",
                        "url": link,
                        "snippet": clean_html(desc),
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
                title = job.get("name", "")
                locs = [l.get("name", "") for l in job.get("locations", [])]
                location = ", ".join(locs) if locs else ""
                link = job.get("refs", {}).get("landing_page", "")
                company = job.get("company", {}).get("name", "Unknown")
                if link and is_match(title, location):
                    found.append({
                        "id": normalize_id(link),
                        "company": company,
                        "title": title,
                        "location": f"{location} (The Muse)",
                        "url": link,
                        "snippet": clean_html(job.get("contents", "")),
                    })
        except requests.RequestException:
            continue
    return found


# --- 10 TO 12: OPTIONAL AGGREGATORS (ACTIVATE WHEN KEYS ARE SET) ---

def fetch_jsearch_jobs() -> list[dict]:
    """Pulls Google for Jobs listings (indexes LinkedIn, Naukri, Glassdoor, Indeed)."""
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
                title = job.get("job_title", "")
                city = job.get("job_city", "")
                country = job.get("job_country", "")
                location = ", ".join(p for p in [city, country] if p) or "India"
                if job.get("job_is_remote"):
                    location = f"{location} (Remote)"
                link = job.get("job_apply_link", "")
                company = job.get("employer_name", "Unknown")
                if link and is_match(title, location):
                    found.append({
                        "id": normalize_id(job.get("job_id") or link),
                        "company": company,
                        "title": title,
                        "location": f"{location} (Google Jobs)",
                        "url": link,
                        "snippet": clean_html(job.get("job_description", "")),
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
            "max_days_old": 3,
            "sort_by": "date",
        }
        try:
            resp = requests.get(url, params=params, timeout=15)
            if resp.status_code != 200:
                continue
            for job in resp.json().get("results", []):
                title = job.get("title", "")
                location = job.get("location", {}).get("display_name", city)
                link = job.get("redirect_url", "")
                company = job.get("company", {}).get("display_name", "Unknown")
                if link and is_match(title, location):
                    found.append({
                        "id": str(job.get("id", normalize_id(link))),
                        "company": company,
                        "title": title,
                        "location": f"{location} (Adzuna)",
                        "url": link,
                        "snippet": clean_html(job.get("description", "")),
                    })
        except requests.RequestException:
            continue
    return found


def fetch_jooble_jobs() -> list[dict]:
    if not JOOBLE_API_KEY:
        return []
    found = []
    url = f"https://in.jooble.org/api/{JOOBLE_API_KEY}"
    for city in ["Hyderabad", "Bangalore", "Pune", "Remote"]:
        try:
            resp = requests.post(
                url,
                json={"keywords": "react frontend developer", "location": city},
                timeout=15,
            )
            if resp.status_code != 200:
                continue
            for job in resp.json().get("jobs", []):
                title = job.get("title", "")
                location = job.get("location") or city
                link = job.get("link", "")
                company = job.get("company") or "Unknown"
                if link and is_match(title, location):
                    found.append({
                        "id": str(job.get("id", normalize_id(link))),
                        "company": company,
                        "title": title,
                        "location": f"{location} (Jooble)",
                        "url": link,
                        "snippet": clean_html(job.get("snippet", "")),
                    })
        except requests.RequestException:
            continue
    return found


# --- TELEGRAM DELIVERY (AUTO-SPLITS LONG MESSAGES) ---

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

    new_jobs = []
    batch_ids = set()
    for job in all_jobs:
        if job["id"] not in seen and job["id"] not in batch_ids:
            new_jobs.append(job)
            batch_ids.add(job["id"])

    if not new_jobs:
        send_telegram("Daily check complete — 0 new matching React/Frontend jobs today.")
        print("No new matching jobs found today.")
        return

    # Cap at 24 jobs per run so you don't get flooded; remaining ones roll into the next run
    to_send = new_jobs[:24]
    header = f"New React/Frontend Jobs Found ({len(to_send)} of {len(new_jobs)}):\n"
    current_chunk = [header]
    current_len = len(header)

    for job in to_send:
        score_line = score_job_with_gemini(job)
        entry = f"• {job['title']} — {job['company']} ({job['location']})"
        if score_line:
            entry += f"\n  {score_line}"
        entry += f"\n  {job['url']}"

        if current_len + len(entry) + 2 > 3600:
            send_telegram("\n\n".join(current_chunk))
            current_chunk = [entry]
            current_len = len(entry)
        else:
            current_chunk.append(entry)
            current_len += len(entry) + 2

        seen.add(job["id"])

    if current_chunk:
        send_telegram("\n\n".join(current_chunk))

    save_seen(seen)
    print(f"Sent {len(to_send)} new jobs to Telegram.")


if __name__ == "__main__":
    main()
