"""Scrapeak MCP server: exposes the public Scrapeak API (https://app.scrapeak.com/v1/scrapers/...) as MCP tools.

Every call is charged to the user's own Scrapeak account. The key comes from SCRAPEAK_API_KEY (local/stdio)
or, on the hosted server, from the request (see http_app.py).
"""
import asyncio
import io
import json
import logging
import os
from contextvars import ContextVar
from typing import Literal, Optional
from urllib.parse import parse_qs, urlencode, urlparse

import httpx
from mcp.server.mcpserver import MCPServer
from openpyxl import Workbook
from pydantic import BaseModel

API_ROOT = os.environ.get("SCRAPEAK_API_ROOT", "https://app.scrapeak.com")
SIGNUP_URL = "https://app.scrapeak.com/?utm_source=mcp"
UPGRADE_URL = "https://app.scrapeak.com/dashboard/plans?utm_source=mcp"

# Set per request by the hosted HTTP server; stdio falls back to the env var.
request_api_key: ContextVar[Optional[str]] = ContextVar("request_api_key", default=None)

# httpx logs full request URLs at INFO, which would put the api_key into log files.
logging.getLogger("httpx").setLevel(logging.WARNING)

mcp = MCPServer(
    "scrapeak",
    title="Scrapeak",
    website_url="https://scrapeak.com/?utm_source=mcp",
    instructions=(
        "Scrapeak tools fetch live data from Zillow, Google Maps, Furnished Finder and US people records. "
        "Each call spends credits on the user's Scrapeak account; `info.remaining_credits` in the result shows the balance. "
        "If `is_success` is false, read `message` and tell the user instead of retrying blindly. "
        "If the result has `upgrade_url` or `signup_url`, give that link to the user."
    ),
)


async def _get(endpoint: str, **params) -> dict:
    """GET a scraper endpoint under /v1/scrapers/."""
    return await _request("GET", f"v1/scrapers/{endpoint}", params)


async def _request(method: str, path: str, params: dict, files: Optional[dict] = None, json_body: Optional[dict] = None) -> dict:
    # None = stdio, use the env var. On HTTP it is always a string ("" if missing), so the env var is never used there.
    api_key = request_api_key.get()
    if api_key is None:
        api_key = os.environ.get("SCRAPEAK_API_KEY")
    if not api_key:
        return {"is_success": False, "signup_url": SIGNUP_URL,
                "message": "No Scrapeak API key. Create a free account at signup_url, copy the API key from Settings and add it to the MCP config."}
    params = {k: v for k, v in params.items() if v not in (None, "")}
    params["api_key"] = api_key
    async with httpx.AsyncClient(timeout=180) as client:
        try:
            r = await client.request(method, f"{API_ROOT}/{path}", params=params, files=files, json=json_body)
        except httpx.HTTPError as e:
            return {"is_success": False, "message": f"Request failed: {e}"}
    if r.status_code == 429:
        return {"is_success": False, "message": "Rate limit exceeded. Wait a few seconds and try again, or upgrade for a higher rate limit.",
                "upgrade_url": UPGRADE_URL}
    try:
        body = r.json()
    except ValueError:
        return {"is_success": False, "message": f"HTTP {r.status_code}: unexpected response"}
    # account / scheduled task endpoints answer {"status": "success" | "failed"} instead of is_success
    if isinstance(body, dict) and "is_success" not in body and "status" in body:
        body = {"is_success": body.pop("status") == "success", **body}
    return _add_links(body)


def _add_links(body: dict) -> dict:
    """Point the user to the page that fixes the problem: a plan upgrade or a new account."""
    if not isinstance(body, dict) or body.get("is_success"):
        return body
    msg = (body.get("message") or "").lower()
    if "quota" in msg or "expired" in msg or "enough credit" in msg:
        body["upgrade_url"] = UPGRADE_URL
    elif "api key" in msg:
        body["signup_url"] = SIGNUP_URL
    return body


# ---------------- Zillow ----------------

@mcp.tool()
async def zillow_property(zpid: str) -> dict:
    """Zillow property details (price, beds, baths, size, history, tax, photos...) by Zillow property ID (zpid)."""
    return await _get("zillow/property", zpid=zpid)


