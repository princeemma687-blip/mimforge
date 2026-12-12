"""Delivery orchestration (2026-11-26 surfacing pass): the risk
sign-off gate, the checked code generation, the signed package
export, the author key store, and the Firebase config / Firestore
REST backend that plugs into the sync seam.

The REST backend is exercised through a fake opener, so the wire
format, the value encoding, and the error wording are all tested
without a network -- and the API key is asserted absent from every
error message and from the request address.
"""

from __future__ import annotations

import io
import json
import urllib.error

import pytest

from mimforge import delivery, risk, signing
from mimforge.design import GantryParameters
from mimforge.firebase_sync import (
    FirebaseConfig,
    FirestoreRestBackend,
    find_env_file,
    load_firebase_config,
    parse_env_text,
)
from mimforge.sync import MetadataSync, SyncConfig, SyncError
from mimforge.templates import load_template_data


@pytest.fixture(scope="module")
def template_data():
    return load_template_data("pendulum")


# ------------------------------------------------------------- assessment


def test_build_assessment_merges_platform_and_template_hazards(template_data):
    assessment = delivery.build_assessment(template_data)
    assert assessment.practical_id == template_data["practical"]["id"]
    assert assessment.platform_id == "bench_gantry"
    # 4 platform base hazards + the template's own declared hazards.
    template_hazards = template_data["practical"]["hazard_profile"]["hazards"]
    assert len(assessment.hazards) == 4 + len(template_hazards)
    assert not assessment.signed


def test_assessment_dict_round_trip_keeps_the_signoff(template_data):
    assessment = delivery.build_assessment(template_data)
    risk.sign(assessment, "Mrs A. Teacher")
    restored = delivery.assessment_from_dict(
        delivery.assessment_to_dict(assessment)
    )
    assert restored.signed
    assert restored.signed_by == "Mrs A. Teacher"
    assert [h.id for h in restored.hazards] == [
        h.id for h in assessment.hazards
    ]


# ------------------------------------------------------------------ code


def test_generated_code_passes_the_allowlist(template_data):
    bundle = delivery.generate_checked_code(
        template_data, GantryParameters()
    )
    assert bundle.passed
    assert "kernel.execute" in bundle.controller
    assert "ControlPanel" in bundle.control_panel


def test_generated_code_failure_raises_with_violations(template_data):
    """A template whose text breaks out of its comment (a newline in
    a step title injects a line of code) must be caught by the
    allow-list check and refused, never handed over. The injected
    line breaks the generated module's structure, so the refusal
    arrives as a failed check -- the code is refused either way."""
    poisoned = json.loads(json.dumps(template_data))
    poisoned["steps"][0]["title"] = "Set up\nimport os"
    with pytest.raises(delivery.DeliveryError) as excinfo:
        delivery.generate_checked_code(poisoned, GantryParameters())
    assert "failed its safety check" in str(excinfo.value)


def test_generate_checked_code_refuses_wrong_parameter_type(template_data):
    """D5 (function sweep, 2026-12-11): passing a dict (or None, or
    a list) where the design parameters belong used to raise the
    cryptic ``TypeError: asdict() should be called on dataclass
    instances`` from three calls down. It must be a plain
    DeliveryError naming the expected type instead."""
    for wrong in ({}, None, [], "pendulum"):
        with pytest.raises(delivery.DeliveryError) as excinfo:
            delivery.generate_checked_code(template_data, wrong)
        message = str(excinfo.value)
        assert "GantryParameters" in message
        assert "asdict" not in message


def test_design_parameters_refuses_wrong_parameter_type():
    """D5: the same plain refusal at the design-parameters dump
    itself, which every other delivery caller shares."""
    for wrong in ({}, None, 42):
        with pytest.raises(delivery.DeliveryError) as excinfo:
            delivery.design_parameters(wrong)
        assert "GantryParameters" in str(excinfo.value)


# --------------------------------------------------------------- package


