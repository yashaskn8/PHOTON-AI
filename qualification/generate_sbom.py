"""Generate CycloneDX 1.5 SBOM, license inventory, and third-party notices for Engine 01 runtime."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    lock_path = REPO_ROOT / "requirements.lock.txt"
    rt_pkgs: dict[str, str] = {}
    for line in lock_path.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^([A-Za-z0-9_.-]+)==([^\s\\]+)", line)
        if m:
            rt_pkgs[m.group(1).lower().replace("_", "-")] = m.group(2)

    pip_lic = Path(sys.executable).parent / ("pip-licenses.exe" if sys.platform == "win32" else "pip-licenses")
    raw = subprocess.check_output(  # noqa: S603
        [str(pip_lic), "--format=json", "--with-urls", "--with-license-file"],
        text=True,
    )
    all_lics: list[dict[str, str]] = json.loads(raw)

    components: list[dict[str, object]] = []
    md_lines = [
        "# License Inventory (Production Runtime Closure — 9 Packages)",
        "",
        "| Package | Version | License | URL | GPL/LGPL Text |",
        "| --- | --- | --- | --- | --- |",
    ]
    notices = [
        "# Third-Party Notices — Photon AI Engine 01 Production Runtime",
        "",
        "This document preserves copyright and license notices for all production runtime dependencies.",
        "",
    ]

    for pkg in sorted(all_lics, key=lambda x: x["Name"].lower()):
        norm = pkg["Name"].lower().replace("_", "-")
        if norm not in rt_pkgs:
            continue
        name = pkg["Name"]
        ver = pkg["Version"]
        url = pkg["URL"]
        lic_line = pkg["License"].splitlines()[0]
        lic_text = pkg.get("LicenseText") or lic_line
        has_gpl = bool(re.search(r"GNU GENERAL PUBLIC LICENSE|LGPL", lic_text, re.IGNORECASE))
        if has_gpl:
            raise RuntimeError(f"prohibited GPL/LGPL license text detected in runtime package {name}")

        components.append(
            {
                "type": "library",
                "name": name,
                "version": ver,
                "purl": f"pkg:pypi/{norm}@{ver}",
                "licenses": [{"license": {"name": lic_line}}],
            }
        )
        md_lines.append(f"| {name} | {ver} | {lic_line} | {url} | {has_gpl} |")
        notices.extend(
            [
                f"## {name} ({ver}) — {lic_line}",
                f"URL: {url}",
                "",
                "```text",
                lic_text.strip(),
                "```",
                "",
            ]
        )

    sbom = {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "version": 1,
        "metadata": {
            "component": {
                "type": "application",
                "name": "photon-engine01",
                "version": "0.1.0",
            }
        },
        "components": components,
    }
    (REPO_ROOT / "docs" / "qualification" / "sbom.cdx.json").write_text(
        json.dumps(sbom, indent=2) + "\n", encoding="utf-8"
    )
    (REPO_ROOT / "docs" / "qualification" / "LICENSE_INVENTORY.md").write_text(
        "\n".join(md_lines) + "\n", encoding="utf-8"
    )
    (REPO_ROOT / "THIRD_PARTY_NOTICES.md").write_text("\n".join(notices) + "\n", encoding="utf-8")
    print(f"Generated CycloneDX SBOM + notices for {len(components)} runtime packages (0 GPL/LGPL)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
