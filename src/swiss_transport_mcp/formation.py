"""
Train Formation Service – Der Röntgenblick in den Zug.

Metapher: Stell dir vor, du stehst am Bahnsteig und kannst durch
die Wände schauen: Wo ist die 1. Klasse? Wo der Speisewagen?
Wo kann ich mit dem Rollstuhl einsteigen? Genau das liefert diese API.

API-Details:
- REST-API seit Herbst 2024
- Base URL: https://api.opentransportdata.swiss/formation/v2
- Format: JSON (endlich kein XML!)
- Auth: Bearer Token im Header
- Endpoints:
  * /formations_stop_based – Formation pro Haltestelle (kompakt)
  * /formations_vehicle_based – Formation pro Fahrzeug (detailliert)
  * /formations_full – Beides kombiniert (gross!)
  * /health – Systemstatus
- Parameter: evu, operationDate, trainNumber
- Erlaubte EVU: BLSP, SBBP, MBC, OeBB, RhB, SOB, THURBO, TPF, TRN, VDBB, ZB

WICHTIG: operationDate kann nur HEUTE sein (wegen Echtzeit-CUS-Daten).
Für vehicle_based: bis 3 Tage in die Zukunft.
"""

from datetime import date

from .api_infrastructure import APIError, NotFoundError, TransportAPIClient

# EVU-Mapping: Kürzel → Vollname
EVU_MAP = {
    "BLSP": "BLS",
    "SBBP": "SBB",
    "MBC": "MBC (Morges–Bière–Cossonay)",
    "OeBB": "Oensingen-Balsthal-Bahn",
    "RhB": "Rhätische Bahn",
    "SOB": "Schweizerische Südostbahn",
    "THURBO": "Thurbo",
    "TPF": "Transports publics fribourgeois",
    "TRN": "TransN (Transports Neuchâtelois)",
    "VDBB": "Appenzeller Bahnen",
    "ZB": "Zentralbahn",
}

# Fahrzeugtyp → Menschenlesbar (aus der API-Doku)
VEHICLE_TYPES = {
    "1": "🟦 1. Klasse",
    "2": "🟩 2. Klasse",
    "12": "🟦🟩 1./2. Klasse",
    "CC": "🛏️ Liegewagen",
    "FA": "👨‍👩‍👧 Familienwagen",
    "WL": "🛌 Schlafwagen",
    "WR": "🍽️ Restaurant/Speisewagen",
    "W1": "🍽️🟦 Speise+1. Klasse",
    "W2": "🍽️🟩 Speise+2. Klasse",
    "LK": "🚂 Lokomotive",
    "D": "📦 Gepäckwagen",
    "F": "⬜ Fiktiver Wagen",
    "K": "⬜ Klassenlos",
    "X": "❌ Abgestellt",
}

# Angebote → Menschenlesbar
AMENITIES = {
    "BHP": "♿ Rollstuhlplatz",
    "BZ": "💼 Businesszone",
    "FZ": "👨‍👩‍👧 Familienzone",
    "KW": "🍼 Kinderwagenplatz",
    "NF": "🦽 Niederflureinstieg",
    "VH": "🚲 Velostellplatz",
    "VR": "🚲📋 Veloplatz (reservierungspflichtig)",
}


