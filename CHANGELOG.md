# Changelog

Newest first. The installed version is shown in Settings > About (and in `app\VERSION.txt`). Versions are numbered like 1.0.0 starting after #44; earlier updates were numbered #1 to #44.

## 1.24.0 (Jan 1)
- **New:** A suggested taxable sell at a gain says if it may be short or long term, going by the buys on Activity.
- **Changed:** Activity asks about a dividend, interest or fee that a later file lists up to 5 days off, instead of adding it again.
- **Changed:** Sectors' tables show each sector's chart color in front of its name.
- **Changed:** Value over time's numbers are closer together and centered beside the range buttons.
- **Changed:** Invested, Cash and the sidebar's available amounts are bold.
- **Changed:** Long help texts are split into paragraphs, and Settings has less empty space around its divider lines.
- **Changed:** Pages redraw faster, as Value over time's chart is reused while its numbers are the same.
- **Fixed:** An activity file that writes BRK-B for BRK.B no longer adds the same entry twice.
- **Fixed:** YTD left out the change before the year's first saved day when Dec 31 wasn't saved.
- **Fixed:** Drift on Rebalance uses a real minus sign.

## 1.23.0 (Jan 1)
- **New:** *Show help text* in Settings > Appearance. Turn it off to put the long explanations behind a **?** that shows them when you hover over it.
- **New:** Settings can be moved by its title and resized by its bottom right corner. The browser remembers it, and a double-click on the title puts it back.
- **New:** A YTD button on Value over time.
- **New:** When a gain/loss report has a different gain than a sell you have, Activity asks which one to keep.
- **Changed:** Value over time shows the day's numbers beside the range buttons and the deposits switch, or below them in a narrow window.
- **Changed:** On Rebalance, the tax type in each account's heading is smaller and gray.
- **Changed:** Import mode in Settings > Import only shows for a holdings file.
- **Changed:** Messages say "1 ticker" or "3 tickers" instead of "ticker(s)", and account types start with a capital in Settings > Accounts.
- **Fixed:** A gain/loss report didn't fill in a sell that was placed as more than one order on a day. Its gain is now shared out by amount, as an estimate.
- **Fixed:** The empty space at the top of Settings.

## 1.22.0 (Jan 1)
- **New:** A filter box on Holdings: shows only the holdings whose ticker, name or group has what you type.
- **New:** A filter box on Activity: shows only the entries whose ticker, type, account or note has what you type.
- **New:** A sector filter for Full breakdown by ticker on Sectors: pick one or more sectors to see only their tickers, largest first, with the total.
- **New:** Robinhood's realized gain/loss reports (.xlsx) can be dropped in the import folder or uploaded: they fill in the gain of sells that have none.
- **Changed:** The table under the Sectors chart shows every sector, without its own scrolling.
- **Fixed:** A sector refresh could replace a ticker's saved sectors with nothing when Yahoo left them out, so it turned Unknown.
- **Fixed:** A ticker target spelled differently from the holding, such as BRK-B for BRK.B, suggested selling one to buy the other.
- **Fixed:** Full breakdown by ticker closed when you switched between bars and pie.

## 1.21.1 (Dec 31)
- **Changed:** Value over time shows the day's value and changes at the top of the chart: the latest day's, or those of the day you hover over. This replaces the box that followed the pointer.
- **Changed:** Dividend income shows more clearly who pays the most: Top payers has bars in its Share column, and the box you see when hovering over a month or year numbers the tickers.
- **Changed:** Each sector has its own color in the Sectors chart, the same in the bars and the pie, whatever its rank.
- **Changed:** Value over time no longer repeats the change since the first day below the chart, as it's now at the top.
- **Fixed:** Ticker targets you were still typing were lost when prices changed.
- **Fixed:** An edit on Holdings, Activity or Settings could be dropped if prices or an import changed the table just before it.
- **Fixed:** Targets you were still typing could move to another group when you renamed one.
- **Fixed:** A holdings import that failed partway could update only some of the accounts, and the file wasn't tried again.
- **Fixed:** Rows in an activity file that share an id but have different details, such as an order filled in parts, were added only once.
- **Fixed:** Activity dates with a time after them, such as 1/5/2026 10:00, were skipped.
- **Fixed:** An account added elsewhere while Settings > Accounts was open could be deleted, with its holdings, by the next edit there.
- **Fixed:** New entries couldn't be typed in the Activity table's empty row, only with Add an entry.

## 1.21.0 (Dec 31)
- **New:** Rebuild activity from a file, in Settings > Import: compares your Activity list with a file, shows what would be added, changed or removed, and does it once you confirm, after a backup.
- **New:** Added by you, in Activity's type list: shows only the entries that didn't come from a file.
- **New:** A warning when OneDrive has made another copy of your data, as it can when the app is open on two computers.
- **Changed:** Two accounts can't have the same last 4 any more, as an import would use just one of them.
- **Changed:** HSA, 529 and Coverdell accounts are guessed to be Roth, not Taxable, as their trades aren't taxed either.
- **Changed:** Price refreshes are quicker on market holidays.
- **Changed:** Help texts now say that uninvested cash is part of your total, but not of rebalancing or targets.
- **Fixed:** Using the file's version of a deposit, withdrawal or transfer with a later date put a false rise and drop in Value over time without deposits.
- **Fixed:** A deposit that an import added a few days late could count from that day, even when your account already had the money, with the same false rise and drop.
- **Fixed:** Targets such as three times 33.33% were refused, with a message that they add up to 100.0%.
- **Fixed:** "Was it a deposit?" was never asked after importing holdings with "Add / update only these symbols".
- **Fixed:** Return % could go past −100% on tiny holdings.
- **Fixed:** Holdings showed tiny share counts like 3.9e-7, and cut off long prices in a narrow window.
- **Fixed:** After adding an activity file in Settings > Import, the message saying what was added could disappear before you saw it.
- **Fixed:** A savings goal due next month said "for 1 months".

