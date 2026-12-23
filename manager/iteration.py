"""Offline lab requests. The site owner alone approves a specific immutable effect."""

import os
import re
import secrets
import tempfile
import zipfile

from manager.state import now
from providers import distribution as dist, oic
from sdk.contract import Refusal, compact, digest, fields, label, loads, require


def settings(db, lane):
    conf = db.site().get("iterations", {}).get(label(lane))
    require(conf, "no_such_lane")
    fields(
        conf,
        "owner project_dir package actions action platform arch registry target probes",
        "ra also_publish supervision",
    )
    r, t = conf["registry"], conf["target"]
    fields(
        r,
        "name url ois_id instance channel service write_service token_env read_token_env publisher source store artifact_origin",
    )
    fields(t, "url ois_id token_env consumer_token_env channel host instance")
    for url in [r["url"], t["url"], r["artifact_origin"]]:
        oic.valid_origin(url)
        require(not url.endswith("/"), "invalid_origin")
    for part in (r, t):
        for k, v in part.items():
            if k not in ("url", "artifact_origin"):
                label(v)
    for key in ["platform", "arch", "owner"]:
        label(conf[key])
    # Only operators can approve another Registry coordinate for portable code.
    extra = conf.get("also_publish", {})
    require(isinstance(extra, dict) and len(extra) <= 64, "invalid_platforms")
    for version, targets in extra.items():
        require(version in conf["probes"] and isinstance(targets, list)
                and 1 <= len(targets) <= 16, "invalid_platforms")
        seen = {(conf["platform"], conf["arch"])}
        devices = {t["host"]}
        for item in targets:
            fields(item, "platform arch", "device probe")
            pair = (label(item["platform"]), label(item["arch"]))
            require(pair not in seen, "duplicate_platform")
            seen.add(pair)
            if "device" in item or "probe" in item:
                fields(item, "platform arch device probe")
                device = label(item["device"])
                require(device not in devices, "duplicate_device")
                devices.add(device)
                probe = item["probe"]
                fields(probe, "input expected")
                require(type(probe["input"]) is dict and type(probe["expected"]) is dict
                        and len(compact(probe).encode()) <= 32768, "invalid_probe")
    require(
        re.fullmatch("[a-z][a-z0-9-]{0,60}", conf["package"])
        and conf["actions"] == sorted(set(conf["actions"]))
        and conf["action"] in conf["actions"]
        and all(re.fullmatch("[a-z][a-z0-9_]{0,60}", a) for a in conf["actions"]),
        "invalid_service",
    )
    if "ra" in conf:
        ra = conf["ra"]
        fields(ra, "url token_env agent owner", "session")
        oic.valid_origin(ra["url"])
        label(ra["agent"])
        label(ra["owner"])
        if "session" in ra:
            label(ra["session"])
    policies = conf.get("supervision", {})
    require(type(policies) is dict, "invalid_supervision")
    for version, policy in policies.items():
        fields(policy, "interval_seconds failures on_failure", "run_timeout_seconds")
        require(version in conf["probes"] and policy["on_failure"] in ("pause", "rollback"),
                "invalid_supervision")
        for name, minimum, maximum in [("interval_seconds", 5, 86400), ("failures", 2, 20),
                                       ("run_timeout_seconds", 10, 3600)]:
            if name == "run_timeout_seconds" and "ra" not in conf:
                require(name not in policy, "invalid_supervision")
                continue
            value = policy.get(name)
            require(type(value) is int and minimum <= value <= maximum, "invalid_supervision")
        require(not conf.get("ra", {}).get("session"), "dedicated_verification_required")
    return conf


def scope(conf):
    # Per-version fields are frozen separately in the reviewed row.
    # Adding a future release must not invalidate the installed baseline.
    site = {k: v for k, v in conf.items() if k not in ("probes", "also_publish", "supervision")}
    return digest({"approval_scope": 2, "site": site})


def bound(row, conf, *, publish=True):
    require(scope(conf) == row["scope"], "site_changed")
    if publish:
        targets = conf.get("also_publish", {}).get(row["proposal"]["version"], [])
        require(targets == row["also_publish"], "site_changed")


def journal(db, row, event, **detail):
    row["history"].append(dict(time=now(), event=event, **detail))
    db.put("iteration", row["key"], row)


