"""In-memory instrument registry with duplicate-identity protection."""

from instruments.models import Instrument


class InstrumentRegistry:
    """Store validated instruments by internal and canonical identity.

    The first version is deliberately in-memory. A persistent instrument
    master and exchange/vendor import adapters will be added after the
    identity model is validated.
    """

    def __init__(self, instruments=()):
        self._by_id = {}
        self._by_key = {}
        for instrument in instruments:
            self.register(instrument)

    def register(self, instrument: Instrument) -> Instrument:
        if not isinstance(instrument, Instrument):
            raise TypeError("Only validated Instrument objects can be registered.")

        key = instrument.canonical_key
        existing_id = self._by_id.get(instrument.instrument_id)
        if existing_id is not None:
            raise ValueError(
                f"Duplicate instrument_id: {instrument.instrument_id}."
            )

        existing_key = self._by_key.get(key)
        if existing_key is not None:
            raise ValueError(f"Duplicate instrument contract: {key}.")

        self._by_id[instrument.instrument_id] = instrument
        self._by_key[key] = instrument.instrument_id
        return instrument

    def get(self, instrument_id: str) -> Instrument:
        try:
            return self._by_id[instrument_id]
        except KeyError as exc:
            raise KeyError(f"Unknown instrument_id: {instrument_id}.") from exc

    def find(self, canonical_key: str) -> Instrument:
        instrument_id = self._by_key.get(canonical_key)
        if instrument_id is None:
            raise KeyError(f"Unknown instrument contract: {canonical_key}.")
        return self._by_id[instrument_id]

    def list_instruments(
        self,
        *,
        market=None,
        exchange=None,
        segment=None,
        asset_class=None,
        instrument_type=None,
        active_only=False,
    ):
        """Return instruments filtered by any supplied metadata fields."""
        filters = {
            "market": market,
            "exchange": exchange,
            "segment": segment,
            "asset_class": asset_class,
            "instrument_type": instrument_type,
        }
        normalized = {
            name: (
                value.value if hasattr(value, "value")
                else str(value).strip().upper()
            )
            for name, value in filters.items()
            if value is not None
        }

        results = []
        for instrument in self._by_id.values():
            if active_only and not instrument.active:
                continue

            matched = True
            for name, expected in normalized.items():
                actual = getattr(instrument, name)
                actual = actual.value if hasattr(actual, "value") else str(actual)
                if actual.upper() != expected:
                    matched = False
                    break

            if matched:
                results.append(instrument)

        return tuple(sorted(results, key=lambda item: item.canonical_key))

    def __len__(self):
        return len(self._by_id)
