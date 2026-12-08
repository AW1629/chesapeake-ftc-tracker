import os, json, base64, urllib.request, urllib.parse
from pathlib import Path
from datetime import datetime, timezone

season = int(os.getenv("FTC_SEASON", "2026"))
auth = base64.b64encode((os.environ["FIRST_API_USERNAME"] + ":" + os.environ["FIRST_API_TOKEN"]).encode()).decode()
def get(path, **params):
    url = f"https://ftc-api.firstinspires.org/v2.0/{season}/{path}"
    if params: url += "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"Authorization": "Basic " + auth, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=45) as response:
        return json.load(response)

def teams(**params):
    result = []
    page = 1
    while True:
        data = get("teams", page=page, **params)
        result.extend(data.get("teams") or [])
        if page >= data.get("pageTotal", 1): return result
        page += 1

def public_team(t):
    return {k:t.get(k) for k in ("teamNumber","nameShort","city","stateProv","homeRegion")}

def main():
    anchor = teams(teamNumber=2818)
    region = anchor[0].get("homeRegion") if anchor else None
    if not region: raise RuntimeError("Could not identify Chesapeake region from team 2818")
    events = get("events").get("events") or []
    regional = [e for e in events if e.get("regionCode") == region]
    if not regional: raise RuntimeError("No matching regional events; check API region fields")
    output = {"season":season,"region":region,"updatedAt":datetime.now(timezone.utc).isoformat(),"events":[],"teams":[]}
    roster = {}
    for e in regional:
        code = e["code"]
        attendees = [public_team(t) for t in teams(eventCode=code,excludeNonCompeting="true")]
        for t in attendees: roster[t["teamNumber"]] = t
        output["events"].append({"code":code,"name":e.get("name"),"type":e.get("type"),"dateStart":e.get("dateStart"),"dateEnd":e.get("dateEnd"),"teams":[t["teamNumber"] for t in attendees]})
    output["teams"] = sorted(roster.values(),key=lambda t:t["teamNumber"])
    target = Path("data/chesapeake.json")
    target.parent.mkdir(exist_ok=True)
    temp = target.with_suffix(".tmp")
    temp.write_text(json.dumps(output,indent=2),encoding="utf-8")
    temp.replace(target)
    print(f"Collected {len(regional)} events and {len(roster)} event attendees")

if __name__ == "__main__": main()