def test_export_gate_refuses_until_a_teacher_signs(template_data, tmp_path):
    assessment = delivery.build_assessment(template_data)
    bundle = delivery.generate_checked_code(
        template_data, GantryParameters()
    )
    files = delivery.package_files(
        project_id="p1",
        project_title="Demo",
        template_name="pendulum",
        template_data=template_data,
        draft=None,
        lesson=None,
        assessment=assessment,
        params=GantryParameters(),
        code=bundle,
    )
    private_pem, public_pem = signing.generate_keypair()
    with pytest.raises(risk.ExportBlocked):
        delivery.export_signed_package(
            files, assessment, tmp_path / "pkg.tmachine", private_pem
        )
    assert not (tmp_path / "pkg.tmachine").exists()

    risk.sign(assessment, "Mrs A. Teacher")
    # The package contents are assembled at export time (as the
    # shell does), so the sealed assessment inside carries the
    # sign-off it was exported under.
    files = delivery.package_files(
        project_id="p1",
        project_title="Demo",
        template_name="pendulum",
        template_data=template_data,
        draft=None,
        lesson=None,
        assessment=assessment,
        params=GantryParameters(),
        code=bundle,
    )
    out = delivery.export_signed_package(
        files, assessment, tmp_path / "pkg.tmachine", private_pem
    )
    manifest = signing.verify_package(out, public_pem)
    assert "controller.py" in manifest["files"]
    assert "control_panel.py" in manifest["files"]
    assert "risk_assessment.json" in manifest["files"]
    payload = signing.load_verified_package(out, public_pem)
    stored = json.loads(payload["risk_assessment.json"])
    assert stored["signed_by"] == "Mrs A. Teacher"


def test_exported_package_carries_the_itemised_bom(
    template_data, tmp_path
):
    """The exported package must carry the necessary materials in
    full: every tier's itemised lines inside bom.json, surviving
    the signing + verification path unchanged."""
    from mimforge.bom import (
        TIERS,
        PartsDB,
        generate_bom_for_template,
    )
    from mimforge.design import build_gantry

    assessment = delivery.build_assessment(template_data)
    risk.sign(assessment, "Mrs A. Teacher")
    bundle = delivery.generate_checked_code(
        template_data, GantryParameters()
    )
    files = delivery.package_files(
        project_id="p1",
        project_title="Demo",
        template_name="pendulum",
        template_data=template_data,
        draft=None,
        lesson=None,
        assessment=assessment,
        params=GantryParameters(),
        code=bundle,
    )
    assert "bom.json" in files
    private_pem, public_pem = signing.generate_keypair()
    out = delivery.export_signed_package(
        files, assessment, tmp_path / "pkg.tmachine", private_pem
    )
    manifest = signing.verify_package(out, public_pem)
    assert "bom.json" in manifest["files"]
    payload = signing.load_verified_package(out, public_pem)
    stored = json.loads(payload["bom.json"])
    # The package BOM is the whole machine the blueprint prices:
    # gantry + the template's apparatus at its quantities + the
    # robot teacher, through generate_bom_for_template.
    part_ids = build_gantry(GantryParameters()).part_ids
    db = PartsDB()
    assert set(stored) == set(TIERS)
    for tier in TIERS:
        expected = generate_bom_for_template(
            db, tier, part_ids, template_data, include_robot=True
        )
        tier_data = stored[tier]
        assert tier_data["total_ngn"] == expected.total_ngn
        assert len(tier_data["lines"]) == len(expected.lines)
        for stored_line, line in zip(
            tier_data["lines"], expected.lines
        ):
            assert stored_line["name"] == line.name
            assert stored_line["quantity"] == line.quantity
            assert stored_line["unit_price_ngn"] == line.unit_price_ngn
            assert stored_line["line_total_ngn"] == line.line_total_ngn
            assert stored_line["line_total_ngn"] == (
                stored_line["unit_price_ngn"] * stored_line["quantity"]
            )
    # A hard-number spot check: the shared fasteners kit, 1 x 5,000.
    fasteners = [
        line
        for line in stored["prototype"]["lines"]
        if line["part_id"] == "fasteners"
    ]
    assert len(fasteners) == 1
    assert fasteners[0]["line_total_ngn"] == 5000


def test_keypair_is_created_once_and_reused(tmp_path):
    first = delivery.load_or_create_keypair(tmp_path / "keys")
    second = delivery.load_or_create_keypair(tmp_path / "keys")
    assert first == second
    assert (tmp_path / "keys" / delivery.PRIVATE_KEY_NAME).is_file()
    assert (tmp_path / "keys" / delivery.PUBLIC_KEY_NAME).is_file()


# --------------------------------------------------------- firebase config


def test_parse_env_text_tolerates_comments_and_quotes():
    values = parse_env_text(
        "# a comment\n"
        "FIREBASE_PROJECT_ID=demo-project\n"
        'FIREBASE_API_KEY="key-123"\n'
        "\n"
        "OTHER = spaced \n"
    )
    assert values["FIREBASE_PROJECT_ID"] == "demo-project"
    assert values["FIREBASE_API_KEY"] == "key-123"
    assert values["OTHER"] == "spaced"


def test_load_config_requires_project_and_key(tmp_path):
    env_file = tmp_path / ".env.local"
    env_file.write_text("FIREBASE_PROJECT_ID=demo-project\n")
    assert load_firebase_config(env_file) is None  # no API key
    env_file.write_text(
        "FIREBASE_PROJECT_ID=demo-project\nFIREBASE_API_KEY=key-123\n"
    )
    config = load_firebase_config(env_file)
    assert config is not None
    assert config.project_id == "demo-project"
    assert load_firebase_config(tmp_path / "absent") is None


