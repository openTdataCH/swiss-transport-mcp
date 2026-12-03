"""OJP (Open Journey Planner) XML client for opentransportdata.swiss.

Handles XML template loading, request building, and response parsing
for the OJP 2.0 API.

OJP 2.0 namespace: default ns is http://www.vdv.de/ojp,
SIRI elements use the siri: prefix.
"""

import re
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

# OJP 2.0 XML namespaces
OJP = "http://www.vdv.de/ojp"
SIRI = "http://www.siri.org.uk/siri"

# Template directory
TEMPLATE_DIR = Path(__file__).parent / "xml_templates"


def _now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _load_template(name: str) -> str:
    return (TEMPLATE_DIR / name).read_text(encoding="utf-8")


def _escape_xml(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&apos;")
    )


# ---------------------------------------------------------------------------
# Namespace-aware XPath helpers
# ---------------------------------------------------------------------------


def _qn(tag: str) -> str:
    """Qualify a tag name with namespace.
    'siri:Longitude' → '{http://...siri}Longitude'
    'StopPlaceRef'   → '{http://...ojp}StopPlaceRef'
    """
    if tag.startswith("siri:"):
        return f"{{{SIRI}}}{tag[5:]}"
    return f"{{{OJP}}}{tag}"


def _xpath(path: str) -> str:
    """Convert a simple path to namespace-qualified XPath.
    './/StopPlaceRef'       → './/{...ojp}StopPlaceRef'
    './/siri:Longitude'     → './/{...siri}Longitude'
    './/Service/Mode/PtMode' → './/{...}Service/{...}Mode/{...}PtMode'
    """

    def replace_tag(m):
        tag = m.group(0)
        if tag in (".", "..", ""):
            return tag
        return _qn(tag)

    # Replace each tag-like segment (word chars and colons between slashes)
    return re.sub(r"[a-zA-Z_:][\w:]*", replace_tag, path)


def _find(el: ET.Element, path: str) -> ET.Element | None:
    """Find element using shorthand path with auto namespace qualification."""
    return el.find(_xpath(path))


def _findall_iter(el: ET.Element, tag: str) -> list[ET.Element]:
    """Find all elements with tag (OJP namespace) via iter."""
    return list(el.iter(_qn(tag)))


def _text(el: ET.Element, path: str) -> str | None:
    """Get text content of a nested element."""
    found = _find(el, path)
    return found.text if found is not None and found.text else None


# ---------------------------------------------------------------------------
# Request builders
# ---------------------------------------------------------------------------


def build_location_request(query: str, limit: int = 10) -> str:
    template = _load_template("location_request.xml")
    return template.format(timestamp=_now_iso(), query=_escape_xml(query), limit=limit)


def build_location_coord_request(latitude: float, longitude: float, limit: int = 10) -> str:
    template = _load_template("location_coord_request.xml")
    return template.format(
        timestamp=_now_iso(), latitude=latitude, longitude=longitude, limit=limit
    )


def build_stop_event_request(
    stop_ref: str,
    stop_name: str = "",
    dep_arr_time: str | None = None,
    limit: int = 10,
    event_type: str = "departure",
) -> str:
    template = _load_template("stop_event_request.xml")
    return template.format(
        timestamp=_now_iso(),
        place_ref=_build_place_ref(stop_ref),
        stop_name=_escape_xml(stop_name or stop_ref),
        dep_arr_time=dep_arr_time or _now_iso(),
        limit=limit,
        event_type=event_type,
    )


def build_trip_request(
    origin_ref: str,
    destination_ref: str,
    origin_name: str = "",
    destination_name: str = "",
    dep_time: str | None = None,
    limit: int = 5,
) -> str:
    template = _load_template("trip_request.xml")
    return template.format(
        timestamp=_now_iso(),
        origin_ref=_build_place_ref(origin_ref),
        origin_name=_escape_xml(origin_name or origin_ref),
        destination_ref=_build_place_ref(destination_ref),
        destination_name=_escape_xml(destination_name or destination_ref),
        dep_time=dep_time or _now_iso(),
        limit=limit,
    )


