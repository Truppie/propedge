# propedge

Compare NFL, NBA, NHL and college football prop lines on **Kalshi** and **Polymarket** with what each
player has actually done this season, and rank the markets where the two disagree most.

```
venue lg  date  player             stat     line  bid  ask model  L10   avg    L5 pick cost   edge   ¼K  flags
kalsh nfl 12-13 Garrett Wilson     rec_yds  49.5  49¢  50¢   67%  60%  69.6  69.6 YES   52¢ +15.0¢ 7.8%
kalsh nba 12-10 Goga Bitadze       pra      14.5  61¢  62¢   30%  50%  10.4  13.2 NO    41¢ +28.8¢ 12.2% role+ news?
```

Data comes from free public APIs, and no account or API key is needed:

| What | Source |
|---|---|
| Player game logs (current season) | ESPN site API (`site.web.api.espn.com`) |
| Kalshi prop markets + order book top | `api.elections.kalshi.com/trade-api/v2` |
| Polymarket prop markets + order book top + fee schedule | `gamma-api.polymarket.com` |
| Pregame betting line (total, spread) for the simulation | ESPN scoreboard (`site.api.espn.com`) |

## Website (GitHub Pages)

`site/` is a static dashboard. It has:

* a sortable, filterable table of every market;
* a panel per player with the simulated distribution;
* a game-by-game chart;
* a pricer for any line.

A GitHub Action (`.github/workflows/site.yml`) runs the model every 30 minutes and publishes the result
to GitHub Pages. Nothing needs a server.

### Set it up

1. Create a **public** repo on GitHub and push this folder to its `main` branch. Free plans
   need a public repo for Pages, and scheduled Actions are free there.
2. In the repo, go to **Settings → Pages → Build and deployment → Source** and choose **GitHub Actions**.
3. Open the **Actions** tab → **Update site** → **Run workflow**, or just push.

The site appears at `https://<your-username>.github.io/<repo-name>/` and then refreshes every 30 minutes.

