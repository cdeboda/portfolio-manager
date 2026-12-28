# Later

Ideas saved for later. Nothing here is started until it's asked for.

- **Buys and sells in Activity** (saved Dec 28, 2026; would be a minor version): record trades already made, from `activity.csv` or by hand.
  - Sells: show realized gains for the year, and count sold shares in Total return.
  - Buys with sells: the wash sale warning could check real trades from the last 30 days, not only the ones the app suggests.
  - Needs optional columns in `activity.csv` for shares, price and realized gain. Files in the 1.13.0 format must still import.
  - Record only: they never change share counts, which come from `holdings.csv`, and they don't affect the Value over time graph.
  - Several identical partial fills on one day are separate trades, so shares must be part of the duplicate check.
  - Fees: a `fee` type, such as Robinhood Gold, to show what was paid this year. Fees stay in the graph as a cost, not as money taken out.

- **Read broker activity files directly** (saved Dec 28, 2026): import the transaction history exported by Robinhood, Fidelity, Schwab and others, without converting it to `activity.csv` first.
  - Each broker names its columns and types differently, so it needs a real sample from each one, with personal details removed. Samples used as tests must be made up.
  - Some files, such as Robinhood's, don't seem to say which account they're for, so the import has to ask.