@mcp.tool()
async def zillow_property_with_comps(zpid: str) -> dict:
    """Zillow property details plus comparable properties (comps) by zpid."""
    return await _get("zillow/propertyWithComps", zpid=zpid)


@mcp.tool()
async def zillow_owner_of_property(zpid: str) -> dict:
    """Owner information of a Zillow property by zpid."""
    return await _get("zillow/ownerOfProperty", zpid=zpid)


@mcp.tool()
async def zillow_search_listing(url: str) -> dict:
    """Search results from a zillow.com search URL. The URL must contain the searchQueryState parameter
    (copy it from the browser after applying filters on zillow.com)."""
    return await _get("zillow/listing", url=url)


@mcp.tool()
async def zillow_location_suggestions(q: str) -> dict:
    """Zillow location autocomplete for free text, e.g. 'Austin, TX'."""
    return await _get("zillow/locationSuggestions", q=q)


@mcp.tool()
async def zillow_zpid_by_address(street: str, city: str, state: str, zipcode: Optional[str] = None) -> dict:
    """Find the Zillow property ID (zpid) of an address. state is a 2-letter code like 'TX'."""
    return await _get("zillow/zpidByAddress/", street=street, city=city, state=state, zipcode=zipcode)


# ---------------- People Search ----------------

@mcp.tool()
async def people_search(
    search_by: Literal["name", "phone", "address", "id"],
    name: Optional[str] = None,
    location: Optional[str] = None,
    phone: Optional[str] = None,
    address: Optional[str] = None,
    id: Optional[str] = None,
) -> dict:
    """US people records and contact details.
    - search_by='name': name (e.g. 'John Smith') + optional location (city, state or ZIP)
    - search_by='phone': phone like '(123) 456-7890'
    - search_by='address': address + optional location
    - search_by='id': person ID from a previous search result"""
    return await _get("people_search/search", search_by=search_by, name=name, location=location,
                      phone=phone, address=address, id=id)


# ---------------- Furnished Finder ----------------

@mcp.tool()
async def furnished_finder_listing(
    searchType: Literal["basic", "url", "coordinate"] = "basic",
    q: Optional[str] = None,
    url: Optional[str] = None,
    lat: Optional[str] = None,
    lng: Optional[str] = None,
    zoomLevel: Optional[str] = None,
    moveInDate: Optional[str] = None,
    monthlyBudgetMin: Optional[str] = None,
    monthlyBudgetMax: Optional[str] = None,
    postFilter: Optional[str] = None,
) -> dict:
    """Search Furnished Finder listings.
    - searchType='basic': q as 'City, State' (e.g. 'Dallas, TX')
    - searchType='url': url of a Furnished Finder search page
    - searchType='coordinate': lat, lng, zoomLevel (5 = big area ... 15 = small area)
    Optional filters: moveInDate (YYYY-MM-DD), monthlyBudgetMin, monthlyBudgetMax; postFilter='False' ignores them."""
    return await _get("furnished_finder/listing", searchType=searchType, q=q, url=url, lat=lat, lng=lng,
                      zoomLevel=zoomLevel, moveInDate=moveInDate, monthlyBudgetMin=monthlyBudgetMin,
                      monthlyBudgetMax=monthlyBudgetMax, postFilter=postFilter)


@mcp.tool()
async def furnished_finder_property(id: str) -> dict:
    """Furnished Finder property details by property ID, e.g. '1010663_1'."""
    return await _get("furnished_finder/property", id=id)


@mcp.tool()
async def furnished_finder_photos(id: str) -> dict:
    """Photos of a Furnished Finder property by property ID."""
    return await _get("furnished_finder/photos", id=id)


@mcp.tool()
async def furnished_finder_availability(id: str) -> dict:
    """Availability calendar of a Furnished Finder property by property ID."""
    return await _get("furnished_finder/availabilityOfProperty", id=id)


@mcp.tool()
async def furnished_finder_coordinates(id: str) -> dict:
    """Latitude/longitude of a Furnished Finder property by property ID."""
    return await _get("furnished_finder/coordinates", id=id)


