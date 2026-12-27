import pytest

from scout.career import classify_profile_evidence
from scout.career_extract import (
    EXTRACTION_CHAIN,
    EvidenceSpan,
    ExtractionLimitError,
    RequirementMention,
    SalaryRange,
    extract_vacancy,
    parse_vacancy_text,
)
from scout.contacts import trim_quote_contacts
from scout.corpus.generator import load_corpus
from scout.skills import match_skills, skill_by_id


def _doc(slug: str):
    for doc in load_corpus():
        if doc.slug == slug:
            return doc
    raise AssertionError(f"missing corpus document {slug}")


def _skills(text: str) -> list[str]:
    return [item.skill_id for item in match_skills(text)]


def test_sentence_boundaries_isolate_alternatives() -> None:
    for tail in ("SQL is mandatory.", "SQL or Kotlin."):
        text = "Required:\n- Python or Java. " + tail
        outcome = extract_vacancy(text, title="Engineer", metadata={})
        items = {item.skill_id: item for item in outcome.extraction.requirements}
        assert items["python"].group_id == items["java"].group_id is not None
        sql = items["sql"]
        assert sql.group_id != items["java"].group_id
        assert text[sql.evidence.match_char_start : sql.evidence.match_char_end] == "SQL"
        if "kotlin" in items:
            assert sql.group_id == items["kotlin"].group_id is not None
        else:
            assert sql.group_id is None and not sql.review_required


def test_dictionary_boundaries_and_versioned_revision() -> None:
    assert skill_by_id("rag") is not None
    assert _skills("Java and JavaScript are different") == ["java", "javascript"]
    assert _skills("LangChain and LangGraph orchestration") == ["langchain", "langgraph"]
    assert _skills("C#, C++, .NET and Node.js") == ["csharp", "cpp", "dotnet", "nodejs"]
    assert _skills("SQL Server queries") == ["sql_server"]
    assert _skills("Go platform and go to market") == ["go"]
    assert _skills("ASP.NET and VB.NET") == ["dotnet", "dotnet"]


def test_pydantic_schema_and_langchain_chain_reject_bad_payloads() -> None:
    span = EvidenceSpan(
        char_start=0,
        char_end=6,
        match_char_start=0,
        match_char_end=6,
        quote="Python",
    )
    mention = RequirementMention(
        skill_id="python",
        skill_label="Python",
        priority="required",
        level="working",
        evidence=span,
    )
    assert mention.skill_id == "python"
    from uuid import uuid4

    with pytest.raises(ValueError):
        RequirementMention(
            skill_id="python",
            skill_label="Python",
            priority="required",
            evidence=span,
            group_id=uuid4(),
        )
    with pytest.raises(ValueError):
        EvidenceSpan(char_start=0, char_end=3, match_char_start=0, match_char_end=6, quote="Py")
    with pytest.raises(ValueError):
        SalaryRange(amount_min=10, amount_max=5, currency="USD")
    assert EXTRACTION_CHAIN is not None


def test_control_a_and_b_raw_text_extraction() -> None:
    a = extract_vacancy(
        _doc("vacancy-control-a").content,
        title=_doc("vacancy-control-a").title,
        metadata=_doc("vacancy-control-a").metadata,
    )
    b = extract_vacancy(
        _doc("vacancy-control-b").content,
        title=_doc("vacancy-control-b").title,
        metadata=_doc("vacancy-control-b").metadata,
    )
    assert a.extraction.role == "Applied AI Engineer"
    assert a.extraction.employer == "Northwind Analytics"
    assert a.extraction.work_mode == "hybrid"
    assert a.extraction.language == "en"
    assert a.extraction.posted_at is not None
    assert a.extraction.posted_at.isoformat() == "2026-11-03"
    assert a.extraction.salary is not None
    assert a.extraction.salary.currency == "USD"
    assert sorted(
        {(item.skill_id, item.priority, item.review_required) for item in a.extraction.requirements}
    ) == [("python", "required", False), ("rag", "preferred", False)]
    assert all(not item.review_required for item in a.extraction.requirements)
    assert sorted(
        {(item.skill_id, item.priority, item.review_required) for item in b.extraction.requirements}
    ) == [
        ("postgresql", "preferred", False),
        ("python", "required", False),
        ("rag", "required", False),
    ]
    assert all(not item.review_required for item in b.extraction.requirements)