async def get_train_formation(
    client: TransportAPIClient,
    train_number: str,
    evu: str = "SBBP",
    operation_date: str | None = None,
    detail_level: str = "stop_based",
) -> str:
    """
    Holt die Zugzusammensetzung für einen bestimmten Zug.

    Args:
        client: Der konfigurierte API-Client
        train_number: Zugnummer (z.B. "2806", "1009")
        evu: Eisenbahnverkehrsunternehmen (z.B. "SBBP", "BLSP", "RhB")
        operation_date: Betriebstag YYYY-MM-DD (Standard: heute)
        detail_level: "stop_based" (kompakt) oder "vehicle_based" (detailliert)

    Returns:
        Formatierter Text mit Zugzusammensetzung, Wagenreihung und Ausstattung.
    """
    if operation_date is None:
        operation_date = date.today().isoformat()

    # EVU validieren
    evu_upper = evu.upper()
    if evu_upper not in EVU_MAP:
        available = ", ".join(f"{k} ({v})" for k, v in EVU_MAP.items())
        return f"⚠️ Unbekanntes EVU '{evu}'. Verfügbare Eisenbahnunternehmen:\n{available}"

    # Zugnummer bereinigen
    import re

    clean_number = re.sub(r"[^\d]", "", train_number)
    if not clean_number:
        return (
            f"⚠️ Ungültige Zugnummer: '{train_number}'. Bitte nur die Nummer angeben (z.B. '2806')."
        )

    # Endpoint wählen
    endpoint_map = {
        "stop_based": "/formations_stop_based",
        "vehicle_based": "/formations_vehicle_based",
        "full": "/formations_full",
    }
    endpoint = endpoint_map.get(detail_level, "/formations_stop_based")

    params = {
        "evu": evu_upper,
        "operationDate": operation_date,
        "trainNumber": clean_number,
    }

    try:
        data = await client.get("formation", path=endpoint, params=params)
    except NotFoundError:
        return (
            f"🔍 Keine Formationsdaten gefunden für Zug {train_number} "
            f"({EVU_MAP.get(evu_upper, evu_upper)}) am {operation_date}.\n"
            f"Mögliche Gründe:\n"
            f"- Der Zug fährt nicht an diesem Tag\n"
            f"- Die Zugnummer gehört zu einem anderen EVU\n"
            f"- Formationsdaten sind nur für heute verfügbar"
        )
    except APIError as e:
        return f"⚠️ Formationsdaten konnten nicht abgerufen werden: {e}"

    if isinstance(data, str):
        # Manchmal kommt Text statt JSON → Fehler
        return f"⚠️ Unerwartete Antwort vom Formation Service: {data[:200]}"

    return _format_formation(data, train_number, evu_upper, operation_date, detail_level)


async def get_formation_health(client: TransportAPIClient) -> str:
    """Prüft den Systemstatus des Formation Service."""
    try:
        data = await client.get("formation", path="/health", use_cache=False)
        if isinstance(data, dict):
            status = data.get("status", "unknown")
            return f"Formation Service Status: {status}"
        return f"Formation Service Status: {data}"
    except APIError as e:
        return f"⚠️ Formation Service nicht erreichbar: {e}"


