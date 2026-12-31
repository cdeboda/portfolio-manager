"""Suggest a group for each ticker: built-in list first, then Yahoo Finance's fund category.

Suggestions only. Nothing is saved until the user reviews and applies them.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

from .fund_names import NAMES

US, INTL, BONDS, CASH, CRYPTO, COMMOD = (
    "US Stocks", "International Stocks", "Bonds", "Cash Equivalents", "Crypto", "Commodities")

_BUILTIN = {
    US: """
        VTI VOO IVV SPY SPLG ITOT SCHB SCHX SCHK SPTM IWV VV MGC DIA QQQ QQQM ONEQ
        VUG VTV IWF IWD SCHG SCHV SPYG SPYV IVW IVE MGK MGV VONG VONV IUSG IUSV
        VO IJH MDY SCHM IWR SPMD VOT VOE IWP IWS
        VB IJR IWM SCHA VBR VBK IWN IWO SPSM AVUV AVUS DFAC DFUS DFAS DFAT DFSV
        SCHD VIG VYM DGRO NOBL DVY HDV SDY SPHD SPYD FDVV DGRW JEPI JEPQ
        RSP QUAL MTUM USMV SPLV VFH VGT VHT VDE VNQ SCHH XLK XLF XLV XLE XLI XLY XLP XLU XLB XLRE XLC
        SMH SOXX ARKK VOX VCR VDC VIS VAW VPU IYR
        VTSAX VFIAX VTSMX VFINX FXAIX FSKAX FZROX SWTSX SWPPX FNILX VIMAX VSMAX VIGAX VVIAX
        FSMDX FSSNX VDADX VHYAX
    """,
    INTL: """
        VXUS VEA VWO IXUS IEFA IEMG EFA EEM SCHF SCHE SCHY SPDW SPEM VEU VSS VGK VPL EWJ
        IDEV ACWX CWI DFAI DFAE DFIV AVDV AVEM AVDE EFV EFG IEUR MCHI FXI INDA EWZ EWC EWU
        VTIAX VFWAX VTMGX VEMAX VTPSX FTIHX FZILX FSPSX FPADX SWISX
    """,
    BONDS: """
        BND AGG SCHZ IUSB BNDX IAGG FBND SPAB VTEB MUB TIP SCHP VTIP STIP
        BSV BIV BLV VGSH VGIT VGLT SHY IEI IEF TLH TLT GOVT SCHO SCHR SCHQ SPTS SPTI SPTL
        VCSH VCIT VCLT LQD IGSB IGIB HYG JNK USHY SHYG VWOB EMB SJNK FLOT
        VBTLX VBMFX FXNAX SWAGX VTABX VBIRX VSBSX VFIUX VAIPX FIPDX VWIUX
    """,
    CASH: """
        SGOV BIL SHV TFLO USFR GBIL CLTL BILS XBIL TBIL JPST MINT ICSH NEAR PULS GSY
        VMFXX SPAXX FDRXX SWVXX FZFXX SNVXX VUSXX
    """,
    CRYPTO: """
        IBIT FBTC GBTC BTC BITB ARKB BTCO HODL BRRR EZBC BTCW DEFI BITO BTF
        ETHA FETH ETHE ETH ETHW EZET QETH CETH ETHV
        BITW BITQ BSOL GSOL SOLZ XRPR
    """,
    COMMOD: """
        IAU IAUM GLD GLDM SGOL AAAU BAR OUNZ PHYS SLV SIVR PSLV PPLT PALL GLTR
        GDX GDXJ RING SIL SILJ
        PDBC DBC GSG COMT BCI CMDY DJP FTGC DBA DBB USO UNG CPER
    """,
}
BUILTIN: dict[str, str] = {t: g for g, block in _BUILTIN.items() for t in block.split()}

# Crypto coins as brokers show them (bare symbols). Yahoo lists coins as SYMBOL-USD, and some need a numeric
# suffix where the plain name is taken. Bare tickers like SOL or ONE are unrelated stocks on Yahoo, so coins
# are always looked up by these ids. symbol -> (name, Yahoo ids to try in order)
COINS: dict[str, tuple[str, tuple[str, ...]]] = {
    "BTC": ("Bitcoin", ("BTC-USD",)),
    "ETH": ("Ethereum", ("ETH-USD",)),
    "SOL": ("Solana", ("SOL-USD",)),
    "ADA": ("Cardano", ("ADA-USD",)),
    "BNB": ("BNB", ("BNB-USD",)),
    "DOGE": ("Dogecoin", ("DOGE-USD",)),
    "XRP": ("XRP", ("XRP-USD",)),
    "SGB": ("Songbird", ("SGB12186-USD", "SGB1-USD", "SGB-USD")),
    "USDT": ("Tether USDt (stablecoin)", ("USDT-USD",)),
    "USDC": ("USD Coin (stablecoin)", ("USDC-USD",)),
    "ONE": ("Harmony", ("ONE3945-USD", "ONE-USD")),
    "LTC": ("Litecoin", ("LTC-USD",)),
    "BCH": ("Bitcoin Cash", ("BCH-USD",)),
    "ETC": ("Ethereum Classic", ("ETC-USD",)),
    "AVAX": ("Avalanche", ("AVAX-USD",)),
    "DOT": ("Polkadot", ("DOT-USD",)),
    "LINK": ("Chainlink", ("LINK-USD",)),
    "SHIB": ("Shiba Inu", ("SHIB-USD",)),
    "PEPE": ("Pepe", ("PEPE24478-USD", "PEPE-USD")),
    "POL": ("Polygon", ("POL28321-USD", "POL-USD")),
    "MATIC": ("Polygon (old MATIC)", ("MATIC-USD",)),
    "TRX": ("TRON", ("TRX-USD",)),
    "XLM": ("Stellar", ("XLM-USD",)),
    "XTZ": ("Tezos", ("XTZ-USD",)),
    "ALGO": ("Algorand", ("ALGO-USD",)),
    "HBAR": ("Hedera", ("HBAR-USD",)),
    "ATOM": ("Cosmos", ("ATOM-USD",)),
    "UNI": ("Uniswap", ("UNI7083-USD", "UNI-USD")),
    "AAVE": ("Aave", ("AAVE-USD",)),
    "COMP": ("Compound", ("COMP5692-USD", "COMP-USD")),
    "SUI": ("Sui", ("SUI20947-USD", "SUI-USD")),
    "APT": ("Aptos", ("APT21794-USD", "APT-USD")),
    "ARB": ("Arbitrum", ("ARB11841-USD", "ARB-USD")),
    "OP": ("Optimism", ("OP-USD",)),
    "XMR": ("Monero", ("XMR-USD",)),
    "BONK": ("Bonk", ("BONK-USD",)),
    "WIF": ("dogwifhat", ("WIF-USD",)),
    "FLR": ("Flare", ("FLR-USD",)),
    "QNT": ("Quant", ("QNT-USD",)),
    "XCN": ("Onyxcoin", ("XCN-USD",)),
    "HYPE": ("Hyperliquid", ("HYPE32196-USD", "HYPE-USD")),
    "ALEO": ("Aleo", ("ALEO-USD",)),
    "FORTH": ("Ampleforth Governance Token", ("FORTH-USD",)),
    "GRT": ("The Graph", ("GRT6719-USD",)),
    "USDS": ("USDS (stablecoin)", ("USDS33039-USD",)),
}
# BTC and ETH are also Grayscale fund tickers; both are Crypto either way. Prices pick whichever quote is
# closest to the price you already have (see prices.py).
for _sym in COINS:
    BUILTIN.setdefault(_sym, CRYPTO)
for _sym, (_name, _ids) in COINS.items():
    NAMES.setdefault(_sym, _name)


def is_coin(symbol: str) -> bool:
    """A crypto coin (not a fund) by its usual broker symbol."""
    return str(symbol).upper() in COINS


def far_off(price: float | None, saved: float | None) -> bool:
    """Whether a quote is so far from the saved price that it's probably for something else with the same ticker
    (AMP is a stock and a coin). A real price rarely moves five times between two updates. False if either is unknown."""
    if not price or not saved or price <= 0 or saved <= 0:
        return False
    return price > 5 * saved or saved > 5 * price



def likely_coins(holdings) -> set[str]:
    """Tickers that aren't built in, held only in accounts where everything else is crypto, so probably coins even if a
    stock has the same ticker (NMR is a coin and Nomura). `holdings` has account_id, symbol and group.

    An account counts when it has at least three other coins, more of them than tickers the app can't place, and nothing
    known to be something else (a fund on the built-in list, or a ticker in another group)."""
    def kind(symbol: str, group) -> str:
        if symbol in COINS or (group == CRYPTO and symbol not in BUILTIN):
            return "coin"
        return "other" if symbol in BUILTIN or (isinstance(group, str) and group) else "unknown"

    yes, no = set(), set()
    for _, h in holdings.groupby("account_id"):
        kinds = {str(s).upper(): kind(str(s).upper(), g) for s, g in zip(h["symbol"], h["group"])}
        for s in kinds:
            if s in BUILTIN or "-" in s:
                continue
            rest = [k for t, k in kinds.items() if t != s]
            fits = "other" not in rest and rest.count("coin") >= 3 and rest.count("coin") > rest.count("unknown")
            (yes if fits else no).add(s)
    return yes - no


# Yahoo / Morningstar fund categories -> group. Checked in order; first keyword hit wins.
_CATEGORY_RULES: list[tuple[tuple[str, ...], str]] = [
    (("digital asset", "crypto", "bitcoin", "ethereum", "blockchain"), CRYPTO),
    (("commodit", "precious metal", "gold", "silver"), COMMOD),
    (("money market", "ultrashort", "ultra-short", "prime money", "government money"), CASH),
    (("bond", "fixed income", "treasury", "muni", "inflation-protected", "bank loan",
      "high yield", "corporate", "securitized", "mortgage", "preferred stock"), BONDS),
    (("foreign", "world", "global", "international", "emerging", "europe", "japan",
      "china", "india", "pacific", "asia", "latin america", "diversified emerging", "ex-us"), INTL),
    (("large", "mid-cap", "mid cap", "small", "technology", "health", "financial", "energy",
      "real estate", "utilities", "industrials", "consumer", "communications", "natural resources",
      "equity", "derivative income", "dividend"), US),
]


# For funds Yahoo gives no (or a misleading) category, e.g. new bitcoin ETFs or buffered bitcoin funds whose
# category is "Derivative Income". The fund's own name is a reliable signal for these. Word boundaries keep
# "Goldman Sachs ..." out of gold, and "Together" out of ether.
_NAME_RULES: list[tuple[re.Pattern, str]] = [
    (re.compile(r"\b(bitcoin|btc|ether|ethereum|eth|crypto\w*|solana|xrp|digital assets?|dogecoin|litecoin)\b", re.I),
     CRYPTO),
    (re.compile(r"\b(gold|silver|platinum|palladium|precious metals?|commodit\w*)\b", re.I), COMMOD),
]


def name_to_group(name: str | None, quote_type: str | None = None) -> str | None:
    """Crypto / commodity funds recognized by their name. Only for funds, not individual stocks
    (a gold miner or bitcoin miner stock is still a stock)."""
    if not name or (quote_type or "").upper() not in ("ETF", "MUTUALFUND", "CLOSEDENDFUND", ""):
        return None
    for pat, group in _NAME_RULES:
        if pat.search(name):
            return group
    return None


def category_to_group(category: str | None, quote_type: str | None = None, country: str | None = None) -> str | None:
    qt = (quote_type or "").upper()
    if qt == "MONEYMARKET":
        return CASH
    if qt == "CRYPTOCURRENCY":
        return CRYPTO
    if qt == "EQUITY":  # an individual stock
        if not country:
            return None
        return US if country.strip().lower() in ("united states", "usa", "us") else INTL
    cat = (category or "").lower()
    if not cat:
        return None
    for words, group in _CATEGORY_RULES:
        if any(w in cat for w in words):
            return group
    return None


def yf_setup():
    """Import yfinance with its cache kept inside the app's data folder. None if not installed."""
    try:
        import yfinance as yf
    except ImportError:
        return None
    import logging
    logging.getLogger("yfinance").setLevel(logging.CRITICAL)  # no "symbol may be delisted" noise in the console
    try:
        cache = Path(os.environ.get("PORTFOLIO_DB", "portfolio.db")).resolve().parent / "yf-cache"
        cache.mkdir(parents=True, exist_ok=True)
        yf.set_tz_cache_location(str(cache))
    except Exception:  # noqa: BLE001
        pass
    return yf


