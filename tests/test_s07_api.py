import asyncio
import html
import re
from collections.abc import Callable
from typing import Any
from uuid import UUID

import pytest

from scout.career import escape_export_text, get_career_report
from scout.contacts import contact_spans
from scout.corpus.generator import load_corpus
from tests.s02_support import OWNER_A, OWNER_B, create_workspace, import_source
from tests.s07_support import create_report, get_report, patch_requirement, s07_app
from tests.support import asgi_client
from tests.test_s02_concurrency import _PausingSession


def _doc(slug: str):
    for doc in load_corpus():
        if doc.slug == slug:
            return doc
    raise AssertionError(f"missing corpus document {slug}")


async def _upload(client: Any, space_id: str, slug: str) -> dict[str, Any]:
    doc = _doc(slug)
    return await import_source(
        client,
        space_id,
        kind=doc.kind,
        title=doc.title,
        content=doc.content,
        metadata=doc.metadata,
    )


async def test_report_validation_idempotency_access_and_empty(test_url: str, tmp_path) -> None:
    app = s07_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S07 API")
        url = f"/api/v1/spaces/{space['id']}/career-reports"
        missing_key = await client.post(url, json={})
        assert missing_key.status_code == 422
        assert missing_key.json()["code"] == "validation_error"
        bad_key = await client.post(url, json={}, headers={"Idempotency-Key": "bad key"})
        assert bad_key.status_code == 422
        bad_body = await client.post(
            url,
            json={"direction": 1},
            headers={"Idempotency-Key": "api-bad-1"},
        )
        assert bad_body.status_code == 422
        extra = await client.post(
            url,
            json={"extra": "x"},
            headers={"Idempotency-Key": "api-extra-1"},
        )
        assert extra.status_code == 422
        bad_dates = await client.post(
            url,
            json={"posted_from": "2026-12-01", "posted_to": "2026-01-01"},
            headers={"Idempotency-Key": "api-dates-1"},
        )
        assert bad_dates.status_code == 422
        bad_languages = await client.post(
            url,
            json={"languages": ["en", "en"]},
            headers={"Idempotency-Key": "api-lang-1"},
        )
        assert bad_languages.status_code == 422
        empty = await client.post(
            url,
            json={},
            headers={"Idempotency-Key": "api-empty-1"},
        )
        assert empty.status_code == 201, empty.text
        empty_body = empty.json()
        assert empty_body["sample"]["valid_unique_vacancies"] == 0
        assert empty_body["skills"] == []
        assert empty_body["recommendations"] == []
        assert empty_body["versions"] == []
        export_empty = await client.get(f"/api/v1/reports/{empty_body['report_id']}/export")
        assert export_empty.status_code == 200
        assert "n/a (N=0)" in export_empty.text

        await _upload(client, space["id"], "vacancy-control-a")
        await _upload(client, space["id"], "vacancy-control-c")
        first = await create_report(client, space["id"], "api-idem-1")
        replay = await create_report(client, space["id"], "api-idem-1")
        assert replay["report_id"] == first["report_id"]
        conflict = await client.post(
            url,
            json={"languages": ["en"]},
            headers={"Idempotency-Key": "api-idem-1"},
        )
        assert conflict.status_code == 409
        assert conflict.json()["code"] == "idempotency_conflict"

        listing = await client.get(f"/api/v1/spaces/{space['id']}/career-reports")
        assert listing.status_code == 200
        assert listing.json()["pagination"]["total"] == 2
        detail = await get_report(client, first["report_id"])
        assert detail["sample"]["valid_unique_vacancies"] == 2
        skill_detail = await client.get(f"/api/v1/reports/{first['report_id']}/skills/python")
        assert skill_detail.status_code == 200
        assert skill_detail.json()["vacancies"]
        unknown_skill = await client.get(f"/api/v1/reports/{first['report_id']}/skills/nope")
        assert unknown_skill.status_code == 404
        assert unknown_skill.json()["code"] == "skill_not_found"
        unknown_report = await client.get("/api/v1/reports/00000000-0000-0000-0000-000000000000")
        assert unknown_report.status_code == 404
        assert unknown_report.json()["code"] == "report_not_found"
        unknown_export = await client.get(
            "/api/v1/reports/00000000-0000-0000-0000-000000000000/export"
        )
        assert unknown_export.status_code == 404
        unknown_req = await patch_requirement(
            client,
            "00000000-0000-0000-0000-000000000000",
            "required",
            1,
            None,
        )
        assert unknown_req.status_code == 404
        assert unknown_req.json()["code"] == "requirement_not_found"

        demo = await client.post(
            "/api/v1/spaces/270e6512-9585-5ca6-8403-da3ff8cf5ef9/career-reports",
            json={},
            headers={"Idempotency-Key": "api-demo-1"},
        )
        assert demo.status_code == 403
        assert demo.json()["code"] == "demo_workspace_read_only"
        foreign = await client.post(
            "/api/v1/spaces/00000000-0000-0000-0000-000000000123/career-reports",
            json={},
            headers={"Idempotency-Key": "api-foreign-1"},
        )
        assert foreign.status_code == 404
        assert foreign.json()["code"] == "workspace_not_found"
    await app.state.engine.dispose()

    app_b = s07_app(test_url, OWNER_B, storage_dir=tmp_path / "storage-b")
    async with asgi_client(app_b) as client_b:
        foreign_report = await client_b.get(f"/api/v1/reports/{first['report_id']}")
        assert foreign_report.status_code == 404
        assert foreign_report.json()["code"] == "report_not_found"
        foreign_req = await patch_requirement(
            client_b,
            first["report_id"],
            "required",
            1,
            None,
        )
        assert foreign_req.status_code == 404
    await app_b.state.engine.dispose()


