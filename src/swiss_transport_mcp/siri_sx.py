"""
SIRI-SX Störungsmeldungen – Das Frühwarnsystem deines MCP-Servers.

Metapher: Stell dir SIRI-SX vor wie die Durchsagen am Bahnhof.
Ohne sie weiss Claude zwar den Fahrplan, aber nicht, dass
der Zug gerade 20 Minuten Verspätung hat oder ausfällt.

API-Details:
- Endpoint: GET https://api.opentransportdata.swiss/la/siri-sx
- Format: XML (SIRI-SX / VDV 736 Standard)
- Auth: Bearer Token im Header
- Inhalt: Alle aktiven Störungen im Schweizer ÖV
- Sprachen: DE, FR, IT, EN
- Rate Limit: 2 Abfragen/Minute (Sliding Window)

Die XML-Antwort ist riesig (alle Störungen der Schweiz!).
Deshalb parsen wir gezielt und liefern nur relevante Infos ans LLM.
"""

import xml.etree.ElementTree as ET
from datetime import datetime

from .api_infrastructure import APIError, TransportAPIClient

# SIRI-SX Namespaces – die XML-Struktur nutzt mehrere Namensräume
NS = {
    "siri": "http://www.siri.org.uk/siri",
}


async def get_disruptions(
    client: TransportAPIClient,
    filter_text: str | None = None,
    language: str = "DE",
    max_results: int = 20,
) -> str:
    """
    Holt aktuelle Störungsmeldungen aus SIRI-SX.

    Fragt beide Feeds ab, sobald die Keys konfiguriert sind:
    - `/la/siri-sx` (SIRI_SX_API_KEY): geplante Störungen (Baustellen, Events)
    - `/la/siri-sx-unplanned` (SIRI_SX_UNPLANNED_API_KEY): ungeplante
      Störungen (Verspätungen, Ausfälle, Lift-/Rolltreppen-Störungen,
      fehlende rollstuhlgängige WCs — AlertCause z.B. `liftFailure`)

    Args:
        client: Der konfigurierte API-Client
        filter_text: Optionaler Suchbegriff (z.B. "Zürich", "S-Bahn", "IC 1")
        language: Sprache der Meldungen (DE, FR, IT, EN)
        max_results: Maximale Anzahl Ergebnisse (verhindert Kontext-Overflow)

    Returns:
        Formatierter Text mit allen relevanten Störungen.

    Warum Text statt JSON? Weil ein LLM natürlichen Text besser versteht
    als verschachtelte JSON-Strukturen. Das ist der Trick:
    Wir wandeln maschinenlesbare Daten in menschenlesbaren Kontext um.
    """
    # Beide Feeds einsammeln (geplant + ungeplant), falls konfiguriert.
    xml_texts: list[tuple[str, str]] = []  # (api_name, xml)
    errors: list[str] = []
    for api_name in ("siri_sx", "siri_sx_unplanned"):
        try:
            xml_texts.append((api_name, await client.get(api_name)))
        except (APIError, ValueError) as e:
            errors.append(f"{api_name}: {e}")

    if not xml_texts:
        return f"⚠️ Störungsmeldungen konnten nicht abgerufen werden: {'; '.join(errors)}"

    return _parse_siri_sx_multi(xml_texts, filter_text, language, max_results)