_SLOID_PREFIX = "ch:1:sloid:"


def sloid_tail(ref: str) -> list[str] | None:
    """The digit groups after ``ch:1:sloid:``, or ``None`` when ``ref`` is no SLOID.

    Measured on 2026-08-10 against the live source: ``transport_search_stop``
    now answers with ``ch:1:sloid:3000`` where it used to answer ``8503000``.
    62 results across four queries, every one of them a SLOID in a
    ``StopPlaceRef`` -- so this is not a structural change but a change of
    format inside an unchanged element, which is the kind a schema diff cannot
    see.

    The DiDok number is gone from the response entirely. What is left beside the
    SLOID is a ``PrivateCode`` of system ``EFA`` (``108276`` for Zuerich HB) and
    a ``TopographicPlaceRef`` naming the municipality -- neither is a stop id.
    Keeping the old ids was therefore not an option that existed.

    The prefix is matched case-insensitively because it arrives from a model as
    a bare string; the ref itself is passed on verbatim.
    """
    if not ref.lower().startswith(_SLOID_PREFIX):
        return None
    tail = ref[len(_SLOID_PREFIX) :]
    parts = tail.split(":")
    if not tail or not all(p.isdigit() for p in parts):
        return None
    return parts


def is_stop_ref(ref: str) -> bool:
    """True when ``ref`` is a stop id this client can reference, not a name.

    One predicate for both sides on purpose. The server decides with it whether
    to resolve a name, and ``_build_place_ref`` decides with it which element to
    emit; two copies of the rule would drift, and the drift would show up as a
    lookup for a place named "8503000:0:31".

    Three forms, and the third is why this comment exists. ``8503000`` and
    ``8503000:0:31`` are the DiDok spellings; the source no longer emits them
    but still accepts them, so they stay. ``ch:1:sloid:3000`` is what it emits
    today, and it fell through here: the old rule asked every colon-separated
    part to be digits, and ``ch`` and ``sloid`` are not. That one ``False``
    reached the user as ``transport_trip_plan`` refusing the very id
    ``transport_search_stop`` had just handed it.
    """
    if ref.isdigit():
        return True
    if sloid_tail(ref) is not None:
        return True
    parts = ref.split(":")
    return len(parts) > 1 and all(p.isdigit() for p in parts if p)