async def test_concurrent_idempotency_and_override_lock(test_url: str, tmp_path) -> None:
    app = s07_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S07 races")
        await _upload(client, space["id"], "vacancy-control-a")

        async def make() -> dict[str, Any]:
            return await create_report(client, space["id"], "race-report-1")

        results = await asyncio.gather(make(), make())
        assert results[0]["report_id"] == results[1]["report_id"]
        report = results[0]
        detail = await client.get(
            f"/api/v1/reports/{report['report_id']}/skills/rag?limit=10&offset=0"
        )
        requirement_id = detail.json()["vacancies"][0]["requirement_id"]

        async def patch(value: str) -> Any:
            return await patch_requirement(client, requirement_id, value, 1, None)

        patched = await asyncio.gather(patch("required"), patch("preferred"))
        statuses = sorted(item.status_code for item in patched)
        assert statuses == [200, 409]
        conflict = next(item for item in patched if item.status_code == 409)
        assert conflict.json()["code"] == "requirement_version_conflict"
    await app.state.engine.dispose()


async def test_export_redacts_contacts_and_escapes_markdown_html(test_url: str, tmp_path) -> None:
    app = s07_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S07 export safety")
        evil_text = (
            "Evil Co is hiring a Backend Engineer for platform work.\n\n"
            "Work mode: remote. Posted: 2026-11-01.\n\n"
            "Requirements (required):\n"
            "- Python and <img src=x onerror=alert(1)> ![img](https://evil.example/x.png) "
            "[click](javascript:alert(1)) | pipe\n"
        )
        await import_source(
            client,
            space["id"],
            kind="vacancy",
            title="Backend Engineer - Evil Co",
            content=evil_text,
            metadata={"role": "Backend Engineer", "employer": "Evil Co"},
        )
        await import_source(
            client,
            space["id"],
            kind="resume",
            title="Resume Contact",
            content=(
                "Summary\n"
                "Built Python services; contact alice@example.com or +1 (555) 123-4567; "
                "иван@пример.рф; Contact: 6123 4567 zzcontrol; "
                "reach me at 6123 4568; Signal: 6123 4569; Signal: 6123/4570; "
                "@zzhandle https://t.me/zzchannel https://zzprofile.t.me "
                "tg://resolve?start=hello&domain=zzresolve zzplain.t.me "
                "tg://resolve?domain=zzdomain&start=hello "
                "https://www.linkedin.com/in/zzlinkedin www.instagram.com/zzinsta "
                "https://chat.whatsapp.com/zzwhatsapp https://signal.me/#eu/zzsignal "
                "https://meet.jit.si/PrivateInterviewRoom "
                "meet.jit.si/PrivateInterviewSchemeless "
                "meet.jit.si/(PrivateInterviewParen) "
                "meet.example.net/PrivateRoomNet "
                "example.md/PrivateRoomMd "
                "mailto:first.last@example.com?subject=Hello "
                "mailto:alice@example.org?subject=Interview(PrivateRoomParen) "
                "ml.net/join/PrivateRoomToken?token=sample "
                "ml.net/api/invite/PrivateRoomApi?token=sample "
                "Contact: https://example.com/room42 202 555 0146 zzcontrolone "
                "https://t.me?domain=PrivateInterviewQuery "
                "tg://resolve?text=alice@example.com&domain=zzdomain2; "
                "<img src=x onerror=alert(1)> ![img](https://evil.example/x.png) "
                "[click](javascript:alert(1)) | pipe.\n"
            ),
            metadata={"language": "en"},
        )
        report = await create_report(client, space["id"], "export-safety-1")
        report_id = report["report_id"]
        export = await client.get(f"/api/v1/reports/{report_id}/export")
        assert export.status_code == 200, export.text
        text = export.text
        unescaped = html.unescape(re.sub(r"\\(.)", r"\1", text))
        for needle in (
            "alice@example.com",
            "иван@пример.рф",
            "иван",
            "пример.рф",
            "123-4567",
            "6123",
            "4567",
            "4568",
            "4569",
            "4570",
            "@zzhandle",
            "zzhandle",
            "zzchannel",
            "zzprofile",
            "zzresolve",
            "zzplain",
            "zzdomain",
            "zzdomain2",
            "zzlinkedin",
            "zzinsta",
            "zzwhatsapp",
            "zzsignal",
            "whatsapp.com",
            "signal.me",
            "meet.jit.si",
            "PrivateInterviewRoom",
            "PrivateInterviewSchemeless",
            "PrivateInterviewParen",
            "PrivateInterviewQuery",
            "PrivateRoomNet",
            "PrivateRoomMd",
            "PrivateRoomParen",
            "PrivateRoomToken",
            "PrivateRoomApi",
            "first.last",
            "mailto:",
            "alice@example.org",
            "room42",
            "0146",
            "linkedin.com",
            "instagram.com",
            "t.me",
            "tg://",
        ):
            assert needle not in text
            assert needle not in unescaped
        assert "contact omitted" in unescaped
        assert "zzcontrol" in unescaped
        assert "<img" not in text
        assert "![img](" not in text
        assert "](https://evil.example" not in text
        assert "](javascript:" not in text
        assert "[click](javascript" not in text
        assert "<script" not in text
        assert "\\| pipe" in text or "pipe" in text
        assert "Report date (UTC)" in text
        assert "not the whole labor market" in text
    await app.state.engine.dispose()


