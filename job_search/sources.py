from __future__ import annotations

import json
import os
import re
import socket
import time
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from typing import Any
from html import unescape
from html.parser import HTMLParser
from urllib.parse import parse_qs, quote, urlencode, urljoin, urlparse
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

from .core import Job, clean_text, prefer_canonical_job, sanitize_public_url


USER_AGENT = "AkshitJobSearch/2.0 (+personal job research)"
DEFAULT_QUERIES = ("operations analyst", "data quality", "market research", "sales operations", "gtm operations")


@dataclass
class SourceDiagnostic:
    source_id: str
    source_type: str
    status: str
    attempted: bool = False
    jobs_returned: int = 0
    jobs_retained: int = 0
    reason: str = ""
    exact_id_duplicates: int = 0
    passed_basic_eligibility: int = 0
    rejected_by_eligibility: int = 0
    hard_excluded: int = 0
    duplicate_non_canonical: int = 0
    submitted_for_verification: int = 0
    verified_active: int = 0
    verified_closed: int = 0
    verification_unresolved: int = 0
    strong_shortlist: int = 0
    review_queue: int = 0
    suppressed: int = 0
    final_human_visible: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _identifier(value: str | dict[str, Any], key: str = "board_id") -> str:
    if isinstance(value, dict):
        return str(value.get(key) or value.get("identifier") or value.get("id") or "")
    return str(value)


def _queries(value: str | dict[str, Any]) -> tuple[str, ...]:
    if isinstance(value, dict) and value.get("queries"):
        return tuple(value["queries"])
    return DEFAULT_QUERIES


def _apply_metadata(jobs: list[Job], metadata: str | dict[str, Any], source_name: str) -> list[Job]:
    meta = metadata if isinstance(metadata, dict) else {}
    board_id = _identifier(metadata)
    source_id = str(meta.get("id") or f"{source_name}/{board_id or 'public'}")
    for job in jobs:
        default_type = "direct_employer" if source_name in ("greenhouse", "lever", "ashby", "workday", "smartrecruiters", "oracle", "phenom", "html_career") else "aggregator" if source_name in ("adzuna", "jooble") else "job_board"
        job.source_type = str(meta.get("source_type") or default_type)
        employer = clean_text(meta.get("employer_name"))
        if employer and job.source_type != "aggregator":
            job.company = employer
        provider = clean_text(meta.get("provider_name"))
        if provider:
            job.source = provider
        job.canonical_employer = job.company
        job.source_id = source_id
        job.ats_board_id = board_id if source_name in ("greenhouse", "lever", "ashby", "smartrecruiters") else ""
        job.source_priority = int(meta.get("source_priority", 100 if job.source_type == "direct_employer" else 50 if job.source_type == "job_board" else 20))
        if meta.get("compensation_provenance"):
            job.compensation_source = str(meta["compensation_provenance"])
        job.url = sanitize_public_url(job.url)
        job.original_source_url = job.url
        job.canonical_url = job.url
        if job.source_type == "direct_employer":
            job.canonical_employer_url = job.url
            job.canonical_resolution_status = "resolved_employer_page"
        elif job.source_type == "aggregator":
            job.canonical_resolution_status = "aggregator_page_only"
        else:
            job.canonical_resolution_status = "canonical_destination_unresolved"
        job.description_provenance = "employer_payload" if job.source_type == "direct_employer" else "aggregator_excerpt" if job.source_type == "aggregator" else "job_board_payload"
        job.source_quality_confidence = "high" if job.source_type == "direct_employer" else "medium" if job.source_type == "job_board" else "low"
    return jobs


def _expect_dict(value: Any, source: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise TypeError(f"unexpected {source} response schema")
    return value


def _expect_list(value: Any, source: str) -> list[Any]:
    if not isinstance(value, list):
        raise TypeError(f"unexpected {source} response schema")
    return value


def _expect_items(value: Any, source: str) -> list[dict[str, Any]]:
    return [_expect_dict(item, source) for item in _expect_list(value, source)]


def _is_timeout_error(exc: BaseException) -> bool:
    seen: set[int] = set()
    current: Any = exc
    while isinstance(current, BaseException) and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, (TimeoutError, socket.timeout)):
            return True
        if isinstance(current, URLError) and isinstance(current.reason, BaseException):
            current = current.reason
            continue
        current = current.__cause__ or current.__context__
    return False


def _lever_description(item: dict[str, Any]) -> str:
    sections = [clean_text(item.get("descriptionPlain"))]
    for section in _expect_items(item.get("lists") or [], "Lever"):
        heading = clean_text(section.get("text"))
        content = clean_text(section.get("content"))
        if heading and content:
            sections.append(f"{heading}: {content}")
        elif content:
            sections.append(content)
    sections.append(clean_text(item.get("additionalPlain")))
    return clean_text(" ".join(section for section in sections if section))


def _lever_advertised_employer(item: dict[str, Any], source_type: str, fallback: str) -> str:
    if source_type != "aggregator":
        return fallback
    organization = item.get("hiringOrganization") or {}
    if organization and not isinstance(organization, dict):
        raise TypeError("unexpected Lever hiring organization schema")
    explicit = clean_text(
        item.get("companyName")
        or item.get("company")
        or organization.get("name")
    )
    if explicit:
        return explicit
    searchable = clean_text(" ".join(
        str(value or "") for value in (
            item.get("descriptionPlain"), item.get("descriptionBodyPlain"),
            item.get("openingPlain"),
            " ".join(str(section.get("content") or "") for section in _expect_items(item.get("lists") or [], "Lever")),
        )
    ))
    match = re.search(r"\bon behalf of\s+([A-Z][A-Za-z0-9&.'() -]{1,80}?)(?=\.|,|;|\s+is\b|\s+seeks\b)", searchable)
    return clean_text(match.group(1)) if match else "Undisclosed employer"


def get_json(url: str, retries: int = 1) -> object:
    for attempt in range(retries + 1):
        request = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
        try:
            with urlopen(request, timeout=30) as response:
                return json.loads(response.read().decode("utf-8"))
        except (URLError, TimeoutError, socket.timeout) as exc:
            if attempt >= retries:
                raise
            time.sleep(0.25 * (attempt + 1))
    raise RuntimeError("unreachable")


