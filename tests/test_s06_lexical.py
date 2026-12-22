from uuid import UUID

from sqlalchemy import select

from scout.lexical import (
    MAX_LEXICAL_SPAN_BYTES,
    analyze_text,
    build_chunk_lexical_metadata,
    query_spans,
    query_terms,
    searchable_heading,
)
from scout.models import Chunk
from tests.s02_support import OWNER_A, create_workspace
from tests.s05_support import ask_question, run_run_steps
from tests.s06_support import indexed_source, s06_app, search
from tests.support import asgi_client


def _tokens(text: str) -> list[str]:
    spans, _ = analyze_text(text)
    return [token for span in spans for token in span.expanded]


def _primary(text: str) -> list[str]:
    spans, _ = analyze_text(text)
    return [token for span in spans for token in span.primary]


def test_lexical_protected_names_namespaces_and_compounds() -> None:
    assert _primary("C#") == ["tcsharp"]
    assert _primary("C++") == ["tcplusplus"]
    assert _primary("C") == ["wc"]
    assert _primary(".NET") == ["tdotnet"]
    assert _primary("net") == ["wnet"]
    assert _primary("ASP.NET") == ["taspdotnet"]
    assert _tokens("ASP.NET") == ["taspdotnet", "tdotnet"]
    assert _primary("C#-developer") == ["tcsharp", "wdeveloper"]
    assert _tokens("C#-developer") == ["tcsharp", "wdeveloper"]
    assert _primary(".NET-based") == ["tdotnet", "wbased"]
    assert _primary("C/C++") == ["wc", "tcplusplus"]
    assert _primary("C#/C++") == ["tcsharp", "tcplusplus"]
    assert _primary("C#/.NET") == ["tcsharp", "tdotnet"]
    assert _primary("ASP.NET/C#") == ["taspdotnet", "tcsharp"]
    assert _primary("F#/C#") == ["tfsharp", "tcsharp"]
    assert _tokens("C#/full-stack")[:1] == ["tcsharp"]
    assert _tokens("C#/full-stack")[-2:] == ["wfull", "wstack"]
    assert _tokens("C#-full-stack")[-2:] == ["wfull", "wstack"]
    assert _tokens("ASP.NET/Node.js")[:2] == ["taspdotnet", "tdotnet"]
    assert _tokens("ASP.NET/Node.js")[-2:] == ["wnode", "wjs"]
    assert _tokens("full-stack-C#")[-1] == "tcsharp"
    assert _primary("foo|bar")[0].startswith("p")
    assert _tokens("foo|bar")[1:] == ["wfoo", "wbar"]
    assert _primary("foo&bar")[0].startswith("p")
    assert _tokens("Node.js")[1:] == ["wnode", "wjs"]
    assert "wc" not in _tokens("C#")
    assert "wc" not in _tokens("C++")
    assert "wnet" not in _tokens(".NET")
    assert "wnet" not in _tokens("ASP.NET")
    assert "wc" not in _tokens("C#-developer")
    assert "wnet" not in _tokens(".NET-based")


def test_lexical_collisions_unicode_stopwords_and_limits() -> None:
    assert _primary("tcsharp") == ["wtcsharp"]
    assert _primary("p123") == ["wp123"]
    assert query_terms("tcsharp")[0] == ["wtcsharp"]
    assert query_terms("C#")[0] == ["tcsharp"]
    assert _primary("C#.") == ["tcsharp"]
    assert query_terms("the and C#")[0] == ["tcsharp"]
    assert query_terms("the и для")[0] == []
    assert _primary("İstanbul") == ["wistanbul"]
    assert _primary("Straße") == ["wstraße"]
    assert _primary("cafe\u0301s") == ["wcafés"]
    assert _primary("x\u0301") == ["wx"]
    assert _primary("m²") == ["wm"]
    assert _primary("½") == []
    assert _primary("①") == []
    assert _primary("foo_bar")[0].startswith("p")
    assert _tokens("foo_bar")[1:] == ["wfoo", "wbar"]
    assert _primary("class_")[0].startswith("p")
    assert _tokens("class_")[1:] == ["wclass"]
    assert query_terms("is_")[0][0].startswith("p")
    assert _primary("class") == ["wclass"]
    compound_200 = "C#/" + ("a" * 197)
    compound_201 = "C#/" + ("a" * 198)
    assert len(compound_200.encode()) == 200
    assert len(compound_201.encode()) == 201
    assert _primary(compound_200)[0] == "tcsharp"
    assert _primary(compound_201) == []
    assert analyze_text(compound_201)[1] == 1
    assert query_terms("Node.js developer")[0][0].startswith("p")
    assert "wdeveloper" in query_terms("Node.js developer")[0]
    assert query_terms("C#")[2] == 0
    assert query_terms("x" * 256)[0] == []
    assert query_terms("x" * 256)[2] == 1
    assert query_terms("x" * 255)[0] == ["w" + "x" * 255]
    generic_200 = "a." * 99 + "a"
    generic_201 = "a." * 100 + "a"
    assert len(generic_200.encode()) == 199
    assert len(generic_201.encode()) == 201
    assert _primary(generic_200)
    assert _primary(generic_201) == []
    long_token = "x" * MAX_LEXICAL_SPAN_BYTES + "y"
    assert _primary(long_token) == ["w" + long_token]