def test_export_text_keeps_tech_slash_names() -> None:
    import time

    nested = "Node.js/" + "(" * 20000 + "Python" + ")" * 20000
    started = time.perf_counter()
    nested_escaped = escape_export_text(nested)
    assert time.perf_counter() - started < 2.0
    assert "contact omitted" not in nested_escaped
    tech = (
        "Node.js/Python and React.js/TypeScript and ASP.NET/Docker and "
        "ML.NET/Python and Node.js/NestJS and Node.js/Python/SQL and ASP.NET/REST "
        "and Node.js/Python? and ASP.NET/C# and Node.js/C#/SQL "
        "and Node.js/(Python) and Node.js/(Python/SQL) and Node.js/(Python.) "
        "and [Node.js/Python] and {Node.js/Python/SQL} "
        "and Node.js/Express.js and ASP.NET/Core and Node.js/TypeScript,React "
        "and Node.js/Python;SQL"
    )
    escaped = escape_export_text(tech)
    assert "[contact omitted]" not in escaped
    assert html.unescape(re.sub(r"\\(.)", r"\1", escaped)) == tech
    for linked in (
        "ml.net?python/sql",
        "ml.net/?python/sql",
        "ml.net:8443/python/sql",
    ):
        rendered_linked = html.unescape(re.sub(r"\\(.)", r"\1", escape_export_text(linked)))
        assert "contact omitted" in rendered_linked
        assert "ml.net" not in rendered_linked
    versions = "Python 3.11 https://example.org 2020-2024"
    rendered_versions = html.unescape(re.sub(r"\\(.)", r"\1", escape_export_text(versions)))
    assert "contact omitted" in rendered_versions
    assert "2020-2024" in rendered_versions
    before_link = html.unescape(
        re.sub(
            r"\\(.)",
            r"\1",
            escape_export_text("202 555 0146 https://example.org 2024"),
        )
    )
    assert "202 555 0146" not in before_link
    assert "2024" in before_link
    version_only = html.unescape(
        re.sub(
            r"\\(.)",
            r"\1",
            escape_export_text("Contact: 3.11 https://example.org 2024"),
        )
    )
    assert "3.11" in version_only
    assert "2024" in version_only
    assert "example.org" not in version_only
    years_only = html.unescape(
        re.sub(
            r"\\(.)",
            r"\1",
            escape_export_text("Contact: 2024 https://example.org 2025"),
        )
    )
    assert "2024" in years_only
    assert "2025" in years_only
    private_net = html.unescape(
        re.sub(
            r"\\(.)",
            r"\1",
            escape_export_text("ml.net/api/invite/PrivateRoom?token=sample"),
        )
    )
    assert "PrivateRoom" not in private_net
    assert "ml.net" not in private_net
    for private_link in (
        "192.0.2.1/join/PrivateRoomIp",
        "meet.example.org#room=PrivateRoomFragment",
        "meet.xn--p1ai/RoomTest",
        "meet.рф/RoomTestCyrillic",
        "meet.example.org./join/PrivateRoomTrailingDot",
        "call.example.भारत/join/PrivateRoomDevanagari",
        "«meet.example.org/RoomTestGuillemets»",
        "**meet.example.org/RoomTestBold**",
        "Link=meet.example.org/private-room",
        "Join—meet.example.org/private-room",
        "_meet.example.org/PrivateRoomUnderscore_",
        "__meet.example.org/PrivateRoomDunder__",
        "-meet.example.org/private-hyphen",
        "[2001:db8::1]/RoomTestIpv6",
        "_192.0.2.1/PrivateRoomIp4Underscore_",
        "__[2001:db8::1]/PrivateRoomIpv6Dunder__",
        "-[2001:db8::1]/PrivateRoomIpv6Hyphen",
        "_192.0.2.1:8080/PrivateRoomIp4Port_",
        "Link:meet.example.org:8443/PrivateRoomColonPort",
        "__[2001:db8::1]:8443/PrivateRoomIpv6Port__",
        "[::ffff:192.0.2.1]:8443/PrivateRoomEmbedded6Port",
        "meet.example.org:008443/PrivateRoomLeadingZeroPort",
        "_192.0.2.1:008443/PrivateRoomIp4LeadingZeroPort_",
        "meet\u3002example\u3002org/PrivateRoomIdeographicDots",
        "meet\uff0eexample\uff0eorg/PrivateRoomFullwidthDots",
        "192.0.2.1./PrivateRoomIpv4TrailingDot",
        "192\u30020\u30022\u30021/PrivateRoomIpv4IdeographicDots",
        "192.0.2.1\uff0e/PrivateRoomIpv4FullwidthTrailingDot",
        "192\u30020\u30022\u30021\uff0e:8443/PrivateRoomIpv4DotsPort",
    ):
        rendered_private = html.unescape(re.sub(r"\\(.)", r"\1", escape_export_text(private_link)))
        assert "contact omitted" in rendered_private
        assert "PrivateRoomIp" not in rendered_private
        assert "PrivateRoomFragment" not in rendered_private
        assert "PrivateRoomTrailingDot" not in rendered_private
        assert "PrivateRoomDevanagari" not in rendered_private
        assert "PrivateRoomUnderscore" not in rendered_private
        assert "PrivateRoomDunder" not in rendered_private
        assert "PrivateRoomIp4Underscore" not in rendered_private
        assert "PrivateRoomIpv6Dunder" not in rendered_private
        assert "PrivateRoomIpv6Hyphen" not in rendered_private
        assert "PrivateRoomIp4Port" not in rendered_private
        assert "PrivateRoomColonPort" not in rendered_private
        assert "PrivateRoomIpv6Port" not in rendered_private
        assert "PrivateRoomEmbedded6Port" not in rendered_private
        assert "PrivateRoomLeadingZeroPort" not in rendered_private
        assert "PrivateRoomIp4LeadingZeroPort" not in rendered_private
        assert "PrivateRoomIdeographicDots" not in rendered_private
        assert "PrivateRoomFullwidthDots" not in rendered_private
        assert "PrivateRoomIpv4TrailingDot" not in rendered_private
        assert "PrivateRoomIpv4IdeographicDots" not in rendered_private
        assert "PrivateRoomIpv4FullwidthTrailingDot" not in rendered_private
        assert "PrivateRoomIpv4DotsPort" not in rendered_private
        assert "private-room" not in rendered_private
        assert "private-hyphen" not in rendered_private
        assert "RoomTest" not in rendered_private
        assert "2001:db8" not in rendered_private