def post_json(url: str, payload: dict) -> object:
    request = Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"User-Agent": USER_AGENT, "Accept": "application/json", "Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(request, timeout=30) as response:
        return json.loads(response.read().decode("utf-8"))


def greenhouse(board: str | dict[str, Any]) -> list[Job]:
    board_id = _identifier(board)
    data = get_json(f"https://boards-api.greenhouse.io/v1/boards/{board_id}/jobs?content=true")
    data = _expect_dict(data, "Greenhouse")
    items = _expect_items(data.get("jobs"), "Greenhouse")
    jobs = []
    for item in items:
        location = item.get("location") or {}
        location = _expect_dict(location, "Greenhouse location")
        jobs.append(Job(
            id=f"greenhouse:{board_id}:{item.get('id')}", source="greenhouse", company=board_id,
            title=clean_text(item.get("title")), location=clean_text(location.get("name")),
            workplace="", description=clean_text(item.get("content")), url=item.get("absolute_url", ""),
            published_at=item.get("updated_at", "")
        ))
    return _apply_metadata(jobs, board, "greenhouse")


def lever(site: str | dict[str, Any]) -> list[Job]:
    site_id = _identifier(site)
    data = get_json(f"https://api.lever.co/v0/postings/{site_id}?mode=json")
    items = _expect_items(data, "Lever")
    jobs = []
    meta = site if isinstance(site, dict) else {}
    source_type = str(meta.get("source_type") or "direct_employer")
    for item in items:
        categories = item.get("categories") or {}
        categories = _expect_dict(categories, "Lever categories")
        description = _lever_description(item)
        salary = item.get("salaryRange") or {}
        compensation = clean_text(item.get("salaryDescriptionPlain"))
        if not compensation and salary:
            compensation = f"{salary.get('currency', '')} {salary.get('min', '')}-{salary.get('max', '')} {salary.get('interval', '')}"
        jobs.append(Job(
            id=f"lever:{site_id}:{item.get('id')}", source="lever",
            company=_lever_advertised_employer(item, source_type, site_id),
            title=clean_text(item.get("text")), location=clean_text(categories.get("location")),
            workplace=clean_text(item.get("workplaceType")), description=description,
            url=item.get("hostedUrl", ""), employment_type=clean_text(categories.get("commitment")),
            compensation=compensation, published_at=str(item.get("createdAt", ""))
        ))
    return _apply_metadata(jobs, site, "lever")


def ashby(board: str | dict[str, Any]) -> list[Job]:
    board_id = _identifier(board)
    data = get_json(f"https://api.ashbyhq.com/posting-api/job-board/{board_id}")
    data = _expect_dict(data, "Ashby")
    items = _expect_items(data.get("jobs"), "Ashby")
    jobs = []
    for item in items:
        jobs.append(Job(
            id=f"ashby:{board_id}:{item.get('jobUrl') or item.get('title')}", source="ashby", company=board_id,
            title=clean_text(item.get("title")), location=clean_text(item.get("location")),
            workplace=clean_text(item.get("workplaceType")), description=clean_text(item.get("descriptionPlain")),
            url=item.get("jobUrl", ""), employment_type=clean_text(item.get("employmentType")),
            compensation=clean_text(item.get("compensationTierSummary")), published_at=item.get("publishedAt", "")
        ))
    return _apply_metadata(jobs, board, "ashby")


