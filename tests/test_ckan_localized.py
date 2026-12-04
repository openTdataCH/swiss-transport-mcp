"""Unit tests for the CKAN localized-field handling (fork issue #6).

CKAN on data.opentransportdata.swiss returns title/description/notes as
localized dicts ({"de": ..., "en": ...}) — verified live via
/ckan-api/package_show?id=siri-et (2026-12-03). The typed output models
declare str, so raw dicts failed validation and the tools returned nulls.
"""

from swiss_transport_mcp.server import _localized


def test_localized_dict_prefers_de():
    assert _localized({"de": "Titel", "en": "Title"}) == "Titel"


def test_localized_dict_falls_back():
    assert _localized({"en": "Title"}) == "Title"
    assert _localized({"fr": "Titre"}) == "Titre"
    assert _localized({"de": ""}) == ""
    assert _localized(None) == ""
    assert _localized("plain") == "plain"
    assert _localized(123) == "123"
