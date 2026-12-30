# Portfolio Manager

A local Streamlit app that **suggests** rebalancing trades for your accounts. It never connects to a broker and never places orders. Everything is stored in one local SQLite file, `data\portfolio.db` in the portable app. Run from source, it's `portfolio.db` in the `app` folder unless `PORTFOLIO_DB` points elsewhere.

## Portable app (start here)

1. Unzip this folder anywhere (Desktop, Documents, a USB stick). Keep the folder together.
2. Double-click **Portfolio Manager.bat**.
3. Your browser opens at http://localhost:8765 as soon as the app is ready.
4. To stop the app, click **Quit** at the bottom of the sidebar, which also closes the browser tab. Closing the black command window works too.

If the app is already open, starting it again just opens it in your browser. If another program is using port 8765, which the app needs, the window says so: close it and try again in a minute.

Nothing is installed on the PC. Python and every library live in the `python` folder. Your accounts, holdings, targets and settings are saved in `data\portfolio.db`: back up or copy that one file to keep your data.

The installed version and what's new are in ⚙️ Settings > About (or click the version at the bottom of the sidebar); the full history is in `CHANGELOG.md`. (Before 1.9.0 the app was called Portfolio Rebalancer: you can delete the old `Portfolio Rebalancer.bat`.)

If Windows SmartScreen warns about the .bat file, choose "More info" then "Run anyway".

## Updating

Choose **Check for updates** in ⚙️ Settings > About. It shows the newest release and what's new since yours. The app asks GitHub only when you choose it, unless you turn on *Check when the app starts*, which shows "Update available" beside the version in the sidebar. Nothing about your accounts is sent, and nothing is ever installed by itself. Both need *internet lookups* to be on in Settings > Market data.

**Install update** downloads the new version, checks that it arrived intact, backs up your data, replaces the program files and starts the app again. Your data stays as it is. If the new version doesn't start, the old one is put back. A bar shows the download, and the black window shows each step after that. Keep it open meanwhile. Each profile's backup is in `backups` as `portfolio-before-<version>-<date>.db`; the newest 5 are kept, and your other backups are left alone.

Now and then a version also needs a newer Python. The download is then larger, and a new black window finishes the update while the old one closes. If the update is cut off, for example by a power loss, the next start puts the old version back.

To update by hand, or from a version before 1.15.0:

1. Quit the app.
2. Delete the `app` folder, and `update-unfinished.txt` if it's there. Keep the `data` folder.
3. Unzip the app update from the [Releases page](https://github.com/cdeboda/portfolio-manager/releases) into this folder and let it replace the files it contains.

If the app still doesn't start, unzip the newest full zip somewhere else and replace the `app` and `python` folders with the ones in it. Delete the old folders first: files left from an older version could be used instead of the new ones.

## Setting it up from GitHub

The repository leaves out the bundled Python (it's large). Either download the ready-to-run full zip from the repository's [Releases page](https://github.com/cdeboda/portfolio-manager/releases), or, after downloading the code, double-click `Setup.bat` in the main folder. It downloads the same Python and libraries the full zip uses into a `python` folder (a few minutes, internet needed; nothing is installed on the PC). Then start the app with `Portfolio Manager.bat`.

## Run it from source (optional)

```bash
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cd app
streamlit run main.py
```

It opens at http://localhost:8765. Set `PORTFOLIO_DB=/path/to/file.db` to keep the database somewhere else.

## First-time setup

The **Getting started** steps above the tabs walk you through this and check each step off as you go. They disappear once you're set up.

1. **⚙️ Settings > Accounts.** Shortcut: on a new install, your first import creates the accounts named in the file (name and last 4, with Roth guessed from the name), so you can import first and just check the types here. Getting started then asks you to check the accounts and click **Accounts look right**. Later imports never add accounts on their own: rows for an account you don't have wait in Settings > Accounts. There you sort them **By account** (one line per account name in the file) or **By ticker** (one dropdown per holding, or set several at once). Send them to an account you have, a new one, or leave them waiting, then apply it all with one button. A whole account name from the file sent to one account is remembered, so the next import puts it there directly. Those links are listed under *Names from your files* in Settings > Accounts, where you can remove them. Or add each account you want to track by hand: a name, its tax type (Taxable or Roth), and optionally the last 4 digits of the account number (some accounts, like crypto exchanges, don't have one; the name is enough). Tick *Not rebalanced* for an account you never want trades for. Enter a *Goal amount* on any account (rebalanced or not) to track it as a savings goal, such as a house fund or an emergency fund; a goal date adds how much to save each month. Enter any uninvested cash.
2. **Holdings.** Enter holdings by hand on the Holdings tab, or import a CSV in ⚙️ Settings > Import. `app\defaults\sample_holdings.csv` shows the format: `account,last_4,symbol,shares,price,avg_cost,group`. Only `symbol` and `shares` are required. `account` is the account name and `last_4` is the last 4 digits of the account number (masked numbers like `...1234` work). Either one identifies the account; if both are given, `last_4` is used and the row is skipped if the name points at a different account. Exports from most brokers (Robinhood, Fidelity, Schwab, Vanguard, E*TRADE and others) import as-is: header names are matched loosely, title lines above the table and total, pending and disclaimer rows are skipped, a total cost basis column is turned into an average cost, and an account column holding both name and number (like `Roth IRA ••••5678`) is split into name and last 4. A broker's transaction history isn't holdings, so it's refused: export your positions instead. Rows with symbol `CASH` set the account's uninvested cash instead of becoming a holding.
3. **⚙️ Settings > Groups, then the Targets tab.** Click **Suggest groups** to fill in groups automatically (a built-in list of ~310 common ETFs and funds, including crypto and gold/commodity ETFs, then Yahoo Finance's fund category for anything else); review and apply. Or put each ticker in a group by hand (US Stocks, International Stocks, Bonds, Cash Equivalents for funds like SGOV, Crypto, Commodities for gold and other commodity funds, or your own), optionally choose a preferred ticker for buys, then set target percentages for each account on the Targets tab. Targets must add up to 100%.
4. **Targeting individual tickers (optional).** On the Targets tab, switch an account's *Target by* to *Individual tickers* to set a % per ticker instead of per group. You can add tickers you don't own yet. Group and ticker targets are both kept, so you can switch back. In the overall view, ticker-targeted accounts are rolled up by each ticker's group, unless every account targets tickers, in which case the overall view is by ticker.
5. **Activity (optional).** Add deposits, withdrawals, dividends, interest and trades on the Activity tab, or import them. They let Value over time show what your investments did without the money you added, count dividends and sold shares in Total return, and let the wash sale warning check trades you've placed.

## How it works

- **Accounts marked *Not rebalanced*** get no targets, trades or Cash to add. On the Overview tab they're listed under *All accounts* with that mark (and under *Savings goals* too if they have a goal amount).
- **Savings goals:** any account with a goal amount shows its progress, and with a goal date the monthly saving needed to get there on time. The ⚙️ in its header opens the goals table in Settings.
- **Accounts are rebalanced separately:** each account (for example a taxable brokerage account and a Roth IRA) has its own targets and its own trades.
- **Tabs:** Overview and Sectors show what you have; Holdings, Activity, Targets and Rebalance are where you act on it.
- **Overview tab** (opens first): at the top, a line says which accounts are out of balance (with a link to the Rebalance tab). *All accounts* (its ⚙️ opens Settings > Accounts) shows the total value of everything you hold (every account, including savings goals and accounts that aren't rebalanced, plus uninvested cash), its change from the last saved day, and the split into invested and cash, with one line per account and its share of the total. Your *Savings goals*, if you have any, sit beside it. Below, *Value over time* charts the total value of all your accounts (1W, 1M, 3M, 1Y or All, for every account or one you pick; hover for a day's value and how it changed from the previous day and since the start of the range).
- **Value over time:** the app saves each account's value once a day while it's open, keeping the day's latest values (after an import, a price refresh or an edit). Days you don't open the app have no point. The history is kept in `data\portfolio.db`, so backups include it. It shows value, not investment return: cash you add or take out counts as change. Turn off *Include deposits and withdrawals* to leave that out: the line starts at the real value on the first day shown, then moves only with your investments, and the percent is worked out day by day so a large deposit doesn't distort it. Dividends and interest stay in, and an account you add later counts as money added.
- **Rebalance tab account picker:** choose *All accounts* (overall view and every account) or a single account to see just its allocation and trades. New accounts appear in the picker automatically.
- **Overall table** (Rebalance tab, All accounts): the total distribution of every rebalanced account together. It compares with your combined targets if you set them (Targets tab, *Combined targets*), otherwise with the value-weighted mix of each account's targets. Trades are still suggested per account, since money can't move between a Roth and a taxable account.
- **Drift threshold** (in ⚙️ Settings) is in percentage points. In *Full rebalance* mode, if any group is out of band the whole account is brought back to target. If nothing is out of band, only the cash you add is invested.
- **Buy only** mode never sells. It puts the cash you add into underweight groups, in proportion to how far below target each one is. It also shows how much cash you'd need to hit every target exactly, or to get everything within the drift threshold, with a button to use that amount.
- **Tax labels:** every account's trades are marked Taxable or Roth in its heading (and per trade in the CSV download). Taxable sells use the positions with the smallest gain first (losses before gains), show an estimated realized gain when you've entered average cost, and remind you about holding period and wash-sale rules. Roth sells note there's no tax impact.
- **Wash sales:** when one account is told to sell a ticker at a loss and another to buy it, both accounts show a warning, a stronger one when the buy is in a Roth. It also checks the buys and sells on the Activity tab from the last 30 days: buying what you sold at a loss in a taxable account, and selling at a loss what you bought in any account. If a sell there has no realized gain, a short note says it could count. It only compares the same ticker, and can't see trades that aren't on the Activity tab, reinvested dividends or similar funds. Coins are left out. It needs average costs, and it isn't tax advice.
- **Total return** (Holdings tab): each ticker's gain or loss on what you paid (shares × average cost), in dollars and percent, and the account's total above the table. *Sort by* above the table changes the order, and *Columns* chooses which ones show. Names that aren't on the built-in list are looked up on Yahoo Finance once. Dividends recorded on the Activity tab are included, with their own column. Reinvested ones aren't counted twice, as they raise your average cost. Shares you've sold count too, with their own *Realized* column, when their sells are on the Activity tab with a realized gain; the percent then compares with what you paid for all of them. Tickers sold completely have no row, so they're only in the account's total, which names them. It needs a price and an average cost.
- **Activity** (its own tab): deposits, withdrawals, transfers between your accounts, dividends, interest, buys, sells and fees. Type them in or import a CSV. Above the table are the totals, with fees and realized gains, for every year or the one you pick; in All accounts, taxable and Roth gains are shown apart. Buys and sells are only a record: they never change your shares or the graph. A realized gain is only what the file says or you type, never worked out, and the totals say how many sells have none. Choose *Sells with no realized gain* to list them and fill them in, or *Possible repeats* for entries that are the same as another one, in case your file had a trade twice. Fees stay in the graph as a cost. Transfers count in one account and cancel out in All accounts, so record both sides. The app only sees new money when an account is imported or edited, so a deposit, withdrawal or transfer counts in the graph from the first such day on or after its date (*Counts from*, which you can change). For money moved before version 1.13.0, which didn't record those days yet, it looks for the day the account's value changed by about that much. Until then it shows as *Waiting*. Only entries since the graph's first day affect it.
- **Holdings with no price** count as $0, so that account's trades are held back until each one has a price (Refresh prices, or type it on the Holdings tab). An import with no prices or average costs keeps the ones you have.
- **Profiles** (⚙️ Settings > Profiles): keep another set of accounts, such as a parent's, apart from yours. Each profile has its own accounts, holdings, targets, history, settings, watched folder and backups, and nothing is combined; only the look (Appearance) is shared. Once there are two, a menu under the app's name in the sidebar shows whose accounts you're looking at and switches between them. Added profiles are saved in `data\profiles`, so copy the whole `data` folder to keep everything. Removing a profile moves its data to `data\profiles-removed`; the first profile can't be removed. There are no passwords, and the wash-sale warning only compares accounts in the same profile.
- **Automatic backups** (⚙️ Settings > Backup): when the app opens, a copy of your data is saved in the `backups` folder, next to `data`, as `portfolio-auto-<date>.db`. It's once a day and the newest 7 are kept, unless you change that, choose another folder or turn it off. To go back to one, use *Restore from a backup*. Files already in your import folder aren't imported again after a restore, unless they change or you use *Import now*.
- **Uninvested cash** is not counted in balances, drift or targets. To use it, enter an amount under **Cash to add** in the sidebar (it shows each account's available cash). That amount can also include a new deposit; buys and sells then net out to exactly that amount.
- No trade is smaller than the minimum trade size: smaller ones are folded into the bigger ones, so the buys are always covered by the sells and the cash you add. The one exception is selling out of holdings that are themselves worth less than the minimum. Share counts are estimates to 4 decimals for fractional shares.
- **Refresh prices** (bottom of the sidebar) pulls current prices from Yahoo Finance and shows when prices were last updated. *Refresh prices when the app starts* is in Settings.
- Tables (holdings, targets, groups, ticker groups, accounts) **save automatically** as you edit. Targets save once they total 100%; deleting an account asks first.
- **Crypto coins** (BTC, ETH, SOL, ADA, BNB, DOGE, XRP, SGB, ONE and ~30 more) are built in: Suggest groups puts them in Crypto, prices come from Yahoo's coin quotes (SOL-USD, not the SOL stock), and Sectors counts them as Crypto. Other coins can share a ticker with a stock (AMP is both): when Yahoo's price is more than 5 times above or below yours, the app checks the coin of that name, and keeps your price and says so if neither fits. In an account that otherwise holds only crypto (at least three other coins), the coin is preferred even when the stock's price is close too.
- **Sectors** (its own tab, same account choice as the Rebalance tab) shows what your holdings add up to by sector (as bars or a pie chart), looking through funds to their own sector mix. New tickers are looked up on Yahoo Finance automatically; *Refresh sector data* in Settings re-checks everything (including tickers showing as Unknown). Data is saved in the data folder, and Settings can refresh it automatically when it's older than a set number of days. View only.
- **Ignore small holdings:** in Settings, set *Ignore holdings worth less than ($)*. Holdings below it with no target (or 0%) are left out of balances, drift and trades (never sold) and listed in a note under the account. Holdings with a target always count.
- **⚙️ Settings** (at the bottom of the sidebar, above Quit): Accounts, Import (CSV file and automatic import), Groups, rebalancing defaults (drift threshold, minimum trade, minimum holding size, default mode), market data (internet lookups, refresh options), Appearance (theme, theme color, text size), Profiles (separate sets of accounts), Backup (automatic backups, download and restore your data), and About (version, check for and install updates, what's new, changelog, where your files are, this readme).
- **Automatic import** (⚙️ Settings > Import): save your CSVs into `data\imports` (or another folder chosen there; files right in the data folder are read too). It's checked when the app opens and about once a minute while it's open. There are two kinds of file, each with its own switch and file name to look for:
  - **Holdings** ("holdings" in the name, like `holdings.csv`): the newest one is imported if it changed. Each account in the file has its holdings replaced; other accounts are left alone, and you're told when one that was in the file last time is missing. Rows that match no account (and no remembered name) wait in ⚙️ Settings > Accounts, where you can sort them into accounts or delete them; they aren't counted until then.
  - **Activity** ("activity" in the name, like `activity.csv`): every new or changed one is read, and only entries you don't have yet are added, so files can overlap. Columns, in any order: `date,account,last_4,type,symbol,shares,price,amount,realized_gain,note,id`. `date`, `type`, `amount` and either `account` or `last_4` are required. `type` is deposit, withdrawal, transfer_in, transfer_out, dividend, interest, buy, sell or fee; amounts are positive; a buy or sell needs `symbol`, and may leave `amount` out if it has `shares` and `price`; `realized_gain` is for sells, negative for a loss, and blank if it isn't known; `id` is the broker's transaction number, if there is one. Entries you edited or deleted stay that way, and *Undo the last import* takes out what the last file added. A deposit, withdrawal or transfer with the same amount as one you have, up to 5 days apart, may be the same money with a new date, so the Activity tab asks you before it counts. It asks about a buy or sell too, when the ticker and shares also match. When there are several, you can answer them all at once. If it's the same sell and only the new row has a realized gain, yours gets it. A broker's own transaction file isn't read yet.
- The suggested trades can be downloaded as CSV.

## Building the Windows app

`tools/build.sh` makes both zips in `dist/` from this repository: it downloads the Windows Python from NuGet, installs the exact packages in `tools/requirements-windows.txt`, trims what the app doesn't use, precompiles it, removes the libraries' source (`.py`) that isn't needed after that, and adds the app. Run it on Linux or macOS with Python 3.13. Add `--with-readme` or `--with-bat` to put those files in the update zip when they changed. Your data folder is never included.

## Tests

```bash
pip install pytest
python -m pytest -q
```

`tools/update_check.py` tries *Install update* on a pretend install with made-up releases, including ones that fail. `app/PYTHON.txt` says which Python the app needs; `tools/release.py zips` says what to put there when it no longer matches.

This is a planning tool, not tax or investment advice. Check gains, lots and holding periods in your brokerage before selling in a taxable account.