def workday(site: str | dict[str, Any]) -> list[Job]:
    """Collect bounded public postings from a Workday CXS job board."""
    meta = site if isinstance(site, dict) else {"board_id": str(site)}
    tenant = clean_text(meta.get("tenant"))
    board_id = clean_text(meta.get("board_id"))
    site_id = clean_text(meta.get("site_id") or board_id)
    if not tenant or not site_id:
        raise ValueError("Workday source requires tenant and site_id")
    host = clean_text(meta.get("workday_host") or "wd5")
    base_url = clean_text(meta.get("workday_base_url")).rstrip("/")
    if not base_url:
        base_url = f"https://{tenant}.{host}.myworkdayjobs.com"
    if not base_url.startswith("https://"):
        raise ValueError("Workday source requires an HTTPS base URL")
    endpoint = f"{base_url}/wday/cxs/{tenant}/{site_id}/jobs"
    jobs: list[Job] = []
    limit = min(max(int(meta.get("page_size", 20)), 1), 100)
    max_pages = min(max(int(meta.get("max_pages", 5)), 1), 10)
    for page in range(max_pages):
        request = Request(
            endpoint,
            data=json.dumps({"appliedFacets": {}, "limit": limit, "offset": page * limit, "searchText": ""}).encode("utf-8"),
            headers={
                "User-Agent": "Mozilla/5.0 (compatible; AkshitJobSearch/2.0)",
                "Accept": "application/json",
                "Accept-Language": "en-US,en;q=0.9",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        with urlopen(request, timeout=30) as response:
            data = json.loads(response.read().decode("utf-8"))
        payload = _expect_dict(data, "Workday")
        items = _expect_items(payload.get("jobPostings") or [], "Workday job postings")
        if not items:
            break
        for item in items:
            path = clean_text(item.get("externalPath"))
            url = path if path.startswith("http") else f"{base_url}{path}"
            jobs.append(Job(
                id=f"workday:{tenant}:{clean_text(item.get('bulletFields', [''])[0] if item.get('bulletFields') else item.get('jobPostingId') or path)}",
                source="workday", company=clean_text(meta.get("employer_name") or tenant),
                title=clean_text(item.get("title")), location=clean_text(item.get("locationsText") or item.get("location")),
                workplace="", description=clean_text(item.get("jobDescription") or item.get("description")),
                url=url, published_at=clean_text(item.get("postedOn") or item.get("startDate")),
            ))
        if len(items) < limit:
            break
    return _apply_metadata(jobs, site, "workday")


def yello(board: str | dict[str, Any]) -> list[Job]:
    """Collect bounded public postings from a Yello/Recsolu job board."""
    meta = board if isinstance(board, dict) else {"board_id": str(board)}
    board_id = clean_text(meta.get("board_id"))
    host = clean_text(meta.get("host") or "https://eyglobal.yello.co")
    if not board_id:
        raise ValueError("Yello source requires board_id")
    jobs: list[Job] = []
    max_pages = min(max(int(meta.get("max_pages", 3)), 1), 5)
    for page in range(1, max_pages + 1):
        payload = _expect_dict(get_json(f"{host}/job_boards/{board_id}/search?page_number={page}"), "Yello search")
        html_blob = str(payload.get("html") or "")
        matches = re.findall(r'href="(/jobs/([^"?]+)\?job_board_id=' + re.escape(board_id) + r')"[^>]*>(.*?)</a>.*?<span>\s*([^<]+)</span>', html_blob, flags=re.I | re.S)
        if not matches:
            break
        for path, _token, title, requisition in matches:
            detail_url = f"{host}{path}?job_board_id={board_id}"
            description = ""
            try:
                request = Request(detail_url, headers={"User-Agent": "Mozilla/5.0 (compatible; AkshitJobSearch/2.0)", "Accept-Language": "en-US,en;q=0.9"})
                with urlopen(request, timeout=30) as response:
                    detail = response.read().decode("utf-8", errors="replace")
                description = clean_text(re.sub(r"<script.*?</script>|<style.*?</style>", " ", detail, flags=re.I | re.S))
            except (URLError, TimeoutError, socket.timeout):
                pass
            jobs.append(Job(
                id=f"yello:{board_id}:{clean_text(requisition)}", source="yello",
                company=clean_text(meta.get("employer_name") or "Yello employer"), title=clean_text(title),
                location="", workplace="", description=description, url=detail_url,
            ))
        if len(matches) < 25:
            break
    return _apply_metadata(jobs, board, "yello")



def smartrecruiters(site: str | dict[str, Any]) -> list[Job]:
    """Collect bounded public postings from a SmartRecruiters career board."""
    meta = site if isinstance(site, dict) else {"board_id": str(site)}
    company_id = _identifier(site)
    if not company_id:
        raise ValueError("SmartRecruiters source requires a company board_id")
    limit = min(max(int(meta.get("page_size", 10)), 1), 100)
    max_pages = min(max(int(meta.get("max_pages", 1)), 1), 10)
    max_queries = min(max(int(meta.get("max_queries", 5)), 1), 10)
    max_details = min(max(int(meta.get("max_detail_requests", 50)), 0), 100)
    queries = _queries(site)[:max_queries]
    endpoint = f"https://api.smartrecruiters.com/v1/companies/{quote(company_id, safe='')}/postings"
    jobs: list[Job] = []
    seen: set[str] = set()
    details_requested = 0
    for query in queries:
        for page in range(max_pages):
            params = {"destination": "PUBLIC", "limit": limit, "offset": page * limit}
            if query:
                params["q"] = query
            payload = _expect_dict(get_json(endpoint + "?" + urlencode(params)), "SmartRecruiters")
            items = _expect_items(payload.get("content") or [], "SmartRecruiters postings")
            if not items:
                break
            for item in items:
                posting_id = clean_text(item.get("id") or item.get("uuid"))
                if not posting_id or posting_id in seen:
                    continue
                seen.add(posting_id)
                details = item
                if details_requested < max_details:
                    details_requested += 1
                    details_url = (
                        f"https://api.smartrecruiters.com/v1/companies/"
                        f"{quote(company_id, safe='')}/postings/{quote(posting_id, safe='')}"
                    )
                    try:
                        details = _expect_dict(get_json(details_url), "SmartRecruiters posting details")
                    except (HTTPError, URLError, TimeoutError, socket.timeout, json.JSONDecodeError, TypeError):
                        details = item
                location_data = details.get("location") or item.get("location") or {}
                location_data = _expect_dict(location_data, "SmartRecruiters location")
                location = ", ".join(
                    part for part in (
                        clean_text(location_data.get("city")),
                        clean_text(location_data.get("region")),
                        clean_text(location_data.get("country")),
                    ) if part
                )
                job_ad = details.get("jobAd") or {}
                job_ad = _expect_dict(job_ad, "SmartRecruiters job ad")
                sections = job_ad.get("sections") or {}
                sections = _expect_dict(sections, "SmartRecruiters job ad sections")
                description_parts = []
                for section in sections.values():
                    if not isinstance(section, dict):
                        continue
                    title = clean_text(section.get("title"))
                    text = clean_text(section.get("text"))
                    if title and text:
                        description_parts.append(f"{title}: {text}")
                    elif text:
                        description_parts.append(text)
                employment = details.get("typeOfEmployment") or item.get("typeOfEmployment") or {}
                if isinstance(employment, dict):
                    employment = employment.get("label", "")
                remote = bool(location_data.get("remote"))
                compensation_value = details.get("compensation") or item.get("compensation")
                compensation = compensation_value if isinstance(compensation_value, str) else ""
                jobs.append(Job(
                    id=f"smartrecruiters:{company_id}:{posting_id}", source="smartrecruiters",
                    company=clean_text(meta.get("employer_name") or company_id),
                    title=clean_text(details.get("name") or item.get("name")),
                    location=location, workplace="Remote" if remote else "",
                    description=clean_text(" ".join(description_parts)),
                    url=clean_text(details.get("postingUrl") or item.get("postingUrl") or details.get("applyUrl") or item.get("applyUrl")),
                    employment_type=clean_text(employment),
                    compensation=clean_text(compensation),
                    published_at=clean_text(details.get("releasedDate") or item.get("releasedDate")),
                ))
            if len(items) < limit:
                break
    return _apply_metadata(jobs, site, "smartrecruiters")



def get_html(url: str, expected_host: str = "") -> str:
    request = Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        },
    )
    with urlopen(request, timeout=25) as response:
        final_host = urlparse(response.geturl()).hostname or ""
        if expected_host and final_host.lower() != expected_host.lower():
            raise ValueError("career page redirected outside its configured host")
        return response.read(2_000_000).decode("utf-8", errors="replace")


def _career_plain(value: Any) -> str:
    return clean_text(unescape(re.sub(r"<[^>]+>", " ", str(value or ""))))