def _format_formation(
    data: dict,
    display_name: str,
    evu: str,
    op_date: str,
    detail_level: str,
) -> str:
    """Formatiert die Formation als lesbaren Text.

    Unterstützt das aktuelle formation/v2-Schema (verifiziert live 2026-12-03/04):
    stop_based -> `formationsAtScheduledStops[]` mit `formationShort` und
    `scheduledStop`; vehicle_based -> `formations[].formationVehicles[]` mit
    `vehicleProperties` (inkl. accessibilityProperties/pictoProperties) und
    `vehicleIdentifier`. Ältere Schlüssel werden als Fallback mitgelesen.
    """
    # Fehlerantwort der API kommt mit HTTP 200: {"error": "..."}
    if isinstance(data, dict) and data.get("error"):
        return (
            f"🔍 Keine Formationsdaten für Zug {display_name} "
            f"({EVU_MAP.get(evu, evu)}) am {op_date}: {data['error']}"
        )

    lines = [
        f"🚆 Zugformation {display_name} ({EVU_MAP.get(evu, evu)}) am {_format_date(op_date)}:"
    ]

    meta = data.get("trainMetaInformation", {})
    journey_meta = data.get("journeyMetaInformation", {})
    extras = []
    if meta.get("toCode"):
        extras.append(f"Richtung Code {meta['toCode']}")
    if meta.get("runs"):
        extras.append(f"Kurs {meta['runs']}")
    if journey_meta.get("SJYID"):
        extras.append(f"SJYID {journey_meta['SJYID']}")
    if data.get("vehicleJourneyType"):
        extras.append(str(data["vehicleJourneyType"]))
    if extras:
        lines.append("  " + " | ".join(extras))
    if data.get("lastUpdate"):
        lines.append(f"  Stand: {data['lastUpdate']}")
    lines.append("")

    # Stop-based: Formation pro Haltestelle (aktuelles Schema)
    stops = data.get("formationsAtScheduledStops") or data.get("scheduledStops", [])
    if stops:
        lines.append("📍 Haltestellen und Formation:")
        for stop in stops:
            lines.append(_format_stop(stop))
        lines.append("")

    # Formationskurzstring (einmal, aus dem ersten Stop)
    for stop in stops:
        short = _formation_short_string(stop)
        if short:
            lines.append(f"📐 Formationskurzstring: {short}")
            lines.append(_explain_formation_string(short))
            break

    # Vehicle-based: Details pro Fahrzeug (aktuelles Schema)
    vehicles = _extract_vehicles(data)
    if vehicles and detail_level in ("vehicle_based", "full"):
        lines.append("🚃 Fahrzeugdetails:")
        for v in vehicles:
            lines.append(_format_vehicle(v))
        lines.append("")

    # Meta-Information zur Formation (Anzahl Wagen/Sitze/Länge)
    for form in data.get("formations", []):
        mi = form.get("metaInformation", {})
        if mi:
            parts = []
            if mi.get("numberVehicles"):
                parts.append(f"{mi['numberVehicles']} Fahrzeuge")
            if mi.get("numberSeats"):
                parts.append(f"{mi['numberSeats']} Sitzplätze")
            if mi.get("length"):
                parts.append(f"{mi['length']} m")
            if parts:
                lines.append("📏 " + ", ".join(parts))
                lines.append("")
        break

    # Zusammenfassung der Ausstattung (Amenities + Accessibility + Piktos)
    all_amenities = _collect_amenities(data)
    if all_amenities:
        lines.append("\n🎯 Ausstattung in diesem Zug:")
        for amenity in sorted(all_amenities):
            lines.append(f"  {amenity}")

    return "\n".join(lines)


def _formation_short_string(stop: dict) -> str:
    """Formationskurzstring — neu: verschachtelt unter formationShort."""
    fs = stop.get("formationShort", {})
    if isinstance(fs, dict) and fs.get("formationShortString"):
        return fs["formationShortString"]
    return stop.get("formationShortString", "") or ""


def _extract_vehicles(data: dict) -> list:
    """Fahrzeuge aus dem aktuellen Schema: formations[].formationVehicles[]."""
    vehicles = []
    for form in data.get("formations", []):
        vehicles.extend(form.get("formationVehicles", []))
    if not vehicles:
        vehicles = data.get("formationVehicles", data.get("vehicles", []))
    return vehicles


def _format_stop(stop: dict) -> str:
    """Formatiert eine Haltestelle (aktuelles Schema: scheduledStop verschachtelt)."""
    ss = stop.get("scheduledStop", stop)
    stop_point = ss.get("stopPoint", {})
    name = stop_point.get("name", "?")
    uic = stop_point.get("uic", "")

    stop_time = ss.get("stopTime", {})
    arr = stop_time.get("arrivalTime") or stop_time.get("arrival", "")
    dep = stop_time.get("departureTime") or stop_time.get("departure", "")

    track = ss.get("track", "")
    if isinstance(track, dict):
        track = track.get("text", "")

    time_str = ""
    if arr and dep:
        time_str = f"an {_format_time(arr)} / ab {_format_time(dep)}"
    elif dep:
        time_str = f"ab {_format_time(dep)}"
    elif arr:
        time_str = f"an {_format_time(arr)}"

    track_str = f" | Gleis {track}" if track else ""
    uic_str = f" (UIC {uic})" if uic else ""
    stop_type = ss.get("stopType", "")
    type_str = f" | Typ {stop_type}" if stop_type else ""
    short_str = _formation_short_string(stop)
    formation_hint = f" | {short_str}" if short_str else ""

    return f"  📍 {name}{uic_str}: {time_str}{track_str}{type_str}{formation_hint}"


