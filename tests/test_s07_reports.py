from typing import Any

from scout.corpus.generator import load_corpus
from tests.s02_support import OWNER_A, create_workspace, import_source
from tests.s07_support import create_report, get_report, patch_requirement, s07_app
from tests.support import asgi_client


def _doc(slug: str, revision: int | None = None):
    for doc in load_corpus():
        if doc.slug == slug and (revision is None or doc.revision == revision):
            return doc
    raise AssertionError(f"missing corpus document {slug}")


async def _upload(
    client: Any, space_id: str, slug: str, *, revision: int | None = None
) -> dict[str, Any]:
    doc = _doc(slug, revision)
    return await import_source(
        client,
        space_id,
        kind=doc.kind,
        title=doc.title,
        content=doc.content,
        metadata=doc.metadata,
    )


async def _control_space(client: Any) -> dict[str, Any]:
    space = await create_workspace(client, "S07 control")
    for slug in (
        "vacancy-control-a",
        "vacancy-control-a-copy",
        "vacancy-control-b",
        "vacancy-control-c",
    ):
        await _upload(client, space["id"], slug)
    for slug in ("profile-resume", "profile-project-taskflow", "profile-course-rag-intro"):
        await _upload(client, space["id"], slug)
    return space


def _skill(report: dict[str, Any], skill_id: str) -> dict[str, Any]:
    return next(item for item in report["skills"] if item["skill_id"] == skill_id)


async def test_control_story_metrics_profile_and_exclusion(test_url: str, tmp_path) -> None:
    app = s07_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await _control_space(client)
        report = await create_report(client, space["id"], "control-report-1")
        sample = report["sample"]
        assert sample["matched_sources"] == 4
        assert sample["matched_unique_documents"] == 3
        assert sample["duplicates_removed"] == 1
        assert sample["valid_unique_vacancies"] == 3
        assert sample["unrecognized_unique_documents"] == 0
        python = _skill(report, "python")
        rag = _skill(report, "rag")
        typescript = _skill(report, "typescript")
        assert (python["required_count"], python["preferred_count"], python["ambiguous_count"]) == (
            2,
            0,
            0,
        )
        assert python["required_share"] == 2 / 3
        assert python["profile_status"] == "confirmed"
        assert (rag["required_count"], rag["preferred_count"], rag["ambiguous_count"]) == (
            1,
            1,
            0,
        )
        assert rag["required_share"] == 1 / 3
        assert rag["preferred_share"] == 1 / 3
        assert rag["profile_status"] == "not_confirmed"
        assert rag["learning_only_count"] >= 1
        assert any(item["classification"] == "learning_only" for item in rag["profile_evidence"])
        assert all(item["classification"] != "learning_only" for item in python["profile_evidence"])
        assert (typescript["required_count"], typescript["required_share"]) == (1, 1 / 3)
        assert typescript["profile_status"] == "confirmed"
        control_versions = {item["version_id"] for item in report["versions"]}
        assert len(control_versions) == 4
        assert sum(1 for item in report["versions"] if item["representative"]) == 3

        export = await client.get(f"/api/v1/reports/{report['report_id']}/export")
        assert export.status_code == 200, export.text
        export_before = export.text
        assert "2/3" not in export_before
        assert "66.7%" in export_before
        assert "not_confirmed" in export_before

        b_doc = _doc("vacancy-control-b")
        sources = (
            await client.get(f"/api/v1/spaces/{space['id']}/sources?kind=vacancy&limit=100")
        ).json()["items"]
        excluded = 0
        for source in sources:
            if source["title"] == b_doc.title:
                patch = await client.patch(
                    f"/api/v1/spaces/{space['id']}/sources/{source['id']}",
                    json={"excluded": True},
                )
                assert patch.status_code == 200, patch.text
                excluded += 1
        assert excluded == 1
        report2 = await create_report(client, space["id"], "control-report-2")
        assert report2["report_id"] != report["report_id"]
        assert report2["sample"]["valid_unique_vacancies"] == 2
        rag2 = _skill(report2, "rag")
        assert (rag2["required_count"], rag2["preferred_count"]) == (0, 1)
        assert rag2["required_share"] == 0.0
        assert rag2["preferred_share"] == 0.5
        assert _skill(report2, "python")["required_share"] == 0.5
        old = await get_report(client, report["report_id"])
        assert old["sample"]["valid_unique_vacancies"] == 3
        assert _skill(old, "rag")["required_share"] == 1 / 3
        assert old["created_at"] == report["created_at"]
        export_old = await client.get(f"/api/v1/reports/{report['report_id']}/export")
        assert export_old.text == export_before
    await app.state.engine.dispose()