class _CareerPageParser(HTMLParser):
    """Read bounded, public, server-rendered career listings and job pages."""

    _BLOCK_TAGS = {
        "address", "article", "br", "dd", "div", "dl", "dt", "footer", "h1",
        "h2", "h3", "header", "li", "main", "p", "section", "tr", "td", "th",
    }

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links: list[dict[str, str]] = []
        self.rows: list[dict[str, Any]] = []
        self.text_parts: list[str] = []
        self.headings: list[str] = []
        self.meta: dict[str, str] = {}
        self.jsonld: list[str] = []
        self._anchor: dict[str, Any] | None = None
        self._row: dict[str, Any] | None = None
        self._title_parts: list[str] | None = None
        self._heading_parts: list[str] | None = None
        self._script_parts: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {key.lower(): value or "" for key, value in attrs}
        if tag in self._BLOCK_TAGS:
            self.text_parts.append("\n")
        if tag == "tr" and self._row is None:
            self._row = {"text": [], "links": []}
        if tag == "a" and values.get("href"):
            self._anchor = {"href": values["href"], "text": []}
        if tag == "title":
            self._title_parts = []
        if tag in ("h1", "h2"):
            self._heading_parts = []
        if tag == "meta":
            key = (values.get("name") or values.get("property") or "").strip().lower()
            if key and values.get("content"):
                self.meta[key] = values["content"]
        if tag == "script" and values.get("type", "").lower() == "application/ld+json":
            self._script_parts = []

    def handle_data(self, data: str) -> None:
        if self._script_parts is not None:
            self._script_parts.append(data)
            return
        if self._title_parts is not None:
            self._title_parts.append(data)
        if self._heading_parts is not None:
            self._heading_parts.append(data)
        if self._anchor is not None:
            self._anchor["text"].append(data)
        if self._row is not None:
            self._row["text"].append(data)
        self.text_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._anchor is not None:
            link = {
                "href": str(self._anchor.get("href") or ""),
                "text": clean_text(" ".join(self._anchor["text"])),
                "row_text": clean_text(" ".join(self._row["text"])) if self._row is not None else "",
            }
            self.links.append(link)
            if self._row is not None:
                self._row["links"].append(link)
            self._anchor = None
        if tag == "tr" and self._row is not None:
            self.rows.append({
                "text": clean_text(" ".join(self._row["text"])),
                "links": self._row["links"],
            })
            self._row = None
        if tag == "title" and self._title_parts is not None:
            self.meta["__title"] = clean_text(" ".join(self._title_parts))
            self._title_parts = None
        if tag in ("h1", "h2") and self._heading_parts is not None:
            heading = clean_text(" ".join(self._heading_parts))
            if heading:
                self.headings.append(heading)
            self._heading_parts = None
        if tag == "script" and self._script_parts is not None:
            raw = "".join(self._script_parts).strip()
            if raw:
                self.jsonld.append(raw)
            self._script_parts = None


def _find_jsonld_job_posting(value: Any) -> dict[str, Any] | None:
    if isinstance(value, dict):
        job_type = value.get("@type")
        types = [job_type] if isinstance(job_type, str) else job_type if isinstance(job_type, list) else []
        if any(str(item).lower() == "jobposting" for item in types):
            return value
        for child in value.values():
            found = _find_jsonld_job_posting(child)
            if found:
                return found
    elif isinstance(value, list):
        for child in value:
            found = _find_jsonld_job_posting(child)
            if found:
                return found
    return None


def _career_jsonld(parser: _CareerPageParser) -> dict[str, Any]:
    for raw in parser.jsonld:
        try:
            value = json.loads(raw)
        except json.JSONDecodeError:
            continue
        posting = _find_jsonld_job_posting(value)
        if posting:
            return posting
    return {}


def _career_location(posting: dict[str, Any]) -> str:
    value = posting.get("jobLocation") or posting.get("jobLocationType") or ""
    entries = value if isinstance(value, list) else [value]
    locations = []
    for entry in entries:
        if not isinstance(entry, dict):
            if isinstance(entry, str):
                locations.append(clean_text(entry))
            continue
        address = entry.get("address") or {}
        if not isinstance(address, dict):
            address = {}
        text = ", ".join(part for part in (
            clean_text(entry.get("name")),
            clean_text(address.get("addressLocality")),
            clean_text(address.get("addressRegion")),
            clean_text(address.get("addressCountry")),
        ) if part)
        if text:
            locations.append(text)
    return clean_text("; ".join(dict.fromkeys(locations)))


def _career_labeled_value(text: str, labels: tuple[str, ...]) -> str:
    lines = [clean_text(line) for line in text.splitlines() if clean_text(line)]
    for index, line in enumerate(lines):
        for label in labels:
            match = re.match(rf"^(?:[•·]\s*)?{re.escape(label)}\s*:?\s*(.*)$", line, flags=re.I)
            if match and match.group(1):
                return clean_text(match.group(1))
            if match and index + 1 < len(lines):
                return clean_text(lines[index + 1])
    return ""


def _career_detail(url: str, fallback_title: str, row_text: str, expected_host: str) -> dict[str, str]:
    html = get_html(url, expected_host=expected_host)
    parser = _CareerPageParser()
    parser.feed(html)
    posting = _career_jsonld(parser)
    page_text = "".join(parser.text_parts)
    page_text = re.split(r"Cookie Consent Manager|Cookie Preferences", page_text, maxsplit=1, flags=re.I)[0]
    title = clean_text(posting.get("title") or (parser.headings[0] if parser.headings else "") or parser.meta.get("__title") or fallback_title)
    title = re.sub(r"^(?:Job Title\s*:\s*)", "", title, flags=re.I).strip()
    identifier = posting.get("identifier") or {}
    if isinstance(identifier, dict):
        identifier = identifier.get("value") or identifier.get("name") or ""
    if not identifier:
        match = re.search(
            r"\b(?:job\s*(?:requisition\s*)?(?:id|number|identification)|requisition\s*(?:id|number))\s*[:#]?\s*([A-Z0-9][A-Z0-9_-]{2,})",
            page_text, flags=re.I,
        )
        identifier = match.group(1) if match else ""
    if not identifier:
        query_values = parse_qs(urlparse(url).query)
        for key in ("pid", "jobId", "job_id", "jobid", "requisitionId", "id"):
            values = query_values.get(key)
            if values and values[0]:
                identifier = values[0]
                break
    if not identifier:
        parts = [part for part in urlparse(url).path.split("/") if part]
        identifier = parts[-1] if parts else url
    location = _career_location(posting) or _career_labeled_value(page_text, ("Location", "Location(s)", "Locations"))
    if not location and row_text:
        match = re.search(r"\b([A-Z][A-Za-z.' -]{1,45},\s*(?:IN|India))\b", row_text)
        location = clean_text(match.group(1)) if match else ""
    description = _career_plain(posting.get("description") or parser.meta.get("description") or parser.meta.get("og:description"))
    if not description:
        start = page_text.lower().find(title.lower()) if title else -1
        description = clean_text(page_text[start:] if start >= 0 else page_text)
    employment = posting.get("employmentType") or ""
    if isinstance(employment, list):
        employment = ", ".join(clean_text(item) for item in employment)
    workplace = clean_text(posting.get("jobLocationType") or "")
    if not workplace and "remote" in f"{location} {page_text[:4000]}".lower():
        workplace = "Remote"
    published = clean_text(posting.get("datePosted") or _career_labeled_value(page_text, ("Posting Date", "Posted since")))
    return {
        "id": clean_text(identifier), "title": title, "location": location,
        "description": description[:40000], "employment_type": clean_text(employment),
        "workplace": workplace, "published_at": published,
    }