def _build_place_ref(ref: str) -> str:
    """Build the reference element that goes inside a ``PlaceRef``.

    OJP 2.0 allows exactly one of ``siri:StopPointRef``, ``StopPlaceRef``,
    ``GeoPosition``, ``TopographicPlaceRef``, ``PointOfInterestRef`` or
    ``AddressRef`` here (``PlaceRefGroup``). A free-text name is **not** among
    them -- there is no "find the place that goes by this name" form inside a
    ``PlaceRef``.

    This used to emit ``<LocationName><Text>…</Text></LocationName>`` for
    anything non-numeric: the OJP 1.0 spelling, and no element at all in 2.0.
    The request still went out and the tool still answered -- with "no trips
    found". A failure that looks like an answer. Refusing is louder and
    cheaper; the caller resolves the name to a stop id first.

    **Two kinds of id, two elements.** ``transport_search_stop`` hands back
    whatever the source called the place, and that is a ``StopPlaceRef``
    (``8503000``, a station) *or* a ``siri:StopPointRef``
    (``8503000:0:31``, a single quay). Accepting only the first would make the
    search tool recommend ids the other tools reject -- the same "looks like an
    answer" shape, one step further along.

    The kind is read off the shape because it has to be: a stop id crosses the
    tool boundary as a bare string, so by the time it comes back there is no
    element left to remember. The colon form is the DIDOK quay notation the
    source itself emits.

    **The shape rule had to be rewritten, because a colon stopped meaning
    "quay".** It used to be: digits are a station, anything with a colon is a
    quay. Since 2026-08-10 the source answers with SLOIDs, and
    ``ch:1:sloid:3000`` is a *station* full of colons -- under the old rule it
    would have gone out as a ``siri:StopPointRef``, which is the silent half of
    this failure rather than the loud one.

    Measured: 62 search results across four queries, every single id a SLOID
    inside a ``StopPlaceRef``, and not one ``siri:StopPointRef`` among them. A
    plain SLOID is therefore a StopPlace.

    **One branch here is reasoned, not measured, and is marked as such.** A
    SLOID carrying further groups (``ch:1:sloid:3000:0:31``) has not been seen
    from this source. It is routed as a StopPoint because that is exactly the
    station-plus-suffix relation the DiDok spelling used, and because the
    alternative -- refusing it -- would break the day the source starts emitting
    quays again. If a quay id ever comes back and departures go empty for it,
    this branch is the first place to look.
    """
    if ref.isdigit():
        return f"<StopPlaceRef>{ref}</StopPlaceRef>"
    sloid = sloid_tail(ref)
    if sloid is not None:
        if len(sloid) == 1:
            return f"<StopPlaceRef>{ref}</StopPlaceRef>"
        return f"<siri:StopPointRef>{ref}</siri:StopPointRef>"
    if is_stop_ref(ref):
        return f"<siri:StopPointRef>{ref}</siri:StopPointRef>"
    raise ValueError(
        f"{ref!r} is not a stop id. OJP 2.0 has no name-only place reference; "
        "resolve the name with transport_search_stop and pass the stop_id."
    )


# ---------------------------------------------------------------------------
# Response parsers
# ---------------------------------------------------------------------------


def parse_location_response(xml_text: str) -> list[dict[str, Any]]:
    root = ET.fromstring(xml_text)
    locations = []

    for place_result in _findall_iter(root, "PlaceResult"):
        loc: dict[str, Any] = {}

        # A place carries its id under one of five type-specific elements.
        # Reading only StopPlaceRef loses the quay/platform results, which are
        # StopPoints and carry siri:StopPointRef.
        stop_ref = _text(place_result, ".//StopPlaceRef") or _text(
            place_result, ".//siri:StopPointRef"
        )
        if stop_ref:
            loc["stop_id"] = stop_ref

        # `PlaceStructure` carries a mandatory `Name` for *every* place type;
        # only StopPlace additionally has a `StopPlaceName`. Reading the
        # type-specific one alone dropped stop points, addresses, topographic
        # places and POIs on the floor -- see the `if loc.get("name")` guard
        # below, which then reported them as "not found".
        name = _text(place_result, ".//Name/Text") or _text(place_result, ".//StopPlaceName/Text")
        if name:
            loc["name"] = name

        lon = _text(place_result, ".//siri:Longitude")
        lat = _text(place_result, ".//siri:Latitude")
        if lon and lat:
            loc["longitude"] = float(lon)
            loc["latitude"] = float(lat)

        prob = _text(place_result, ".//Probability")
        if prob:
            loc["match_quality"] = float(prob)

        modes = []
        for mode_el in _findall_iter(place_result, "PtMode"):
            if mode_el.text and mode_el.text not in modes:
                modes.append(mode_el.text)
        if modes:
            loc["transport_modes"] = modes

        if loc.get("name"):
            locations.append(loc)

    return locations


