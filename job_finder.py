from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import csv
import html
import json
import os
import random
import re
import time
import xml.etree.ElementTree as ET
import requests

BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"].strip()
CHAT_ID = os.environ["TELEGRAM_CHAT_ID"].strip()

# Optional keys (any source without a key is skipped automatically)
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite").strip() or "gemini-3.5-flash-lite"
GEMINI_FALLBACK_MODELS = os.environ.get(
    "GEMINI_FALLBACK_MODELS", "gemini-3.1-flash-lite,gemini-3.6-flash"
).strip()

GEMINI_MODELS = []
for _m in [GEMINI_MODEL] + [x.strip() for x in GEMINI_FALLBACK_MODELS.split(",") if x.strip()]:
    if _m not in GEMINI_MODELS:
        GEMINI_MODELS.append(_m)

RAPIDAPI_KEY = os.environ.get("RAPIDAPI_KEY", "").strip()
ADZUNA_APP_ID = os.environ.get("ADZUNA_APP_ID", "").strip()
ADZUNA_APP_KEY = os.environ.get("ADZUNA_APP_KEY", "").strip()
JOOBLE_API_KEY = os.environ.get("JOOBLE_API_KEY", "").strip()

SEEN_FILE = "seen_jobs.json"
TRACKER_FILE = "jobs_tracker.csv"
MAX_JOB_AGE_DAYS = 3      # Focus on fresh jobs posted/updated in last 72 hours
MIN_FIT_SCORE = 7         # Minimum Gemini fit score (out of 10) to send to Telegram
MAX_GEMINI_EVAL = 45      # Max unseen newest candidates evaluated per run
MAX_TELEGRAM_JOBS = 20    # Max matched jobs delivered per run
GEMINI_DELAY_SEC = 1.0    # Small delay between Gemini calls to respect free-tier RPM
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; FrontendJobAlertBot/2.0)"}

IST = timezone(timedelta(hours=5, minutes=30))

TRACKER_COLUMNS = [
    "Date Found",
    "Posted Age",
    "Hot",
    "Company",
    "Role",
    "Role Type",
    "Location",
    "Source",
    "Score",
    "YOE Mentioned",
    "Matched Skills",
    "Missing Keywords",
    "URL",
    "Direct Email",
    "Status",
]

# --- DIRECT COMPANY BOARDS (NO KEY NEEDED) ---

GREENHOUSE_BOARDS = [
    "capco", "workatbackbase", "quince-careers", "emergentlabsinc",
    "meltplan", "legion", "openfx", "razorpay", "postman",
    "browserstack", "chargebee", "freshworks", "phonepe", "rubrik",
    "harness", "twilio", "agoda", "zscaler", "clevertap",
    "druva", "icertis", "pubmatic", "innovaccer",
]

LEVER_BOARDS = [
    "cred", "meesho", "groww", "urbancompany", "zepto",
    "slice", "jupiter", "khatabook", "fampay", "newtonschool",
]

ASHBY_BOARDS = [
    "retool", "ramp", "deel", "notion",
]

SMARTRECRUITERS_BOARDS = [
    "Visa", "BoschGroup", "ServiceNow", "PublicisSapient",
    "Nielsen", "Sutherland", "Equifax", "Ubisoft", "Eurofins",
]

# --- FRONTEND / REACT.JS ONLY FILTERING RULES (1.8 YRS, INDIA / INDIA-REMOTE) ---

INCLUDE_TITLE_KEYWORDS = [
    "react", "reactjs", "react.js",
    "frontend", "front-end", "front end",
    "ui developer", "ui engineer", "web ui",
    "web developer", "web engineer",
    "javascript developer", "javascript engineer",
    "typescript developer", "typescript engineer",
]

EXCLUDE_TITLE_KEYWORDS = [
    # Seniority
    "senior", "sr.", "sr ", "staff", "principal", "lead",
    "manager", "director", "architect", "distinguished", "head", "vp",
    "chief", "founding",
    # Internship / Trainee
    "intern", "internship", "trainee", "apprentice",
    # Non-matching primary stacks / platforms
    "react native", "ios", "android", "flutter", "swift", "kotlin", "xamarin",
    "angular", "vue", "svelte", "next.js", "nextjs",
    "wordpress", "shopify", "wix", "webflow", "drupal", "magento",
    "salesforce", "sap", "oracle", "peoplesoft", "workday", "servicenow",
    "cobol", "mainframe", "abap",
    "php", "laravel", "ruby", "rails", "dotnet", ".net", "c#", "c++",
    "embedded", "firmware", "vlsi", "fpga", "golang", "rust", "scala", "elixir",
    "unity", "unreal", "game developer",
    # Non-matching job functions
    "qa engineer", "qa analyst", "qa lead", "sdet", "manual test",
    "automation test", "test engineer", "tester", "quality assurance",
    "devops", "sre", "site reliability", "cloud engineer", "infrastructure",
    "network engineer", "cybersecurity", "security engineer",
    "data scientist", "data analyst", "data engineer", "data science",
    "bi developer", "business intelligence", "power bi", "tableau", "etl",
    "machine learning", "ml engineer", "deep learning", "computer vision",
    "research scientist", "dba", "database admin",
    "graphic designer", "ui/ux designer", "ux/ui designer", "ux designer", "product designer", "ui designer",
    "scrum master", "project manager", "business analyst",
    "sales", "marketing", "recruiter", "hr ", "finance", "accountant",
    "support specialist", "customer support", "it support", "desktop support",
    "bpo", "content writer", "technical writer",
]

# Word-boundary exclusions so "Java" blocks Java/Spring roles without blocking "JavaScript"
EXCLUDE_TITLE_REGEX = re.compile(
    r"\b(?:java(?!script)|spring\s*boot|springboot|back[- ]?end|python|golang|node(?:\.?js)?|"
    r"full[- ]?stack|fullstack|modernization|ai\s+engineer|ai\s+developer|genai|llm|rag)\b",
    re.IGNORECASE,
)

SENIOR_LEVEL_REGEX = re.compile(r"\b(?:ii|iii|iv|sde-?2|sde-?3|l4|l5)\b", re.IGNORECASE)