# Menschenlesbare Labels für accessibilityProperties / pictoProperties (neu im v2-Schema)
ACCESSIBILITY_LABELS = {
    "wheelchairToilet": "♿ Rollstuhl-WC",
    "disabledCompartment": "♿ Rollstuhlabteil",
    "wheelchairAccessibleRestaurant": "♿ Rollstuhl-Restaurant",
    "foldingRamp": "♿ Klapprampe",
    "gapBridging": "♿ Spaltüberbrückung",
    "lowFloorTrolley": "🦽 Niederflur-Einstieg",
    "bikePlatform": "🚲 Velo-Plattform",
    "climated": "❄️ Klimatisiert",
    "emergencyCallSystem": "🚨 Notrufsystem",
}
PICTO_LABELS = {
    "wheelchairPicto": "♿ Rollstuhl",
    "bikePicto": "🚲 Velo",
    "businessZonePicto": "💼 Businesszone",
    "familyZonePicto": "👨‍👩‍👧 Familienzone",
    "strollerPicto": "🍼 Kinderwagen",
}


def _format_vehicle(vehicle: dict) -> str:
    """Formatiert ein einzelnes Fahrzeug (aktuelles Schema: vehicleProperties)."""
    props = vehicle.get("vehicleProperties", vehicle)
    ident = vehicle.get("vehicleIdentifier", {})

    order_number = vehicle.get("position", props.get("orderNumber", "?"))
    type_label = ident.get("typeCodeName") or props.get("vehicleTypeKI", props.get("type", ""))
    evn = ident.get("evn", "")
    type_str = VEHICLE_TYPES.get(str(type_label), f"🚃 {type_label}" if type_label else "🚃 Wagen")
    evn_str = f" (EVN {evn})" if evn else ""

    details = []
    if props.get("number1class"):
        details.append(f"1. Kl {props['number1class']}")
    if props.get("number2class"):
        details.append(f"2. Kl {props['number2class']}")
    if props.get("numberBikeHooks"):
        details.append(f"🚲 {props['numberBikeHooks']} Velohaken")
    if props.get("numberRestaurantSpace"):
        details.append(f"🍽️ {props['numberRestaurantSpace']} Restaurantplätze")
    if props.get("numberBeds"):
        details.append(f"🛏️ {props['numberBeds']} Betten")
    if props.get("closed"):
        details.append("🚫 geschlossen")
    acc = props.get("accessibilityProperties", {})
    if (
        acc.get("numberWheelchairSpaces")
        or acc.get("numberWheelchairSpaces1class")
        or acc.get("numberWheelchairSpaces2class")
    ):
        details.append("♿ Rollstuhlplätze")
    for key, label in ACCESSIBILITY_LABELS.items():
        if props.get(key) or acc.get(key):
            details.append(label)
    picto = props.get("pictoProperties", {})
    for key, label in PICTO_LABELS.items():
        if picto.get(key):
            details.append(label)

    # Sektoren pro Fahrzeug
    fvass = vehicle.get("formationVehicleAtScheduledStops", [])
    if fvass:
        sectors = sorted(
            {str(s.get("sectors")) for s in fvass if s.get("sectors") and s["sectors"] != "N/A"}
        )
        if sectors:
            details.append(f"Sektoren {', '.join(sectors)}")

    details_str = (" | " + ", ".join(details)) if details else ""
    return f"  Wagen {order_number}: {type_str}{evn_str}{details_str}"


