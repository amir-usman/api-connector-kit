# Examples

Worked examples with placeholder details only — copy one, enter your
own details, and it works. Never put a real token in these files;
secrets live in environment variables.

- `github-api.config.json` — bearer-token API (GitHub-style):
  `export GITHUB_API_TOKEN=<your-token>` then
  `python3 bin/api_connector.py doctor --config examples/github-api.config.json`
- `weather-api.config.json` — API-key-header API with a daily budget
  guard, so a runaway loop cannot burn your quota:
  `export WEATHER_API_KEY=<your-key>`

Then generate a ready Muse connector from either config:

```bash
python3 bin/api_connector.py generate-connector --config examples/github-api.config.json
```