# Negative lookbehind keeps ranges like "1-4 years", "2 - 4 yrs", "2 to 4 years" eligible
HIGH_EXP_REGEX = re.compile(
    r"(?<![\-–])(?<![\-–]\s)(?<!to\s)\b(?:[4-9]|1[0-5])\s*\+\s*(?:years?|yrs?)\b"
    r"|\b(?:minimum|min\.?|at least|over)\s+(?:[4-9]|1[0-5])\s*(?:years?|yrs?)\b"
    r"|\b(?:[4-9]|1[0-5])\s*(?:-|to|–)\s*(?:[5-9]|1[0-5])\s*(?:years?|yrs?)\b"
    r"|(?<![\-–])(?<![\-–]\s)(?<!to\s)\b(?:[4-9]|1[0-5])\s*(?:years?|yrs?)\s+(?:of\s+)?(?:relevant\s+|hands-on\s+|frontend\s+|react\s+|software\s+|work\s+)?(?:experience|exp)\b"
    r"|\b(?:experience|exp)\s*[:\-]\s*(?:[4-9]|1[0-5])\s*(?:\+|(?:-|to|–)\s*(?:[5-9]|1[0-5]))?\s*(?:years?|yrs?)\b",
    re.IGNORECASE,
)

# Verified frontend/UI skills only (no Java/Spring Boot/RAG so backend JDs never score artificially)
PRIMARY_SKILL_PATTERNS = [
    ("React", re.compile(r"\breact(?:\.js|js)?\b(?!\s*native)", re.IGNORECASE)),
    ("TypeScript", re.compile(r"\btypescript\b", re.IGNORECASE)),
    ("JavaScript", re.compile(r"\bjavascript\b", re.IGNORECASE)),
    ("Redux", re.compile(r"\bredux\b", re.IGNORECASE)),
    ("Hookstate", re.compile(r"\bhookstate\b", re.IGNORECASE)),
    ("AG Grid", re.compile(r"\bag[\s\-]?grid\b", re.IGNORECASE)),
    ("React Flow", re.compile(r"\breact[\s\-]?flow\b", re.IGNORECASE)),
    ("Ant Design", re.compile(r"\bant\s*design\b|\bantd\b", re.IGNORECASE)),
    ("Material UI", re.compile(r"\bmaterial[\s\-]?ui\b|\bmui\b", re.IGNORECASE)),
    ("Tailwind CSS", re.compile(r"\btailwind(?:\s*css)?\b", re.IGNORECASE)),
    ("SCSS", re.compile(r"\bscss\b|\bsass\b", re.IGNORECASE)),
]

SECONDARY_SKILL_PATTERNS = [
    ("HTML/CSS", re.compile(r"\bhtml5?\b|\bcss3?\b", re.IGNORECASE)),
    ("REST APIs", re.compile(r"\brest(?:ful)?\s*apis?\b", re.IGNORECASE)),
    ("Axios", re.compile(r"\baxios\b", re.IGNORECASE)),
    ("RBAC", re.compile(r"\brbac\b|role[\s\-]based\s+access", re.IGNORECASE)),
    ("Figma", re.compile(r"\bfigma\b", re.IGNORECASE)),
    ("Git", re.compile(r"\bgit\b|\bgithub\b", re.IGNORECASE)),
    ("Responsive Design", re.compile(r"\bresponsive\b", re.IGNORECASE)),
]

EXPLICIT_TITLE_OVERRIDE_TOKENS = (
    "react", "reactjs", "react.js", "frontend", "front-end", "front end",
    "ui developer", "ui engineer", "web ui",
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

EMAIL_REGEX = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,12}")
SKIP_EMAIL_SUBSTRINGS = (
    "noreply", "no-reply", "donotreply", "do-not-reply", "mailer-daemon",
    "example.com", "example.org", "sentry.io", "wixpress.com", "schema.org",
    "w3.org", "gravatar.com", "cloudflare", "github.com",
)
SKIP_EMAIL_TLDS = {"png", "jpg", "jpeg", "svg", "gif", "webp", "css", "js", "ico"}
PREFERRED_EMAIL_TOKENS = ("career", "hr", "recruit", "hiring", "talent", "jobs", "people", "resume")

COMPANY_SUFFIX_REGEX = re.compile(
    r"\b(?:pvt\.?|private|ltd\.?|limited|inc\.?|llc|llp|corp\.?|corporation)\b",
    re.IGNORECASE,
)

MY_PROFILE = (
    "Associate Software Engineer at Prasaditya Idea Private Limited, Hyderabad, India (Immediate Joiner). "
    "Experience: 1 year 9 months (~1.8 yrs) total continuous hands-on frontend work on production web apps "
    "(Trainee Software Engineer Mar-Aug 2025: primarily React frontend + minor API/bug-fix support; "
    "Full-Time Associate Software Engineer Sep 2025-Present). "
    "Target: STRICTLY Frontend / React.js / UI / Web UI Developer roles (~0-3 YOE), 6-8 LPA, "
    "Hyderabad, Bengaluru, Pune, or India-eligible Remote. NOT looking for Backend, Java/Spring Boot, "
    "Full-Stack Java, Modernization, AI/ML, or DevOps roles. "
    "Core Frontend & UI: React.js, TypeScript, JavaScript (ES6+), HTML5, CSS3, SCSS, Tailwind CSS, "
    "Responsive Web Design, Code Splitting/Lazy Loading, RBAC UI, Ant Design, Material UI (MUI), "
    "AG Grid, React Flow, Redux, React Hooks (including custom hooks), Hookstate. "
    "API & Tooling: REST API integration with Axios, Async/Await, Error Handling, Git & GitHub "
    "(Branching, Rebasing, Code Reviews), Figma to code. "
    "Production work (Kagami Studio & Kagami Runtime Web): Entity Builder, Audit Logs, Report Builder, "
    "Editable Reports, RBAC / Role Management, Role Hierarchy graph layout in React Flow, AG Grid layout "
    "and state sync bug fixes. "
    "Personal POC ONLY (not production backend experience): DocChat RAG Q&A POC (React, TypeScript, Redux "
    "frontend connected to a Spring Boot REST API)."
)


def load_seen() -> set:
    if not os.path.exists(SEEN_FILE):
        return set()
    try:
        with open(SEEN_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return set(data) if isinstance(data, list) else set()
    except (OSError, json.JSONDecodeError):
        return set()


def save_seen(seen: set) -> None:
    with open(SEEN_FILE, "w", encoding="utf-8") as f:
        json.dump(sorted(seen), f, indent=2)


def normalize_id(raw_id: str) -> str:
    raw = (raw_id or "").strip()
    if raw.startswith("http"):
        return raw.split("?")[0].rstrip("/")
    return raw


def normalize_fingerprint(company: str, title: str) -> str:
    c = COMPANY_SUFFIX_REGEX.sub("", (company or "").lower())
    c_clean = re.sub(r"[^a-z0-9]+", "", c)
    t_clean = re.sub(r"[^a-z0-9]+", "", (title or "").lower())
    if not c_clean or c_clean in {"unknown", "confidential", "company"} or not t_clean:
        return ""
    return f"fp::{c_clean}::{t_clean}"


def clean_html(raw: str, max_len: int | None = 2500) -> str:
    text = html.unescape(raw or "")
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:max_len] if max_len is not None else text