def device_check(db, slot, row, conf, proof, record):
    """An operator observation from an independently paired channel.

    It cannot authorize a target, complete a Run or change the primary slot.
    Never accept the device's own description of a release as its approval.
    """
    require(slot.get("current") == row["key"] and not slot.get("pending")
            and row["status"] == "active", "not_current")
    if record:
        require(isinstance(proof, (str, bytes)) and 0 < len(proof) <= 65536,
                "invalid_measurement")
        try:
            measured = loads(proof)
        except (ValueError, RecursionError):
            raise Refusal("invalid_measurement") from None
        require(type(measured) is dict, "invalid_measurement")
        device = label(measured.get("device"))
    else:
        device = label(proof)
    target = next((t for t in row["also_publish"] if t.get("device") == device), None)
    require(target is not None, "device_not_approved")
    p, events = row["proposal"], row["history"]
    manifest = dict(name=p["package"], version=p["version"], publisher=row["publisher"],
                    platform=target["platform"], arch=target["arch"])
    require(any(e["event"] == "approved" and e["fingerprint"] == row["fingerprint"]
                for e in events), "approval_required")
    require(any(e["event"] == "registry_verified" and manifest in e["also_published"]
                for e in events), "device_release_unverified")
    generation = slot["generation"]
    opened = next((e for e in events if e["event"] == "device_check_opened"
                   and e["device"] == device and e["generation"] == generation), None)
    if not opened:
        require(not record, "device_check_required")
        journal(db, row, "device_check_opened", actor="@local", device=device,
                generation=generation, check_id=secrets.token_hex(16))
        opened = events[-1]
    sha = p["sha256"]
    plan = dict(
        check_id=opened["check_id"], request=row["key"], fingerprint=row["fingerprint"],
        device=device, platform=target["platform"], arch=target["arch"],
        registry=dist.target(conf, [row])["registry_releases"][sha],
        source=row["url"], sha256=sha, package=p["package"], version=p["version"],
        action=p["action"], input=target["probe"]["input"],
    )
    if not record:
        return plan
    expected = dict(plan, result=target["probe"]["expected"])
    try:
        require(compact(measured) == compact(expected), "measurement_mismatch")
    except (ValueError, RecursionError):
        raise Refusal("invalid_measurement") from None
    prior = next((e for e in events if e["event"] == "operator_device_receipt"
                  and e["measurement"]["check_id"] == opened["check_id"]), None)
    if prior:
        require(prior["receipt_sha256"] == digest(measured), "measurement_conflict")
        return prior
    journal(db, row, "operator_device_receipt", actor="@local", generation=generation,
            measurement=measured, receipt_sha256=digest(measured))
    return events[-1]


def receipt(db, lane, key):
    """Optional read-only lab projection. The authoritative journal stays private."""
    row = db.get("iteration", key, False)
    if not row:
        return
    slot = db.get("iteration_slot", lane, False) or {}
    p = row["proposal"]
    current = slot.get("current") == key and not slot.get("pending")
    # Auxiliary operator checks remain in the private audit log. The lab
    # projection describes only the primary deployment and its RA member.
    latest = next(e for e in reversed(row["history"]) if e["event"] not in
                  ("device_check_opened", "operator_device_receipt"))
    state = row["status"]
    if state in ("active", "awaiting_run", "revoked") and not current:
        state = "transition" if slot.get("current") == key else "superseded"
    doc = dict(
        request_id=p["request_id"],
        package=p["package"],
        version=p["version"],
        sha256=p["sha256"],
        state=state,
        last_event=latest["event"],
        recorded_at=latest["time"],
        current=current,
    )
    if (current and state == "awaiting_run" and slot.get("granted")
            and row.get("watch", {}).get("phase", "disarmed") == "disarmed"):
        doc.update(
            tool=p["package"] + "_" + p["action"], verify_input=row["probe"]["input"]
        )
    if row.get("watch"):
        watch = row["watch"]
        doc["supervision"] = {k: watch[k] for k in (
            "phase", "checked_at", "failures", "reason") if k in watch}
    directory = db.path / "receipts" / lane
    directory.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        directory.chmod(0o755)
    tmp = tempfile.NamedTemporaryFile(dir=directory, delete=False)
    try:
        with tmp:
            tmp.write(compact(doc).encode())
            tmp.flush()
            os.fsync(tmp.fileno())
        if os.name != "nt":
            os.chmod(tmp.name, 0o444)
        os.replace(tmp.name, directory / ("request-" + p["request_id"] + ".json"))
    finally:
        if os.path.exists(tmp.name):
            os.unlink(tmp.name)