@pytest.mark.parametrize(
    "private_link",
    [
        "//\uff11\uff19\uff12.\uff10.\uff12.\uff11/PrivateRoomMatrix",
        "//meet.example.org\u200b/PrivateRoomMatrix",
        "//meet.example.org:/PrivateRoomMatrix",
        "meet\uff0eexample\uff0eorg\uff1a8443/PrivateRoomMatrix",
        "\uff0f\uff0fmeet\u3002example\u3002org\uff0fPrivateRoomMatrix",
        "Link\uff1ameet.example.org\uff1a008443/PrivateRoomMatrix",
        "192\uff0e0\uff0e2\uff0e1\uff0e\uff1a8443/PrivateRoomMatrix",
        "//[::1]:/PrivateRoomMatrix",
        "//[2001:db8::1]:008443/PrivateRoomMatrix",
        "//[::ffff:192.0.2.1]:008443/PrivateRoomMatrix",
        "//192.0.2.1\ufe0f/PrivateRoomMatrix",
        "//meet%2Eexample%2Eorg/PrivateRoomMatrix",
        "meet%EF%BC%8Eexample%EF%BC%8Eorg:/PrivateRoomMatrix",
        "//meet.example.org:00000/PrivateRoomMatrix",
        "//meet.example.org:99999/PrivateRoomMatrix",
        "//[::1]:00000/PrivateRoomMatrix",
        "%2F%2Fmeet.example.org/PrivateRoomMatrix",
        "Link%3Ameet.example.org/PrivateRoomMatrix",
        "//meeting:443/PrivateRoomMatrix",
        "//meeting/PrivateRoomMatrix",
        "//3meet:443/PrivateRoomMatrix",
        "//3meet/PrivateRoomMatrix",
        "//3.14:443/PrivateRoomMatrix",
        "//3.14/PrivateRoomMatrix",
        "//guest@meeting:443/PrivateRoomMatrix",
        "//guest:secret@meeting/PrivateRoomMatrix",
        "//first.last:SecretValue!more@meeting:443/PrivateRoomMatrix",
        "(//first.last:SecretValue!more@meeting:443/PrivateRoomMatrix)",
        "meet.example.org/PrivateRoomMatrix?next=//meeting/Other",
        "%FF%6D%65%65%74%2Eorg/PrivateRoomMatrix",
        "%FF%2F%2F3meet%3A443%2FPrivateRoomMatrix",
        "meet%FF.example.org/PrivateRoomMatrix",
    ],
)
def test_export_redacts_normalized_private_links(private_link: str) -> None:
    rendered_private = html.unescape(re.sub(r"\\(.)", r"\1", escape_export_text(private_link)))
    assert "contact omitted" in rendered_private
    assert "PrivateRoomMatrix" not in rendered_private