def test_alternatives_priority_conflict_and_review_required() -> None:
    text = (
        "Acme Corp is hiring a Platform Engineer for backend systems.\n\n"
        "Work mode: remote. Posted: 2026-11-01.\n\n"
        "Requirements (required):\n"
        "- Java or Kotlin for backend services.\n"
        "- Python and (Java or Kotlin) for tooling.\n"
        "- Python engineering experience.\n"
        "- SQL or (Java or Kotlin) legacy.\n"
        "- Go or (Java or Kotlin malformed.\n\n"
        "Nice to have (preferred):\n"
        "- Java application tuning.\n"
        "- Python scripting.\n"
    )
    outcome = extract_vacancy(text, title="Platform Engineer — Acme Corp", metadata={})
    extraction = outcome.extraction
    by_skill: dict[str, list[RequirementMention]] = {}
    for mention in extraction.requirements:
        by_skill.setdefault(mention.skill_id, []).append(mention)
    java = by_skill["java"]
    assert any(item.group_id is not None for item in java)
    assert any(item.alternative_index == 0 for item in java)
    kotlin = by_skill["kotlin"]
    assert any(item.group_id is not None for item in kotlin)
    assert any(item.review_required for item in kotlin)
    assert all(item.review_required for item in by_skill["go"])
    assert extraction.role == "Platform Engineer"
    assert extraction.employer == "Acme Corp"
    assert extraction.work_mode == "remote"


def test_deep_nested_parentheses_become_review_required_not_recursion_error() -> None:
    line = "(" * 500 + "Python" + ")" * 500
    text = (
        "Deep Co is hiring a Backend Engineer for services.\n\n"
        "Requirements (required):\n"
        f"- {line}.\n"
    )
    outcome = extract_vacancy(text, title="Deep Engineer — Deep Co", metadata={})
    mentions = outcome.extraction.requirements
    assert mentions
    assert all(item.skill_id == "python" for item in mentions)
    assert all(item.review_required for item in mentions)
    assert all(item.evidence.quote for item in mentions)


def test_level_boundaries_do_not_split_skill_names() -> None:
    text = (
        "Dot Co is hiring a Platform Engineer for services.\n\n"
        "Work mode: remote. Posted: 2026-11-01.\n\n"
        "Requirements (required):\n"
        "- Node.js expert.\n"
        "- React.js expert.\n"
        "- .NET expert.\n"
        "- Node.js basics.\n"
    )
    outcome = extract_vacancy(text, title="Platform Engineer — Dot Co", metadata={})
    levels = {(item.skill_id, item.level) for item in outcome.extraction.requirements}
    assert ("nodejs", "strong") in levels
    assert ("react", "strong") in levels
    assert ("dotnet", "strong") in levels
    assert ("nodejs", "basic") in levels


def test_parenthetical_prose_malformed_group_and_salary_bounds() -> None:
    text = (
        "Scope Co is hiring a Backend Engineer for services.\n\n"
        "Salary: $100k–$150k.\n\n"
        "Requirements (required):\n"
        "- Python and (Java or or Kotlin).\n"
        "- Go (written and spoken).\n"
    )
    outcome = extract_vacancy(text, title="Backend Engineer — Scope Co", metadata={})
    assert outcome.extraction.salary is not None
    assert outcome.extraction.salary.amount_min == 100000
    assert outcome.extraction.salary.amount_max == 150000
    assert outcome.extraction.salary.currency == "USD"
    by_skill: dict[str, list[RequirementMention]] = {}
    for mention in outcome.extraction.requirements:
        by_skill.setdefault(mention.skill_id, []).append(mention)
    python = by_skill["python"]
    assert len(python) == 1
    assert not python[0].review_required
    assert python[0].group_id is None
    assert python[0].priority == "required"
    for skill_id in ("java", "kotlin"):
        assert all(item.review_required for item in by_skill[skill_id])
        assert all(item.group_id is None for item in by_skill[skill_id])
    go = by_skill["go"]
    assert len(go) == 1
    assert not go[0].review_required
    assert go[0].priority == "required"