def extract_direct_email(raw_text: str) -> str:
    if not raw_text:
        return ""
    decoded = html.unescape(raw_text)
    candidates = []
    seen_lower = set()
    for m in EMAIL_REGEX.findall(decoded):
        addr = m.strip(".,;:()[]<>'\"").lower()
        if addr in seen_lower:
            continue
        seen_lower.add(addr)
        if any(s in addr for s in SKIP_EMAIL_SUBSTRINGS):
            continue
        tld = addr.rsplit(".", 1)[-1]
        if tld in SKIP_EMAIL_TLDS:
            continue
        local = addr.split("@", 1)[0]
        if local in {"support", "help", "info", "billing", "sales", "privacy", "security", "legal"}:
            continue
        candidates.append(addr)

    if not candidates:
        return ""
    candidates.sort(key=lambda e: (0 if any(tok in e.split("@", 1)[0] for tok in PREFERRED_EMAIL_TOKENS) else 1, e))
    return candidates[0]


def parse_date(date_val) -> datetime | None:
    if date_val is None or date_val == "":
        return None
    dt = None
    try:
        if isinstance(date_val, (int, float)):
            ts = float(date_val)
            if ts > 1e11:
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
        return None

    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def is_recent(dt: datetime | None, max_days: int = MAX_JOB_AGE_DAYS, allow_missing: bool = False) -> bool:
    if dt is None:
        return allow_missing
    age = datetime.now(timezone.utc) - dt
    return timedelta(days=-1) <= age <= timedelta(days=max_days)