def test_export_redacts_protocol_authority_userinfo() -> None:
    for private_link in (
        "//guest@meeting:443",
        "//guest@meeting:443/PrivateRoomUserinfo",
        "//guest:secret@meeting/PrivateRoomUserinfo",
        "//first.last:SecretValue!more@meeting:443",
        "//first.last:SecretValue!more@meeting:443/PrivateRoomUserinfo",
        "//first.last:SecretValue%2Fmore@meeting:443/PrivateRoomUserinfo",
        "(//first.last:SecretValue!more@meeting:443)",
        "[//first.last:SecretValue!more@meeting:443]",
        "{//first.last:SecretValue!more@meeting:443}",
        "«//first.last:SecretValue!more@meeting:443»",
        "//first.last:SecretValue!more@meeting:443,",
        "(//guest@meeting:443)",
        "[//guest@[::1]:443]",
        "(//first.last:SecretValue!more@[::1]:443)",
        "[//first.last:SecretValue!more@meeting:443]",
        "**//guest:SecretValue!@meet.example.org:443**",
        "__//guest:SecretValue!@meet.example.org:443__",
        "`//guest:SecretValue!@meet.example.org:443`",
        "[**//guest:SecretValue!@meet.example.org:443**]",
        "{__//guest:SecretValue!@meet.example.org:443__}",
        "[**//guest@[::1]:443**]",
        "(//guest:SecretValue!@[::1])",
        "[**//guest:SecretValue!@[::1]**]",
        "[//guest:SecretValue!@[::1]](guide.md)",
        "[//guest@meeting:443](guide.md)",
        "[//first.last:SecretValue!more@meeting:443](guide.md)",
        "//guest:SecretValue!@meeting:443[ref]",
        "//guest:SecretValue!@meeting:443(guide.md)",
        "//meeting:443(guide.md)",
        "[Join](//guest:SecretValue!@[::1])now",
        "[Join](//guest@meeting:443)now",
        "(//guest:SecretValue)@[::1])",
        "(//guest:Secret)Value@[::1])",
        '<a href="//guest:SecretValue!@meet.example.org:443">Join</a>',
        "<a href='//guest:SecretValue!@meet.example.org:443'>Join</a>",
        "<a href=//guest:SecretValue!@meet.example.org:443>Join</a>",
        '<a href="//guest:SecretValue!@meet.example.org:443/path">Join</a>',
        "<a href=&quot;//guest:SecretValue!@meet.example.org:443&quot;>Join</a>",
        "//guest:SecretValue'abc!@meet.example.org:443",
        '//guest:SecretValue"abc!@meet.example.org:443',
        "'//guest:SecretValue'abc!@meet.example.org:443'",
        '"//guest:SecretValue\'abc!@meet.example.org:443"',
        '<a href="//guest:SecretValue\'abc!@meet.example.org:443">Join</a>',
        '<a href="//guest:SecretValue&#39;abc!@meet.example.org:443">Join</a>',
        '<a href="//guest:SecretValue&#00000064;meet.example.org:443">Join</a>',
        '<a href="//guest:SecretValue&#x0000040;meet.example.org:443">Join</a>',
        "//guest:SecretValue&#" + "0" * 5000 + "64;meet.example.org:443",
        "<a href='//guest:SecretValue&#x27;abc!@meet.example.org:443'>Join</a>",
        '<a href="//guest:SecretValue&#x27;abc!@meet.example.org:443">Join</a>',
        '<a href="//guest:SecretValue&#34;abc!@meet.example.org:443">Join</a>',
        '<a href="//guest:SecretValue&#x22;abc!@meet.example.org:443">Join</a>',
    ):
        rendered = html.unescape(re.sub(r"\\(.)", r"\1", escape_export_text(private_link)))
        assert "contact omitted" in rendered
        assert "PrivateRoomUserinfo" not in rendered
        assert "guest@" not in rendered
        assert "guest:secret@" not in rendered
        assert "SecretValue" not in rendered
        assert "first.last" not in rendered


