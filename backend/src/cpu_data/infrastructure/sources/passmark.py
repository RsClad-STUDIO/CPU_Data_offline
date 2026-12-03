"""PassMark CPU list acquisition and deterministic HTML parsing."""
import re
import sys
from urllib.parse import parse_qs, urljoin, urlparse

from bs4 import BeautifulSoup

from ...domain.identity import normalize_cpu_name
from ...domain.vendors import classify_vendor as _brand  # noqa: F401 - compatibility export consumed by application.update
from ..http import get as _default_get
from .errors import DataSourceParseError

BASE_URL = "https://www.cpubenchmark.net"
CPU_LIST_URL = f"{BASE_URL}/cpu-list/all"

def _parse_cpu_list_html(html: str) -> list:
    """Parse the all-vendor PassMark CPU list without making a network request."""
    soup = BeautifulSoup(html, "html.parser")
    table = soup.find("table", id="cputable") or soup.find("table")
    if table is None:
        raise DataSourceParseError("PassMark CPU table was not found")
    results = []
    for row in table.find_all("tr"):
        cols = row.find_all("td")
        if len(cols) < 2:
            continue
        anchor = cols[0].find("a", href=True)
        if anchor is None:
            continue
        name = anchor.get_text(" ", strip=True)
        if not name:
            continue
        score_text = cols[1].get_text(" ", strip=True)
        match = re.search(r"[\d,]+", score_text)
        score = int(match.group(0).replace(",", "")) if match else None
        detail_url = urljoin(BASE_URL + "/", anchor["href"].strip())
        query = parse_qs(urlparse(detail_url).query)
        record_ids = query.get("id", [])
        source_record_id = (
            record_ids[0].strip()
            if len(record_ids) == 1 and record_ids[0].strip().isdigit()
            else None
        )
        results.append({
            "name": name,
            "passmark_score": score,
            "detail_url": detail_url,
            "source_record_id": source_record_id,
        })
    # A source ID is safe for identity resolution only when it occurs once
    # in the fetched snapshot. If PassMark duplicates an ID across rows, leave
    # every conflicting row on exact-name fallback rather than choosing one.
    id_counts = {}
    for item in results:
        record_id = item["source_record_id"]
        if record_id:
            id_counts[record_id] = id_counts.get(record_id, 0) + 1
    for item in results:
        record_id = item["source_record_id"]
        if record_id and id_counts[record_id] > 1:
            item["source_record_id"] = None

    # PassMark sometimes publishes distinct records with the same visible
    # list name but different detail-page CPU identifiers. Since the local
    # canonical CPU name is unique, disambiguate those rows using the detail
    # URL's decoded "cpu" parameter. Keep the record ID as a final fallback.
    name_groups = {}
    for item in results:
        name_key = normalize_cpu_name(item["name"])
        name_groups.setdefault(name_key, []).append(item)

    for group in name_groups.values():
        distinct_ids = {
            item["source_record_id"]
            for item in group
            if item["source_record_id"] is not None
        }
        if len(group) < 2 or len(distinct_ids) < 2:
            continue

        used_names = set()
        for item in group:
            query = parse_qs(urlparse(item["detail_url"]).query)
            cpu_values = query.get("cpu", [])
            model_name = cpu_values[0].strip() if len(cpu_values) == 1 else ""
            suffix = model_name or f"PassMark ID {item['source_record_id']}"
            candidate = f"{item['name']} [{suffix}]"
            if normalize_cpu_name(candidate) in used_names:
                candidate = f"{candidate} [ID {item['source_record_id']}]"
            item["name"] = candidate
            used_names.add(normalize_cpu_name(candidate))

    if not results:
        raise DataSourceParseError("PassMark CPU table contained no recognizable rows")
    return results



def fetch_cpu_list(get=_default_get) -> list:
    """Fetch CPU names, scores, and detail URLs for all vendors."""
    print(f"[PassMark] CPU一覧取得中: {CPU_LIST_URL}", file=sys.stderr)
    response = get(CPU_LIST_URL)
    results = _parse_cpu_list_html(response.text)
    print(f"[PassMark] {len(results)} 件取得", file=sys.stderr)
    return results