## 1.20.0 (Dec 31)
- **New:** Activity asks "Was it a deposit?" when an import brings in or takes out money that its trades, cash and your entries don't explain, and adds the entry for you.
- **New:** Value over time fills in the days you didn't open the app, using past prices from Yahoo Finance.
- **New:** Prices refresh every hour while the app is open and you aren't using it, so each day's value is close to the day's end. You can turn it off in Settings > Market data.
- **Changed:** Value over time without deposits draws much faster with a long history.
- **Changed:** A deposit, withdrawal or transfer that may repeat one you have is asked about up to 10 days apart, not 5, for ones that take long to settle.
- **Changed:** A holdings import says when it leaves out options, instead of counting them as total or note rows.
- **Changed:** In an account with Whole shares on, suggested trades show 7 shares, not 7.0000.
- **Fixed:** In a narrow window, Cash in Settings > Accounts could be out of view, and big totals and the "Hide" button in Getting started were cut short.
- **Fixed:** A price refresh could show a stock's previous close as current when Yahoo didn't have the latest day yet. It now gets the live price.
- **Fixed:** Without deposits, Value over time sat near zero for an account that was mostly moved out. It now starts at the real total.
- **Fixed:** Undo the last import left behind realized gains it had filled in on sells you already had.
- **Fixed:** BRK.B and BRK-B counted as two tickers, so a wash sale between them was missed.
- **Fixed:** Accounts named like 401(k), 403(b) or "IRA Brokerage" were guessed to be Taxable. They're now Traditional.

## 1.19.0 (Dec 31)
- **New:** Traditional IRA is a tax type, beside Taxable and Roth. Its trades are labeled Traditional, with no tax on sales, and a wash sale that ends in one gets the stronger warning.
- **New:** Whole shares, a setting for each account in Settings > Accounts: suggested trades are in whole shares, for brokers without fractional ones.
- **Changed:** Activity: when an imported entry may repeat one you have, the question shows what's different, yours beside the file's.
- **Changed:** Undo the last import also puts back entries you had replaced with the file's version.
- **Changed:** When the app stays open overnight, it refreshes prices and saves the new day's value by itself after midnight.
- **Changed:** A holdings import says when it leaves out a short position (a negative number of shares).
- **Changed:** Sector data is fetched for several tickers at once, and pages draw a little faster with a long activity list.
- **Fixed:** Buy only: "Use this amount" could still leave something outside your drift threshold when some buys were under the minimum trade. The amount is now raised until it works.
- **Fixed:** One new ticker made all sector data look fresh, so older tickers weren't refreshed on time.
- **Fixed:** Very small coin amounts written like 8.2e-05 in an activity file were rejected.
- **Fixed:** Share classes such as BRK.B got no price, name or sector, as Yahoo writes them BRK-B.
- **Fixed:** A link to the Holdings tab did nothing in browsers that block the page's script.

## 1.18.0 (Dec 31)
- **New:** Activity: when an imported entry may repeat one you have, "Replace mine with the file's" updates yours with the file's date, ticker, shares, amount and note. Anything the file leaves blank stays as you have it.

## 1.17.1 (Dec 31)
- **Fixed:** Buy only: "Use this amount" for getting everything within your drift threshold could leave a ticker or group outside it. Added cash now goes first to the ones outside the threshold.
- **Fixed:** Sectors: with only a few bars, the chart squeezed them together and could leave out a name.
- **Fixed:** Holdings showed $300 instead of $300.00 when the list had a coin that costs less than a cent.

## 1.17.0 (Dec 31)
- **New:** One Account list at the top of the sidebar sets what every tab shows, Value over time and Dividend income included. It replaces the list on each tab.
- **New:** Holdings has an All accounts view, which adds up each ticker over all your accounts.
- **New:** activity.csv: a deposit, withdrawal or transfer of coins can give the ticker, shares and price instead of an amount. The Activity tab shows the number of coins.
- **Changed:** Settings > About has a "View on GitHub" link beside the build date. It opens the project page in a new browser tab.
- **Changed:** The tabs have icons, and the Targets tab comes after the Rebalance tab.
- **Changed:** Targets: combined targets are now under "All accounts (combined targets)".
- **Changed:** Value over time without deposits and withdrawals now ends at your real total. It used to start at your real value on the first day shown.
- **Changed:** Prices are also refreshed on each new day while the app stays open, if refreshing at the start is on.
- **Changed:** Rebalance and Targets say so when the account you picked isn't rebalanced.
- **Fixed:** Coins that cost less than a cent showed a price of $0.00 on Holdings and Rebalance.
- **Fixed:** Suggested trades rounded the number of coins too much for a coin with a high price, such as BTC.
- **Fixed:** Cash to add went back to 0 when you picked another account.
- **Fixed:** Targets: "Start from another account's targets" stayed on when you picked another account.
- **Fixed:** Targets: Current % counted small holdings that Rebalance ignores.
- **Fixed:** Sectors left out accounts that aren't rebalanced when showing all accounts.
- **Fixed:** Holdings could cut off the start of a long share count, such as 250123.4567.

