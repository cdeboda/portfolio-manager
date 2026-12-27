# Changelog

Newest first. The installed version is shown in Settings > About (and in `app\VERSION.txt`). Versions are numbered like 1.0.0 starting after #44; earlier updates were numbered #1 to #44.

## 1.10.8 (Dec 27)
- Rebalance: each account's status is at the right end of its heading, and "On target" is green.
- Cash to add: a "Clear" link next to the available cash sets the box back to 0; it shows only when an amount is entered.

## 1.10.7 (Dec 27)
- Rebalance: a suggested buy in a group with no preferred ticker now names the ticker you hold most of there, with its price and share count, instead of "None".
- Targets: the Current % column is faded, as it's worked out from what you hold and can't be edited.
- Targets: a new row no longer disappears when you enter its ticker before its target, and adding a ticker that's already in the table no longer clears its target.

## 1.10.6 (Dec 27)
- Rebalance: the suggested trades are easier to read: clear green and red in dark mode, sells shown as −$2,334.00, shorter notes that fit, and no Account and Tax columns (they're in the heading, and still in the CSV).
- Rebalance: out-of-band lines are amber, and each account's heading says how many there are or "On target".
- Rebalance: the cash needed to rebalance without selling takes one line per option.
- Rebalance: the Overall table uses the full width, with the invested total above it and a shorter description.
- Rebalance: each account's invested and uninvested cash are on the same line as the Groups / Individual tickers choice.
- Rebalance: dollar amounts stand out from the text around them, and the suggestions say "ticker" for accounts that target individual tickers.

## 1.10.5 (Dec 27)
- Overview and Value over time: a very small change now shows as <0.01% instead of 0.00%.

## 1.10.4 (Dec 27)
- Overview: All accounts shows how the total changed from the last saved day, in green or red.
- Value over time: hovering over a day also shows the change, in dollars and percent, from the previous saved day (named if it isn't the day before) and since the start of the range. Increases are green and decreases red, also in the line under the chart.
- Value over time: a 1W range. Clicking the selected range again no longer clears it.
- Savings goals: the "Not rebalanced." line is gone, as All accounts already marks those accounts.
- Savings goals: the amount to go and the monthly amount stand out more, each on its own line, and the goal date reads like Dec 31, 2027.
- Overview: less empty space under the total and above each goal's progress bar.

## 1.10.3 (Dec 27)
- Links to a tab or a Settings section, like the Rebalance tab link on Overview, no longer stop working until the page is refreshed.
- Settings: Rebalancing now comes before Market data, with a divider above them to separate them from Accounts, Import and Groups.
- Sidebar: Settings and Quit are slightly bigger.
- Value over time: the dates under the chart no longer repeat when only a few days are saved.

## 1.10.2 (Dec 26)
- Overview: All accounts and Savings goals now sit side by side, so the tab is shorter. Without a savings goal, All accounts keeps the full width.
- Sectors: the percentages at the end of the bars are now easy to read in dark mode.
- Code cleanup: two old code-check warnings are cleared. Nothing changes in how the app looks or works.

## 1.10.1 (Dec 26)
- The empty space at the bottom of each tab is gone: the page stops scrolling just below the last section.

## 1.10.0 (Dec 26)
- **New:** Value over time chart on Overview: the total value of all your accounts, saved once a day while the app is open (each day keeps its latest values), with 1M, 3M, 1Y and All ranges and a picker to show one account.

## 1.9.1 (Dec 26)
- Overview: the line saying which accounts are out of balance is now at the top, above All accounts.
- The empty space above the tabs is gone: they sit just under the top of the window, or right below the Getting started steps or a message when one is showing.

## 1.9.0 (Dec 26)
- **New:** Overview tab, which the app opens on: the total value of every account (invested and cash), one line per account with its share, which accounts are out of balance, and your savings goals.
- The app is now called Portfolio Manager, and the launcher is Portfolio Manager.bat. Your data stays as it is, and you can delete the old Portfolio Rebalancer.bat after updating.
- The Dashboard tab is now called Rebalance and comes after Sectors (tabs: Overview, Sectors, Rebalance, Holdings, Targets). It shows just the overall view and each account's trades. The Not rebalanced box is gone; those accounts are marked in the Overview list.

## 1.8.6 (Dec 26)
- Settings at the bottom of the sidebar is faded like the version and Quit, and the three sit a little closer together.

## 1.8.5 (Dec 26)
- Settings at the bottom of the sidebar is the same small size as the version and Quit.

## 1.8.4 (Dec 26)
- Settings moved from the tab bar to the bottom of the sidebar, above Quit.
- Quit stops the app right away, with no confirmation step.
- Quit also closes the browser tab (Brave, Chrome).
- The "suggests trades only" note sits above the divider at the bottom of the sidebar.

## 1.8.3 (Dec 26)
- The browser tab title shows the app version.

## 1.8.2 (Dec 26)
- Changelog: new features are labelled **New:** and listed first in each version.

## 1.8.1 (Dec 26)
- Delete selected in the waiting holdings keeps your place instead of jumping to the top.

## 1.8.0 (Dec 26)
- **New:** Sort waiting holdings by the account named in the file or by ticker, create accounts on the spot, and apply it all with one button.
- **New:** Account names from a file that you sort into an account are remembered, so later imports put them there directly (Settings > Accounts lists them).
- **New:** Click any Getting started step to see what it's about, finished ones too.
- **New:** When sorted rows go to an account that already has holdings, you choose to add to them or replace them.
- Getting started now goes Import holdings, Check accounts (with an Accounts look right button), Assign groups, Set targets.
- A row with only an account name joins the one account of that name that has a last 4, instead of waiting.
- The same ticker from two file names sent to one account adds up instead of one replacing the other.
- A file account with the same name as yours but a different last 4 is listed as its own new account (e.g. Individual 2222) instead of being merged.

## 1.7.0 (Dec 25)
- **New:** Quit button at the bottom of the sidebar stops the app and closes its window.
- The full zip is about 15 MB smaller (unused parts of the bundled libraries left out).

## 1.6.0 (Dec 25)
- **New:** The first import on a new install creates the accounts named in the file (Roth guessed from the name; check it in Settings > Accounts).
- **New:** Rows waiting for an account can create that account and move in with one click (Settings > Accounts).
- Moving or renaming the app's folder no longer re-imports your latest holdings file.

## 1.5.7 (Dec 25)
- Setup.bat no longer leaves the PC's folder path (and Windows username) inside the python folder.

## 1.5.6 (Dec 25)
- **New:** Setup.bat sets up the bundled Python after downloading the app from GitHub; each version's full zip is also on the GitHub Releases page.

## 1.5.5 (Dec 25)
- Tidier app folder, matching the Network Scanner app: app.py is now main.py, the code lives in app\core, the sample CSV in app\defaults, and tests are no longer shipped. Needs the new launcher (.bat). If you extract this update over an old install by hand, the leftover app\app.py and app\portfolio folder are unused and safe to delete.

## 1.5.4 (Dec 25)
- **New:** Added tools/build.sh, which rebuilds the portable app and both zips from the repository.
- Smaller full download: the bundled Python leaves out pip, Jupyter add-ons and the unused map library (pydeck).
- README: says where your data is stored (the data folder in the portable app).
- The browser opens up to 2 seconds sooner on PCs where "localhost" tries IPv6 first.

## 1.5.3 (Dec 25)
- Number boxes (drift threshold, ignore amounts, cash to add) accept any amount instead of only multiples of their +/− step.

## 1.5.2 (Dec 25)
- Settings links now still work when a browser blocks the page script (e.g. Brave Shields): they open Settings in a new tab.
- Import recognizes more broker cash labels as uninvested cash (Fidelity FCASH/CORE**, Cash & Equivalents, Uninvested cash, Settled cash and others).

## 1.5.1 (Dec 25)
- Dashboard tables: current and after-trades values now share a column ("12.8% → 50.0%", "-37.2 → 0.0"), so the table has two fewer columns. Target % comes before them.

## 1.5.0 (Dec 25)
- Excluded and savings goals are now separate. *Excluded* only keeps an account out of rebalancing; any account with a goal amount (excluded or not) shows as a savings goal. Excluded accounts without a goal appear in a new "Not rebalanced" card on the Dashboard.
- Getting started no longer has the optional savings goal step.
- Settings > Accounts: goal name, amount and date moved to their own Savings goals table below the accounts table, so the accounts table fits a laptop screen. "Account # (last 4)" is now "Last 4".

## 1.4.0 (Dec 25)
- **New:** "Getting started" steps above the tabs: add accounts, import holdings, assign groups, set targets (plus an optional savings goal). Each step checks itself off from your data and links to the right place; the box disappears once you're set up. Hide it any time; Settings > About brings it back.
- **New:** Imported rows with no matching account are no longer dropped: they wait in Settings > Accounts, where you can move them to an account or delete them. Automatic import keeps them this way; a manual import offers "Decide later" alongside picking an account. They're never counted or traded until moved.
- **New:** You can import before adding any accounts; rows wait with no account until you add one.
- **New:** Mentions of Settings in messages (e.g. "Settings > Accounts") are now links that open Settings at that section. The Dashboard's no-group warning uses one instead of a separate button.
- **New:** Following one of those links outlines the setting it refers to (e.g. the drift threshold) until you change it, pick another section, or close Settings.
- A new install starts with no accounts and nothing specific to one person: example text, the CSV template, the sample file and the README use made-up accounts and numbers. Your existing data isn't changed.
- Account last 4 is optional (some accounts, like crypto exchanges, don't have one); accounts match by name too.
- Settings > Accounts shows ⚠️ in the menu when holdings are waiting for an account (with the count) or when there are no accounts, and the Dashboard warns with a link.
- Sidebar: the disclaimer and version now sit at the bottom of the sidebar, below a faint divider.

## 1.3.1 (Dec 25)
- Dashboard: "Target by" sits directly above its choices, and section headers have a little space below them.

## 1.3.0 (Dec 25)
- **New:** Settings > Appearance: Theme color choice (Default, Blue, Teal, Green, Purple, Orange, Gray), with a lighter shade in dark mode. Works with every theme setting.
- Dashboard: each section (savings goals, overall, each account) is now a bordered card with a shaded header, with less empty space between sections.
- Targets: removed the redundant "Target percentages" header.
- Prices: coins with several possible Yahoo ids (like SGB) now try them one at a time and remember the one that works, so the console no longer shows "symbol may be delisted" errors.
- Fixed a Streamlit deprecation warning in the console when switching back to the system theme.

## 1.2.4 (Dec 25)
- Suggest groups: Select all, Select none, Apply checked and Discard suggestions buttons show their full text.
- When tickers have no group: Settings > Groups shows a count in the menu, a warning listing them, and Suggest groups opens automatically. The Dashboard warning has a button that jumps there.
- Settings: Groups now comes before Market data.
- Sidebar: a divider between Mode and Cash to add.

## 1.2.3 (Dec 25)
- **New:** Stablecoins USDT (Tether) and USDC are now recognized: priced from Yahoo (USDT-USD, USDC-USD) and grouped as Crypto.
- Sidebar: the app name is at the top; "Mode" is now a heading the same size as "Cash to add", and the "Rebalancing settings" title is gone.
- Settings: Market data moved up next to Import, and faint dividers now separate the setup sections, the app-wide ones (Appearance, Backup) and About.

## 1.2.2 (Dec 24)
- Sidebar: "Prices as of" fits on one line; hover it to see the source (Yahoo Finance or CSV import).
- Sidebar: the available cash amount lines up with the account name.
- Main tabs restyled as folder tabs; the selected tab is filled with the theme color.
- Hid Streamlit's own top-right menu and Deploy button, so Settings > Appearance is the one place to choose the theme.
- Settings > Appearance: the Dark mode switch is now a Theme choice of Use system default, Light or Dark.

## 1.2.1 (Dec 24)
- Sidebar: Cash to add is more compact. Each account's available cash is a clickable amount on the same line as the account name, with the entry box below.
- Sidebar: the "Prices as of" line sits right under Refresh prices.

## 1.2.0 (Dec 24)
- **New:** The app version now shows in small text at the bottom of the sidebar; click it to open Settings > About.
- **New:** Settings > Appearance: Dark mode switch and a Text size slider (Small, Default, Large, Extra large). Both are saved and apply right away.
- "Combined view (optional)" in the Targets account list is renamed "Combined targets (optional)".
- Removed the Overall view setting (sidebar and Settings). The Dashboard's Overall table now uses your combined targets when set, and the mix of each account's targets otherwise.
- Refresh prices moved to the bottom of the sidebar.
- Drift threshold removed from the sidebar again; it's in ⚙️ Settings > Rebalancing.
- Import a file: rows with no account are no longer sent to an account automatically. The app lists them and asks which account they go to (or skip them); Import waits until you choose.
- Settings: "Data & backup" is renamed "Backup".
- About: What's new, Changelog and README are collapsed by default; click one to expand it.
- Settings > Groups: Suggest groups automatically is now at the top, collapsed until you click it.
- Main tabs are now larger outlined buttons; the selected tab is filled and bold so it's obvious which one you're on (light and dark mode).

## 1.1.0 (Dec 24)
- Setup moved into ⚙️ Settings: the Accounts tab is now Settings > Accounts, groups and ticker groups (with Suggest groups) are Settings > Groups, and CSV import joins automatic import in Settings > Import.
- The main tabs are now Dashboard, Sectors, Holdings and Targets. Holdings is just your holdings table.
- Settings opens from a cog icon at the right end of the tab bar (it stays visible while scrolling) instead of a sidebar button.

## 1.0.0 (Dec 24)
- **New:** About tab: version, where your files are, market data dates, library versions, a short what's-new summary, and the changelog and README right in the app.
- Settings: sections are now tabs down the left side (Auto-import, Rebalancing, Market data, Data & backup, About).
- Drift threshold is back in the sidebar under Rebalancing settings (still in Settings too; the two stay in step).
- The launcher is renamed to "Portfolio Rebalancer.bat".
- Version numbers now look like 1.0.0.
- Faster start: the bundled Python now comes precompiled (full zip only; download it once to get this).
- The browser now opens only once the app is ready, so you no longer have to refresh a "can't connect" page.

## #44 (Dec 18)
- Fixed: Songbird (SGB) prices; it now uses Yahoo's SGB12186-USD (or SGB1-USD) listing.

## #43 (Dec 18)
- **New:** Targets & groups: read-only Current % column next to Target % (today's mix for the selected account).
- README and CHANGELOG now sit in the main Portfolio Rebalancer folder, next to the Start file (no longer inside app). The old README.txt quick start is merged into README.md.

## #42 (Dec 18)
- **New:** Added this changelog.
- **New:** Holdings tab table: read-only Value column (shares × price), sorted by value, high to low.
- Fixed: a new Holdings row (like CASH) vanished before you could enter its shares; it now waits until shares are filled in.

## #41 (Dec 18)
- Account dropdown pinned in the frozen header on Dashboard, Sectors, Holdings and Targets & groups.
- Removed the "Suggested trades only" box from the Dashboard (the note stays in the sidebar).

## #40
- Dashboard table: Target value moved right after Value.

## #39
- Dashboard table back to its earlier column order (the #38 reorder and Difference column removed).

## #38
- Dashboard table columns reordered and a Difference ($) column added. Undone in #39.

## #37
- Price refresh result is a one-line note instead of a box.
- Tighter sidebar spacing.
- Cash to add explanation moved into a tooltip.

## #36
- One account choice shared by Dashboard, Sectors, Holdings and Targets (and the sidebar's Cash to add).

## #35
- Frozen tab headings show the selected account.

## #34
- Dashboard holdings tables sorted by value, high to low.

## #33
- Settings window set to 1000px wide.

## #32
- **New:** Setting to ignore holdings worth less than a set value (untargeted holdings only, per account).
- Settings window narrowed to medium width.

## #31
- Fixed: tabs jumped back to Dashboard after a one-time message at the top disappeared.

## #30
- **New:** Crypto coins (BTC, ETH, SOL, ADA, BNB, DOGE, XRP, SGB, ONE and ~30 more) built in: grouped as Crypto, priced from Yahoo's coin quotes (SOL-USD, not the SOL stock), counted as Crypto in Sectors.

## #29
- Settings opens as a centered window again (side panel removed).

## #28
- Suggest groups recognizes crypto and gold/silver funds by fund name when Yahoo's category is missing or misleading.

## #27
- Settings changes update the page behind it immediately; Settings stays open.
- Fixed: "Get everything within ±X pts" cash amount was too low (underweight holdings weren't counted). Shows "Not possible" when a 0% target makes it unreachable.

## #26
- Refresh prices moved back to the top of the sidebar.

## #25
- Tables save automatically as you edit (no Save buttons). Targets save once they total 100%; deleting an account asks first.
- Refresh sector data moved into Settings; new tickers get sector data automatically.
- Fixed: tickers Yahoo didn't answer for were stuck as Unknown in Sectors.

## #24
- **New:** Select all / Select none for suggested groups.

## #23
- **New:** Sectors: Bars / Pie chart switch.
- Fixed: frozen headers kept a dark background after switching to light mode.

## #22
- **New:** Settings window (⚙️ at the bottom of the sidebar): auto-import, rebalancing defaults, market data, backup and restore.
- **New:** Auto-import: the newest CSV with "holdings" in its name in the data folder (or a chosen folder) is imported when it changes.
- Sectors moved to its own tab.
- Uploaded CSV clears after a manual import.
- Commas in all dollar values; clearer edge under the frozen headers.

## #21
- CSV import reads most broker exports as-is (Schwab, Fidelity, Vanguard, E*TRADE and others): loose header matching, title/total/disclaimer rows skipped, total cost basis turned into average cost, combined "Roth IRA ••••5678" account values split.

## #20
- **New:** Sectors view: holdings by sector, looking through funds to their own sector mix.

## #19
- **New:** Groups / Individual tickers switch on the Dashboard.
- Dashboard shows the current distribution even with no targets.

## Earlier (Dec 17)
- First version: holdings by hand or CSV, group targets and drift threshold, current vs. target overall and per account, Taxable/Roth trade labels, Buy only mode, a savings account as a savings goal, trades suggested only.
- Portable Windows app (no Python install) with a small app-only update zip.
- CSV `account` and `last_4` columns.
- Everything editable saved in the data folder.
- Optional per-ticker targets.
- Dashboard account picker.
- Suggest groups (built-in list of ~310 funds with names, Yahoo for the rest), Crypto and Commodities groups.
- Uninvested cash kept out of balances and targets; sidebar Cash to add with clickable Available cash.
- Buy/sell rows colored green/red; After trades % preview; real group shown on trades.
- Refresh prices with as-of time and an on-start option.
- Est. gain hidden for Roth.
- Cash needed to reach targets in Buy only mode.
- Settings save on first entry; frozen tabs and headings; Target percentages above Groups.