def test_salary_ignores_currencyless_preceding_number() -> None:
    outcome = extract_vacancy(
        "Salary Co is hiring a Backend Engineer for services.\n\n"
        "Salary: 2026 base $120k.\n\n"
        "Requirements (required):\n"
        "- Python.\n",
        title="Backend Engineer — Salary Co",
        metadata={},
    )
    assert outcome.extraction.salary is not None
    assert outcome.extraction.salary.amount_min == 120000
    assert outcome.extraction.salary.amount_max is None
    assert outcome.extraction.salary.currency == "USD"


def test_salary_adjacent_currency_prefix_and_shared_range_multiplier() -> None:
    adjacent = extract_vacancy(
        "Adjacent Co is hiring a Backend Engineer for services.\n\n"
        "Salary: 2026 $120k.\n\n"
        "Requirements (required):\n"
        "- Python.\n",
        title="Backend Engineer — Adjacent Co",
        metadata={},
    )
    assert adjacent.extraction.salary is not None
    assert adjacent.extraction.salary.amount_min == 120000
    assert adjacent.extraction.salary.amount_max is None
    assert adjacent.extraction.salary.currency == "USD"
    shared = extract_vacancy(
        "Shared Co is hiring a Backend Engineer for services.\n\n"
        "Salary: $120–150k.\n\n"
        "Requirements (required):\n"
        "- Python.\n",
        title="Backend Engineer — Shared Co",
        metadata={},
    )
    assert shared.extraction.salary is not None
    assert shared.extraction.salary.amount_min == 120000
    assert shared.extraction.salary.amount_max == 150000
    assert shared.extraction.salary.currency == "USD"
    mixed = extract_vacancy(
        "Mixed Co is hiring a Backend Engineer for services.\n\n"
        "Salary: $120k–$150,000.\n\n"
        "Requirements (required):\n"
        "- Python.\n",
        title="Backend Engineer — Mixed Co",
        metadata={},
    )
    assert mixed.extraction.salary is not None
    assert mixed.extraction.salary.amount_min == 120000
    assert mixed.extraction.salary.amount_max == 150000
    assert mixed.extraction.salary.currency == "USD"


def test_salary_decimal_formats_and_rejection() -> None:
    decimal_usd = extract_vacancy(
        "Decimal Co is hiring a Backend Engineer for services.\n\n"
        "Salary: 5,000.00 USD.\n\n"
        "Requirements (required):\n"
        "- Python.\n",
        title="Backend Engineer — Decimal Co",
        metadata={},
    )
    assert decimal_usd.extraction.salary is not None
    assert decimal_usd.extraction.salary.amount_min == 5000
    assert decimal_usd.extraction.salary.amount_max is None
    assert decimal_usd.extraction.salary.currency == "USD"
    decimal_k = extract_vacancy(
        "Decimal K Co is hiring a Backend Engineer for services.\n\n"
        "Salary: USD 120.5k.\n\n"
        "Requirements (required):\n"
        "- Python.\n",
        title="Backend Engineer — Decimal K Co",
        metadata={},
    )
    assert decimal_k.extraction.salary is not None
    assert decimal_k.extraction.salary.amount_min == 120500
    assert decimal_k.extraction.salary.amount_max is None
    assert decimal_k.extraction.salary.currency == "USD"
    rejected = extract_vacancy(
        "Fraction Co is hiring a Backend Engineer for services.\n\n"
        "Salary: USD 5,000.005.\n\n"
        "Requirements (required):\n"
        "- Python.\n",
        title="Backend Engineer — Fraction Co",
        metadata={},
    )
    assert rejected.extraction.salary is None