## 1.16.3 (Dec 30)
- **Changed:** Dividend income: hovering over a bar shows how much each ticker paid that month or year, in dollars and percent.

## 1.16.2 (Dec 30)
- **Changed:** Value over time is always open again, as before 1.16.0. Dividend income still opens and closes with a click on its title.

## 1.16.1 (Dec 29)
- **Changed:** Python 3.14 comes with the app now, as Python's makers no longer provide Windows files with security fixes for 3.13. The app itself works the same, but this update is a larger download and takes a few minutes.

## 1.16.0 (Dec 29)
- **New:** The Rebalance tab shows when each account's holdings were last updated, and warns you when the Activity tab has newer buys or sells, as the suggestions could then be wrong.
- **New:** Dividend income on the Overview tab: a chart by month or year, for every account or one, with your top payers.
- **New:** Click the title of Value over time or Dividend income to close or open it. The app remembers how you left them.
- **Changed:** The savings goal bars are always blue, as red or green could look like a loss or a gain. The update bars keep the theme color.
- **Changed:** When an update has a newer Python, the second download says "Download 2 of 2". The installing page says how long it usually takes. You see both from the next update on.
- **Fixed:** After restoring a backup, automatic import could read the files in the import folder again and replace what was just restored. They're now left alone until they change or you choose Import now.
- **Fixed:** Restoring a damaged backup showed an error page. It now says the backup is damaged and that nothing was changed.
- **Fixed:** A holdings file that was in use by another program, such as Excel or OneDrive, was skipped until it was saved again. It's now tried again a minute later.

## 1.15.6 (Dec 29)
- **Fixed:** Cancel didn't stop an update once the download had started. The progress bar now takes the place of the buttons, and Esc stops the update.

## 1.15.5 (Dec 29)
- **Changed:** Bars use the theme color you choose in Appearance: savings goals, the update download and the page shown while an update installs.

## 1.15.4 (Dec 29)
- **Changed:** The page shown while an update installs has a moving bar and the time so far. You see it from the next update on.

## 1.15.3 (Dec 29)
- **Changed:** Installing an update shows a progress bar with the percentage for the download, and the black window shows each step, with a bar and percentage for copying the files. You see it from the next update on, as the version you have does the work.
- **Changed:** "Update available" in the sidebar is a small outlined button beside the version, as in RFP Builder.

## 1.15.2 (Dec 29)
- **Changed:** The bundled Python is 69 MB smaller (190 MB): map and chart types and file formats the app doesn't use are left out, and so is the libraries' readable source, as the app runs from the compiled files. This update replaces the `python` folder too, so it's a larger download, about 72 MB.

## 1.15.1 (Dec 29)
- **Changed:** Activity: *Possible repeats* in the type filter lists entries that are the same as another one, to check for trades that are in twice.
- **Changed:** Settings > About: *Install update* asks in a popup over Settings.
- **Changed:** Refresh prices: when Yahoo can't be reached, it says so after a few tries instead of trying every ticker.
- **Fixed:** Account names with characters such as `$`, `*` or `<` now show as typed.
- **Fixed:** Updates: when the temporary folder can't be used, the message now says so instead of blaming the backup.
- **Fixed:** Updates: the empty temporary file left when the app is force-closed is now cleaned up at a later start.

## 1.15.0 (Dec 29)
- **New:** Settings > About: *Check for updates* shows the newest release and what's new since yours, and *Install update* downloads it, backs up your data and starts the app again. If the new version doesn't start, the old one is put back.
- **New:** Settings > About: *Check when the app starts* (off until you turn it on) shows "Update available" beside the version in the sidebar.
- **Changed:** Settings > About: the version is at the top, then what's new, your files and market data, with the readme under Help. *Copy details* has the versions and folders to copy.

## 1.14.2 (Dec 29)
- **Changed:** Activity import: when several entries may repeat ones you have, answer them all at once.
- **Fixed:** Activity import: when a sell comes back with a new date, answering that it's the same one now fills in its realized gain if yours has none.

## 1.14.1 (Dec 29)
- **Changed:** Overview: the ⚙️ in the All accounts header opens Settings > Accounts.
- **Changed:** Activity import: a buy or sell that looks like one you have, with the date moved by up to 5 days, isn't added until you say whether it's the same trade.
- **Changed:** Activity: a filter for sells with no realized gain, to fill them in.
- **Changed:** Activity: *All years* adds up every year in the totals above the table, instead of only this year.

## 1.14.0 (Dec 28)
- **New:** Activity: buys, sells and fees, typed in or from `activity.csv`, with the year's realized gain (taxable and Roth apart) and fees above the table. `activity.csv` has optional `shares`, `price` and `realized_gain` columns; older files still import.
- **New:** Wash sale warning: also checks the buys and sells on the Activity tab from the last 30 days.
- **Changed:** Holdings: Total return and Return % count shares you've sold, with a Realized column. Tickers sold completely are in the account's total.