def html_career(site: str | dict[str, Any]) -> list[Job]:
    """Collect bounded public postings from server-rendered employer career pages."""
    meta = site if isinstance(site, dict) else {}
    search_url = clean_text(meta.get("search_url"))
    if not search_url.startswith("https://"):
        raise ValueError("HTML career source requires an HTTPS search_url")
    expected_host = urlparse(search_url).hostname or ""
    if not expected_host:
        raise ValueError("HTML career source requires a public host")
    job_pattern = clean_text(meta.get("job_link_pattern"))
    if not job_pattern:
        raise ValueError("HTML career source requires job_link_pattern")
    pagination_pattern = clean_text(meta.get("pagination_link_pattern"))
    max_pages = min(max(int(meta.get("max_pages", 3)), 1), 10)
    max_details = min(max(int(meta.get("max_detail_requests", 20)), 1), 50)
    page_queue = [search_url]
    seen_pages: set[str] = set()
    listings: dict[str, dict[str, str]] = {}
    while page_queue and len(seen_pages) < max_pages:
        page_url = page_queue.pop(0)
        if page_url in seen_pages:
            continue
        seen_pages.add(page_url)
        parser = _CareerPageParser()
        parser.feed(get_html(page_url, expected_host=expected_host))
        next_pages = []
        for link in parser.links:
            href = urljoin(page_url, link["href"])
            parsed = urlparse(href)
            if parsed.scheme != "https" or (parsed.hostname or "").lower() != expected_host.lower():
                continue
            link_target = parsed.path + (f"?{parsed.query}" if parsed.query else "")
            if re.search(job_pattern, parsed.path, flags=re.I) or re.search(job_pattern, link_target, flags=re.I):
                if href not in listings:
                    listings[href] = {"title": link["text"], "row_text": link["row_text"]}
            elif pagination_pattern and (
                re.search(pagination_pattern, parsed.path, flags=re.I)
                or re.search(pagination_pattern, link_target, flags=re.I)
            ):
                if href not in seen_pages:
                    next_pages.append(href)
        for href in next_pages:
            if href not in page_queue and len(seen_pages) + len(page_queue) < max_pages:
                page_queue.append(href)
    jobs: list[Job] = []
    for url, listing in list(listings.items())[:max_details]:
        try:
            detail = _career_detail(url, listing["title"], listing["row_text"], expected_host)
        except (HTTPError, URLError, TimeoutError, socket.timeout, ValueError):
            detail = {
                "id": "", "title": listing["title"], "location": "",
                "description": "", "employment_type": "", "workplace": "",
                "published_at": "",
            }
        title = clean_text(detail.get("title") or listing["title"])
        if not title:
            continue
        job_id = clean_text(detail.get("id") or url)
        jobs.append(Job(
            id=f"html_career:{meta.get('id') or expected_host}:{job_id}",
            source="html_career", company=clean_text(meta.get("employer_name") or expected_host),
            title=title, location=clean_text(detail.get("location")), workplace=clean_text(detail.get("workplace")),
            description=clean_text(detail.get("description")), url=url,
            employment_type=clean_text(detail.get("employment_type")),
            published_at=clean_text(detail.get("published_at")),
        ))
    return _apply_metadata(jobs, site, "html_career")


def phenom(site: str | dict[str, Any]) -> list[Job]:
    """Collect bounded public job postings from a Phenom-powered career page."""
    meta = site if isinstance(site, dict) else {}
    host = clean_text(meta.get("host")).rstrip("/")
    if not host.startswith("https://"):
        raise ValueError("Phenom source requires an HTTPS host")
    page_size = min(max(int(meta.get("page_size", 100)), 1), 100)
    max_pages = min(max(int(meta.get("max_pages", 3)), 1), 10)
    endpoint = f"{host}/widgets"
    jobs: list[Job] = []
    seen: set[str] = set()
    for page in range(max_pages):
        payload = _expect_dict(post_json(endpoint, {
            "ddoKey": "refineSearch", "jobs": True, "from": page * page_size,
            "size": page_size, "sort": {"order": "desc", "field": "dateCreated"},
        }), "Phenom")
        search = _expect_dict(payload.get("refineSearch") or {}, "Phenom refine search")
        data = _expect_dict(search.get("data") or {}, "Phenom search data")
        items = _expect_items(data.get("jobs") or [], "Phenom jobs")
        if not items:
            break
        for item in items:
            job_id = clean_text(item.get("jobId") or item.get("id") or item.get("reqId") or item.get("requisitionId"))
            if not job_id or job_id in seen:
                continue
            seen.add(job_id)
            locations = item.get("locations") or item.get("location") or item.get("primaryLocation") or ""
            if isinstance(locations, list):
                location = ", ".join(clean_text(
                    part if isinstance(part, str) else ", ".join(
                        clean_text(part.get(key)) for key in ("city", "state", "country", "name") if part.get(key)
                    )
                ) for part in locations)
            elif isinstance(locations, dict):
                location = ", ".join(clean_text(locations.get(key)) for key in ("city", "state", "country", "name") if locations.get(key))
            else:
                location = clean_text(locations)
            description = item.get("description") or item.get("jobDescription") or item.get("descriptionText") or ""
            req_id = clean_text(item.get("reqId") or item.get("requisitionId") or job_id)
            url = clean_text(item.get("jobUrl") or item.get("url") or item.get("applyUrl"))
            if not url:
                url = f"{host}/global/en/job/{quote(job_id, safe='')}"
            workplace = clean_text(item.get("workplaceType") or item.get("remoteType") or "")
            jobs.append(Job(
                id=f"phenom:{clean_text(meta.get('board_id') or meta.get('employer_name') or host)}:{req_id}",
                source="phenom", company=clean_text(meta.get("employer_name") or item.get("companyName") or "Phenom employer"),
                title=clean_text(item.get("title") or item.get("jobTitle") or item.get("displayJobTitle")),
                location=location, workplace=workplace, description=_career_plain(description),
                url=url, employment_type=clean_text(item.get("employmentType") or item.get("jobType")),
                published_at=clean_text(item.get("dateCreated") or item.get("postedDate") or item.get("datePosted")),
            ))
        if len(items) < page_size or (search.get("totalHits") is not None and (page + 1) * page_size >= int(search.get("totalHits") or 0)):
            break
    return _apply_metadata(jobs, site, "phenom")