def format_posted_age(dt: datetime | None) -> str:
    if dt is None:
        return "Recent (date unlisted)"
    delta = datetime.now(timezone.utc) - dt
    total_seconds = max(0, delta.total_seconds())
    hours = int(total_seconds // 3600)
    if hours < 1:
        return "<1h ago"
    if hours < 24:
        return f"{hours}h ago"
    days = int(total_seconds // 86400)
    return f"{days}d ago"


def is_valid_location(location: str, snippet: str) -> bool:
    loc = (location or "").lower()
    desc_head = (snippet or "")[:700].lower()

    if any(k in loc for k in INDIA_LOCATIONS):
        return True

    if any(k in loc for k in REMOTE_LOCATIONS):
        if NON_INDIA_REGION_REGEX.search(loc):
            return False
        if any(phrase in desc_head for phrase in NON_INDIA_DESC_PHRASES):
            return False
        return True

    return False


def extract_matched_skills(title: str, snippet: str = "") -> tuple[list[str], list[str]]:
    full_text = f"{title or ''} {snippet or ''}"
    primary = [label for label, rx in PRIMARY_SKILL_PATTERNS if rx.search(full_text)]
    secondary = [label for label, rx in SECONDARY_SKILL_PATTERNS if rx.search(full_text)]
    return primary, secondary


def is_match(title: str, location: str, snippet: str = "") -> bool:
    t = (title or "").lower()
    full_text = f"{t} {(snippet or '').lower()}"

    if not any(k in t for k in INCLUDE_TITLE_KEYWORDS):
        return False
    if any(k in t for k in EXCLUDE_TITLE_KEYWORDS):
        return False
    if EXCLUDE_TITLE_REGEX.search(t):
        return False
    if SENIOR_LEVEL_REGEX.search(t):
        return False
    if HIGH_EXP_REGEX.search(full_text):
        return False
    if not is_valid_location(location, snippet):
        return False

    primary, _ = extract_matched_skills(title, snippet)
    has_explicit_title_skill = any(k in t for k in EXPLICIT_TITLE_OVERRIDE_TOKENS)

    # Allow explicit React/Frontend/UI titles (including title-only APIs like SmartRecruiters);
    # generic titles like "Web Developer" must match at least 1 frontend primary skill (React/TS/JS/etc.).
    if has_explicit_title_skill:
        return True
    return len(primary) >= 1


def make_job(
    raw_id: str,
    company: str,
    title: str,
    location: str,
    url: str,
    source: str,
    raw_desc: str,
    posted_dt: datetime | None,
) -> dict:
    clean_full = clean_html(raw_desc, max_len=None)
    snippet = clean_full[:2500]
    primary, secondary = extract_matched_skills(title, snippet)
    matched_skills = (primary + secondary)[:6]
    return {
        "id": normalize_id(raw_id or url),
        "fingerprint": normalize_fingerprint(company, title),
        "company": (company or "Unknown").strip(),
        "title": (title or "").strip(),
        "location": (location or "").strip(),
        "source": source,
        "url": (url or "").strip(),
        "snippet": snippet,
        "matched_skills": matched_skills,
        "direct_email": extract_direct_email(raw_desc),
        "posted_dt": posted_dt,
        "posted_ts": posted_dt.timestamp() if posted_dt else 0.0,
        "posted_age": format_posted_age(posted_dt),
    }


def is_hot_job(job: dict) -> bool:
    dt = job.get("posted_dt")
    if dt is None:
        return False
    if (datetime.now(timezone.utc) - dt) > timedelta(hours=48):
        return False
    loc = (job.get("location") or "").lower()
    return (
        job.get("score", 0) >= 8
        or "hyderabad" in loc
        or "remote" in loc
        or bool(job.get("direct_email"))
    )


def parse_gemini_json(text: str) -> dict | None:
    if not text:
        return None
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.IGNORECASE)
    data = None
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", cleaned, re.DOTALL)
        if m:
            try:
                data = json.loads(m.group(0))
            except json.JSONDecodeError:
                return None
    if not isinstance(data, dict) or "score" not in data:
        return None
    try:
        score = max(1, min(10, int(round(float(data.get("score", 0))))))
    except (ValueError, TypeError):
        return None
    missing = data.get("missing_keywords", [])
    if not isinstance(missing, list):
        missing = [str(missing)] if missing else []
    missing_clean = [str(k).strip() for k in missing if str(k).strip()][:3]
    role_type = re.sub(r"\s+", " ", str(data.get("role_type", "Frontend")).strip())[:30]
    outreach = re.sub(r"\s+", " ", str(data.get("outreach_note", "")).strip())[:320]
    reason = re.sub(r"\s+", " ", str(data.get("reason", "")).strip())[:140]
    yoe = re.sub(r"\s+", " ", str(data.get("yoe_mentioned", "Not listed")).strip())[:35]
    return {
        "eval_ok": True,
        "score": score,
        "role_type": role_type or "Frontend",
        "yoe_mentioned": yoe or "Not listed",
        "reason": reason,
        "missing_keywords": missing_clean,
        "outreach_note": outreach,
    }


def evaluate_job_with_gemini(job: dict, stats: dict) -> dict:
    if not GEMINI_API_KEY:
        stats["skipped"] += 1
        return {
            "eval_ok": False,
            "score": 0,
            "role_type": "Unverified",
            "yoe_mentioned": "Check JD",
            "reason": "GEMINI_API_KEY not configured",
            "missing_keywords": [],
            "outreach_note": "",
        }

    prompt = (
        f"Candidate:\n{MY_PROFILE}\n\n"
        f"Job Title: {job['title']}\n"
        f"Company: {job['company']}\n"
        f"Location: {job['location']}\n"
        f"Pre-matched Frontend Skills: {', '.join(job.get('matched_skills', [])) or 'None'}\n"
        f"Direct Email Found: {job.get('direct_email') or 'None'}\n"
        f"Description snippet:\n{job.get('snippet', 'N/A')}\n\n"
        "Evaluate fit STRICTLY for Frontend / React.js / UI Engineering roles.\n"
        "Return ONLY valid JSON with these exact keys:\n"
        "{\n"
        '  "score": <integer 1-10>,\n'
        '  "role_type": "<one of: Frontend / React, UI Engineer, Web UI, Backend / Full-Stack (Skip)>",\n'
        '  "yoe_mentioned": "<e.g. 1-3 yrs, 2+ yrs, or Not listed>",\n'
        '  "reason": "<max 15 words on frontend fit>",\n'
        '  "missing_keywords": ["<up to 3 JD frontend skills missing or under-emphasized>"],\n'
        '  "outreach_note": "<2 short plain, human sentences tailored to this frontend role; NEVER claim production Java/Spring Boot, Next.js, or Dagre experience>"\n'
        "}\n"
        "Strict scoring rules:\n"
        "- Give 7-10 ONLY if primary day-to-day duties are Frontend / UI engineering with React.js, JavaScript, or TypeScript (HTML/CSS, Redux/state management, AntD/MUI, AG Grid, REST API integration), open to India candidates, and realistic for ~0-3 YOE.\n"
        "- Give 5-6 if it requires production Next.js, heavy backend ownership, GraphQL/SSR mastery, or a borderline stretch like 3-4 YOE.\n"
        "- Give 1-4 if ANY apply: primary focus is Java/Spring Boot, backend APIs, Python, Node.js, Angular, Vue, React Native, DevOps, AI/ML engineering, requires 4+ years, US/UK/EU-only, or senior/lead/manager."
    )

    # Note: sampling params like temperature/top_p/top_k are deprecated on Gemini 3.5 Flash-Lite / 3.6 Flash
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "responseMimeType": "application/json",
        },
    }
    headers = {
        "x-goog-api-key": GEMINI_API_KEY,
        "Content-Type": "application/json",
    }

    last_err = "unknown"
    for model_name in GEMINI_MODELS:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent"
        for attempt in range(3):
            try:
                resp = requests.post(url, headers=headers, json=payload, timeout=25)
                if resp.status_code == 200:
                    parts = resp.json().get("candidates", [{}])[0].get("content", {}).get("parts", [])
                    raw_text = parts[0].get("text", "") if parts else ""
                    parsed = parse_gemini_json(raw_text)
                    if parsed:
                        stats["evaluated"] += 1
                        stats["models_used"][model_name] = stats["models_used"].get(model_name, 0) + 1
                        return parsed
                    last_err = f"{model_name}: invalid JSON"
                    break
                last_err = f"{model_name}: HTTP {resp.status_code}"
                if resp.status_code in (429, 500, 502, 503, 504):
                    if attempt < 2:
                        time.sleep((2 ** attempt) + random.uniform(0.3, 1.0))
                        continue
                    break  # Move to next fallback model
                if resp.status_code == 404:
                    break  # Model unavailable; try next fallback model
                break
            except Exception as exc:
                last_err = f"{model_name}: {type(exc).__name__}"
                if attempt < 2:
                    time.sleep((2 ** attempt) + random.uniform(0.3, 1.0))
                    continue
                break

    # Do NOT auto-pass failed checks — score=0 and eval_ok=False so main() defers this job to retry next run
    stats["errors"] += 1
    stats["last_error"] = last_err
    return {
        "eval_ok": False,
        "score": 0,
        "role_type": "Deferred",
        "yoe_mentioned": "Check JD",
        "reason": f"Gemini check failed ({last_err}); deferred for retry",
        "missing_keywords": [],
        "outreach_note": "",
    }


# --- 1 TO 9: PLUG & PLAY SOURCES (NO API KEY NEEDED) ---

def fetch_greenhouse_jobs() -> tuple[list[dict], dict]:
    found, fetched, dead_slugs, errors = [], 0, [], 0
    for board in GREENHOUSE_BOARDS:
        url = f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true"
        try:
            resp = requests.get(url, headers=HEADERS, timeout=15)
            if resp.status_code == 404:
                dead_slugs.append(board)
                continue
            if resp.status_code != 200:
                errors += 1
                continue
            jobs = resp.json().get("jobs", [])
            fetched += len(jobs)
            for job in jobs:
                dt = parse_date(job.get("updated_at"))
                if not is_recent(dt):
                    continue
                title = job.get("title", "")
                location = job.get("location", {}).get("name", "")
                link = job.get("absolute_url", "")
                raw_desc = job.get("content", "")
                if link and is_match(title, location, clean_html(raw_desc)):
                    found.append(make_job(link, board.replace("-", " ").title(), title, location, link, "Greenhouse", raw_desc, dt))
        except requests.RequestException:
            errors += 1
    notes = []
    if dead_slugs:
        notes.append(f"404 slugs: {', '.join(dead_slugs)}")
    if errors:
        notes.append(f"{errors} request errors")
    return found, {"source": "Greenhouse", "status": "ok", "fetched": fetched, "matched": len(found), "note": "; ".join(notes)}


