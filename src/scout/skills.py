import re
from dataclasses import dataclass

SKILL_DICTIONARY_REV = "scout-skills-v1"
CAREER_EXTRACTOR_REV = "vacancy-rules-v1"
CAREER_SCHEMA_REV = "career-extraction-v1"


@dataclass(frozen=True, slots=True)
class SkillAlias:
    text: str
    case_sensitive: bool = False


@dataclass(frozen=True, slots=True)
class SkillDefinition:
    skill_id: str
    label: str
    aliases: tuple[SkillAlias, ...]


@dataclass(frozen=True, slots=True)
class SkillMention:
    skill_id: str
    skill_label: str
    start: int
    end: int
    matched_text: str


def _a(*texts: str) -> tuple[SkillAlias, ...]:
    return tuple(SkillAlias(text) for text in texts)


SKILLS: tuple[SkillDefinition, ...] = (
    SkillDefinition("python", "Python", _a("Python", "Python3")),
    SkillDefinition("fastapi", "FastAPI", _a("FastAPI")),
    SkillDefinition("sql", "SQL", _a("SQL")),
    SkillDefinition("sql_server", "SQL Server", _a("SQL Server", "MSSQL")),
    SkillDefinition("postgresql", "PostgreSQL", _a("PostgreSQL", "Postgres")),
    SkillDefinition("docker", "Docker", _a("Docker")),
    SkillDefinition("kubernetes", "Kubernetes", _a("Kubernetes", "K8s")),
    SkillDefinition("airflow", "Apache Airflow", _a("Apache Airflow", "Airflow")),
    SkillDefinition("dbt", "dbt", _a("dbt")),
    SkillDefinition("spark", "Apache Spark", _a("Apache Spark", "Spark")),
    SkillDefinition("pytorch", "PyTorch", _a("PyTorch")),
    SkillDefinition("typescript", "TypeScript", _a("TypeScript")),
    SkillDefinition("javascript", "JavaScript", _a("JavaScript")),
    SkillDefinition("react", "React", _a("React", "React.js", "ReactJS")),
    SkillDefinition("nodejs", "Node.js", _a("Node.js", "NodeJS")),
    SkillDefinition("vue", "Vue", _a("Vue.js", "VueJS", "Vue")),
    SkillDefinition("vite", "Vite", _a("Vite")),
    SkillDefinition("html", "HTML", _a("HTML")),
    SkillDefinition("css", "CSS", _a("CSS")),
    SkillDefinition("java", "Java", _a("Java")),
    SkillDefinition("kotlin", "Kotlin", _a("Kotlin")),
    SkillDefinition("spring_boot", "Spring Boot", _a("Spring Boot", "SpringBoot")),
    SkillDefinition("csharp", "C#", _a("C#")),
    SkillDefinition(
        "dotnet",
        ".NET",
        _a(".NET", "ASP.NET", "VB.NET", "ADO.NET", "dotnet"),
    ),
    SkillDefinition("cpp", "C++", _a("C++")),
    SkillDefinition("azure", "Azure", _a("Azure")),
    SkillDefinition("go", "Go", (SkillAlias("Go", True), SkillAlias("Golang"))),
    SkillDefinition("playwright", "Playwright", _a("Playwright")),
    SkillDefinition("pytest", "pytest", _a("pytest")),
    SkillDefinition(
        "rag",
        "RAG",
        _a(
            "retrieval-augmented generation",
            "retrieval augmented generation",
            "RAG",
        ),
    ),
    SkillDefinition("langchain", "LangChain", _a("LangChain", "Lang Chain")),
    SkillDefinition("langgraph", "LangGraph", _a("LangGraph", "Lang Graph")),
    SkillDefinition("pgvector", "pgvector", _a("pgvector")),
    SkillDefinition("rrf", "RRF", _a("Reciprocal Rank Fusion", "RRF")),
    SkillDefinition("android", "Android", _a("Android")),
    SkillDefinition("rest_api", "REST API", _a("REST API", "REST APIs")),
    SkillDefinition("jetpack_compose", "Jetpack Compose", _a("Jetpack Compose")),
    SkillDefinition("opentelemetry", "OpenTelemetry", _a("OpenTelemetry")),
    SkillDefinition("cicd", "CI/CD", _a("CI/CD", "CICD")),
    SkillDefinition("ab_testing", "A/B testing", _a("A/B testing", "AB testing")),
    SkillDefinition("terraform", "Terraform", _a("Terraform")),
)

SKILL_BY_ID: dict[str, SkillDefinition] = {skill.skill_id: skill for skill in SKILLS}


def _compile_alias(alias: SkillAlias) -> re.Pattern[str]:
    flags = re.UNICODE if alias.case_sensitive else re.UNICODE | re.IGNORECASE
    return re.compile(r"(?<![\w])" + re.escape(alias.text) + r"(?![\w])", flags)


_ALIAS_PATTERNS: tuple[tuple[SkillDefinition, re.Pattern[str]], ...] = tuple(
    (skill, _compile_alias(alias)) for skill in SKILLS for alias in skill.aliases
)


def match_skills(text: str) -> list[SkillMention]:
    candidates: list[SkillMention] = []
    for skill, pattern in _ALIAS_PATTERNS:
        for match in pattern.finditer(text):
            candidates.append(
                SkillMention(
                    skill_id=skill.skill_id,
                    skill_label=skill.label,
                    start=match.start(),
                    end=match.end(),
                    matched_text=match.group(0),
                )
            )
    candidates.sort(key=lambda item: (-(item.end - item.start), item.start, item.skill_id))
    accepted: list[SkillMention] = []
    occupied: list[tuple[int, int]] = []
    for candidate in candidates:
        if any(candidate.start < end and candidate.end > start for start, end in occupied):
            continue
        accepted.append(candidate)
        occupied.append((candidate.start, candidate.end))
    accepted.sort(key=lambda item: (item.start, item.end, item.skill_id))
    return accepted


def skill_by_id(skill_id: str) -> SkillDefinition | None:
    return SKILL_BY_ID.get(skill_id)


def skill_query_text(skill_id: str) -> str:
    skill = SKILL_BY_ID[skill_id]
    values = [skill.label] + [alias.text for alias in skill.aliases]
    unique: list[str] = []
    for value in values:
        if value not in unique:
            unique.append(value)
    return " ".join(unique)[:400]


__all__ = [
    "CAREER_EXTRACTOR_REV",
    "CAREER_SCHEMA_REV",
    "SKILLS",
    "SKILL_BY_ID",
    "SKILL_DICTIONARY_REV",
    "SkillAlias",
    "SkillDefinition",
    "SkillMention",
    "match_skills",
    "skill_by_id",
    "skill_query_text",
]
