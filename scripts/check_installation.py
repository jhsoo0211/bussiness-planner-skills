#!/usr/bin/env python3
"""Offline installation smoke test. Does not call a model or change user skills."""

import hashlib
from pathlib import Path
import json
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
EXPECTED = {"bizplan", "bizplan-interview", "bizplan-quick", "bizplan-document", "bizplan-item", "bizplan-outline", "bizplan-problem",
            "bizplan-research", "bizplan-solution", "bizplan-growth", "bizplan-team",
            "bizplan-summary", "bizplan-visual", "bizplan-review", "bizplan-pitch",
            "bizplan-slides", "bizplan-export", "bizplan-analyze"}


def snapshot(root):
    return {path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in root.rglob("*")
            if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc"}


def run(agent, destination):
    return subprocess.run([sys.executable, str(ROOT / "scripts/install_skills.py"),
                           "--agent", agent, "--dest", str(destination)],
                          capture_output=True, text=True, encoding="utf-8")


def main():
    assert {path.name for path in (ROOT / "skills").iterdir() if path.is_dir()} == EXPECTED
    with tempfile.TemporaryDirectory(prefix="bizplan-install-") as temporary:
        for agent in ("codex", "claude"):
            destination = Path(temporary) / agent / "skills"
            result = run(agent, destination)
            assert result.returncode == 0, result.stderr
            assert snapshot(destination) == snapshot(ROOT / "skills"), "Installed content differs"
            # A user's edit must survive a second install; no silent merge or overwrite.
            marker = destination / "bizplan" / "user-note.md"
            marker.write_text("Keep this user edit.\n", encoding="utf-8")
            before = snapshot(destination)
            result = run(agent, destination)
            assert result.returncode != 0 and "Existing skills" in result.stderr
            assert snapshot(destination) == before, "Repeated install changed existing files"
            print(f"PASS {agent}: {len(EXPECTED)} skills, exact resource copies, no overwrite on repeat")

        # Even a late-name collision must be caught before any earlier skills are copied.
        partial = Path(temporary) / "partial"
        (partial / "bizplan-visual").mkdir(parents=True)
        result = run("codex", partial)
        assert result.returncode != 0
        assert {path.name for path in partial.iterdir()} == {"bizplan-visual"}
        print("PASS conflict preflight: no partial install")

    result = run("codex", ROOT / "skills")
    assert result.returncode != 0 and "overlap" in result.stderr
    print("PASS source overlap guard")

    themes = ROOT / "skills/bizplan-slides/assets/themes"
    keys = {"name", "fonts", "colors", "chrome", "layout", "sizes", "styles"}
    for path in sorted(themes.glob("*.json")):
        if path.name.startswith("sample"):
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        assert keys <= set(data), f"{path.name}: missing {keys - set(data)}"
    print("PASS theme files")
    with tempfile.TemporaryDirectory(prefix="bizplan-visuals-") as temporary:
        script = ROOT / "skills/bizplan-visual/scripts/html_visuals.py"
        sample = Path(temporary) / "sample.json"
        visuals = None
        for mode in ([], ["--print"], ["--slide"]):          # 화면·문서(인쇄)·발표 세 크기 모두 빌드되는지
            out = Path(temporary) / (mode[0].lstrip("-") if mode else "screen")
            for args in (["--sample", str(sample)], [str(sample), "--out", str(out), "--no-png", *mode]):
                result = subprocess.run([sys.executable, "-B", str(script), *args], capture_output=True, text=True)
                assert result.returncode == 0, result.stdout + result.stderr
            html = (out / "visuals.html").read_text(encoding="utf-8")
            visuals = visuals or [v for v in json.loads(sample.read_text(encoding="utf-8"))["visuals"] if v.get("type") != "chapter"]
            assert html.count('<section class="viz"') == len(visuals), mode
    print("PASS HTML visual sample build")
    try:
        import pptx  # noqa: F401
    except ImportError:
        print("SKIP sample deck spec check (python-pptx not installed)")
    else:
        result = subprocess.run([sys.executable, "-B", str(ROOT / "skills/bizplan-slides/scripts/theme_deck.py"),
                                 "--check", "--sample"], capture_output=True, text=True)
        assert result.returncode == 0, result.stdout + result.stderr
        print("PASS sample deck spec check")
    try:
        import docx  # noqa: F401
    except ImportError:
        print("SKIP complete-document build (python-docx not installed)")
    else:
        with tempfile.TemporaryDirectory(prefix="bizplan-document-") as temporary:
            plan = Path(temporary) / "plan.md"
            plan.write_text((ROOT / "skills/bizplan-document/assets/document-template.md").read_text(encoding="utf-8"),
                            encoding="utf-8")
            result = subprocess.run([sys.executable, "-B", str(ROOT / "skills/bizplan/scripts/build_document.py"),
                                     str(plan), "--formats", "docx"], capture_output=True, text=True)
            assert result.returncode == 0, result.stdout + result.stderr
            from docx import Document
            built = Document(str(Path(temporary) / "plan.docx"))
            overview = built.tables[0]                      # 개요 양식 표: 4열, 첫 칸 이름표 '명  칭'
            assert len(overview.columns) == 4 and overview.cell(0, 0).text.strip() == "명  칭", overview.cell(0, 0).text
        print("PASS complete-document build (form style docx)")
    scripts = ROOT / "skills/bizplan/scripts"
    with tempfile.TemporaryDirectory(prefix="bizplan-tools-") as temporary:
        tmp = Path(temporary)
        table = "| 비목 | 금액 |\n|---|---|\n| 재료비 | 100 |\n| 인건비 | 200 |\n| **합계** | **{}** |\n"
        for total, code in ((300, 0), (350, 1)):          # 합계가 맞으면 0, 틀리면 1
            (tmp / "t.md").write_text(table.format(total), encoding="utf-8")
            result = subprocess.run([sys.executable, "-B", str(scripts / "check_tables.py"), str(tmp / "t.md")],
                                    capture_output=True, text=True)
            assert result.returncode == code, result.stdout + result.stderr
        print("PASS check_tables (sum ok / mismatch caught)")
        # 검토 뒤 가이드를 다시 만들어도 완성 문서 모드가 채운 절(분량 · 교체할 자리)이 남아야 한다
        plan, guide = tmp / "plan.md", tmp / "guide.md"
        plan.write_text((ROOT / "skills/bizplan-document/assets/document-template.md").read_text(encoding="utf-8"),
                        encoding="utf-8")
        guide.write_text("# 작성 가이드\n\n## 분량\n\n- 빌드 결과: 12쪽 / 공고 10쪽\n\n"
                         "## 교체할 자리\n\n- 시제품 사진 2장\n", encoding="utf-8")
        result = subprocess.run([sys.executable, "-B", str(scripts / "guide_draft.py"), str(plan), "--out", str(guide)],
                                capture_output=True, text=True)
        assert result.returncode == 0, result.stdout + result.stderr
        text = guide.read_text(encoding="utf-8")
        assert "빌드 결과: 12쪽" in text and "시제품 사진 2장" in text and "## 목차별 가이드" in text
        print("PASS guide_draft (rebuild keeps filled sections)")
        try:
            import hwpx  # noqa: F401
        except ImportError:
            print("SKIP hwpx build (python-hwpx not installed)")
        else:
            result = subprocess.run([sys.executable, "-B", str(scripts / "md_to_hwpx.py"), str(plan), str(tmp / "p.hwpx"),
                                     "--style", "form"], capture_output=True, text=True)
            assert result.returncode == 0 and "이슈 0건" in result.stdout, result.stdout + result.stderr
            # 확장자는 jpg인데 내용은 png인 그림도 들어가야 한다(휴대폰·메신저로 받은 파일에 흔하다)
            from PIL import Image
            Image.new("RGB", (40, 30), "#cc3355").save(tmp / "shot.jpg", format="PNG")
            (tmp / "pic.md").write_text("# 제목\n\n![사진](shot.jpg)\n", encoding="utf-8")
            result = subprocess.run([sys.executable, "-B", str(scripts / "md_to_hwpx.py"), str(tmp / "pic.md"), str(tmp / "pic.hwpx")],
                                    capture_output=True, text=True)
            assert result.returncode == 0 and "그림 1)" in result.stdout, result.stdout + result.stderr
            print("PASS hwpx build (form style, structure check, picture)")
    print("Static installation checks only; agent discovery and output quality are separate tests.")


if __name__ == "__main__":
    main()