def fetch_lever_jobs() -> tuple[list[dict], dict]:
    found, fetched, dead_slugs, errors = [], 0, [], 0
    for board in LEVER_BOARDS:
        url = f"https://api.lever.co/v0/postings/{board}?mode=json"
        try:
            resp = requests.get(url, headers=HEADERS, timeout=15)
            if resp.status_code == 404:
                dead_slugs.append(board)
                continue
            if resp.status_code != 200:
                errors += 1
                continue
            jobs = resp.json()
            if not isinstance(jobs, list):
                continue
            fetched += len(jobs)
            for job in jobs:
                dt = parse_date(job.get("createdAt"))
                if not is_recent(dt):
                    continue
                title = job.get("text", "")
                location = job.get("categories", {}).get("location", "")
                link = job.get("hostedUrl", "")
                raw_desc = job.get("descriptionPlain") or job.get("description", "")
                if link and is_match(title, location, clean_html(raw_desc)):
                    found.append(make_job(link, board.replace("-", " ").title(), title, location, link, "Lever", raw_desc, dt))
        except requests.RequestException:
            errors += 1
    notes = []
    if dead_slugs:
        notes.append(f"404 slugs: {', '.join(dead_slugs)}")
    if errors:
        notes.append(f"{errors} request errors")
    return found, {"source": "Lever", "status": "ok", "fetched": fetched, "matched": len(found), "note": "; ".join(notes)}


def fetch_ashby_jobs() -> tuple[list[dict], dict]:
    found, fetched, dead_slugs, errors = [], 0, [], 0
    for board in ASHBY_BOARDS:
        url = f"https://api.ashbyhq.com/posting-api/job-board/{board}"
        try:
            resp = requests.get(url, headers=HEADERS, timeout=15)
            if resp.status_code == 404:
                dead_slugs.append(board)
                continue
            if resp.status_code != 200:
                errors += 1
                continue
            jobs = resp.json().get("jobs", [])
            fetched += len(jobs)
            for job in jobs:
                dt = parse_date(job.get("publishedAt"))
                if not is_recent(dt):
                    continue
                title = job.get("title", "")
                location = job.get("location", "")
                if job.get("isRemote"):
                    location = f"{location} (Remote)".strip()
                link = job.get("jobUrl", "")
                raw_desc = job.get("descriptionPlain") or job.get("descriptionHtml", "")
                if link and is_match(title, location, clean_html(raw_desc)):
                    found.append(make_job(link, board.replace("-", " ").title(), title, location, link, "Ashby", raw_desc, dt))
        except requests.RequestException:
            errors += 1
    notes = []
    if dead_slugs:
        notes.append(f"404 slugs: {', '.join(dead_slugs)}")
    if errors:
        notes.append(f"{errors} request errors")
    return found, {"source": "Ashby", "status": "ok", "fetched": fetched, "matched": len(found), "note": "; ".join(notes)}


def fetch_smartrecruiters_jobs() -> tuple[list[dict], dict]:
    found, fetched, dead_slugs, errors = [], 0, [], 0
    for company in SMARTRECRUITERS_BOARDS:
        url = f"https://api.smartrecruiters.com/v1/companies/{company}/postings?limit=100"
        try:
            resp = requests.get(url, headers=HEADERS, timeout=15)
            if resp.status_code == 404:
                dead_slugs.append(company)
                continue
            if resp.status_code != 200:
                errors += 1
                continue
            jobs = resp.json().get("content", [])
            fetched += len(jobs)
            for job in jobs:
                dt = parse_date(job.get("releasedDate"))
                if not is_recent(dt):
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
                    found.append(make_job(link, company, title, location, link, "SmartRecruiters", title, dt))
        except requests.RequestException:
            errors += 1
    notes = []
    if dead_slugs:
        notes.append(f"404 slugs: {', '.join(dead_slugs)}")
    if errors:
        notes.append(f"{errors} request errors")
    return found, {"source": "SmartRecruiters", "status": "ok", "fetched": fetched, "matched": len(found), "note": "; ".join(notes)}


def fetch_jobicy_jobs() -> tuple[list[dict], dict]:
    found, seen_urls, fetched, errors = [], set(), 0, []
    url = "https://jobicy.com/api/jobs"
    for tag in ["react", "frontend", "typescript"]:
        params = {"count": 50, "industry": "engineering", "tag": tag}
        try:
            resp = requests.get(url, params=params, headers=HEADERS, timeout=15)
            if resp.status_code != 200:
                errors.append(f"HTTP {resp.status_code}")
                continue
            for job in resp.json().get("jobs", []):
                link = job.get("url", "")
                if not link or link in seen_urls:
                    continue
                seen_urls.add(link)
                fetched += 1
                dt = parse_date(job.get("pubDate"))
                if not is_recent(dt):
                    continue
                title = job.get("jobTitle", "")
                location = job.get("jobGeo", "Anywhere")
                raw_desc = job.get("jobDescription") or job.get("jobExcerpt", "")
                if is_match(title, location, clean_html(raw_desc)):
                    found.append(make_job(link, job.get("companyName", "Unknown"), title, location, link, "Jobicy", raw_desc, dt))
        except requests.RequestException as exc:
            errors.append(type(exc).__name__)
    return found, {
        "source": "Jobicy",
        "status": "error" if (errors and fetched == 0) else "ok",
        "fetched": fetched,
        "matched": len(found),
        "note": "; ".join(sorted(set(errors))),
    }


def fetch_remotive_jobs() -> tuple[list[dict], dict]:
    found, fetched = [], 0
    url = "https://remotive.com/api/remote-jobs?category=software-dev"
    try:
        resp = requests.get(url, headers=HEADERS, timeout=15)
        if resp.status_code != 200:
            return found, {"source": "Remotive", "status": "error", "fetched": 0, "matched": 0, "note": f"HTTP {resp.status_code}"}
        jobs = resp.json().get("jobs", [])
        fetched = len(jobs)
        for job in jobs:
            dt = parse_date(job.get("publication_date"))
            if not is_recent(dt):
                continue
            title = job.get("title", "")
            location = job.get("candidate_required_location", "Remote")
            link = job.get("url", "")
            raw_desc = job.get("description", "")
            if link and is_match(title, location, clean_html(raw_desc)):
                found.append(make_job(link, job.get("company_name", "Unknown"), title, location, link, "Remotive", raw_desc, dt))
    except requests.RequestException as exc:
        return found, {"source": "Remotive", "status": "error", "fetched": fetched, "matched": 0, "note": type(exc).__name__}
    return found, {"source": "Remotive", "status": "ok", "fetched": fetched, "matched": len(found), "note": ""}


