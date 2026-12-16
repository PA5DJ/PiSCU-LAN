"""PiSCU-LAN-HAT-BOM.csv from design.py: one row per kind of part, in the order of PARTS."""
from design import PARTS, PROJECT, DNP
from paths import OUT

rows = {}
for ref, (lid, val, fp, pins, extra) in PARTS.items():
    if ref.startswith("H"):
        continue
    key = (val, fp.split(":")[1], extra.get("MPN", ""), "DNP" if ref in DNP else "")
    rows.setdefault(key, []).append(ref)
with open(OUT + PROJECT + "-BOM.csv", "w", encoding="utf-8", newline="\n") as f:
    f.write("Aantal;Referenties;Waarde;Footprint;Onderdeel / MPN;Opmerking\n")
    for (val, fp, mpn, note), refs in rows.items():
        f.write(f"{len(refs)};{' '.join(refs)};{val};{fp};{mpn};{note}\n")
print("BOM", sum(len(r) for r in rows.values()), "parts")