def test_query_spans_preserve_protected_token_positions() -> None:
    text = "Use .NET and ASP.NET with Node.js developer."
    spans = query_spans(text)
    assert [span.display for span in spans] == [
        "use",
        ".net",
        "and",
        "asp.net",
        "with",
        "node.js",
        "developer",
    ]
    assert all(0 <= span.start < span.end <= len(text) for span in spans)
    assert text[spans[1].start : spans[1].end] == ".NET"
    assert text[spans[3].start : spans[3].end] == "ASP.NET"
    assert text[spans[5].start : spans[5].end] == "Node.js"


async def test_lexical_search_punctuation_scope_and_filters(test_url: str, tmp_path) -> None:
    app = s06_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S06 lexical")
        dotnet = await indexed_source(
            client,
            space["id"],
            kind="vacancy",
            title=".NET role",
            content="Requirements\n\nCommercial experience with .NET and C# required.",
        )
        cpp = await indexed_source(
            client,
            space["id"],
            kind="vacancy",
            title="C++ role",
            content="Requirements\n\nModern C++ and C experience required.",
        )
        dotnet_legacy = await indexed_source(
            client,
            space["id"],
            kind="note",
            title="Legacy web",
            content="Experience with ASP.NET and Node.js developer tooling.",
        )
        result = await search(
            client,
            space["id"],
            ".NET",
            strategy="lexical",
            limit=10,
        )
        assert result["retrieval_config"]["mode"] == "lexical-fts-v1"
        returned = {item["chunk_id"]: item for item in result["candidates"]}
        assert dotnet["current_version_id"] in {item["version_id"] for item in returned.values()}
        assert any(item["source_id"] == dotnet_legacy["id"] for item in returned.values())
        assert all(item["source_id"] != cpp["id"] for item in returned.values())
        assert result["diagnostics"]["lexical"]["query_terms"] == ["tdotnet"]
        assert result["diagnostics"]["counts"]["vector"] is None
        assert result["diagnostics"]["counts"]["lexical"]["pool_count"] >= 1
        csharp = await search(client, space["id"], "C#", strategy="lexical", limit=10)
        ids = {item["source_id"] for item in csharp["candidates"]}
        assert dotnet["id"] in ids
        assert cpp["id"] not in ids
        cpp_result = await search(client, space["id"], "C++", strategy="lexical", limit=10)
        assert {item["source_id"] for item in cpp_result["candidates"]} == {cpp["id"]}
        filtered = await search(
            client,
            space["id"],
            ".NET",
            strategy="lexical",
            source_ids=[dotnet["id"]],
            kinds=["vacancy"],
            limit=10,
        )
        assert filtered["candidates"]
        assert all(item["source_id"] == dotnet["id"] for item in filtered["candidates"])
        assert filtered["coverage"]["matched_sources"] == 1
        empty = await search(client, space["id"], "the and ???", strategy="lexical")
        assert empty["candidates"] == []
        assert empty["diagnostics"]["lexical"]["query_terms"] == []
        async with app.state.sessionmaker() as session:
            chunks = list((await session.execute(select(Chunk))).scalars().all())
            assert chunks
            assert all(chunk.lexical_text for chunk in chunks)
        assert str(UUID(dotnet["id"]))
    await app.state.engine.dispose()


def test_lexical_query_cap_oversized_and_sentence_edges() -> None:
    query = " ".join(f"term{i}" for i in range(40))
    terms, truncated, oversized = query_terms(query)
    assert len(terms) == 32
    assert truncated is True
    assert oversized == 0
    mixed = f"C#, {'.NET'}, {('x' * 300)}, {'y' * 255}"
    terms, truncated, oversized = query_terms(mixed)
    assert terms[:2] == ["tcsharp", "tdotnet"]
    assert truncated is False
    assert oversized == 1
    assert "w" + "y" * 255 in terms
    assert _primary("C++, C#, .NET.") == ["tcplusplus", "tcsharp", "tdotnet"]