def fetch_remoteok_jobs() -> tuple[list[dict], dict]:
    found, fetched = [], 0
    url = "https://remoteok.com/api"
    try:
        resp = requests.get(url, headers=HEADERS, timeout=15)
        if resp.status_code != 200:
            return found, {"source": "RemoteOK", "status": "error", "fetched": 0, "matched": 0, "note": f"HTTP {resp.status_code}"}
        for job in resp.json():
            if not isinstance(job, dict) or "position" not in job:
                continue
            fetched += 1
            dt = parse_date(job.get("date") or job.get("epoch"))
            if not is_recent(dt):
                continue
            title = job.get("position", "")
            location = job.get("location") or "Remote"
            link = job.get("apply_url") or job.get("url", "")
            raw_desc = job.get("description", "")
            if link and is_match(title, location, clean_html(raw_desc)):
                found.append(make_job(link, job.get("company", "Unknown"), title, location, link, "RemoteOK", raw_desc, dt))
    except requests.RequestException as exc:
        return found, {"source": "RemoteOK", "status": "error", "fetched": fetched, "matched": 0, "note": type(exc).__name__}
    return found, {"source": "RemoteOK", "status": "ok", "fetched": fetched, "matched": len(found), "note": ""}


def fetch_wwr_jobs() -> tuple[list[dict], dict]:
    found, fetched, errors = [], 0, []
    feeds = [
        "https://weworkremotely.com/categories/remote-front-end-programming-jobs.rss",
    ]
    for feed_url in feeds:
        try:
            resp = requests.get(feed_url, headers=HEADERS, timeout=15)
            if resp.status_code != 200:
                errors.append(f"HTTP {resp.status_code}")
                continue
            root = ET.fromstring(resp.text)
            for item in root.findall("./channel/item"):
                fetched += 1
                dt = parse_date(item.findtext("pubDate", ""))
                if not is_recent(dt):
                    continue
                raw_title = item.findtext("title", "")
                link = item.findtext("link", "")
                region = item.findtext("region", "") or "Remote"
                raw_desc = item.findtext("description", "")
                if ":" in raw_title:
                    company, title = [p.strip() for p in raw_title.split(":", 1)]
                else:
                    company, title = "Unknown", raw_title.strip()
                if link and is_match(title, region, clean_html(raw_desc)):
                    found.append(make_job(link, company, title, region, link, "WWR", raw_desc, dt))
        except Exception as exc:
            errors.append(type(exc).__name__)
    return found, {
        "source": "WWR",
        "status": "error" if (errors and fetched == 0) else "ok",
        "fetched": fetched,
        "matched": len(found),
        "note": "; ".join(errors),
    }


def fetch_themuse_jobs() -> tuple[list[dict], dict]:
    found, fetched, errors = [], 0, []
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
                errors.append(f"HTTP {resp.status_code}")
                continue
            jobs = resp.json().get("results", [])
            fetched += len(jobs)
            for job in jobs:
                dt = parse_date(job.get("publication_date"))
                if not is_recent(dt):
                    continue
                title = job.get("name", "")
                locs = [l.get("name", "") for l in job.get("locations", [])]
                location = ", ".join(locs) if locs else ""
                link = job.get("refs", {}).get("landing_page", "")
                company = job.get("company", {}).get("name", "Unknown")
                raw_desc = job.get("contents", "")
                if link and is_match(title, location, clean_html(raw_desc)):
                    found.append(make_job(link, company, title, location, link, "The Muse", raw_desc, dt))
        except requests.RequestException as exc:
            errors.append(type(exc).__name__)
    return found, {
        "source": "The Muse",
        "status": "error" if (errors and fetched == 0) else "ok",
        "fetched": fetched,
        "matched": len(found),
        "note": "; ".join(errors),
    }


# --- 10 TO 12: OPTIONAL AGGREGATORS ---

def fetch_jsearch_jobs() -> tuple[list[dict], dict]:
    if not RAPIDAPI_KEY:
        return [], {"source": "JSearch", "status": "skipped", "fetched": 0, "matched": 0, "note": "missing RAPIDAPI_KEY"}
    found, fetched, errors = [], 0, []
    # OpenWeb Ninja JSearch migrated from deprecated /search (v1 -> 404) to /search-v2
    url = "https://jsearch.p.rapidapi.com/search-v2"
    headers = {
        "X-RapidAPI-Key": RAPIDAPI_KEY,
        "X-RapidAPI-Host": "jsearch.p.rapidapi.com",
    }
    # 4 queries/day ≈ 120 requests/month (under Basic ~200/month limit)
    queries = [
        "React developer Hyderabad",
        "Frontend developer React Bangalore Pune",
        "React.js TypeScript developer India",
        "Frontend React developer remote India",
    ]
    for q in queries:
        params = {
            "query": q,
            "country": "in",
            "date_posted": "3days",
            "num_pages": "1",
        }
        try:
            resp = requests.get(url, headers=headers, params=params, timeout=35)
            if resp.status_code == 503:
                time.sleep(2)
                resp = requests.get(url, headers=headers, params=params, timeout=35)
            if resp.status_code != 200:
                errors.append(f"HTTP {resp.status_code}")
                if resp.status_code in (401, 403, 429):
                    break
                continue
            data_obj = resp.json().get("data")
            if isinstance(data_obj, dict):
                jobs = data_obj.get("jobs") or []
            elif isinstance(data_obj, list):
                jobs = data_obj
            else:
                jobs = []
            fetched += len(jobs)
            for job in jobs:
                dt = parse_date(job.get("job_posted_at_timestamp") or job.get("job_posted_at_datetime_utc"))
                if not is_recent(dt, allow_missing=True):
                    continue
                title = job.get("job_title", "")
                city = job.get("job_city", "")
                country = job.get("job_country", "")
                location = ", ".join(p for p in [city, country] if p) or "India"
                if job.get("job_is_remote"):
                    location = f"{location} (Remote)"
                link = job.get("job_apply_link") or ""
                if not link and isinstance(job.get("apply_options"), list) and job["apply_options"]:
                    link = job["apply_options"][0].get("apply_link", "")
                company = job.get("employer_name", "Unknown")
                raw_desc = job.get("job_description", "")
                if link and is_match(title, location, clean_html(raw_desc)):
                    found.append(make_job(job.get("job_id") or link, company, title, location, link, "Google Jobs", raw_desc, dt))
        except requests.RequestException as exc:
            errors.append(type(exc).__name__)
    return found, {
        "source": "JSearch",
        "status": "error" if (errors and fetched == 0) else "ok",
        "fetched": fetched,
        "matched": len(found),
        "note": "; ".join(sorted(set(errors))),
    }


