"""All LinkedIn selectors, URLs and text signals for session checks live here."""

LINKEDIN_FEED_URL = "https://www.linkedin.com/feed/"
LINKEDIN_LOGIN_URL = "https://www.linkedin.com/login"

# A login form on the page means we are NOT logged in.
LOGIN_FORM = "form.login__form, input#username, input[name='session_key']"

# URL path fragments
LOGGED_IN_PATH_PREFIXES = ("/feed",)
LOGIN_PATH_FRAGMENTS = ("/login", "/uas/login", "/authwall", "/signup")
CHALLENGE_PATH_FRAGMENTS = ("/checkpoint", "/challenge", "/restricted", "/uas/consumer-captcha")

# Lower-cased body-text phrases that indicate a human verification step
CHALLENGE_TEXT = (
    "let's do a quick security check",
    "security verification",
    "verify you're a human",
    "verify you are a human",
    "are you a robot",
    "captcha",
    "too many requests",
    "unusual activity",
    "we've restricted your account",
    "your account has been restricted",
)


# ---------------------------------------------------------------------------------------
# M1: Jobs tracker (Saved tab) and job detail page.
# NOTE: written without access to the live DOM. Anchors that are stable by design (job-view
# links, tab roles, visible button text) are preferred over CSS class names. If a live run
# misses, run `agent snapshot saved` / `agent snapshot job --job-id N` and send the output.
# ---------------------------------------------------------------------------------------
LINKEDIN_TRACKER_URL = "https://www.linkedin.com/jobs-tracker/"
LINKEDIN_JOB_URL = "https://www.linkedin.com/jobs/view/{job_id}/"

# Pages on which a logged-in session is expected (used by classify_session)
TRACKER_OK_PATH_PREFIXES = ("/jobs-tracker", "/jobs")

# Job id from a job link: /jobs/view/123456789/, /jobs/view/some-title-at-x-123456789/,
# or ?currentJobId=123456789
JOB_ID_FROM_HREF = r"/jobs/view/(?:[^/?#]*?-)?(\d{6,})(?:[/?#]|$)|[?&]currentJobId=(\d{6,})"

# Elements that may be a tracker tab (text like "Saved · 102"). Active-state attributes are
# read in TABS_JS.
TAB_CANDIDATES = (
    "[role='tab'], [role='tablist'] a, [role='tablist'] button, nav a, nav button, a, button"
)
SAVED_TAB_TEXT = r"^\s*Saved\W*\d"  # needs the count, so a card's "Saved" button never matches

# "Show more" / "Next" controls (matched by accessible name, case-insensitive)
MORE_BUTTON_NAME = r"^\s*(show|see|load|view)\s+more\b"
NEXT_BUTTON_NAME = r"^\s*(next|view next page)\b|^\s*next page"
NEXT_CSS = (
    "button[aria-label^='Next' i], a[aria-label^='Next' i], button[aria-label*='next page' i]"
)

# Job-detail apply controls. Easy Apply is recognised and NEVER clicked (decision D-04).
APPLY_BUTTON_NAME = r"^\s*(Easy Apply|Apply)\b"
APPLY_CSS = (
    "button.jobs-apply-button, a.jobs-apply-button, "
    "button[aria-label*='Apply' i], a[aria-label*='Apply' i]"
)

# Text patterns on the detail page
ALREADY_APPLIED_TEXT = (
    r"see application status",
    r"\bapplied\s+\d+\s+(second|minute|hour|day|week|month|year)s?\s+ago",
)
CLOSED_TEXT = (
    r"no longer accepting",
    r"not (currently )?accepting (new )?applications",
    r"this job is no longer available",
    r"no longer available",
    r"applications? (is|are|has|have) (now )?closed",
    r"position (has been|is) filled",
)

# "Did you apply?" follow-up dialog. The agent never answers it in M1: it dismisses with Escape.
DID_YOU_APPLY_TEXT = r"did you apply"