def share_class(symbol) -> str:
    """One spelling for a share class, to compare tickers: BRK.B, BRK/B, BRK B and BRK-B are all BRK.B."""
    s = str(symbol or "").strip().upper()
    m = re.fullmatch(r"([A-Z]{1,5})[./ -]([A-Z])", s)
    return f"{m[1]}.{m[2]}" if m else s


def yahoo_ids(symbol: str) -> list[str]:
    """How Yahoo may write a ticker. A share class has a dash there: BRK.B or BRK/B is BRK-B. A dot can also be an exchange,
    as in BP.L, so the ticker itself is tried too."""
    s = symbol.upper()
    m = re.fullmatch(r"([A-Z]{1,5})[./ ]([A-Z])", s)
    return [f"{m[1]}-{m[2]}", *([s] if "." in s else [])] if m else [s]


def _yahoo_info(symbol: str) -> dict | None:
    """Fetch Yahoo Finance's profile for one ticker. Returns None when offline or not found."""
    yf = yf_setup()
    if yf is None:
        return None
    ids = yahoo_ids(symbol)
    for i in ids:
        try:
            info = yf.Ticker(i).info or None
        except Exception:  # noqa: BLE001
            continue
        if info and (info.get("quoteType") or i == ids[-1]):
            return info
    return None