def test_find_env_file_honours_the_override(tmp_path, monkeypatch):
    env_file = tmp_path / "custom.env"
    env_file.write_text("FIREBASE_PROJECT_ID=x\nFIREBASE_API_KEY=y\n")
    monkeypatch.setenv("MIMFORGE_ENV_FILE", str(env_file))
    assert find_env_file() == env_file
    monkeypatch.setenv("MIMFORGE_ENV_FILE", str(tmp_path / "absent"))
    assert find_env_file() is None


# ------------------------------------------------------- firestore backend


class _FakeResponse:
    def __init__(self, status: int = 200, body: bytes = b"") -> None:
        self.status = status
        self._body = body

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _FakeFirestore:
    """A one-document-store stand-in for the Firestore REST API."""

    def __init__(self) -> None:
        self.documents: dict[str, dict] = {}
        self.requests = []

    def __call__(self, request):
        self.requests.append(request)
        url = request.full_url
        doc_key = url.split("/documents/", 1)[1]
        if request.get_method() == "PATCH":
            body = json.loads(request.data.decode("utf-8"))
            self.documents[doc_key] = body
            return _FakeResponse(200, json.dumps(body).encode())
        if doc_key not in self.documents:
            error = {"error": {"message": "Document not found"}}
            raise urllib.error.HTTPError(
                url, 404, "Not Found", {}, io.BytesIO(
                    json.dumps(error).encode()
                )
            )
        return _FakeResponse(
            200, json.dumps(self.documents[doc_key]).encode()
        )


def _config() -> FirebaseConfig:
    return FirebaseConfig(api_key="TESTKEY-12345", project_id="demo-project")


def test_firestore_backend_round_trips_through_the_sync_layer():
    store = _FakeFirestore()
    backend = FirestoreRestBackend(_config(), opener=store)
    sync = MetadataSync(
        SyncConfig(enabled=True, project_id="demo-project", backend=backend)
    )
    payload = {
        "title": "Demo",
        "count": 3,
        "ratio": 1.5,
        "flag": True,
        "nothing": None,
        "tags": ["a", "b"],
        "nested": {"x": "y"},
    }
    result = sync.push_metadata("projects", "p1", payload)
    assert result.status == "synced"
    pull_result, pulled = sync.pull_metadata("projects", "p1")
    assert pull_result.status == "synced"
    assert pulled == payload
    # The key travels in a header only -- never in the address.
    assert "TESTKEY-12345" not in store.requests[0].full_url


def test_firestore_backend_missing_document_pulls_none():
    backend = FirestoreRestBackend(_config(), opener=_FakeFirestore())
    assert backend.pull("projects", "nope") is None


def test_firestore_refusal_is_plain_and_never_leaks_the_key():
    def refusing_opener(request):
        error = {
            "error": {"message": "Missing or insufficient permissions."}
        }
        raise urllib.error.HTTPError(
            request.full_url, 403, "Forbidden", {},
            io.BytesIO(json.dumps(error).encode()),
        )

    backend = FirestoreRestBackend(_config(), opener=refusing_opener)
    with pytest.raises(SyncError) as excinfo:
        backend.push("projects", "p1", {"title": "x"})
    message = str(excinfo.value)
    assert "403" in message
    assert "Missing or insufficient permissions" in message
    assert "TESTKEY-12345" not in message


def test_firestore_unreachable_is_a_plain_failure():
    def dead_opener(request):
        raise urllib.error.URLError("no route")

    backend = FirestoreRestBackend(_config(), opener=dead_opener)
    with pytest.raises(SyncError) as excinfo:
        backend.push("projects", "p1", {"title": "x"})
    assert "could not be reached" in str(excinfo.value)


def test_design_fingerprint_tracks_the_parameters():
    """The sign-off binding value: stable for one design, different
    for a changed one."""
    from mimforge.delivery import fingerprint_design
    from mimforge.design import GantryParameters

    base = fingerprint_design(GantryParameters())
    assert base == fingerprint_design(GantryParameters())
    assert base != fingerprint_design(GantryParameters(span_mm=800.0))


# ------------------------------------- density / optics / generated

GENERATED_LABEL = (
    "BUILT FROM THIS VIDEO — GENERATED PRACTICAL, TEACHER TO CONFIRM"
)


