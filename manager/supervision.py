"""Drive only exact, operator-scheduled releases at a single site."""

import sqlite3
import zipfile

from manager import iteration as it
from manager.state import now
from providers import distribution as dist, oic, ra
from sdk.contract import Refusal, compact, digest, label, require


def move(db, row, phase, event, **details):
    row["watch"].update(phase=phase)
    it.journal(db, row, event, actor="@supervisor", **details)


def pause(db, row, reason):
    row["watch"]["reason"] = reason
    move(db, row, "paused", "supervision_paused", reason=reason)


def check_target(row, slot, conf):
    """Recheck read-only boundaries before a Run and every recurring probe."""
    target = dist.target(conf, [row])
    dist.verify_host(target, conf)
    oic.reconcile(target, "probe", conf["package"], row["proposal"]["sha256"])
    if "ra" in conf:
        ra.check_consumer(slot, conf)
    return target


def verify(db, row, slot, conf):
    watch = row["watch"]
    proof = watch["proof"]
    require(now() <= watch["deadline"], "verification_timeout")
    run = ra.api(conf, "runs/" + proof["run_id"])
    require(
        run["id"] == proof["run_id"]
        and run["agent_id"] == conf["ra"]["agent"]
        and run["session_id"] == proof["session_id"]
        and run["delivery_id"] == proof["delivery_id"]
        and run["input"]["id"] == proof["event_id"],
        "different_verification_run",
    )
    if run["status"] in ("queued", "running", "waiting", "waiting_delivery"):
        watch["due"] = now() + 2000
        db.put("iteration", row["key"], row)
        return
    require(run["status"] == "completed", "verification_failed")
    # Use the manual path's full Run, grant, OI identity and business assertions.
    row = it.execute(
        db,
        "verify",
        row["lane"],
        row["proposal"]["request_id"],
        proof["run_id"],
        automatic=True,
    )
    monitor(db, row)


def monitor(db, row):
    row["watch"].update(
        failures=0, due=now() + 1000 * row["supervision"]["interval_seconds"]
    )
    move(db, row, "monitoring", "monitoring_started")


def baseline(db, row, conf):
    previous = db.get("iteration", row["previous"])
    require(previous["status"] == "active", "unverified_baseline")
    it.bound(previous, conf, publish=False)
    require(
        compact(previous["probe"])
        == compact(conf["probes"].get(previous["proposal"]["version"])),
        "rollback_probe_changed",
    )
    dist.approved_blob(db, previous)
    return previous


def observe(db, row, slot, conf):
    target = check_target(row, slot, conf)
    watch, policy = row["watch"], row["supervision"]

    # Keep one observation per lane, not an ever-growing per-tick event list.
    def remember(service, action, call_id, result):
        watch.update(call_id=label(call_id), result_digest=digest(result))

    target["_receipt"] = remember
    try:
        dist.probe(target, row)
    except Refusal as exc:
        if exc.code != "probe_mismatch":
            raise
        watch["failures"] += 1
    else:
        watch["failures"] = 0
    watch.update(checked_at=now(), due=now() + 1000 * policy["interval_seconds"])
    db.put("iteration", row["key"], row)
    if watch["failures"] < policy["failures"]:
        return
    require(policy["on_failure"] == "rollback" and row["previous"], "regression")
    baseline(db, row, conf)
    # The pre-change check detects a new operator edit during the last probe.
    require(it.settings(db, row["lane"]) == conf, "site_changed")
    move(
        db,
        row,
        "in_flight",
        "regression_detected",
        failures=watch["failures"],
        call_id=watch["call_id"],
        result_digest=watch["result_digest"],
    )
    it.execute(
        db,
        "rollback",
        row["lane"],
        row["proposal"]["request_id"],
        row["fingerprint"],
        automatic=True,
    )
    finish_rollback(db, row)


def finish_rollback(db, row):
    row = db.get("iteration", row["key"])
    move(db, row, "finished", "supervision_ended", state=row["status"])
    if row["previous"]:
        # Never revive a paused or disarmed mandate. An earlier supervised
        # release receives one fresh consumer proof for this generation.
        prior = db.get("iteration", row["previous"])
        watch = prior.get("watch", {})
        if watch.get("phase") == "monitoring" and prior["status"] in (
            "active",
            "awaiting_run",
        ):
            for name in ("proof", "checked_at", "call_id", "result_digest", "deadline"):
                watch.pop(name, None)
            watch.update(
                generation=db.get("iteration_slot", row["lane"])["generation"],
                due=now(),
                failures=0,
            )
            move(db, prior, "restored", "supervision_restored")