def _quote(info: dict | None) -> float | None:
    keys = ("regularMarketPrice", "currentPrice", "navPrice", "previousClose")
    return next((float(info[k]) for k in keys if info.get(k)), None) if info else None


def suggest_groups(symbols: list[str], use_internet: bool = True, fetch=_yahoo_info, prices: dict[str, float] | None = None,
                   likely: set[str] = frozenset()) -> list[dict]:
    """One row per symbol: Ticker, Name, Suggested group (or None), Source.

    The built-in list is used first. If the group or the name is still missing after that,
    Yahoo Finance fills in only what's missing. `prices` are the saved ones: when Yahoo's price for a ticker is nowhere
    near, it's a coin with the same ticker if that one's price fits, and otherwise nothing is suggested. For the
    `likely` coins (see likely_coins) the coin is tried first.
    """
    rows = []
    for sym in symbols:
        sym = sym.strip().upper()
        group, name = BUILTIN.get(sym), NAMES.get(sym, "")
        sources = ["Built-in list"] if (group or name) else []
        if (not group or not name) and use_internet:
            info = fetch(sym)
            saved = (prices or {}).get(sym)
            if not group and "-" not in sym and saved and (not info or sym in likely or far_off(_quote(info), saved)):
                coin = fetch(f"{sym}-USD")
                fits = coin and str(coin.get("quoteType")).upper() == "CRYPTOCURRENCY" and _quote(coin) and not far_off(_quote(coin), saved)
                if fits or (info and far_off(_quote(info), saved)):
                    rows.append({"Ticker": sym, "Name": (coin.get("longName") or coin.get("shortName") or "") if fits else name,
                                 "Suggested group": CRYPTO if fits else None,
                                 "Source": "Yahoo: crypto coin, its price fits yours" if fits else
                                 "Yahoo: the price is nowhere near yours, so this may be something else. Choose a group yourself"})
                    continue
            if info:
                qt, cat, country = info.get("quoteType"), info.get("category"), info.get("country")
                filled = []
                if not name:
                    name = info.get("longName") or info.get("shortName") or ""
                    if name:
                        filled.append("name")
                if not group:
                    yname = info.get("longName") or info.get("shortName") or name
                    by_name = name_to_group(yname, qt)
                    group = by_name or category_to_group(cat, qt, country)
                    detail = f"stock, {country or 'country unknown'}" if qt == "EQUITY" else (
                        cat or (qt.lower() if qt else "no category"))
                    if by_name:
                        detail += f"; fund name says {by_name.lower()}"
                    filled.append(detail + ("" if group else ", couldn't classify"))
                if filled:
                    sources.append("Yahoo: " + "; ".join(filled))
            elif not group:
                sources.append("Yahoo: no data (offline or unknown ticker)")
        elif not group:
            sources.append("Not in built-in list")
        rows.append({"Ticker": sym, "Name": name, "Suggested group": group, "Source": " + ".join(sources)})
    return rows
