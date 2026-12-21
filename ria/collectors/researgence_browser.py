"""Researgence daily check by signing in with Playwright (mode: "browser").

Researgence has no public API and no export of the full profile, so the agent signs in on the normal
login page with the researcher's own username and password (GitHub Secrets RESEARGENCE_USERNAME /
RESEARGENCE_PASSWORD), opens the researcher's profile page and keeps the publication and patent
lists that the page itself loads - exactly what the researcher sees when browsing.
Use only with your institution's approval of automated login.

Never bypasses CAPTCHA or OTP: if either appears, the run stops for Researgence and is reported as
"reauthorization required". Credentials come from environment variables only and are never logged.
"""
import os
import re
from urllib.parse import parse_qs, urlparse

from ..config import secret
from .base import AuthError

PUBS_API = "/prod/api/Researcher/GetResearcherPublicationsWithIncentive"
PATENTS_API = "/prod/api/Patent/GetResearcherPatents"
TIMEOUT_MS = 60_000

SEL_PASSWORD = "input[type='password']"
SEL_USERNAME = ("input[type='email'], input[type='text'], input[name*='user' i], "
                "input[name*='email' i], input:not([type])")
SEL_SUBMIT = ("button[type='submit'], input[type='submit'], button:has-text('Login'), "
              "button:has-text('Log in'), button:has-text('Sign in')")
SEL_CAPTCHA = "iframe[src*='captcha'], iframe[title*='reCAPTCHA' i], .g-recaptcha, .h-captcha"
TEXT_OTP = re.compile(r"\bOTP\b|one[- ]time password|verification code", re.I)


def _visible_first(page, selector):
    loc = page.locator(selector)
    for i in range(min(loc.count(), 10)):
        if loc.nth(i).is_visible():
            return loc.nth(i)
    return None


def _blocked(page):
    """True when a CAPTCHA or OTP step is on screen (never bypassed)."""
    return page.locator(SEL_CAPTCHA).count() > 0 or page.get_by_text(TEXT_OTP).count() > 0


def _password_box(page):
    return _visible_first(page, SEL_PASSWORD) or _visible_first(page, "input[placeholder*='password' i]")


def _username_box(page):
    for sel in ("input[placeholder*='user' i]", "input[formcontrolname*='user' i]", SEL_USERNAME):
        box = _visible_first(page, sel)
        if box is not None:
            return box
    return None


def _signed_in(page):
    try:
        return bool(page.evaluate("() => !!localStorage.getItem('token')"))
    except Exception:  # noqa: BLE001
        return False


def where(page):
    """Short, non-secret description of the current page for error messages."""
    try:
        text = " ".join(page.inner_text("body", timeout=5_000).split())[:160]
    except Exception:  # noqa: BLE001
        text = ""
    return f"page {urlparse(page.url).path or '/'} ({text!r})"


