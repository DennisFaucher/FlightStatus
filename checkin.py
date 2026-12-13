"""Published online check-in windows for common operating airlines.

This is a reminder table, not an airline booking integration: fare, booking,
airport, and document rules can still change whether a passenger is eligible.
Policy source links are the airlines' own check-in guidance.
"""

from dataclasses import dataclass
import re


@dataclass(frozen=True)
class CheckinRule:
    carrier_code: str
    carrier_name: str
    hours_before: int
    url: str
    source_url: str
    note: str = ""


_POLICIES = (
    {
        "code": "AA", "aliases": ("AAL",), "name": "American Airlines",
        "hours": 24,
        "url": "https://www.aa.com/reservation/flightCheckInViewReservationsAccess.do",
        "source": (
            "https://www.aa.com/pubcontent/en_US/travel-info/"
            "check-in-and-arrival.html"
        ),
    },
    {
        "code": "AS", "aliases": ("ASA",), "name": "Alaska Airlines",
        "hours": 24,
        "url": "https://www.alaskaair.com/checkin",
        "source": (
            "https://www.alaskaair.com/content/travel-info/at-the-airport/"
            "airport-check-in"
        ),
    },
    {
        "code": "DL", "aliases": ("DAL",), "name": "Delta Air Lines",
        "hours": 24,
        "url": "https://www.delta.com/check-in",
        "source": "https://www.delta.com/us/en/check-in-security/overview",
    },
    {
        "code": "B6", "aliases": ("JBU",), "name": "JetBlue",
        "hours": 24,
        "url": "https://checkin.jetblue.com/",
        "source": "https://www.jetblue.com/help/checking-in/check-in-online",
    },
    {
        "code": "WN", "aliases": ("SWA",), "name": "Southwest Airlines",
        "hours": 24,
        "url": "https://www.southwest.com/air/check-in/",
        "source": "https://support.southwest.com/helpcenter/s/article/online-checkin",
    },
    {
        "code": "UA", "aliases": ("UAL",), "name": "United Airlines",
        "hours": 24,
        "url": "https://www.united.com/en/us/checkin",
        "source": (
            "https://www.united.com/en/US/fly/travel/airport/"
            "airport-process.html"
        ),
    },
    {
        "code": "F9", "aliases": ("FFT",), "name": "Frontier Airlines",
        "hours": 24,
        "url": "https://www.flyfrontier.com/travel/my-trips/check-in",
        "source": "https://faq.flyfrontier.com/help/how-do-i-check-in-for-my-flight",
    },
    {
        "code": "AC", "aliases": ("ACA",), "name": "Air Canada",
        "hours": 24,
        "url": "https://www.aircanada.com/check-in",
        "source": (
            "https://www.aircanada.com/ca/en/aco/home/plan/check-in-information/"
            "how-to-check-in.html"
        ),
    },
    {
        "code": "WS", "aliases": ("WJA",), "name": "WestJet",
        "hours": 24,
        "url": "https://checkin.westjet.com/",
        "source": "https://www.westjet.com/en-ca/manage/check-in",
    },
    {
        "code": "PD", "aliases": ("POE",), "name": "Porter Airlines",
        "hours": 24,
        "url": "https://flyporter.com/en-ca/manage-flights/web-check-in",
        "source": "https://www.flyporter.com/en-ca/customer-service/faq/check-in",
    },
    {
        "code": "TS", "aliases": ("TSC",), "name": "Air Transat",
        "hours": 24,
        "url": "https://www.airtransat.com/en-US/online-check-in-en-us",
        "source": (
            "https://www.airtransat.com/en-US/travel-information/airports-and-"
            "check-in/airport-information/airport-check-in-times"
        ),
    },
    {
        "code": "BA", "aliases": ("BAW",), "name": "British Airways",
        "hours": 24,
        "url": "https://www.britishairways.com/travel/olcilandingpageauthreq/public",
        "source": (
            "https://www.britishairways.com/content/information/checking-in-and-"
            "boarding/checking-in"
        ),
    },
    {
        "code": "VS", "aliases": ("VIR",), "name": "Virgin Atlantic",
        "hours": 24,
        "url": "https://www.virginatlantic.com/PCCOciWeb/findBy",
        "source": (
            "https://www.virginatlantic.com/holidays/travel-extras/"
            "tips-before-take-off"
        ),
    },
    {
        "code": "FR", "aliases": ("RYR",), "name": "Ryanair",
        "hours": 72,
        "url": "https://www.ryanair.com/gb/en/check-in",
        "source": (
            "https://help.ryanair.com/hc/en-gb/articles/"
            "12888949622417-When-can-I-check-in"
        ),
        "note": (
            "Standard no-reserved-seat window; a reserved seat can open "
            "check-in 60 days ahead."
        ),
    },
    {
        "code": "U2", "aliases": ("EZY",), "name": "easyJet",
        "hours": 30 * 24,
        "url": "https://www.easyjet.com/en/manage/check-in",
        "source": "https://www.easyjet.com/en/help/booking-and-check-in/check-in",
        "note": "Online check-in opens 30 days before departure.",
    },
    {
        "code": "LS", "aliases": ("EXS",), "name": "Jet2",
        "hours": 28 * 24,
        "url": "https://www.jet2.com/en/login",
        "source": (
            "https://www.jet2.com/faqs?category=online-check-in&"
            "topic=check-in-and-boarding"
        ),
        "note": "Online check-in opens 28 days before departure.",
    },
    {
        "code": "EI", "aliases": ("EIN",), "name": "Aer Lingus",
        "hours": 48,
        "url": "https://webcheckin.aerlingus.com/html/checkIn/checkin.html",
        "source": "https://www.aerlingus.com/prepare/check-in-options/",
        "note": (
            "Standard Europe window; transatlantic check-in opens 24 hours "
            "before departure."
        ),
        "rule": "aer_lingus",
    },
    {
        "code": "LH", "aliases": ("DLH",), "name": "Lufthansa",
        "hours": 30,
        "url": "https://www.lufthansa.com/us/en/online-check-in",
        "source": "https://www.lufthansa.com/de/en/online-check-in-info",
    },
    {
        "code": "OS", "aliases": ("AUA",), "name": "Austrian Airlines",
        "hours": 47,
        "url": "https://www.austrian.com/us/en/online-check-in",
        "source": "https://www.austrian.com/ir/en/online-check-in",
        "note": "Usually 47 hours; some departure airports use a 24-hour window.",
    },
    {
        "code": "LX", "aliases": ("SWR",), "name": "SWISS",
        "hours": 24,
        "url": "https://www.swiss.com/us/en/fly/check-in/online-check-in",
        "source": "https://www.swiss.com/ae/en/fly/check-in/online-check-in",
    },
    {
        "code": "AF", "aliases": ("AFR",), "name": "Air France",
        "hours": 30,
        "url": "https://wwws.airfrance.us/check-in",
        "source": "https://www.airfrance.com/en/information/aeroport/enregistrement",
        "note": "Flights departing Atlanta or Detroit use a 24-hour window.",
        "rule": "air_france",
    },
    {
        "code": "KL", "aliases": ("KLM",), "name": "KLM",
        "hours": 30,
        "url": "https://www.klm.com/check-in",
        "source": "https://www.klm.com/information/airport/check-in-times",
        "note": "Flights to or from the United States use a 24-hour window.",
        "rule": "klm",
    },
    {
        "code": "IB", "aliases": ("IBE",), "name": "Iberia",
        "hours": 24,
        "url": "https://www.iberia.com/us/online-checkin",
        "source": "https://www.iberia.com/us/checkin-information",
    },
    {
        "code": "TP", "aliases": ("TAP",), "name": "TAP Air Portugal",
        "hours": 36,
        "url": "https://www.flytap.com/en-us/check-in-information",
        "source": "https://www.flytap.com/en-us/check-in-information",
        "note": "Flights to or from the United States use a 24-hour window.",
        "rule": "tap",
    },
    {
        "code": "SK", "aliases": ("SAS",), "name": "SAS",
        "hours": 30,
        "url": "https://www.flysas.com/en/checkin",
        "source": "https://www.flysas.com/en/travel-info/check-in-boarding/deadlines",
    },
    {
        "code": "AY", "aliases": ("FIN",), "name": "Finnair",
        "hours": 36,
        "url": "https://www.finnair.com/en/check-in",
        "source": (
            "https://www.finnair.com/en/frequently-asked-questions/"
            "check-in-and-boarding/when-and-how-do-i-check-in-at-finnair-com"
            "--1890214"
        ),
        "note": "Flights to the United States use a 24-hour window.",
        "rule": "finnair",
    },
    {
        "code": "W6", "aliases": ("WZZ",), "name": "Wizz Air",
        "hours": 24,
        "url": (
            "https://wizzair.com/en-gb/information-and-services/"
            "booking-information/check-in-and-boarding"
        ),
        "source": (
            "https://www.wizzair.com/en-gb/help-centre/check-in-and-boarding/"
            "check-in/check-in-process"
        ),
        "note": (
            "Standard no-seat-selection window; a purchased seat can open "
            "check-in 30 days ahead."
        ),
    },
)