def oracle(site: str | dict[str, Any]) -> list[Job]:
    """Collect bounded public requisitions from an Oracle Candidate Experience site."""
    meta = site if isinstance(site, dict) else {}
    host = clean_text(meta.get("host")).rstrip("/")
    site_number = clean_text(meta.get("site_number"))
    if not host.startswith("https://") or not site_number:
        raise ValueError("Oracle source requires an HTTPS host and site_number")
    page_size = min(max(int(meta.get("page_size", 100)), 1), 200)
    max_pages = min(max(int(meta.get("max_pages", 3)), 1), 10)
    endpoint = f"{host}/hcmRestApi/resources/latest/recruitingCEJobRequisitions"
    jobs: list[Job] = []
    seen: set[str] = set()
    for page in range(max_pages):
        finder = f"findReqs;siteNumber={site_number},limit={page_size},offset={page * page_size},sortBy=POSTING_DATES_DESC"
        country_code = clean_text(meta.get("work_location_country_code"))
        if country_code:
            finder += f",workLocationCountryCode={country_code}"
        params = {"onlyData": "true", "expand": "requisitionList.secondaryLocations", "finder": finder}
        payload = _expect_dict(get_json(endpoint + "?" + urlencode(params)), "Oracle Recruiting")
        envelopes = _expect_items(payload.get("items") or [], "Oracle Recruiting search")
        if not envelopes:
            break
        envelope = envelopes[0]
        items = _expect_items(envelope.get("requisitionList") or [], "Oracle Recruiting requisitions")
        if not items:
            break
        for item in items:
            job_id = clean_text(item.get("RequisitionId") or item.get("Id") or item.get("RequisitionNumber") or item.get("ExternalJobId"))
            if not job_id or job_id in seen:
                continue
            seen.add(job_id)
            title = clean_text(item.get("Title") or item.get("RequisitionTitle") or item.get("JobTitle"))
            if not title:
                continue
            location = clean_text(item.get("PrimaryLocation") or item.get("Location"))
            secondary = item.get("secondaryLocations") or item.get("SecondaryLocations") or []
            if isinstance(secondary, list):
                extra = []
                for value in secondary:
                    if isinstance(value, dict):
                        place = clean_text(value.get("LocationName") or value.get("Location") or value.get("Name"))
                    else:
                        place = clean_text(value)
                    if place and place.lower() not in location.lower():
                        extra.append(place)
                if extra:
                    location = "; ".join([location, *extra]) if location else "; ".join(extra)
            job_url = clean_text(item.get("ExternalUrl") or item.get("JobUrl") or item.get("PostingUrl"))
            if not job_url:
                job_url = f"{clean_text(meta.get('career_host') or host)}/en/sites/{quote(site_number, safe='')}/job/{quote(job_id, safe='')}"
            workplace = clean_text(item.get("WorkplaceType") or item.get("workplaceType") or "")
            jobs.append(Job(
                id=f"oracle:{site_number}:{job_id}", source="oracle",
                company=clean_text(meta.get("employer_name") or "Oracle employer"), title=title,
                location=location, workplace=workplace,
                description=_career_plain(item.get("ExternalDescriptionStr") or item.get("ShortDescriptionStr") or item.get("Description") or item.get("JobDescription")),
                url=job_url, employment_type=clean_text(item.get("JobType") or item.get("EmploymentType")),
                published_at=clean_text(item.get("PostingStartDate") or item.get("PostingDate") or item.get("PostedDate")),
            ))
        if len(items) < page_size:
            break
    return _apply_metadata(jobs, site, "oracle")


def remoteok(_: str) -> list[Job]:
    data = get_json("https://remoteok.com/api")
    jobs = []
    for item in _expect_items(data, "Remote OK"):
        if not item.get("id"):
            continue
        location = clean_text(item.get("location") or "Worldwide")
        jobs.append(Job(
            id=f"remoteok:{item.get('id')}", source="Remote OK", company=clean_text(item.get("company")),
            title=clean_text(item.get("position")), location=location, workplace="Remote",
            description=clean_text(item.get("description")), url=item.get("url", ""),
            employment_type="Full-time", compensation=clean_text(item.get("salary")),
            published_at=clean_text(item.get("date")),
        ))
    return _apply_metadata(jobs, _, "remoteok")


def remotive(_: str) -> list[Job]:
    data = get_json("https://remotive.com/api/remote-jobs")
    data = _expect_dict(data, "Remotive")
    jobs = []
    for item in _expect_items(data.get("jobs"), "Remotive"):
        jobs.append(Job(
            id=f"remotive:{item.get('id')}", source="Remotive", company=clean_text(item.get("company_name")),
            title=clean_text(item.get("title")), location=clean_text(item.get("candidate_required_location") or "Worldwide"),
            workplace="Remote", description=clean_text(item.get("description")), url=item.get("url", ""),
            employment_type=clean_text(item.get("job_type")), compensation=clean_text(item.get("salary")),
            published_at=clean_text(item.get("publication_date")),
        ))
    return _apply_metadata(jobs, _, "remotive")


