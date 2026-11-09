"""Test ZIP packages with UTF-8 filenames that lack flag bit 11 (0x800)."""

import base64
import io
import json
import zipfile


class LegacyUtf8ZipInfo(zipfile.ZipInfo):
    """Model Info-ZIP/macOS zip that stores UTF-8 bytes without bit 11."""

    def _encodeFilenameFlags(self):  # type: ignore[override]
        return self.filename.encode("utf-8"), self.flag_bits & ~0x800


def legacy_utf8_skill_zip(entries: dict[str, str]) -> str:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for filename, content in entries.items():
            archive.writestr(LegacyUtf8ZipInfo(filename), content)
    return base64.b64encode(buffer.getvalue()).decode()


def test_skill_recovers_unflagged_utf8_chinese_filenames(client):
    """Skill packages with UTF-8 names but no UTF-8 flag should recover gracefully."""
    response = client.post(
        "/api/v1/capability-imports/validate",
        json={
            "capability_type": "SKILL",
            "filename": "requirement-development-initialization.zip",
            "content_base64": legacy_utf8_skill_zip(
                {
                    "SKILL.md": "---\nname: skill-with-chinese\n---\n# Skill\n",
                    "references/发布计划管理模板.md": "# 发布计划\n",
                    "scripts/运行脚本.py": "print('ok')\n",
                }
            ),
        },
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["preview"]["capabilities"] == [
        {
            "capability_key": "skill-with-chinese",
            "normalized_config": {
                "entry": "SKILL.md",
                "description": "",
                "version": "",
                "dependencies": {},
                "dependency_build_state": "NOT_REQUIRED",
            },
        }
    ]

    committed = client.post(
        "/api/v1/capability-imports",
        json={"import_token": data["import_token"]},
    )
    assert committed.status_code == 201, committed.text
    capability_id = committed.json()["capabilities"][0]["capability_id"]

    files = client.get(f"/api/v1/capabilities/{capability_id}/files")
    assert files.status_code == 200, files.text
    file_paths = {f["path"] for f in files.json()["files"]}
    assert file_paths == {"SKILL.md", "references/发布计划管理模板.md", "scripts/运行脚本.py"}

    reference = client.get(
        f"/api/v1/capabilities/{capability_id}/file",
        params={"path": "references/发布计划管理模板.md"},
    )
    assert reference.status_code == 200, reference.text
    assert reference.json()["content"] == "# 发布计划\n"


def test_plugin_recovers_unflagged_utf8_chinese_filenames(client):
    """Plugin packages with UTF-8 names but no UTF-8 flag should recover gracefully."""
    response = client.post(
        "/api/v1/capability-imports/validate",
        json={
            "capability_type": "PLUGIN",
            "filename": "plugin-with-chinese.zip",
            "content_base64": legacy_utf8_skill_zip(
                {
                    ".plugin/plugin.json": json.dumps(
                        {
                            "name": "plugin-with-chinese",
                            "version": "1.0.0",
                            "description": "Plugin with Chinese filenames",
                        }
                    ),
                    "skills/审查/SKILL.md": "---\nname: review\n---\n# Review\n",
                    "docs/使用说明.md": "# 使用\n",
                }
            ),
        },
    )
    assert response.status_code == 200, response.text
    data = response.json()
    [capability] = data["preview"]["capabilities"]
    assert capability["capability_key"] == "plugin-with-chinese"
    assert {"skills/审查/SKILL.md", "docs/使用说明.md"} <= set(
        capability["normalized_config"]["file_hashes"]
    )

    committed = client.post(
        "/api/v1/capability-imports",
        json={"import_token": data["import_token"]},
    )
    assert committed.status_code == 201, committed.text