async def test_lexical_protected_vs_plain_and_node_component_matching(
    test_url: str, tmp_path
) -> None:
    app = s06_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S06 lexical distinctions")
        plain_net = await indexed_source(
            client,
            space["id"],
            kind="note",
            title="Plain net",
            content="net framework tooling only",
        )
        aspnet = await indexed_source(
            client,
            space["id"],
            kind="note",
            title="ASP web",
            content="Build ASP.NET services and Node.js tools",
        )
        csharp = await indexed_source(
            client,
            space["id"],
            kind="note",
            title="C sharp",
            content="Commercial C#-developer with .NET-based skills",
        )
        plain_c = await indexed_source(
            client,
            space["id"],
            kind="note",
            title="Plain C",
            content="C programming language",
        )
        plain_class = await indexed_source(
            client,
            space["id"],
            kind="note",
            title="Plain class",
            content="class only",
        )
        trailing_class = await indexed_source(
            client,
            space["id"],
            kind="note",
            title="Trailing underscore",
            content="class_ only",
        )

        async def ids(query: str, **body):
            result = await search(client, space["id"], query, strategy="lexical", **body)
            return {item["source_id"] for item in result["candidates"]}

        assert await ids(".NET") == {aspnet["id"], csharp["id"]}
        assert await ids("net") == {plain_net["id"]}
        assert await ids("ASP.NET") == {aspnet["id"]}
        assert await ids("Node.js") == {aspnet["id"]}
        assert await ids("node") == {aspnet["id"]}
        assert await ids("C#") == {csharp["id"]}
        assert await ids("C") == {plain_c["id"]}
        assert await ids("C++") == set()
        assert await ids("class_") == {trailing_class["id"]}
        assert await ids("class") == {plain_class["id"], trailing_class["id"]}


async def test_heading_500_visible_and_501_hidden(test_url: str, tmp_path) -> None:
    app = s06_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S06 heading bounds")
        ok_heading = ("a " * 247) + "headok"
        bad_heading = ("a " * 247) + "headbad"
        assert len(ok_heading) == 500
        assert len(bad_heading) == 501
        body_only = "Body without the heading marker term."
        dummy = type(
            "DummyChunk",
            (),
            {"heading": bad_heading, "char_start": 0, "char_end": len(body_only)},
        )()
        metadata = build_chunk_lexical_metadata(body_only, [dummy])
        assert searchable_heading(bad_heading) == ""
        assert metadata[0][1]["heading"] == []
        assert "headbad" not in metadata[0][0]
        ok_dummy = type(
            "DummyChunk",
            (),
            {"heading": ok_heading, "char_start": 0, "char_end": len(body_only)},
        )()
        ok_metadata = build_chunk_lexical_metadata(body_only, [ok_dummy])
        assert any("headok" in token for token in ok_metadata[0][0].split())
        ok_source = await indexed_source(
            client,
            space["id"],
            kind="note",
            title="Heading 500",
            content=f"# {ok_heading}\n\nordinary body text",
        )
        bad_source = await indexed_source(
            client,
            space["id"],
            kind="note",
            title="Heading 501",
            content=f"# {bad_heading}\n\nordinary body text",
        )
        found = await search(client, space["id"], "headok", strategy="lexical", limit=10)
        assert any(item["source_id"] == ok_source["id"] for item in found["candidates"])
        assert all(item["heading"] == ok_heading for item in found["candidates"])
        hidden = await search(client, space["id"], "headbad", strategy="lexical", limit=10)
        hidden_sources = [
            item for item in hidden["candidates"] if item["source_id"] == bad_source["id"]
        ]
        assert hidden_sources
        assert all(item["heading"] is None for item in hidden_sources)
        hidden_vector = await search(
            client,
            space["id"],
            "headbad",
            strategy="vector",
            reranker="local-coverage-v1",
            limit=10,
        )
        assert hidden_vector["candidates"]
        bad_items = [
            item for item in hidden_vector["candidates"] if item["source_id"] == bad_source["id"]
        ]
        assert bad_items
        assert all(item["heading"] is None for item in bad_items)
        for item in hidden_vector["candidates"]:
            reranker = item["diagnostics"]["reranker"]
            if item["source_id"] == bad_source["id"]:
                assert reranker["heading_coverage"] == 0.0
                assert reranker["term_coverage"] > 0.0
        assert bad_source["id"] != ok_source["id"]


