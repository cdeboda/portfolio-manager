# Later

Ideas saved for later. Nothing here is started until it's asked for.

- **Read broker activity files directly** (saved Dec 28, 2026): import the transaction history exported by Robinhood, Fidelity, Schwab and others, without converting it to `activity.csv` first.
  - Each broker names its columns and types differently, so it needs a real sample from each one, with personal details removed. Samples used as tests must be made up.
  - Some files, such as Robinhood's, don't seem to say which account they're for, so the import has to ask.

- **Read Robinhood's realized gain/loss file** (saved Dec 29, 2026; would be a minor version): fill in the realized gain of sells that are already on the Activity tab.
  - Robinhood's support chat gives it as a CSV, per account and year. Its columns aren't known yet, so it needs a real sample, with personal details removed. Samples used as tests must be made up.
  - It may list each tax lot, so several rows can belong to one sell, and use trade dates where Activity has settlement dates. Match on ticker, shares and dates a few days apart, and ask when it isn't clear.
  - Only empty gains are filled in: what was typed by hand stays.

- **Slim down the full zip** (saved Dec 29, 2026): do it the next time Python or the libraries are updated, as it means rebuilding `python\` and a full test. Measured on 1.14.0: 260 MB unpacked, 91 MB zipped.
  - Chart and map types the app doesn't use, in Streamlit's `static\js` (Plotly, DeckGl, syntax highlighter): 10 MB, 3 MB zipped. They only load when a screen uses them.
  - Parquet and dataset parts of pyarrow: up to 12 MB, 4.5 MB zipped. Another library may load them at startup, so check that first.
  - Keep the precompiled files (`.pyc`, 50 MB): without them every start is slow.

- **Check for updates in Settings > About** (saved Dec 29, 2026; would be a minor version): a button that compares the installed version with the latest GitHub release, shows what's new and links to it.
  - The repo is private and a release can't be more public than its repo. Options, Dec 29: (a), the choice so far, or (b).
  - (a) A second, public repo with only the latest release (zips and changelog), updated by the build, which also removes the release before it. This repo stays private. Don't put an access key in the app.
  - (b) Make this whole repo public. Simpler: one repo, and the build stays as it is. But it also shows every past commit, branch, release and note like this one, including anything personal that was removed later. Check the full history first, or start a public repo from a clean copy without it.
  - With (a), a patch only has the app-only zip, so keep the last full zip there too, or new users can't install it.
  - Before the first one goes public: ask for a go to create the repo, read the README and changelog for anything personal, and choose a license or none. Anyone who downloads the zip can read the app's code.
  - Only when the button is clicked, or behind a setting, and never when internet use is turned off. Nothing about the accounts is sent.
  - It only tells you: downloading and installing stay by hand, unless that's asked for.