def parse_stop_event_response(xml_text: str) -> list[dict[str, Any]]:
    root = ET.fromstring(xml_text)
    events = []

    for result in _findall_iter(root, "StopEventResult"):
        ev: dict[str, Any] = {}

        ev_line = _text(result, ".//Service/PublishedServiceName/Text")
        if ev_line:
            ev["line"] = ev_line

        public_code = _text(result, ".//Service/PublicCode")
        if public_code and public_code != ev_line:
            ev["service_code"] = public_code

        mode = _text(result, ".//Service/Mode/PtMode")
        if mode:
            ev["mode"] = mode

        dest = _text(result, ".//Service/DestinationText/Text")
        if dest:
            ev["destination"] = dest

        origin = _text(result, ".//Service/OriginText/Text")
        if origin:
            ev["origin"] = origin

        train_num = _text(result, ".//Service/TrainNumber")
        if train_num:
            ev["train_number"] = train_num

        # Service refs — chain into formation / occupancy / disruptions.
        service = _find(result, ".//Service")
        if service is not None:
            for src_path, key in (
                (".//JourneyRef", "journey_ref"),
                (".//siri:LineRef", "line_ref"),
                (".//OperatorRef", "operator_ref"),
                (".//OperatingDayRef", "operating_day"),
                (".//ProductCategory/Name/Text", "product_category"),
            ):
                val = _text(service, src_path)
                if val:
                    ev[key] = val
            amenities = _parse_attributes(service)
            if amenities:
                ev["amenities"] = amenities

        # Departure/arrival from ThisCall
        call_at = _find(result, ".//ThisCall/CallAtStop")
        if call_at is not None:
            for svc_type in ("ServiceDeparture", "ServiceArrival"):
                tt = _text(call_at, f".//{svc_type}/TimetabledTime")
                if tt:
                    ev["scheduled_time"] = tt
                    est = _text(call_at, f".//{svc_type}/EstimatedTime")
                    if est:
                        ev["realtime_time"] = est
                    break

            platform = _text(call_at, ".//PlannedQuay/Text")
            est_plat = _text(call_at, ".//EstimatedQuay/Text")
            if est_plat:
                ev["platform"] = est_plat
                if platform and platform != est_plat:
                    ev["planned_platform"] = platform
                    ev["platform_changed"] = True
            elif platform:
                ev["platform"] = platform

            # Live occupancy per fare class (present by default in OJP 2.0),
            # quay accessibility (NameSuffix) and call attributes — all
            # previously dropped.
            call_data = _parse_call(call_at)
            occ = call_data.get("occupancy")
            if occ:
                ev["occupancy"] = occ
            acc = call_data.get("accessibility")
            if acc:
                ev["accessibility"] = acc
            attrs = call_data.get("attributes")
            if attrs:
                ev["attributes"] = attrs
            ref = call_data.get("stop_point_ref")
            if ref:
                ev["stop_point_ref"] = ref

        # Onward calls (next stops of the journey) — the template now sends
        # IncludeOnwardCalls=true; cap the list to keep payloads small.
        onward = []
        for onward_call in _findall_iter(result, "OnwardCall"):
            oc = _parse_call(_find(onward_call, ".//CallAtStop") or onward_call)
            if oc.get("name"):
                onward.append(oc)
            if len(onward) >= 10:
                break
        if onward:
            ev["onward_calls"] = onward

        # Delay
        if ev.get("scheduled_time") and ev.get("realtime_time"):
            try:
                sched = datetime.fromisoformat(ev["scheduled_time"].replace("Z", "+00:00"))
                real = datetime.fromisoformat(ev["realtime_time"].replace("Z", "+00:00"))
                ev["delay_minutes"] = round((real - sched).total_seconds() / 60)
            except (ValueError, TypeError):
                pass

        if ev.get("line") or ev.get("destination"):
            events.append(ev)

    return events


# Human-readable labels for the SIRI/OJP `NameSuffix` accessibility codes the
# source puts on every call (LegBoard/LegAlight/LegIntermediate/CallAtStop).
ACCESS_LABELS = {
    "PLATFORM_ACCESS_WITHOUT_ASSISTANCE": "platform accessible without assistance",
    "PLATFORM_ACCESS_WITH_ASSISTANCE_WHEN_NOTIFIED": "platform accessible with assistance when notified",
    "PLATFORM_ACCESS_WITH_ASSISTANCE": "platform accessible with assistance",
    "PLATFORM_NOT_WHEELCHAIR_ACCESSIBLE": "platform not wheelchair accessible",
    "PLATFORM_ACCESS_NOT_POSSIBLE": "platform not accessible",
}


