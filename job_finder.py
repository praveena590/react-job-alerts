import json
import os
import re
import requests

BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"].strip()
CHAT_ID = os.environ["TELEGRAM_CHAT_ID"].strip()
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
SEEN_FILE = "seen_jobs.json"

# Active Greenhouse boards hiring in Hyderabad, Bengaluru, Pune & Remote India
GREENHOUSE_BOARDS = [
    "capco",
    "schrdinger",       # Schrödinger (Hyderabad)
    "workatbackbase",   # Backbase (Hyderabad)
    "quince-careers",   # Quince (Bengaluru)
    "emergentlabsinc",  # Emergent Labs (Bengaluru)
    "meltplan",         # MeltPlan (Bengaluru)
    "legion",           # Legion (Bengaluru / Pune)
    "openfx",           # OpenFX (Bengaluru)
    "razorpay",
    "postman",
    "browserstack",
    "chargebee",
    "freshworks",
]

INCLUDE_KEYWORDS = [
    "react",
    "frontend",
    "front-end",
    "front end",
    "ui developer",
    "ui engineer",
    "full stack",
    "fullstack",
]
EXCLUDE_KEYWORDS = [
    "senior",
    "sr.",
    "staff",
    "principal",
    "lead",
    "manager",
    "director",
    "architect",
    "distinguished",
    "intern",
    "iii",
    "l5",
]
LOCATION_KEYWORDS = [
    "india",
    "hyderabad",
    "bengaluru",
    "bangalore",
    "pune",
    "remote",
    "anywhere",
]

MY_PROFILE = (
    "Associate Software Engineer (~1.7-2 years experience). "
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


def fetch_greenhouse_jobs() -> list[dict]:
    found = []
    for board in GREENHOUSE_BOARDS:
        url = f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true"
        try:
            resp = requests.get(url, timeout=15)
            if resp.status_code != 200:
                continue
            for job in resp.json().get("jobs", []):
                title = job.get("title", "")
                location = job.get("location", {}).get("name", "")
                link = job.get("absolute_url", "")
                if link and is_match(title, location):
                    found.append({
                        "id": link,
                        "company": board.replace("-", " ").title(),
                        "title": title,
                        "location": location,
                        "url": link,
                        "snippet": clean_html(job.get("content", "")),
                    })
        except requests.RequestException:
            continue
    return found


def fetch_remotive_jobs() -> list[dict]:
    found = []
    url = "https://remotive.com/api/remote-jobs?category=software-dev&search=react"
    try:
        resp = requests.get(url, timeout=15)
        if resp.status_code != 200:
            return found
        for job in resp.json().get("jobs", []):
            title = job.get("title", "")
            location = job.get("candidate_required_location", "Remote")
            link = job.get("url", "")
            if link and is_match(title, location):
                found.append({
                    "id": link,
                    "company": job.get("company_name", "Unknown"),
                    "title": title,
                    "location": location,
                    "url": link,
                    "snippet": clean_html(job.get("description", "")),
                })
    except requests.RequestException:
        pass
    return found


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
    all_jobs = fetch_greenhouse_jobs() + fetch_remotive_jobs()
    new_jobs = [job for job in all_jobs if job["id"] not in seen]

    if not new_jobs:
        print("No new matching jobs found today.")
        return

    lines = [f"New React/Frontend Jobs Found ({len(new_jobs)}):\n"]
    for job in new_jobs[:10]:
        score_line = score_job_with_gemini(job)
        entry = f"• {job['title']} — {job['company']} ({job['location']})"
        if score_line:
            entry += f"\n  {score_line}"
        entry += f"\n  {job['url']}"
        lines.append(entry)
        seen.add(job["id"])

    send_telegram("\n\n".join(lines))
    save_seen(seen)
    print(f"Sent {min(len(new_jobs), 10)} new jobs to Telegram.")


if __name__ == "__main__":
    main()
