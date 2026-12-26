from tests.s02_support import OWNER_A, create_workspace, import_source
from tests.s07_support import create_report, s07_app
from tests.support import asgi_client


async def test_profile_course_intent_future_and_shared_verb_not_confirming(
    test_url: str, tmp_path
) -> None:
    app = s07_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S07 profile rules")
        await import_source(
            client,
            space["id"],
            kind="vacancy",
            title="Profile rules vacancy",
            content=(
                "Profile Co is hiring an AI Engineer for search.\n\n"
                "Work mode: remote. Posted: 2026-11-01.\n\n"
                "Requirements (required):\n"
                "- Python engineering experience.\n"
                "- RAG evaluation experience.\n"
            ),
            metadata={"language": "en"},
        )
        await import_source(
            client,
            space["id"],
            kind="resume",
            title="Resume rules",
            content=(
                "Summary\n"
                "Completed a RAG course.\n"
                "RAG project ideas.\n"
                "RAG experience required.\n"
                "Interested in RAG.\n"
                "I plan to: build a RAG pipeline.\n"
                "I intend to build a RAG pipeline.\n"
                "I need to build a RAG pipeline.\n"
                "I was asked to build a RAG pipeline.\n"
                "I can build a RAG pipeline.\n"
                "Built dashboards for rag@example.org.\n"
                "Design experience with RAG required.\n"
                "Design of RAG systems.\n"
                "I built dashboards and the vacancy requires RAG.\n"
                "I built dashboards and RAG is required.\n"
                "I built dashboards for person@example.org. RAG experience required.\n"
                "Work experience with RAG required.\n"
                "I will build a RAG pipeline.\n"
                "Lead Python Developer\n"
                "I failed to build a RAG pipeline.\n"
                "Built Python services; RAG skills.\n" + ("RAG " * 400).strip() + "\n"
            ),
            metadata={"language": "en"},
        )
        await import_source(
            client,
            space["id"],
            kind="project",
            title="Project rules",
            content=(
                "Project notes\n"
                "Built Python services and RAG skills.\n"
                "Created a list of RAG project ideas.\n"
                "No RAG components are used in this project.\n"
            ),
            metadata={"language": "en"},
        )
        report = await create_report(client, space["id"], "profile-rules-1")
        rag = next(item for item in report["skills"] if item["skill_id"] == "rag")
        assert rag["profile_status"] == "not_confirmed"
        assert rag["required_count"] == 1
        assert rag["profile_evidence"]
        assert all(
            item["classification"] in {"learning_only", "negative", "intention", "unclassified"}
            for item in rag["profile_evidence"]
        )
        assert any(item["classification"] == "learning_only" for item in rag["profile_evidence"])
        assert not any(
            item["classification"] in {"resume_experience", "project_practice"}
            for item in rag["profile_evidence"]
        )
        python = next(item for item in report["skills"] if item["skill_id"] == "python")
        assert python["profile_status"] == "confirmed"
        assert any(
            item["classification"] in {"resume_experience", "project_practice"}
            for item in python["profile_evidence"]
        )
        assert not any(
            item["classification"] in {"resume_experience", "project_practice"}
            and "Lead Python Developer" in item["quote"]
            for item in python["profile_evidence"]
        )
    await app.state.engine.dispose()


async def test_profile_merges_positive_and_unclassified_mentions_in_same_quote(
    test_url: str, tmp_path
) -> None:
    app = s07_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S07 profile merge")
        await import_source(
            client,
            space["id"],
            kind="vacancy",
            title="Merge profile vacancy",
            content=(
                "Merge Co is hiring an AI Engineer for search.\n\n"
                "Work mode: remote. Posted: 2026-11-01.\n\n"
                "Requirements (required):\n"
                "- RAG evaluation experience.\n"
            ),
            metadata={"language": "en"},
        )
        await import_source(
            client,
            space["id"],
            kind="resume",
            title="Resume merge",
            content="Summary\nRAG skills; built a RAG pipeline.\n",
            metadata={"language": "en"},
        )
        report = await create_report(client, space["id"], "profile-merge-1")
        rag = next(item for item in report["skills"] if item["skill_id"] == "rag")
        assert rag["profile_status"] == "confirmed"
        assert any(
            item["classification"] == "resume_experience" for item in rag["profile_evidence"]
        )
    await app.state.engine.dispose()
