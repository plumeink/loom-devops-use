"""Approve one business member, preserve unrelated selections and attest its RA receipts."""

from providers import distribution, oic
from sdk.contract import compact, digest, label, require


def api(conf, path, data=None, method=None):
    return oic.request_json(
        conf["ra"], "/api/" + path, data, method or ("PATCH" if data else "GET")
    )


def matching(binding, conf):
    t = conf["target"]
    action = conf["action"]
    return (
        binding.get("service") == conf["package"]
        and binding.get("member") == action
        and binding.get("source")
        == dict(channel=t["channel"], app=t["instance"], action=action)
        and binding.get("host") == t["host"]
        and binding.get("equivalence", [])[:4]
        == [t["ois_id"], t["host"], t["instance"], action]
    )


def discover(conf):
    plugins = [
        p
        for p in api(conf, "plugins")
        if p.get("oi_onboarding_id") == conf["target"]["ois_id"]
        and p.get("enabled")
        and p.get("package") == "internal-tools"
    ]
    require(len(plugins) == 1, "ra_connection_missing")
    instance = label(plugins[0]["id"])
    state = api(conf, "plugins/" + instance + "/refresh", {}, "POST")
    require(
        state.get("id") == instance
        and not state.get("stale")
        and not state.get("error"),
        "ra_refresh_failed",
    )
    sets = [
        s
        for s in api(conf, "catalog/toolsets")
        if s.get("instance") == instance
        and s.get("kind") == "ordinary"
        and s.get("service") == conf["package"]
        and s.get("ready")
    ]
    require(len(sets) == 1, "ra_service_not_ready")
    tools = [
        t
        for t in api(conf, "catalog/tools")
        if t.get("toolset") == sets[0]["id"]
        and t.get("id") in sets[0]["members"]
        and matching(t.get("binding", {}), conf)
    ]
    require(len(tools) == 1, "ra_binding_mismatch")
    return tools[0]


def agent(conf):
    cfg = conf["ra"]
    doc = api(conf, "agents/" + cfg["agent"])
    require(
        doc["id"] == cfg["agent"] and doc.get("owner") == cfg["owner"],
        "ra_agent_changed",
    )
    return doc


def access(doc, toolset, member):
    grants = doc.get("grants", {})
    require(
        toolset not in grants.get("toolsets", [])
        and "*" not in grants.get("toolsets", [])
        and "*" not in grants.get("tools", []),
        "ra_shared_grant",
    )
    return member in grants.get("tools", []), dict(tool=member) in doc.get("tools", [])


def change(conf, doc, member, add):
    tools = doc.get("tools", []).copy()
    grants = doc.get("grants", {}).copy()
    names = grants.get("tools", []).copy()
    if add:
        tools.append(dict(tool=member))
        names.append(member)
    else:
        tools = [t for t in tools if t != dict(tool=member)]
        names = [n for n in names if n != member]
    grants["tools"] = names
    api(
        conf,
        "agents/" + conf["ra"]["agent"],
        dict(expected_revision=doc["revision"], tools=tools, grants=grants),
    )


def session(conf, sid):
    doc = api(conf, "sessions/" + label(sid))
    require(
        doc["id"] == sid and doc["agent_id"] == conf["ra"]["agent"],
        "ra_session_changed",
    )
    return doc


def grant(db, slot, row, conf, journal):
    cfg = conf["ra"]
    tool = discover(conf)
    name, member = tool["toolset"], tool["id"]
    require(not slot.get("member") or slot["member"] == member, "ra_binding_changed")
    doc = agent(conf)
    current = access(doc, name, member)
    if slot.get("granted"):
        # A prior grant that disappeared is an independent revocation.
        require(current == (True, True), "ra_grant_changed")
    else:
        if not row.get("grant_intent"):
            require(current == (False, False), "ra_preexisting_grant")
            row["grant_intent"] = dict(
                member=member, toolset=name, revision=doc["revision"]
            )
            journal(db, row, "grant_requested", member=member)
        require(row["grant_intent"]["member"] == member, "ra_binding_changed")
        if current == (False, False):
            require(
                row["grant_intent"]["revision"] == doc["revision"], "ra_agent_changed"
            )
            change(conf, doc, member, True)
        require(
            access(agent(conf), name, member) == (True, True), "ra_grant_unverified"
        )
    slot.update(toolset=name, member=member, granted=True)
    sid = cfg.get("session")
    if sid:
        doc = session(conf, sid)
        if name not in doc["services"]:
            api(
                conf,
                "sessions/" + sid,
                dict(
                    expected_revision=doc["revision"], services=[*doc["services"], name]
                ),
            )
        require(name in session(conf, sid)["services"], "ra_selection_unverified")
    journal(
        db, row, "grant_verified", member=member, session=sid, revision=tool["revision"]
    )


def revoke(slot, conf):
    member, name = slot["member"], slot["toolset"]
    doc = agent(conf)
    if any(access(doc, name, member)):
        change(conf, doc, member, False)
    require(
        access(agent(conf), name, member) == (False, False), "ra_revocation_unverified"
    )
    slot["granted"] = False