def arbeitnow(_: str) -> list[Job]:
    jobs = []
    for page in range(1, 4):
        data = get_json(f"https://arbeitnow.com/api/job-board-api?page={page}")
        data = _expect_dict(data, "Arbeitnow")
        for item in _expect_items(data.get("data"), "Arbeitnow"):
            remote = bool(item.get("remote"))
            jobs.append(Job(
                id=f"arbeitnow:{item.get('slug')}", source="Arbeitnow", company=clean_text(item.get("company_name")),
                title=clean_text(item.get("title")), location=clean_text(item.get("location") or ("Worldwide" if remote else "")),
                workplace="Remote" if remote else "On-site", description=clean_text(item.get("description")),
                url=item.get("url", ""), employment_type="Full-time", published_at=clean_text(item.get("created_at")),
            ))
        if not (data.get("links") or {}).get("next"):
            break
    return _apply_metadata(jobs, _, "arbeitnow")


def himalayas(_: str) -> list[Job]:
    jobs = []
    for query in _queries(_):
        data = get_json("https://himalayas.app/jobs/api/search?" + urlencode({"q": query, "sort": "recent", "page": 1}))
        data = _expect_dict(data, "Himalayas")
        for item in _expect_items(data.get("jobs"), "Himalayas"):
            restrictions = item.get("locationRestrictions") or []
            location_parts = []
            for restriction in restrictions:
                if isinstance(restriction, dict):
                    value = clean_text(restriction.get("name"))
                else:
                    value = clean_text(restriction)
                if value:
                    location_parts.append(value)
            # Missing restrictions are unknown, not worldwide. The evaluator
            # may still accept the role when its description explicitly says
            # work from anywhere or otherwise confirms global eligibility.
            location = ", ".join(location_parts)
            salary = ""
            if item.get("minSalary") is not None or item.get("maxSalary") is not None:
                salary = f"{item.get('currency', '')} {item.get('minSalary', '')}-{item.get('maxSalary', '')} per {item.get('salaryPeriod', 'annual')}"
            jobs.append(Job(
                id=f"himalayas:{item.get('guid')}", source="Himalayas", company=clean_text(item.get("companyName")),
                title=clean_text(item.get("title")), location=location, workplace="Remote",
                description=clean_text(item.get("description") or item.get("excerpt")),
                url=item.get("applicationLink", ""), employment_type=clean_text(item.get("employmentType")),
                compensation=salary, published_at=clean_text(item.get("pubDate")),
            ))
    return _apply_metadata(jobs, _, "himalayas")


def themuse(_: str) -> list[Job]:
    jobs = []
    api_key = os.getenv("THEMUSE_API_KEY", "")
    for page in range(3):
        params = {"page": page, "descending": "true"}
        if api_key:
            params["api_key"] = api_key
        data = get_json("https://www.themuse.com/api/public/jobs?" + urlencode(params))
        data = _expect_dict(data, "The Muse")
        for item in _expect_items(data.get("results"), "The Muse"):
            locations = ", ".join(clean_text(x.get("name")) for x in item.get("locations", []) if isinstance(x, dict))
            levels = ", ".join(clean_text(x.get("name")) for x in item.get("levels", []) if isinstance(x, dict))
            company = item.get("company") or {}
            refs = item.get("refs") or {}
            jobs.append(Job(
                id=f"themuse:{item.get('id')}", source="The Muse", company=clean_text(company.get("name")),
                title=clean_text(item.get("name")), location=locations, workplace="Remote" if "remote" in locations.lower() else "",
                description=clean_text(item.get("contents")), url=refs.get("landing_page", ""),
                employment_type=levels, published_at=clean_text(item.get("publication_date")),
            ))
    return _apply_metadata(jobs, _, "themuse")


def adzuna(_: str) -> list[Job]:
    app_id, app_key = os.getenv("ADZUNA_APP_ID"), os.getenv("ADZUNA_APP_KEY")
    if not app_id or not app_key:
        return []
    jobs = []
    for query in _queries(_):
        params = {"app_id": app_id, "app_key": app_key, "results_per_page": 50, "what": query, "content-type": "application/json"}
        data = get_json("https://api.adzuna.com/v1/api/jobs/in/search/1?" + urlencode(params))
        data = _expect_dict(data, "Adzuna")
        for item in _expect_items(data.get("results"), "Adzuna"):
            company, location = item.get("company") or {}, item.get("location") or {}
            salary = ""
            if item.get("salary_min") is not None or item.get("salary_max") is not None:
                salary = f"INR {item.get('salary_min', '')}-{item.get('salary_max', '')} per year"
            jobs.append(Job(
                id=f"adzuna:{item.get('id')}", source="Adzuna", company=clean_text(company.get("display_name")),
                title=clean_text(item.get("title")), location=clean_text(location.get("display_name")),
                workplace="Remote" if "remote" in f"{item.get('title')} {item.get('description')}".lower() else "",
                description=clean_text(item.get("description")), url=item.get("redirect_url", ""),
                employment_type=clean_text(item.get("contract_type")), compensation=salary,
                compensation_source="aggregator_estimate",
                published_at=clean_text(item.get("created")),
            ))
    return _apply_metadata(jobs, _, "adzuna")


def jooble(_: str) -> list[Job]:
    api_key = os.getenv("JOOBLE_API_KEY")
    if not api_key:
        return []
    jobs = []
    for query in _queries(_):
        data = post_json(f"https://jooble.org/api/{api_key}", {"keywords": query, "location": "India", "page": "1", "ResultOnPage": "50"})
        data = _expect_dict(data, "Jooble")
        for item in _expect_items(data.get("jobs"), "Jooble"):
            jobs.append(Job(
                id=f"jooble:{item.get('id') or item.get('link')}", source="Jooble", company=clean_text(item.get("company")),
                title=clean_text(item.get("title")), location=clean_text(item.get("location")),
                workplace="Remote" if "remote" in f"{item.get('title')} {item.get('location')} {item.get('snippet')}".lower() else "",
                description=clean_text(item.get("snippet")), url=item.get("link", ""),
                employment_type=clean_text(item.get("type")), compensation=clean_text(item.get("salary")),
                compensation_source="aggregator_estimate",
                published_at=clean_text(item.get("updated")),
            ))
    return _apply_metadata(jobs, _, "jooble")