def fetch_adzuna_jobs() -> tuple[list[dict], dict]:
    if not (ADZUNA_APP_ID and ADZUNA_APP_KEY):
        return [], {"source": "Adzuna", "status": "skipped", "fetched": 0, "matched": 0, "note": "missing ADZUNA keys"}
    found, fetched, errors = [], 0, []
    searches = [
        ("react", "Hyderabad"),
        ("react", "Bangalore"),
        ("react", "Pune"),
        ("frontend", "Hyderabad"),
        ("frontend", "Bangalore"),
        ("react", ""),
    ]
    for keyword, city in searches:
        url = "https://api.adzuna.com/v1/api/jobs/in/search/1"
        params = {
            "app_id": ADZUNA_APP_ID,
            "app_key": ADZUNA_APP_KEY,
            "results_per_page": 20,
            "what": keyword,
            "max_days_old": MAX_JOB_AGE_DAYS,
            "sort_by": "date",
        }
        if city:
            params["where"] = city
        try:
            resp = requests.get(url, params=params, timeout=15)
            if resp.status_code != 200:
                errors.append(f"HTTP {resp.status_code}")
                if resp.status_code in (401, 403, 429):
                    break
                continue
            jobs = resp.json().get("results", [])
            fetched += len(jobs)
            for job in jobs:
                dt = parse_date(job.get("created"))
                if not is_recent(dt, allow_missing=True):
                    continue
                title = job.get("title", "")
                location = job.get("location", {}).get("display_name") or city or "India"
                link = job.get("redirect_url", "")
                company = job.get("company", {}).get("display_name", "Unknown")
                raw_desc = job.get("description", "")
                if link and is_match(title, location, clean_html(raw_desc)):
                    found.append(make_job(str(job.get("id", link)), company, title, location, link, "Adzuna", raw_desc, dt))
        except requests.RequestException as exc:
            errors.append(type(exc).__name__)
    return found, {
        "source": "Adzuna",
        "status": "error" if (errors and fetched == 0) else "ok",
        "fetched": fetched,
        "matched": len(found),
        "note": "; ".join(sorted(set(errors))),
    }


def fetch_jooble_jobs() -> tuple[list[dict], dict]:
    if not JOOBLE_API_KEY:
        return [], {"source": "Jooble", "status": "skipped", "fetched": 0, "matched": 0, "note": "missing JOOBLE_API_KEY"}
    found, fetched, errors = [], 0, []
    url = f"https://in.jooble.org/api/{JOOBLE_API_KEY}"
    cutoff_date = (datetime.now(timezone.utc) - timedelta(days=MAX_JOB_AGE_DAYS)).strftime("%Y-%m-%d")
    searches = [
        ("react", "Hyderabad"),
        ("react", "Bangalore"),
        ("react", "Pune"),
        ("react", "Remote"),
        ("frontend", "Hyderabad"),
        ("frontend", "India"),
    ]
    for keywords, city in searches:
        try:
            resp = requests.post(
                url,
                json={
                    "keywords": keywords,
                    "location": city,
                    "datecreatedfrom": cutoff_date,
                },
                timeout=15,
            )
            if resp.status_code != 200:
                errors.append(f"HTTP {resp.status_code}")
                if resp.status_code in (401, 403, 429):
                    break
                continue
            jobs = resp.json().get("jobs", [])
            fetched += len(jobs)
            for job in jobs:
                dt = parse_date(job.get("updated"))
                if not is_recent(dt, allow_missing=True):
                    continue
                title = job.get("title", "")
                location = job.get("location") or city
                link = job.get("link", "")
                company = job.get("company") or "Unknown"
                raw_desc = job.get("snippet", "")
                if link and is_match(title, location, clean_html(raw_desc)):
                    found.append(make_job(str(job.get("id", link)), company, title, location, link, "Jooble", raw_desc, dt))
        except requests.RequestException as exc:
            errors.append(type(exc).__name__)
    return found, {
        "source": "Jooble",
        "status": "error" if (errors and fetched == 0) else "ok",
        "fetched": fetched,
        "matched": len(found),
        "note": "; ".join(sorted(set(errors))),
    }


# --- CSV TRACKER (AUTO-MIGRATES OLD HEADERS) ---

