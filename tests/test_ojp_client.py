"""Unit tests for the OJP XML client — request builders, parsers, helpers.

Pure/offline: no network, no API key. Every check is a real `assert` so a
regression makes pytest fail (not a swallowed print like the old suite).
"""

import pytest

from swiss_transport_mcp import ojp_client
from swiss_transport_mcp.ojp_client import (
    OJP,
    SIRI,
    _build_place_ref,
    _escape_xml,
    _parse_duration,
    build_location_coord_request,
    build_location_request,
    build_stop_event_request,
    build_trip_request,
    parse_location_response,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def test_escape_xml_neutralises_metacharacters():
    raw = "Z<urich> & \"Bern\" 'HB'"
    escaped = _escape_xml(raw)
    assert "<" not in escaped and ">" not in escaped
    assert "&amp;" in escaped
    assert "&quot;" in escaped
    assert "&apos;" in escaped
    assert "&lt;urich&gt;" in escaped


def test_escape_xml_blocks_injection_payload():
    # A free-text value must not be able to inject a new XML element.
    payload = "</Text></LocationName><Evil>boom</Evil>"
    escaped = _escape_xml(payload)
    assert "<Evil>" not in escaped
    assert "&lt;Evil&gt;" in escaped


def test_build_place_ref_numeric_id_uses_stopplaceref():
    ref = _build_place_ref("8503000")
    assert ref == "<StopPlaceRef>8503000</StopPlaceRef>"


def test_build_place_ref_refuses_a_name():
    # OJP 2.0 has no name-only place reference; `PlaceRefGroup` wants one of six
    # real reference elements. This used to build `<LocationName>` -- the OJP 1.0
    # spelling -- and the resulting request quietly matched nothing. Held
    # against the recorded schema in test_ojp_contract.py.
    with pytest.raises(ValueError):
        _build_place_ref("Zürich HB & Co <x>")


def test_parse_duration_formats():
    assert _parse_duration("PT1H30M") == "1h 30min"
    assert _parse_duration("PT45M") == "45min"
    assert _parse_duration("PT2H") == "2h"
    assert _parse_duration("PT55M42S") == "55min"
    assert _parse_duration("PT30S") == "30s"


# ---------------------------------------------------------------------------
# Request builders
# ---------------------------------------------------------------------------


def test_build_location_request_embeds_escaped_query():
    xml = build_location_request("Zürich HB", limit=5)
    assert "Zürich HB" in xml
    assert 'version="2.0"' in xml
    assert OJP in xml


def test_build_location_request_escapes_injection():
    xml = build_location_request("</foo><Inject/>", limit=3)
    assert "<Inject/>" not in xml
    assert "&lt;Inject/&gt;" in xml


def test_build_stop_event_request_numeric_ref():
    xml = build_stop_event_request("8503000", stop_name="Zürich HB", limit=5)
    assert "<StopPlaceRef>8503000</StopPlaceRef>" in xml
    assert "Zürich HB" in xml


def test_build_trip_request_contains_both_endpoints():
    xml = build_trip_request("8503000", "8507000", limit=2)
    assert "8503000" in xml
    assert "8507000" in xml
    assert "OJPTripRequest" in xml


def test_build_location_coord_request_inserts_coords():
    xml = build_location_coord_request(latitude=47.3769, longitude=8.5417, limit=4)
    assert "47.3769" in xml
    assert "8.5417" in xml


# ---------------------------------------------------------------------------
# Response parser
# ---------------------------------------------------------------------------
#
# Diese Antwort ist **ausgedacht**, nicht aufgezeichnet: Die OJP-Schnittstelle
# verlangt einen Bearer-Token, den CI nicht hat — gemessen in
# `fixtures/upstream_auth_probe.json`, begruendet in `fixtures/PROVENANCE.md`.
# Sie kann dem Parser deshalb nicht widersprechen; sie zeigt nur, dass er tut,
# was ihr Autor erwartet hat.
#
# Was widersprechen kann, ist der aufgezeichnete OJP-2.0-Vertrag: siehe
# `test_ojp_contract.py`. Die Form unten folgt ihm bewusst — Pflichtfelder
# `Name` und `Complete` sind da, `siri:ServiceDelivery` steht im
# SIRI-Namensraum, und die Wurzel traegt `version="2.0"`. Die alte Fassung
# hatte nichts davon.


def _location_fixture() -> str:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<OJP xmlns="{OJP}" xmlns:siri="{SIRI}" version="2.0">
  <OJPResponse>
    <siri:ServiceDelivery>
      <OJPLocationInformationDelivery>
        <PlaceResult>
          <Place>
            <StopPlace>
              <StopPlaceRef>8503000</StopPlaceRef>
              <StopPlaceName><Text>Zürich HB</Text></StopPlaceName>
            </StopPlace>
            <Name><Text>Zürich HB</Text></Name>
            <GeoPosition>
              <siri:Longitude>8.5417</siri:Longitude>
              <siri:Latitude>47.3769</siri:Latitude>
            </GeoPosition>
            <Mode><PtMode>rail</PtMode></Mode>
            <Mode><PtMode>bus</PtMode></Mode>
          </Place>
          <Complete>true</Complete>
          <Probability>0.95</Probability>
        </PlaceResult>
      </OJPLocationInformationDelivery>
    </siri:ServiceDelivery>
  </OJPResponse>
</OJP>"""


def test_parse_location_response_extracts_fields():
    locations = parse_location_response(_location_fixture())
    assert len(locations) == 1
    loc = locations[0]
    assert loc["stop_id"] == "8503000"
    assert loc["name"] == "Zürich HB"
    assert loc["latitude"] == 47.3769
    assert loc["longitude"] == 8.5417
    assert loc["match_quality"] == 0.95
    assert "rail" in loc["transport_modes"]
    assert "bus" in loc["transport_modes"]


def test_parse_location_response_empty_on_no_results():
    empty = f'<OJP xmlns="{OJP}" xmlns:siri="{SIRI}"></OJP>'
    assert parse_location_response(empty) == []


# ---------------------------------------------------------------------------
# Trip response parser — enrichment: occupancy, CO2, amenities, intermediates
# ---------------------------------------------------------------------------


def _trip_fixture() -> str:
    """Shape follows the recorded OJP 2.0 contract (test_ojp_contract.py) and
    a live capture of /ojp20 (IncludeIntermediateStops=true)."""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<OJP xmlns="{OJP}" xmlns:siri="{SIRI}" version="2.0">
  <OJPResponse>
    <siri:ServiceDelivery>
      <OJPTripDelivery>
        <TripResult>
          <Trip>
            <Id>ID-1</Id>
            <Duration>PT58M30S</Duration>
            <StartTime>2026-12-03T21:32:30Z</StartTime>
            <EndTime>2026-12-03T22:31:00Z</EndTime>
            <Transfers>0</Transfers>
            <Distance>118241</Distance>
            <EmissionCO2>
              <KilogramPerPersonKm>0.007</KilogramPerPersonKm>
            </EmissionCO2>
            <Leg>
              <Id>1</Id>
              <Duration>PT58M30S</Duration>
              <TimedLeg>
                <LegBoard>
                  <siri:StopPointRef>ch:1:sloid:3000:500:32</siri:StopPointRef>
                  <StopPointName><Text>Zürich HB</Text></StopPointName>
                  <NameSuffix><Text>PLATFORM_ACCESS_WITHOUT_ASSISTANCE</Text></NameSuffix>
                  <PlannedQuay><Text>32</Text></PlannedQuay>
                  <EstimatedQuay><Text>32</Text></EstimatedQuay>
                  <ServiceDeparture>
                    <TimetabledTime>2026-12-03T21:32:00Z</TimetabledTime>
                    <EstimatedTime>2026-12-03T21:32:30Z</EstimatedTime>
                  </ServiceDeparture>
                  <siri:ExpectedDepartureOccupancy>
                    <siri:FareClass>firstClass</siri:FareClass>
                    <siri:OccupancyLevel>manySeatsAvailable</siri:OccupancyLevel>
                  </siri:ExpectedDepartureOccupancy>
                  <siri:ExpectedDepartureOccupancy>
                    <siri:FareClass>secondClass</siri:FareClass>
                    <siri:OccupancyLevel>fewSeatsAvailable</siri:OccupancyLevel>
                  </siri:ExpectedDepartureOccupancy>
                  <Attribute>
                    <UserText><Text>Aussteigeseite: Links</Text></UserText>
                    <Code>ojp91001DR_InfoCall715_108276_1</Code>
                    <Importance>50</Importance>
                  </Attribute>
                </LegBoard>
                <LegIntermediate>
                  <siri:StopPointRef>ch:1:sloid:218:5:8</siri:StopPointRef>
                  <StopPointName><Text>Olten</Text></StopPointName>
                  <ServiceArrival>
                    <TimetabledTime>2026-12-03T22:02:00Z</TimetabledTime>
                    <EstimatedTime>2026-12-03T22:00:48Z</EstimatedTime>
                  </ServiceArrival>
                  <ServiceDeparture>
                    <TimetabledTime>2026-12-03T22:04:00Z</TimetabledTime>
                    <EstimatedTime>2026-12-03T22:05:00Z</EstimatedTime>
                  </ServiceDeparture>
                  <siri:ExpectedDepartureOccupancy>
                    <siri:FareClass>secondClass</siri:FareClass>
                    <siri:OccupancyLevel>standingRoomOnly</siri:OccupancyLevel>
                  </siri:ExpectedDepartureOccupancy>
                </LegIntermediate>
                <LegAlight>
                  <siri:StopPointRef>ch:1:sloid:7000:4:8</siri:StopPointRef>
                  <StopPointName><Text>Bern</Text></StopPointName>
                  <ServiceArrival>
                    <TimetabledTime>2026-12-03T22:31:00Z</TimetabledTime>
                  </ServiceArrival>
                </LegAlight>
                <Service>
                  <OperatingDayRef>2026-12-03</OperatingDayRef>
                  <JourneyRef>ch:1:sjyid:100001:738-001</JourneyRef>
                  <PublicCode>IC1</PublicCode>
                  <siri:LineRef>ojp:91001:D</siri:LineRef>
                  <siri:DirectionRef>R</siri:DirectionRef>
                  <OperatorRef>ch:1:sboid:100</OperatorRef>
                  <Mode><PtMode>rail</PtMode></Mode>
                  <ProductCategory><Name><Text>InterCity</Text></Name></ProductCategory>
                  <PublishedServiceName><Text>IC1</Text></PublishedServiceName>
                  <TrainNumber>738</TrainNumber>
                  <DestinationText><Text>Bern</Text></DestinationText>
                  <Attribute>
                    <UserText><Text>Gratis-Internet mit der App SBB FreeSurf</Text></UserText>
                    <Code>A__FS</Code>
                    <Importance>50</Importance>
                  </Attribute>
                  <Attribute>
                    <UserText><Text>Businesszone in 1. Klasse</Text></UserText>
                    <Code>A__BZ</Code>
                    <Importance>50</Importance>
                  </Attribute>
                </Service>
              </TimedLeg>
            </Leg>
          </Trip>
        </TripResult>
      </OJPTripDelivery>
    </siri:ServiceDelivery>
  </OJPResponse>
</OJP>"""


def test_parse_trip_response_enrichment():
    from swiss_transport_mcp.ojp_client import parse_trip_response

    trips = parse_trip_response(_trip_fixture())
    assert len(trips) == 1
    trip = trips[0]
    assert trip["duration"] == "58min"
    assert trip["distance_meters"] == 118241
    # CO2 (SustainabilityGroup) — was previously dropped entirely.
    assert trip["co2_kg_per_person_km"] == 0.007
    assert trip["co2_kg_total"] == round(0.007 * 118241 / 1000, 3)

    leg = trip["legs"][0]
    assert leg["type"] == "timed"
    assert leg["from"] == "Zürich HB"
    assert leg["to"] == "Bern"
    assert leg["line"] == "IC1"
    assert leg["train_number"] == "738"
    assert leg["journey_ref"] == "ch:1:sjyid:100001:738-001"
    assert leg["line_ref"] == "ojp:91001:D"
    assert leg["operator_ref"] == "ch:1:sboid:100"
    assert leg["operating_day"] == "2026-12-03"
    assert leg["product_category"] == "InterCity"
    assert leg["platform_from"] == "32"
    assert leg["platform_from_realtime"] == "32"

    # Onboard facilities from Service/Attribute.
    codes = {a["code"] for a in leg["amenities"]}
    assert codes == {"A__FS", "A__BZ"}

    # Board call: occupancy per class, accessibility, attributes, stop ref.
    board = leg["board"]
    assert board["stop_point_ref"] == "ch:1:sloid:3000:500:32"
    assert board["occupancy"] == {
        "first_class": "manySeatsAvailable",
        "second_class": "fewSeatsAvailable",
    }
    assert board["accessibility"] == "platform accessible without assistance"
    assert board["attributes"][0]["text"] == "Aussteigeseite: Links"

    # Intermediate stops (IncludeIntermediateStops=true in the template).
    assert len(leg["intermediate_stops"]) == 1
    inter = leg["intermediate_stops"][0]
    assert inter["name"] == "Olten"
    assert inter["arrival_realtime"] == "2026-12-03T22:00:48Z"
    assert inter["occupancy"] == {"second_class": "standingRoomOnly"}

    alight = leg["alight"]
    assert alight["stop_point_ref"] == "ch:1:sloid:7000:4:8"


def test_build_trip_request_asks_for_intermediate_stops():
    xml = build_trip_request("ch:1:sloid:3000", "ch:1:sloid:7000", limit=2)
    assert "<IncludeIntermediateStops>true</IncludeIntermediateStops>" in xml


# ---------------------------------------------------------------------------
# StopEvent response parser — enrichment: occupancy, onward calls, access
# ---------------------------------------------------------------------------


def _stop_event_fixture() -> str:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<OJP xmlns="{OJP}" xmlns:siri="{SIRI}" version="2.0">
  <OJPResponse>
    <siri:ServiceDelivery>
      <OJPStopEventDelivery>
        <StopEventResult>
          <StopEvent>
            <ThisCall>
              <CallAtStop>
                <siri:StopPointRef>ch:1:sloid:3000:500:32</siri:StopPointRef>
                <StopPointName><Text>Zürich HB</Text></StopPointName>
                <NameSuffix><Text>PLATFORM_NOT_WHEELCHAIR_ACCESSIBLE</Text></NameSuffix>
                <PlannedQuay><Text>32</Text></PlannedQuay>
                <ServiceDeparture>
                  <TimetabledTime>2026-12-03T21:17:00Z</TimetabledTime>
                  <EstimatedTime>2026-12-03T21:18:00Z</EstimatedTime>
                </ServiceDeparture>
                <siri:ExpectedDepartureOccupancy>
                  <siri:FareClass>firstClass</siri:FareClass>
                  <siri:OccupancyLevel>manySeatsAvailable</siri:OccupancyLevel>
                </siri:ExpectedDepartureOccupancy>
                <siri:ExpectedDepartureOccupancy>
                  <siri:FareClass>secondClass</siri:FareClass>
                  <siri:OccupancyLevel>fewSeatsAvailable</siri:OccupancyLevel>
                </siri:ExpectedDepartureOccupancy>
                <Attribute>
                  <UserText><Text>Aussteigeseite: Links</Text></UserText>
                  <Code>ojp91001DR_InfoCall715_108276_1</Code>
                  <Importance>50</Importance>
                </Attribute>
              </CallAtStop>
            </ThisCall>
            <OnwardCall>
              <CallAtStop>
                <siri:StopPointRef>ch:1:sloid:3011:1:1</siri:StopPointRef>
                <StopPointName><Text>Zürich Wiedikon</Text></StopPointName>
                <ServiceArrival>
                  <TimetabledTime>2026-12-03T21:19:00Z</TimetabledTime>
                  <EstimatedTime>2026-12-03T21:20:18Z</EstimatedTime>
                </ServiceArrival>
              </CallAtStop>
            </OnwardCall>
            <Service>
              <OperatingDayRef>2026-12-03</OperatingDayRef>
              <JourneyRef>ch:1:sjyid:100001:738-001</JourneyRef>
              <siri:LineRef>ojp:91001:D</siri:LineRef>
              <OperatorRef>ch:1:sboid:100</OperatorRef>
              <Mode><PtMode>rail</PtMode></Mode>
              <ProductCategory><Name><Text>InterCity</Text></Name></ProductCategory>
              <PublishedServiceName><Text>IC1</Text></PublishedServiceName>
              <TrainNumber>738</TrainNumber>
              <DestinationText><Text>Bern</Text></DestinationText>
              <Attribute>
                <UserText><Text>Gratis-Internet mit der App SBB FreeSurf</Text></UserText>
                <Code>A__FS</Code>
              </Attribute>
            </Service>
          </StopEvent>
        </StopEventResult>
      </OJPStopEventDelivery>
    </siri:ServiceDelivery>
  </OJPResponse>
</OJP>"""


def test_parse_stop_event_response_enrichment():
    from swiss_transport_mcp.ojp_client import parse_stop_event_response

    events = parse_stop_event_response(_stop_event_fixture())
    assert len(events) == 1
    ev = events[0]
    assert ev["line"] == "IC1"
    assert ev["train_number"] == "738"
    assert ev["delay_minutes"] == 1
    # live occupancy per fare class — previously dropped
    assert ev["occupancy"] == {
        "first_class": "manySeatsAvailable",
        "second_class": "fewSeatsAvailable",
    }
    assert ev["accessibility"] == "platform not wheelchair accessible"
    assert ev["stop_point_ref"] == "ch:1:sloid:3000:500:32"
    assert ev["attributes"][0]["text"] == "Aussteigeseite: Links"
    # service refs + onboard facilities
    assert ev["journey_ref"] == "ch:1:sjyid:100001:738-001"
    assert ev["line_ref"] == "ojp:91001:D"
    assert ev["operator_ref"] == "ch:1:sboid:100"
    assert ev["operating_day"] == "2026-12-03"
    assert ev["product_category"] == "InterCity"
    assert ev["amenities"][0]["code"] == "A__FS"
    # onward calls (template now sends IncludeOnwardCalls=true)
    assert ev["onward_calls"][0]["name"] == "Zürich Wiedikon"
    assert ev["onward_calls"][0]["arrival_realtime"] == "2026-12-03T21:20:18Z"


def test_build_stop_event_request_asks_for_onward_calls():
    xml = build_stop_event_request("ch:1:sloid:3000", stop_name="Zürich HB", limit=5)
    assert "<IncludeOnwardCalls>true</IncludeOnwardCalls>" in xml


def test_public_parser_symbols_exist():
    # Guard against accidental API renames the rest of the server relies on.
    for name in (
        "parse_location_response",
        "parse_stop_event_response",
        "parse_trip_response",
    ):
        assert hasattr(ojp_client, name)