def record_calls(db, row, config):
    # Keep received OIS call/plan IDs and the verified version. Never write
    # arguments, tokens or unrestricted tool output to the execution log.
    def record(service, action, call_id, result):
        if action in ("list_apps", "get_host"):
            return
        item = dict(service=service, action=action, call_id=call_id)
        if service == "oic-" + config["target"]["host"]:
            item.update({k: result[k] for k in ("plan_id", "sha256") if result.get(k)})
        journal(db, row, "ois_receipt", **item)

    for key in ("registry", "target"):
        config[key]["_receipt"] = record


def review(db, key, lane, cfg, slot, request_id):
    proposal, size = dist.intake(db, cfg, request_id)
    probe = cfg["probes"].get(proposal["version"])
    require(probe, "operator_probe_required")
    fields(probe, "input expected")
    require(
        type(probe["input"]) is dict and type(probe["expected"]) is dict,
        "invalid_probe",
    )
    old = db.get("iteration", key, False)
    if old:
        require(
            compact(old["proposal"]) == compact(proposal) and compact(old["probe"]) == compact(probe),
            "request_conflict"
        )
        bound(old, cfg)
        return old
    current = slot.get("current")
    row = dict(
        key=key,
        lane=lane,
        owner=cfg["owner"],
        proposal=proposal,
        probe=probe,
        bytes=size,
        scope=scope(cfg),
        previous=current,
        stopped=slot.get("stopped"),
        generation=slot.get("generation", 0),
        target={
            k: cfg["target"][k]
            for k in ("url", "host", "channel", "instance", "ois_id")
        },
        consumer={k: v for k, v in cfg.get("ra", {}).items() if k != "token_env"},
        publisher=cfg["registry"]["publisher"],
        also_publish=cfg.get("also_publish", {}).get(proposal["version"], []),
        url=cfg["registry"]["artifact_origin"] + "/" + proposal["sha256"] + ".zip",
    )
    policy = cfg.get("supervision", {}).get(proposal["version"])
    if policy:
        require(len(compact(probe).encode()) <= 32768, "probe_too_large")
        row["supervision"] = policy
    row.update(fingerprint=digest(row), status="pending", history=[])
    journal(db, row, "received")
    return row


def connection_check(conf):
    registry, target = conf["registry"], conf["target"]
    keys = [
        registry["token_env"],
        registry["read_token_env"],
        target["token_env"],
        target["consumer_token_env"],
    ]
    if "ra" in conf:
        keys.append(conf["ra"]["token_env"])
    require(all(k.upper() != "LOOM_DEVOPS_DATABASE_URL" for k in keys), "invalid_token_env")
    values = {os.environ.get(key) for key in keys}
    require(len(values) == len(keys) and all(values), "separate_credentials_required")


def set_state(db, slot, row, status, event, **detail):
    row["status"] = status
    with db.atomic():
        db.put("iteration_slot", row["lane"], slot)
        journal(db, row, event, **detail)


def activate(db, slot, row, conf, previous):
    stopped = db.get("iteration", row["stopped"]) if row.get("stopped") else None
    existing = previous or stopped
    if row["status"] == "approved":
        set_state(db, slot, row, "publishing", "publication_started")
    if row["status"] == "publishing":
        publication = dist.publish(db, conf, row)
        extras = [dist.publish(db, {**conf, "platform": item["platform"], "arch": item["arch"]}, row)
                  for item in row["also_publish"]]
        set_state(db, slot, row, "published", "registry_verified", release=publication, also_published=extras)
    if row["status"] == "published":
        t = dist.target(conf, [row])
        dist.verify_host(t, conf)
        # Do not take over an installation from outside this lane.
        if previous:
            previous_t = dist.target(conf, [previous])
            oic.reconcile(
                previous_t, "probe", conf["package"], previous["proposal"]["sha256"]
            )
        elif stopped:
            view = oic.invoke(t, "inspect_app", name=conf["package"])
            require(
                view["sha256"] == stopped["proposal"]["sha256"]
                and not any(i["ready"] or i["autostart"] for i in view["instances"]),
                "target_occupied",
            )
        else:
            require(
                not any(
                    item["name"] == conf["package"]
                    for item in oic.invoke(t, "list_apps")["apps"]
                ),
                "target_occupied",
            )
        set_state(db, slot, row, "installing", "target_checked")
    if row["status"] == "installing":
        t = dist.target(conf, [row] + ([existing] if existing else []))
        dist.verify_host(t, conf)
        p = row["proposal"]
        oic.reconcile(t, "apply", p["package"], p["sha256"])
        set_state(db, slot, row, "probing", "installed_and_published")
    if row["status"] == "probing":
        t = dist.target(conf, [row])
        oic.reconcile(t, "probe", conf["package"], row["proposal"]["sha256"])
        try:
            observed = dist.probe(t, row)
        except Refusal as error:
            if error.code != "probe_mismatch":
                raise
            set_state(db, slot, row, "rolling_back", "probe_mismatch")
            return rollback(db, slot, row, conf, previous)
        set_state(
            db,
            slot,
            row,
            "verified",
            "business_probe_verified",
            result_digest=digest(observed),
        )
    if row["status"] == "verified":
        if "ra" in conf:
            from providers.ra import grant

            oic.reconcile(
                dist.target(conf, [row]),
                "probe",
                conf["package"],
                row["proposal"]["sha256"],
            )
            grant(db, slot, row, conf, journal)
        slot.update(
            current=row["key"], pending=None, generation=slot.get("generation", 0) + 1
        )
        slot.pop("stopped", None)
        row["activated_at"] = now()
        set_state(
            db, slot, row, "awaiting_run" if "ra" in conf else "active", "activated"
        )


