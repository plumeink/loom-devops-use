"""Derive a release that changes only selected components."""

from copy import deepcopy

from sdk.contract import Refusal, label, require


def selected_sequence(spec, components):
    """Return the release order restricted to an explicitly selected subset."""
    sequence = spec.get("sequence") if isinstance(spec, dict) else None
    require(isinstance(sequence, list) and sequence, "topology_change_requires_handoff")
    if not components:
        return list(sequence)
    require(isinstance(components, list) and components, "invalid_components")
    for name in components:
        label(name)
    require(len(set(components)) == len(components), "duplicate_component")
    unknown = sorted(set(components) - set(sequence))
    require(not unknown, "unknown_component", components=unknown)
    selected = set(components)
    return [name for name in sequence if name in selected]


def selected_artifacts(spec, sequence):
    """Return the artifact keys affected by a release-order unit sequence."""
    if "compose" in spec:
        return set(sequence)
    units = spec.get("document", {}).get("units")
    require(isinstance(units, dict), "topology_change_requires_handoff")
    artifacts = set()
    for name in sequence:
        unit = units.get(name)
        require(isinstance(unit, dict), "unknown_component", components=[name])
        artifacts.add(unit.get("artifact"))
    return artifacts


def merge_release_artifacts(previous, candidate, sequence):
    """Combine selected build outputs with immutable peer artifacts."""
    inherited = previous.get("artifacts")
    require(isinstance(inherited, dict), "partial_update_requires_full_publish")
    expected = selected_artifacts(candidate["spec"], candidate["spec"]["sequence"])
    require(
        set(inherited) == expected and set(candidate.get("artifacts", {})) <= expected,
        "partial_update_requires_full_publish",
    )
    selected = selected_artifacts(candidate["spec"], sequence)
    selected_names = set(sequence)
    peers = [name for name in candidate["spec"]["sequence"] if name not in selected_names]
    shared = selected & selected_artifacts(candidate["spec"], peers)
    for name in sorted(shared):
        require(
            candidate.get("artifacts", {}).get(name) == inherited.get(name),
            "partial_update_requires_full_publish",
            artifact=name,
        )
    return dict(inherited, **candidate.get("artifacts", {}))


def _without(mapping, *keys):
    return {key: value for key, value in mapping.items() if key not in keys}


def _compose_release(previous, candidate, sequence, selected):
    old_spec = previous["spec"]
    new_spec = candidate["spec"]
    old_roll = old_spec.get("compose")
    new_roll = new_spec.get("compose")
    require(isinstance(old_roll, dict) and isinstance(new_roll, dict),
            "topology_change_requires_handoff")
    require(_without(old_roll, "steps") == _without(new_roll, "steps"),
            "partial_update_requires_full_publish")
    old_steps = {step.get("service"): step for step in old_roll.get("steps", [])}
    new_steps = {step.get("service"): step for step in new_roll.get("steps", [])}
    require(set(old_steps) == set(new_steps) == set(sequence),
            "topology_change_requires_handoff")
    merged = []
    for name in sequence:
        old_step = old_steps[name]
        new_step = new_steps[name]
        require(isinstance(old_step, dict) and isinstance(new_step, dict),
                "topology_change_requires_handoff")
        require(_without(old_step, "image") == _without(new_step, "image"),
                "partial_update_requires_full_publish")
        merged.append(dict(new_step, image=old_step.get("image"))
                     if name not in selected else dict(new_step))
    return dict(new_roll, steps=merged)


def _manifest_release(previous, candidate, sequence, selected):
    old_spec = previous["spec"]
    new_spec = candidate["spec"]
    old_doc = old_spec.get("document")
    new_doc = new_spec.get("document")
    require(isinstance(old_doc, dict) and isinstance(new_doc, dict),
            "topology_change_requires_handoff")
    old_units = old_doc.get("units")
    new_units = new_doc.get("units")
    old_artifacts = old_doc.get("artifacts")
    new_artifacts = new_doc.get("artifacts")
    require(isinstance(old_units, dict) and isinstance(new_units, dict)
            and isinstance(old_artifacts, dict) and isinstance(new_artifacts, dict),
            "topology_change_requires_handoff")
    require(old_units == new_units, "partial_update_requires_full_publish")
    require(set(old_artifacts) == set(new_artifacts),
            "topology_change_requires_handoff")
    for name, old_artifact in old_artifacts.items():
        new_artifact = new_artifacts[name]
        require(isinstance(old_artifact, dict) and isinstance(new_artifact, dict),
                "topology_change_requires_handoff")
        require(_without(old_artifact, "version") == _without(new_artifact, "version"),
                "partial_update_requires_full_publish")
    for name, artifact in new_artifacts.items():
        users = [unit for unit, spec in new_units.items()
                 if isinstance(spec, dict) and spec.get("artifact") == name]
        shared = any(unit in selected for unit in users) and any(
            unit not in selected for unit in users
        )
        if shared and old_artifacts[name].get("version") != artifact.get("version"):
            raise Refusal("partial_update_requires_full_publish", artifact=name)
    require(_without(old_doc, "artifacts", "units")
            == _without(new_doc, "artifacts", "units"),
            "partial_update_requires_full_publish")
    selected_names = {
        new_units[name]["artifact"] for name in sequence if name in selected
    }
    merged_artifacts = deepcopy(new_artifacts)
    for name, artifact in merged_artifacts.items():
        if name not in selected_names:
            artifact["version"] = old_artifacts[name].get("version")
    return dict(deepcopy(new_doc), artifacts=merged_artifacts, units=deepcopy(new_units))


def partial_release(previous, candidate, components):
    """Build a derived release whose unselected units keep their old digests."""
    require(isinstance(previous, dict) and isinstance(candidate, dict),
            "partial_update_requires_full_publish")
    require(previous.get("project") == candidate.get("project")
            and previous.get("source") == candidate.get("source"),
            "partial_update_requires_full_publish")
    full_sequence = candidate.get("spec", {}).get("sequence")
    sequence = selected_sequence(candidate.get("spec"), components)
    require(previous.get("spec", {}).get("sequence") == full_sequence,
            "topology_change_requires_handoff")
    selected = set(components)
    hybrid = deepcopy(candidate)
    if "compose" in candidate["spec"]:
        hybrid["spec"]["compose"] = _compose_release(
            previous, candidate, full_sequence, selected
        )
    else:
        hybrid["spec"]["document"] = _manifest_release(
            previous, candidate, full_sequence, selected
        )
    hybrid["selection"] = dict(
        components=list(sequence),
        base_release_id=previous.get("release_id"),
    )
    return hybrid