def test_salary_currency_mismatch_is_ignored() -> None:
    outcome = extract_vacancy(
        "Mismatch Co is hiring a Backend Engineer for services.\n\n"
        "Salary: $100k–€150k.\n\n"
        "Requirements (required):\n"
        "- Python.\n",
        title="Backend Engineer — Mismatch Co",
        metadata={},
    )
    assert outcome.extraction.salary is None


def test_contact_matches_are_excluded_from_requirement_mentions() -> None:
    outcome = extract_vacancy(
        "Contact Co is hiring a Backend Engineer for services.\n\n"
        "Requirements (required):\n"
        "- Python, contact rag@example.org.\n",
        title="Backend Engineer — Contact Co",
        metadata={},
    )
    mentions = outcome.extraction.requirements
    assert {item.skill_id for item in mentions} == {"python"}


def test_negated_required_heading_stops_previous_required_section() -> None:
    outcome = extract_vacancy(
        "Sections Co is hiring a Backend Engineer for services.\n\n"
        "Required:\n"
        "- Python engineering experience.\n\n"
        "Not required:\n"
        "- Docker basics.\n",
        title="Backend Engineer — Sections Co",
        metadata={},
    )
    mentions = outcome.extraction.requirements
    assert mentions
    assert {item.skill_id for item in mentions} == {"python"}
    assert all(item.priority == "required" for item in mentions)


def test_either_expression_keeps_direct_operand() -> None:
    outcome = extract_vacancy(
        "Either Co is hiring a Backend Engineer for services.\n\n"
        "Requirements (required):\n"
        "- Python and either Java or Kotlin.\n",
        title="Backend Engineer — Either Co",
        metadata={},
    )
    mentions = outcome.extraction.requirements
    by_skill: dict[str, list[RequirementMention]] = {}
    for item in mentions:
        by_skill.setdefault(item.skill_id, []).append(item)
    python = by_skill["python"]
    assert len(python) == 1
    assert not python[0].review_required
    assert python[0].group_id is None
    java = by_skill["java"][0]
    kotlin = by_skill["kotlin"][0]
    assert java.group_id is not None
    assert java.group_id == kotlin.group_id
    assert {java.alternative_index, kotlin.alternative_index} == {0, 1}


def test_either_pairs_and_semicolon_expressions() -> None:
    outcome = extract_vacancy(
        "Groups Co is hiring a Backend Engineer for services.\n\n"
        "Requirements (required):\n"
        "- Python; Java or Kotlin.\n"
        "- Either Docker or Kubernetes, and either Go or FastAPI.\n",
        title="Backend Engineer — Groups Co",
        metadata={},
    )
    by_skill: dict[str, RequirementMention] = {
        item.skill_id: item for item in outcome.extraction.requirements
    }
    python = by_skill["python"]
    assert not python.review_required
    assert python.group_id is None
    java = by_skill["java"]
    kotlin = by_skill["kotlin"]
    assert java.group_id is not None
    assert java.group_id == kotlin.group_id
    assert not java.review_required and not kotlin.review_required
    docker = by_skill["docker"]
    kubernetes = by_skill["kubernetes"]
    go = by_skill["go"]
    fastapi = by_skill["fastapi"]
    assert docker.group_id is not None
    assert docker.group_id == kubernetes.group_id
    assert go.group_id is not None
    assert go.group_id == fastapi.group_id
    assert docker.group_id != go.group_id
    assert all(not item.review_required for item in (docker, kubernetes, go, fastapi))