## 1.13.4 (Dec 28)
- **Changed:** Savings goals: the amount to go is under the right end of the bar, on the same line as the monthly amount.
- **Changed:** Savings goals: the ⚙️ in the header opens the goals table in Settings > Accounts.
- **Changed:** Holdings: a Name column with each ticker's name. Names that aren't built in are looked up on Yahoo Finance once and saved.
- **Changed:** Holdings: choose what to sort by, highest or lowest first.
- **Changed:** Holdings: a Columns menu above the table shows or hides columns, and is remembered.
- **Changed:** Holdings: Total return is split into two columns, dollars and percent.
- **Changed:** Holdings shows every row without scrolling inside the table, and Activity shows 20 rows instead of 10.

## 1.13.3 (Dec 28)
- **Changed:** Starting the app while it's already open brings it up in your browser. If another program is using its port, the app waits up to 10 seconds, then says so in plain words.
- **Fixed:** Overview: a deposit, withdrawal or transfer dated before the 1.13.0 update that reached the account days later counts from the day the account's value shows it, instead of its own date.

## 1.13.2 (Dec 28)
- **Changed:** In an account that otherwise holds only crypto, a ticker that's both a coin and a stock, such as NMR, gets the coin's price and group even when the two prices are close.
- **Changed:** Activity import: a deposit, withdrawal or transfer that looks like one you have, with the date moved by up to 5 days, isn't added until you say whether it's the same money. This happens when a pending deposit settles.
- **Changed:** Tabs: Targets and Rebalance are next to each other, at the end.
- **Changed:** Activity: choose a type and a year to show.
- **Changed:** Automatic import tells you when an account that was in the holdings file last time isn't in the new one, as it keeps its old holdings.
- **Fixed:** Overview: older deposits, withdrawals and transfers added by a later file count from their own date, instead of showing as a loss or gain on the day they were imported.

## 1.13.1 (Dec 28)
- **Changed:** Getting started has an optional last step, Add activity, that says what deposits and dividends are used for.
- **Changed:** Four more crypto coins are built in: ALEO, FORTH, GRT and USDS. Suggest groups puts them in Crypto, and prices come from the right coin.
- **Changed:** Settings > Groups: tickers with no group are at the top of the ticker table.
- **Fixed:** Importing a broker's transaction history as holdings is refused with a message, instead of reading its trades as what you own.
- **Fixed:** A crypto coin with the same ticker as a stock, such as AMP, no longer gets the stock's price or group. When a price from Yahoo is nowhere near yours, the coin is checked, and your price is kept if neither fits.

## 1.13.0 (Dec 28)
- **New:** Activity tab: record deposits, withdrawals, transfers, dividends and interest for each account, with this year's totals. Adding one can also change the account's uninvested cash.
- **New:** Overview: Value over time has a switch, "Include deposits and withdrawals". Turn it off to see only what your investments did, in dollars and percent.
- **New:** Activity import: save a CSV with "activity" in its name and only the entries you don't have yet are added. Settings > Import can undo the last one.
- **Changed:** Holdings: Total return includes the dividends you've recorded, with a Dividends column showing them.
- **Changed:** Settings > Import: automatic import has one folder for both files, the new `data\imports`, with a row for each file. Files saved right in the data folder are still read.

## 1.12.0 (Dec 28)
- **New:** Profiles: keep another set of accounts, such as a parent's, apart from yours, each with its own data, settings and backups. Add one in Settings > Profiles, then switch from the menu at the top of the sidebar.
- **New:** Holdings: a Total return column shows each ticker's gain or loss on what you paid, in dollars and percent. The account's value and total return are above the table.
- **Changed:** Holdings: share counts no longer show extra zeros, and the notes under the table are one line.
- **Changed:** Overview: Value over time uses straight lines between saved days, with a dot for each day on ranges up to about three months.
- **Changed:** Settings > Accounts: "Excluded" is now "Not rebalanced", as on Overview.
- **Changed:** Settings > Rebalancing: "Ignore trades smaller than" is now "Minimum trade", as smaller trades are combined with bigger ones.

## 1.11.1 (Dec 27)
- **Fixed:** Rebalance: when a group's sale is split across several tickers, none of the sales is under your minimum trade, unless that's all there is to sell.

## 1.11.0 (Dec 27)
- **New:** Automatic backups: a copy of your data is saved in the backups folder when the app opens, once a day. Settings > Backup sets how often, how many to keep and which folder, or turns it off.
- **New:** Rebalance warns about a possible wash sale when one account is told to sell a ticker at a loss and another to buy it, with a stronger warning when the buy is in a Roth, where the loss could be gone for good.
- **Changed:** Changelog: every entry starts with New, Changed or Fixed, listed in that order in each version.
- **Changed:** Settings > Groups: deleting a group asks first.
- **Fixed:** Renaming a group keeps its tickers and targets.
- **Fixed:** Rebalance: a holding with no price no longer leads to wrong trades. The account's trades are held back until it has one, and Overview says which tickers need a price.
- **Fixed:** Rebalance: suggested buys are always covered by the sells and the cash added. Trades under your minimum are folded into the bigger ones instead of being dropped.
- **Fixed:** Rebalance: a small amount of cash goes to the lines that need it most, instead of suggesting nothing when each share of it is under your minimum trade.
- **Fixed:** Importing a file with no prices or average costs keeps the ones you have.
- **Fixed:** Holdings: entering a ticker that's already in the table asks you to combine the rows, instead of keeping only the last one.
- **Fixed:** Settings > Groups: removing a ticker you no longer hold from the ticker groups table works.
- **Fixed:** Settings > Accounts: you can delete your only account, and a new account no longer gets a deleted one's targets and value history.
- **Fixed:** Restoring a backup more than once keeps a dated copy of your data each time, instead of overwriting the first one.