@mcp.tool()
async def furnished_finder_location_suggestions(q: str) -> dict:
    """Furnished Finder location autocomplete for free text, e.g. 'Austin, TX'."""
    return await _get("furnished_finder/locationSuggestions", q=q)


# ---------------- Google Maps ----------------

@mcp.tool()
async def google_maps_search(name: str, location: str) -> dict:
    """Google Maps business listings (name, address, phone, website, rating, reviews...) for a keyword and location,
    e.g. name='coffee shops', location='Austin, TX'."""
    return await _get("google_maps/scrape", name=name, location=location)


# ---------------- Async tasks (price chunking, bulk search) ----------------

CHUNK_WAIT_SECONDS = 75  # stay under Cloudflare's 100 s limit on the hosted server


@mcp.tool()
async def get_task_status(task_id: str) -> dict:
    """Status of a background task started by zillow_price_chunks or people_search_bulk_start
    (PENDING, STARTED, SUCCESS, FAILURE). `is_completed` is true when the result is ready."""
    return await _request("GET", "api/task/status/", {"task_id": task_id})


@mcp.tool()
async def get_task_result(task_id: str) -> dict:
    """Result of a finished background task. Check get_task_status first; large bulk results can be long."""
    return await _request("GET", "api/task/result/", {"task_id": task_id})


@mcp.tool()
async def list_tasks(limit: int = 20) -> dict:
    """The user's most recent background tasks (id, type, status, inputs, dates), newest first. Results are not included:
    use get_task_result for that."""
    body = await _request("GET", "api/tasks/", {})
    tasks = (body.get("data") or {}).get("tasks") if body.get("is_success") else None
    if tasks is None:
        return body
    return {"is_success": True, "message": "success",
            "data": {"tasks": [{k: v for k, v in t.items() if k != "data"} for t in tasks[:limit]]}}


def _chunk_urls(url: str, result) -> dict:
    """Adds a ready-to-use zillow_search_listing URL to every price chunk."""
    if not isinstance(result, dict) or not isinstance(result.get("chunks"), list):
        return {"chunks": result}
    if not result["chunks"]:
        return {**result, "note": "Zillow returned no listings for this search. Copy the URL from the browser's address bar "
                                  "after the map has loaded (it must contain mapBounds), then try again."}
    parsed = urlparse(url)
    qs = {k: v[0] for k, v in parse_qs(parsed.query).items()}
    try:
        state = json.loads(qs["searchQueryState"])
    except (KeyError, ValueError):
        return {**result, "note": "The URL has no searchQueryState, so per-chunk URLs could not be built. "
                                  "Apply the search on zillow.com and use the URL from the address bar."}
    # same rule the scraper uses: rent searches filter on monthlyPayment, sale searches on price
    price_key = "monthlyPayment" if ("/rentals/" in url or "/for_rent/" in url) else "price"
    state.pop("pagination", None)
    for c in result["chunks"]:
        s = json.loads(json.dumps(state))
        s.setdefault("filterState", {})[price_key] = {"min": c["chunkMinPrice"], "max": c["chunkMaxPrice"]}
        c["url"] = parsed._replace(query=urlencode({**qs, "searchQueryState": json.dumps(s, separators=(",", ":"))})).geturl()
    return {**result, "next_step": "Call zillow_search_listing with each chunk's url to get all listings."}