* **Run more or less often:** edit the `cron` line in the workflow. GitHub may delay scheduled runs by a few minutes.
* **Inactive repos:** GitHub pauses schedules in a public repo after 60 days with no commits. Re-enable them on the Actions tab.
* **If a run fails** (say one venue's API is down), the last good version stays online. A single venue or league failing is skipped with a warning; it doesn't fail the run.

### Track record (Pick history and Parlay history tabs)

**Pick history:** every MONEY MAKERS pick is logged the first time it appears, at the price shown then.

**Parlay history:** shows only the parlays you mark with **Track this parlay** in the Parlay builder.
Those are saved in your browser (localStorage), so they're per device, and clearing site data removes them.

**Grading:** each update also records the final stat line for every player who had a market. These
results are kept for 21 days and published in `data/history.json`:

* MONEY MAKERS picks are graded from them on the server.
* Your tracked parlays are graded from them in your browser.
* A player who doesn't play voids the leg.
* In a parlay, void legs drop out and the payout shrinks to the remaining legs.

The tabs show:

* the record
* the win rate next to what the model expected
* profit and ROI (for parlays, at the stake you entered)
* win rate by payout range

**Storage:** the server-side record is a single `history.json` kept on a separate `history` branch,
which the workflow updates. Delete that branch to reset it. Locally, it lives at `site/data/history.json`.

### Preview locally

```bash
python -m propedge export --out site/data
python -m http.server 8000 -d site      # then open http://localhost:8000
```

`site/data/` is generated, so it's in `.gitignore`. The Action builds it fresh on every run.

## Install

Python 3.9+ with `requests` and `numpy`:

```bash
pip install -r requirements.txt
```

## Commands

### `scan`: rank every open prop by edge

```bash
python -m propedge scan                                  # all leagues, both venues
python -m propedge scan -l nba -v kalshi --min-edge 0.05
python -m propedge scan -l nfl --stat rec_yds --hide-flagged
python -m propedge scan --player "Jalen Brunson"
python -m propedge scan -l nhl --date 2026-12-11 --csv nhl.csv
```

Columns:

* **bid / ask**: the top of the YES (over) order book, in cents.
* **model**: the estimated P(over). This comes from the simulation by default; `--model stat` uses the stat model.
* **L10**: hit rate over the last 10 games at this line.
* **avg / proj**: season average and the simulated mean for this game.
* **game**: implied team total ÷ the player's usual team score (`×1.08` = an 8% higher-scoring game expected; `-` = no line yet).
* **pick / cost**: the better side and what it costs per $1 contract, taker fee included.
* **edge**: model probability minus cost. This is the expected profit per $1 contract *if the model is right*.
* **¼K**: quarter-Kelly stake as a % of bankroll.

`--csv` writes every evaluated market, with extra columns, for your own filtering.

### `sim`: simulate a player's next game

```bash
python -m propedge sim "Jalen Brunson" -l nba --lines "pts=25.5,ast=6.5,threes=2.5"
python -m propedge sim "Josh Allen" -l nfl --lines "pass_yds=229.5,rush_yds=34.5,tds=0.5"
python -m propedge sim "Connor McDavid" -l nhl --date 2026-12-10
```

This plays the player's next game 20,000 times and prints, for every stat:

* the season average
* the simulated mean and the 10th/25th/50th/75th/90th percentiles
* for lines you pass with `--lines`, the probability of the over and its fair price

The game header shows the opponent, the betting line, and the implied team total compared
with the player's usual games.

### `picks`: MONEY MAKERS

```bash
python -m propedge picks
```

This lists up to 5 of the strongest picks, and fewer (even none) when fewer qualify. The site shows the
same list on its **MONEY MAKERS** tab. A pick must pass every check:

* **Win chance at least 50%.** Win chance is the model's probability pulled halfway toward the market
  price. Markets are sharp, and big disagreements usually mean news the model can't see.
* **Both models agree.** The simulation and the stat model both favor the side.
* **No wild disagreement.** The model is within 15 points of the market.
* **Recent form agrees.** The last 10 games back the side.
* **No flags.**
* **Market quality.** At least 3¢ edge after fees, a spread of 6¢ or less, a price of 25–85¢, and at least 8 games played.
* **Context.** A sportsbook line is posted for the game.
* **Spread out.** At most one pick per player and per game.

### `parlay`: the most likely parlay for a target payout

```bash
python -m propedge parlay --target 2.7               # ~2.7x, up to 4 legs, both venues
python -m propedge parlay --target 4 -v kalshi --max-legs 5
python -m propedge parlay --target 3 --min-leg-win 0.75 --dates 2026-12-13   # safer legs, one slate
```

At a fixed payout, the most likely parlay is the one with the most combined edge, so the builder
searches for the legs with the largest total log(win chance / price) whose payout lands within ±5% of
the target. Legs follow these rules:

* one per game and one per player, so they're close to independent;
* no flagged rows;
* +EV on the market-anchored win chance.

It skips legs whose games have already started and shows the best 3 options. Each alternative shares
at most one leg with a better option, so the three are real alternatives.

The site's **Parlay builder** tab runs the same search in your browser. Inputs:

* **Payout:** `2.7`, `2.7x` or American odds like `+170`.
* **Legs:** minimum and maximum number of legs, up to 12.
* **League and venue.**
* **Games window:** today, the next 3 days, or all.
* **Minimum win chance per leg:** for safer parlays.
* **Accuracy:** how close to the payout it must land (±2–10%).
* **Stake:** shows your return and a quarter-Kelly suggested stake.

A payout box beside the form shows the target as a multiplier, American odds, break-even chance and return on your stake. Each result shows its own payout box.

Each leg shows the simulation, stat model, market and last-10 numbers behind it:

* 📌 locks a leg into every parlay.
* ✕ swaps a leg out.

The parlays rebuild around your choices. **Copy legs** puts the parlay on your clipboard for
entering it on the venue. **Track this parlay** adds it to Parlay history.

Payout assumes the parlay costs the product of the leg prices. Kalshi combo quotes can differ.
Polymarket has no parlay product, so there you'd buy legs separately.

### `player`: look closely at one line

```bash
python -m propedge player "Nikola Jokic" -l nba -s pts --line 27.5 --price 0.52 --venue kalshi
python -m propedge player "CeeDee Lamb" -l nfl -s rec_yds --line 74.5 --price -115
python -m propedge player "Vasilevskiy" -l nhl -s saves --line 24.5 --opp BOS
```

This shows:

* Season, L10 and L5 averages and hit rates.
* Home/away splits and, with `--opp`, vs. that opponent.
* The current over/under streak.
* The recent game log.
* The stat model's and the simulation's probabilities, and the fair price in cents and American odds. `--model stat` makes the fair price use the stat model instead of the simulation.
* The edge on each side at the `--price` you give. Accepted forms: `0.55`, `55c` or American odds `-120`.

**Line convention:** "over" means strictly above the line. A Kalshi "25+" market is line `24.5`.

### `backtest`: is the model honest?

```bash
python -m propedge backtest -l nba -s pts --players "Nikola Jokic,Jalen Brunson,Luka Doncic"
```

This walks forward through this season. Each game is predicted using only the games before it, at
lines placed around the player's running average. It then reports the Brier score (lower is
better) next to two baselines, the raw season hit rate and a constant guess, plus a calibration
table. Free historical market prices aren't available, so this tests the probabilities, not
profitability.