def prefer_source_job(existing: Job, candidate: Job) -> Job:
    """Choose the more authoritative duplicate and preserve the fuller employer JD."""
    return prefer_canonical_job(existing, candidate)


def _legacy_sources(config: dict[str, Any]) -> list[dict[str, Any]]:
    if isinstance(config.get("sources"), list):
        queries = config.get("queries", {})
        result = []
        for source in config["sources"]:
            item = dict(source)
            item["queries"] = queries.get(item.get("query_group", ""), [])
            result.append(item)
        return result
    return [
        {"id": f"{source}/{identifier}", "type": source, "identifier": identifier, "enabled": True}
        for source, identifiers in config.items() if isinstance(identifiers, list) for identifier in identifiers
    ]


def validate_source_config(config: dict[str, Any]) -> None:
    if config.get("schema_version") != 2 or not isinstance(config.get("sources"), list):
        raise ValueError("sources.json must use structured schema_version 2")
    required = {"id", "type", "enabled", "source_type"}
    known = {"greenhouse", "lever", "ashby", "workday", "smartrecruiters", "oracle", "phenom", "html_career", "yello", "remoteok", "remotive", "arbeitnow", "himalayas", "themuse", "adzuna", "jooble"}
    ids: set[str] = set()
    for source in config["sources"]:
        missing = required.difference(source)
        if missing: raise ValueError("Source entry is missing: " + ", ".join(sorted(missing)))
        if source["id"] in ids: raise ValueError(f"Duplicate source id: {source['id']}")
        if source["type"] not in known: raise ValueError(f"Unsupported source type: {source['type']}")
        ids.add(source["id"])
        forbidden_keys = {"api_key", "token", "password", "secret", "app_key"}
        if forbidden_keys.intersection(str(key).lower() for key in source):
            raise ValueError(f"Source {source['id']} appears to contain a secret field")
    fallback = config.get("fallback_discovery", {})
    if fallback:
        if not isinstance(fallback.get("passes", []), list):
            raise ValueError("fallback_discovery.passes must be a list")
        known_ids = {source["id"] for source in config["sources"]}
        for item in fallback.get("passes", []):
            if not item.get("name") or not isinstance(item.get("queries"), list):
                raise ValueError("Every fallback pass requires a name and query list")
            unknown = set(item.get("source_ids", [])).difference(known_ids)
            if unknown:
                raise ValueError("Fallback pass references unknown source(s): " + ", ".join(sorted(unknown)))


def fallback_source_config(config: dict[str, Any], pass_config: dict[str, Any]) -> dict[str, Any]:
    """Build a bounded query-only source config with distinct diagnostics."""
    settings = config.get("fallback_discovery", {})
    maximum = max(0, int(settings.get("max_queries_per_pass", 10)))
    queries = [str(query) for query in pass_config.get("queries", [])[:maximum] if str(query).strip()]
    allowed = set(pass_config.get("source_ids", []))
    name = str(pass_config.get("name") or "fallback")
    sources = []
    for original in config.get("sources", []):
        if original.get("id") not in allowed or not original.get("enabled", True):
            continue
        item = dict(original)
        item["id"] = f"{item['id']}/fallback/{name}"
        item["query_group"] = "fallback"
        sources.append(item)
    return {"schema_version": 2, "queries": {"fallback": queries}, "sources": sources}


def collect(config: dict[str, Any], include_diagnostics: bool = False):
    jobs: list[Job] = []
    errors: list[str] = []
    diagnostics: list[SourceDiagnostic] = []
    handlers = {
        "greenhouse": greenhouse, "lever": lever, "ashby": ashby, "workday": workday, "smartrecruiters": smartrecruiters, "oracle": oracle, "phenom": phenom, "html_career": html_career, "yello": yello,
        "remoteok": remoteok, "remotive": remotive, "arbeitnow": arbeitnow,
        "himalayas": himalayas, "themuse": themuse, "adzuna": adzuna, "jooble": jooble,
    }
    for metadata in _legacy_sources(config):
        source = str(metadata.get("type"))
        source_id = str(metadata.get("id") or source)
        source_type = str(metadata.get("source_type") or "unknown")
        if not metadata.get("enabled", True):
            diagnostics.append(SourceDiagnostic(source_id, source_type, "disabled", reason="disabled by configuration"))
            continue
        if source not in handlers:
            errors.append(f"Unknown source: {source}")
            diagnostics.append(SourceDiagnostic(source_id, source_type, "schema_parser_error", reason="unknown source type"))
            continue
        required_env = metadata.get("required_env", [])
        missing = [name for name in required_env if not os.getenv(name)]
        if missing:
            diagnostics.append(SourceDiagnostic(source_id, source_type, "missing_credential", reason="required credentials unavailable"))
            continue
        try:
            parsed = handlers[source](metadata)
            jobs.extend(parsed)
            status = "successful" if parsed else "zero_results"
            diagnostics.append(SourceDiagnostic(source_id, source_type, status, attempted=True, jobs_returned=len(parsed), jobs_retained=len(parsed)))
        except HTTPError as exc:
            errors.append(f"{source_id}: HTTP {exc.code}")
            diagnostics.append(SourceDiagnostic(source_id, source_type, "http_failure", attempted=True, reason=f"HTTP {exc.code}"))
        except (URLError, TimeoutError, socket.timeout) as exc:
            timed_out = _is_timeout_error(exc)
            status = "timeout" if timed_out else "http_failure"
            reason = "request timed out" if timed_out else "network request failed"
            errors.append(f"{source_id}: {reason}")
            diagnostics.append(SourceDiagnostic(source_id, source_type, status, attempted=True, reason=reason))
        except json.JSONDecodeError:
            errors.append(f"{source_id}: malformed JSON")
            diagnostics.append(SourceDiagnostic(source_id, source_type, "malformed_response", attempted=True, reason="response was not valid JSON"))
        except (ValueError, TypeError, KeyError, AttributeError, IndexError):
            errors.append(f"{source_id}: response schema was incompatible")
            diagnostics.append(SourceDiagnostic(source_id, source_type, "schema_parser_error", attempted=True, reason="response schema was incompatible"))
    return (jobs, errors, diagnostics) if include_diagnostics else (jobs, errors)