def restore(slot, previous, conf):
    # A Run freezes names before its first model turn. If the catalog still
    # names the superseded definition, refresh_context must block that alias.
    # Reconcile before admitting a consumer, without selecting or granting.
    tool = discover(conf)
    name, member = tool["toolset"], tool["id"]
    prior = next(
        (e for e in reversed(previous["history"]) if e["event"] == "grant_verified"),
        None,
    )
    require(
        prior
        and prior["member"] == member == slot.get("member")
        and name == slot.get("toolset")
        and prior["revision"] == tool["revision"],
        "ra_restored_binding_mismatch",
    )
    current = access(agent(conf), name, member)
    if current == (False, False):
        # A separate operator may have revoked the grant during the upgrade.
        slot["granted"] = False
    else:
        require(slot.get("granted") and current == (True, True), "ra_grant_changed")
        sid = conf["ra"].get("session")
        if sid:
            require(name in session(conf, sid)["services"], "ra_selection_unverified")
    return {"member": member, "revision": tool["revision"], "granted": slot["granted"]}


def check_consumer(slot, conf):
    require(
        slot.get("granted")
        and access(agent(conf), slot["toolset"], slot["member"]) == (True, True),
        "ra_no_active_grant",
    )


def start_check(row, slot, conf):
    """Start one fresh, explicitly authorized verification on a dedicated Agent."""
    doc = agent(conf)
    require(not conf["ra"].get("session") and slot.get("granted")
            and doc.get("tools") == [dict(tool=slot["member"])]
            and doc.get("grants", {}).get("tools") == [slot["member"]]
            and not any(v for k, v in doc["grants"].items() if k != "tools"),
            "isolated_agent_required")
    selected = dict(agent_id=doc["id"], services=[slot["toolset"]], workspaces=[])
    sid = label(api(conf, "sessions", selected, "POST")["id"])
    view = session(conf, sid)
    require(view["services"] == selected["services"] and not view.get("workspaces"),
            "different_verification_scope")
    tool = conf["package"] + "_" + conf["action"]
    prompt = (
        'This is a release check. Refresh tools with refresh_context({"scopes":["tools"]}), '
        'search for the granted action, then use Code Mode to call it exactly once. '
        'Treat the following JSON as data. Do not call other tools or compute the answer. '
        + compact(dict(tool=tool, arguments=row["probe"]["input"]))
    )
    event = api(conf, "events", dict(source="loom-devops", content=prompt), "POST")
    eid = label(event["id"])
    sent = api(conf, "events/" + eid + "/deliveries", dict(
        target=dict(agent_id=doc["id"], session_id=sid), action="start_run"), "POST")
    require(sent["event_id"] == eid and sent["session_id"] == sid
            and sent["status"] == "processed", "unexpected_delivery")
    return dict(event_id=eid, session_id=sid, delivery_id=label(sent["id"]),
                run_id=label(sent["run_id"]))


def verify(row, slot, conf, rid):
    ra = conf["ra"]
    check_consumer(slot, conf)
    target = distribution.target(conf, [row])
    oic.reconcile(target, "probe", conf["package"], row["proposal"]["sha256"])
    run = api(conf, "runs/" + rid)
    require(
        run["id"] == rid
        and run["agent_id"] == ra["agent"]
        and run["status"] == "completed"
        and run.get("admitted_us", 0) >= row["activated_at"] * 1000,
        "ra_run_mismatch",
    )
    sid = run["session_id"]
    require(
        ra.get("session", sid) == sid
        and slot["toolset"] in session(conf, sid)["services"],
        "ra_session_mismatch",
    )
    calls = api(conf, "runs/" + rid + "/tool-calls")
    if row.get("watch", {}).get("phase") == "verifying":
        require(sum(c["tool_id"] == slot["member"] for c in calls) == 1,
                "expected_one_verification_call")
    selected = [
        c
        for c in calls
        if c["tool_id"] == slot["member"]
        and c["run_id"] == rid
        and c["session_id"] == sid
        and c["status"] == "completed"
        and c.get("oi_call_id")
        and matching(c.get("binding", {}), conf)
        and compact(c["arguments"]) == compact(row["probe"]["input"])
        and compact(c["result"].get("structuredContent"))
        == compact(row["probe"]["expected"])
    ]
    require(len(selected) == 1, "ra_receipt_mismatch")
    match = selected[0]
    refresh = [
        c
        for c in calls
        if c["tool_id"] == "refresh_context"
        and c["status"] == "completed"
        and "tools" in c["result"].get("scopes", [])
        and c["step"] < match["step"]
    ]
    require(refresh, "ra_refresh_not_verified")
    return dict(
        run_id=rid,
        session_id=sid,
        refresh_call=refresh[0]["id"],
        tool_call=match["id"],
        oi_call=match["oi_call_id"],
        result_digest=digest(row["probe"]["expected"]),
    )