_BY_CODE = {
    code: policy
    for policy in _POLICIES
    for code in (policy["code"], *policy["aliases"])
}

_IDENT_PREFIX = re.compile(r"^([A-Z0-9]{2,3})\s*\d")


def _code(value):
    return re.sub(r"[^A-Z0-9]", "", str(value or "").upper())


def _country(ref):
    country = _code((ref or {}).get("country") or (ref or {}).get("country_code"))
    if country in {"UNITEDSTATES", "UNITEDSTATESOFAMERICA"}:
        return "US"
    if country == "CANADA":
        return "CA"
    return country


def _policy_hours(policy, data):
    rule = policy.get("rule")
    origin = data.get("origin") or {}
    destination = data.get("destination") or {}
    countries = {_country(origin), _country(destination)}
    if rule == "aer_lingus":
        return 24 if countries & {"US", "USA", "CA", "CAN"} else 48
    if rule == "air_france":
        return 24 if _code(origin.get("iata")) in {"ATL", "DTW"} else 30
    if rule == "klm":
        return 24 if countries & {"US", "USA"} else 30
    if rule == "tap":
        return 24 if countries & {"US", "USA"} else 36
    if rule == "finnair":
        return 24 if _country(destination) in {"US", "USA"} else 36
    return policy["hours"]


