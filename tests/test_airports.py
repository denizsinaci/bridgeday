import pytest

from bridgeday.airports import AirportDB, GroundGroups, haversine_km, trim_ourairports


@pytest.fixture(scope="module")
def db() -> AirportDB:
    return AirportDB.load()


def test_bundled_data_loads(db):
    assert len(db) > 3000
    nue = db.get("NUE")
    assert nue.country == "DE" and nue.is_commercial
    with pytest.raises(KeyError, match="Unknown airport"):
        db.get("XXX")


def test_country_airports_are_commercial_and_large_first(db):
    spain = db.in_country("ES")
    codes = [a.iata for a in spain]
    assert {"MAD", "BCN", "PMI", "AGP", "TFS", "TFN"} <= set(codes)
    assert all(a.is_commercial for a in spain)
    first_medium = next(i for i, a in enumerate(spain) if a.type == "medium")
    assert all(a.type == "large" for a in spain[:first_medium])


def test_radius(db):
    near = [a.iata for a in db.within_radius("NUE", 200)]
    assert "MUC" in near and "FMM" in near
    assert "NUE" not in near
    assert "PRG" not in near  # ~240 km
    assert near[0] == "MUC"  # nearest first


def test_haversine():
    # Valencia ↔ Alicante is roughly 125 km in a straight line.
    assert 115 < haversine_km(39.4893, -0.4816, 38.2822, -0.5582) < 140


@pytest.mark.parametrize(
    ("a", "b", "expected"),
    [
        ("VLC", "ALC", True),  # same mainland, ~125 km
        ("MAD", "AGP", False),  # same mainland, but > 300 km
        ("PMI", "IBZ", False),  # different islands
        ("TFS", "TFN", True),  # both on Tenerife
        ("LPA", "TFS", False),  # Gran Canaria vs Tenerife
        ("BCN", "PMI", False),  # mainland vs Mallorca
        ("NUE", "MUC", True),
        ("NUE", "KLV", True),  # cross-border, still the continent
        ("CAG", "OLB", True),  # both on Sardinia (~230 km)
        ("CAG", "PMO", False),  # Sardinia vs Sicily
        ("MLN", "AGP", False),  # Melilla is in Africa
        ("BFS", "DUB", True),  # island of Ireland
        ("BFS", "LHR", False),
        ("XXX", "MAD", False),  # unknown airport
        ("MAD", "MAD", True),
    ],
)
def test_ground_connected(db, a, b, expected):
    assert db.ground_connected(a, b, 300) is expected


def test_max_km_is_the_road_estimate(db):
    # VLC–ALC is ~134 km in a straight line, shown as ~175 km by road.
    assert db.road_km("VLC", "ALC") == 175
    assert db.ground_connected("VLC", "ALC", 175)
    assert not db.ground_connected("VLC", "ALC", 170)
    # VLC–BCN: ~296 km straight, ~385 km by road, so outside the 300 km default.
    assert db.road_km("VLC", "BCN") == 385
    assert not db.ground_connected("VLC", "BCN", 300)


def test_ground_group_resolution():
    groups = GroundGroups.load('[landmasses]\nmain = ["AA"]\n[airports]\nISL = "island"\n')
    assert groups.group_of("ISL", "AA") == "island"
    assert groups.group_of("XYZ", "AA") == "main"
    assert groups.group_of("XYZ", "BB") == "mainland-BB"


def test_connected_sets(db):
    sets = db.connected_sets(["VLC", "ALC", "PMI"], 300)
    assert sets["VLC"] == {"VLC", "ALC"}
    assert sets["PMI"] == {"PMI"}


def test_trim_ourairports_filters_rows():
    raw = (
        "id,ident,type,name,latitude_deg,longitude_deg,elevation_ft,continent,iso_country,"
        "iso_region,municipality,scheduled_service,icao_code,iata_code,gps_code,local_code\n"
        '1,LEPA,large_airport,"Palma",39.55,2.73,27,EU,ES,ES-IB,Palma,yes,LEPA,PMI,,\n'
        '2,XXXX,heliport,"Heli",39.5,2.7,0,EU,ES,ES-IB,Palma,yes,,HHH,,\n'
        '3,YYYY,medium_airport,"No service",39.5,2.7,0,EU,ES,ES-IB,X,no,,NOS,,\n'
        '4,ZZZZ,small_airport,"No IATA",39.5,2.7,0,EU,ES,ES-IB,X,yes,,,,\n'
    )
    rows = trim_ourairports(raw)
    assert [r["iata"] for r in rows] == ["PMI"]
    assert rows[0]["type"] == "large"