### `stats`: list stat keys

`python -m propedge stats`

* **NBA:** `pts reb ast threes stl blk tov ftm pra pr pa ra stocks dd td min`
* **NFL:** `pass_yds pass_td pass_att pass_cmp ints rush_yds rush_att rush_td rec targets rec_yds rec_td rr_yds tds long_rec`
* **NHL:** `goals ast pts sog ppp toi saves ga sa`

## College football

Neither venue offers college football **player** props, so the college coverage is mostly team props:

* **Kalshi:** lists **team props** such as team points scored and team rushing yards, which go up
  game by game during the season and for bowls.
* **Polymarket:** has only game lines.

The `cfb` league prices Kalshi's team props, and picks up college player props automatically if either venue lists them.

```bash
python -m propedge scan -l cfb
python -m propedge sim "Navy" -l cfb --team --lines "team_pts=20.5,team_rush_yds=249.5"
python -m propedge player "Texas" -l cfb -s team_rush_yds --line 149.5
```

Team stats come from ESPN box scores. Each game's closing DraftKings line is stored alongside, so a
team's usual expected score is known.

* **Points** are centered on the upcoming game's implied team total.
* **Yards and volume** come from the team's games, scaled by the implied total vs. its usual
  expected total and shifted by game script (a favorite runs more).
* **Shrinkage:** each team's averages are pulled halfway to the FBS average.

That shrinkage setting won a walk-forward test on **1,000 settled Kalshi team-rushing-yard markets**.
Each market was predicted using only the team's earlier games and the real closing line. Lower Brier is better:

| | Brier |
|---|---|
| Simulation, shrink ½ (used) | **0.174** |
| Stat model | 0.181 |
| Simulation, no shrink | 0.183 |
| Constant, with hindsight | 0.214 |

ESPN's box-score rushing yards matched Kalshi's settlement on all 1,000 markets. The model still leans
slightly toward the over in that sample: it predicted 36% overs on average, and 31% happened. Team
points mostly echo the sportsbook line, so expect little edge there.

## How the simulation works (default model)

Instead of fitting one curve to a stat's totals, each simulated game builds the stat from its parts:

| League | Chain |
|---|---|
| NBA | minutes → per-minute 2PM, 3PM, FTM, REB, AST, STL, BLK, TOV → points = 2·2PM + 3·3PM + FTM. Combos and double/triple-doubles come from the same simulated game, so their correlations are right. |
| NFL | pass attempts / carries / targets → completions / catches → yards per catch (one draw per catch, which also gives longest reception) → TDs per carry / catch / attempt |
| NHL | ice time → shots → goals via shooting % ; assists per minute. Goalies: shots faced → saves via save % |

Uncertainty is layered:

* **Rates:** rates are drawn from Bayesian posteriors over recency-weighted games, so a short sample is less certain. Rare events (TDs, goals, assists) are pulled toward the player's season rate, and that rate is pulled toward a league rate.
* **Form:** night-to-night swings beyond simple chance are measured from the player's own log.
* **Game context:** from the DraftKings line on ESPN.
  * The **implied team total** scales production. For example, NBA scoring rates move about 0.7% for each 1% change in expected team points, and NFL TD rates move one-for-one.
  * The **spread** drives game script. NBA starters lose minutes in blowouts and reserves gain them. NFL teams expected to lead run more and throw less.

  With no line posted yet, the context is neutral and the simulation reproduces the player's season profile.

The effect sizes for game context are league-wide assumptions, set as constants at the top of
`propedge/sim.py`. They are not fitted per player.

### Backtest: simulation vs. stat model

These are walk-forward results on this season's games, so each prediction uses only earlier games. Lines are placed around the
player's running average. Brier score is the average squared error of the probabilities; lower is better.

| Stat (players) | Simulation | Stat model | Raw hit rate |
|---|---|---|---|
| NBA points (15 stars) | **0.196** | 0.199 | 0.201 |
| NBA PRA | **0.168** | 0.170 | 0.172 |
| NFL receptions (15 WR/TE) | **0.207** | 0.219 | 0.231 |
| NFL receiving yards | **0.232** | 0.239 | 0.244 |
| NFL rushing yards (12 RB) | **0.230** | 0.241 | 0.252 |
| NFL passing TDs (12 QB) | **0.229** | 0.240 | 0.265 |
| NHL shots on goal (15 skaters) | **0.217** | 0.220 | 0.225 |
| NHL points | **0.229** | 0.238 | 0.239 |
| NHL goalie saves (10) | **0.193** | 0.198 | 0.200 |

The simulation beat the stat model on almost every stat tested. Two caveats:

* **Rare-event props are close to coin flips for every method.** This covers anytime TDs, NHL goals and NHL assists.
* **The game-line adjustment itself isn't in this test.** ESPN doesn't keep historical lines, so the backtest runs with neutral context.

To check a stat yourself:

```bash
python -m propedge backtest -l nfl -s rec --players "Puka Nacua,CeeDee Lamb"
```

## The stat model (`--model stat`)

1. **Recency weighting.** Each game is weighted by `0.5 ** (games_ago / half_life)`. The default half-life is 10 games; set it with `--half-life`, where 0 weights all games equally.
2. **Distribution fit** on the weighted mean and variance:
   * Count stats (points, rebounds, goals, TDs, saves …) use a **negative binomial**, falling back to Poisson.
   * Skewed yardage (receiving yards, rush+rec yards, longest reception) uses a **gamma**.
   * Passing and rushing yards and minutes use a **normal**.

   The variance is widened for small samples. A stat never recorded this season is floored at half an event over the sample, so "0 TDs in 12 games" doesn't become 0%.
3. **Blend.** The weighted empirical hit rate is smoothed toward the fitted probability, with the fit worth 6 games of evidence (`--prior`). The result is clamped to 1–99%.

Fees are included in `cost`:

* **Kalshi:** `0.07·p·(1−p)` per contract.
* **Polymarket:** each market's published `feeSchedule` (sports is currently `0.05·p·(1−p)`, taker only). Override it with `--poly-fee`.

## Model features and how each was tested

Each feature was tested on this season's games before it went live, using only information
available before each game. Lower Brier scores are better.