def _collect_amenities(data: dict) -> set:
    """Sammelt alle Ausstattungsmerkmale des Zuges (Amenities + Accessibility + Piktos)."""
    amenities = set()
    for v in _extract_vehicles(data):
        props = v.get("vehicleProperties", v)
        for a in props.get("amenities", []):
            amenities.add(AMENITIES.get(a, a))
        acc = props.get("accessibilityProperties", {})
        if acc.get("wheelchairToilet"):
            amenities.add("♿ Rollstuhl-WC")
        if acc.get("disabledCompartment"):
            amenities.add("♿ Rollstuhlabteil")
        if acc.get("wheelchairAccessibleRestaurant"):
            amenities.add("♿ Rollstuhl-Restaurant")
        if (
            (acc.get("numberWheelchairSpaces") or 0) > 0
            or acc.get("numberWheelchairSpaces1class")
            or acc.get("numberWheelchairSpaces2class")
        ):
            amenities.add("♿ Rollstuhlplätze")
        sp = acc.get("wheelchairSymbolProperties", {})
        if sp.get("foldingRamp"):
            amenities.add("♿ Klapprampe")
        if sp.get("gapBridging"):
            amenities.add("♿ Spaltüberbrückung")
        picto = props.get("pictoProperties", {})
        for key, label in PICTO_LABELS.items():
            if picto.get(key):
                amenities.add(label)
        if props.get("numberBikeHooks"):
            amenities.add("🚲 Velohaken")
        if props.get("numberRestaurantSpace"):
            amenities.add("🍽️ Restaurant")
        if props.get("climated"):
            amenities.add("❄️ Klimatisiert")
        if props.get("lowFloorTrolley"):
            amenities.add("🦽 Niederflur")
    return amenities


def _explain_formation_string(short: str) -> str:
    """
    Erklärt den Formationskurzstring in menschenlesbarer Form.

    Beispiel: "A[2,2,WR,1,1,LK]D" bedeutet:
    Sektor A: [2.Kl, 2.Kl, Restaurant, 1.Kl, 1.Kl, Lok] Sektor D
    """
    if not short:
        return ""

    explanation_parts = []
    import re

    # Sektoren finden (einzelne Grossbuchstaben)
    sectors = re.findall(r"[A-Z](?=[[\]]|$)", short)
    if sectors:
        explanation_parts.append(
            f"  Sektoren: {' bis '.join([sectors[0], sectors[-1]]) if len(sectors) > 1 else sectors[0]}"
        )

    # Fahrzeugtypen zählen
    types_found = re.findall(r"(?:1|2|12|CC|FA|WL|WR|W1|W2|LK|D|F|K|X)", short)
    type_counts = {}
    for t in types_found:
        label = VEHICLE_TYPES.get(t, t)
        type_counts[label] = type_counts.get(label, 0) + 1

    if type_counts:
        explanation_parts.append(
            "  Zusammensetzung: "
            + ", ".join(f"{count}× {label}" for label, count in type_counts.items())
        )

    # Status-Zeichen
    if ">" in short:
        explanation_parts.append("  ℹ️ Gruppeneinsteiger erwartet")
    if "-" in short:
        explanation_parts.append("  🚫 Teilweise geschlossene Wagen")

    return "\n".join(explanation_parts) if explanation_parts else ""


def _format_time(time_str: str) -> str:
    """Formatiert ISO-Zeit ins Schweizer Format (HH:MM)."""
    if not time_str:
        return "?"
    try:
        from datetime import datetime

        dt = datetime.fromisoformat(time_str.replace("Z", "+00:00"))
        return dt.strftime("%H:%M")
    except (ValueError, TypeError):
        # Fallback: Nur HH:MM extrahieren
        if "T" in time_str and len(time_str) >= 16:
            return time_str[11:16]
        return time_str


def _format_date(date_str: str) -> str:
    """Formatiert ISO-Datum ins Schweizer Format."""
    try:
        d = date.fromisoformat(date_str)
        weekdays = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]
        return f"{weekdays[d.weekday()]}, {d.strftime('%d.%m.%Y')}"
    except (ValueError, TypeError):
        return date_str
