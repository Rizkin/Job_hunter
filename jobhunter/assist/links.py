"""Search links for the job portals, for you to open in your own browser.

These are plain search URLs built from a job's title, company and city. The app never
fetches them, never logs in and never clicks: they exist so you can find the same role on
the portal where you are logged in. Portal domains may only appear under `jobhunter/assist/`
(guard test).

The URL formats were written from memory of each site's public search pages and sites
change them: open every link once ("verify by opening once"); if one is wrong, fix the
template here.
"""

from __future__ import annotations

import re
from urllib.parse import quote_plus


def city_of(location: str | None) -> str:
    """First place name of a location: 'Bangalore, Karnataka, India' -> 'Bangalore',
    'Remote - India' -> 'India'."""
    first = re.split(r"[,;/|]", location or "")[0]
    first = re.sub(r"^\s*remote\s*[-(:]*\s*", "", first, flags=re.I)
    return first.strip(" ()-")


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def search_links(title: str, company: str, city: str | None = None) -> dict[str, str]:
    """Portal name -> search URL for this role. All values are URL-encoded."""
    query = " ".join(x for x in (title, company) if x)
    q, loc = quote_plus(query), quote_plus((city or "").strip())
    naukri_path = f"{_slug(title)}-jobs" + (f"-in-{_slug(city)}" if city and _slug(city) else "")
    return {
        # verify each by opening once
        "LinkedIn": f"https://www.linkedin.com/jobs/search/?keywords={q}"
                    + (f"&location={loc}" if loc else ""),
        "Indeed (India)": f"https://in.indeed.com/jobs?q={q}" + (f"&l={loc}" if loc else ""),
        "Naukri": f"https://www.naukri.com/{naukri_path}?k={quote_plus(title)}"
                  + (f"&l={loc}" if loc else ""),
        "Instahyre": f"https://www.instahyre.com/search-jobs/?q={q}",
        "Foundit": f"https://www.foundit.in/srp/results?query={q}"
                   + (f"&locations={loc}" if loc else ""),
        "Wellfound": f"https://wellfound.com/jobs?query={q}",
        "Google Jobs": f"https://www.google.com/search?q={quote_plus(query + ' jobs ' + (city or ''))}"
                       "&ibp=htl%3Bjobs",
    }