def advance(db, row, slot):
    w = row["watch"]
    # The same exclusive lock protects operator changes. Seeing a claim under
    # that lock means a previous process exited during a possible mutation.
    require(w["phase"] != "in_flight", "outcome_unknown")
    conf = it.settings(db, row["lane"])
    it.bound(row, conf)
    version = row["proposal"]["version"]
    require(
        conf.get("supervision", {}).get(version) == row["supervision"]
        and compact(conf["probes"].get(version)) == compact(row["probe"]),
        "supervision_changed",
    )
    require(
        w["approval"] == row["fingerprint"]
        and any(
            e["event"] == "approved"
            and e.get("scheduled") is True
            and e["fingerprint"] == w["approval"]
            for e in row["history"]
        ),
        "approval_required",
    )
    require(w["generation"] == slot.get("generation", 0), "stale_generation")
    it.connection_check(conf)
    if w["phase"] == "queued":
        require(
            slot.get("pending") == row["key"]
            and slot.get("current") == row["previous"]
            and row["status"] == "approved",
            "stale_approval",
        )
        if row["previous"]:
            prior = baseline(db, row, conf)
            dist.probe(check_target(prior, slot, conf), prior)
        dist.approved_blob(db, row)
        require(it.settings(db, row["lane"]) == conf, "site_changed")
        move(db, row, "in_flight", "automatic_publication_claimed")
        row = it.execute(
            db, "run", row["lane"], row["proposal"]["request_id"], automatic=True
        )
        if row["status"] in ("rolled_back", "stopped"):
            return finish_rollback(db, row)
        slot = db.get("iteration_slot", row["lane"])
        w = row["watch"]
        w["generation"] = slot["generation"]
    require(
        slot.get("current") == row["key"] and not slot.get("pending"), "not_current"
    )
    if w["phase"] == "monitoring":
        require(row["status"] == "active", "not_active")
        return observe(db, row, slot, conf)
    if w["phase"] == "verifying":
        require(row["status"] == "awaiting_run", "not_awaiting_run")
        return verify(db, row, slot, conf)
    if row["status"] == "active":
        return monitor(db, row)
    require(row["status"] == "awaiting_run", "not_awaiting_run")
    check_target(row, slot, conf)
    require(it.settings(db, row["lane"]) == conf, "site_changed")
    move(db, row, "in_flight", "consumer_check_claimed", generation=w["generation"])
    w["proof"] = ra.start_check(row, slot, conf)
    w.update(
        due=now(), deadline=now() + 1000 * row["supervision"]["run_timeout_seconds"]
    )
    move(db, row, "verifying", "consumer_check_started", **w["proof"])


def tick(db):
    """Bounded work per slot. Restarted schedulers poll an existing Run only."""
    results = []
    for lane in db.all("iteration_slot"):
        with db.leader():
            slot = db.get("iteration_slot", lane)
            key = slot.get("pending") or slot.get("current")
            if not key:
                continue
            row = db.get("iteration", key)
            watch = row.get("watch")
            if (
                not watch
                or watch["phase"] in ("paused", "disarmed", "finished")
                or watch["due"] > now()
            ):
                continue
            try:
                advance(db, row, slot)
            except (
                Refusal,
                OSError,
                ValueError,
                KeyError,
                TypeError,
                AttributeError,
                IndexError,
                RuntimeError,
                sqlite3.Error,
                zipfile.BadZipFile,
            ) as error:
                # Do not retry an attempted change after a lost response.
                pause(
                    db,
                    db.get("iteration", key),
                    getattr(error, "code", "observation_failed"),
                )
            current = db.get("iteration_slot", lane).get("current")
            for ref in {key, slot.get("current"), current} - {None}:
                it.receipt(db, lane, ref)
            final = db.get("iteration", key)["watch"]
            results.append(
                dict(request=key, phase=final["phase"], reason=final.get("reason"))
            )
    return results