def _parse_siri_sx_multi(
    xml_texts: list[tuple[str, str]],
    filter_text: str | None,
    language: str,
    max_results: int,
) -> str:
    """Parst mehrere SIRI-SX Feeds (geplant + ungeplant) gemeinsam.

    Die XML-Struktur ist:
    Siri > ServiceDelivery > SituationExchangeDelivery > Situations
    > PtSituationElement (eine pro Störung)
    """
    disruptions = []
    parse_failed = False
    lang_tag = language.lower()  # "de", "fr", "it", "en"

    for api_name, xml_text in xml_texts:
        planned = api_name != "siri_sx_unplanned"
        try:
            root = ET.fromstring(xml_text)
        except ET.ParseError:
            parse_failed = True
            continue

        # Situationen finden – mit und ohne Namespace
        situations = root.findall(".//siri:PtSituationElement", NS)
        if not situations:
            situations = root.findall(".//{http://www.siri.org.uk/siri}PtSituationElement")
        if not situations:
            situations = root.findall(".//PtSituationElement")

        for sit in situations:
            disruption = _extract_disruption(sit, lang_tag)
            if disruption is None:
                continue
            # Feed-Kennzeichen aus dem Element selbst (zuverlässiger als der
            # API-Name): ungeplante Störungen haben <Planned>false</Planned>.
            planned_el = sit.find("{http://www.siri.org.uk/siri}Planned")
            if planned_el is not None and planned_el.text:
                disruption["planned"] = planned_el.text.strip().lower() == "true"
            else:
                disruption["planned"] = planned

            # Textfilter anwenden
            if filter_text:
                search = filter_text.lower()
                searchable = (
                    f"{disruption['title']} {disruption['description']} "
                    f"{disruption['affected']} {disruption.get('places', '')} "
                    f"{disruption.get('cause', '')} {disruption.get('conditions', '')}"
                ).lower()
                if search not in searchable:
                    continue

            disruptions.append(disruption)

    if parse_failed and not disruptions:
        return "⚠️ SIRI-SX Antwort konnte nicht geparst werden (ungültiges XML)."

    if not disruptions:
        if filter_text:
            return f"✅ Keine Störungen gefunden, die '{filter_text}' betreffen."
        return "✅ Aktuell keine Störungsmeldungen im Schweizer ÖV."

    # Ungeplant zuerst, dann nach Schweregrad: severe > normal > slight
    severity_order = {"severe": 0, "normal": 1, "slight": 2, "noImpact": 3, "unknown": 4}
    disruptions.sort(key=lambda d: (d.get("planned", True), severity_order.get(d["severity"], 4)))

    # Auf max_results begrenzen
    disruptions = disruptions[:max_results]

    # Formatieren
    lines = [f"🚨 {len(disruptions)} aktive Störung(en) im Schweizer ÖV:\n"]
    for i, d in enumerate(disruptions, 1):
        severity_icon = {"severe": "🔴", "normal": "🟡", "slight": "🟢", "noImpact": "⚪"}.get(
            d["severity"], "⚪"
        )
        lines.append(f"--- Störung {i} ---")
        kind = "geplant" if d.get("planned", True) else "ungeplant"
        lines.append(f"{severity_icon} Schweregrad: {d['severity']} ({kind})")
        if d.get("cause"):
            lines.append(f"🏷️ Ursache: {d['cause']}")
        lines.append(f"📋 {d['title']}")
        if d["description"]:
            # Beschreibung kürzen, wenn zu lang (LLM-Kontext schonen)
            desc = d["description"][:500]
            if len(d["description"]) > 500:
                desc += "... (gekürzt)"
            lines.append(f"📝 {desc}")
        if d.get("conditions"):
            lines.append(f"⚙️ Auswirkung: {d['conditions']}")
        if d["affected"]:
            lines.append(f"🚆 Betrifft: {d['affected']}")
        if d.get("places"):
            lines.append(f"📍 Orte: {d['places']}")
        if d["valid_from"] or d["valid_to"]:
            period = f"⏰ Gültig: {d['valid_from'] or '?'} bis {d['valid_to'] or 'unbekannt'}"
            lines.append(period)
        if d.get("info_links"):
            lines.append(f"🔗 Info: {', '.join(d['info_links'][:3])}")
        lines.append("")

    return "\n".join(lines)


def _parse_siri_sx(
    xml_text: str,
    filter_text: str | None,
    language: str,
    max_results: int,
) -> str:
    """Parst einen einzelnen SIRI-SX Feed (Backwards-compatible Wrapper)."""
    return _parse_siri_sx_multi([("siri_sx", xml_text)], filter_text, language, max_results)


