"""Summary of build/erc.json and build/drc.json."""
import collections, json
from paths import BUILD

for name in ("erc", "drc"):
    d = json.load(open(BUILD + name + ".json", encoding="utf-8"))
    items = [v for s in d.get("sheets", [{}]) for v in s.get("violations", [])] if name == "erc" else \
        d["violations"] + d["unconnected_items"] + d["schematic_parity"]
    count = collections.Counter((i["severity"], i["type"]) for i in items)
    print(name.upper(), dict(count) or "clean")
    for i in items:
        if i["severity"] == "error":
            print("  ", i["type"], "|", i["description"], "|", [x["description"] for x in i["items"]][:2])
