"""Unit tests for the occupancy module — ZIP-based dataset + renamed schema keys.

Pure/offline: builds an in-memory ZIP shaped like the live
`occupancyforecastjson.zip` (captured 2026-12-03: entries
`{date}/operator-{ref}.json`, section key `expectedDepartureOccupancies`).
"""

import io
import json
import zipfile

from swiss_transport_mcp import occupancy as occ


def _make_zip(date: str, operator: str, payload: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(f"{date}/operator-{operator}.json", json.dumps(payload))
    return buf.getvalue()


def test_section_forecasts_supports_new_and_legacy_key():
    section_new = {
        "expectedDepartureOccupancies": [{"fareClass": "secondClass", "occupancyLevel": "full"}]
    }
    section_old = {
        "expectedDepartureOccupancy": [
            {"fareClass": "secondClass", "occupancyLevel": "lowOccupancy"}
        ]
    }
    assert occ._section_forecasts(section_new)[0]["occupancyLevel"] == "full"
    assert occ._section_forecasts(section_old)[0]["occupancyLevel"] == "lowOccupancy"
    assert occ._section_forecasts({}) == []


def test_worst_occupancy_uses_renamed_key():
    section = {
        "expectedDepartureOccupancies": [
            {"fareClass": "firstClass", "occupancyLevel": "lowOccupancy"},
            {"fareClass": "secondClass", "occupancyLevel": "standingRoomOnly"},
        ]
    }
    assert "Stehplätze" in occ._get_worst_occupancy(section)


def test_zip_member_extraction(monkeypatch):
    payload = {
        "operatorRef": "82",
        "opDate": "2026-12-03",
        "lastUpdated": "2026-12-03T04:00:00Z",
        "version": "0.9",
        "trains": [
            {
                "trainNumber": 2355,
                "journeyRef": "ch:1:sjyid:82:2355-001",
                "sections": [
                    {
                        "departureStationId": "8503000",
                        "departureStationName": "Zürich HB",
                        "departureTime": "07:12:00",
                        "destinationStationId": "8503202",
                        "destinationStationName": "Thalwil",
                        "expectedDepartureOccupancies": [
                            {"fareClass": "firstClass", "occupancyLevel": "manySeatsAvailable"},
                            {"fareClass": "secondClass", "occupancyLevel": "fewSeatsAvailable"},
                        ],
                    }
                ],
            }
        ],
    }
    zip_bytes = _make_zip("2026-12-03", "82", payload)

    class FakeResp:
        content = zip_bytes

        def raise_for_status(self):
            pass

    class FakeClient:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url):
            return FakeResp()

    import httpx

    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    occ._ZIP_MEMBER_CACHE.clear()

    import asyncio

    data = asyncio.run(
        occ._fetch_occupancy_from_zip("https://example.invalid/occ.zip", "82", "2026-12-03")
    )
    assert data is not None
    assert data["trains"][0]["trainNumber"] == 2355
    # second call served from the member cache (no HTTP)
    data2 = asyncio.run(
        occ._fetch_occupancy_from_zip("https://example.invalid/occ.zip", "82", "2026-12-03")
    )
    assert data2 == data
    # unknown date -> None
    occ._ZIP_MEMBER_CACHE.clear()
    missing = asyncio.run(
        occ._fetch_occupancy_from_zip("https://example.invalid/occ.zip", "82", "2030-01-01")
    )
    assert missing is None


def test_operator_map_includes_zentralbahn():
    assert occ.OPERATOR_MAP["86"] == "Zentralbahn (zb)"