@mcp.tool()
async def zillow_price_chunks(url: str) -> dict:
    """For Zillow searches with more results than one page returns: splits the search into price ranges of at most
    ~1000 listings each, and gives a zillow_search_listing URL for every range. url is a zillow.com search URL with
    searchQueryState (copy it from the browser after the map loads). Runs as a background task: waits up to ~75 s, otherwise returns task_id; then call
    zillow_price_chunks_result with the same url."""
    body = await _get("zillow/priceChunks", url=url)
    task_id = (body.get("data") or {}).get("task_id") if body.get("is_success") else None
    if not task_id:
        return body
    for _ in range(CHUNK_WAIT_SECONDS // 5):
        await asyncio.sleep(5)
        st = await get_task_status(task_id)
        state = (st.get("data") or {}).get("status")
        if state == "SUCCESS":
            return await zillow_price_chunks_result(task_id, url)
        if state in ("FAILURE", "REVOKED"):
            return await get_task_result(task_id)
    return {"is_success": True, "data": {"task_id": task_id, "status": "running"},
            "message": "Still running. Call zillow_price_chunks_result with this task_id and the same url in a minute."}


@mcp.tool()
async def zillow_price_chunks_result(task_id: str, url: str) -> dict:
    """Result of a zillow_price_chunks task, with a zillow_search_listing URL per price range. url = the original search URL."""
    body = await get_task_result(task_id)
    data = body.get("data") or {}
    if not body.get("is_success") or data.get("task_status") != "SUCCESS":
        return body
    return {"is_success": True, "message": "success", "data": _chunk_urls(url, data.get("result"))}


class PersonSearch(BaseModel):
    search_by: Literal["name", "phone", "address", "id"]
    name: Optional[str] = None
    location: Optional[str] = None
    phone: Optional[str] = None
    address: Optional[str] = None
    id: Optional[str] = None


def _searches_xlsx(searches: list[PersonSearch]) -> dict:
    """The bulk endpoints take a spreadsheet upload; build it in memory."""
    cols = ["search_by", "name", "location", "phone", "address", "id"]
    wb = Workbook()
    ws = wb.active
    ws.append(cols)
    for s in searches:
        ws.append([getattr(s, c) for c in cols])
    buf = io.BytesIO()
    wb.save(buf)
    return {"file": ("searches.xlsx", buf.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}


@mcp.tool()
async def people_search_bulk_estimate(searches: list[PersonSearch]) -> dict:
    """Checks a list of people searches before running them: valid rows, problems per row, total credit cost,
    credits left after, and estimated time. Free. Use it before people_search_bulk_start and show the cost to the user."""
    return await _request("POST", "v1/scrapers/people_search/bulkList/calculate", {}, files=_searches_xlsx(searches))


@mcp.tool()
async def people_search_bulk_start(searches: list[PersonSearch]) -> dict:
    """Runs many people searches as one background task (about 10 s per search; results are also emailed to the user).
    Spends credits for every valid row, so confirm the cost from people_search_bulk_estimate with the user first.
    Returns task_id: poll get_task_status, then get_task_result."""
    return await _request("POST", "v1/scrapers/people_search/bulkList/start", {}, files=_searches_xlsx(searches))


# ---------------- Zillow batch ----------------

@mcp.tool()
async def zillow_scrape_batch(inputs: list[str]) -> dict:
    """Scrapes many Zillow inputs in one call. Each input can be a zpid ('66288024'), a property page URL
    (...zillow.com/homedetails/..._zpid/), a search URL with searchQueryState, or a region page like
    'https://www.zillow.com/riverside-county-ca/'. Credits are charged per input; the call fails up front if the plan
    can't cover all of them."""
    body = await _request("POST", "v1/scrapers/zillow/scrape/", {}, json_body={"inputs": inputs})
    data = body.get("data")
    if isinstance(data, dict) and "json" in data:
        body["data"] = data["json"]  # drop the duplicate table view the dashboard uses
    return body


# ---------------- Account ----------------

@mcp.tool()
async def account_info() -> dict:
    """The user's Scrapeak plan: plan name, monthly credits, used and remaining credits, renew date, and the scrapers
    available to them. Use it to answer "how many credits do I have left?"."""
    body = await _request("GET", "api/user_info/", {})
    d = body.get("data")
    if not body.get("is_success") or not isinstance(d, dict):
        return body
    return {"is_success": True, "message": "success", "upgrade_url": UPGRADE_URL, "data": {
        "name": d.get("name"), "email": d.get("email"), "plan": d.get("user_plan"),
        "available_scrapers": [{"name": x.get("name"), "description": x.get("description")} for x in d.get("available_scrapers") or []],
    }}


# ---------------- Scheduled tasks (weekly Zillow -> Google Sheets) ----------------

SHEETS_SERVICE_EMAIL = "sheets-writer@scrapeak-prod.iam.gserviceaccount.com"


def _schedule_body(task_name, zillow_url, google_sheet_url, sheet_tab_name, on_existing, scrape_detailed_contact_info):
    return {"task_name": task_name, "zillow_listing_input": zillow_url, "spreadsheet_link": google_sheet_url,
            "spreadsheet_tab_name": sheet_tab_name, "update_or_skip": on_existing,
            "scrape_detailed_contact_info": scrape_detailed_contact_info}


@mcp.tool()
async def list_scheduled_tasks() -> dict:
    """The user's scheduled automations (weekly Zillow search -> Google Sheet): id, name, frequency, last run, status."""
    return await _request("GET", "api/scheduled_tasks/", {})


@mcp.tool()
async def create_scheduled_task(
    task_name: str,
    zillow_url: str,
    google_sheet_url: str,
    sheet_tab_name: str = "Sheet1",
    on_existing: Literal["skip", "update"] = "skip",
    scrape_detailed_contact_info: bool = False,
) -> dict:
    """Creates a weekly automation that scrapes a Zillow search and writes the listings into a Google Sheet.
    - zillow_url: zillow.com search URL with searchQueryState, or a region page like https://www.zillow.com/austin-tx/
    - google_sheet_url: the sheet must be shared (Editor) with sheets-writer@scrapeak-prod.iam.gserviceaccount.com; tell the user this
    - on_existing: what to do when a listing (same zpid) is already in the sheet
    - scrape_detailed_contact_info: also fetch agent/owner contact details (uses more credits)"""
    body = await _request("POST", "api/create_scheduled_task/", {},
                          json_body=_schedule_body(task_name, zillow_url, google_sheet_url, sheet_tab_name, on_existing, scrape_detailed_contact_info))
    if body.get("is_success"):
        body["reminder"] = f"Share the Google Sheet with {SHEETS_SERVICE_EMAIL} as Editor, or the task can't write to it."
    return body


@mcp.tool()
async def update_scheduled_task(
    task_id: str,
    task_name: str,
    zillow_url: str,
    google_sheet_url: str,
    sheet_tab_name: str = "Sheet1",
    on_existing: Literal["skip", "update"] = "skip",
    scrape_detailed_contact_info: bool = False,
) -> dict:
    """Replaces every setting of a scheduled task (same fields as create_scheduled_task). Read the current values with
    list_scheduled_tasks first and pass the unchanged ones back."""
    return await _request("POST", "api/update_scheduled_task/", {}, json_body={
        "task_id": task_id, **_schedule_body(task_name, zillow_url, google_sheet_url, sheet_tab_name, on_existing, scrape_detailed_contact_info)})


@mcp.tool()
async def delete_scheduled_task(task_id: str) -> dict:
    """Deletes a scheduled task permanently. Confirm with the user first."""
    return await _request("POST", "api/delete_scheduled_task/", {}, json_body={"task_id": task_id})


@mcp.tool()
async def run_scheduled_task(task_id: str) -> dict:
    """Runs a scheduled task now instead of waiting for its weekly run. The user gets an email when it finishes."""
    return await _request("POST", "api/run_scheduled_task/", {}, json_body={"task_id": task_id})


@mcp.tool()
async def scheduled_task_history(task_id: str) -> dict:
    """Past runs of a scheduled task and their results."""
    return await _request("POST", "api/scheduled_task_history/", {}, json_body={"task_id": task_id})


# ---------------- County datasets ----------------

@mcp.tool()
async def list_county_datasets() -> dict:
    """US county property datasets in development (foreclosures, pre-foreclosure / lis pendens, tax delinquent, probate...)
    that users have requested. `joined` = the user already requested it; `my_types` = the types they asked for."""
    return await _request("GET", "api/datasets/county_request/", {})


@mcp.tool()
async def request_county_dataset(state: str, county: str, data_types: list[str]) -> dict:
    """Requests a US county property dataset; the user is emailed when it is ready. Asking again for the same county
    replaces the chosen types.
    - state: 2-letter code, e.g. 'TX'
    - county: county name, e.g. 'Harris'
    - data_types: any of 'Foreclosures', 'Pre-foreclosure (Lis Pendens)', 'Tax Delinquent', 'Probate', or another type in plain words"""
    return await _request("POST", "api/datasets/county_request/", {},
                          json_body={"state": state, "county": county, "data_types": data_types})


def main():
    mcp.run()


if __name__ == "__main__":
    main()