def test_malformed_second_segment_does_not_cancel_first() -> None:
    outcome = extract_vacancy(
        "Segments Co is hiring a Backend Engineer for services.\n\n"
        "Requirements (required):\n"
        "- Python; (Java or Kotlin.\n",
        title="Backend Engineer — Segments Co",
        metadata={},
    )
    by_skill: dict[str, RequirementMention] = {
        item.skill_id: item for item in outcome.extraction.requirements
    }
    assert not by_skill["python"].review_required
    assert by_skill["python"].group_id is None
    assert by_skill["java"].review_required
    assert by_skill["kotlin"].review_required


def test_local_priority_overrides_and_unknown_section_reset() -> None:
    outcome = extract_vacancy(
        "Override Co is hiring a Backend Engineer for services.\n\n"
        "Required:\n"
        "- Python is not required.\n"
        "- RAG (optional).\n\n"
        "Our stack:\n"
        "- Docker.\n",
        title="Backend Engineer — Override Co",
        metadata={},
    )
    mentions = outcome.extraction.requirements
    assert {item.skill_id for item in mentions} == {"python", "rag"}
    assert all(item.review_required for item in mentions)
    assert all(item.group_id is None for item in mentions)


def test_local_priority_overrides_apply_per_segment_and_reject_strictly() -> None:
    outcome = extract_vacancy(
        "Override Co is hiring a Backend Engineer for services.\n\n"
        "Required:\n"
        "- Python required; RAG optional.\n"
        "- Java is not strictly required.\n"
        "- Go; SQL optional.\n"
        "  1. Kotlin required; C# optional.\n"
        "- Go (preferred).\n",
        title="Backend Engineer — Override Co",
        metadata={},
    )
    by_skill: dict[str, list[RequirementMention]] = {}
    for mention in outcome.extraction.requirements:
        by_skill.setdefault(mention.skill_id, []).append(mention)
    assert sorted(by_skill) == [
        "csharp",
        "go",
        "java",
        "kotlin",
        "python",
        "rag",
        "sql",
    ]
    for direct_skill in ("python", "go", "kotlin"):
        direct = by_skill[direct_skill][0]
        assert not direct.review_required
        assert direct.priority == "required"
        assert direct.group_id is None
    for local_skill in ("rag", "java", "sql", "csharp"):
        assert all(item.review_required for item in by_skill[local_skill])
        assert all(item.group_id is None for item in by_skill[local_skill])
    assert all(item.review_required for item in by_skill["go"][1:])


def test_local_priority_overrides_respect_sentence_and_tech_boundaries() -> None:
    outcome = extract_vacancy(
        "Sentence Co is hiring a Backend Engineer for services.\n\n"
        "Required:\n"
        "- Python required. RAG optional.\n"
        "- Node.js required. SQL optional.\n"
        "- Go (required) and Docker? Kotlin optional.\n",
        title="Backend Engineer — Sentence Co",
        metadata={},
    )
    by_skill: dict[str, list[RequirementMention]] = {}
    for mention in outcome.extraction.requirements:
        by_skill.setdefault(mention.skill_id, []).append(mention)
    for skill in ("python", "nodejs", "sql", "go", "docker", "kotlin", "rag"):
        assert skill in by_skill
    for direct_skill in ("python", "nodejs", "go", "docker"):
        assert not by_skill[direct_skill][0].review_required
    for local_skill in ("rag", "sql", "kotlin"):
        assert all(item.review_required for item in by_skill[local_skill])
    abbreviated = extract_vacancy(
        "Required:\n- Optional skills, e.g. Python and SQL",
        title="Backend Engineer",
        metadata={},
    )
    by_abbreviated: dict[str, list[RequirementMention]] = {}
    for mention in abbreviated.extraction.requirements:
        by_abbreviated.setdefault(mention.skill_id, []).append(mention)
    for skill in ("python", "sql"):
        assert all(item.review_required for item in by_abbreviated[skill])