async def test_override_reconciliation_and_snapshot_immutability(test_url: str, tmp_path) -> None:
    app = s07_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S07 override")
        await _upload(client, space["id"], "vacancy-control-a")
        await _upload(client, space["id"], "profile-resume")
        report = await create_report(client, space["id"], "override-report-1")
        rag = _skill(report, "rag")
        assert rag["profile_status"] == "not_confirmed"
        detail = await client.get(
            f"/api/v1/reports/{report['report_id']}/skills/rag?limit=50&offset=0"
        )
        assert detail.status_code == 200, detail.text
        body = detail.json()
        assert body["vacancies"]
        requirement = body["vacancies"][0]
        assert requirement["role"] == "Applied AI Engineer"
        req_id = requirement["requirement_id"]
        assert requirement["expected_version"] == 1
        assert requirement["latest_override_version"] is None
        bad = await patch_requirement(client, req_id, "required", 1, None)
        assert bad.status_code == 200, bad.text
        updated = bad.json()
        assert updated["reviewer_value"] == "required"
        assert updated["effective_priority"] == "required"
        assert updated["expected_version"] == 2
        assert updated["latest_override_version"] == 2
        assert updated["override_outdated"] is False
        assert updated["evidence"]
        updated_report = await get_report(client, report["report_id"])
        assert _skill(updated_report, "rag")["required_count"] == 1
        assert _skill(updated_report, "rag")["preferred_count"] == 0
        stale = await patch_requirement(client, req_id, "preferred", 1, 2)
        assert stale.status_code == 409
        assert stale.json()["code"] == "requirement_version_conflict"
        wrong_global = await patch_requirement(client, req_id, "preferred", 2, None)
        assert wrong_global.status_code == 409
        report2 = await create_report(client, space["id"], "override-report-2")
        rag2 = _skill(report2, "rag")
        assert (rag2["required_count"], rag2["preferred_count"]) == (1, 0)
        detail2 = await client.get(
            f"/api/v1/reports/{report2['report_id']}/skills/rag?limit=50&offset=0"
        )
        assert detail2.status_code == 200, detail2.text
        req2 = detail2.json()["vacancies"][0]
        assert req2["expected_version"] == 2
        assert req2["latest_override_version"] == 2
        second = await patch_requirement(client, req2["requirement_id"], "preferred", 2, 2)
        assert second.status_code == 200, second.text
        assert second.json()["expected_version"] == 3
        assert _skill(await get_report(client, report2["report_id"]), "rag")["preferred_count"] == 1
        old = await get_report(client, report["report_id"])
        assert _skill(old, "rag")["required_count"] == 1
        assert _skill(old, "rag")["preferred_count"] == 0
        detail_old = await client.get(
            f"/api/v1/reports/{report['report_id']}/skills/rag?limit=50&offset=0"
        )
        old_req = detail_old.json()["vacancies"][0]
        assert old_req["expected_version"] == 2
        assert old_req["latest_override_version"] == 3
        assert old_req["override_outdated"] is True
        stale_report1 = await patch_requirement(
            client, old_req["requirement_id"], "preferred", 2, 2
        )
        assert stale_report1.status_code == 409
        reconciled = await patch_requirement(client, old_req["requirement_id"], "preferred", 2, 3)
        assert reconciled.status_code == 200, reconciled.text
        assert reconciled.json()["expected_version"] == 4
        assert _skill(await get_report(client, report["report_id"]), "rag")["preferred_count"] == 1
        assert _skill(await get_report(client, report2["report_id"]), "rag")["preferred_count"] == 1
        report3 = await create_report(client, space["id"], "override-report-3")
        assert _skill(report3, "rag")["required_count"] == 0
        assert _skill(report3, "rag")["preferred_count"] == 1
    await app.state.engine.dispose()