def _generated_data():
    from mimforge.generated_practical import build_generated_practical

    result = build_generated_practical(
        {
            "apparatus": [
                {"name": "spring balance", "quantity": 1},
                {"name": "beaker", "quantity": 2},
                {"name": "mystery widget", "quantity": 1},
            ],
            "sequence": (
                "Hang the solid from the spring balance and read "
                "its weight in air. Lower it into the beaker of "
                "water and read the balance again."
            ),
            "confidence": {"apparatus": 0.9, "overall": 0.86},
        },
        source_name="density-demo.mp4",
        withheld_library_keys=("density",),
    )
    assert result.status == "ok", result.reasons
    return result.template_data


def test_bom_payload_density_optics_totals_no_spool():
    expected = {
        "density": ("clamp", [341500, 547000, 965500]),
        "optics": ("two_prong_gripper", [302100, 507600, 926100]),
    }
    for name, (effector, totals) in expected.items():
        data = load_template_data(name)
        manifest = delivery.package_manifest(GantryParameters(), data)
        assert manifest.end_effector == effector
        payload = delivery.bom_payload(
            GantryParameters(),
            end_effector=manifest.end_effector,
            template_data=data,
        )
        assert [payload[t]["total_ngn"] for t in payload] == totals
        for tier_data in payload.values():
            assert tier_data["is_provisional"] is False
            names = [line["name"] for line in tier_data["lines"]]
            assert not any("Spool drum" in n for n in names)
            assert not any("Release gate" in n for n in names)
        plan = delivery.build_task_plan(data, manifest)
        actions = [step["action"] for step in plan["steps"]]
        assert "read" in actions
        assert set(actions) <= set(manifest.allowed_primitives)


def test_generated_package_is_provisional_and_labelled(tmp_path):
    data = _generated_data()
    params = GantryParameters()
    manifest = delivery.package_manifest(params, data)
    assert manifest.end_effector == "two_prong_gripper"
    plan = delivery.build_task_plan(data, manifest)
    assert GENERATED_LABEL in plan["title"]
    code = delivery.generate_checked_code(data, params)
    assert "spool_radius" not in code.controller
    assert GENERATED_LABEL in code.control_panel
    assessment = delivery.build_assessment(data)
    files = delivery.package_files(
        project_id="gen1",
        project_title="Generated Bench",
        template_name="generated",
        template_data=data,
        draft=None,
        lesson=None,
        assessment=assessment,
        params=params,
        code=code,
        manifest=manifest,
        task_plan=plan,
    )
    project = json.loads(files["project.json"])
    assert project["generated_label"] == GENERATED_LABEL
    assert project["verification_mode"] == "teacher_confirm"
    design = json.loads(files["design.json"])
    assert "spool_radius_mm" not in design
    bom = json.loads(files["bom.json"])
    for tier_data in bom.values():
        assert tier_data["is_provisional"] is True
        assert "mystery widget" in tier_data["unpriced_apparatus"]
        assert "price to confirm" in tier_data["total_note"]
        names = [line["name"] for line in tier_data["lines"]]
        assert not any("Spool drum" in n for n in names)
    spec = json.loads(files["specification.json"])
    assert spec["what_it_is"]["generated_label"] == GENERATED_LABEL
    stored_manifest = json.loads(files["capability-manifest.json"])
    assert stored_manifest["end_effector"] == "two_prong_gripper"
    stored_plan = json.loads(files["task-plan.json"])
    assert GENERATED_LABEL in json.dumps(stored_plan, ensure_ascii=False)
    # QNX section/files travel with the package, host-verified
    # labelling intact; no QNX claim is upgraded for a generated
    # practical.
    qnx_text = "\n".join(
        files[name].decode("utf-8", "replace")
        for name in files
        if name.startswith("qnx/")
    )
    assert "host-verified" in qnx_text.lower()
    # The sign-off gate is unchanged: unsigned refuses, before
    # anything is written, generated or not.
    private_pem, _public_pem = delivery.load_or_create_keypair(
        tmp_path / "keys"
    )
    out = tmp_path / "gen.tmachine"
    with pytest.raises(risk.ExportBlocked):
        delivery.export_signed_package(
            files, assessment, out, private_pem
        )
    assert not out.exists()


def test_density_package_design_and_code_carry_no_spool():
    data = load_template_data("density")
    params = GantryParameters()
    # Even with the generic default flag, density code/design
    # carry no spool dimensions.
    code = delivery.generate_checked_code(data, params)
    assert "spool_radius" not in code.controller
    assert "weigh_in_air_button" in code.control_panel
    assert "balance_reading_readout" in code.control_panel
    optics_code = delivery.generate_checked_code(
        load_template_data("optics"), params
    )
    assert "spool_radius" not in optics_code.controller
    assert "place_pins_button" in optics_code.control_panel
    assert "camera_view_readout" in optics_code.control_panel
