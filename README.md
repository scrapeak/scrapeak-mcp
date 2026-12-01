# Scrapeak MCP Server

<!-- mcp-name: com.scrapeak/mcp -->

Give Claude, ChatGPT, Cursor or any MCP client live data from **Zillow**, **Google Maps**, **Furnished Finder** and **US people records**.

Ask things like:
- "Find coffee shops in Austin, TX with their phone numbers and ratings"
- "What is the Zillow zpid of 123 Main St, Dallas, TX, and who owns it?"
- "Show comps for zpid 66288024 and tell me if the list price is fair"
- "Furnished rentals in Nashville, TN under $2,500 a month, available in March"
- "Find the phone number of John Smith in Dallas, TX"

## 1. Get an API key

Sign up at [app.scrapeak.com](https://app.scrapeak.com/?utm_source=mcp-readme) (free plan included) and copy your key from **Settings**.

## 2. Connect

### Hosted (no install)

Use this URL anywhere you can add a remote MCP server or custom connector (claude.ai, ChatGPT, Cursor, Windsurf...):

```
https://app.scrapeak.com/mcp?api_key=YOUR_API_KEY
```

Clients that support headers can use `https://app.scrapeak.com/mcp` with `Authorization: Bearer YOUR_API_KEY` instead.

**Claude Code:**

```bash
claude mcp add --transport http scrapeak https://app.scrapeak.com/mcp --header "Authorization: Bearer YOUR_API_KEY"
```

### Local (stdio)

Needs [uv](https://docs.astral.sh/uv/). For Claude Desktop (`claude_desktop_config.json`), Cursor (`.cursor/mcp.json`) and similar:

```json
{
  "mcpServers": {
    "scrapeak": {
      "command": "uvx",
      "args": ["scrapeak-mcp"],
      "env": { "SCRAPEAK_API_KEY": "YOUR_API_KEY" }
    }
  }
}
```

## Tools

| Tool | What it returns |
|---|---|
| `zillow_property` | Property details by zpid |
| `zillow_property_with_comps` | Property details + comparables |
| `zillow_owner_of_property` | Owner info |
| `zillow_search_listing` | Results of a zillow.com search URL |
| `zillow_location_suggestions` | Location autocomplete |
| `zillow_zpid_by_address` | zpid from a street address |
| `people_search` | US people records by name, phone, address or ID |
| `furnished_finder_listing` | Listings by city, URL or coordinates |
| `furnished_finder_property` / `_photos` / `_availability` / `_coordinates` | Details of one property |
| `furnished_finder_location_suggestions` | Location autocomplete |
| `google_maps_search` | Businesses for a keyword + location |

Each call uses credits from your Scrapeak plan, same as the REST API. Results include your remaining credits.
Need more? [See plans](https://app.scrapeak.com/dashboard/plans?utm_source=mcp-readme).
