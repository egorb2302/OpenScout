from typing import Any

from tests.s02_support import OWNER_A, create_workspace, import_source
from tests.s07_support import create_report, get_report, patch_requirement, s07_app
from tests.support import asgi_client


async def _vacancy(
    client: Any,
    space_id: str,
    title: str,
    content: str,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return await import_source(
        client,
        space_id,
        kind="vacancy",
        title=title,
        content=content,
        metadata=metadata or {},
    )


def _skill(report: dict[str, Any], skill_id: str) -> dict[str, Any]:
    return next(item for item in report["skills"] if item["skill_id"] == skill_id)


async def test_filters_unspecified_and_per_version_metadata_selection(
    test_url: str, tmp_path
) -> None:
    app = s07_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S07 filters")
        base = (
            "Acme Corp is hiring a Backend Engineer for services.\n\n"
            "Requirements (required):\n- Python engineering experience.\n"
        )
        first = await _vacancy(
            client,
            space["id"],
            "Same text onsite",
            base,
            metadata={"language": "en", "work_mode": "onsite", "posted_at": "2026-10-01"},
        )
        second = await _vacancy(
            client,
            space["id"],
            "Same text remote",
            base,
            metadata={"language": "en", "work_mode": "remote", "posted_at": "2026-10-02"},
        )
        no_meta = await _vacancy(
            client,
            space["id"],
            "No metadata",
            (
                "NoMeta Co is hiring a Support Engineer for operations.\n\n"
                "Requirements (required):\n- Docker basics.\n"
            ),
            metadata={},
        )
        remote = await create_report(client, space["id"], "filter-remote", work_modes=["remote"])
        assert remote["sample"]["matched_sources"] == 1
        assert remote["sample"]["matched_unique_documents"] == 1
        assert remote["sample"]["duplicates_removed"] == 0
        assert remote["sample"]["valid_unique_vacancies"] == 1
        assert remote["versions"][0]["source_id"] == second["id"]
        assert remote["versions"][0]["version_id"] == second["current_version"]["id"]
        print(first)

        unspecified = await create_report(
            client,
            space["id"],
            "filter-unspecified",
            work_modes=["unspecified"],
            languages=["en"],
        )
        assert unspecified["sample"]["matched_sources"] == 1
        assert unspecified["sample"]["valid_unique_vacancies"] == 1
        assert unspecified["versions"][0]["source_id"] == no_meta["id"]
        detail = await client.get(f"/api/v1/reports/{unspecified['report_id']}/skills/docker")
        assert detail.status_code == 200
        requirement = detail.json()["vacancies"][0]
        assert requirement["work_mode"] == "unspecified"
        assert requirement["role"] == "Support Engineer"
        assert requirement["posted_at"] is None
        filtered_period = await create_report(
            client,
            space["id"],
            "filter-period",
            posted_from="2026-10-01",
            posted_to="2026-10-01",
        )
        assert filtered_period["sample"]["matched_sources"] == 1
        assert filtered_period["versions"][0]["source_id"] == first["id"]
        filtered_direction = await create_report(
            client,
            space["id"],
            "filter-direction",
            direction="support",
        )
        assert filtered_direction["sample"]["matched_sources"] == 1
        assert filtered_direction["versions"][0]["source_id"] == no_meta["id"]
        all_report = await create_report(client, space["id"], "filter-all")
        assert all_report["sample"]["matched_sources"] == 3
        assert all_report["sample"]["matched_unique_documents"] == 2
        assert all_report["sample"]["duplicates_removed"] == 1

        ru_doc = await _vacancy(
            client,
            space["id"],
            "Russian vacancy",
            (
                "Компания Северный Контур ищет Python-разработчика для сервисов.\n\n"
                "Требования (обязательно):\n- Python и FastAPI.\n\n"
                "Формат работы: удалённо. Дата публикации: 2026-11-15.\n"
            ),
        )
        ru_report = await create_report(client, space["id"], "filter-ru", languages=["ru"])
        assert ru_report["sample"]["matched_sources"] == 1
        assert ru_report["versions"][0]["source_id"] == ru_doc["id"]
        ru_detail = await client.get(f"/api/v1/reports/{ru_report['report_id']}/skills/python")
        assert ru_detail.status_code == 200
        ru_req = ru_detail.json()["vacancies"][0]
        assert ru_req["language"] == "ru"
        assert ru_req["work_mode"] == "remote"
        assert ru_req["posted_at"] == "2026-11-15"
    await app.state.engine.dispose()


async def test_duplicate_python_mentions_alternatives_conflicts_and_review(
    test_url: str, tmp_path
) -> None:
    app = s07_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S07 matrix")
        await _vacancy(
            client,
            space["id"],
            "Duplicate Python",
            (
                "Dup Co is hiring a Backend Engineer for services.\n\n"
                "Work mode: remote. Posted: 2026-11-01.\n\n"
                "Requirements (required):\n"
                "- Python engineering experience.\n"
                "- Python service development.\n\n"
                "Nice to have (preferred):\n"
                "- Python scripting.\n"
            ),
        )
        await _vacancy(
            client,
            space["id"],
            "Alternative Java",
            (
                "Alt Co is hiring a Platform Engineer for services.\n\n"
                "Work mode: remote. Posted: 2026-11-02.\n\n"
                "Requirements (required):\n"
                "- Java or Kotlin for backend services.\n\n"
                "Nice to have (preferred):\n"
                "- Java application tuning.\n"
            ),
        )
        await _vacancy(
            client,
            space["id"],
            "Review mention",
            (
                "Review Co is hiring a Quality Engineer for services.\n\n"
                "Work mode: remote. Posted: 2026-11-03.\n\n"
                "Requirements (required):\n"
                "- Python engineering experience.\n"
                "- Python or (Java or Kotlin malformed.\n"
                "- Go or (Rust malformed.\n"
            ),
        )
        await _vacancy(
            client,
            space["id"],
            "Unrecognized",
            "Nothing extractable here at all.\n",
        )
        report = await create_report(client, space["id"], "matrix-1")
        assert report["sample"]["matched_sources"] == 4
        assert report["sample"]["matched_unique_documents"] == 4
        assert report["sample"]["valid_unique_vacancies"] == 3
        assert report["sample"]["unrecognized_unique_documents"] == 1
        assert report["unrecognized_documents"][0]["reason"] == "no_requirements"
        python = _skill(report, "python")
        assert python["required_count"] == 2
        assert python["preferred_count"] == 0
        assert python["conflict_count"] == 1
        assert python["unresolved_count"] == 0
        assert python["review_required_mentions"] == 1
        assert python["required_share"] == 2 / 3
        java = _skill(report, "java")
        assert java["required_count"] == 0
        assert java["preferred_count"] == 1
        kotlin = _skill(report, "kotlin")
        assert kotlin["required_count"] == 0
        assert kotlin["preferred_count"] == 0
        assert kotlin["unresolved_count"] == 1
        assert kotlin["alternative_count"] == 1
        assert kotlin["review_required_mentions"] == 1
        go = _skill(report, "go")
        assert go["unresolved_count"] == 1
        assert go["required_count"] == 0
        assert any(
            {item["skill_id"] for item in group["skills"]} >= {"java", "kotlin"}
            for group in report["alternative_groups"]
        )
        assert any(item["skill_id"] == "python" for item in report["conflicts"])
        python_detail = await client.get(
            f"/api/v1/reports/{report['report_id']}/skills/python?limit=50&offset=0"
        )
        assert python_detail.status_code == 200
        python_req = next(
            item for item in python_detail.json()["vacancies"] if item["priority_conflict"]
        )
        assert len(python_req["evidence"]) == 3
        assert python_req["effective_priority"] == "required"
        assert python_req["conflict_priorities"] == ["required", "preferred"]
        review_req = next(
            item for item in python_detail.json()["vacancies"] if not item["priority_conflict"]
        )
        assert review_req["extracted_priority"] == "required"
        assert len(review_req["evidence"]) == 2
        assert sum(1 for item in review_req["evidence"] if item["review_required"]) == 1
        assert all(item["quote"] for item in review_req["evidence"])

        go_detail = await client.get(
            f"/api/v1/reports/{report['report_id']}/skills/go?limit=50&offset=0"
        )
        go_req = go_detail.json()["vacancies"][0]
        assert go_req["review_required"] is True
        assert go_req["extracted_priority"] is None
        assert go_req["effective_priority"] is None
        patched = await patch_requirement(client, go_req["requirement_id"], "required", 1, None)
        assert patched.status_code == 200, patched.text
        updated = await get_report(client, report["report_id"])
        assert _skill(updated, "go")["required_count"] == 1
        assert _skill(updated, "go")["unresolved_count"] == 0
        export = await client.get(f"/api/v1/reports/{report['report_id']}/export")
        assert export.status_code == 200
        assert "Review-required requirement mentions (not counted)" in export.text
        assert "conflict" in export.text.lower()
    await app.state.engine.dispose()


async def test_local_priority_overrides_are_unresolved_not_required(
    test_url: str, tmp_path
) -> None:
    app = s07_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S07 local overrides")
        await _vacancy(
            client,
            space["id"],
            "Override vacancy",
            (
                "Override Co is hiring a Backend Engineer for services.\n\n"
                "Requirements (required):\n"
                "- Python is not required.\n"
                "- RAG (optional).\n"
            ),
        )
        report = await create_report(client, space["id"], "local-overrides-1")
        for skill_id in ("python", "rag"):
            skill = _skill(report, skill_id)
            assert skill["required_count"] == 0
            assert skill["unresolved_count"] == 1
            assert skill["review_required_mentions"] == 1
    await app.state.engine.dispose()


async def test_local_priority_overrides_are_per_segment_and_strict(test_url: str, tmp_path) -> None:
    app = s07_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S07 local segment overrides")
        await _vacancy(
            client,
            space["id"],
            "Segment override vacancy",
            (
                "Override Co is hiring a Backend Engineer for services.\n\n"
                "Requirements (required):\n"
                "- Python required; RAG optional.\n"
                "- Java is not strictly required.\n"
            ),
        )
        report = await create_report(client, space["id"], "local-segments-1")
        python = _skill(report, "python")
        assert python["required_count"] == 1
        assert python["unresolved_count"] == 0
        assert python["review_required_mentions"] == 0
        for skill_id in ("rag", "java"):
            skill = _skill(report, skill_id)
            assert skill["required_count"] == 0
            assert skill["unresolved_count"] == 1
            assert skill["review_required_mentions"] == 1
    await app.state.engine.dispose()


async def test_filter_android_role_article_boundary(test_url: str, tmp_path) -> None:
    app = s07_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S07 android filter")
        await _vacancy(
            client,
            space["id"],
            "Android role",
            (
                "Acme is hiring Android Developer for mobile apps.\n\n"
                "Requirements (required):\n"
                "- Python engineering experience.\n"
            ),
        )
        report = await create_report(client, space["id"], "android-filter-1", direction="Android")
        assert report["sample"]["matched_sources"] == 1
        assert report["sample"]["valid_unique_vacancies"] == 1
        assert {item["skill_id"] for item in report["skills"]} == {"python"}
    await app.state.engine.dispose()


async def test_either_alternative_group_keeps_python_direct_count(test_url: str, tmp_path) -> None:
    app = s07_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S07 either group")
        await _vacancy(
            client,
            space["id"],
            "Either vacancy",
            (
                "Either Co is hiring a Backend Engineer for services.\n\n"
                "Requirements (required):\n"
                "- Python and either Java or Kotlin.\n"
            ),
        )
        report = await create_report(client, space["id"], "either-group-1")
        python = _skill(report, "python")
        assert python["required_count"] == 1
        assert python["unresolved_count"] == 0
        for skill_id in ("java", "kotlin"):
            skill = _skill(report, skill_id)
            assert skill["required_count"] == 0
            assert skill["alternative_count"] == 1
            assert skill["unresolved_count"] == 0
    await app.state.engine.dispose()


async def test_either_pairs_stay_two_groups_in_sql_matrix(test_url: str, tmp_path) -> None:
    app = s07_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S07 either two groups")
        await _vacancy(
            client,
            space["id"],
            "Two groups vacancy",
            (
                "Pairs Co is hiring a Backend Engineer for services.\n\n"
                "Requirements (required):\n"
                "- Either Docker or Kubernetes, and either Go or FastAPI.\n"
            ),
        )
        report = await create_report(client, space["id"], "either-pairs-1")
        for skill_id in ("docker", "kubernetes", "go", "fastapi"):
            skill = _skill(report, skill_id)
            assert skill["required_count"] == 0
            assert skill["alternative_count"] == 1
            assert skill["unresolved_count"] == 0
            assert skill["review_required_mentions"] == 0
    await app.state.engine.dispose()


async def test_levels_and_priority_strictness(test_url: str, tmp_path) -> None:
    app = s07_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S07 levels")
        await _vacancy(
            client,
            space["id"],
            "Levels",
            (
                "Level Co is hiring a Platform Engineer for services.\n\n"
                "Work mode: remote. Posted: 2026-11-01.\n\n"
                "Requirements (required):\n"
                "- Strong Python engineering experience.\n"
                "- Docker basics.\n"
                "- FastAPI production experience.\n"
                "- Java.\n\n"
                "Nice to have (preferred):\n"
                "- Python scripting.\n"
            ),
        )
        report = await create_report(client, space["id"], "levels-1")
        for skill_id, expected_level in (
            ("python", "strong"),
            ("docker", "basic"),
            ("fastapi", "working"),
            ("java", "unspecified"),
        ):
            response = await client.get(f"/api/v1/reports/{report['report_id']}/skills/{skill_id}")
            assert response.status_code == 200
            requirement = response.json()["vacancies"][0]
            assert requirement["extracted_level"] == expected_level
        python = _skill(report, "python")
        assert python["required_count"] == 1
        assert python["conflict_count"] == 1
        assert _skill(report, "java")["required_count"] == 1
        assert _skill(report, "java")["ambiguous_count"] == 0
    await app.state.engine.dispose()


async def test_level_is_extracted_per_operand_in_mixed_line(test_url: str, tmp_path) -> None:
    app = s07_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S07 mixed levels")
        await _vacancy(
            client,
            space["id"],
            "Mixed levels",
            (
                "Mixed Co is hiring a Platform Engineer for services.\n\n"
                "Work mode: remote. Posted: 2026-11-01.\n\n"
                "Requirements (required):\n"
                "- Strong Python and basic SQL.\n"
            ),
        )
        report = await create_report(client, space["id"], "mixed-levels-1")
        for skill_id, expected_level in (("python", "strong"), ("sql", "basic")):
            response = await client.get(f"/api/v1/reports/{report['report_id']}/skills/{skill_id}")
            assert response.status_code == 200
            assert response.json()["vacancies"][0]["extracted_level"] == expected_level
    await app.state.engine.dispose()
