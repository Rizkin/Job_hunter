"""Playwright form filling for Greenhouse, Lever and Ashby application forms.

Safety:
- `SubmitGuard.click_submit` is the ONLY code that clicks a submit button. It refuses in
  dry_run, and in supervised mode without an explicit human approval.
- In dry_run the page additionally gets a script that cancels every form submit, and all
  non-GET network requests are aborted, so nothing can leave the machine.
- A visible captcha, a login wall or a verification-code field stops the attempt and
  sends the job to the human queue. No solving, no stealth, no fingerprint tricks.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from jobhunter.apply.answers import Answer, FieldInfo, Resolver
from jobhunter.config import JHError
from jobhunter.logging import get_logger

log = get_logger("apply")


class DryRunViolation(JHError):
    """Raised if anything tries to submit when the mode does not allow it."""


# Captcha widgets that are actually shown to the user (invisible scoring scripts alone
# don't block filling; a challenge that appears on submit stops the attempt).
CAPTCHA_SELECTORS = [
    "iframe[src*='recaptcha/api2/anchor']", "iframe[src*='recaptcha/api2/bframe']",
    "iframe[src*='recaptcha/enterprise/anchor']", "iframe[src*='hcaptcha.com']",
    "iframe[src*='challenges.cloudflare.com']", ".g-recaptcha", ".h-captcha", ".cf-turnstile",
    "[data-captcha]", "#captcha",
]
LOGIN_TEXT = re.compile(r"(sign|log) ?in to (apply|continue)|create an account to apply", re.I)
VERIFY_TEXT = re.compile(r"verification code|one[- ]time (pass)?code|\botp\b|security code|"
                         r"verify your email", re.I)

FIELD_SCAN_JS = r"""
() => {
  const out = [];
  const els = Array.from(document.querySelectorAll('input, select, textarea'));
  const seenRadio = new Set();
  let idx = 0;
  const visible = (el) => {
    if (el.type === 'file') return true;
    const s = window.getComputedStyle(el);
    const r = el.getBoundingClientRect();
    return s.display !== 'none' && s.visibility !== 'hidden' && (r.width > 0 || r.height > 0);
  };
  const labelOf = (el) => {
    if (el.type === 'radio') {
      const fs = el.closest('fieldset');
      const lg = fs && fs.querySelector('legend');
      if (lg && lg.innerText.trim()) return lg.innerText.trim();
      const grp = el.closest('[role=radiogroup]');
      if (grp && grp.getAttribute('aria-label')) return grp.getAttribute('aria-label');
    }
    if (el.id) {
      const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
      if (l && l.innerText.trim()) return l.innerText.trim();
    }
    if (el.getAttribute('aria-label')) return el.getAttribute('aria-label');
    const lb = el.getAttribute('aria-labelledby');
    if (lb) {
      const t = lb.split(' ').map(i => (document.getElementById(i) || {}).innerText || '').join(' ');
      if (t.trim()) return t.trim();
    }
    const wrap = el.closest('label');
    if (wrap && wrap.innerText.trim()) return wrap.innerText.trim();
    const fs = el.closest('fieldset');
    if (fs && (el.type === 'radio' || el.type === 'checkbox')) {
      const lg = fs.querySelector('legend');
      if (lg && el.type === 'radio') return lg.innerText.trim();
    }
    let node = el.parentElement;
    for (let i = 0; i < 4 && node; i++, node = node.parentElement) {
      const cand = node.querySelector('label, .application-label, .field-label, legend, .text');
      if (cand && cand.innerText.trim() && !cand.contains(el)) return cand.innerText.trim();
    }
    return el.getAttribute('placeholder') || el.name || '';
  };
  for (const el of els) {
    const type = (el.type || el.tagName).toLowerCase();
    if (['hidden', 'submit', 'button', 'reset', 'image', 'search'].includes(type)) continue;
    if (!visible(el)) continue;
    if (type === 'radio') {
      if (seenRadio.has(el.name)) continue;
      seenRadio.add(el.name);
      const group = Array.from(document.querySelectorAll(`input[type=radio][name="${CSS.escape(el.name)}"]`));
      const opts = group.map(g => {
        const l = g.id && document.querySelector(`label[for="${CSS.escape(g.id)}"]`);
        return (l && l.innerText.trim()) || (g.closest('label') && g.closest('label').innerText.trim()) || g.value;
      });
      group.forEach(g => g.setAttribute('data-jh-idx', String(idx)));
      out.push({idx, tag: 'input', type: 'radio', name: el.name, label: labelOf(el),
                required: group.some(g => g.required), options: opts, value: ''});
      idx++; continue;
    }
    el.setAttribute('data-jh-idx', String(idx));
    const options = el.tagName === 'SELECT' ? Array.from(el.options).map(o => o.text.trim()) : [];
    const req = el.required || el.getAttribute('aria-required') === 'true';
    out.push({idx, tag: el.tagName.toLowerCase(), type, name: el.name || '', label: labelOf(el),
              required: !!req, options, value: el.value || ''});
    idx++;
  }
  return out;
}
"""

BLOCK_SUBMIT_JS = """
(() => {
  const stop = (e) => { e.preventDefault(); e.stopImmediatePropagation(); window.__jhBlocked = (window.__jhBlocked||0)+1; };
  window.addEventListener('submit', stop, true);
  HTMLFormElement.prototype.submit = function() { window.__jhBlocked = (window.__jhBlocked||0)+1; };
  HTMLFormElement.prototype.requestSubmit = function() { window.__jhBlocked = (window.__jhBlocked||0)+1; };
})();
"""


@dataclass
class AdapterSpec:
    name: str
    submit_selector: str
    success_pattern: str
    form_selector: str = "form"
    open_form_selector: str | None = None   # e.g. an "Apply" button that reveals the form


ADAPTERS: dict[str, AdapterSpec] = {
    "greenhouse": AdapterSpec(
        "greenhouse",
        "#submit_app, button[type=submit]:has-text('Submit'), input[type=submit]",
        r"thank you for applying|application (has been )?(submitted|received)",
        open_form_selector="button:has-text('Apply'), a:has-text('Apply for this job')",
    ),
    "lever": AdapterSpec(
        "lever",
        "#btn-submit, button[type=submit]:has-text('Submit')",
        r"application submitted|thanks for applying|thank you for applying",
    ),
    "ashby": AdapterSpec(
        "ashby",
        "button:has-text('Submit Application'), button[type=submit]",
        r"thanks for applying|application (was )?(submitted|received)|thank you",
        open_form_selector="a:has-text('Application'), button:has-text('Apply')",
    ),
}


@dataclass
class FillResult:
    filled: list[dict[str, Any]] = field(default_factory=list)
    unknown_required: list[str] = field(default_factory=list)
    unknown_optional: list[str] = field(default_factory=list)
    low_confidence: list[str] = field(default_factory=list)
    blockers: list[str] = field(default_factory=list)
    screenshots: list[str] = field(default_factory=list)
    # fields the app could not answer with confidence (unknown required + optional + low
    # confidence); stored on the application so the answers seat can draft them
    unknown_fields: list[FieldInfo] = field(default_factory=list)

    @property
    def needs_human(self) -> bool:
        return bool(self.blockers or self.unknown_required or self.low_confidence)

    def reasons(self) -> list[str]:
        out = list(self.blockers)
        if self.unknown_required:
            out.append("unknown required fields: " + "; ".join(self.unknown_required[:6]))
        if self.low_confidence:
            out.append("low-confidence answers: " + "; ".join(self.low_confidence[:4]))
        return out


class SubmitGuard:
    """The single gate in front of every submit click."""

    def __init__(self, mode: str) -> None:
        if mode not in ("dry_run", "supervised", "auto"):
            raise DryRunViolation(f"unknown mode {mode!r}")
        self.mode = mode
        self.approved = False
        self.clicked = 0

    def approve(self) -> None:
        if self.mode == "dry_run":
            raise DryRunViolation("dry_run can never be approved for submission")
        self.approved = True

    def click_submit(self, page, spec: AdapterSpec) -> None:
        if self.mode == "dry_run":
            raise DryRunViolation("dry_run never clicks submit")
        if self.mode == "supervised" and not self.approved:
            raise DryRunViolation("supervised mode needs an explicit human approval first")
        button = page.locator(spec.submit_selector).first
        button.click()
        self.clicked += 1


def detect_blockers(page) -> list[str]:
    found = []
    for sel in CAPTCHA_SELECTORS:
        loc = page.locator(sel)
        if loc.count() and loc.first.is_visible():
            found.append(f"captcha ({sel})")
            break
    body = page.locator("body").inner_text(timeout=5000) if page.locator("body").count() else ""
    if page.locator("input[type=password]:visible").count() or LOGIN_TEXT.search(body):
        found.append("login required")
    if VERIFY_TEXT.search(body):
        found.append("verification code requested")
    return found


def scan_fields(page) -> list[FieldInfo]:
    return [FieldInfo(**f) for f in page.evaluate(FIELD_SCAN_JS)]


class Artifacts:
    def __init__(self, root: Path) -> None:
        self.root = root
        root.mkdir(parents=True, exist_ok=True)
        self.n = 0

    def shot(self, page, name: str) -> str:
        self.n += 1
        path = self.root / f"step-{self.n:02d}-{name}.png"
        page.screenshot(path=str(path), full_page=True)
        log.debug("screenshot %s", path)
        return str(path)


def artifacts_for(base: Path, job_id: int) -> Artifacts:
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    return Artifacts(base / str(job_id) / stamp)


def fill_form(page, spec: AdapterSpec, resolver: Resolver, arts: Artifacts,
              confidence_threshold: float) -> FillResult:
    result = FillResult()
    result.blockers = detect_blockers(page)
    result.screenshots.append(arts.shot(page, "loaded"))
    if result.blockers:
        return result
    if spec.open_form_selector and not page.locator("form input:visible").count():
        opener = page.locator(spec.open_form_selector).first
        if opener.count():
            opener.click()
            page.wait_for_timeout(500)
    for f in scan_fields(page):
        answer: Answer | None = resolver.resolve(f)
        label = f.label or f.name or f"field {f.idx}"
        if answer is None:
            (result.unknown_required if f.required else result.unknown_optional).append(label)
            result.unknown_fields.append(f)
            continue
        if answer.confidence < confidence_threshold:
            result.low_confidence.append(f"{label} ({answer.confidence:.2f})")
            result.unknown_fields.append(f)
            if f.required:
                continue
        loc = page.locator(f"[data-jh-idx='{f.idx}']")
        try:
            if f.type == "file":
                loc.first.set_input_files(str(answer.value))
            elif f.type == "checkbox":
                if answer.value:
                    loc.first.check()
            elif f.type == "radio":
                group = page.locator(f"input[type=radio][data-jh-idx='{f.idx}']")
                for i in range(group.count()):
                    item = group.nth(i)
                    item_label = item.evaluate(
                        "(g) => { const l = g.id && document.querySelector(`label[for=\"${g.id}\"]`);"
                        " return (l && l.innerText.trim()) || (g.closest('label') &&"
                        " g.closest('label').innerText.trim()) || g.value; }")
                    if item_label.strip() == str(answer.value).strip():
                        item.check()
                        break
            elif f.tag == "select":
                loc.first.select_option(label=str(answer.value))
            else:
                loc.first.fill(str(answer.value))
        except Exception as exc:  # noqa: BLE001
            result.unknown_required.append(f"{label} (could not fill: {exc})")
            continue
        shown = "<resume file>" if f.type == "file" else str(answer.value)[:80]
        result.filled.append({"label": label, "value": shown, "source": answer.source,
                              "confidence": answer.confidence})
    result.screenshots.append(arts.shot(page, "filled"))
    return result


def snapshot_values(page) -> dict[str, str]:
    return page.evaluate("""() => { const o = {};
      document.querySelectorAll('[data-jh-idx]').forEach(e => {
        const k = e.getAttribute('data-jh-idx') + (e.type === 'radio' ? ':' + e.value : '');
        o[k] = (e.type === 'checkbox' || e.type === 'radio') ? String(e.checked)
             : (e.type === 'file' ? String(e.files && e.files.length) : e.value); });
      return o; }""")