def _siri_findall(el: ET.Element, tag: str) -> list[ET.Element]:
    """Find all elements with tag in the SIRI namespace via iter."""
    return list(el.iter(f"{{{SIRI}}}{tag}"))


def _parse_occupancy(call_el: ET.Element) -> dict[str, str] | None:
    """Read `siri:ExpectedDepartureOccupancy` (live occupancy per fare class).

    Present by default on every OJP 2.0 call (board/intermediate/alight and
    StopEvent ThisCall/OnwardCall); levels: unknown, manySeatsAvailable,
    fewSeatsAvailable, standingRoomOnly, full.
    """
    occ: dict[str, str] = {}
    for eo in _siri_findall(call_el, "ExpectedDepartureOccupancy"):
        fare_class = (eo.findtext(f"{{{SIRI}}}FareClass") or "").strip().lower()
        level = eo.findtext(f"{{{SIRI}}}OccupancyLevel") or ""
        if not level:
            continue
        if fare_class.startswith("first"):
            occ["first_class"] = level
        elif fare_class.startswith("second"):
            occ["second_class"] = level
        else:
            occ[fare_class or "unknown"] = level
    return occ or None


def _parse_attributes(el: ET.Element) -> list[dict[str, Any]]:
    """Read `Attribute` elements (onboard facilities A__*, call info texts)."""
    out: list[dict[str, Any]] = []
    for attr in _findall_iter(el, "Attribute"):
        code = _text(attr, "Code")
        text = _text(attr, ".//UserText/Text")
        importance = _text(attr, "Importance")
        entry: dict[str, Any] = {"code": code, "text": text}
        if importance:
            entry["importance"] = importance
        if code or text:
            out.append(entry)
    return out


def _parse_accessibility(call_el: ET.Element) -> str | None:
    """Map the call's `NameSuffix` platform-access code to a readable label."""
    suffix = _text(call_el, ".//NameSuffix/Text")
    if not suffix:
        return None
    return ACCESS_LABELS.get(suffix, suffix)


def _parse_call(call_el: ET.Element) -> dict[str, Any]:
    """Shared extraction for LegBoard / LegAlight / LegIntermediate / CallAtStop."""
    call: dict[str, Any] = {}
    ref = _text(call_el, ".//siri:StopPointRef")
    if ref:
        call["stop_point_ref"] = ref
    name = _text(call_el, ".//StopPointName/Text") or _text(call_el, ".//Name/Text")
    if name:
        call["name"] = name
    suffix = _text(call_el, ".//NameSuffix/Text")
    if suffix:
        call["access_code"] = suffix
        label = _parse_accessibility(call_el)
        if label:
            call["accessibility"] = label
    plat = _text(call_el, ".//PlannedQuay/Text")
    est_plat = _text(call_el, ".//EstimatedQuay/Text")
    if plat:
        call["planned_quay"] = plat
    if est_plat:
        call["estimated_quay"] = est_plat
    for svc_type, prefix in (("ServiceDeparture", "departure"), ("ServiceArrival", "arrival")):
        tt = _text(call_el, f".//{svc_type}/TimetabledTime")
        if tt:
            call[f"{prefix}_timetabled"] = tt
        est = _text(call_el, f".//{svc_type}/EstimatedTime")
        if est:
            call[f"{prefix}_realtime"] = est
    occ = _parse_occupancy(call_el)
    if occ:
        call["occupancy"] = occ
    attrs = _parse_attributes(call_el)
    if attrs:
        call["attributes"] = attrs
    return call


