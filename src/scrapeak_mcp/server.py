"""Scrapeak MCP server: exposes the public Scrapeak API (https://app.scrapeak.com/v1/scrapers/...) as MCP tools.

Every call is charged to the user's own Scrapeak account. The key comes from SCRAPEAK_API_KEY (local/stdio)
or, on the hosted server, from the request (see http_app.py).
"""
import logging
import os
from contextvars import ContextVar
from typing import Literal, Optional

import httpx
from mcp.server.mcpserver import MCPServer

API_BASE = os.environ.get("SCRAPEAK_API_BASE", "https://app.scrapeak.com/v1/scrapers")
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
            r = await client.get(f"{API_BASE}/{endpoint}", params=params)
        except httpx.HTTPError as e:
            return {"is_success": False, "message": f"Request failed: {e}"}
    if r.status_code == 429:
        return {"is_success": False, "message": "Rate limit exceeded. Wait a few seconds and try again, or upgrade for a higher rate limit.",
                "upgrade_url": UPGRADE_URL}
    try:
        body = r.json()
    except ValueError:
        return {"is_success": False, "message": f"HTTP {r.status_code}: unexpected response"}
    return _add_links(body)


def _add_links(body: dict) -> dict:
    """Point the user to the page that fixes the problem: a plan upgrade or a new account."""
    if not isinstance(body, dict) or body.get("is_success"):
        return body
    msg = (body.get("message") or "").lower()
    if "quota" in msg or "expired" in msg:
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


def main():
    mcp.run()


if __name__ == "__main__":
    main()