def _extract_disruption(element: ET.Element, lang: str) -> dict | None:
    """Extrahiert eine einzelne Störung aus einem PtSituationElement."""

    def find_text(parent, tag, ns=NS):
        """Findet Text in einem Element, mit mehreren Fallback-Strategien."""
        # Mit Namespace
        el = parent.find(f"siri:{tag}", ns)
        if el is not None and el.text:
            return el.text.strip()
        # Ohne Namespace
        el = parent.find(tag)
        if el is not None and el.text:
            return el.text.strip()
        # Mit vollem Namespace
        el = parent.find(f"{{http://www.siri.org.uk/siri}}{tag}")
        if el is not None and el.text:
            return el.text.strip()
        return ""

    def find_multilang(parent, tag):
        """
        Findet mehrsprachigen Text.
        SIRI-SX hat oft: <Summary xml:lang="de">Text</Summary>
        oder <Summary><DefaultedTextStructure xml:lang="de">Text</...></Summary>
        """
        # Direkter Ansatz: Tag mit xml:lang Attribut
        for el in parent.iter():
            if el.tag.endswith(tag) or tag in el.tag:
                if el.get("{http://www.w3.org/XML/1998/namespace}lang", "").lower() == lang:
                    return el.text.strip() if el.text else ""
        # Fallback: Erster Text, den wir finden
        return find_text(parent, tag)

    # Hauptinformationen extrahieren
    title = find_multilang(element, "Summary") or find_text(element, "Summary")
    description = find_multilang(element, "Description") or find_text(element, "Description")
    severity = find_text(element, "Severity") or "unknown"
    cause = find_text(element, "AlertCause")
    scope = find_text(element, "ScopeType")

    # Zeitraum: alle ValidityPeriod-Einträge (ein Element kann mehrere haben)
    periods = []
    for vp in element.iter():
        if vp.tag.split("}")[-1] == "ValidityPeriod":
            s = find_text(vp, "StartTime")
            e = find_text(vp, "EndTime")
            if s or e:
                periods.append((s, e))
    valid_from = periods[0][0] if periods else find_text(element, "StartTime")
    valid_to = periods[0][1] if periods else find_text(element, "EndTime")

    # Auswirkung (Consequences > Consequence > Condition, z.B. cancelled/delayed/diverted)
    conditions = []
    for cons in element.iter():
        if cons.tag.split("}")[-1] == "Consequence":
            cond = find_text(cons, "Condition")
            if cond and cond not in ("unknown", "none") and cond not in conditions:
                conditions.append(cond)

    # Info-Links (InfoLink > Uri) — Verweis auf Detailseiten
    info_links = []
    for il in element.iter():
        if il.tag.split("}")[-1] == "InfoLink":
            uri = find_text(il, "Uri")
            if uri and uri not in info_links:
                info_links.append(uri)

    # Haltestellen-Namen aus Affects > StopPlaces (PlaceName, menschenlesbar)
    places = []
    for el in element.iter():
        if el.tag.split("}")[-1] == "PlaceName" and el.text and el.text.strip():
            name = el.text.strip()
            if name not in places:
                places.append(name)

    # Betroffene Linien/Strecken aus PublishingActions extrahieren
    affected_parts = []

    # PublishingActions > PassengerInformationAction > TextualContent
    for action in element.iter():
        tag_name = action.tag.split("}")[-1] if "}" in action.tag else action.tag
        if tag_name == "PublishingAction":
            for child in action.iter():
                child_tag = child.tag.split("}")[-1] if "}" in child.tag else child.tag
                if child_tag in ("LineRef", "StopPointRef", "OperatorRef"):
                    if child.text:
                        affected_parts.append(child.text.strip())

    # Auch aus Affects-Block
    for affects in element.iter():
        tag_name = affects.tag.split("}")[-1] if "}" in affects.tag else affects.tag
        if tag_name in ("LineRef", "StopPointRef", "PublishedLineName"):
            if affects.text:
                affected_parts.append(affects.text.strip())

    if not title and not description:
        return None

    result = {
        "title": title,
        "description": description,
        "severity": severity.lower(),
        "valid_from": _format_datetime(valid_from),
        "valid_to": _format_datetime(valid_to),
        "affected": ", ".join(set(affected_parts)) if affected_parts else "",
    }
    if cause:
        result["cause"] = cause
    if scope:
        result["scope"] = scope
    if len(periods) > 1:
        result["validity_periods"] = [
            f"{_format_datetime(s) or '?'} – {_format_datetime(e) or 'unbekannt'}"
            for s, e in periods
        ]
    if conditions:
        result["conditions"] = ", ".join(conditions)
    if places:
        result["places"] = ", ".join(places[:10])
    if info_links:
        result["info_links"] = info_links
    return result


def _format_datetime(dt_str: str) -> str:
    """Formatiert ISO-Datetime in lesbares Schweizer Format."""
    if not dt_str:
        return ""
    try:
        dt = datetime.fromisoformat(dt_str.replace("Z", "+00:00"))
        return dt.strftime("%d.%m.%Y %H:%M")
    except (ValueError, TypeError):
        return dt_str
