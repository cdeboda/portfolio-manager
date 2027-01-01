# Later

Ideas saved for later. Nothing here is started until it's asked for.

- **Read broker activity files directly** (saved Dec 28, 2026): import the transaction history exported by Robinhood, Fidelity, Schwab and others, without converting it to `activity.csv` first.
  - Each broker names its columns and types differently, so it needs a real sample from each one, with personal details removed. Samples used as tests must be made up.
  - Some files, such as Robinhood's, don't seem to say which account they're for, so the import has to ask.

- **Comparison line on Value over time** (saved Dec 29, 2026; would be a minor version): how the accounts did next to a fund, such as VTI.
  - Only fair with deposits and withdrawals left out, so it belongs to that view of the graph.
  - It needs the fund's past prices from Yahoo Finance, with its dividends counted.

- **Roth contributions this year** (saved Dec 29, 2026; would be a minor version): Roth deposits on the Activity tab against a limit that's typed in.
  - Deposits up to the tax deadline can be for the year before, so each one needs a choice of year.
  - Transfers and rollovers don't count toward the limit.
