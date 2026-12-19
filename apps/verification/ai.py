"""Local, deterministic content checks + optional external AI analysis.

Local checks are always run and honestly labelled. External AI is only used when
AI_ANALYSIS_PROVIDER=openai and OPENAI_API_KEY are configured; otherwise
ai_status stays 'not_configured' — no AI score is ever fabricated.
"""
import json
import logging
import os
import urllib.error
import urllib.request
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

PLATFORM_DOMAINS = {
    "tiktok": ("tiktok.com",),
    "instagram": ("instagram.com",),
    "youtube": ("youtube.com", "youtu.be"),
    "x": ("x.com", "twitter.com"),
}

DISCLOSURE_MARKERS = ("#ad", "#sponsored", "paid partnership", "sponsored", "#partner", "advertisement")


def _check(name, result, detail):
    return {"name": name, "result": result, "detail": detail}


def platform_domain_matches(url, platform):
    if not url or not platform:
        return None
    domains = PLATFORM_DOMAINS.get(platform.lower())
    if not domains:
        return None
    host = (urlparse(url).hostname or "").lower()
    return any(host == d or host.endswith("." + d) for d in domains)


def run_local_checks(submission):
    checks = []
    campaign = submission.campaign
    text = f"{submission.caption or ''} {submission.description or ''}".lower()
    if submission.url:
        checks.append(_check("url_present", "pass", "Published URL supplied."))
        match = platform_domain_matches(submission.url, submission.platform or submission.deliverable.platform)
        if match is True:
            checks.append(_check("platform_domain_match", "pass", "URL domain matches declared platform."))
        elif match is False:
            checks.append(_check("platform_domain_match", "fail", "URL domain does not match declared platform."))
        else:
            checks.append(_check("platform_domain_match", "warn", "Platform not recognised for domain matching."))
    elif submission.uploaded_file or submission.file_reference:
        checks.append(_check("url_present", "warn", "File reference supplied instead of a published URL; external reach cannot be checked locally."))
    else:
        checks.append(_check("url_present", "fail", "No URL or file reference supplied."))
    checks.append(_check("caption_present", "pass" if (submission.caption or "").strip() else "warn", "Caption/description present." if (submission.caption or "").strip() else "No caption supplied."))
    if any(m in text for m in DISCLOSURE_MARKERS):
        checks.append(_check("ad_disclosure", "pass", "Disclosure marker found in caption."))
    else:
        checks.append(_check("ad_disclosure", "warn", "No #ad / sponsored disclosure marker found in caption."))
    # Prohibited-content keywords taken from the campaign's own rules
    prohibited = (campaign.prohibited_content or "").lower()
    hits = []
    for line in prohibited.replace(";", "\n").splitlines():
        kw = line.strip(" -•\t").strip()
        if len(kw) >= 4 and kw in text:
            hits.append(kw)
    checks.append(_check("prohibited_content_keywords", "fail" if hits else "pass", ("Matched prohibited terms: " + ", ".join(hits[:5])) if hits else "No prohibited-content terms from campaign rules matched the caption."))
    # Duplicate URL (same published URL submitted more than once)
    if submission.url:
        dupes = submission.__class__.objects.filter(url=submission.url).exclude(pk=submission.pk).count()
        checks.append(_check("duplicate_url", "fail" if dupes else "pass", f"{dupes} other submission(s) use the same URL." if dupes else "URL not reused by other submissions."))
    return checks


def analyze_with_openai(text):
    """Real OpenAI call when configured. Returns (status, findings). Never fabricates on failure."""
    api_key = os.environ.get("OPENAI_API_KEY", "")
    model = os.environ.get("AI_MODEL", "gpt-4o-mini")
    if not api_key or os.environ.get("AI_ANALYSIS_PROVIDER", "").lower() != "openai":
        return "not_configured", {}
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": "You assess creator ad content for brand-safety and disclosure issues. Return JSON only: {\"risk\": \"low|medium|high\", \"flags\": [\"...\"], \"summary\": \"...\"}"},
            {"role": "user", "content": text[:4000]},
        ],
        "response_format": {"type": "json_object"},
    }
    req = urllib.request.Request("https://api.openai.com/v1/chat/completions", data=json.dumps(payload).encode(), headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode())
        content = data["choices"][0]["message"]["content"]
        findings = json.loads(content)
        return "completed", findings if isinstance(findings, dict) else {"raw": findings}
    except Exception as exc:
        logger.warning("AI analysis failed: %s", exc)
        return "failed", {"error": str(exc)[:300]}
