from dataclasses import dataclass

from app.domain.normalize import vendor_key
from app.domain.types import CRITICAL, Finding, VendorData


@dataclass
class VendorMatch:
    vendor_id: int | None
    findings: list[Finding]


def match_vendor(name: str | None, vendors: list[VendorData]) -> VendorMatch:
    """Match on normalized name or alias. Never picks between candidates."""
    key = vendor_key(name)
    if key is None:
        return VendorMatch(None, [])  # validation already reports it missing
    matches = [
        vendor for vendor in vendors
        if key in {vendor_key(vendor.name), *map(vendor_key, vendor.aliases)}
    ]
    if len(matches) == 1:
        return VendorMatch(matches[0].id, [])
    if matches:
        finding = Finding(
            "VENDOR_AMBIGUOUS", "vendor", CRITICAL,
            "More than one vendor has this name.",
            field="vendor_name", actual=name,
            expected=", ".join(vendor.name for vendor in matches), waivable=False,
            recommendation="Choose the right vendor.",
        )
    else:
        finding = Finding(
            "VENDOR_NOT_RECOGNIZED", "vendor", CRITICAL,
            "This vendor is not in your vendor list.",
            field="vendor_name", actual=name, waivable=False,
            recommendation="Choose an existing vendor, or add this one if it is genuine.",
        )
    return VendorMatch(None, [finding])