def _resolve_policy(value):
    normalized = _code(value)
    policy = _BY_CODE.get(normalized)
    if policy:
        return policy
    prefix = _IDENT_PREFIX.match(normalized)
    return _BY_CODE.get(prefix.group(1)) if prefix else None


def _make_rule(policy, data):
    return CheckinRule(
        carrier_code=policy["code"],
        carrier_name=policy["name"],
        hours_before=_policy_hours(policy, data),
        url=policy["url"],
        source_url=policy["source"],
        note=policy.get("note", ""),
    )


def policy_for(data, requested_ident=""):
    """Return the operating-carrier rule, or a conservative 24-hour default.

    Operating-carrier codes take precedence over the marketing ident so
    codeshares link to the airline that actually handles check-in.
    """
    data = data or {}
    operating_codes = [
        data.get("operator_iata"),
        data.get("operator_icao"),
        data.get("operator"),
    ]
    for value in operating_codes:
        if not value:
            continue
        policy = _resolve_policy(value)
        if policy:
            return _make_rule(policy, data)
        return CheckinRule(
            carrier_code=_code(value),
            carrier_name="the operating airline",
            hours_before=24,
            url="",
            source_url="",
            note="No carrier-specific window is listed; this is a 24-hour fallback.",
        )

    codes = [
        data.get("ident_iata"),
        data.get("ident_icao"),
        data.get("ident"),
        requested_ident,
    ]
    for value in codes:
        policy = _resolve_policy(value)
        if policy:
            return _make_rule(policy, data)
    return CheckinRule(
        carrier_code="unknown",
        carrier_name="your airline",
        hours_before=24,
        url="",
        source_url="",
        note="Airline policies vary; confirm the opening time with your airline.",
    )


def format_window(hours):
    """Render a policy interval in a compact, user-facing form."""
    days, remaining_hours = divmod(int(hours), 24)
    if days and not remaining_hours:
        return f"{days} day" + ("s" if days != 1 else "")
    if days:
        return f"{days} days {remaining_hours} hours"
    return f"{hours} hour" + ("s" if hours != 1 else "")