def parse_trip_response(xml_text: str) -> list[dict[str, Any]]:
    root = ET.fromstring(xml_text)
    trips = []

    for trip_result in _findall_iter(root, "TripResult"):
        trip: dict[str, Any] = {"legs": []}

        # OJP 2.0: details may be inside <Trip> wrapper
        trip_el = _find(trip_result, ".//Trip")
        src = trip_el if trip_el is not None else trip_result

        trip_id = _text(src, ".//Id")
        if trip_id:
            trip["trip_id"] = trip_id

        duration = _text(src, ".//Duration")
        if duration:
            trip["duration"] = _parse_duration(duration)

        transfers = _text(src, ".//Transfers")
        if transfers:
            trip["transfers"] = int(transfers)

        start_time = _text(src, ".//StartTime")
        end_time = _text(src, ".//EndTime")
        if start_time:
            trip["start_time"] = start_time
        if end_time:
            trip["end_time"] = end_time

        distance = _text(src, ".//Distance")
        if distance:
            trip["distance_meters"] = int(distance)

        # SustainabilityGroup: EmissionCO2 (kg per person-km) — the OJP
        # equivalent of the journey-service-mcp `co2` field.
        cppk = _text(src, ".//EmissionCO2/KilogramPerPersonKm")
        if cppk:
            try:
                cppk_val = float(cppk)
                trip["co2_kg_per_person_km"] = cppk_val
                if distance:
                    trip["co2_kg_total"] = round(cppk_val * int(distance) / 1000, 3)
            except ValueError:
                pass
        confidence = _text(src, ".//EmissionCO2/ConfidenceLevel")
        if confidence:
            trip["co2_confidence_percent"] = confidence

        for leg_el in _findall_iter(src, "Leg"):
            leg_data = _parse_leg(leg_el)
            if leg_data:
                trip["legs"].append(leg_data)

        if trip.get("legs"):
            trips.append(trip)

    return trips


