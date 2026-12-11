import time
from datetime import date

from fakes import leg

from bridgeday.cache import Cache
from bridgeday.models import GroundTransfer, Leg
from bridgeday.providers.base import Endpoint as E
from bridgeday.providers.base import RateLimiter, cheapest_by_pair, restrict


def test_cache_roundtrip_and_ttl(tmp_path):
    cache = Cache(tmp_path / "c.sqlite3", ttl_seconds=3600)
    assert cache.get("k") is None
    cache.set("k", [{"a": 1}])
    assert cache.get("k") == [{"a": 1}]
    assert len(cache) == 1

    expired = Cache(tmp_path / "c.sqlite3", ttl_seconds=0.01)
    time.sleep(0.03)
    assert expired.get("k") is None
    assert expired.purge_expired() == 1
    assert len(expired) == 0

    disabled = Cache(tmp_path / "d.sqlite3", ttl_seconds=0)
    disabled.set("k", 1)
    assert disabled.get("k") is None
    assert disabled.clear() == 1


def test_leg_serialisation_roundtrip():
    original = leg("NUE", "PMI", "2027-01-22T18:00", "2027-01-22T20:15", 29.99, "FR439")
    copy = Leg.from_dict(original.to_dict())
    assert copy == original
    assert copy.flight_codes == "FR439"


def test_cheapest_by_pair_and_restrict():
    legs = [
        leg("NUE", "PMI", "2027-01-22T18:00", "2027-01-22T20:15", 50),
        leg("NUE", "PMI", "2027-01-22T07:00", "2027-01-22T09:15", 30),
        leg("MUC", "PMI", "2027-01-22T07:00", "2027-01-22T09:15", 40),
        leg("NUE", "LIS", "2027-01-22T07:00", "2027-01-22T09:15", 10),
    ]
    kept = restrict(legs, E.of("NUE", "MUC"), E(("PMI",), country="ES"))
    assert len(kept) == 3
    prices = cheapest_by_pair(kept, date(2027, 1, 22))
    assert [(p.origin, p.price) for p in prices] == [("MUC", 40), ("NUE", 30)]


def test_rate_limiter_spaces_requests():
    limiter = RateLimiter(0.05)
    started = time.monotonic()
    for _ in range(4):
        limiter.wait()
    assert time.monotonic() - started >= 0.12


def test_ground_transfer_estimate():
    t = GroundTransfer("VLC", "ALC", 125.0)
    assert t.road_km_estimate == 165  # 125 km * 1.3, rounded to 5
    assert t.minutes == 145  # 165 km at 80 km/h = 123.75 min, + 20, rounded to 5
    assert t.cost == 25  # 165 * 0.15 = 24.75
    assert t.describe() == "VLC → ALC ~165 km, ~2h25, ~25 EUR"
    assert t.to_dict()["estimated_minutes"] == 145