| Feature | Status | Evidence |
|---|---|---|
| **Market log and model check** | On | Every market's last pre-game price and result is logged. The **Model check** tab scores the model against the closing market. The weight given to the model vs. the market (`TRUST`, default 0.5) is re-fitted from these results once 1,000 markets are graded. |
| **Price movement** | On | A **Move** column shows the 6-hour change. Rows get a `moved` flag when the price moves 8¢+ against the model's side. |
| **Last season early on** | On | With fewer than 10 games this season, the end of last season is added. Games 3–9: Brier 0.248 → **0.238**. |
| **Rest (back-to-backs, short weeks)** | NBA and NHL on, NFL off | NBA 0.2299 → 0.2297 and NHL 0.2238 → 0.2236 on games with unusual rest. NFL got worse (0.2262 → 0.2282). |
| **Opponent defense by position** | Off | Made predictions worse in every league (NBA 0.2293 → 0.2301, NHL 0.2287 → 0.2294). The betting line already captures most of it. Re-test with `python -m propedge adjust-check -l nba`. |
| **Injuries** | On (NBA, NFL, NHL) | ESPN injury report. Out, Doubtful and IR players are flagged `out`; Questionable players are flagged `inj?`. Both are kept out of MONEY MAKERS and parlays. |
| **Teammate out** | NBA and NFL on | Past games without the injured teammate count double. On games where a key teammate sat: NFL 0.2149 → **0.2123**, NBA 0.2268 → 0.2267. Heavier weights (×3, ×5) were worse. |
| **Same-game parlays** | Opt-in checkbox | Players in one game share simulated game flow, and a QB shares a passing-game factor with his receivers. This is tuned to the measured +0.20 correlation between QB and WR yards. Teammates' NBA points correlate −0.03 in the data, so they get no extra link. Win chance uses each pair's correlation, and payout is estimated as a correlation-priced combo. |
| **Weather (NFL, college)** | On, assumed effects | Open-Meteo forecast at outdoor stadiums. Wind above 10 mph, rain/snow and cold reduce passing and kicking, and shift volume to the run. These effects are assumptions (no free history of game weather), so watch the Model check. |
| **Alerts** | Off until set up | See below. |
| **Live prices** | Polymarket only | The site re-prices Polymarket rows in your browser on load and every 2 minutes. Kalshi's API doesn't allow browser requests, so Kalshi rows show prices from the last update. |

### Alerts for new MONEY MAKERS

In the repo, go to **Settings → Secrets and variables → Actions → New repository secret**, then add either or both:

* `NTFY_TOPIC`: any hard-to-guess name, like `propedge-7f3k2q`. Install the free **ntfy** app (ntfy.sh)
  and subscribe to the same topic. A notification arrives whenever a new MONEY MAKER appears, and tapping
  it opens the tab.
* `DISCORD_WEBHOOK_URL`: in a Discord channel, go to **Edit channel → Integrations → Webhooks → New webhook →
  Copy URL**.

### State between runs

The `history` branch holds three files:

* `history.json`: picks and the results archive.
* `markets.json.gz`: open markets with price snapshots.
* `market_log.csv.gz`: graded markets, kept 60 days.

Each run replaces the branch with a single fresh commit, so it never grows. Deleting the branch resets
everything. Locally, the same files live in `.state/`.

## Read this before trading

* **The model only sees box scores.** It knows nothing about injuries, who is starting, minutes
  limits, the opponent's defense, pace, weather, the Vegas spread or blowouts. Prediction-market
  prices *do* reflect those things. A big disagreement is usually the market knowing something.
  Two flags mark the most likely cases:
  * **`role+` / `role-`:** the player's last-5 minutes (NBA), ice time (NHL) or touches (NFL: pass attempts + carries + targets) moved 20% or more vs. the season average.
  * **`news?`:** the edge is 15¢ or more. Look for injury or lineup news before trusting it.

  `--hide-flagged` drops both. Even then, treat the list as *where to look*, not *what to buy*.
* **The simulation only adjusts for the betting line, not for lineups.** The total and spread capture pace, opponent strength and blowout risk, but not who is in or out. A teammate's injury that changes this player's role is still invisible.
* **Order books are often thin.** Check the displayed size on the venue, and use `--max-spread` (default 15¢) to skip wide books.
* **Kalshi start times are estimated.** Kalshi gives no start time, so it's estimated as the expected expiration minus 3 hours, and started games are skipped. Polymarket gives exact start times.
* **Prop market names can change.** Prop series names (Kalshi tickers, Polymarket `sportsMarketType`) are mapped in `propedge/markets.py`. If a venue adds a new prop type, add it there.
* Responses are cached under `~/.cache/propedge`: player game logs for 3 hours, ESPN player lookups for 7 days, market data for 2 minutes. Set `PROPEDGE_CACHE` to move it.

## Tests

```bash
python -m unittest discover -s tests
```

The tests are offline. They cover the distributions, the simulation's internal consistency (catches ≤ targets, goals ≤ shots, combos add up, context moves projections), betting-line parsing, fee math, ESPN parsing and market parsing with fixture data.