def test_priority_segment_abbreviation_scan_is_linear() -> None:
    import time

    def median_seconds(text: str) -> float:
        samples: list[float] = []
        for _ in range(3):
            started = time.perf_counter()
            parse_vacancy_text(text)
            samples.append(time.perf_counter() - started)
        return sorted(samples)[1]

    small = "Required:\n- Python " + ". " * 1000
    large = "Required:\n- Python " + ". " * 2000
    small_time = median_seconds(small)
    large_time = median_seconds(large)
    assert large_time < small_time * 3 + 0.05


def test_tech_slash_names_are_not_contacts_or_missing_mentions() -> None:
    outcome = extract_vacancy(
        "Tech Co is hiring a Platform Engineer for services.\n\n"
        "Requirements (required):\n"
        "- Node.js/Python and React.js/TypeScript.\n"
        "- ML.NET/Python.\n"
        "- Node.js/Python/SQL and ASP.NET/REST.\n"
        "- Node.js/Python?\n"
        "- ASP.NET/C# and Node.js/C#/SQL.\n"
        "- Node.js/(Python) and Node.js/(Python/SQL) and Node.js/(Python.).\n"
        "- [Node.js/Python] and {Node.js/Python/SQL}.\n"
        "- Node.js/Express.js and ASP.NET/Core.\n"
        "- Node.js/TypeScript,React and Node.js/Python;SQL.\n",
        title="Platform Engineer — Tech Co",
        metadata={},
    )
    assert {item.skill_id for item in outcome.extraction.requirements} == {
        "csharp",
        "dotnet",
        "nodejs",
        "python",
        "react",
        "sql",
        "typescript",
    }
    assert sum(1 for item in outcome.extraction.requirements if item.skill_id == "python") == 10


def test_role_article_does_not_truncate_android_title() -> None:
    outcome = extract_vacancy(
        "Acme is hiring Android Developer for mobile apps.\n\n"
        "Requirements (required):\n"
        "- Python engineering experience.\n",
        title="Android Developer — Acme",
        metadata={},
    )
    assert outcome.extraction.employer == "Acme"
    assert outcome.extraction.role == "Android Developer"


def test_negated_required_heading_is_preferred() -> None:
    outcome = extract_vacancy(
        "Heading Co is hiring a Backend Engineer for services.\n\n"
        "Preferred but not required:\n"
        "- Python engineering experience.\n",
        title="Backend Engineer — Heading Co",
        metadata={},
    )
    mentions = outcome.extraction.requirements
    assert mentions
    assert all(item.priority == "preferred" for item in mentions)


def test_requirement_mention_limit_is_checked_before_line_parsing() -> None:
    text = (
        "Many Co is hiring a Backend Engineer for services.\n\n"
        "Requirements (required):\n"
        "- " + ", ".join(["Python"] * 501) + ".\n"
    )
    with pytest.raises(ExtractionLimitError):
        extract_vacancy(text, title="Many Engineer — Many Co", metadata={})


def test_skill_limit_short_circuits_long_repeated_line() -> None:
    assert len(match_skills("Go " * 20000, limit=501)) == 501
    text = (
        "Many Co is hiring a Backend Engineer for services.\n\n"
        "Requirements (required):\n"
        "- " + "Go " * 20000 + ".\n"
    )
    with pytest.raises(ExtractionLimitError):
        extract_vacancy(text, title="Many Engineer — Many Co", metadata={})


def test_long_requirement_line_computes_two_mentions_and_quotes() -> None:
    text = (
        "Long Co is hiring a Backend Engineer for services.\n\n"
        "Requirements (required):\n"
        "- " + "a" * 8000 + " Python and Java.\n"
    )
    outcome = extract_vacancy(text, title="Long Engineer — Long Co", metadata={})
    skills = {item.skill_id for item in outcome.extraction.requirements}
    assert skills == {"python", "java"}
    assert all(item.evidence.quote for item in outcome.extraction.requirements)