def test_export_contact_scan_handles_long_strings_linearly() -> None:
    import time

    def median_seconds(fn: Callable[[], object]) -> float:
        samples: list[float] = []
        for _ in range(3):
            started = time.perf_counter()
            fn()
            samples.append(time.perf_counter() - started)
        return sorted(samples)[1]

    long_text = "a" * 30000 + ".123/x"
    started = time.perf_counter()
    escaped = escape_export_text(long_text)
    assert time.perf_counter() - started < 2.0
    assert "contact omitted" not in escaped
    underscore_text = "_a=" * 8000 + ".123/x"
    assert contact_spans(underscore_text) == []
    escaped_underscore = escape_export_text(underscore_text)
    assert "contact omitted" not in escaped_underscore
    for small_text, large_text in (
        ("[" * 4000 + "/x", "[" * 8000 + "/x"),
        ("_a=" * 4000 + ".123/x", "_a=" * 8000 + ".123/x"),
        ("%FF" * 1000, "%FF" * 2000),
        ("/" * 2000, "/" * 4000),
    ):
        assert contact_spans(small_text) == []
        assert contact_spans(large_text) == []
        small_time = median_seconds(lambda text=small_text: contact_spans(text))
        large_time = median_seconds(lambda text=large_text: contact_spans(text))
        assert large_time < small_time * 3.0 + 0.03
    huge_port = "x:" + "9" * 4301 + "/x"
    started = time.perf_counter()
    assert isinstance(contact_spans(huge_port), list)
    assert time.perf_counter() - started < 2.0


