import json
from typing import Any

from scout.career import escape_export_text
from tests.s02_support import OWNER_A, create_workspace, import_source
from tests.s07_support import create_report, get_report, patch_requirement, s07_app
from tests.support import (
    asgi_client,
    execute_test_sql,
    execute_test_sql_params,
)

CONTENT = (
    "Acme Corp is hiring a Backend Engineer for platform services.\n\n"
    "Work mode: remote. Posted: 2026-11-01.\n\n"
    "Requirements (required):\n"
    "- Python engineering experience.\n\n"
    "Nice to have (preferred):\n"
    "- Experience evaluating RAG pipelines.\n"
)
SHARED_SECRET_QUOTE = "Experience evaluating RAG pipelines."
PROFILE_QUOTE = "Built Python services for internal reporting."


async def _vacancy(
    client: Any,
    space_id: str,
    title: str,
    *,
    content: str = CONTENT,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return await import_source(
        client,
        space_id,
        kind="vacancy",
        title=title,
        content=content,
        metadata=metadata or {"language": "en"},
    )


async def _set_page_map(
    test_url: str,
    main_url: str,
    version_id: str,
    text_length: int,
    page: int,
) -> None:
    payload = json.dumps(
        {
            "schema": "scout-page-map-v1",
            "page_count": page,
            "pages": [{"page": page, "char_start": 0, "char_end": text_length}],
        }
    )
    execute_test_sql(
        test_url,
        main_url,
        "ALTER TABLE source_versions DISABLE TRIGGER trg_source_versions_immutable",
    )
    try:
        execute_test_sql_params(
            test_url,
            main_url,
            "UPDATE source_versions SET page_map = CAST(:page_map AS jsonb) WHERE id = :id",
            {"page_map": payload, "id": version_id},
        )
    finally:
        execute_test_sql(
            test_url,
            main_url,
            "ALTER TABLE source_versions ENABLE TRIGGER trg_source_versions_immutable",
        )


async def _delete_source(client: Any, space_id: str, source_id: str) -> None:
    response = await client.delete(f"/api/v1/spaces/{space_id}/sources/{source_id}")
    assert response.status_code == 200, response.text


async def _set_excluded(client: Any, space_id: str, source_id: str, value: bool) -> None:
    response = await client.patch(
        f"/api/v1/spaces/{space_id}/sources/{source_id}",
        json={"excluded": value},
    )
    assert response.status_code == 200, response.text


async def _skill(client: Any, report_id: str, skill_id: str) -> dict[str, Any]:
    response = await client.get(f"/api/v1/reports/{report_id}/skills/{skill_id}?limit=50&offset=0")
    assert response.status_code == 200, response.text
    return response.json()


async def test_non_representative_delete_keeps_group_evidence(test_url: str, tmp_path) -> None:
    app = s07_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S07 duplicate delete")
        first = await _vacancy(client, space["id"], "Vacancy first")
        second = await _vacancy(client, space["id"], "Vacancy second")
        report = await create_report(client, space["id"], "dup-delete-1")
        versions = report["versions"]
        assert len(versions) == 2
        assert sum(1 for item in versions if item["representative"]) == 1
        representative = next(item for item in versions if item["representative"])
        duplicate = next(item for item in versions if not item["representative"])
        duplicate_source_id = duplicate["source_id"]
        if duplicate_source_id == representative["source_id"]:
            duplicate_source_id = (
                first["id"] if second["id"] != duplicate_source_id else second["id"]
            )
        export_before = (await client.get(f"/api/v1/reports/{report['report_id']}/export")).text
        await _delete_source(client, space["id"], duplicate_source_id)
        old = await get_report(client, report["report_id"])
        assert old["sample"]["valid_unique_vacancies"] == 1
        assert old["sample"]["lost_unique_vacancies"] == 0
        assert old["evidence_lost"] is False
        assert any(
            item["evidence_lost"] and item["version_id"] == duplicate["version_id"]
            for item in old["versions"]
        )
        detail = await _skill(client, report["report_id"], "rag")
        assert detail["vacancies"]
        assert detail["vacancies"][0]["evidence"][0]["quote"] == SHARED_SECRET_QUOTE
        assert detail["vacancies"][0]["evidence_lost"] is False
        export_after = (await client.get(f"/api/v1/reports/{report['report_id']}/export")).text
        rep_version = representative["version_id"]
        assert detail["vacancies"][0]["evidence"][0]["quote"] == SHARED_SECRET_QUOTE
        assert f"`{rep_version}`" in export_before
        assert f"`{rep_version}`" in export_after
    await app.state.engine.dispose()


async def test_representative_delete_promotes_duplicate_updates_provenance_and_pages(
    test_url: str, main_url: str, tmp_path
) -> None:
    app = s07_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S07 representative promotion")
        first = await _vacancy(
            client,
            space["id"],
            "Vacancy original",
            metadata={
                "language": "en",
                "salary": {"amount_min": 100, "amount_max": 120, "currency": "USD"},
            },
        )
        second = await _vacancy(
            client,
            space["id"],
            "Vacancy duplicate",
            metadata={
                "language": "en",
                "salary": {"amount_min": 200, "amount_max": 240, "currency": "EUR"},
            },
        )
        await _set_page_map(test_url, main_url, first["current_version"]["id"], len(CONTENT), 5)
        await _set_page_map(test_url, main_url, second["current_version"]["id"], len(CONTENT), 2)
        report = await create_report(client, space["id"], "promote-1")
        versions = report["versions"]
        rep = next(item for item in versions if item["representative"])
        dup = next(item for item in versions if not item["representative"])
        if rep["source_id"] != first["id"]:
            rep, dup = dup, rep
        assert rep["source_id"] == first["id"]
        rag_detail = await _skill(client, report["report_id"], "rag")
        requirement = rag_detail["vacancies"][0]
        assert requirement["evidence"][0]["page"] == 5
        assert requirement["salary"] == {"amount_min": 100, "amount_max": 120, "currency": "USD"}
        patched = await patch_requirement(
            client, requirement["requirement_id"], "required", 1, None
        )
        assert patched.status_code == 200, patched.text
        await _delete_source(client, space["id"], rep["source_id"])
        old = await get_report(client, report["report_id"])
        assert old["sample"]["valid_unique_vacancies"] == 1
        assert old["sample"]["lost_unique_vacancies"] == 0
        new_rep = next(item for item in old["versions"] if item["representative"])
        assert new_rep["source_id"] == dup["source_id"]
        detail = await _skill(client, report["report_id"], "rag")
        updated = detail["vacancies"][0]
        assert updated["source_id"] == dup["source_id"]
        assert updated["evidence"][0]["page"] == 2
        assert updated["evidence"][0]["quote"] == SHARED_SECRET_QUOTE
        assert updated["salary"] == {"amount_min": 200, "amount_max": 240, "currency": "EUR"}
        assert updated["reviewer_value"] == "required"
        assert updated["expected_version"] == 2
        assert updated["latest_override_version"] == 2
        assert updated["override_outdated"] is False
        report2 = await create_report(client, space["id"], "promote-2")
        rag2 = next(item for item in report2["skills"] if item["skill_id"] == "rag")
        assert rag2["required_count"] == 1
        assert rag2["preferred_count"] == 0
        detail2 = await _skill(client, report2["report_id"], "rag")
        req2 = detail2["vacancies"][0]
        assert req2["expected_version"] == 2
        assert req2["latest_override_version"] == 2
        next_patch = await patch_requirement(client, req2["requirement_id"], "preferred", 2, 2)
        assert next_patch.status_code == 200, next_patch.text
        assert next_patch.json()["expected_version"] == 3
        old_again = await _skill(client, report["report_id"], "rag")
        assert old_again["vacancies"][0]["reviewer_value"] == "required"
        assert old_again["vacancies"][0]["expected_version"] == 2
        assert old_again["vacancies"][0]["latest_override_version"] == 3
        assert old_again["vacancies"][0]["override_outdated"] is True
        export_after = (await client.get(f"/api/v1/reports/{report['report_id']}/export")).text
        assert "Built Python" not in export_after
    await app.state.engine.dispose()


async def test_deleting_all_duplicates_scrubs_report_and_profile(test_url: str, tmp_path) -> None:
    app = s07_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S07 full scrub")
        first = await _vacancy(client, space["id"], "Vacancy one")
        second = await _vacancy(client, space["id"], "Vacancy two")
        other = await _vacancy(
            client,
            space["id"],
            "Vacancy other",
            content=(
                "Beta Corp is hiring a Data Engineer for reporting.\n\n"
                "Work mode: remote. Posted: 2026-11-02.\n\n"
                "Requirements (required):\n- Python for reporting services.\n\n"
                "Nice to have (preferred):\n- RAG evaluation experience.\n"
            ),
        )
        profile = await import_source(
            client,
            space["id"],
            kind="resume",
            title="Resume scrub",
            content=f"Summary\n{PROFILE_QUOTE}\n",
            metadata={"language": "en"},
        )
        report = await create_report(client, space["id"], "scrub-1")
        assert report["sample"]["valid_unique_vacancies"] == 2
        python = next(item for item in report["skills"] if item["skill_id"] == "python")
        assert python["profile_status"] == "confirmed"
        assert any(item["quote"] == PROFILE_QUOTE for item in python["profile_evidence"])
        export_before = (await client.get(f"/api/v1/reports/{report['report_id']}/export")).text
        assert escape_export_text(PROFILE_QUOTE) in export_before
        for source in (first, second, profile):
            await _delete_source(client, space["id"], source["id"])
        old = await get_report(client, report["report_id"])
        assert old["sample"]["valid_unique_vacancies"] == 1
        assert old["sample"]["lost_unique_vacancies"] == 1
        assert old["evidence_lost"] is True
        assert old["unrecognized_documents"] == []
        python_old = next(item for item in old["skills"] if item["skill_id"] == "python")
        assert python_old["required_count"] == 1
        assert python_old["profile_status"] == "not_confirmed"
        assert python_old["profile_evidence"]
        assert all(
            item["evidence_lost"] and item["quote"] is None
            for item in python_old["profile_evidence"]
        )
        detail = await _skill(client, report["report_id"], "rag")
        assert detail["vacancies"]
        lost_requirements = [item for item in detail["vacancies"] if item["evidence_lost"]]
        assert lost_requirements
        assert all(
            evidence["quote"] is None for item in lost_requirements for evidence in item["evidence"]
        )
        export_after = (await client.get(f"/api/v1/reports/{report['report_id']}/export")).text
        assert escape_export_text(PROFILE_QUOTE) not in export_after
        assert PROFILE_QUOTE not in export_after
        assert "evidence lost" in export_after
        assert other["id"]
    await app.state.engine.dispose()


async def test_two_phase_override_transfer_old_only_new_with_duplicate_both_orders(
    test_url: str, tmp_path
) -> None:
    app = s07_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        for order in (0, 1):
            space = await create_workspace(client, f"S07 old new {order}")
            a = await _vacancy(client, space["id"], f"A source oldnew {order}")
            duplicate = await _vacancy(client, space["id"], f"Copy source oldnew {order}")

            space_id = space["id"]

            if order == 0:
                await _set_excluded(client, space_id, duplicate["id"], True)
                old_report = await create_report(client, space_id, f"oldnew-{order}-old")
                await _set_excluded(client, space_id, duplicate["id"], False)
                new_report = await create_report(client, space_id, f"oldnew-{order}-new")
            else:
                new_report = await create_report(client, space_id, f"oldnew-{order}-new")
                await _set_excluded(client, space_id, duplicate["id"], True)
                old_report = await create_report(client, space_id, f"oldnew-{order}-old")
                await _set_excluded(client, space_id, duplicate["id"], False)
            assert old_report["sample"]["matched_sources"] == 1
            assert new_report["sample"]["matched_sources"] == 2
            detail_old = await _skill(client, old_report["report_id"], "rag")
            old_req = detail_old["vacancies"][0]
            patched = await patch_requirement(
                client, old_req["requirement_id"], "required", 1, None
            )
            assert patched.status_code == 200, patched.text
            await _delete_source(client, space["id"], a["id"])
            old_after = await get_report(client, old_report["report_id"])
            assert old_after["sample"]["lost_unique_vacancies"] == 1
            assert old_after["sample"]["valid_unique_vacancies"] == 0
            new_after = await get_report(client, new_report["report_id"])
            assert new_after["sample"]["valid_unique_vacancies"] == 1
            detail_new = await _skill(client, new_report["report_id"], "rag")
            new_req = detail_new["vacancies"][0]
            assert new_req["source_id"] == duplicate["id"]
            assert new_req["latest_override_version"] == 2
            assert new_req["override_outdated"] is True
            fresh = await create_report(client, space["id"], f"oldnew-{order}-fresh")
            rag_fresh = next(item for item in fresh["skills"] if item["skill_id"] == "rag")
            assert rag_fresh["required_count"] == 1
            assert rag_fresh["preferred_count"] == 0
    await app.state.engine.dispose()


async def test_promotion_uses_unified_created_at_order_with_three_duplicates(
    test_url: str, main_url: str, tmp_path
) -> None:
    app = s07_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S07 three duplicates")
        sources = [
            await _vacancy(client, space["id"], f"Three duplicate {index}") for index in range(3)
        ]
        for index, source in enumerate(sources):
            execute_test_sql_params(
                test_url,
                main_url,
                "UPDATE sources SET created_at = :created_at WHERE id = :id",
                {"created_at": f"2026-01-0{index + 1}T00:00:00Z", "id": source["id"]},
            )
        report = await create_report(client, space["id"], "three-dup-1")
        rep = next(item for item in report["versions"] if item["representative"])
        assert rep["source_id"] == sources[0]["id"]
        detail = await _skill(client, report["report_id"], "rag")
        requirement = detail["vacancies"][0]
        patched = await patch_requirement(
            client, requirement["requirement_id"], "required", 1, None
        )
        assert patched.status_code == 200, patched.text
        await _delete_source(client, space["id"], sources[0]["id"])
        after = await _skill(client, report["report_id"], "rag")
        promoted = after["vacancies"][0]
        assert promoted["source_id"] == sources[1]["id"]
        assert promoted["latest_override_version"] == 2
        fresh = await create_report(client, space["id"], "three-dup-2")
        rag_fresh = next(item for item in fresh["skills"] if item["skill_id"] == "rag")
        assert rag_fresh["required_count"] == 1
        assert rag_fresh["preferred_count"] == 0
    await app.state.engine.dispose()


async def test_conflicting_same_version_override_merge_bumps_version(
    test_url: str, tmp_path
) -> None:
    app = s07_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S07 merge conflict")
        a = await _vacancy(client, space["id"], "Merge A")
        b = await _vacancy(client, space["id"], "Merge B")
        response = await client.patch(
            f"/api/v1/spaces/{space['id']}/sources/{b['id']}", json={"excluded": True}
        )
        assert response.status_code == 200
        report_a = await create_report(client, space["id"], "merge-a")
        detail_a = await _skill(client, report_a["report_id"], "rag")
        req_a = detail_a["vacancies"][0]
        first = await patch_requirement(client, req_a["requirement_id"], "required", 1, None)
        assert first.status_code == 200, first.text
        response = await client.patch(
            f"/api/v1/spaces/{space['id']}/sources/{a['id']}", json={"excluded": True}
        )
        assert response.status_code == 200
        response = await client.patch(
            f"/api/v1/spaces/{space['id']}/sources/{b['id']}", json={"excluded": False}
        )
        assert response.status_code == 200
        report_b = await create_report(client, space["id"], "merge-b")
        detail_b = await _skill(client, report_b["report_id"], "rag")
        req_b = detail_b["vacancies"][0]
        second = await patch_requirement(client, req_b["requirement_id"], "ambiguous", 1, None)
        assert second.status_code == 200, second.text
        response = await client.patch(
            f"/api/v1/spaces/{space['id']}/sources/{a['id']}", json={"excluded": False}
        )
        assert response.status_code == 200
        response = await client.patch(
            f"/api/v1/spaces/{space['id']}/sources/{b['id']}", json={"excluded": False}
        )
        assert response.status_code == 200
        await _delete_source(client, space["id"], a["id"])
        fresh = await create_report(client, space["id"], "merge-fresh")
        rag_fresh = next(item for item in fresh["skills"] if item["skill_id"] == "rag")
        assert rag_fresh["alternative_count"] == 0
        detail_fresh = await _skill(client, fresh["report_id"], "rag")
        req_fresh = detail_fresh["vacancies"][0]
        assert req_fresh["expected_version"] == 3
        assert req_fresh["latest_override_version"] == 3
        assert req_fresh["reviewer_value"] in {"required", "ambiguous"}
        stale = await patch_requirement(client, req_fresh["requirement_id"], "preferred", 3, 2)
        assert stale.status_code == 409
        assert stale.json()["code"] == "requirement_version_conflict"
        fresh_patch = await patch_requirement(
            client, req_fresh["requirement_id"], "preferred", 3, 3
        )
        assert fresh_patch.status_code == 200, fresh_patch.text
        assert fresh_patch.json()["expected_version"] == 4
    await app.state.engine.dispose()


async def test_two_phase_override_transfer_to_multiple_report_targets(
    test_url: str, tmp_path
) -> None:
    app = s07_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        for order in (0, 1):
            space = await create_workspace(client, f"S07 multi target {order}")
            a = await _vacancy(client, space["id"], f"A source {order}")
            b = await _vacancy(client, space["id"], f"B source {order}")
            c = await _vacancy(client, space["id"], f"C source {order}")
            # Exclude C to build report with A+B; then exclude B and unexclude C for A+C.
            if order == 0:
                resp = await client.patch(
                    f"/api/v1/spaces/{space['id']}/sources/{c['id']}",
                    json={"excluded": True},
                )
                assert resp.status_code == 200, resp.text
                report_b = await create_report(client, space["id"], f"multi-{order}-b")
                resp = await client.patch(
                    f"/api/v1/spaces/{space['id']}/sources/{b['id']}",
                    json={"excluded": True},
                )
                assert resp.status_code == 200, resp.text
                resp = await client.patch(
                    f"/api/v1/spaces/{space['id']}/sources/{c['id']}",
                    json={"excluded": False},
                )
                assert resp.status_code == 200, resp.text
                report_c = await create_report(client, space["id"], f"multi-{order}-c")
            else:
                resp = await client.patch(
                    f"/api/v1/spaces/{space['id']}/sources/{b['id']}",
                    json={"excluded": True},
                )
                assert resp.status_code == 200, resp.text
                report_c = await create_report(client, space["id"], f"multi-{order}-c")
                resp = await client.patch(
                    f"/api/v1/spaces/{space['id']}/sources/{b['id']}",
                    json={"excluded": False},
                )
                assert resp.status_code == 200, resp.text
                resp = await client.patch(
                    f"/api/v1/spaces/{space['id']}/sources/{c['id']}",
                    json={"excluded": True},
                )
                assert resp.status_code == 200, resp.text
                report_b = await create_report(client, space["id"], f"multi-{order}-b")
            assert any(item["representative"] for item in report_b["versions"])
            assert any(item["representative"] for item in report_c["versions"])
            detail_b = await _skill(client, report_b["report_id"], "rag")
            req_b = detail_b["vacancies"][0]
            patched = await patch_requirement(client, req_b["requirement_id"], "required", 1, None)
            assert patched.status_code == 200, patched.text
            await _delete_source(client, space["id"], a["id"])
            detail_b_after = await _skill(client, report_b["report_id"], "rag")
            detail_c_after = await _skill(client, report_c["report_id"], "rag")
            assert detail_b_after["vacancies"][0]["source_id"] == b["id"]
            assert detail_c_after["vacancies"][0]["source_id"] == c["id"]
            assert detail_b_after["vacancies"][0]["reviewer_value"] == "required"
            assert detail_b_after["vacancies"][0]["latest_override_version"] == 2
            assert detail_c_after["vacancies"][0]["latest_override_version"] == 2
            assert detail_c_after["vacancies"][0]["override_outdated"] is True
            # New reports over each duplicate retain the transferred override.
            resp = await client.patch(
                f"/api/v1/spaces/{space['id']}/sources/{c['id']}",
                json={"excluded": True},
            )
            assert resp.status_code == 200
            resp = await client.patch(
                f"/api/v1/spaces/{space['id']}/sources/{b['id']}",
                json={"excluded": False},
            )
            assert resp.status_code == 200
            new_b = await create_report(client, space["id"], f"multi-{order}-new-b")
            assert (
                next(item for item in new_b["skills"] if item["skill_id"] == "rag")[
                    "required_count"
                ]
                == 1
            )
            resp = await client.patch(
                f"/api/v1/spaces/{space['id']}/sources/{b['id']}",
                json={"excluded": True},
            )
            assert resp.status_code == 200
            resp = await client.patch(
                f"/api/v1/spaces/{space['id']}/sources/{c['id']}",
                json={"excluded": False},
            )
            assert resp.status_code == 200
            new_c = await create_report(client, space["id"], f"multi-{order}-new-c")
            assert (
                next(item for item in new_c["skills"] if item["skill_id"] == "rag")[
                    "required_count"
                ]
                == 1
            )
    await app.state.engine.dispose()