def test_trim_quote_contacts_handles_overlapping_contact_spans() -> None:
    text = "Contact: https://t.me/6123456789 for Python projects"
    match_start = text.index("Python")
    match_end = match_start + len("Python")
    quote_start, quote_end = trim_quote_contacts(
        text,
        4,
        len(text),
        match_start,
        match_end,
        1000,
    )
    assert quote_start <= match_start
    assert quote_end >= match_end
    assert quote_end - quote_start <= 1000


def test_profile_classification_clause_action_and_guards() -> None:
    def cls(sentence: str, kind: str, skill: str = "rag") -> str:
        matches = [item for item in match_skills(sentence) if item.skill_id == skill]
        assert matches, sentence
        match = matches[0]
        return classify_profile_evidence(sentence, kind, match.start, match.end)

    assert (
        cls("Retrieval-augmented generation (RAG): no commercial experience claimed.", "resume")
        == "negative"
    )
    assert cls("No RAG components are used in this project.", "project") == "negative"
    assert cls("Completed a RAG course.", "resume") == "learning_only"
    assert cls("Built RAG prototype.", "course") == "learning_only"
    assert cls("Interested in RAG.", "resume") == "intention"
    assert cls("I will build a RAG pipeline.", "resume") == "intention"
    assert cls("I'll build a RAG pipeline.", "resume") == "intention"
    assert cls("I’ll build a RAG pipeline.", "resume") == "intention"
    assert cls("I'd build a RAG pipeline.", "resume") == "intention"
    assert cls("I’d build a RAG pipeline.", "resume") == "intention"
    assert cls("Can you build a RAG pipeline?", "resume") == "unclassified"
    assert cls("Can you build a RAG pipeline", "resume") == "unclassified"
    assert cls("I plan to: build a RAG pipeline.", "resume") == "intention"
    assert cls("I intend to build a RAG pipeline.", "resume") == "intention"
    assert cls("I need to build a RAG pipeline.", "resume") == "intention"
    assert cls("I was asked to build a RAG pipeline.", "resume") == "unclassified"
    assert cls("I can build a RAG pipeline.", "resume") == "intention"
    assert cls("Built dashboards for rag@example.org.", "resume") == "unclassified"
    assert cls("Built dashboards for https://example.org/RAG", "resume") == "unclassified"
    assert cls("My colleague built a RAG pipeline.", "resume") == "unclassified"
    assert cls("- My colleague built a RAG pipeline.", "resume") == "unclassified"
    assert cls("Previously, my colleague built a RAG pipeline.", "resume") == "unclassified"
    assert cls("I watched my colleague build a RAG pipeline.", "resume") == "unclassified"
    assert cls("I have yet to build a RAG pipeline.", "resume") == "intention"
    assert cls("I was considering building a RAG pipeline.", "resume") == "intention"
    assert cls("I was about to build a RAG pipeline.", "resume") == "intention"
    assert cls("I am ready to build a RAG pipeline.", "resume") == "intention"
    assert cls("I am preparing to build a RAG pipeline.", "resume") == "intention"
    assert cls("A developer built a RAG pipeline.", "resume") == "unclassified"
    assert cls("Alice built a RAG pipeline.", "resume") == "unclassified"
    assert cls("Alice has built a RAG pipeline.", "resume") == "unclassified"
    assert cls("Alice successfully built a RAG pipeline.", "resume") == "unclassified"
    assert cls("Alice has successfully built a RAG pipeline.", "resume") == "unclassified"
    assert cls("The RAG pipeline was built by a senior engineer.", "resume") == "unclassified"
    assert cls("I built a RAG pipeline by hand.", "resume") == "resume_experience"
    assert cls("I built a RAG pipeline by combining tools.", "resume") == "resume_experience"
    assert cls("I built a RAG pipeline by fine-tuning a model.", "resume") == "resume_experience"
    assert cls("The RAG pipeline was built by hand by Alice.", "resume") == "unclassified"
    assert cls("The RAG pipeline was built by the design team.", "resume") == "unclassified"
    assert cls("The RAG pipeline was built by a consulting firm.", "resume") == "unclassified"
    assert cls("The RAG pipeline was built by a Python contractor.", "resume") == "unclassified"
    assert cls("The RAG pipeline was built by testing specialists.", "resume") == "unclassified"
    assert cls("The RAG pipeline was built by Working Group members.", "resume") == "unclassified"
    assert (
        cls("I built a RAG pipeline by fine-tuning a model on company data.", "resume")
        == "resume_experience"
    )
    assert cls("I built a RAG pipeline by using client feedback.", "resume") == "resume_experience"
    assert (
        cls("The RAG pipeline was built by a consulting firm last year.", "resume")
        == "unclassified"
    )
    assert cls("The RAG pipeline was built by Alice using Python.", "resume") == "unclassified"
    assert (
        cls("I built a RAG pipeline by working with a consultant.", "resume") == "resume_experience"
    )
    assert cls("The RAG pipeline was built entirely by Alice.", "resume") == "unclassified"
    assert cls("I saw a RAG pipeline built by Alice.", "resume") == "unclassified"
    assert cls("As a developer I built a RAG pipeline.", "resume") == "resume_experience"
    assert cls("RAG pipeline built by my colleague.", "resume") == "unclassified"
    assert cls("Design experience with RAG required.", "resume") == "unclassified"
    assert cls("Design of RAG systems.", "resume") == "unclassified"
    assert cls("Design patterns for RAG.", "resume") == "unclassified"
    assert cls("I read a design document about RAG.", "resume") == "unclassified"
    assert cls("I read design documents about RAG.", "resume") == "unclassified"
    assert cls("I like design patterns for RAG.", "resume") == "unclassified"
    assert cls("I often design RAG systems.", "resume") == "resume_experience"
    assert cls("I apply design patterns for RAG.", "resume") == "unclassified"
    assert cls("We regularly design RAG systems.", "resume") == "resume_experience"
    assert cls("I design RAG systems.", "resume") == "resume_experience"
    assert cls("I built dashboards and the vacancy requires RAG.", "resume") == "unclassified"
    assert cls("I built dashboards and RAG is required.", "resume") == "unclassified"
    assert (
        cls("I built dashboards for person@example.org. RAG experience required.", "resume")
        == "unclassified"
    )
    assert cls("Work experience with RAG required.", "resume") == "unclassified"
    assert cls("Built Python services; never used RAG.", "resume", "python") == "resume_experience"
    assert cls("Built Python services; never used RAG.", "resume", "rag") == "negative"
    assert cls("Lead Python Developer", "resume", "python") == "unclassified"
    assert cls("I failed to build a RAG pipeline.", "resume") == "negative"
    assert cls("I haven’t used RAG.", "resume") == "negative"
    assert cls("She hasn't used RAG.", "resume") == "negative"
    assert cls("I didn’t use RAG.", "resume") == "negative"
    assert cls("RAG project ideas.", "resume") == "unclassified"
    assert cls("RAG experience required.", "resume") == "unclassified"
    assert cls("Created a list of RAG project ideas.", "resume") == "unclassified"
    assert cls("Built RAG evaluation pipeline.", "resume") == "resume_experience"
    assert cls("Used RAG in production.", "project") == "project_practice"
    assert cls("Built Python services; RAG skills.", "resume") == "unclassified"
    assert cls("Built Python services; RAG skills.", "resume", "python") == "resume_experience"
    assert cls("Built Python services and RAG skills.", "resume") == "unclassified"
    assert (
        cls("automated CSV and SQL reports with Python", "resume", "python") == "resume_experience"
    )
    assert cls("Python scripts that validate CSV files", "project", "python") == "project_practice"
    assert (
        cls("TaskFlow project written in TypeScript.", "project", "typescript")
        == "project_practice"
    )
    assert cls("Создал RAG пайплайн для поиска.", "resume") == "resume_experience"
