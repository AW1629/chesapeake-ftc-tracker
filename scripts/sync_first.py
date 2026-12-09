import os, json, base64, urllib.request, urllib.parse, re, html
from pathlib import Path
from urllib.error import HTTPError
from datetime import datetime, timezone

season = int(os.getenv("FTC_SEASON", "2026"))
auth = base64.b64encode((os.environ["FIRST_API_USERNAME"] + ":" + os.environ["FIRST_API_TOKEN"]).encode()).decode()
def get(path, **params):
    url = f"https://ftc-api.firstinspires.org/v2.0/{season}/{path}"
    if params: url += "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"Authorization": "Basic " + auth, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=45) as response:
        return json.load(response)

def optional(path, **params):
    try:
        return {"status":"available","data":get(path, **params)}
    except HTTPError as e:
        if e.code in (204, 404):
            return {"status":"not published","data":None}
        raise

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

def chesapeake_slots(code):
    url = f"https://www.firstchesapeake.org/ftc-q/{season+1}/{urllib.parse.quote(re.sub(r'^uschs', 'usfch', code.lower()), safe='')}"
    try:
        req = urllib.request.Request(url, headers={"User-Agent":"ChesapeakeFTCTracker/1.0"})
        with urllib.request.urlopen(req, timeout=12) as response:
            raw = response.read().decode("utf-8", errors="replace")
        plain = html.unescape(re.sub(r"<[^>]+>", " ", raw))
        match = re.search(r"\b(\d+)\s+teams?\s+advance\s+from\s+this\s+event\b", plain, re.I)
        if match and int(match.group(1)) > 0:
            return int(match.group(1)), url
    except (OSError, ValueError) as exc:
        print(f"Chesapeake allocation unavailable for {code}: {exc}")
    return None, None

def published_slots(code):
    url = f"https://ftc-events.firstinspires.org/{season}/{urllib.parse.quote(code, safe='')}"
    try:
        req = urllib.request.Request(url, headers={"User-Agent":"ChesapeakeFTCTracker/1.0"})
        with urllib.request.urlopen(req, timeout=12) as response:
            raw = response.read().decode("utf-8", errors="replace")
        plain = html.unescape(re.sub(r"<[^>]+>", " ", raw))
        match = re.search(r"\b(\d+)\s+teams?\s+advance\s+to\s+Chesapeake\s+Championship\b", plain, re.I)
        return int(match.group(1)) if match else None
    except (OSError, ValueError) as exc:
        print(f"Published slots unavailable for {code}: {exc}")
        return None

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
    for t in teams():
        if t.get("homeRegion") == region:
            roster[t["teamNumber"]] = public_team(t)
    output["teams"] = sorted(roster.values(),key=lambda t:t["teamNumber"])
    output["regionalAllocation"] = optional("advancement")
    if isinstance(output["regionalAllocation"]["data"], list):
        output["regionalAllocation"]["data"] = [a for a in output["regionalAllocation"]["data"] if a.get("regionCode") == region]
    for e in output["events"]:
        if str(e["type"]) == "2":
            code = e["code"]
            e["advancement"] = optional(f"advancement/{code}", excludeSkipped="true")
            if (e.get("dateStart") or "9999")[:10] <= datetime.now(timezone.utc).date().isoformat():
                e["advancementPoints"] = optional(f"advancement/{code}/points")
    allocations = output["regionalAllocation"]["data"]
    if isinstance(allocations, list):
        for a in allocations:
            code = a.get("rcmpEventCode")
            if code:
                output["championshipSource"] = optional(f"advancement/{code}/source")
                output["championshipCode"] = code
                break
    sources = output.get("championshipSource", {}).get("data")
    for e in output["events"]:
        if str(e["type"]) != "2":
            continue
        source = next((a for a in sources if a.get("advancedFrom") == e["code"]), {}) if isinstance(sources, list) else {}
        existing = e.get("advancement", {}).get("data")
        api_slots = source.get("slots") or (existing.get("slots") if isinstance(existing, dict) else None)
        if isinstance(api_slots, int) and api_slots > 0:
            continue
        slots, source_url = chesapeake_slots(e["code"])
        if slots is None:
            slots = published_slots(e["code"])
            source_url = f"https://ftc-events.firstinspires.org/{season}/{e['code']}"
        if slots is not None:
            e["publishedSlots"] = slots
            e["publishedSlotsSource"] = source_url
    # Fetch event-level FTC Scout data in a small number of requests.
    scout = {}
    failures = []
    today = datetime.now(timezone.utc).date().isoformat()
    for e in events:
        if (e.get("dateStart") or "9999")[:10] > today:
            continue
        code = e["code"]
        try:
            url = f"https://api.ftcscout.org/rest/v1/events/{season}/{code}/teams"
            req = urllib.request.Request(url, headers={"Accept":"application/json","User-Agent":"ChesapeakeFTCTracker/1.0"})
            with urllib.request.urlopen(req, timeout=30) as response:
                rows = json.load(response)
            if not isinstance(rows, list):
                raise ValueError("Unexpected FTC Scout response")
            relevant = [row for row in rows if row.get("teamNumber") in roster]
            if relevant:
                scout[code] = relevant
        except (OSError, ValueError) as exc:
            failures.append({"event":code,"error":str(exc)})
            print(f"FTC Scout unavailable for {code}: {exc}")
    output["scoutEvents"] = scout
    output["scoutFailures"] = failures
    target = Path("data/chesapeake.json")
    # Cache avatar metadata; limit new lookups per sync to avoid API overload.
    try:
        avatars = json.loads(target.read_text(encoding="utf-8")).get("teamAvatars", {})
    except (OSError, ValueError):
        avatars = {}
    now = datetime.now(timezone.utc).timestamp()
    pending = sorted(roster, key=lambda n: (n != 2818, n))
    def avatar_due(n):
        cached = avatars.get(str(n), {})
        ttl = (7 if cached.get("avatar") else 1) * 86400
        return cached.get("source") != "scout-documented" or now - cached.get("checked", 0) >= ttl
    # Prioritize teams without cached lookups before refreshing existing entries.
    pending.sort(key=lambda n: (str(n) in avatars, avatars.get(str(n), {}).get("checked", 0), n != 2818, n))
    for number in [n for n in pending if avatar_due(n)][:100]:
        try:
            req = urllib.request.Request(f"https://ftcscout-api.mmathijs.nl/rest/v1/teams/{number}", headers={"Accept":"application/json","User-Agent":"ChesapeakeFTCTracker/1.0"})
            with urllib.request.urlopen(req, timeout=15) as response:
                row = json.load(response)
            avatars[str(number)] = {"checked":now,"avatar":row.get("avatar"),"source":"scout-documented"}
        except HTTPError as exc:
            if exc.code == 429: break
            print(f"Avatar lookup unavailable for {number}: {exc}")
        except (OSError, ValueError) as exc:
            print(f"Avatar lookup unavailable for {number}: {exc}")
    output["teamAvatars"] = {str(n):avatars[str(n)] for n in roster if str(n) in avatars}
    target.parent.mkdir(exist_ok=True)
    temp = target.with_suffix(".tmp")
    temp.write_text(json.dumps(output,indent=2),encoding="utf-8")
    temp.replace(target)
    print(f"Collected {len(regional)} events and {len(roster)} event attendees")

if __name__ == "__main__": main()