async def test_export_redacts_phones_after_links_and_keeps_control_text(
    test_url: str, tmp_path
) -> None:
    for direct in (
        "Contact: https://example.com/room42 202 555 0146 zzcontrol",
        "contact https://example.com/" + "x" * 500 + " 6123 4572 zzcontrol",
        "Contact:" + " " * 45 + "6123 4572 zzcontrol",
    ):
        rendered = html.unescape(re.sub(r"\\(.)", r"\1", escape_export_text(direct)))
        for phone in ("202 555 0146", "6123 4572"):
            assert phone not in rendered
        assert "zzcontrol" in rendered
    for split_phone in (
        html.unescape(
            re.sub(
                r"\\(.)",
                r"\1",
                escape_export_text("Contact: 202 555 https://example.com/room 0146 zzcontrol"),
            )
        ),
        html.unescape(
            re.sub(
                r"\\(.)",
                r"\1",
                escape_export_text("Contact: 202.555 https://example.org 0146 zzcontrol"),
            )
        ),
        html.unescape(
            re.sub(
                r"\\(.)",
                r"\1",
                escape_export_text("Contact: 202 555 https://example.org 2024 zzcontrol"),
            )
        ),
        html.unescape(
            re.sub(
                r"\\(.)",
                r"\1",
                escape_export_text("Contact: 6123 https://example.org 4572 zzcontrol"),
            )
        ),
        html.unescape(
            re.sub(
                r"\\(.)",
                r"\1",
                escape_export_text("Contact: 6123 https://example.org 2024 zzcontrol"),
            )
        ),
        html.unescape(
            re.sub(
                r"\\(.)",
                r"\1",
                escape_export_text("Contact: +1 202 555 https://example.org 0146 zzcontrol"),
            )
        ),
        html.unescape(
            re.sub(
                r"\\(.)",
                r"\1",
                escape_export_text("Phone: 61.23 https://example.org 45.72 zzcontrol"),
            )
        ),
        html.unescape(
            re.sub(
                r"\\(.)",
                r"\1",
                escape_export_text("Phone: 6123 https://example.org 05-06 zzcontrol"),
            )
        ),
    ):
        for fragment in (
            "202",
            "555",
            "0146",
            "2024",
            "6123",
            "4572",
            "61.23",
            "45.72",
            "05-06",
            "example.org",
        ):
            assert fragment not in split_phone
        assert "zzcontrol" in split_phone
    date_only = html.unescape(
        re.sub(
            r"\\(.)",
            r"\1",
            escape_export_text("Contact: 2024 https://example.org 05-06 zzcontrol"),
        )
    )
    assert "2024" in date_only
    assert "05-06" in date_only
    assert "zzcontrol" in date_only
    for repeated_date, date_token in (
        ("Contact: 2024 https://example.org 2024 zzcontrol", "2024"),
        ("Contact: 05-06 https://example.org 05-06 zzcontrol", "05-06"),
    ):
        rendered_date = html.unescape(re.sub(r"\\(.)", r"\1", escape_export_text(repeated_date)))
        assert "contact omitted" in rendered_date
        assert "zzcontrol" in rendered_date
        assert "example.org" not in rendered_date
        assert rendered_date.count(date_token) == 2
    app = s07_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S07 export long links")
        await import_source(
            client,
            space["id"],
            kind="vacancy",
            title="Backend Engineer - Long Links Co",
            content=(
                "Long Links Co is hiring a Backend Engineer for services.\n\n"
                "Requirements (required):\n- Python engineering experience.\n"
            ),
            metadata={"language": "en"},
        )
        await import_source(
            client,
            space["id"],
            kind="resume",
            title="Resume long links",
            content=(
                "Summary\n"
                "Built Python services; contact https://example.com/room42 202 555 0146 "
                "zzcontrolone; contact https://example.com/" + "x" * 500 + " 6123 4572 "
                "zzcontroltwo.\n"
            ),
            metadata={"language": "en"},
        )
        report = await create_report(client, space["id"], "export-long-links-1")
        export = await client.get(f"/api/v1/reports/{report['report_id']}/export")
        assert export.status_code == 200, export.text
        text = export.text
        unescaped = html.unescape(re.sub(r"\\(.)", r"\1", text))
        assert "room42" not in text
        assert "room42" not in unescaped
        contact_lines = [line for line in unescaped.splitlines() if "zzcontrol" in line]
        assert contact_lines
        rendered_contacts = " ".join(contact_lines)
        for needle in ("555", "0146", "6123", "4572"):
            assert needle not in rendered_contacts
        assert "zzcontrolone" in unescaped
        assert "zzcontroltwo" in unescaped
    await app.state.engine.dispose()


async def test_export_removes_short_phone_when_quote_clips_its_context(
    test_url: str, tmp_path
) -> None:
    app = s07_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S07 export clipped phone")
        await import_source(
            client,
            space["id"],
            kind="vacancy",
            title="Backend Engineer - Clip Co",
            content=(
                "Clip Co is hiring a Backend Engineer for services.\n\n"
                "Requirements (required):\n"
                "- Python.\n"
            ),
            metadata={"language": "en"},
        )
        resume_content = "Contact: 6123 4567 for " + "x" * 959 + " Python projects zzcontrol.\n"
        await import_source(
            client,
            space["id"],
            kind="resume",
            title="Resume clip",
            content=resume_content,
            metadata={"language": "en"},
        )
        report = await create_report(client, space["id"], "export-clip-1")
        export = await client.get(f"/api/v1/reports/{report['report_id']}/export")
        assert export.status_code == 200, export.text
        text = export.text
        unescaped = html.unescape(re.sub(r"\\(.)", r"\1", text))
        assert "6123" not in text
        assert "6123" not in unescaped
        assert "Contact\\:" not in text
        assert "zzcontrol" in unescaped
    await app.state.engine.dispose()


