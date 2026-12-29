# draft-coach-data

Collects Mythic+ Ranked games from the Brawl Stars API every 4 hours and turns them into win rates by map, matchup and teammate.

- `collect.py` reads recent battle logs and adds up results by day. It keeps 14 days.
- `build.py` turns those totals into `data.json` and tests its predictions on the newest full day.
- Results are on the `data` branch. No player names or tags are published. The list of tags to visit stays in the Actions cache.

The API key is a repository secret named `BS_API_KEY`. Never put it in a file here.

**When a new brawler comes out:** add its ID, name and class to `brawlers.json`. Until then it shows as "Brawler" and a number.

Run it by hand from **Actions > Collect Ranked games > Run workflow**. Run the tests with `python -m unittest discover tests`.

This material is unofficial and is not endorsed by Supercell. See Supercell's [Fan Content Policy](https://www.supercell.com/fan-content-policy).