def rollback(db, slot, row, conf, previous):
    require(row["status"] == "rolling_back", "not_rolling_back")
    if "ra" in conf and row.get("grant_intent"):
        # A newly acquired right belongs to this release. Never carry it
        # backwards, even if the PATCH response was lost before activation.
        from providers.ra import revoke

        intent = row["grant_intent"]
        slot.update(member=intent["member"], toolset=intent["toolset"])
        revoke(slot, conf)
        journal(db, row, "new_grant_removed")
    if previous:
        t = dist.target(conf, [previous, row])
        dist.verify_host(t, conf)
        oic.reconcile(t, "apply", conf["package"], previous["proposal"]["sha256"])
        observed = dist.probe(t, previous)
        if "ra" in conf:
            from providers.ra import restore

            restored = restore(slot, previous, conf)
            journal(db, row, "ra_catalog_restored", request=previous["key"], **restored)
        journal(
            db,
            row,
            "rollback_verified",
            request=previous["key"],
            result_digest=digest(observed),
        )
        previous["activated_at"] = now()
        if "ra" in conf:
            previous["status"] = "awaiting_run" if slot.get("granted") else "revoked"
        journal(db, previous, "restored", request=row["key"])
    else:
        t = dist.target(conf, [row])
        dist.verify_host(t, conf)
        if any(
            v["name"] == conf["package"] for v in oic.invoke(t, "list_apps")["apps"]
        ):
            oic.reconcile(t, "stop", conf["package"], row["proposal"]["sha256"])
            slot["stopped"] = row["key"]
    slot.update(
        current=row["previous"], pending=None, generation=slot.get("generation", 0) + 1
    )
    set_state(
        db, slot, row, "rolled_back" if previous else "stopped", "rollback_complete"
    )


