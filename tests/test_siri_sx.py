"""Unit tests for the SIRI-SX parser — multi-feed (planned + unplanned) and
the enriched per-situation fields. Pure/offline, synthetic XML shaped like
the live /la/siri-sx* responses (see transport_mcp_test/generated/ojp_probe)."""

from swiss_transport_mcp.siri_sx import _parse_siri_sx_multi

SIRI = "http://www.siri.org.uk/siri"


def _feed(situations: str) -> str:
    return (
        f'<?xml version="1.0" encoding="utf-8"?><Siri xmlns="{SIRI}" version="2.0">'
        f"<ServiceDelivery><SituationExchangeDelivery><Situations>{situations}"
        f"</Situations></SituationExchangeDelivery></ServiceDelivery></Siri>"
    )


PLANNED_SIT = f"""
<PtSituationElement>
  <SituationNumber>ch:1:sstid:1:planned-1</SituationNumber>
  <Planned>true</Planned>
  <AlertCause>constructionWork</AlertCause>
  <ScopeType>stopPlace</ScopeType>
  <Severity>normal</Severity>
  <ValidityPeriod><StartTime>2026-12-05T17:00:00Z</StartTime><EndTime>2026-12-05T20:00:00Z</EndTime></ValidityPeriod>
  <Summary xml:lang="DE">Haltestelle Grand-Place nicht bedient</Summary>
  <Description xml:lang="DE">Betroffen: Linien 421, 431</Description>
  <Affects><StopPlaces><AffectedStopPlace>
    <StopPlaceRef>ch:1:sloid:1587</StopPlaceRef>
    <PlaceName>Crans-Montana, Grand-Place</PlaceName>
  </AffectedStopPlace></StopPlaces></Affects>
  <Consequences><Consequence><Condition>diverted</Condition></Consequence></Consequences>
  <InfoLink><Uri>https://example.ch/sx/planned-1</Uri></InfoLink>
</PtSituationElement>"""

UNPLANNED_SIT = f"""
<PtSituationElement>
  <SituationNumber>ch:1:sstid:1:unplanned-1</SituationNumber>
  <Planned>false</Planned>
  <AlertCause>liftFailure</AlertCause>
  <ScopeType>stopPlace</ScopeType>
  <Severity>severe</Severity>
  <ValidityPeriod><StartTime>2026-12-03T07:42:00Z</StartTime><EndTime>2026-12-06T17:00:00Z</EndTime></ValidityPeriod>
  <Summary xml:lang="DE">Lift ausgefallen</Summary>
  <Description xml:lang="DE">Bahnhof: Lift zur Passerelle defekt</Description>
  <Affects><StopPlaces><AffectedStopPlace>
    <StopPlaceRef>ch:1:sloid:3000</StopPlaceRef>
    <PlaceName>Zürich HB</PlaceName>
  </AffectedStopPlace></StopPlaces></Affects>
  <Consequences><Consequence><Condition>unknown</Condition></Consequence></Consequences>
</PtSituationElement>"""


def test_multi_feed_merges_and_tags_planned_flag():
    out = _parse_siri_sx_multi(
        [("siri_sx", _feed(PLANNED_SIT)), ("siri_sx_unplanned", _feed(UNPLANNED_SIT))],
        filter_text=None,
        language="DE",
        max_results=10,
    )
    assert "2 aktive Störung" in out
    # ungeplant (liftFailure) sortiert vor geplant
    assert out.index("ungeplant") < out.index("geplant")
    assert "Lift ausgefallen" in out
    assert "Haltestelle Grand-Place nicht bedient" in out
    # angereicherte Felder
    assert "Ursache: liftFailure" in out
    assert "Ursache: constructionWork" in out
    assert "Auswirkung: diverted" in out
    assert "Orte: Zürich HB" in out
    assert "Orte: Crans-Montana, Grand-Place" in out
    assert "Info: https://example.ch/sx/planned-1" in out


def test_filter_matches_places_and_cause():
    out = _parse_siri_sx_multi(
        [("siri_sx_unplanned", _feed(UNPLANNED_SIT))],
        filter_text="lift",
        language="DE",
        max_results=10,
    )
    assert "Lift ausgefallen" in out
    out2 = _parse_siri_sx_multi(
        [("siri_sx_unplanned", _feed(UNPLANNED_SIT))],
        filter_text="Bern",
        language="DE",
        max_results=10,
    )
    assert "keine störungen" in out2.lower()


def test_empty_feed():
    out = _parse_siri_sx_multi([("siri_sx", _feed(""))], None, "DE", 10)
    assert "keine Störungsmeldungen" in out