async def test_reference_protected_quotes_and_readable_missing_terms(
    test_url: str, tmp_path
) -> None:
    app = s06_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S06 reference protected")
        content = "C#-developer role requires .NET-based experience with Node.js and ASP.NET."
        await indexed_source(
            client, space["id"], kind="vacancy", title="Protected role", content=content
        )
        created = await ask_question(
            client,
            space["id"],
            "Where is C#-developer with .NET-based experience required?",
            "s06-ref-protected",
            strategy="lexical",
        )
        assert created.status_code == 202, created.text
        assert await run_run_steps(app) == ["ready"]
        run = (await client.get(f"/api/v1/runs/{created.json()['run_id']}")).json()
        assert run["outcome"] == "answered", run
        assert run["citations"]
        quote = run["citations"][0]["quote"]
        assert "C#-developer" in quote and ".NET-based" in quote
        assert quote in content
        partial = await indexed_source(
            client,
            space["id"],
            kind="note",
            title="Partial",
            content="C# developer wanted.",
        )
        missing = await ask_question(
            client,
            space["id"],
            "Where is C# and .NET required?",
            "s06-ref-missing",
            strategy="lexical",
            source_ids=[partial["id"]],
        )
        assert missing.status_code == 202, missing.text
        assert await run_run_steps(app) == ["ready"]
        missing_run = (await client.get(f"/api/v1/runs/{missing.json()['run_id']}")).json()
        assert missing_run["outcome"] == "answered", missing_run
        missing_text = " ".join(missing_run["missing_evidence"])
        assert ".net" in missing_text
        assert "tdotnet" not in missing_text
        assert "wrequired" not in missing_text
        long_sentence = "Intro. Python required " + ("filler " * 220) + "."
        await indexed_source(
            client, space["id"], kind="note", title="Long sentence", content=long_sentence
        )
        long_run_resp = await ask_question(
            client,
            space["id"],
            "Where is Python required?",
            "s06-ref-long-sentence",
            strategy="lexical",
        )
        assert long_run_resp.status_code == 202, long_run_resp.text
        assert await run_run_steps(app) == ["ready"]
        long_run = (await client.get(f"/api/v1/runs/{long_run_resp.json()['run_id']}")).json()
        assert long_run["outcome"] == "answered", long_run
        assert long_run["claims"]
        assert "Python required" in long_run["claims"][0]["text"]
        citation = long_run["citations"][0]
        assert citation["quote"] in long_sentence
        assert "Python required" in citation["quote"]
        assert len(citation["quote"]) <= 1000
        underscore_content = "class_ required."
        await indexed_source(
            client,
            space["id"],
            kind="note",
            title="Underscore term",
            content=underscore_content,
        )
        underscore_resp = await ask_question(
            client,
            space["id"],
            "Where is class_ required?",
            "s06-ref-underscore",
            strategy="lexical",
        )
        assert underscore_resp.status_code == 202, underscore_resp.text
        assert await run_run_steps(app) == ["ready"]
        underscore_run = (
            await client.get(f"/api/v1/runs/{underscore_resp.json()['run_id']}")
        ).json()
        assert underscore_run["outcome"] == "answered", underscore_run
        assert underscore_run["citations"]
        assert any(
            citation["quote"] == underscore_content for citation in underscore_run["citations"]
        )
    await app.state.engine.dispose()


async def test_stored_empty_spans_do_not_retokenize_db_passages(
    test_url: str, main_url: str, tmp_path
) -> None:
    from tests.support import execute_test_sql

    app = s06_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S06 empty spans")
        source = await indexed_source(
            client,
            space["id"],
            kind="vacancy",
            title="Split legacy",
            content="Commercial C# experience required.",
        )
        execute_test_sql(
            test_url,
            main_url,
            "ALTER TABLE chunks DISABLE TRIGGER trg_chunks_guard",
        )
        try:
            execute_test_sql(
                test_url,
                main_url,
                "UPDATE chunks SET lexical_spans = '{}'::jsonb WHERE source_id = "
                f"'{source['id']}'",
            )
        finally:
            execute_test_sql(
                test_url,
                main_url,
                "ALTER TABLE chunks ENABLE TRIGGER trg_chunks_guard",
            )
        vector = await search(
            client,
            space["id"],
            "C#",
            strategy="vector",
            reranker="local-coverage-v1",
            limit=5,
        )
        assert vector["candidates"]
        assert all(
            item["diagnostics"]["reranker"]["term_coverage"] == 0.0 for item in vector["candidates"]
        )
        created = await ask_question(
            client,
            space["id"],
            "Where is C# required?",
            "s06-empty-spans-q",
            strategy="vector",
        )
        assert created.status_code == 202, created.text
        assert await run_run_steps(app) == ["ready"]
        run = (await client.get(f"/api/v1/runs/{created.json()['run_id']}")).json()
        assert run["outcome"] == "insufficient_evidence", run
        assert run["citations"] == []
    await app.state.engine.dispose()