def execute(db, verb, lane, request_id, proof=None, *, automatic=False):
    require(re.fullmatch("[a-z0-9][a-z0-9_-]{0,62}", request_id), "invalid_request_id")
    key = label(lane) + "/" + request_id
    slot = db.get("iteration_slot", lane, False) or {}
    row = db.get("iteration", key, False)
    if verb == "status":
        require(row, "not_found")
        return dict(request=row, slot=slot)
    if verb == "source":
        require(row, "not_found")
        return dist.entries(dist.approved_blob(db, row), row["proposal"])
    if verb == "disarm":
        require(row and row.get("watch") and proof == row["fingerprint"], "wrong_fingerprint")
        if row["watch"]["phase"] != "disarmed":
            row["watch"]["phase"] = "disarmed"
            journal(db, row, "disarmed", actor="@local")
        return row
    config = settings(db, lane)
    if verb == "review":
        return review(db, key, lane, config, slot, request_id)
    require(row, "not_found")
    # Rejecting a pending plan and revoking an existing member never publish.
    # Keep the site, owner, target and RA identity bound for both actions.
    bound(row, config, publish=verb not in ("reject", "revoke"))
    if verb in ("device-check", "record-device"):
        return device_check(db, slot, row, config, proof, verb == "record-device")
    if verb in ("approve", "schedule", "reject"):
        require(proof == row["fingerprint"], "wrong_fingerprint")
        if verb == "reject":
            require(
                row["status"] in ("pending", "approved", "rejected"), "already_started"
            )
            if row["status"] != "rejected":
                if slot.get("pending") == key:
                    slot["pending"] = None
                if row.get("watch"):
                    row["watch"]["phase"] = "disarmed"
                set_state(db, slot, row, "rejected", "rejected", actor="@local")
        elif row["status"] == "pending":
            require(
                not slot.get("pending")
                and slot.get("current") == row["previous"]
                and slot.get("generation", 0) == row["generation"],
                "stale_review",
            )
            require(
                compact(config["probes"].get(row["proposal"]["version"])) == compact(row["probe"]),
                "probe_changed",
            )
            dist.approved_blob(db, row)
            if verb == "schedule":
                require(row.get("supervision") and row["supervision"] ==
                        config.get("supervision", {}).get(row["proposal"]["version"]),
                        "supervision_not_approved")
                if slot.get("current"):
                    prior = db.get("iteration", slot["current"])
                    require(prior["status"] == "active", "unverified_baseline")
                row["watch"] = dict(phase="queued", failures=0, due=now(),
                                    generation=row["generation"], approval=proof)
            slot["pending"] = key
            set_state(
                db, slot, row, "approved", "approved", actor="@local", fingerprint=proof,
                scheduled=verb == "schedule"
            )
        else:
            require(row["status"] != "rejected", "rejected")
            require(verb != "schedule" or row.get("watch"), "already_manual")
        return row
    if (not automatic and verb in ("run", "verify", "rollback") and row.get("watch")
            and row["watch"]["phase"] not in ("disarmed", "finished")):
        raise Refusal("disarm_first")
    if verb == "run" and row["status"] in (
        "rolled_back",
        "stopped",
        "active",
        "awaiting_run",
        "revoked",
    ):
        return row
    if verb == "rollback" and row["status"] in ("rolled_back", "stopped"):
        return row
    if verb == "revoke" and row["status"] == "revoked":
        return row
    previous = db.get("iteration", row["previous"]) if row["previous"] else None
    if previous and verb in ("run", "rollback"):
        bound(previous, config, publish=False)
    if verb == "run":
        require(slot.get("pending") == key, "approval_required")
        if row["status"] != "rolling_back":
            require(
                compact(row["probe"]) == compact(config["probes"].get(row["proposal"]["version"])),
                "probe_changed",
            )
    elif verb == "rollback":
        require(proof == row["fingerprint"], "wrong_fingerprint")
        require(
            (slot.get("current") == key and not slot.get("pending"))
            or (
                slot.get("pending") == key
                and row["status"]
                in ("installing", "probing", "verified", "rolling_back")
            ),
            "not_current",
        )
        slot["pending"] = key
        set_state(db, slot, row, "rolling_back", "rollback_requested",
                  actor="@supervisor" if automatic else "@local")
    elif verb in ("revoke", "verify"):
        require(
            "ra" in config and slot.get("current") == key and not slot.get("pending"),
            "not_current",
        )
    else:
        raise Refusal("unknown_iteration_command")
    try:
        if verb in ("revoke", "verify"):
            from providers import ra

            if verb == "revoke":
                if row.get("watch"):
                    row["watch"]["phase"] = "disarmed"
                    journal(db, row, "disarmed", actor="@local")
                ra.revoke(slot, config)
                set_state(
                    db, slot, row, "revoked", "agent_access_revoked", actor="@local"
                )
            else:
                require(
                    row["status"] in ("awaiting_run", "active") and proof,
                    "not_awaiting_run",
                )
                evidence = ra.verify(row, slot, config, label(proof))
                if evidence not in row.get("runs", []):
                    row.setdefault("runs", []).append(evidence)
                    set_state(
                        db, slot, row, "active", "consumer_run_verified", **evidence
                    )
        else:
            connection_check(config)
            record_calls(db, row, config)
            if row["status"] == "rolling_back":
                rollback(db, slot, row, config, previous)
            else:
                activate(db, slot, row, config, previous)
    except Refusal as exc:
        journal(db, row, "paused", reason=exc.code)
        raise
    return row


def command(db, args):
    require(3 <= len(args) <= 4, "use_iteration_verb_lane_request_and_optional_proof")
    try:
        with db.leader():
            lane = label(args[1])
            require(
                re.fullmatch("[a-z0-9][a-z0-9_-]{0,62}", args[2]), "invalid_request_id"
            )
            key = lane + "/" + args[2]
            before = db.get("iteration_slot", lane, False) or {}
            try:
                return execute(db, *args)
            finally:
                if args[0] not in ("device-check", "record-device"):
                    after = db.get("iteration_slot", lane, False) or {}
                    for ref in {key, before.get("current"), after.get("current")} - {None}:
                        receipt(db, lane, ref)
    except (ValueError, OSError, zipfile.BadZipFile, TypeError, KeyError, RuntimeError):
        raise Refusal("invalid_iteration_input_or_storage") from None