def ensure_tracker_schema(tracker_path: str) -> set:
    existing_urls = set()
    if not os.path.exists(tracker_path):
        return existing_urls

    try:
        with open(tracker_path, "r", encoding="utf-8", newline="") as f:
            reader = csv.DictReader(f)
            fieldnames = reader.fieldnames or []
            rows = list(reader)
    except OSError:
        return existing_urls

    for row in rows:
        u = (row.get("URL") or "").strip()
        if u:
            existing_urls.add(normalize_id(u))

    if fieldnames != TRACKER_COLUMNS:
        with open(tracker_path, "w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=TRACKER_COLUMNS)
            writer.writeheader()
            for row in rows:
                writer.writerow({col: row.get(col, "") for col in TRACKER_COLUMNS})

    return existing_urls


def append_to_tracker(jobs: list[dict], tracker_path: str = TRACKER_FILE) -> int:
    if not jobs:
        return 0
    file_exists = os.path.exists(tracker_path)
    existing_urls = ensure_tracker_schema(tracker_path)

    now_ist = datetime.now(IST).strftime("%Y-%m-%d %H:%M IST")
    added = 0
    with open(tracker_path, "a", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=TRACKER_COLUMNS)
        if not file_exists:
            writer.writeheader()
        for job in jobs:
            norm_url = normalize_id(job["url"])
            if norm_url in existing_urls:
                continue
            existing_urls.add(norm_url)
            writer.writerow({
                "Date Found": now_ist,
                "Posted Age": job.get("posted_age", ""),
                "Hot": "YES" if job.get("is_hot") else "No",
                "Company": job["company"].replace("\n", " "),
                "Role": job["title"].replace("\n", " "),
                "Role Type": job.get("role_type", "Frontend / React"),
                "Location": job["location"].replace("\n", " "),
                "Source": job["source"],
                "Score": f"{job['score']}/10",
                "YOE Mentioned": job.get("yoe_mentioned", "Not listed"),
                "Matched Skills": ", ".join(job.get("matched_skills", [])),
                "Missing Keywords": ", ".join(job.get("missing_keywords", [])),
                "URL": job["url"],
                "Direct Email": job.get("direct_email", ""),
                "Status": "New",
            })
            added += 1
    return added


# --- TELEGRAM DELIVERY ---

def format_job_entry(job: dict) -> str:
    tag = "[HOT] " if job.get("is_hot") else ""
    lines = [
        f"{tag}{job['title']} — {job['company']}",
        f"  Track: {job.get('role_type', 'Frontend / React')} | {job['location']} | {job['source']} | Posted: {job['posted_age']}",
        f"  Fit: {job['score']}/10 | Exp: {job.get('yoe_mentioned', 'Not listed')}",
    ]
    if job.get("matched_skills"):
        lines.append(f"  Matched: {', '.join(job['matched_skills'])}")
    if job.get("reason"):
        lines.append(f"  Why: {job['reason']}")
    if job.get("missing_keywords"):
        lines.append(f"  Gaps: {', '.join(job['missing_keywords'])}")
    if job.get("direct_email"):
        lines.append(f"  Direct Email: {job['direct_email']}")
    if job.get("outreach_note"):
        lines.append(f"  DM/Email Draft: {job['outreach_note']}")
    lines.append(f"  Apply: {job['url']}")
    return "\n".join(lines)


def build_telegram_chunks(jobs: list[dict], source_warning: str = "") -> list[str]:
    hot_count = sum(1 for j in jobs if j.get("is_hot"))
    header = f"Fresh React/Frontend Jobs ({len(jobs)} total, {hot_count} HOT | last {MAX_JOB_AGE_DAYS}d):"
    chunks = []
    current = [header]
    current_len = len(header)

    for job in jobs:
        entry = format_job_entry(job)
        if current_len + len(entry) + 2 > 3600:
            chunks.append("\n\n".join(current))
            current = [entry]
            current_len = len(entry)
        else:
            current.append(entry)
            current_len += len(entry) + 2

    if source_warning:
        if current_len + len(source_warning) + 2 > 3600:
            chunks.append("\n\n".join(current))
            current = [source_warning]
        else:
            current.append(source_warning)

    if current:
        chunks.append("\n\n".join(current))
    return chunks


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
    print("Telegram response:", resp.status_code, resp.text[:300])
    resp.raise_for_status()


def main() -> None:
    seen = load_seen()
    fetchers = [
        fetch_jsearch_jobs,
        fetch_adzuna_jobs,
        fetch_jooble_jobs,
        fetch_greenhouse_jobs,
        fetch_lever_jobs,
        fetch_ashby_jobs,
        fetch_smartrecruiters_jobs,
        fetch_jobicy_jobs,
        fetch_remotive_jobs,
        fetch_remoteok_jobs,
        fetch_wwr_jobs,
        fetch_themuse_jobs,
    ]

    all_jobs = []
    health_report = []
    api_warnings = []

    for fn in fetchers:
        jobs, info = fn()
        all_jobs.extend(jobs)
        health_report.append(info)
        if info["status"] == "error" and info["source"] in {"JSearch", "Adzuna", "Jooble"}:
            api_warnings.append(f"{info['source']} ({info['note']})")

    # Cross-source deduplication (ID + normalized company/title fingerprint)
    candidates = []
    batch_ids = set()
    batch_fps = set()
    dup_count = 0

    for job in all_jobs:
        jid = job["id"]
        fp = job["fingerprint"]
        if jid in seen or jid in batch_ids or (fp and (fp in seen or fp in batch_fps)):
            dup_count += 1
            continue
        candidates.append(job)
        batch_ids.add(jid)
        if fp:
            batch_fps.add(fp)

    # Sort newest-first BEFORE slicing candidates[:MAX_GEMINI_EVAL]
    candidates.sort(key=lambda j: (j["posted_ts"] > 0, j["posted_ts"]), reverse=True)
    to_evaluate = candidates[:MAX_GEMINI_EVAL]

    gemini_stats = {"evaluated": 0, "skipped": 0, "errors": 0, "last_error": "", "models_used": {}}
    matched_jobs = []

    for idx, job in enumerate(to_evaluate):
        eval_res = evaluate_job_with_gemini(job, gemini_stats)

        # Only mark as seen if Gemini actually evaluated it (failed checks retry on next run)
        if eval_res.get("eval_ok"):
            seen.add(job["id"])
            if job["fingerprint"]:
                seen.add(job["fingerprint"])

        job.update(eval_res)
        if eval_res.get("eval_ok") and job["score"] >= MIN_FIT_SCORE:
            job["is_hot"] = is_hot_job(job)
            matched_jobs.append(job)

        if GEMINI_API_KEY and idx < len(to_evaluate) - 1:
            time.sleep(GEMINI_DELAY_SEC)

    if gemini_stats["errors"]:
        api_warnings.append(
            f"Gemini deferred {gemini_stats['errors']} job(s) to next run ({gemini_stats['last_error']})"
        )

    # Sort highest score first, then newest first
    matched_jobs.sort(key=lambda j: (-j["score"], -(j["posted_ts"] or 0)))

    # Print per-source health summary for GitHub Actions logs
    print("\n=== SOURCE HEALTH SUMMARY ===")
    for h in health_report:
        extra = f" | {h['note']}" if h.get("note") else ""
        print(f"{h['source']:<16} {h['status']:<8} fetched={h['fetched']:<4} matched={h['matched']:<3}{extra}")
    print(f"Duplicates skipped (seen + cross-source): {dup_count}")
    print(f"Unseen candidates: {len(candidates)} (evaluated: {len(to_evaluate)}, deferred: {max(0, len(candidates) - len(to_evaluate))})")
    print(f"Gemini models={GEMINI_MODELS}: {gemini_stats}")
    print("=============================\n")

    warning_line = f"Source note: {', '.join(api_warnings)}" if api_warnings else ""

    if not matched_jobs:
        save_seen(seen)
        msg = f"Daily check complete — 0 fresh React/Frontend jobs (last {MAX_JOB_AGE_DAYS}d)."
        if warning_line:
            msg += f"\n{warning_line}"
        send_telegram(msg)
        print("No fresh matching frontend jobs found today.")
        return

    to_send = matched_jobs[:MAX_TELEGRAM_JOBS]
    added_rows = append_to_tracker(to_send)
    print(f"Logged {added_rows} new rows to {TRACKER_FILE}.")

    for chunk in build_telegram_chunks(to_send, source_warning=warning_line):
        send_telegram(chunk)

    save_seen(seen)
    print(f"Sent {len(to_send)} fresh React/Frontend jobs to Telegram.")


if __name__ == "__main__":
    main()