def _login(page, base):
    """Sign in on Researgence's login page (/auth/login). Raises AuthError when sign-in is not possible."""
    page.goto(base + "/auth/login", wait_until="domcontentloaded", timeout=TIMEOUT_MS)
    # the login form is drawn by the page's script a moment after loading: wait for it
    try:
        page.wait_for_selector(f"{SEL_PASSWORD}, input[placeholder*='password' i]", state="visible",
                               timeout=30_000)
    except Exception:  # noqa: BLE001
        if _signed_in(page):
            return
        if _blocked(page):
            raise AuthError("Reauthorization required: CAPTCHA/OTP shown on the login page - user action needed")
        raise AuthError(f"Researgence login form did not appear: {where(page)}")
    user, pwd = secret("RESEARGENCE_USERNAME"), secret("RESEARGENCE_PASSWORD")
    if not (user and pwd):
        raise AuthError("Reauthorization required: RESEARGENCE_USERNAME / RESEARGENCE_PASSWORD not set")
    if _blocked(page):
        raise AuthError("Reauthorization required: CAPTCHA/OTP shown on the login page - user action needed")
    pwd_box, user_box = _password_box(page), _username_box(page)
    if user_box is None or pwd_box is None:
        raise AuthError(f"Login page changed: username/password box not found on {where(page)}")
    user_box.fill(user)
    pwd_box.fill(pwd)
    btn = _visible_first(page, SEL_SUBMIT)
    if btn is not None:
        try:
            btn.click(timeout=10_000)   # the Login button is enabled once both boxes are filled
        except Exception:  # noqa: BLE001
            pwd_box.press("Enter")
    else:
        pwd_box.press("Enter")
    try:
        page.wait_for_function("() => !!localStorage.getItem('token')", timeout=TIMEOUT_MS)
    except Exception:  # noqa: BLE001 - work out why sign-in did not finish
        if _blocked(page):
            raise AuthError("Reauthorization required: CAPTCHA/OTP shown after login - user action needed")
        if _password_box(page) is not None:
            raise AuthError("Researgence login rejected: check RESEARGENCE_USERNAME / RESEARGENCE_PASSWORD")
        raise AuthError(f"Researgence login did not finish: {where(page)}")
    page.wait_for_load_state("networkidle", timeout=TIMEOUT_MS)


def fetch_profile(cfg):
    """Return (publications_json, patents_json) as the profile page loads them."""
    from playwright.sync_api import sync_playwright

    rg = cfg["researgence"]
    base = rg.get("portal_url", "https://researgence.ai").rstrip("/")
    profile_id = str(rg.get("profile_id") or "").strip()
    if not profile_id:
        raise RuntimeError("researgence.profile_id is not set in config.yaml")
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, executable_path=os.environ.get("RIA_CHROME") or None)
        try:
            page = browser.new_context().new_page()
            _login(page, base)
            # 1) the profile page loads the full publication list
            try:
                with page.expect_response(lambda r: PUBS_API in r.url and r.request.method == "GET",
                                          timeout=TIMEOUT_MS) as resp:
                    page.goto(f"{base}/facultyProfiles/{profile_id}", wait_until="domcontentloaded",
                              timeout=TIMEOUT_MS)
                r = resp.value
            except Exception as e:  # noqa: BLE001
                if "Timeout" not in type(e).__name__:
                    raise
                if _password_box(page) is not None:
                    raise AuthError("Researgence sent the agent back to the login page")
                raise RuntimeError(f"profile page did not load the publication list: {where(page)}")
            if r.status in (401, 403):
                raise AuthError(f"Researgence refused the profile data (HTTP {r.status})")
            pubs = r.json()
            page.wait_for_load_state("networkidle", timeout=TIMEOUT_MS)
            # 2) the profile's "Patents" tab loads the full patent list
            patents = None
            try:
                with page.expect_response(lambda r: PATENTS_API in r.url, timeout=20_000) as presp:
                    tab = page.locator("a:has-text('Patents')")
                    clicked = False
                    for i in range(tab.count()):   # the tab beside the count ("30 Patents"), not the menu link
                        el = tab.nth(i)
                        near = el.evaluate("e => (e.parentElement && e.parentElement.innerText) || ''")
                        if el.is_visible() and re.search(r"\d+\s*Patents", near):
                            el.click()
                            clicked = True
                            break
                    if not clicked:
                        raise RuntimeError("no Patents tab")
                patents = presp.value.json()
            except Exception:  # noqa: BLE001 - fall back to the same request the tab makes
                q = parse_qs(urlparse(r.url).query)
                uni, uid = q.get("universityId", [""])[0], q.get("userId", [profile_id])[0]
                login_uid = q.get("loginUserId", [uid])[0]
                role = q.get("LoginUserRoleId", ["2"])[0]
                url = (f"{PATENTS_API}?universityId={uni}&userId={uid}&loginUserId={login_uid}"
                       f"&LoginUserRoleId={role}")
                patents = page.evaluate("async (u) => { const r = await fetch(u); "
                                        "if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); }", url)
            return pubs, patents
        finally:
            browser.close()
