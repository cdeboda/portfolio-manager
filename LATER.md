# Later

Ideas saved for later. Nothing here is started until it's asked for.

- **Read broker activity files directly** (saved Dec 28, 2026): import the transaction history exported by Robinhood, Fidelity, Schwab and others, without converting it to `activity.csv` first.
  - Each broker names its columns and types differently, so it needs a real sample from each one, with personal details removed. Samples used as tests must be made up.
  - Some files, such as Robinhood's, don't seem to say which account they're for, so the import has to ask.

- **Read Robinhood's realized gain/loss file** (saved Dec 29, 2026; would be a minor version): fill in the realized gain of sells that are already on the Activity tab.
  - Robinhood's support chat gives it as a CSV, per account and year. Its columns aren't known yet, so it needs a real sample, with personal details removed. Samples used as tests must be made up.
  - It may list each tax lot, so several rows can belong to one sell, and use trade dates where Activity has settlement dates. Match on ticker, shares and dates a few days apart, and ask when it isn't clear.
  - Only empty gains are filled in: what was typed by hand stays.

- **Comparison line on Value over time** (saved Dec 29, 2026; would be a minor version): how the accounts did next to a fund, such as VTI.
  - Only fair with deposits and withdrawals left out, so it belongs to that view of the graph.
  - It needs the fund's past prices from Yahoo Finance, with its dividends counted.

- **Roth contributions this year** (saved Dec 29, 2026; would be a minor version): Roth deposits on the Activity tab against a limit that's typed in.
  - Deposits up to the tax deadline can be for the year before, so each one needs a choice of year.
  - Transfers and rollovers don't count toward the limit.
