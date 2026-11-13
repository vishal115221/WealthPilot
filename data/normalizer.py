"""Shared OHLCV validation and timestamp normalisation."""

import pandas as pd

REQUIRED_COLUMNS = ["Open", "High", "Low", "Close", "Volume"]


def normalize_datetime_index(index) -> pd.DatetimeIndex:
    """Return a UTC-aware DatetimeIndex.

    Naive timestamps are interpreted as UTC. Providers with local exchange
    timestamps must supply timezone-aware values so their offset is preserved.
    """
    result = pd.DatetimeIndex(pd.to_datetime(index, errors="coerce"))
    if result.tz is None:
        return result.tz_localize("UTC")
    return result.tz_convert("UTC")


def normalize_ohlcv(frame: pd.DataFrame, *, symbol: str = "unknown") -> pd.DataFrame:
    if not isinstance(frame, pd.DataFrame) or frame.empty:
        raise ValueError(f"No market data returned for {symbol!r}.")

    result = frame.copy()

    if isinstance(result.columns, pd.MultiIndex):
        selected = None
        for level in range(result.columns.nlevels):
            values = set(map(str, result.columns.get_level_values(level)))
            if set(REQUIRED_COLUMNS).issubset(values):
                selected = level
                break
        if selected is None:
            raise ValueError(f"Unsupported MultiIndex columns for {symbol!r}.")
        result.columns = result.columns.get_level_values(selected)

    missing = set(REQUIRED_COLUMNS).difference(map(str, result.columns))
    if missing:
        raise ValueError(
            f"Market data for {symbol!r} is missing columns: {sorted(missing)}"
        )

    result = result.loc[:, REQUIRED_COLUMNS].copy()
    result.index = normalize_datetime_index(result.index)
    result = result.loc[~result.index.isna()]

    if result.empty:
        raise ValueError(f"No valid timestamps for {symbol!r}.")

    for column in REQUIRED_COLUMNS:
        result[column] = pd.to_numeric(result[column], errors="coerce")

    result = result.dropna(subset=REQUIRED_COLUMNS)
    result = result[~result.index.duplicated(keep="last")].sort_index()
    result = result[result["Volume"] >= 0]

    if result.empty:
        raise ValueError(f"No usable OHLCV rows for {symbol!r}.")

    result.index.name = "Date"
    return result
