"""Unit tests for the formation formatter against the current formation/v2
response schema (captured live 2026-12-03/04; raw JSON in
transport_mcp_test/generated/ojp_probe/form_*_stop.json / form_*_vehicle.json).
Pure/offline."""

from swiss_transport_mcp.formation import (
    _collect_amenities,
    _extract_vehicles,
    _format_formation,
    _formation_short_string,
)

STOP_BASED = {
    "vehicleJourneyType": "VehicleJourneyStopBased",
    "formationsAtScheduledStops": [
        {
            "formationShort": {
                "formationShortString": "A[2,WR,1,LK]D",
                "vehicleGoals": [{"fromVehicleAtPosition": 1, "toVehicleAtPosition": 4}],
            },
            "scheduledStop": {
                "stopModifications": 0,
                "stopPoint": {"name": "St. Gallen", "uic": 8506302},
                "stopTime": {"arrivalTime": None, "departureTime": "2026-12-04T06:07:00+01:00"},
                "stopType": "H",
                "track": "1",
            },
        }
    ],
    "journeyMetaInformation": {"SJYID": "ch:1:sjyid:100001:708-001", "operationDate": "2026-12-04"},
    "lastUpdate": "2026-12-03T22:07:08+01:00",
    "trainMetaInformation": {"trainNumber": 708, "toCode": "11", "runs": "J"},
}

VEHICLE_BASED = {
    "vehicleJourneyType": "VehicleJourneyVehicleBased",
    "formations": [
        {
            "formationVehicles": [
                {
                    "number": 2,
                    "position": 2,
                    "vehicleIdentifier": {"evn": "94 85 3 502 219-8", "typeCodeName": "B3(502)"},
                    "vehicleProperties": {
                        "number1class": 0,
                        "number2class": 109,
                        "numberBikeHooks": 4,
                        "climated": True,
                        "accessibilityProperties": {
                            "disabledCompartment": True,
                            "wheelchairToilet": False,
                        },
                        "pictoProperties": {"bikePicto": True, "wheelchairPicto": True},
                    },
                    "formationVehicleAtScheduledStops": [
                        {
                            "sectors": "B",
                            "track": "3",
                            "stopPoint": {"name": "Zürich HB", "uic": 8503000},
                        }
                    ],
                }
            ],
            "metaInformation": {"numberVehicles": 8, "numberSeats": 682, "length": 200.6},
        }
    ],
    "journeyMetaInformation": {"SJYID": None, "operationDate": "2026-12-04"},
    "trainMetaInformation": {"trainNumber": 740, "toCode": "11", "runs": "J"},
}


def test_error_body_is_handled():
    out = _format_formation(
        {"error": "No realtime formation data found."}, "738", "SBBP", "2026-12-04", "stop_based"
    )
    assert "738" in out and "No realtime formation data found." in out


def test_stop_based_schema():
    out = _format_formation(STOP_BASED, "708", "SBBP", "2026-12-04", "stop_based")
    assert "St. Gallen (UIC 8506302)" in out
    assert "ab 06:07" in out
    assert "Gleis 1" in out
    assert "SJYID ch:1:sjyid:100001:708-001" in out
    assert "A[2,WR,1,LK]D" in out  # formationShortString nested under formationShort


def test_vehicle_based_schema_and_accessibility():
    out = _format_formation(VEHICLE_BASED, "740", "SBBP", "2026-12-04", "vehicle_based")
    assert "Wagen 2" in out
    assert "B3(502)" in out and "94 85 3 502 219-8" in out
    assert "2. Kl 109" in out
    assert "🚲 4 Velohaken" in out
    assert "8 Fahrzeuge, 682 Sitzplätze, 200.6 m" in out
    assert "Sektoren B" in out
    amenities = _collect_amenities(VEHICLE_BASED)
    assert "♿ Rollstuhlabteil" in amenities
    assert "🚲 Velo" in amenities
    assert "♿ Rollstuhl" in amenities
    assert "❄️ Klimatisiert" in amenities


def test_extract_vehicles_and_short_string_fallbacks():
    assert len(_extract_vehicles(VEHICLE_BASED)) == 1
    assert _formation_short_string(STOP_BASED["formationsAtScheduledStops"][0]) == "A[2,WR,1,LK]D"
    # legacy flat key still works
    assert _formation_short_string({"formationShortString": "X"}) == "X"