def _parse_leg(leg_el: ET.Element) -> dict[str, Any] | None:
    leg: dict[str, Any] = {}

    leg_id = _text(leg_el, ".//Id")
    if leg_id:
        leg["leg_id"] = leg_id

    duration = _text(leg_el, ".//Duration")
    if duration:
        leg["duration"] = _parse_duration(duration)

    # Timed Leg (public transport)
    timed = _find(leg_el, ".//TimedLeg")
    if timed is not None:
        leg["type"] = "timed"

        board = _find(timed, ".//LegBoard")
        if board is not None:
            board_data = _parse_call(board)
            n = board_data.pop("name", None)
            if n:
                leg["from"] = n
            dep = board_data.pop("departure_timetabled", None)
            if dep:
                leg["departure"] = dep
            est_dep = board_data.pop("departure_realtime", None)
            if est_dep:
                leg["departure_realtime"] = est_dep
            plat = board_data.pop("planned_quay", None)
            if plat:
                leg["platform_from"] = plat
            est_plat = board_data.pop("estimated_quay", None)
            if est_plat:
                leg["platform_from_realtime"] = est_plat
            if board_data:
                leg["board"] = board_data

        alight = _find(timed, ".//LegAlight")
        if alight is not None:
            alight_data = _parse_call(alight)
            n = alight_data.pop("name", None)
            if n:
                leg["to"] = n
            arr = alight_data.pop("arrival_timetabled", None)
            if arr:
                leg["arrival"] = arr
            est_arr = alight_data.pop("arrival_realtime", None)
            if est_arr:
                leg["arrival_realtime"] = est_arr
            plat = alight_data.pop("planned_quay", None)
            if plat:
                leg["platform_to"] = plat
            est_plat = alight_data.pop("estimated_quay", None)
            if est_plat:
                leg["platform_to_realtime"] = est_plat
            if alight_data:
                leg["alight"] = alight_data

        # Intermediate stops (only present when the request sets
        # IncludeIntermediateStops=true — the template now does).
        intermediates = []
        for inter in _findall_iter(timed, "LegIntermediate"):
            inter_data = _parse_call(inter)
            if inter_data.get("name"):
                intermediates.append(inter_data)
        if intermediates:
            leg["intermediate_stops"] = intermediates

        service = _find(timed, ".//Service")
        if service is not None:
            line = _text(service, ".//PublishedServiceName/Text")
            if line:
                leg["line"] = line
            mode = _text(service, ".//Mode/PtMode")
            if mode:
                leg["mode"] = mode
            dest = _text(service, ".//DestinationText/Text")
            if dest:
                leg["direction"] = dest
            # Service references — needed to chain into formation/occupancy.
            train_num = _text(service, ".//TrainNumber")
            if train_num:
                leg["train_number"] = train_num
            operator = _text(service, ".//OperatorRef")
            if operator:
                leg["operator_ref"] = operator
            line_ref = _text(service, ".//siri:LineRef") or _text(service, ".//LineRef")
            if line_ref:
                leg["line_ref"] = line_ref
            journey_ref = _text(service, ".//JourneyRef")
            if journey_ref:
                leg["journey_ref"] = journey_ref
            direction_ref = _text(service, ".//siri:DirectionRef") or _text(
                service, ".//DirectionRef"
            )
            if direction_ref:
                leg["direction_ref"] = direction_ref
            op_day = _text(service, ".//OperatingDayRef")
            if op_day:
                leg["operating_day"] = op_day
            cat = _text(service, ".//ProductCategory/Name/Text")
            if cat:
                leg["product_category"] = cat
            # Onboard facilities: Service/Attribute with A__* codes
            # (FreeSurf wifi, Businesszone, Familienwagen, Niederflur, ...).
            amenities = _parse_attributes(service)
            if amenities:
                leg["amenities"] = amenities

        return leg

    # Continuous Leg (walking)
    continuous = _find(leg_el, ".//ContinuousLeg")
    if continuous is not None:
        leg["type"] = "walk"
        for endpoint, key in [("LegStart", "from"), ("LegEnd", "to")]:
            ep = _find(continuous, f".//{endpoint}")
            if ep is not None:
                # LegStart/LegEnd are PlaceRefs, and a PlaceRef carries its
                # mandatory display name under `Name` -- never `StopPointName`,
                # and `LocationName` is the OJP 1.0 spelling that 2.0 dropped.
                # Both old lookups missed, so walking legs came back unnamed.
                n = _text(ep, ".//Name/Text")
                if n:
                    leg[key] = n
        return leg

    # Transfer Leg
    transfer = _find(leg_el, ".//TransferLeg")
    if transfer is not None:
        leg["type"] = "transfer"
        return leg

    return None


def _parse_duration(iso_duration: str) -> str:
    try:
        text = iso_duration.replace("PT", "").replace("P", "")
        hours = minutes = seconds = 0
        if "H" in text:
            parts = text.split("H")
            hours = int(parts[0])
            text = parts[1]
        if "M" in text:
            parts = text.split("M")
            minutes = int(parts[0])
            text = parts[1] if len(parts) > 1 else ""
        if "S" in text:
            seconds = int(text.replace("S", "").split(".")[0] or "0")
        if hours and minutes:
            return f"{hours}h {minutes}min"
        elif hours:
            return f"{hours}h"
        elif minutes:
            return f"{minutes}min"
        elif seconds:
            return f"{seconds}s"
        return iso_duration
    except (ValueError, IndexError):
        return iso_duration


def parse_error_response(xml_text: str) -> str | None:
    try:
        root = ET.fromstring(xml_text)
        for ns, tag in [
            (OJP, "ErrorCondition"),
            (SIRI, "ErrorCondition"),
            (OJP, "ServiceNotAvailableError"),
        ]:
            for error in root.iter(f"{{{ns}}}{tag}"):
                for desc_tag in ["Description", f"{{{SIRI}}}Description", f"{{{OJP}}}Description"]:
                    desc = error.find(desc_tag)
                    if desc is not None and desc.text:
                        return desc.text
    except ET.ParseError:
        return f"Failed to parse XML: {xml_text[:200]}"
    return None
