# Weather-Prediction MCP Server + Agent

Homework for Day 3 (Agent Bricks + external MCP servers), modeled on the
[databricks-lakebase-app-day-3](https://github.com/EcZachly/databricks-lakebase-app-day-3)
reference pattern - same FastMCP + streamable-HTTP MCP server deployed as a
Databricks App, registered as an external MCP, and wired to a Databricks
Agent Bricks agent.

## Architecture

```
Agent Bricks agent (system prompt + tool routing)
        |
        v  (MCP: streamable HTTP)
weather-forecast MCP server (Databricks App)
  mcp_server/weather_mcp_server.py   <- thin @mcp.tool wrappers
  mcp_server/weather_broker.py       <- all HTTP calls + parsing
        |
        v
  Open-Meteo geocoding API  (location -> lat/lon, no key)
  National Weather Service API - api.weather.gov  (US weather, no key)
```

No dashboard app in this version (optional stretch, not built here) - just
the MCP server + Agent Bricks agent required by the assignment.

## Files

- `mcp_server/weather_mcp_server.py` - FastMCP server exposing 4 tools.
- `mcp_server/weather_broker.py` - adapter module: geocoding + NWS API calls,
  station lookup, forecast parsing, and the umbrella/travel recommendation logic.
- `mcp_server/app.yaml` / `mcp_server/requirements.txt` - Databricks App config.

## Tools

| Tool | Purpose |
|---|---|
| `get_current_weather(location)` | Latest observed conditions from the nearest NWS station |
| `get_forecast(location, days)` | Up to 7-day forecast: high/low, precip chance, summary |
| `get_travel_recommendation(location, date)` | Umbrella/outdoor-plans call, derived from precip chance (>40% umbrella, >70% reconsider plans) |
| `get_weather_alerts(location)` | Active NWS watches/warnings (stretch tool) |

Why two APIs: Open-Meteo's geocoding works fine from a Databricks App's
datacenter IP (unlike Nominatim, which blocks it - same issue you hit in the
weather RAG pipeline project). NWS has no geocoding of its own, only a
lat/lon-based `/points` lookup, so Open-Meteo resolves the place name first
and NWS supplies the actual US weather data.

## Setup

### 1. No API keys needed

Both Open-Meteo and NWS are free and keyless - the only thing to set is
`NWS_CONTACT_EMAIL` in `mcp_server/app.yaml`, which NWS requires in the
User-Agent header to identify API consumers (not a secret, just a courtesy
contact - put your real email in before deploying).

### 2. Install dependencies and run locally

```
cd mcp_server
pip install -r requirements.txt
python weather_mcp_server.py
```

Server listens on port 8000 (or `$PORT`/`$DATABRICKS_APP_PORT`).

### 3. Deploy as a Databricks App (Git folder, no CLI)

Same as Day 2/3: Workspace > Repos > add a Git folder pointing at your fork
of this repo, then **Compute > Apps > Create app > Custom**, name it e.g.
`weather-forecast-mcp`, and point its source at the Git folder's
`mcp_server/` subfolder (so it picks up `mcp_server/app.yaml`). Deploy, then
copy the app URL - you'll register it as an external MCP in the next step.

### 4. Register the MCP server as an external MCP

Follow [Connect agents to external MCPs and tools](https://docs.databricks.com/aws/en/agents/mcp-tools/connect-external):

1. **AI Gateway > MCPs > Add MCP** (or **Register external MCP**).
2. Paste the `weather-forecast-mcp` app URL as the server endpoint (streamable HTTP).
3. Name it e.g. `weather-forecast` and save - Databricks introspects the server
   and lists the 4 tools.

### 5. Build the Agent Bricks agent

1. **Agents > Agent Bricks > Create agent** > Custom LLM (a single tool-calling
   agent doesn't need the multi-agent supervisor type).
2. Under **Tools**, add the `weather-forecast` MCP server (all 4 tools).
3. System prompt:

   > You are a weather assistant. Only answer for locations you can resolve
   > via the tools - the tools cover US locations only. Always call a tool to
   > get weather data; never guess or make up temperatures, forecasts, or
   > precipitation chances. For "should I bring an umbrella" or "should I do X
   > outdoors" questions, call `get_travel_recommendation`, not just
   > `get_forecast`, so the answer includes the reasoning. If a tool call
   > returns an "error" field, tell the user what went wrong and ask them to
   > clarify the location rather than guessing what they meant.

4. **Evaluate and iterate** against sample prompts (see below), then deploy.

## Demo prompts

Paste 3+ of these (with the agent's tool calls + answers) into your submission:

- "Will it rain in Chicago tomorrow?"
- "Should I bring a jacket to Austin this weekend?"
- "What's the current weather in Seattle?"
- "Are there any weather alerts for Miami right now?"

## Notes

- US-only: NWS has no non-US coverage, so a location that geocodes fine
  (e.g. "Paris") but falls outside NWS's grid will return a clean `error`
  dict from every tool rather than a stack trace - the agent's system prompt
  tells it to surface that instead of guessing.
- `weather_broker.py` intentionally keeps every HTTP call and response-shape
  decision out of `weather_mcp_server.py`, same split as `alpaca_broker.py` /
  `alpaca_mcp_server.py` in the Day 3 reference repo.
- No secrets committed - there's nothing to commit, since neither API needs a key.