async def test_export_redacts_unicode_hyphen_phone_and_includes_direct_quote(
    test_url: str, tmp_path
) -> None:
    app = s07_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S07 export unicode phone")
        await import_source(
            client,
            space["id"],
            kind="vacancy",
            title="Unicode Phone Engineer - Contact Co",
            content=(
                "Contact Co is hiring a Backend Engineer for services.\n\n"
                "Requirements (required):\n"
                "- Python engineering experience.\n"
            ),
            metadata={"language": "en"},
        )
        await import_source(
            client,
            space["id"],
            kind="resume",
            title="Resume unicode phone",
            content=(
                "Summary\n"
                "Built RAG services, call +1\u2011415\u2011555\u20110199 and "
                "https://m.me/alice.smith skype:alice.smith?chat and "
                "https://x.com/zzxuser https://teams.microsoft.com/l/chat/0/0"
                "?users=zzteamsuser https://join.slack.com/t/private/shared_invite/zt-zzslack "
                "https://calendly.com/zzcal "
                "https://us02web.zoom.us:443/j/12345?pwd=zzpwd "
                "https://meet.google.com:443/zz-mmmm-nnn "
                "https://discord.com:443/invite/zzdiscord "
                "https://www.linkedin.com:443/in/zzlinkport "
                "https://t.me:443/+zzsecret for Python work.\n"
            ),
            metadata={"language": "en"},
        )
        report = await create_report(client, space["id"], "export-unicode-1")
        export = await client.get(f"/api/v1/reports/{report['report_id']}/export")
        assert export.status_code == 200, export.text
        text = export.text
        unescaped = html.unescape(re.sub(r"\\(.)", r"\1", text))
        assert "0199" not in text
        assert "0199" not in unescaped
        assert "+1\u2011415" not in text
        assert "+1\u2011415" not in unescaped
        assert "alice.smith" not in text
        assert "alice.smith" not in unescaped
        assert "skype:" not in text
        assert "m.me" not in text
        assert "zzxuser" not in text
        assert "zzteamsuser" not in text
        assert "zzslack" not in text
        assert "zzcal" not in text
        assert "x.com" not in unescaped
        assert "teams.microsoft.com" not in unescaped
        assert "slack.com" not in unescaped
        assert "calendly.com" not in unescaped
        assert "zzpwd" not in text
        assert "zzpwd" not in unescaped
        assert "zoom.us" not in unescaped
        assert "zz-mmmm-nnn" not in text
        assert "meet.google.com" not in unescaped
        assert "zzdiscord" not in text
        assert "zzlinkport" not in text
        assert "zzsecret" not in text
        assert "zzsecret" not in unescaped
        assert "discord.com" not in unescaped
        assert "linkedin.com" not in unescaped
        assert "t.me" not in unescaped
        assert "Python engineering experience" in unescaped
        assert "contact omitted" in unescaped
    await app.state.engine.dispose()


async def test_report_get_uses_consistent_snapshot_under_concurrent_delete(
    test_url: str, tmp_path
) -> None:
    app = s07_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S07 snapshot get")
        source = await import_source(
            client,
            space["id"],
            kind="vacancy",
            title="Snapshot Python vacancy",
            content=(
                "Snapshot Co is hiring a Python Engineer for services.\n\n"
                "Requirements (required):\n- Python engineering experience.\n"
            ),
            metadata={"language": "en"},
        )
        report = await create_report(client, space["id"], "snapshot-get-1")
        paused = asyncio.Event()
        release = asyncio.Event()
        real_session = app.state.sessionmaker()
        wrapper = _PausingSession(real_session, 3, paused, release)

        async def run_report() -> dict[str, Any]:
            try:
                return await get_career_report(wrapper, UUID(report["report_id"]), OWNER_A)
            finally:
                await real_session.close()

        task = asyncio.create_task(run_report())
        try:
            await asyncio.wait_for(paused.wait(), timeout=5)
            deleted = await client.delete(f"/api/v1/sources/{source['id']}")
            assert deleted.status_code == 200
            release.set()
            result = await asyncio.wait_for(task, timeout=5)
        finally:
            release.set()
            if not task.done():
                task.cancel()
        assert result["sample"]["valid_unique_vacancies"] == 1
        python = next(item for item in result["skills"] if item["skill_id"] == "python")
        assert python["required_count"] == 1
    await app.state.engine.dispose()