## 1.10.8 (Dec 27)
- **Changed:** Rebalance: each account's status is at the right end of its heading, and "On target" is green.
- **Changed:** Cash to add: a "Clear" link next to the available cash sets the box back to 0; it shows only when an amount is entered.

## 1.10.7 (Dec 27)
- **Changed:** Targets: the Current % column is faded, as it's worked out from what you hold and can't be edited.
- **Fixed:** Rebalance: a suggested buy in a group with no preferred ticker now names the ticker you hold most of there, with its price and share count, instead of "None".
- **Fixed:** Targets: a new row no longer disappears when you enter its ticker before its target, and adding a ticker that's already in the table no longer clears its target.

## 1.10.6 (Dec 27)
- **Changed:** Rebalance: the suggested trades are easier to read: clear green and red in dark mode, sells shown as −$2,334.00, shorter notes that fit, and no Account and Tax columns (they're in the heading, and still in the CSV).
- **Changed:** Rebalance: out-of-band lines are amber, and each account's heading says how many there are or "On target".
- **Changed:** Rebalance: the cash needed to rebalance without selling takes one line per option.
- **Changed:** Rebalance: the Overall table uses the full width, with the invested total above it and a shorter description.
- **Changed:** Rebalance: each account's invested and uninvested cash are on the same line as the Groups / Individual tickers choice.
- **Changed:** Rebalance: dollar amounts stand out from the text around them, and the suggestions say "ticker" for accounts that target individual tickers.

## 1.10.5 (Dec 27)
- **Changed:** Overview and Value over time: a very small change now shows as <0.01% instead of 0.00%.

## 1.10.4 (Dec 27)
- **Changed:** Overview: All accounts shows how the total changed from the last saved day, in green or red.
- **Changed:** Value over time: hovering over a day also shows the change, in dollars and percent, from the previous saved day (named if it isn't the day before) and since the start of the range. Increases are green and decreases red, also in the line under the chart.
- **Changed:** Value over time: a 1W range. Clicking the selected range again no longer clears it.
- **Changed:** Savings goals: the "Not rebalanced." line is gone, as All accounts already marks those accounts.
- **Changed:** Savings goals: the amount to go and the monthly amount stand out more, each on its own line, and the goal date reads like Dec 31, 2027.
- **Changed:** Overview: less empty space under the total and above each goal's progress bar.

## 1.10.3 (Dec 27)
- **Changed:** Settings: Rebalancing now comes before Market data, with a divider above them to separate them from Accounts, Import and Groups.
- **Changed:** Sidebar: Settings and Quit are slightly bigger.
- **Fixed:** Links to a tab or a Settings section, like the Rebalance tab link on Overview, no longer stop working until the page is refreshed.
- **Fixed:** Value over time: the dates under the chart no longer repeat when only a few days are saved.

## 1.10.2 (Dec 26)
- **Changed:** Overview: All accounts and Savings goals now sit side by side, so the tab is shorter. Without a savings goal, All accounts keeps the full width.
- **Changed:** Code cleanup: two old code-check warnings are cleared. Nothing changes in how the app looks or works.
- **Fixed:** Sectors: the percentages at the end of the bars are now easy to read in dark mode.

## 1.10.1 (Dec 26)
- **Changed:** The empty space at the bottom of each tab is gone: the page stops scrolling just below the last section.

## 1.10.0 (Dec 26)
- **New:** Value over time chart on Overview: the total value of all your accounts, saved once a day while the app is open (each day keeps its latest values), with 1M, 3M, 1Y and All ranges and a picker to show one account.

## 1.9.1 (Dec 26)
- **Changed:** Overview: the line saying which accounts are out of balance is now at the top, above All accounts.
- **Changed:** The empty space above the tabs is gone: they sit just under the top of the window, or right below the Getting started steps or a message when one is showing.

## 1.9.0 (Dec 26)
- **New:** Overview tab, which the app opens on: the total value of every account (invested and cash), one line per account with its share, which accounts are out of balance, and your savings goals.
- **Changed:** The app is now called Portfolio Manager, and the launcher is Portfolio Manager.bat. Your data stays as it is, and you can delete the old Portfolio Rebalancer.bat after updating.
- **Changed:** The Dashboard tab is now called Rebalance and comes after Sectors (tabs: Overview, Sectors, Rebalance, Holdings, Targets). It shows just the overall view and each account's trades. The Not rebalanced box is gone; those accounts are marked in the Overview list.

## 1.8.6 (Dec 26)
- **Changed:** Settings at the bottom of the sidebar is faded like the version and Quit, and the three sit a little closer together.

## 1.8.5 (Dec 26)
- **Changed:** Settings at the bottom of the sidebar is the same small size as the version and Quit.

## 1.8.4 (Dec 26)
- **Changed:** Settings moved from the tab bar to the bottom of the sidebar, above Quit.
- **Changed:** Quit stops the app right away, with no confirmation step.
- **Changed:** Quit also closes the browser tab (Brave, Chrome).
- **Changed:** The "suggests trades only" note sits above the divider at the bottom of the sidebar.

## 1.8.3 (Dec 26)
- **Changed:** The browser tab title shows the app version.

## 1.8.2 (Dec 26)
- **Changed:** Changelog: new features are labelled **New:** and listed first in each version.

## 1.8.1 (Dec 26)
- **Fixed:** Delete selected in the waiting holdings keeps your place instead of jumping to the top.

## 1.8.0 (Dec 26)
- **New:** Sort waiting holdings by the account named in the file or by ticker, create accounts on the spot, and apply it all with one button.
- **New:** Account names from a file that you sort into an account are remembered, so later imports put them there directly (Settings > Accounts lists them).
- **New:** Click any Getting started step to see what it's about, finished ones too.
- **New:** When sorted rows go to an account that already has holdings, you choose to add to them or replace them.
- **Changed:** Getting started now goes Import holdings, Check accounts (with an Accounts look right button), Assign groups, Set targets.
- **Fixed:** A row with only an account name joins the one account of that name that has a last 4, instead of waiting.
- **Fixed:** The same ticker from two file names sent to one account adds up instead of one replacing the other.
- **Fixed:** A file account with the same name as yours but a different last 4 is listed as its own new account (e.g. Individual 2222) instead of being merged.

## 1.7.0 (Dec 25)
- **New:** Quit button at the bottom of the sidebar stops the app and closes its window.
- **Changed:** The full zip is about 15 MB smaller (unused parts of the bundled libraries left out).

## 1.6.0 (Dec 25)
- **New:** The first import on a new install creates the accounts named in the file (Roth guessed from the name; check it in Settings > Accounts).
- **New:** Rows waiting for an account can create that account and move in with one click (Settings > Accounts).
- **Fixed:** Moving or renaming the app's folder no longer re-imports your latest holdings file.

## 1.5.7 (Dec 25)
- **Fixed:** Setup.bat no longer leaves the PC's folder path (and Windows username) inside the python folder.

## 1.5.6 (Dec 25)
- **New:** Setup.bat sets up the bundled Python after downloading the app from GitHub; each version's full zip is also on the GitHub Releases page.

## 1.5.5 (Dec 25)
- **Changed:** Tidier app folder, matching the Network Scanner app: app.py is now main.py, the code lives in app\core, the sample CSV in app\defaults, and tests are no longer shipped. Needs the new launcher (.bat). If you extract this update over an old install by hand, the leftover app\app.py and app\portfolio folder are unused and safe to delete.

## 1.5.4 (Dec 25)
- **New:** Added tools/build.sh, which rebuilds the portable app and both zips from the repository.
- **Changed:** Smaller full download: the bundled Python leaves out pip, Jupyter add-ons and the unused map library (pydeck).
- **Changed:** README: says where your data is stored (the data folder in the portable app).
- **Changed:** The browser opens up to 2 seconds sooner on PCs where "localhost" tries IPv6 first.

## 1.5.3 (Dec 25)
- **Fixed:** Number boxes (drift threshold, ignore amounts, cash to add) accept any amount instead of only multiples of their +/− step.

## 1.5.2 (Dec 25)
- **Changed:** Import recognizes more broker cash labels as uninvested cash (Fidelity FCASH/CORE**, Cash & Equivalents, Uninvested cash, Settled cash and others).
- **Fixed:** Settings links now still work when a browser blocks the page script (e.g. Brave Shields): they open Settings in a new tab.

## 1.5.1 (Dec 25)
- **Changed:** Dashboard tables: current and after-trades values now share a column ("12.8% → 50.0%", "-37.2 → 0.0"), so the table has two fewer columns. Target % comes before them.

## 1.5.0 (Dec 25)
- **Changed:** Excluded and savings goals are now separate. *Excluded* only keeps an account out of rebalancing; any account with a goal amount (excluded or not) shows as a savings goal. Excluded accounts without a goal appear in a new "Not rebalanced" card on the Dashboard.
- **Changed:** Getting started no longer has the optional savings goal step.
- **Changed:** Settings > Accounts: goal name, amount and date moved to their own Savings goals table below the accounts table, so the accounts table fits a laptop screen. "Account # (last 4)" is now "Last 4".

## 1.4.0 (Dec 25)
- **New:** "Getting started" steps above the tabs: add accounts, import holdings, assign groups, set targets (plus an optional savings goal). Each step checks itself off from your data and links to the right place; the box disappears once you're set up. Hide it any time; Settings > About brings it back.
- **New:** Imported rows with no matching account are no longer dropped: they wait in Settings > Accounts, where you can move them to an account or delete them. Automatic import keeps them this way; a manual import offers "Decide later" alongside picking an account. They're never counted or traded until moved.
- **New:** You can import before adding any accounts; rows wait with no account until you add one.
- **New:** Mentions of Settings in messages (e.g. "Settings > Accounts") are now links that open Settings at that section. The Dashboard's no-group warning uses one instead of a separate button.
- **New:** Following one of those links outlines the setting it refers to (e.g. the drift threshold) until you change it, pick another section, or close Settings.
- **Changed:** A new install starts with no accounts and nothing specific to one person: example text, the CSV template, the sample file and the README use made-up accounts and numbers. Your existing data isn't changed.
- **Changed:** Account last 4 is optional (some accounts, like crypto exchanges, don't have one); accounts match by name too.
- **Changed:** Settings > Accounts shows ⚠️ in the menu when holdings are waiting for an account (with the count) or when there are no accounts, and the Dashboard warns with a link.
- **Changed:** Sidebar: the disclaimer and version now sit at the bottom of the sidebar, below a faint divider.

## 1.3.1 (Dec 25)
- **Changed:** Dashboard: "Target by" sits directly above its choices, and section headers have a little space below them.

## 1.3.0 (Dec 25)
- **New:** Settings > Appearance: Theme color choice (Default, Blue, Teal, Green, Purple, Orange, Gray), with a lighter shade in dark mode. Works with every theme setting.
- **Changed:** Dashboard: each section (savings goals, overall, each account) is now a bordered card with a shaded header, with less empty space between sections.
- **Changed:** Targets: removed the redundant "Target percentages" header.
- **Fixed:** Prices: coins with several possible Yahoo ids (like SGB) now try them one at a time and remember the one that works, so the console no longer shows "symbol may be delisted" errors.
- **Fixed:** a Streamlit deprecation warning in the console when switching back to the system theme.

## 1.2.4 (Dec 25)
- **Changed:** When tickers have no group: Settings > Groups shows a count in the menu, a warning listing them, and Suggest groups opens automatically. The Dashboard warning has a button that jumps there.
- **Changed:** Settings: Groups now comes before Market data.
- **Changed:** Sidebar: a divider between Mode and Cash to add.
- **Fixed:** Suggest groups: Select all, Select none, Apply checked and Discard suggestions buttons show their full text.

## 1.2.3 (Dec 25)
- **New:** Stablecoins USDT (Tether) and USDC are now recognized: priced from Yahoo (USDT-USD, USDC-USD) and grouped as Crypto.
- **Changed:** Sidebar: the app name is at the top; "Mode" is now a heading the same size as "Cash to add", and the "Rebalancing settings" title is gone.
- **Changed:** Settings: Market data moved up next to Import, and faint dividers now separate the setup sections, the app-wide ones (Appearance, Backup) and About.

## 1.2.2 (Dec 24)
- **Changed:** Sidebar: "Prices as of" fits on one line; hover it to see the source (Yahoo Finance or CSV import).
- **Changed:** Sidebar: the available cash amount lines up with the account name.
- **Changed:** Main tabs restyled as folder tabs; the selected tab is filled with the theme color.
- **Changed:** Hid Streamlit's own top-right menu and Deploy button, so Settings > Appearance is the one place to choose the theme.
- **Changed:** Settings > Appearance: the Dark mode switch is now a Theme choice of Use system default, Light or Dark.

## 1.2.1 (Dec 24)
- **Changed:** Sidebar: Cash to add is more compact. Each account's available cash is a clickable amount on the same line as the account name, with the entry box below.
- **Changed:** Sidebar: the "Prices as of" line sits right under Refresh prices.

## 1.2.0 (Dec 24)
- **New:** The app version now shows in small text at the bottom of the sidebar; click it to open Settings > About.
- **New:** Settings > Appearance: Dark mode switch and a Text size slider (Small, Default, Large, Extra large). Both are saved and apply right away.
- **Changed:** "Combined view (optional)" in the Targets account list is renamed "Combined targets (optional)".
- **Changed:** Removed the Overall view setting (sidebar and Settings). The Dashboard's Overall table now uses your combined targets when set, and the mix of each account's targets otherwise.
- **Changed:** Refresh prices moved to the bottom of the sidebar.
- **Changed:** Drift threshold removed from the sidebar again; it's in ⚙️ Settings > Rebalancing.
- **Changed:** Import a file: rows with no account are no longer sent to an account automatically. The app lists them and asks which account they go to (or skip them); Import waits until you choose.
- **Changed:** Settings: "Data & backup" is renamed "Backup".
- **Changed:** About: What's new, Changelog and README are collapsed by default; click one to expand it.
- **Changed:** Settings > Groups: Suggest groups automatically is now at the top, collapsed until you click it.
- **Changed:** Main tabs are now larger outlined buttons; the selected tab is filled and bold so it's obvious which one you're on (light and dark mode).

## 1.1.0 (Dec 24)
- **Changed:** Setup moved into ⚙️ Settings: the Accounts tab is now Settings > Accounts, groups and ticker groups (with Suggest groups) are Settings > Groups, and CSV import joins automatic import in Settings > Import.
- **Changed:** The main tabs are now Dashboard, Sectors, Holdings and Targets. Holdings is just your holdings table.
- **Changed:** Settings opens from a cog icon at the right end of the tab bar (it stays visible while scrolling) instead of a sidebar button.

## 1.0.0 (Dec 24)
- **New:** About tab: version, where your files are, market data dates, library versions, a short what's-new summary, and the changelog and README right in the app.
- **Changed:** Settings: sections are now tabs down the left side (Auto-import, Rebalancing, Market data, Data & backup, About).
- **Changed:** Drift threshold is back in the sidebar under Rebalancing settings (still in Settings too; the two stay in step).
- **Changed:** The launcher is renamed to "Portfolio Rebalancer.bat".
- **Changed:** Version numbers now look like 1.0.0.
- **Changed:** Faster start: the bundled Python now comes precompiled (full zip only; download it once to get this).
- **Fixed:** The browser now opens only once the app is ready, so you no longer have to refresh a "can't connect" page.

## #44 (Dec 18)
- **Fixed:** Songbird (SGB) prices; it now uses Yahoo's SGB12186-USD (or SGB1-USD) listing.

## #43 (Dec 18)
- **New:** Targets & groups: read-only Current % column next to Target % (today's mix for the selected account).
- **Changed:** README and CHANGELOG now sit in the main Portfolio Rebalancer folder, next to the Start file (no longer inside app). The old README.txt quick start is merged into README.md.

## #42 (Dec 18)
- **New:** Added this changelog.
- **New:** Holdings tab table: read-only Value column (shares × price), sorted by value, high to low.
- **Fixed:** a new Holdings row (like CASH) vanished before you could enter its shares; it now waits until shares are filled in.

## #41 (Dec 18)
- **Changed:** Account dropdown pinned in the frozen header on Dashboard, Sectors, Holdings and Targets & groups.
- **Changed:** Removed the "Suggested trades only" box from the Dashboard (the note stays in the sidebar).

## #40
- **Changed:** Dashboard table: Target value moved right after Value.

## #39
- **Changed:** Dashboard table back to its earlier column order (the #38 reorder and Difference column removed).

## #38
- **Changed:** Dashboard table columns reordered and a Difference ($) column added. Undone in #39.

## #37
- **Changed:** Price refresh result is a one-line note instead of a box.
- **Changed:** Tighter sidebar spacing.
- **Changed:** Cash to add explanation moved into a tooltip.

## #36
- **Changed:** One account choice shared by Dashboard, Sectors, Holdings and Targets (and the sidebar's Cash to add).

## #35
- **Changed:** Frozen tab headings show the selected account.

## #34
- **Changed:** Dashboard holdings tables sorted by value, high to low.

## #33
- **Changed:** Settings window set to 1000px wide.

## #32
- **New:** Setting to ignore holdings worth less than a set value (untargeted holdings only, per account).
- **Changed:** Settings window narrowed to medium width.

## #31
- **Fixed:** tabs jumped back to Dashboard after a one-time message at the top disappeared.

## #30
- **New:** Crypto coins (BTC, ETH, SOL, ADA, BNB, DOGE, XRP, SGB, ONE and ~30 more) built in: grouped as Crypto, priced from Yahoo's coin quotes (SOL-USD, not the SOL stock), counted as Crypto in Sectors.

## #29
- **Changed:** Settings opens as a centered window again (side panel removed).

## #28
- **Changed:** Suggest groups recognizes crypto and gold/silver funds by fund name when Yahoo's category is missing or misleading.

## #27
- **Changed:** Settings changes update the page behind it immediately; Settings stays open.
- **Fixed:** "Get everything within ±X pts" cash amount was too low (underweight holdings weren't counted). Shows "Not possible" when a 0% target makes it unreachable.

## #26
- **Changed:** Refresh prices moved back to the top of the sidebar.

## #25
- **Changed:** Tables save automatically as you edit (no Save buttons). Targets save once they total 100%; deleting an account asks first.
- **Changed:** Refresh sector data moved into Settings; new tickers get sector data automatically.
- **Fixed:** tickers Yahoo didn't answer for were stuck as Unknown in Sectors.

## #24
- **New:** Select all / Select none for suggested groups.

## #23
- **New:** Sectors: Bars / Pie chart switch.
- **Fixed:** frozen headers kept a dark background after switching to light mode.

## #22
- **New:** Settings window (⚙️ at the bottom of the sidebar): auto-import, rebalancing defaults, market data, backup and restore.
- **New:** Auto-import: the newest CSV with "holdings" in its name in the data folder (or a chosen folder) is imported when it changes.
- **Changed:** Sectors moved to its own tab.
- **Changed:** Uploaded CSV clears after a manual import.
- **Changed:** Commas in all dollar values; clearer edge under the frozen headers.

## #21
- **Changed:** CSV import reads most broker exports as-is (Schwab, Fidelity, Vanguard, E*TRADE and others): loose header matching, title/total/disclaimer rows skipped, total cost basis turned into average cost, combined "Roth IRA ••••5678" account values split.

## #20
- **New:** Sectors view: holdings by sector, looking through funds to their own sector mix.

## #19
- **New:** Groups / Individual tickers switch on the Dashboard.
- **Changed:** Dashboard shows the current distribution even with no targets.

## Earlier (Dec 17)
- **New:** First version: holdings by hand or CSV, group targets and drift threshold, current vs. target overall and per account, Taxable/Roth trade labels, Buy only mode, a savings account as a savings goal, trades suggested only.
- **New:** Portable Windows app (no Python install) with a small app-only update zip.
- **New:** CSV `account` and `last_4` columns.
- **New:** Everything editable saved in the data folder.
- **New:** Optional per-ticker targets.
- **New:** Dashboard account picker.
- **New:** Suggest groups (built-in list of ~310 funds with names, Yahoo for the rest), Crypto and Commodities groups.
- **New:** Refresh prices with as-of time and an on-start option.
- **New:** Cash needed to reach targets in Buy only mode.
- **Changed:** Uninvested cash kept out of balances and targets; sidebar Cash to add with clickable Available cash.
- **Changed:** Buy/sell rows colored green/red; After trades % preview; real group shown on trades.
- **Changed:** Est. gain hidden for Roth.
- **Changed:** Settings save on first entry; frozen tabs and headings; Target percentages above Groups.
